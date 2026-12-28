"""日报判断层：把已有指标压成「结论 + 3 风险 + 3 动作」。

设计约束：
- 纯函数，不做 IO、不读环境、不依赖 Flask，输入 facts 输出结构，便于单测与历史回放；
- 规则先行，LLM 只可能用在措辞（当前未接入）；阈值集中在模块顶部，调阈值不改逻辑；
- 每条风险必须带 evidence（CR key / Gate 名 / 模块名），不允许出现无法追溯的判断；
- 样本不足时不假装有结论：verdict 给 Gray，只给动作。
"""
from __future__ import annotations

import datetime

# ---- 阈值：回放时优先调这里 ----
BLOCKER_GROWTH_HIGH = 3      # Blocker 较上期净增多少条算「高」
BLOCKER_GROWTH_MED = 1
BLOCKER_MASS_HIGH = 5        # 存量绝对值
BLOCKER_MASS_MED = 3
BLOCKER_AGE_WARN_DAYS = 14   # 单个 Blocker 挂了多久算「老账」
GATE_DAYS_WARN = 7           # 距下一个 Gate 多少天内开始预警
MODULE_BC_MED = 3            # 单模块 Blocker 数
MODULE_FAIL_RATE_MED = 0.4   # 单模块失败率
STALE_BC_MED = 3             # 超期 BC 条数
SPM_STALL_CLOSED_PCT = 0.2   # Checklist 关闭率低于此值且总量够大 → 停滞
SPM_STALL_MIN_TOTAL = 10
SNAP_LAG_WARN_H = 30         # 快照滞后 → 降信心
SNAP_LAG_BAD_H = 72          # 快照滞后 → 出一风险
COMMITMENT_LATE_HIGH_DAYS = 7   # 承诺逾期多少天算高
COMMITMENT_COUNT_HIGH = 3       # 逾期条数

MAX_RISKS = 3
MAX_ACTIONS = 3
SEV_ORDER = {"high": 0, "medium": 1, "low": 2}
SEV_CN = {"high": "高", "medium": "中", "low": "低"}


def _risk(rid, severity, title, detail, evidence="", action=None):
    return {
        "id": rid,
        "severity": severity,
        "title": title,
        "detail": detail,
        "evidence": evidence,
        "action": action or {},
    }


def _keys(items, limit=3):
    out = []
    for it in (items or [])[:limit]:
        k = it.get("key") or it.get("id") or ""
        if k:
            out.append(str(k))
    return out


def _parse_day(value):
    if isinstance(value, datetime.date):
        return value
    if not value:
        return None
    try:
        return datetime.date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


# ---- 规则 ----

def _rule_blocker_growth(f):
    delta = f.get("blocker_delta")
    if delta is None or delta < BLOCKER_GROWTH_MED:
        return None
    sev = "high" if delta >= BLOCKER_GROWTH_HIGH else "medium"
    keys = _keys(f.get("blocker_items"))
    ev = f"从 {f.get('prev_blocker')} 升到 {f.get('blocker')}"
    if keys:
        ev += "；新增：" + "、".join(keys)
    return _risk(
        "blocker_growth", sev,
        f"Blocker 净增 {delta} 个",
        f"较上期 {f.get('prev_blocker')} → {f.get('blocker')}，新增快于关闭，"
        f"按当前节奏 Gate 前压不下去。",
        ev,
        {"text": f"给本周新增的 {delta} 个 Blocker 各指定 owner 与关闭日期",
         "owner": "模块负责人", "due_key": "soon"},
    )


def _rule_blocker_mass(f):
    n = f.get("blocker") or 0
    if n < BLOCKER_MASS_MED:
        return None
    sev = "high" if n >= BLOCKER_MASS_HIGH else "medium"
    items = f.get("blocker_items") or []
    keys = _keys(items, 4)
    oldest = ""
    # 挂账天数统一按快照时间算，与「优先关注」里的「N 天未解决」同口径
    ref_day = _parse_day(f.get("snap_time")) or _parse_day(f.get("today"))
    ages = []
    mod_count = {}
    for it in items:
        d = _parse_day(it.get("created"))
        if d and ref_day:
            ages.append((ref_day - d).days)
        mod = str(it.get("module") or "").strip()
        if mod:
            mod_count[mod] = mod_count.get(mod, 0) + 1
    if ages and max(ages) >= BLOCKER_AGE_WARN_DAYS:
        oldest = f"，最久一条已挂 {max(ages)} 天"
    mod_total = len(mod_count) or f.get("blocker_modules") or 0
    top_mods = "、".join(f"{m} {c}" for m, c in sorted(
        mod_count.items(), key=lambda kv: (-kv[1], kv[0]))[:3])
    dist = f"，分布在 {mod_total} 个模块" + (f"（{top_mods}）" if top_mods else "")
    fb = int(f.get("functional_blockers") or 0)
    fb_txt = f"，其中功能性 Blocker {fb} 个" if fb else ""
    ev = "、".join(keys) if keys else f"{n} 条未关闭"
    return _risk(
        "blocker_mass", sev,
        f"{n} 个 Blocker 未关闭",
        f"Blocker 是唯一会直接卡 Gate 的类型，存量 {n} 个{dist}{fb_txt}{oldest}。",
        ev,
        {"text": f"按「能否在 Gate 前修完」给 {n} 个 Blocker 分级"
                 + (f"（分布在 {mod_total} 个模块）" if mod_total else "")
                 + "，修不完的走降级评审",
         "owner": "模块负责人 + 项目组", "due_key": "mid"},
    )


def _rule_gate(f):
    gate = f.get("next_gate") or {}
    days = gate.get("days_left")
    if days is None:
        return None
    if days > GATE_DAYS_WARN:
        return None
    blockers = f.get("blocker") or 0
    phase = f.get("phase_risk") or {}
    if blockers <= 0 and not phase:
        return None
    if days < 0:
        sev, head = "high", f"{gate.get('name')} 已逾期 {-days} 天"
    else:
        sev, head = "high", f"距 {gate.get('name')} 仅 {days} 天"
    detail = f"Gate 前还有 {blockers} 个 Blocker 未关闭"
    fc = f.get("gate_forecast") or {}
    fb = fc.get("blocker") or {}
    if fc.get("verdict") in ("slip", "impossible") and fb.get("predicted") is not None:
        detail += (f"；按近 {fb.get('points')} 天收敛速度，Gate 当天预计还剩 "
                   f"{fb['predicted']:.0f} 个")
    if phase:
        detail += f"，{phase.get('phase')} 阶段 {phase.get('total')} 个特性只签收 {phase.get('signed')} 个"
    return _risk(
        "gate", sev, head, detail + "。",
        f"Gate {gate.get('name')}（{gate.get('date')}），剩余 {days} 天",
        {"text": f"与相关方确认 {gate.get('name')} 的验收口径，明确哪些项可带条件放行",
         "owner": "项目组", "due_key": "gate"},
    )


def _rule_phase(f):
    phase = f.get("phase_risk") or {}
    if not phase:
        return None
    return _risk(
        "phase_signoff", "high",
        f"{phase.get('phase')} 节点已过 {phase.get('late_days')} 天未签收完",
        f"{phase.get('total')} 个特性签收 {phase.get('signed')} 个（{phase.get('pct')}%），"
        f"{phase.get('overdue')} 项逾期。",
        f"{phase.get('phase')} Gate {phase.get('gate')}",
        {"text": f"把 {phase.get('phase')} 未签收的 {int(phase.get('total') or 0) - int(phase.get('signed') or 0)} 项逐条落到 owner 与日期",
         "owner": "特性负责人", "due_key": "soon"},
    )


def _rule_module_fail(f):
    mods = f.get("fail_modules") or []
    if not mods:
        if (f.get("fail_rate") or 0) >= MODULE_FAIL_RATE_MED:
            return _risk(
                "module_fail", "medium",
                f"{(f.get('module_fail') or 0)} / {(f.get('module_total') or 0)} 个模块 FAIL",
                f"失败率 {round((f.get('fail_rate') or 0) * 100)}%，面广但未定位到单点。",
                f"模块失败率 {round((f.get('fail_rate') or 0) * 100)}%",
                {"text": "对失败模块做一次集中归因，区分环境问题与真实缺陷",
                 "owner": "测试负责人", "due_key": "mid"},
            )
        return None
    # bc = 未解决 Blocker+Critical（BC）；blocker/critical 是其中拆分。字段缺省时兼容旧键。
    top = max(mods, key=lambda m: (m.get("bc") or 0, m.get("blocker") or m.get("b") or 0,
                                   m.get("unresolved") or 0, m.get("fail_total") or 0))
    mod = top.get("module") or "未知模块"
    bc = top.get("bc") or 0
    blocker = top.get("blocker") if top.get("blocker") is not None else (top.get("b") or 0)
    critical = top.get("critical") if top.get("critical") is not None else (top.get("c") or 0)
    unresolved = top.get("unresolved") or 0
    total = top.get("total") or 0
    fail_total = top.get("fail_total") or 0
    if bc < MODULE_BC_MED and not blocker and fail_total < 3:
        return None
    bc_all = f.get("bc_unresolved") or 0
    share = f"，占全部未解决 BC {bc_all} 条的 {round(bc / bc_all * 100)}%" if bc_all else ""
    scope = f"共 {total} 条中未解决 {unresolved} 条（Blocker {blocker} / Critical {critical}）" \
        if total else f"未解决 {unresolved} 条（Blocker {blocker} / Critical {critical}）"
    return _risk(
        "module_fail", "medium",
        f"{mod} 未解决 BC {bc} 条，居 FAIL 模块首位",
        f"该模块{scope}，未解决 BC {bc} 条{share}；全项目 "
        f"{f.get('module_fail') or 0}/{f.get('module_total') or 0} 个模块 FAIL"
        f"（通过率 {f.get('pass_rate', round((1 - (f.get('fail_rate') or 0)) * 100, 1))}%）。",
        f"{mod}：未解决 BC {bc} 条 / Blocker {blocker} / Critical {critical} / 未解决 {unresolved} 条",
        {"text": f"对 {mod} 的 {bc} 条未解决 BC 逐条确认 owner 与关闭日期，优先清 {blocker} 个 Blocker",
         "owner": "模块负责人", "due_key": "mid"},
    )


def _rule_stale_bc(f):
    n = f.get("stale_bc") or 0
    if n < STALE_BC_MED:
        return None
    items = [x for x in (f.get("stale_bc_items") or []) if isinstance(x, dict)]
    ages = [int(x.get("days") or 0) for x in items if x.get("days") is not None]
    oldest = max(ages) if ages else None
    oldest_ids = [str(x.get("id") or "") for x in sorted(
        items, key=lambda x: -(int(x.get("days") or 0)))[:3] if x.get("id")]
    blk = sum(1 for x in items if str(x.get("sev") or "").lower() == "blocker")
    crit = sum(1 for x in items if str(x.get("sev") or "").lower() == "critical")
    sev_txt = (f"，其中 Blocker {blk} 条 / Critical {crit} 条" if (blk or crit) else "")
    age_txt = f"，最长 {oldest} 天" + (f"（{'、'.join(oldest_ids)}）" if oldest_ids else "") \
        if oldest is not None else ""
    over60 = sum(1 for d in ages if d >= 60)
    ev = f"超期 BC {n} 条" + (f"：{'、'.join(oldest_ids)}" if oldest_ids else "") + \
         (f"（最长 {oldest} 天）" if oldest is not None else "")
    return _risk(
        "stale_bc", "medium",
        f"{n} 条 BC 已超 30 天未关闭",
        f"未解决 BC 超过 30 天仍未关闭{sev_txt}{age_txt}"
        + (f"，其中 {over60} 条已超 60 天" if over60 else "") + "。",
        ev,
        {"text": f"把 {n} 条超期 BC 重新指派"
                 + (f"（先处理 {blk} 条 Blocker）" if blk else "")
                 + "，逐条明确处理计划或关闭理由",
         "owner": "项目组", "due_key": "soon"},
    )


def _rule_trend(f):
    net = f.get("net7")
    added, resolved = f.get("added7"), f.get("resolved7")
    if net is None or net <= 0:
        return None
    if added is None or resolved is None or added <= resolved:
        return None
    return _risk(
        "trend_up", "medium",
        f"近 7 天存量上升 {net} 条",
        f"同期新增 {added}、关闭 {resolved}，进量持续大于出量。",
        f"7 日新增 {added} / 关闭 {resolved} / 净增 {net}",
        {"text": "把关闭率纳入本周例会跟踪，先保住出量",
         "owner": "项目组", "due_key": "mid"},
    )


def _rule_spm(f):
    spm = f.get("spm") or {}
    total = spm.get("total") or 0
    if total < SPM_STALL_MIN_TOTAL:
        return None
    closed = spm.get("closed") or 0
    # 早期项目 Checklist 大多属于后期阶段，关闭率低是常态；
    # 只有「一条都没关」才是真的卡住，否则这条规则会天天报黄。
    if closed > 0:
        return None
    return _risk(
        "spm_stall", "medium",
        f"SPM Checklist {total} 条一条未关闭",
        f"{total} 条清单全部未开始或进行中，需要确认是否还没进入执行期。",
        f"SPM-checklist 共 {total} 条 / 已关 0 条",
        {"text": "确认清单剩余项的关闭计划与责任人，避免全压在后期",
         "owner": "SPM 负责人", "due_key": "mid"},
    )


def _rule_commitment(f):
    c = f.get("commitment") or {}
    # 测试/占位单的清理动作不进判断，但仍留在台账里
    esc = [e for e in (c.get("escalations") or []) if not e.get("noise")]
    if not esc:
        return None
    n = len(esc)
    worst = esc[0]
    days = int(worst.get("days_overdue") or 0)
    sev = "high" if (days >= COMMITMENT_LATE_HIGH_DAYS or n >= COMMITMENT_COUNT_HIGH) else "medium"
    if days:
        title = f"{n} 条承诺逾期，最久 {days} 天"
    else:
        title = f"{n} 条承诺挂了 {worst.get('seen_count')} 期仍无结论"
    detail = (f"最久一条：{worst.get('short') or worst.get('title') or worst.get('key') or ''}"
              f"（{worst.get('owner') or '未指派'}，承诺 {worst.get('due') or '无截止日'}）。")
    evidence = "、".join(str(e.get("key")) for e in esc[:3])
    return _risk(
        "commitment", sev, title, detail, evidence,
        {"text": "重设这条承诺的截止日，或给出明确的关闭理由",
         "owner": worst.get("owner") or "项目组", "due_key": "soon"},
    )


def _rule_forecast(f):
    """速率外推只在「gate 规则没说」的时候单独占一条，避免同一件事报两次。"""
    fc = f.get("gate_forecast") or {}
    v = fc.get("verdict")
    gate = fc.get("gate") or {}
    if not gate or v not in ("slip", "impossible"):
        return None
    days = gate.get("days_left")
    if days is not None and days <= GATE_DAYS_WARN and (f.get("blocker") or 0) > 0:
        return None  # _rule_gate 已经在讲，外推并进它的 detail
    b = fc.get("blocker") or {}
    pred = b.get("predicted")
    sev = "high" if v == "impossible" else "medium"
    if v == "impossible":
        title = f"按当前速度 {gate.get('name')} 前清不完，Blocker 还在涨"
    else:
        title = f"按当前速度 {gate.get('name')} 当天仍剩 {pred:.0f} 个 Blocker" if pred is not None \
            else f"按当前速度 {gate.get('name')} 前清不完"
    return _risk(
        "gate_forecast", sev, title, fc.get("text", ""),
        f"近 {b.get('points')} 天 Blocker 斜率 {b.get('slope')}/天，现 {b.get('last')} 个",
        {"text": f"把 {gate.get('name')} 前的 Blocker 关闭排到日粒度，先止住新增",
         "owner": "项目组", "due_key": "gate"},
    )


def _rule_dependency(f):
    """外部依赖已越线 = Gate 物理性延后，比 CR 数据更确定，优先级最高。"""
    d = f.get("dependencies") or {}
    if not d.get("breached"):
        return None
    items = [r for r in (d.get("items") or []) if r.get("state") == "breached"]
    worst = items[0] if items else {}
    slip = int(d.get("max_slip_days") or 0)
    sev = "high" if slip >= 3 else "medium"
    gate = worst.get("blocks_gate") or "下游 Gate"
    return _risk(
        "dependency_breach", sev,
        f"{d['breached']} 条外部依赖越线，{gate} 已滑 {slip} 天",
        f"{worst.get('name') or '外部依赖'}（{worst.get('provider') or '提供方待定'}）"
        f"最晚需要日 {worst.get('needed_by') or '未填'}，已过 {worst.get('breach_days')} 天未交付。",
        f"{worst.get('name')} → {gate}（已滑 {slip} 天）",
        {"text": f"就 {worst.get('name')} 给出并行替代方案，或按已滑 {slip} 天重排 {gate}",
         "owner": worst.get("owner") or "项目组", "due_key": "gate"},
    )


def _rule_freshness(f):
    lag = f.get("snap_lag_hours")
    if lag is None or lag <= SNAP_LAG_BAD_H:
        return None
    return _risk(
        "stale_data", "medium",
        f"数据快照滞后 {round(lag / 24, 1)} 天",
        "快照过期时，上面的所有判断都只能当参考，先确认同步是否正常。",
        f"快照时间 {f.get('snap_time') or '未知'}，滞后 {lag} 小时",
        {"text": "检查 eDart 同步任务，确认失败原因并补一次全量",
         "owner": "项目组", "due_key": "soon"},
    )


RULES = (
    _rule_dependency,
    _rule_freshness,
    _rule_phase,
    _rule_gate,
    _rule_forecast,
    _rule_blocker_growth,
    _rule_blocker_mass,
    _rule_commitment,
    _rule_module_fail,
    _rule_stale_bc,
    _rule_trend,
    _rule_spm,
)


def _confidence(f):
    if f.get("small_sample"):
        return "low"
    total = f.get("valid_total") or 0
    lag = f.get("snap_lag_hours")
    if total >= 20 and (lag is None or lag <= 12):
        return "high"
    if total >= 5 and (lag is None or lag <= SNAP_LAG_WARN_H):
        return "medium"
    return "low"


CONF_CN = {"high": "高信心", "medium": "中信心", "low": "低信心"}


def _due(f, key):
    return f.get("due_gate") if key == "gate" and f.get("due_gate") else (
        f.get("due_soon") if key == "soon" else f.get("due_mid")
    ) or ""


# 样本不足时可以留下的规则：它们看的是进度与数据本身，不依赖 Bug 样本量
PROGRESS_RULE_IDS = {"gate", "gate_forecast", "phase_signoff", "spm_stall",
                     "stale_data", "commitment", "dependency_breach"}


def assess(facts: dict) -> dict:
    """facts 见 ROADMAP_13.0 P0-1；缺字段的规则自动跳过，不抛异常。"""
    f = dict(facts or {})
    small = bool(f.get("small_sample"))
    conf = _confidence(f)

    risks = []
    for rule in RULES:
        try:
            r = rule(f)
        except Exception:  # 单条规则出错不能拖垮整份报告
            r = None
        if r:
            risks.append(r)

    # 同一现象不重复占位：phase 风险已经包含在 gate 风险里时保留更具体的那条
    ids = {r["id"] for r in risks}
    if "phase_signoff" in ids and "gate" in ids:
        risks = [r for r in risks if r["id"] != "gate"]

    risks.sort(key=lambda r: (SEV_ORDER.get(r["severity"], 9), r["id"]))
    if small:
        # Bug 样本不足时不给质量结论，但仍可以按进度信号判断
        risks = [r for r in risks if r["id"] in PROGRESS_RULE_IDS]
    top = risks[:MAX_RISKS]

    high = [r for r in risks if r["severity"] == "high"]
    med = [r for r in risks if r["severity"] == "medium"]
    if small and not risks:
        verdict = "Gray"
    elif high:
        verdict = "Red"
    elif med:
        verdict = "Yellow"
    else:
        verdict = "Green"

    if small and not risks:
        headline = (f"有效样本 {f.get('valid_total') or 0} 条，不足以判断质量趋势；"
                    f"进度侧也没有待处理风险，先补数据。")
    elif small:
        headline = (f"Bug 样本仅 {f.get('valid_total') or 0} 条，不给质量结论；"
                    f"按进度信号看，最紧的是「{risks[0]['title']}」。")
    elif verdict == "Red":
        headline = (f"{len(high)} 个高优 / {len(med)} 个中优风险，最紧的是「{high[0]['title']}」"
                    f"；当前 Blocker {f.get('blocker', 0)} / Critical {f.get('critical', 0)} / "
                    f"未解决 BC {f.get('bc_unresolved', 0)} / 模块 FAIL {f.get('module_fail', 0)}/{f.get('module_total', 0)}"
                    + (f" / 健康分 {f.get('score')}/100" if f.get("score") is not None else "") + "。")
    elif verdict == "Yellow":
        headline = (f"无高优风险、{len(med)} 个中优风险，最紧的是「{med[0]['title']}」"
                    f"；当前 Blocker {f.get('blocker', 0)} / Critical {f.get('critical', 0)} / "
                    f"未解决 BC {f.get('bc_unresolved', 0)} / 模块 FAIL {f.get('module_fail', 0)}/{f.get('module_total', 0)}"
                    + (f" / 健康分 {f.get('score')}/100" if f.get("score") is not None else "") + "。")
    else:
        headline = (f"本期无高优风险，维持现有节奏即可；当前 Blocker {f.get('blocker', 0)} / "
                    f"Critical {f.get('critical', 0)} / 未解决 BC {f.get('bc_unresolved', 0)} / "
                    f"模块 FAIL {f.get('module_fail', 0)}/{f.get('module_total', 0)}"
                    + (f" / 健康分 {f.get('score')}/100" if f.get("score") is not None else "") + "。")

    actions = []
    for r in top:
        a = r.get("action") or {}
        if not a.get("text"):
            continue
        actions.append({
            "text": a.get("text"),
            "owner": a.get("owner") or "项目组",
            "due": _due(f, a.get("due_key")),
            "from": r["id"],
            "severity": r["severity"],
        })
    if small and not actions:
        actions.append({"text": "确认 eDart 同步与过滤规则，补足有效样本",
                        "owner": "项目组", "due": _due(f, "soon"),
                        "from": "small_sample", "severity": "medium"})
    actions = actions[:MAX_ACTIONS]

    return {
        "verdict": verdict,
        "verdict_cn": {"Red": "红", "Yellow": "黄", "Green": "绿", "Gray": "数据不足"}[verdict],
        "confidence": conf,
        "confidence_cn": CONF_CN[conf],
        "headline": headline,
        "risks": top,
        "actions": actions,
        "risk_total": len(risks),
        "high_count": len(high),
        "medium_count": len(med),
        "note": ("快照滞后，判断仅供参考" if (f.get("snap_lag_hours") or 0) > SNAP_LAG_WARN_H else ""),
    }


def render_lines(j) -> list:
    """渲染成 markdown 行（中文），供 _render_daily 直接 append。"""
    if not j:
        return []
    lines = []
    # 不用 > 引用块：执行摘要的第一条引用行留给既有「总体状态行」契约
    lines.append(f"**判断：{j['verdict']}（{j.get('confidence_cn') or j.get('confidence')}）** — "
                 f"{j.get('headline', '')}")
    lines.append("")
    risks = j.get("risks") or []
    if risks:
        lines.append(f"**三个风险**")
        lines.append("")
        for i, r in enumerate(risks, 1):
            ev = f"（证据：{r['evidence']}）" if r.get("evidence") else ""
            lines.append(f"{i}. **[{SEV_CN.get(r['severity'], r['severity'])}] {r['title']}** — "
                         f"{r['detail']}{ev}")
        lines.append("")
    actions = j.get("actions") or []
    if actions:
        lines.append(f"**三个动作**")
        lines.append("")
        for i, a in enumerate(actions, 1):
            due = f"，截止 {a['due']}" if a.get("due") else ""
            lines.append(f"{i}. {a['text']}（{a.get('owner') or '项目组'}{due}）")
        lines.append("")
    return lines