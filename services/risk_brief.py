# -*- coding: utf-8 -*-
"""风险决策卡：把「最大风险是什么 / 为什么 / 谁处理 / 是否影响交付」压成一张卡。

背景（SPM AI Transformation 原则二 Insight Before Reporting）：
AI 不能只汇整 CR、Schedule 和品质数据，必须直接回答四个问题，并且能追溯到
证据。这份服务就是那四个问题的唯一取数点，页面、日报、周报都从这里拿，
避免同一天三个地方三种说法。

取数全部在本地：
- 快照 data/project_cache/<KEY>.json   → 存量、严重级、模块、owner 分布
- services.snapshot_history             → 7 日净增、上期对比
- services.report_judgement             → 结论 / 3 风险 / 3 动作（唯一判定口径）
- services.forecast                     → Gate 速率外推（是否影响交付）
- services.dependencies / commitment    → 外部依赖越线、承诺兑现

任何一块失败只让该块降级为空，不抛异常、不影响其余部分；不触网、不调 LLM。
"""
from __future__ import annotations

import datetime
import logging

logger = logging.getLogger(__name__)

# 样本不足的判定与日报保持一致
SMALL_SAMPLE_LIMIT = 5
# 只在「为什么」里列示的模块集中度阈值
MODULE_CONCENTRATION_MIN = 3
# owner 聚合最多列几个人
MAX_OWNERS = 4

Q1 = "当前最大的风险是什么？"
Q2 = "为什么是它？"
Q3 = "谁在处理？"
Q4 = "是否影响交付？"


def _d(value):
    if isinstance(value, datetime.date):
        return value
    if not value:
        return None
    try:
        return datetime.date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _num(v, default=0):
    try:
        if v is None or v == "":
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def _load_snapshot(project_key):
    try:
        from services import pa_snapshot
        return pa_snapshot.load_snapshot(project_key) or {}
    except Exception:
        logger.warning("[risk_brief] 读取快照失败 %s", project_key, exc_info=True)
        return {}


def _snap_time(snap):
    return str(snap.get("generated_at") or snap.get("built_ts") or "")[:19]


def _lag_hours(snap):
    try:
        from services import pa_snapshot
        return pa_snapshot.snapshot_age_hours(snap)
    except Exception:
        return None


def _blocker_items(snap):
    """未解决 Blocker 明细：快照里叫 unresolved_bc（含 Critical），按严重级过滤。"""
    out = []
    for it in (snap.get("unresolved_bc") or []):
        sev = str(it.get("sev_raw") or it.get("sev") or "").strip().lower()
        if sev.startswith("block"):
            out.append(it)
    return out


def _fail_modules(snap):
    rows = []
    for m in (snap.get("modules") or []):
        if not m.get("fail"):
            continue
        rows.append({
            "module": m.get("module"),
            "bc": int(_num(m.get("bc"))),
            "fail_total": int(_num(m.get("total"))),
        })
    return rows


def _trend(snap):
    """近 7 日新增 / 解决 / 净增，用于「为什么」。"""
    daily = snap.get("daily_stats") or []
    rows = sorted(daily, key=lambda d: str(d.get("date") or ""))[-7:]
    added = sum(int(_num(d.get("new_count"))) for d in rows)
    resolved = sum(int(_num(d.get("resolved_count"))) for d in rows)
    return {"days": len(rows), "added": added, "resolved": resolved,
            "net": added - resolved}


def _owners(snap, today):
    """按经办人聚合未解决 BC：谁手上压着最多、最老的单。"""
    buckets = {}
    for it in (snap.get("unresolved_bc") or []):
        owner = str(it.get("developer") or "").strip()
        if not owner:
            owner = "未指派"
        owner = owner.split("@")[0]
        b = buckets.setdefault(owner, {"owner": owner, "count": 0, "oldest_days": 0,
                                       "blocker": 0, "keys": []})
        b["count"] += 1
        sev = str(it.get("sev_raw") or it.get("sev") or "").lower()
        if sev.startswith("block"):
            b["blocker"] += 1
        created = _d(it.get("created"))
        if created and today:
            b["oldest_days"] = max(b["oldest_days"], (today - created).days)
        key = it.get("id") or it.get("key")
        if key and len(b["keys"]) < 3:
            b["keys"].append(str(key))
    rows = sorted(buckets.values(), key=lambda x: (-x["blocker"], -x["count"], -x["oldest_days"]))
    return rows[:MAX_OWNERS]


def _facts(key, snap, today):
    """组装 report_judgement.assess 需要的 facts：字段缺失时对应规则自动跳过。"""
    health = snap.get("health") or {}
    detail = health.get("detail") or {}
    summary = snap.get("summary") or {}
    stats = snap.get("stats") or {}
    unresolved = int(_num(detail.get("unresolved") or summary.get("total_unresolved")))
    blocker = int(_num(detail.get("blocker_count") or summary.get("blocker_unresolved")))
    bc = int(_num(detail.get("bc") or stats.get("bc_unresolved")))
    total = int(_num(detail.get("total") or summary.get("total_issues")))
    fail_list = _fail_modules(snap)
    modules = snap.get("modules") or []
    gate = None
    try:
        from services import portfolio
        gate = portfolio.next_gate(key, today)
    except Exception:
        gate = None
    if gate and gate.get("date"):
        d = _d(gate.get("date"))
        if d:
            gate = dict(gate, date=d.isoformat(), days_left=(d - today).days)

    items = _blocker_items(snap)
    t = _trend(snap)
    return {
        "project": snap.get("project_name") or key,
        "today": today.isoformat(),
        "snap_time": _snap_time(snap),
        "snap_lag_hours": _lag_hours(snap),
        "small_sample": total < SMALL_SAMPLE_LIMIT,
        "valid_total": total,
        "unresolved": unresolved,
        "blocker": blocker,
        "critical": max(0, int(_num(summary.get("critical_total"))) -
                        int(_num(summary.get("critical_resolved")))),
        "bc_unresolved": bc,
        "blocker_items": [{"key": it.get("id") or it.get("key"),
                           "module": it.get("module"),
                           "created": str(it.get("created") or "")[:10]}
                          for it in items],
        "next_gate": gate,
        "phase_risk": None,
        "fail_modules": fail_list,
        "module_total": len(modules),
        "module_fail": len(fail_list),
        "fail_rate": (len(fail_list) / len(modules)) if modules else 0,
        "stale_bc": 0,
        "net7": t["net"],
        "added7": t["added"],
        "resolved7": t["resolved"],
    }


def _q2_evidence(facts, snap, today):
    """把「为什么」压成几条可核对的数字，而不是一段形容词。"""
    out = []
    if facts.get("blocker"):
        out.append({"label": "未关闭 Blocker", "value": f"{facts['blocker']} 条"})
    if facts.get("bc_unresolved"):
        out.append({"label": "未解决 BC", "value": f"{facts['bc_unresolved']} 条"})
    if facts.get("added7") or facts.get("resolved7"):
        out.append({"label": "近 7 日新增 / 解决",
                    "value": f"+{facts['added7']} / -{facts['resolved7']}（净 "
                             f"{'+' if facts.get('net7', 0) >= 0 else ''}{facts.get('net7', 0)}）"})
    items = _blocker_items(snap)
    ages = []
    for it in items:
        c = _d(it.get("created"))
        if c:
            ages.append((today - c).days)
    if ages:
        out.append({"label": "最老 Blocker 挂了", "value": f"{max(ages)} 天"})
    # 模块集中度：Top3 模块占了多少 BC
    agg = {}
    for it in (snap.get("unresolved_bc") or []):
        mod = it.get("module") or "未分类"
        agg[mod] = agg.get(mod, 0) + 1
    top = sorted(agg.items(), key=lambda kv: -kv[1])[:3]
    if top and top[0][1] >= MODULE_CONCENTRATION_MIN:
        out.append({"label": "BC 最集中的模块",
                    "value": "、".join(f"{m} {n}" for m, n in top)})
    if facts.get("fail_modules"):
        names = "、".join(m["module"] or "" for m in facts["fail_modules"][:3])
        out.append({"label": "FAIL 模块", "value": f"{facts['module_fail']} 个（{names}）"})
    return out


def _delivery(facts, key, today):
    """第四问：按当前收敛速率，Gate 那天能不能过。"""
    try:
        from services import forecast
        f = forecast.build(key, gate=facts.get("next_gate"), today=today)
    except Exception:
        logger.warning("[risk_brief] forecast 失败 %s", key, exc_info=True)
        f = None
    if not f:
        return {"impact": "unknown", "verdict": "no_data", "gate": None,
                "days_left": None, "text": "无预测数据"}
    verdict = f.get("verdict") or "no_data"
    impact = {"on_track": "on_track", "clear": "on_track",
              "slip": "at_risk", "impossible": "at_risk",
              "overdue": "at_risk"}.get(verdict, "unknown")
    gate = f.get("gate") or {}
    return {
        "impact": impact,
        "verdict": verdict,
        "gate": gate.get("name"),
        "days_left": gate.get("days_left"),
        "text": f.get("text") or "",
        "ratio": (f.get("blocker") or {}).get("ratio"),
        "predicted": (f.get("blocker") or {}).get("predicted"),
    }


def _deps(key, today):
    try:
        from services import dependencies
        s = dependencies.summary(key, today=today)
        return {"total": s.get("total"), "breached": s.get("breached"),
                "late": s.get("late"), "text": s.get("text") or "",
                "worst": (s.get("worst") or {}).get("name") or ""}
    except Exception:
        return None


def _commitment(key, today):
    try:
        from services import commitment
        s = commitment.summary(key, as_of=today.isoformat())
        return {"kept_rate": s.get("kept_rate"), "overdue": s.get("overdue"),
                "escalation_count": s.get("escalation_count"),
                "escalations": (s.get("escalations") or [])[:3]}
    except Exception:
        return None


def build(project_key, today=None, snap=None):
    """返回一张风险决策卡。任何异常都不外抛，最差返回 data_ok=False 的空卡。"""
    key = str(project_key or "").strip().upper()
    today = _d(today) or datetime.date.today()
    out = {
        "key": key, "project": key, "data_ok": False,
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "verdict": "Gray", "verdict_cn": "数据不足", "headline": "",
        "confidence": "low", "confidence_cn": "低",
        "snap_time": "", "snap_lag_hours": None,
        "q1": {"question": Q1, "summary": "", "risks": []},
        "q2": {"question": Q2, "summary": "", "facts": []},
        "q3": {"question": Q3, "summary": "", "owners": []},
        "q4": {"question": Q4, "summary": "", "impact": "unknown",
               "verdict": "no_data", "gate": None, "days_left": None, "text": ""},
        "actions": [], "dependencies": None, "commitment": None,
        "risk_total": 0, "high_count": 0,
    }
    if not key:
        return out

    snap = snap or _load_snapshot(key)
    if not snap:
        out["headline"] = "还没有这个项目的快照，先在查询里拉一次数据"
        return out

    facts = _facts(key, snap, today)
    out.update({
        "project": facts.get("project") or key,
        "snap_time": facts.get("snap_time") or "",
        "snap_lag_hours": facts.get("snap_lag_hours"),
        "data_ok": True,
    })

    # 判定层：结论 / 风险 / 动作，与日报同源
    try:
        from services import report_judgement
        j = report_judgement.assess(facts)
    except Exception:
        logger.warning("[risk_brief] assess 失败 %s", key, exc_info=True)
        j = None
    if j:
        out.update({
            "verdict": j.get("verdict") or "Gray",
            "verdict_cn": j.get("verdict_cn") or "数据不足",
            "headline": j.get("headline") or "",
            "confidence": j.get("confidence") or "low",
            "confidence_cn": j.get("confidence_cn") or "低",
            "risk_total": j.get("risk_total") or 0,
            "high_count": j.get("high_count") or 0,
            "actions": j.get("actions") or [],
        })
        out["q1"]["risks"] = j.get("risks") or []
        out["q1"]["summary"] = j.get("headline") or ""

    # 第二问：为什么
    ev = _q2_evidence(facts, snap, today)
    out["q2"]["facts"] = ev
    net = int(facts.get("net7") or 0)
    blocker = int(facts.get("blocker") or 0)
    if blocker and net > 0:
        out["q2"]["summary"] = f"缺陷在净增（近 7 日 +{net}），关闭速度跟不上新增，存量只会越滚越大"
    elif blocker:
        trend = f"，近 7 日净减 {-net}" if net < 0 else "，近 7 日基本持平"
        out["q2"]["summary"] = (f"还剩 {blocker} 个 Blocker{trend}；Blocker 清零是 Gate 的硬条件，"
                                f"现在的问题是存量清不到零，不是新增失控")
    elif facts.get("critical") or facts.get("bc_unresolved"):
        out["q2"]["summary"] = (f"没有 Blocker，但还有 {facts.get('critical', 0)} 个未解决 Critical、"
                                f"{facts.get('bc_unresolved', 0)} 条 BC，风险在缺陷密度而不是卡门项")
    else:
        out["q2"]["summary"] = "没有阻断性缺陷，风险主要来自进度兑现与外协依赖"

    # 第三问：谁处理
    owners = _owners(snap, today)
    out["q3"]["owners"] = owners
    if owners:
        top = owners[0]
        extra = f"，其中 Blocker {top['blocker']} 条" if top["blocker"] else ""
        out["q3"]["summary"] = (f"{len(owners)} 个经办人身上有未解决 BC，"
                                f"最重的是 {top['owner']}（{top['count']} 条{extra}，"
                                f"最老一条 {top['oldest_days']} 天）")
    else:
        out["q3"]["summary"] = "没有未解决的 BC 单，无需指派"

    # 第四问：是否影响交付
    d = _delivery(facts, key, today)
    out["q4"].update(d)
    if d["impact"] == "at_risk":
        out["q4"]["summary"] = d.get("text") or "按当前速率过不了 Gate"
    elif d["impact"] == "on_track":
        out["q4"]["summary"] = d.get("text") or "按当前速率可以过 Gate"
    else:
        out["q4"]["summary"] = d.get("text") or "没有 Gate 或历史样本不足，无法判断"

    out["dependencies"] = _deps(key, today)
    out["commitment"] = _commitment(key, today)
    return out


def render_lines(card):
    """日报 / 周报用：把四问渲染成 markdown 行，和页面同一份结论。"""
    if not card or not card.get("data_ok"):
        return []
    lines = []
    q1 = card.get("q1") or {}
    q2 = card.get("q2") or {}
    q3 = card.get("q3") or {}
    q4 = card.get("q4") or {}
    lines.append(f"**{Q1}** {q1.get('summary') or '—'}")
    lines.append("")
    for i, r in enumerate((q1.get("risks") or [])[:3], 1):
        ev = f"（证据：{r['evidence']}）" if r.get("evidence") else ""
        lines.append(f"{i}. {r.get('title')} — {r.get('detail')}{ev}")
    lines.append("")
    if q2.get("facts"):
        lines.append(f"**{Q2}** " + "；".join(f"{x['label']} {x['value']}" for x in q2["facts"]))
        lines.append("")
    lines.append(f"**{Q3}** {q3.get('summary') or '—'}")
    lines.append("")
    lines.append(f"**{Q4}** {q4.get('summary') or '—'}")
    lines.append("")
    return lines