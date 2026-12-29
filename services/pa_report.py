# -*- coding: utf-8 -*-
"""项目报告域（V10.0 P4 拆分自 services/project_assistant.py）。

职责：日报/周报生成、SVG 趋势图、报告写入牛马笔记。
行为不变；原来 `services.project_assistant` 的同名函数从这里重新导出。
"""
import os
import json
import re
import time
import logging
import datetime
import html as _html

from services.pa_snapshot import load_snapshot, _load_module_rows, UPLOAD_DIR
from services.pa_common import _is_functional_issue, _is_ios_module
from services.pa_config import (
    get_project_dev_stage, get_project_milestones, _datetime_str_to_date,
)
from services.snapshot_contract import assert_report_structure
from services.data_quality import check_snapshot, insert_notice
from services.health_score import health_score
from services import snapshot_history
from services import ebl_data
from services import report_judgement
from services import forecast
from services import dependencies
from services import stability
from services.plan_schedule import get_plan_schedule, get_plan_detail

NA_TEXT = "Not Available"
STALE_DAYS = 30          # 未解决 BC 超过该天数记为 stale
BASELINE_MAX_GAP = 7     # 历史基线最多回退 7 天，再久不冒充「昨日」

logger = logging.getLogger(__name__)

_TABLE_ROW_RE = re.compile(r'^\s*\|.*\|\s*$')


def _default_reporter(user_id=1):
    """汇报人默认取登录用户名；取不到时用中性称呼，不再写死任何人名。"""
    try:
        from db.users import get_user_by_id
        user = get_user_by_id(user_id) or {}
        for field in ("name", "username", "nickname"):
            value = str(user.get(field) or "").strip()
            if value:
                return value
    except Exception as e:
        logger.debug("读取汇报人失败: %s", e)
    return "项目负责人"


def normalize_md_tables(md):
    """修正 Markdown 表格两侧的空行，保证前端/邮件能渲染成表格。

    Python-Markdown 的 tables 扩展要求表格前必须有空行：`**共 N 项。**` 紧接
    `| 优先级 | ... |` 时，整张表会被当作普通段落，页面就显示成一堆 `| a | b |`
    的裸文本（表格块中间的空行同样会断表）。日报、周报统一在输出前过一遍。
    """
    out, in_table, pending_blank = [], False, False

    def _blank():
        if out and out[-1].strip():
            out.append('')

    for line in (md or '').split('\n'):
        is_row = bool(_TABLE_ROW_RE.match(line))
        if pending_blank:
            pending_blank = False
            if is_row and in_table:
                pass                    # 表格内部的空行：丢弃，否则断表
            else:
                _blank()
                if not is_row:
                    in_table = False
        if is_row:
            if not in_table:
                _blank()                # 表格前补空行
                in_table = True
            out.append(line)
        elif line.strip() == '':
            pending_blank = True
        else:
            if in_table:
                in_table = False
                _blank()                # 表格后补空行
            out.append(line)
    if pending_blank:
        out.append('')
    return '\n'.join(out)


def _record_action_ledger(project_key, actions, report_date, modules,
                          unresolved_bc, functional_blockers):
    """把本次 action 写入台账，并返回连续性统计与每条 action 的展示状态。"""
    try:
        from db import report_actions
        open_ids = {str(it.get('id')) for it in unresolved_bc if it.get('id')}
        for m in modules:
            for it in (m.get('top_list') or []):
                if it.get('id') and it.get('status') not in ('Resolved', 'Closed'):
                    open_ids.add(str(it.get('id')))
        pass_modules = {str(m.get('module')) for m in modules
                        if str(m.get('status', '')).upper() == 'PASS'}
        stats = report_actions.record_report_actions(
            project_key, actions, report_date,
            open_issue_ids=open_ids,
            pass_modules=pass_modules,
            functional_count=len(functional_blockers or []),
        )
        rows = {r['action_key']: r for r in report_actions.list_actions(project_key)}
        current_keys = [a.get('key') for a in actions if a.get('key')]
        status_map = {}
        first_map = {}
        for key in current_keys:
            row = rows.get(key)
            if not row:
                continue
            first_map[key] = row.get('first_seen') or '-'
            if row.get('due') and str(row['due']) < report_date:
                status_map[key] = 'overdue'
            elif str(row.get('first_seen') or '') == report_date:
                status_map[key] = 'new'
            else:
                status_map[key] = 'carried'
        cleared = report_actions.list_cleared(project_key, stats.get('prior_date') or report_date) \
            if stats.get('prior_date') else []
        stats['status'] = status_map
        stats['first_seen'] = first_map
        stats['cleared_rows'] = cleared
        return stats
    except Exception as exc:
        logger.warning('行动台账写入失败（%s）：%s', project_key, exc)
        return None


# 日报 / 周报的结构契约：六段固定，顺序固定（路线图 10.0 · P1）
DAILY_REPORT_SECTIONS = (
    '### 1. 执行摘要',
    '### 2. 关键问题',
    '### 3. 行动项与待决策',
    '### 4. 里程碑就绪',
    '### 5. 项目进展',
    '### 6. 质量指标与趋势',
    '### 7. 附录',
)
# EBL / bring up 只作为第 5 节下的子节，不再改变后续章节号。
# 这样 Santos、Arceau lite 以及无专项数据的项目，章节骨架一致，可直接横向对比。
DAILY_REPORT_SECTIONS_WITH_EBL = (
    '### 1. 执行摘要',
    '### 2. 关键问题',
    '### 3. 行动项与待决策',
    '### 4. 里程碑就绪',
    '### 5. 项目进展',
    '### 6. 质量指标与趋势',
    '### 7. 附录',
)
# 有任务型 bring up 计划的项目在里程碑之后增加「项目进展」中的 bring up 子节。
DAILY_REPORT_SECTIONS_WITH_BRINGUP = (
    '### 1. 执行摘要',
    '### 2. 关键问题',
    '### 3. 行动项与待决策',
    '### 4. 里程碑就绪',
    '### 5. 项目进展',
    '### 6. 质量指标与趋势',
    '### 7. 附录',
)
DAILY_REPORT_SECTIONS_WITH_BRINGUP_EBL = (
    '### 1. 执行摘要',
    '### 2. 关键问题',
    '### 3. 行动项与待决策',
    '### 4. 里程碑就绪',
    '### 5. 项目进展',
    '### 6. 质量指标与趋势',
    '### 7. 附录',
)
WEEKLY_REPORT_SECTIONS = (
    '## 一、执行摘要',
    '## 二、关键问题',
    '## 三、行动项与决策',
    '## 四、里程碑就绪',
    '## 五、质量指标',
    '## 六、附录',
)


# ============================ 项目日报生成 ============================
def _generate_svg_line_chart(dates, series_data, title="", width=600, height=250):
    """生成精致的数据卡片图表（邮件100%兼容）"""
    if not dates or not series_data:
        return ""
    
    all_values = []
    for s in series_data:
        all_values.extend(s["data"])
    max_val = max(all_values) if all_values else 1
    if max_val == 0:
        max_val = 1
    
    n_days = len(dates)
    
    html = []
    html.append('<div style="background:#1f2937;border-radius:10px;padding:16px;margin:12px 0;border:1px solid #374151;">')
    
    # 标题
    html.append(f'<div style="font-size:13px;font-weight:600;color:#f9fafb;margin-bottom:12px;">{title}</div>')
    
    # 数据网格
    html.append('<table style="width:100%;border-collapse:collapse;">')
    
    # 表头
    html.append('<tr style="border-bottom:1px solid #374151;">')
    html.append('<td style="padding:6px 4px;font-size:11px;color:#9CA3AF;width:50px;">日期</td>')
    for s in series_data:
        name = s.get("name", "")
        color = s.get("color", "#8B5CF6")
        html.append(f'<td style="padding:6px 8px;font-size:11px;color:{color};font-weight:500;">{name}</td>')
    html.append('</tr>')
    
    # 数据行
    for day_idx in range(n_days):
        date = dates[day_idx]
        short_date = date[5:] if len(date) >= 10 else date
        
        bg_color = "#1f2937" if day_idx % 2 == 0 else "#111827"
        html.append(f'<tr style="background:{bg_color};">')
        html.append(f'<td style="padding:8px 4px;font-size:12px;color:#D1D5DB;">{short_date}</td>')
        
        for s in series_data:
            color = s.get("color", "#8B5CF6")
            val = s["data"][day_idx]
            
            bar_width = int(50 * val / max_val)
            if bar_width < 2 and val > 0:
                bar_width = 2
            
            html.append('<td style="padding:8px;">')
            html.append('<table style="border-collapse:collapse;"><tr>')
            html.append(f'<td style="background:{color};height:8px;width:{bar_width}px;border-radius:2px;"></td>')
            html.append(f'<td style="padding-left:6px;font-size:12px;font-weight:600;color:#f9fafb;">{val}</td>')
            html.append('</tr></table>')
            html.append('</td>')
        
        html.append('</tr>')
    
    html.append('</table>')
    html.append('</div>')
    
    return "".join(html)


def _sv_date(value):
    """把 generated_at / created 一类的字符串切成 date；失败返回 None。"""
    raw = str(value or '').strip()[:10]
    try:
        return datetime.date.fromisoformat(raw)
    except Exception:
        return None


def _shift_day(day, delta_days):
    if not day:
        return None
    return (day + datetime.timedelta(days=delta_days)).isoformat()


def _daily_sums(daily_stats, days=7):
    items = [d for d in (daily_stats or []) if isinstance(d, dict)][-days:]
    return (sum(int(d.get("new_count", d.get("new", 0)) or 0) for d in items),
            sum(int(d.get("resolved_count", d.get("resolved", 0)) or 0) for d in items))


def _trend_window(daily_stats, unresolved, days=7):
    """按日统计反推窗口首日存量，返回 (净变化, 新增合计, 解决合计)。

    净变化口径统一为「窗口末存量 - 窗口首存量」；新增/解决只作为流量解释，
    不再用解决-新增冒充存量净变化，避免符号和口径打架。
    """
    items = [d for d in (daily_stats or []) if isinstance(d, dict)][-days:]
    if len(items) < 2:
        return None, 0, 0
    vals = [0] * len(items)
    vals[-1] = int(unresolved or 0)
    for i in range(len(items) - 2, -1, -1):
        nxt = items[i + 1]
        vals[i] = vals[i + 1] - int(nxt.get("new_count", 0) or 0) + int(nxt.get("resolved_count", 0) or 0)
        vals[i] = max(0, vals[i])
    added = sum(int(d.get("new_count", 0) or 0) for d in items)
    resolved = sum(int(d.get("resolved_count", 0) or 0) for d in items)
    return vals[-1] - vals[0], added, resolved


def _unresolved_bugs(snap):
    """从快照指向的 CSV 里取未解决 Bug 明细；CSV 不可用时返回 []。

    报告里 Blocker 只覆盖 BC，样本量很小时（如 Arceau lite 仅 1 条 Bug），
    仍需把唯一未解决 Bug 的 ID/标题/模块/负责人说清楚，不能只给空表。
    """
    file_id = (snap or {}).get("csv_file_id") or ""
    if not file_id:
        return []
    path = os.path.join(UPLOAD_DIR, "excel_%s.csv" % file_id)
    if not os.path.exists(path):
        return []
    table = _load_module_rows(path) or {}
    rows = [r for group in table.values() for r in group if r.get("id")]
    rows.sort(key=lambda r: (str(r.get("created") or ""), str(r.get("id") or "")))
    return rows


def _age_days(created, snap_day):
    c = _sv_date(created)
    d = _sv_date(snap_day)
    if not c or not d:
        return None
    return max(0, (d - c).days)


def _stale_items(snap, ref_day=None):
    """未解决 BC 中创建超过 STALE_DAYS 天的条目，按天数倒序。"""
    day = ref_day or _sv_date((snap or {}).get("generated_at"))
    if not day:
        return []
    out = []
    for it in (snap or {}).get("unresolved_bc") or []:
        created = _sv_date(it.get("created"))
        if not created:
            continue
        age = (day - created).days
        if age > STALE_DAYS:
            out.append({"id": it.get("id", ""), "module": it.get("module", ""),
                        "sev": it.get("sev", ""), "days": age})
    out.sort(key=lambda x: -x["days"])
    return out


def _snap_metrics(snap):
    """报告里所有对比口径的唯一取数入口：健康分 + 关键计数 + reopen/stale。"""
    snap = snap or {}
    stats = snap.get("stats", {}) or {}
    sev = snap.get("severity_totals", {}) or {}
    score, detail = health_score(snap)

    total = int(stats.get("total", 0) or 0)
    unresolved = int(stats.get("unresolved", 0) or 0)
    bc = int(stats.get("bc_unresolved", 0) or 0)
    fail = int(stats.get("fail", 0) or 0)
    pass_n = int(stats.get("pass", 0) or 0)
    modules_n = fail + pass_n

    blocker = int(detail.get("blocker_count", 0) or 0)
    critical = int((sev.get("critical") or {}).get("total", 0) or 0) - \
        int((sev.get("critical") or {}).get("resolved", 0) or 0)
    if not sev.get("critical"):
        # 兼容 v10.3.2 之前的历史归档：那时没有 severity_totals，只有 summary 的计数
        summary = snap.get("summary") or {}
        critical = int(summary.get("critical_total", 0) or 0) - \
            int(summary.get("critical_resolved", 0) or 0)
    if not critical:
        critical = int((snap.get("unresolved_severity_counts") or {}).get("critical", 0) or 0)
    critical = max(0, critical)

    reopen = 0
    status_counts = snap.get("unresolved_status_counts") or \
        (snap.get("summary") or {}).get("unresolved_status_dist") or {}
    for k, v in status_counts.items():
        if "reopen" in str(k).lower():
            reopen += int(v or 0)

    stale = _stale_items(snap)
    today_new, today_resolved = _daily_sums(snap.get("daily_stats"), 1)
    added7, resolved7 = _daily_sums(snap.get("daily_stats"), 7)
    net7, _, _ = _trend_window(snap.get("daily_stats"), unresolved, 7)

    return {
        "score": score, "label": "Green" if score >= 80 else ("Yellow" if score >= 60 else "Red"),
        "total": total, "unresolved": unresolved, "bc": bc,
        "fail": fail, "pass": pass_n, "modules": modules_n,
        "blocker": blocker, "critical": critical, "reopen": reopen,
        "stale": len(stale), "stale_items": stale,
        "resolve_rate": round((total - unresolved) / max(total, 1) * 100, 1),
        "pass_rate": round(pass_n / max(modules_n, 1) * 100, 1),
        "today_new": today_new, "today_resolved": today_resolved,
        "added7": added7, "resolved7": resolved7, "net7": net7,
    }


def _load_baseline(project_key, snap, lookback_days=1, max_gap_days=BASELINE_MAX_GAP):
    """取报告对比基线：快照日前 N 天，最远比目标日再回退 max_gap_days 天。

    日报 lookback_days=1（昨日）；周报 lookback_days=7（上周同日，WoW）。
    周报不能复用日报的昨日基线，否则「近 7 天」的 Change 实际是日环比。

    返回 dict：available / day / target_day / snap / gap_days / lookback_days /
              reason / coverage_days。
    """
    day = _sv_date((snap or {}).get("generated_at"))
    if day is None:
        return {"available": False, "day": None, "target_day": None, "snap": None,
                "reason": "Snapshot has no valid generated_at", "coverage_days": 0,
                "lookback_days": lookback_days}
    try:
        coverage = len(snapshot_history.list_history(project_key))
    except Exception as e:
        logger.warning("读取快照历史失败 %s: %s", project_key, e)
        coverage = 0
    if coverage < 2:
        return {"available": False, "day": None, "target_day": None, "snap": None,
                "reason": "Fewer than 2 archived snapshots", "coverage_days": coverage,
                "lookback_days": lookback_days}

    target = _shift_day(day, -lookback_days)
    base_day, base_snap = snapshot_history.load_latest_before(project_key, target)
    if not base_snap:
        return {"available": False, "day": None, "target_day": target, "snap": None,
                "reason": "No archived snapshot before the target baseline date",
                "coverage_days": coverage, "lookback_days": lookback_days}
    bd = _sv_date(base_day)
    target_date = _sv_date(target)
    # gap 是「基线比目标日还老多少」，而不是「基线离报告日多少天」。
    gap = (target_date - bd).days if (bd and target_date) else 999
    if gap > max_gap_days:
        return {"available": False, "day": base_day, "target_day": target, "snap": base_snap,
                "reason": f"Latest baseline {base_day} is {gap} days before target {target} (> {max_gap_days})",
                "coverage_days": coverage, "lookback_days": lookback_days}
    return {"available": True, "day": base_day, "target_day": target, "snap": base_snap,
            "reason": "", "gap_days": gap, "coverage_days": coverage,
            "lookback_days": lookback_days}


def _delta(cur, prev):
    if prev is None:
        return None
    return round(float(cur) - float(prev), 1)


def _trend(delta, higher_is_better=False):
    if delta is None:
        return NA_TEXT
    if abs(delta) < 0.05:
        return "Stable"
    good = delta > 0 if higher_is_better else delta < 0
    return "Improving" if good else "Worsening"


def _signed(value, suffix=""):
    if value is None:
        return NA_TEXT
    return f"{value:+g}{suffix}"


def _shorten_title(text, limit=55):
    """按词边界缩短英文标题，中文按字符截断；不把单词切成两半。"""
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(s) <= limit:
        return s
    window = s[:limit + 1]
    if " " in window:
        cut = window.rsplit(" ", 1)[0].rstrip(" ,;:-")
        if len(cut) >= int(limit * 0.6):
            return cut + "…"
    return s[:limit].rstrip(" ,;:-") + "…"


def _business_day_after(start_date, days):
    """从 start_date 起顺延 N 个工作日，用于给行动项一个可执行的建议截止日。"""
    try:
        d = _datetime_str_to_date(str(start_date)) or datetime.date.today()
    except Exception:
        d = datetime.date.today()
    added = 0
    while added < max(int(days), 0):
        d += datetime.timedelta(days=1)
        if d.weekday() < 5:
            added += 1
    return d.strftime("%Y-%m-%d")


def _business_day_before(end_date, days):
    """从 end_date 往前推 N 个工作日，用于把动作/决策压到 gate 之前。"""
    try:
        d = _datetime_str_to_date(str(end_date)) or datetime.date.today()
    except Exception:
        d = datetime.date.today()
    removed = 0
    while removed < max(int(days), 0):
        d -= datetime.timedelta(days=1)
        if d.weekday() < 5:
            removed += 1
    return d.strftime("%Y-%m-%d")


def _business_days_between(start_date, end_date):
    """start_date 之后到 end_date（含）之间的工作日数。"""
    try:
        s = _datetime_str_to_date(str(start_date))
        e = _datetime_str_to_date(str(end_date))
    except Exception:
        return None
    if not s or not e or e < s:
        return None
    n, d = 0, s
    while d < e:
        d += datetime.timedelta(days=1)
        if d.weekday() < 5:
            n += 1
    return n



def _archive_has_no_created(snap):
    """旧归档的 unresolved_bc 没有 created 字段，stale 无法回算，需要明说。"""
    items = (snap or {}).get("unresolved_bc") or []
    if not items:
        return False
    return not any(str(i.get("created") or "").strip() for i in items if isinstance(i, dict))


def _phase_progress(project_key, today_day=None, phases=("CP0", "CP1", "CP2")):
    """从计划库里取该项目的阶段特性计划（按 category=CP0/CP1/CP2 分组）。

    判定规则：某个 category 下至少 3 个非里程碑节点才算「特性清单」，
    单个阶段里程碑节点不会被误当成特性。签收只看 cwvDate（集成签收列）。
    """
    key = str(project_key or "").strip().upper()
    if not key:
        return {}
    try:
        from services.plan_schedule import _load_plans
        plans = _load_plans(1)
    except Exception as e:  # 计划库不可用不应影响日报主体
        logger.debug('阶段进展读取失败: %s', e)
        return {}
    ref_day = today_day or datetime.date.today()
    out = {}
    for plan in plans:
        if str(plan.get("project_key") or "").upper() != key:
            continue
        grouped = {}
        gates = {}
        for node in plan.get("nodes") or []:
            if not isinstance(node, dict):
                continue
            cat = str(node.get("category") or "").strip().upper()
            if cat not in phases:
                continue
            if node.get("isMilestone"):
                gate_day = _datetime_str_to_date(node.get("planDate") or node.get("date"))
                if gate_day:
                    gates[cat] = gate_day
                continue
            grouped.setdefault(cat, []).append(node)
        for cat, items in grouped.items():
            if len(items) < 3 or cat in out:
                continue
            signed = [n for n in items if str(n.get("cwvDate") or "")[:10]]
            opened = [n for n in items if not str(n.get("cwvDate") or "")[:10]]
            opened.sort(key=lambda n: str(n.get("planDate") or n.get("date") or "9999"))
            overdue = [n for n in opened
                       if (_datetime_str_to_date(n.get("planDate") or n.get("date")) or datetime.date.max) < ref_day]
            # 签收了但晚于计划日：生成器里标「已延期」，日报摘要同步给个数
            late = []
            for n in signed:
                _pd = _datetime_str_to_date(n.get("planDate") or n.get("date"))
                _cd = _datetime_str_to_date(n.get("cwvDate"))
                if _pd and _cd and _cd > _pd:
                    late.append(n)
            gate = gates.get(cat)
            if not gate:
                plan_days = [_datetime_str_to_date(n.get("planDate") or n.get("date")) for n in items]
                plan_days = [d for d in plan_days if d]
                gate = max(plan_days) if plan_days else None
            out[cat] = {
                "phase": cat,
                "plan_name": plan.get("name") or "",
                "gate": gate,
                "gate_days": (gate - ref_day).days if gate else None,
                "total": len(items),
                "signed": signed,
                "open": opened,
                "overdue": overdue,
                "late": late,
                "next": opened[0] if opened else None,
                "pct": round(len(signed) / max(len(items), 1) * 100),
            }
    return out


# 测试/占位单：这类单据对交付没有工程含义，一旦进入日报就会把「关键问题」「第一优先关闭
# 缺陷」和质量结论全部带偏。只按标题特征识别，宁可漏判也不误伤正常缺陷。
_NOISE_TITLE_MARKERS = ("[test]", "自动建单验证", "可删除", "测试用单", "占位单")


def _is_noise_issue(item):
    """判断一条 CR 是否为测试/占位单（不参与评分、关键问题与行动项）。"""
    title = str((item or {}).get("title") or "").strip().lower()
    if not title:
        return False
    return any(marker in title for marker in _NOISE_TITLE_MARKERS)


def _node_model_vendor(node):
    """从 bring up 节点的 note 里取出型号与厂商，供器件级进展表使用。"""
    note = str((node or {}).get("note") or "")
    model = vendor = ""
    for part in note.replace("|", "｜").split("｜"):
        part = part.strip()
        if part.startswith("型号"):
            model = part[2:].strip(" ：:")
        elif part.startswith("厂商"):
            vendor = part[2:].strip(" ：:")
    if not vendor:
        vendor = str((node or {}).get("owner") or "")
    return model or "—", vendor or "—"


def _plan_milestone_rows(project_key):
    """合并该项目全部计划里的里程碑节点，用于第 4 节与「下一个 Gate」判断。

    Feature Dev Plan 的阶段节点在 5.x 里逐条展开特性签收，这里跳过，
    避免 CP0/CP1/CP2 在同一份日报里出现两套口径。
    """
    key = str(project_key or "").strip().upper()
    if not key:
        return []
    try:
        from services.plan_schedule import _load_plans, _to_date
        plans = _load_plans(1)
    except Exception as e:  # 计划库不可用不应影响日报主体
        logger.debug('计划库里程碑读取失败: %s', e)
        return []
    rows = []
    for plan in plans:
        if str(plan.get("project_key") or "").strip().upper() != key:
            continue
        plan_name = str(plan.get("name") or "")
        low = plan_name.lower()
        if "feature" in low or "特性" in plan_name:
            continue
        for pos, node in enumerate(plan.get("nodes") or []):
            if not isinstance(node, dict) or not node.get("isMilestone"):
                continue
            rows.append({
                "plan": plan_name,
                "name": str(node.get("name") or "").strip(),
                "category": str(node.get("category") or "").strip(),
                "date": _to_date(node.get("date") or node.get("planDate")),
                "status": str(node.get("status") or "").strip().lower(),
                "index": int(node.get("index") if node.get("index") is not None else pos),
            })
    # 跨计划去重：bring up 计划的「收尾」与 Device SW 计划的「Bring up finish」是同一天
    _alias = {"收尾": "finish"}
    seen, out = set(), []
    for row in sorted(rows, key=lambda r: (r["date"] or datetime.date.max, r["index"])):
        name_key = row["name"].lower()
        for _src, _dst in _alias.items():
            name_key = name_key.replace(_src, _dst)
        dedupe = (name_key, row["date"])
        if dedupe in seen:
            continue
        seen.add(dedupe)
        out.append(row)
    return out


def _gate_gap_text(days):
    """把「距 Gate 天数」写成中文，避免 +0 / -1 这种反直觉符号。"""
    if days is None:
        return "—"
    if days < 0:
        return f"逾期 {abs(days)} 天"
    if days == 0:
        return "今天到期"
    return f"剩 {days} 天"


def _generate_daily_bug_svg(daily_stats, days=14, width=720, height=240,
                           title="Bug 每日新增 vs 已解决（仅 Bug）"):
    """日报用的每日新增/解决折线图（内联 SVG，Markdown/HTML 渲染器直接可读）。

    只读取快照里的 Bug 单统计（daily_stats 已按 Bug 单过滤），所以曲线与
    日报里的 Bug 总数、未解决数同源。
    """
    data = [d for d in (daily_stats or []) if isinstance(d, dict)][-days:]
    if len(data) < 2:
        return ""

    dates = [str(d.get('date', '')) for d in data]
    new_vals = [int(d.get('new_count', d.get('new', 0)) or 0) for d in data]
    res_vals = [int(d.get('resolved_count', d.get('resolved', 0)) or 0) for d in data]
    max_val = max(new_vals + res_vals + [1])

    pad_l, pad_r, pad_t, pad_b = 46, 18, 40, 34
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b
    n = len(data)
    step = plot_w / max(n - 1, 1)

    def points(vals):
        pts = []
        for i, v in enumerate(vals):
            x = pad_l + step * i
            y = pad_t + plot_h - (v / max_val) * plot_h
            pts.append((round(x, 1), round(y, 1)))
        return pts

    new_pts = points(new_vals)
    res_pts = points(res_vals)

    def poly(pts):
        return ' '.join(f'{x},{y}' for x, y in pts)

    def circles(pts, color, val, offset=0):
        x, y = pts[-1]
        return (f'<circle cx="{x}" cy="{y}" r="3.2" fill="{color}"/>'
                f'<text x="{x}" y="{y - 7 + offset}" text-anchor="middle" font-size="11" '
                f'font-family="-apple-system,Segoe UI,Roboto,sans-serif" fill="{color}">{val}</text>')

    grid = []
    for i in range(4):
        v = round(max_val * i / 3, 1)
        y = pad_t + plot_h - (v / max_val) * plot_h
        grid.append(
            f'<line x1="{pad_l}" y1="{round(y, 1)}" x2="{width - pad_r}" y2="{round(y, 1)}" '
            f'stroke="currentColor" stroke-opacity="0.12" stroke-width="1"/>'
            f'<text x="{pad_l - 8}" y="{round(y + 3.5, 1)}" text-anchor="end" font-size="10" '
            f'font-family="-apple-system,Segoe UI,Roboto,sans-serif" fill="currentColor" fill-opacity="0.55">{int(v)}</text>')

    xlabels = []
    every = 2 if n <= 8 else (3 if n <= 20 else 5)
    for i, d in enumerate(dates):
        if i % every and i != n - 1:
            continue
        x = pad_l + step * i
        xlabels.append(
            f'<text x="{round(x, 1)}" y="{height - 12}" text-anchor="middle" font-size="10" '
            f'font-family="-apple-system,Segoe UI,Roboto,sans-serif" fill="currentColor" fill-opacity="0.55">{d[5:] if len(d) >= 10 else d}</text>')

    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'role="img" aria-label="{title}" '
        f'style="display:block;width:100%;max-width:{width}px;height:auto;margin:18px 0 4px;">'
        f'<text x="{pad_l}" y="22" font-size="13" font-weight="600" '
        f'font-family="-apple-system,Segoe UI,Roboto,sans-serif" fill="currentColor">{title}</text>'
        f'<circle cx="{width - 172}" cy="18" r="4" fill="#0071e3"/>'
        f'<text x="{width - 162}" y="22" font-size="11" font-family="-apple-system,Segoe UI,Roboto,sans-serif" fill="currentColor" fill-opacity="0.65">新增</text>'
        f'<circle cx="{width - 108}" cy="18" r="4" fill="#16a34a"/>'
        f'<text x="{width - 98}" y="22" font-size="11" font-family="-apple-system,Segoe UI,Roboto,sans-serif" fill="currentColor" fill-opacity="0.65">已解决</text>'
        + ''.join(grid)
        + f'<polyline points="{poly(new_pts)}" fill="none" stroke="#0071e3" stroke-width="2" stroke-linejoin="round"/>'
        + f'<polyline points="{poly(res_pts)}" fill="none" stroke="#16a34a" stroke-width="2" stroke-linejoin="round"/>'
        + circles(new_pts, '#0071e3', new_vals[-1])
        + circles(res_pts, '#16a34a', res_vals[-1],
                  offset=14 if new_vals[-1] == res_vals[-1] else 0)
        + ''.join(xlabels)
        + '</svg>'
    )
    return svg


def _png_font(size, bold=False):
    """邮件 PNG 用字体：优先中文字体，缺失时退回 Arial / PIL 默认字体。"""
    from PIL import ImageFont
    candidates = (
        ('msyhbd.ttc', 'msyh.ttc', 'simhei.ttf') if bold
        else ('msyh.ttc', 'simhei.ttf')
    )
    candidates += (('arialbd.ttf', 'arial.ttf') if bold else ('arial.ttf',))
    for name in candidates:
        try:
            return ImageFont.truetype(name, size)
        except Exception:
            logger.warning("[silent] _png_font 忽略异常", exc_info=True)
            continue
    try:
        return ImageFont.truetype('DejaVuSans-Bold.ttf' if bold else 'DejaVuSans.ttf', size)
    except Exception:
        return ImageFont.load_default()


def _generate_daily_bug_png(daily_stats, days=14, width=720, height=240,
                           title="Bug 每日新增 vs 已解决（仅 Bug）"):
    """日报/周报邮件用的 PNG 折线图。

    邮件客户端（尤其 Outlook 桌面端）不渲染内联 SVG，因此邮件正文使用
    CID 内嵌的本图；牛马笔记与 Markdown 仍保留矢量 SVG。
    """
    import io
    from PIL import Image, ImageDraw

    data = [d for d in (daily_stats or []) if isinstance(d, dict)][-days:]
    if len(data) < 2:
        return b""

    dates = [str(d.get("date", "")) for d in data]
    new_vals = [int(d.get("new_count", d.get("new", 0)) or 0) for d in data]
    res_vals = [int(d.get("resolved_count", d.get("resolved", 0)) or 0) for d in data]
    max_val = max(new_vals + res_vals + [1])

    scale = 2
    w, h = width * scale, height * scale
    pad_l, pad_r, pad_t, pad_b = 46 * scale, 18 * scale, 40 * scale, 34 * scale
    plot_w, plot_h = w - pad_l - pad_r, h - pad_t - pad_b
    n = len(data)
    step = plot_w / max(n - 1, 1)

    img = Image.new("RGB", (w, h), (255, 255, 255))
    draw = ImageDraw.Draw(img)
    text, muted = (29, 29, 31), (110, 110, 115)
    blue, green = (0, 113, 227), (22, 163, 74)

    title_font = _png_font(26, bold=True)
    axis_font = _png_font(19)
    value_font = _png_font(21, bold=True)

    draw.text((pad_l, 10 * scale), title, font=title_font, fill=text)
    lx = w - 172 * scale
    draw.ellipse((lx - 8, 26, lx + 8, 42), fill=blue)
    draw.text((lx + 18, 20 * scale), "新增", font=axis_font, fill=muted)
    lx2 = w - 108 * scale
    draw.ellipse((lx2 - 8, 26, lx2 + 8, 42), fill=green)
    draw.text((lx2 + 18, 20 * scale), "已解决", font=axis_font, fill=muted)

    def points(vals):
        return [(pad_l + step * i, pad_t + plot_h - (v / max_val) * plot_h)
                for i, v in enumerate(vals)]

    new_pts, res_pts = points(new_vals), points(res_vals)

    for i in range(4):
        v = round(max_val * i / 3, 1)
        y = pad_t + plot_h - (v / max_val) * plot_h
        draw.line((pad_l, y, w - pad_r, y), fill=(232, 232, 237), width=2)
        draw.text((pad_l - 10 * scale, y), str(int(v)), font=axis_font,
                  fill=muted, anchor="rm")

    draw.line(new_pts, fill=blue, width=4, joint="curve")
    draw.line(res_pts, fill=green, width=4, joint="curve")

    for pts, vals, color in ((new_pts, new_vals, blue), (res_pts, res_vals, green)):
        x, y = pts[-1]
        draw.ellipse((x - 7, y - 7, x + 7, y + 7), fill=color)
        same = new_vals[-1] == res_vals[-1]
        if color == green and same:
            draw.text((x, y + 9), str(vals[-1]), font=value_font, fill=color,
                      anchor="mt")
        else:
            draw.text((x, y - 18), str(vals[-1]), font=value_font, fill=color,
                      anchor="ms")

    every = 2 if n <= 8 else (3 if n <= 20 else 5)
    for i, d in enumerate(dates):
        if i % every and i != n - 1:
            continue
        x = pad_l + step * i
        label = d[5:] if len(d) >= 10 else d
        draw.text((x, h - 14 * scale), label, font=axis_font, fill=muted,
                  anchor="ms")

    img = img.resize((width, height), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def generate_bug_trend_png(project_key):
    """按项目快照生成邮件用 Bug 趋势 PNG；数据不足时返回空 bytes。"""
    snap = load_snapshot(project_key) or {}
    daily = snap.get("daily_stats", [])
    days = 30 if len([d for d in daily if isinstance(d, dict)]) >= 30 else 14
    return _generate_daily_bug_png(
        daily, days=days,
        title=f"Bug 每日新增 vs 已解决（仅 Bug，近 {days} 天）")


def generate_daily_report(project_key, reporter="", chart_format="svg", snap=None,
                          include_mail_intel=False, email_view=False):
    """基于项目状态快照生成项目日报，返回 Markdown 正文与错误信息。

    拆成「数据准备 _daily_prepare」+「正文渲染 _render_daily」两段，输出与结构契约保持不变。
    include_mail_intel=True 时在 5.x 追加「邮件同步的项目进展」（v13.12.1，正常保存/定时任务开启，
    默认关闭以保持纯快照单测快速、可复现）。
    email_view=True 时返回给管理层邮件用的 1 分钟决策简报（不改变牛马笔记里的完整日报）。
    """
    ctx, err = _daily_prepare(project_key, reporter, chart_format, snap,
                              include_mail_intel=include_mail_intel)
    if err:
        return None, err
    if email_view:
        return _render_daily_email(ctx), None
    md = _render_daily(ctx)
    # v13.8.0：近 7 天计划库节点改期 / 增删作为附录附在日报末尾（不改变既有章节编号）
    try:
        from services import plan_diff
        project_name = str((snap or {}).get("project_name") or project_key or "").strip()
        changes = plan_diff.recent_changes(1, days=7, scope=project_name) if project_name else []
        if changes:
            md = (md.rstrip() + "\n\n### 附：计划变更（近 7 天）\n\n"
                  + plan_diff.format_changes_markdown(changes, limit=6) + "\n")
    except Exception as _exc:
        logger.debug('日报追加计划变更失败: %s', _exc)
    return md, None


def _daily_prepare(project_key, reporter="", chart_format="svg", snap=None, include_mail_intel=False):
    """基于项目状态快照生成项目日报，返回Markdown格式的日报内容。

    日报正文不放折线图；chart_format 保留仅为兼容既有调用方
    （save_daily_report_to_notes 仍会传 "png"），不再影响正文。
    """
    import datetime
    if snap is None:
        snap = load_snapshot(project_key)
    if not snap:
        return None, "项目状态尚未生成，请先生成项目状态"

    today = datetime.datetime.now().strftime("%Y-%m-%d")
    # 正文数据时间一律取快照的 generated_at，保证"报告数据时间 == 快照时间"
    snap_data_time = snap.get("generated_at") or snap.get("built_ts") or today
    project_name = snap.get("project_name") or project_key
    stats = snap.get("stats", {})
    modules = snap.get("modules", [])
    unresolved_bc = snap.get("unresolved_bc", [])
    daily_stats = snap.get("daily_stats", [])

    # 统计数据
    total = stats.get("total", 0)
    unresolved = stats.get("unresolved", 0)
    bc_count = stats.get("bc_unresolved", 0)
    fail_modules = stats.get("fail", 0)
    pass_modules = stats.get("pass", 0)
    resolve_rate = round((total - unresolved) / max(total, 1) * 100, 1)
    open_rate = round(unresolved / max(total, 1) * 100, 1)
    total_modules = fail_modules + pass_modules
    pass_rate = round(pass_modules / max(total_modules, 1) * 100, 1)
    fail_rate = round(fail_modules / max(total_modules, 1) * 100, 1)

    metrics = _snap_metrics(snap)
    baseline = _load_baseline(project_key, snap)
    prev = _snap_metrics(baseline["snap"]) if baseline["available"] else None

    # 健康分走唯一实现（services/health_score.py），不再在报告里维护第二套公式
    score = metrics["score"]
    blocker_count = metrics["blocker"]
    blocker_list = []
    _seen_blocker_ids = set()
    for m in modules:
        top_list = m.get("top_list", [])
        for it in top_list:
            if it.get("sev") == "blocker" and it.get("status") not in ["Resolved", "Closed"]:
                if _is_noise_issue(it):
                    continue
                _bid = it.get("id") or ""
                if _bid and _bid in _seen_blocker_ids:
                    continue
                if _bid:
                    _seen_blocker_ids.add(_bid)
                blocker_list.append(it)
    # unresolved_bc 是更完整的口径：模块 Top-N 可能截断，必须补全，
    # 否则摘要写 8 个 Blocker、关键问题只列 4~5 个。
    for it in unresolved_bc:
        if it.get("sev") != "blocker" or it.get("status") in ["Resolved", "Closed"]:
            continue
        if _is_noise_issue(it):
            continue
        _bid = it.get("id") or ""
        if _bid and _bid in _seen_blocker_ids:
            continue
        if _bid:
            _seen_blocker_ids.add(_bid)
        blocker_list.append(it)
    blocker_list.sort(key=lambda x: (str(x.get("created") or ""), str(x.get("id") or "")))

    # 样本量过小时，任何比率都没有统计意义：只展示原始计数，不用「正常/阻塞」下结论。
    # 先把测试/占位单剔掉再判断样本，否则一条「[TEST] 自动建单验证」就能撑起整份日报。
    # 三个来源都看：CSV 明细（最全）、未解决 BC 清单、模块 Top-N（快照无 CSV 时的兜底）。
    _all_unresolved = _unresolved_bugs(snap)
    _candidates, _seen_cand = [], set()
    for _it in (list(_all_unresolved) + list(unresolved_bc)
                + [x for _m in modules for x in (_m.get("top_list") or [])]):
        _iid = _it.get("id") or ""
        if _iid and _iid in _seen_cand:
            continue
        if _iid:
            _seen_cand.add(_iid)
        _candidates.append(_it)
    _noise_items = [it for it in _candidates if _is_noise_issue(it)]
    _noise_count = len(_noise_items)
    _noise_ids = [str(it.get("id") or "") for it in _noise_items if it.get("id")]
    _valid_total = max(0, total - _noise_count)
    _valid_unresolved = max(0, unresolved - _noise_count)
    small_sample = _valid_total < 5
    sample_bugs = [it for it in _all_unresolved if not _is_noise_issue(it)] if small_sample else []
    _noise_note = (f"{_noise_count} 条测试/占位单已过滤（{', '.join(_noise_ids)}）"
                   if _noise_count else "")

    # 健康度状态
    if small_sample:
        health_status = "样本不足"
        health_color = "灰色"
        health = "Gray"
    elif score >= 80:
        health_status = "正常"
        health_color = "绿色"
        health = "Green"
    elif score >= 60:
        health_status = "有风险"
        health_color = "黄色"
        health = "Yellow"
    else:
        health_status = "阻塞"
        health_color = "红色"
        health = "Red"

    # 今日新增/解决
    today_new = 0
    today_resolved = 0
    if daily_stats and len(daily_stats) > 0:
        latest = daily_stats[-1]
        today_new = latest.get("new_count", 0)
        today_resolved = latest.get("resolved_count", 0)

    # FAIL模块列表
    fail_module_list = [m for m in modules if m.get("fail")]

    # 筛选功能性 Blocker 问题
    functional_blockers = [
        it for it in unresolved_bc 
        if it.get('sev') == 'blocker' 
        and _is_functional_issue(it.get('title', ''), it.get('module', ''))
    ]

    # 整体进度
    overall_progress = round((resolve_rate + pass_rate) / 2, 1)

    # 计算每日趋势与未解决BUG变化（最近7天）
    recent_daily = daily_stats[-7:] if daily_stats else []
    trend_data = []

    if recent_daily:
        daily_unresolved = [0] * len(recent_daily)
        daily_unresolved[-1] = unresolved

        for i in range(len(recent_daily) - 2, -1, -1):
            next_day = recent_daily[i + 1]
            daily_unresolved[i] = daily_unresolved[i + 1] - next_day.get("new_count", 0) + next_day.get("resolved_count", 0)
            daily_unresolved[i] = max(0, daily_unresolved[i])

        for i, d in enumerate(recent_daily):
            day_new = d.get("new_count", 0)
            day_resolved = d.get("resolved_count", 0)
            day_date = d.get("date", "")
            net = day_new - day_resolved
            trend_data.append({
                "date": day_date,
                "new": day_new,
                "resolved": day_resolved,
                "net": net,
                "unresolved": daily_unresolved[i],
            })

    # ==================== 构建日报（AIW Daily Executive Report 格式） ====================
    NA = "暂不可用"
    _trend_cn = {"Worsening": "恶化", "Improving": "改善", "Stable": "持平", "Mixed": "喜忧参半"}
    _status_cn = {
        "new": "新建", "open": "未关闭", "in progress": "处理中",
        "reopened": "重开", "resolved": "已解决", "closed": "已关闭",
        "pending": "待开始", "done": "已完成", "in-progress": "进行中",
    }

    def _zh_status(value):
        key = str(value or "").strip()
        return _status_cn.get(key.lower(), key or NA)

    def _cell(value):
        return str(value if value is not None else "").replace("|", "/").replace("\n", " ")
    # Primary Milestone 以 /plan-generator 的计划库为准（如 Santos 的 MR0 FC），
    # 计划库不可用时才回退到 dev_stage 配置。项目代号作为别名参与匹配。
    plan_schedule = get_plan_schedule(project_name, project_key=project_key)
    dev_stage = get_project_dev_stage(project_key) or ""
    if plan_schedule:
        dev_milestone = plan_schedule["primary_label"]
    else:
        dev_milestone = dev_stage or "Active Milestone"

    # 项目特有进展：EBL 与 bring up 在摘要里就要出现，不能只埋在最后。
    _ebl_configured = bool(ebl_data.get_project(project_key))
    _ebl_sum = ebl_data.summary_for(project_key) if _ebl_configured else {}
    _ebl_enabled = bool(_ebl_configured and _ebl_sum.get("available"))
    _ebl_missing = bool(_ebl_configured and not _ebl_sum.get("available"))
    _bringup = get_plan_detail(project_name, keyword="bring up", project_key=project_key)
    _bringup_nodes = [n for n in (_bringup or {}).get("nodes", []) if isinstance(n, dict)]
    _bringup_enabled = bool(_bringup_nodes)
    _bringup_inprog = []
    _bringup_done = 0
    for _n in _bringup_nodes:
        _st = str(_n.get("status") or "").strip().lower()
        if _st in ("done", "completed", "closed"):
            _bringup_done += 1
        elif _st in ("in-progress", "in progress", "doing"):
            _bringup_inprog.append(_n)
    _bringup_inprog.sort(key=lambda n: str(n.get("cwvDate") or n.get("doneDate") or "9999"))
    _bringup_due_dates = [str(n.get("cwvDate") or "")[:10] for n in _bringup_inprog
                          if str(n.get("cwvDate") or "")[:10]]
    _bringup_window = ""
    if _bringup_due_dates:
        _bringup_window = (min(_bringup_due_dates)[5:] + "～" + max(_bringup_due_dates)[5:]
                           if min(_bringup_due_dates)[:7] == max(_bringup_due_dates)[:7]
                           else min(_bringup_due_dates) + "～" + max(_bringup_due_dates))
    _bringup_finish_txt = ""
    _bringup_finish_days = None
    _bringup_finish_day = None
    _bringup_finish_done = False
    for _n in _bringup_nodes:
        _nm_low = str(_n.get("name") or "").lower()
        if not _n.get("isMilestone") or not ("finish" in _nm_low or "收尾" in _nm_low):
            continue
        _bringup_finish_day = _sv_date(_n.get("date") or _n.get("planDate"))
        _bringup_finish_done = str(_n.get("status") or "").strip().lower() in ("done", "completed", "closed")
    if _bringup_finish_day is None:
        _dated = [_sv_date(n.get("cwvDate") or n.get("date")) for n in _bringup_nodes]
        _dated = [d for d in _dated if d]
        _bringup_finish_day = max(_dated) if _dated else None
    if _bringup_finish_day:
        _bringup_finish_days = (_bringup_finish_day - (_sv_date(today) or datetime.date.today())).days
        if _bringup_finish_done:
            _bringup_finish_txt = f"Bring up 已于 {_bringup_finish_day.isoformat()} 收尾"
        elif _bringup_finish_days < 0:
            _bringup_finish_txt = f"Bring up finish 已逾期 {abs(_bringup_finish_days)} 天"
        elif _bringup_finish_days == 0:
            _bringup_finish_txt = "Bring up finish 今天到期"
        else:
            _bringup_finish_txt = f"Bring up finish 距计划还有 {_bringup_finish_days} 天"

    # 阶段特性进展（CP0 / CP1 …）：计划库里该项目按 category 分组的特性清单
    _phase_blocks = _phase_progress(project_key, _sv_date(today) or datetime.date.today())

    # 阶段 Gate 已过但特性没签收完：这是本期最该升级的风险，摘要必须有对应证据。
    _today_day = _sv_date(today) or datetime.date.today()
    _phase_risk = {}
    _phase_risk_txt = ""
    for _ph in ("CP0", "CP1", "CP2"):
        _b = _phase_blocks.get(_ph)
        if not _b or not _b.get("gate"):
            continue
        _late = (_today_day - _b["gate"]).days
        if _late >= 0 and len(_b["signed"]) < _b["total"]:
            _phase_risk[_ph] = dict(block=_b, late=_late)
            break
    if _phase_risk:
        _ph0, _r0 = next(iter(_phase_risk.items()))
        _b0 = _r0["block"]
        _phase_risk_txt = (f"{_ph0} 阶段节点 {_b0['gate'].isoformat()} 已过 {_r0['late']} 天，"
                           f"{_b0['total']} 个特性只签收 {len(_b0['signed'])} 个"
                           f"（{_b0['pct']}%）、{len(_b0['overdue'])} 项逾期")

    # 里程碑合并：bring up 计划 + Device SW 里程碑，用于第 4 节与「下一个 Gate」
    _ms_rows = _plan_milestone_rows(project_key)
    _next_gate = next((r for r in _ms_rows
                       if r["date"] and r["date"] >= _today_day
                       and r["status"] not in ("done", "completed", "closed")), None)
    if _next_gate is None and plan_schedule:
        # _ms_rows 为空（如 Santos 计划只有主计划节点）时，用计划库主里程碑兜底，
        # 否则「排期影响」拿不到 Gate 日期与剩余工作日，结论只能写空话（v13.11.1）
        _ps_primary = plan_schedule.get("primary") or {}
        _ps_date = _ps_primary.get("date")
        if isinstance(_ps_date, datetime.date) and _ps_date >= _today_day:
            _next_gate = {"name": _ps_primary.get("name") or "下一个 Gate",
                          "date": _ps_date,
                          "plan": plan_schedule.get("plan_name") or "",
                          "status": "in-progress"}
    if _next_gate is None:
        _late_open = [r for r in _ms_rows
                      if r["date"] and r["date"] < _today_day
                      and r["status"] not in ("done", "completed", "closed")]
        _next_gate = _late_open[-1] if _late_open else None

    # gate 前的最后一个工作日：动作 / 决策的截止日不能晚于它，否则「before the gate」自相矛盾
    _gate_iso = plan_schedule["gate_date"].isoformat() if plan_schedule else ""
    _gate_cutoff = _business_day_before(_gate_iso, 1) if _gate_iso else ""

    def _capped_due(days):
        due = _business_day_after(today, days)
        # 只在 Gate 还没到、且确实晚于 cutoff 时才往回压；Gate 已过时继续往回压
        # 会把所有截止日写成「逾期」，读起来像团队集体违约。
        _today_iso = (_sv_date(today) or datetime.date.today()).isoformat()
        if _gate_cutoff and _gate_cutoff >= _today_iso and due > _gate_cutoff:
            return _gate_cutoff
        return due

    def _milestone_for_due(due):
        """按 Due 落在哪个 gate 区间推导该行里程碑，避免整表都写当前 gate。"""
        if not plan_schedule or not due:
            return dev_milestone
        gates = [m for m in plan_schedule["milestones"]
                 if m["date"] and m["date"].isoformat() <= due]
        if not gates:
            return dev_milestone
        gate = gates[-1]
        if gate["index"] == plan_schedule["primary"]["index"]:
            return dev_milestone
        if gate["index"] > plan_schedule["primary"]["index"]:
            return gate["name"]
        return gate["category"] or gate["name"]

    # 健康度 / 风险趋势
    health = "Gray" if small_sample else ("Green" if score >= 80 else ("Yellow" if score >= 60 else "Red"))
    # Executive Summary 末尾的一行总状态：只统计 Bug 单，数字与 KPI / 快照同源
    _sev = snap.get("severity_totals") or {}
    _b_open = int((_sev.get("blocker") or {}).get("total", 0)) - int((_sev.get("blocker") or {}).get("resolved", 0))
    _c_open = int((_sev.get("critical") or {}).get("total", 0)) - int((_sev.get("critical") or {}).get("resolved", 0))
    _non_bug = stats.get("non_bug_total")
    cr_overall_line = (
        f"{total} 条 Bug 跟踪 · {unresolved} 条未解决 "
        f"（{round(unresolved / max(total, 1) * 100, 1)}%） · {bc_count} 条未解决 BC "
        f"（{_b_open} 个 Blocker / {_c_open} 个 Critical） · 模块通过 {pass_rate}% "
        f"（{pass_modules}/{total_modules}） · 健康 {score}/100"
    )
    if _non_bug is not None:
        cr_overall_line += f" · {_non_bug} 条非 Bug 单不计入（Story / Task / Check List）"
    risk_trend = "Stable"
    trend_detail = "每日数据不足，暂不做趋势对比。"
    _net7 = None
    _added7 = 0
    _resolved7 = 0
    if len(trend_data) >= 2:
        diff = trend_data[-1]["unresolved"] - trend_data[0]["unresolved"]
        added = sum(d["new"] for d in trend_data)
        resolved = sum(d["resolved"] for d in trend_data)
        _net7 = diff
        _added7 = added
        _resolved7 = resolved
        if diff > 0:
            risk_trend = "Worsening"
            trend_detail = f"近 7 天未解决增加 {diff} 条（新增 {added} 条、解决 {resolved} 条）；新增流入快于关闭。"
        elif diff < 0:
            risk_trend = "Improving"
            trend_detail = f"近 7 天未解决减少 {abs(diff)} 条（新增 {added} 条、解决 {resolved} 条）；关闭快于新增流入。"
        else:
            risk_trend = "Stable"
            trend_detail = f"近 7 天未解决持平（新增 {added} 条、解决 {resolved} 条）。"
    elif daily_stats and len(daily_stats) >= 2:
        last = daily_stats[-1]
        prev_d = daily_stats[-2]
        net = (last.get("new_count", 0) - last.get("resolved_count", 0)) - (prev_d.get("new_count", 0) - prev_d.get("resolved_count", 0))
        risk_trend = "Worsening" if net > 0 else ("Improving" if net < 0 else "Stable")
        trend_detail = f"最近一日净变化较前一日：{net:+d}。"

    # 总判定：不能只看未解决总数。Blocker / Critical / Stale / 解决率各自有方向，
    # 只要同时存在改善项与恶化项，就输出 Mixed，避免「Risk Trend 恶化、Quality Trend 改善」自相矛盾。
    overall_trend = risk_trend
    _worse, _better = [], []
    if baseline["available"] and prev:
        _signals = [
            ("Blocker", _delta(metrics.get("blocker"), prev.get("blocker")), False, ""),
            ("Critical", _delta(metrics.get("critical"), prev.get("critical")), False, ""),
            ("未解决 BC", _delta(metrics.get("bc"), prev.get("bc")), False, ""),
            ("超期问题", _delta(metrics.get("stale"), prev.get("stale")), False, ""),
            ("重开", _delta(metrics.get("reopen"), prev.get("reopen")), False, ""),
            ("累计关闭率", _delta(resolve_rate, prev.get("resolve_rate")), True, "%"),
            ("模块通过率", _delta(pass_rate, prev.get("pass_rate")), True, "%"),
        ]
        for label, d, higher, suffix in _signals:
            if d is None or abs(d) < 0.05:
                continue
            good = d > 0 if higher else d < 0
            (_better if good else _worse).append(f"{label} {_signed(d, suffix)}")
        if _worse and _better:
            overall_trend = "Mixed"
        elif _worse:
            overall_trend = "Worsening"
        elif _better:
            overall_trend = "Improving"
        else:
            overall_trend = "Stable"
        if _worse and _better:
            trend_detail = (f"喜忧参半 — 恶化：{', '.join(_worse[:3])}；改善：{', '.join(_better[:3])}；"
                            f"近 7 天未解决净变化 {_net7:+g}。" if _net7 is not None else
                            f"喜忧参半 — 恶化：{', '.join(_worse[:3])}；改善：{', '.join(_better[:3])}。")
        else:
            _vtxt = f"近 7 天未解决走势：{_trend_cn.get(risk_trend, risk_trend)}"
            if _worse:
                _vtxt += "；恶化项：" + ", ".join(_worse[:3])
            if _better:
                _vtxt += "；改善项：" + ", ".join(_better[:3])
            trend_detail = _vtxt + "。"

    critical_count = metrics["critical"]

    # 模块级聚合：开放 Blocker / Critical / 未解决 BC（真实字段）
    mod_b_total = sum(m.get('b', 0) for m in modules)
    mod_c_total = sum(m.get('c', 0) for m in modules)
    mods_with_blockers = sum(1 for m in modules if m.get('b', 0) > 0)
    fail_by_bc = sorted(fail_module_list, key=lambda x: -x.get('bc', 0))

    def _short_name(_e):
        if not _e:
            return NA
        _l = str(_e).split('@')[0]
        _l = _l.replace('zhouhaismart_', '').replace('_tmp', '').replace('_', ' ')
        _l = _l.strip()
        return _l or str(_e)

    def _one_line(_t):
        _s = str(_t)
        for _sep in ['。(5/5)', '。（5/5）', '(5/5)', '（5/5）']:
            _i = _s.find(_sep)
            if _i > 0:
                return _s[:_i].strip()
        return _s

    # 最需关注（Top，带模块与状态）
    attention = []
    for it in blocker_list[:4]:
        attention.append(f"{it.get('id', '')} — {_one_line(it.get('title', ''))[:90]}"
                         f"（{it.get('module', '')}，{_zh_status(it.get('status', ''))}）")
    for it in functional_blockers[:2]:
        if it.get('id') and it.get('id') not in [b.get('id') for b in blocker_list]:
            attention.append(f"{it.get('id', '')} — {_one_line(it.get('title', ''))[:90]}"
                             f"（{it.get('module', '')}，{_zh_status(it.get('status', ''))}）")
    if fail_by_bc and not attention:
        tf = fail_by_bc[0]
        attention.append(f"{tf.get('module', '')} 模块：{tf.get('bc', 0)} 条未解决 BC"
                         f"（{tf.get('b', 0)} 个 Blocker / {tf.get('c', 0)} 个 Critical）。")
    if not attention:
        attention.append("本期范围内无未关闭 Blocker 或功能性阻塞。")

    # 结论文案的数字依据统一在这里取，避免摘要 / 质量 / 决策各处口径不一（v13.11.1）
    _stale_items_m = metrics.get("stale_items") or []
    _oldest_stale_days = max((int(x.get("days") or 0) for x in _stale_items_m), default=None)
    _oldest_stale_txt = ""
    if _stale_items_m and _oldest_stale_days:
        _oldest_stale_item = next((x for x in _stale_items_m if int(x.get("days") or 0) == _oldest_stale_days), {})
        _oldest_stale_txt = f"最长 {_oldest_stale_item.get('id') or '—'} {_oldest_stale_days} 天"
    _blk_mod_dist = {}
    for _it in blocker_list:
        _mname = str(_it.get("module") or "未分模块")
        _blk_mod_dist[_mname] = _blk_mod_dist.get(_mname, 0) + 1
    _blk_top_mods = "、".join(
        f"{k} {v}" for k, v in sorted(_blk_mod_dist.items(), key=lambda kv: (-kv[1], kv[0]))[:3])
    _blk_ages = [_age_days(it.get("created"), snap_data_time) for it in blocker_list]
    _oldest_blk_days = max((a for a in _blk_ages if a is not None), default=None)
    _gate_wd = None
    _gate_pace = None
    _gate_date_txt = ""
    if _next_gate and _next_gate.get("date"):
        _gdate = _next_gate["date"]
        _gate_date_txt = _gdate.isoformat() if hasattr(_gdate, "isoformat") else str(_gdate)
        _gate_wd = _business_days_between(today, _gate_date_txt)
        if _gate_wd and _gate_wd > 0:
            _gate_pace = round(blocker_count / _gate_wd, 1)

    # 排期 / 质量 / SLT 影响
    if _phase_risk_txt:
        _next_gate_name = (_next_gate or {}).get("name") or dev_milestone
        _bring_seg = (f"bring up 已完成 {_bringup_done}/{len(_bringup_nodes)}，"
                      if _bringup_enabled else "")
        schedule_impact = (f"{_phase_risk_txt}；{_bring_seg}"
                           f"风险已从器件导入转到集成签收，正在压缩 {_next_gate_name} 的窗口。")
    elif _bringup_enabled and _bringup_inprog:
        schedule_impact = (f"bring up 已完成 {_bringup_done}/{len(_bringup_nodes)}，"
                           f"{len(_bringup_inprog)} 项进行中集中在 {_bringup_window or '本周'} 到期；"
                           f"{_bringup_finish_txt or 'Bring up finish 日期未配置'}，"
                           f"任何一个节点滑移都会压缩 CP0/UI lock 的缓冲，严重时顺延。")
    elif blocker_count > 0 or functional_blockers:
        _sched_bits = [f"{blocker_count} 个未关闭 Blocker 分布在 {mods_with_blockers} 个模块"
                       + (f"（{_blk_top_mods}）" if _blk_top_mods else "")
                       + (f"，功能性 {len(functional_blockers)} 个" if functional_blockers else "")]
        if metrics.get("stale"):
            _sched_bits.append(f"{metrics['stale']} 条未解决 BC 已超 {STALE_DAYS} 天"
                               + (f"（{_oldest_stale_txt}）" if _oldest_stale_txt else ""))
        if _gate_wd and _gate_wd > 0 and _gate_pace is not None and _next_gate:
            _sched_bits.append(
                f"距 {_next_gate.get('name') or dev_milestone}（{_gate_date_txt}）还有 {_gate_wd} 个工作日，"
                f"按当前存量需每工作日净关 {_gate_pace} 个 Blocker 才能清零")
        schedule_impact = "；".join(_sched_bits) + "。"
    elif fail_rate > 0.3:
        schedule_impact = (f"{fail_modules}/{total_modules} 个模块处于 FAIL（通过率 {pass_rate}%），"
                           f"压缩 {dev_milestone} 的就绪窗口。")
    else:
        schedule_impact = (f"相对 {dev_milestone} 基线按计划推进：未解决 {unresolved} 条（{open_rate}%）、"
                           f"Blocker {blocker_count} 个、模块通过率 {pass_rate}%（{fail_modules}/{total_modules} FAIL）。")

    if small_sample:
        _b = sample_bugs[0] if sample_bugs else {}
        if _b:
            quality_impact = (f"有效样本仅 {_valid_total} 条 Bug，不作质量结论；"
                              f"唯一有效未解决 {_b.get('id', NA)}（{_b.get('module', NA)}，"
                              f"{'未分派' if not _b.get('developer') else _short_name(_b.get('developer'))}）"
                              f"需确认责任人与复现证据。")
        else:
            quality_impact = (f"有效样本 {_valid_total} 条 Bug，本期不作质量结论；"
                              f"在册 {total} 条问题中 {_noise_count} 条为测试/占位单，已从质量判断中剔除。")
    else:
        quality_impact = (f"范围内 {blocker_count} 个 Blocker / {critical_count} 个 Critical / {bc_count} 条未解决 BC；"
                          f"未解决率 {open_rate}%（目标 ≤10%），累计关闭率 {resolve_rate}%，"
                          f"模块通过率 {pass_rate}%（{pass_modules}/{total_modules}）；"
                          f"{fail_modules} 个模块处于 FAIL。")
    if fail_by_bc:
        _tf_items = fail_by_bc[:3]
        _tf_sum = sum(int(m.get('bc') or 0) for m in _tf_items)
        _tf_txt = "、".join(f"{m.get('module', '')} {int(m.get('bc') or 0)} 条" for m in _tf_items)
        _tf_share = f"，占全部未解决 BC 的 {int(round(_tf_sum / max(bc_count, 1) * 100))}%" if bc_count else ""
        quality_impact += f" 未解决 BC 最多的 FAIL 模块：{_tf_txt}（合计 {_tf_sum} 条{_tf_share}）。"

    mgmt_actions = []
    if blocker_count > 5:
        _seg = f"升级资源，清空 {blocker_count} 个积压 Blocker（分布在 {mods_with_blockers} 个模块"
        if _oldest_blk_days is not None:
            _seg += f"，最久一条已 {_oldest_blk_days} 天"
        _seg += "）"
        mgmt_actions.append(_seg + "。")
    if fail_rate > 0.4:
        mgmt_actions.append(f"批准专项质量冲刺，提升模块通过率（{fail_modules}/{total_modules} 个模块 FAIL，当前 {pass_rate}%）。")
    if functional_blockers and len(functional_blockers) > 3:
        _fb_share = round(len(functional_blockers) / max(blocker_count, 1) * 100)
        mgmt_actions.append(f"上调功能性问题的优先级，保护核心体验（{len(functional_blockers)} 个功能性 Blocker，"
                            f"占全部 Blocker 的 {_fb_share}%）。")
    if _phase_risk:
        _ph0, _r0 = next(iter(_phase_risk.items()))
        mgmt_actions.append(f"决定 {_ph0} 是带项过 Gate 还是顺延阶段节点："
                            f"{_r0['block']['total']} 个特性只签收 {len(_r0['block']['signed'])} 个，"
                            f"节点已过 {_r0['late']} 天。")
    slt_needed = " ".join(a.rstrip("。") + "。" for a in mgmt_actions) if mgmt_actions else "无 — 项目按当前节奏推进，本期无需高管介入。"

    # Gate 可达成性：给出到 gate 的工作日、需要关的 Blocker 数和最近一版净变化
    gate_burndown = ""
    if _next_gate and _next_gate.get("date"):
        _gate_name = _next_gate["name"]
        _gate_iso_n = _next_gate["date"].isoformat()
        _wd = _business_days_between(today, _gate_iso_n)
        _net_b = _delta(blocker_count, prev.get("blocker")) if (prev and prev.get("blocker") is not None) else None
        if _phase_risk:
            gate_burndown = (f"{_phase_risk_txt}；对 {_gate_name}（{_gate_iso_n}，"
                             f"{_gate_gap_text((_next_gate['date'] - _today_day).days)}）"
                             f"需先给出带项过 Gate 或顺延的结论。")
        elif _wd is None or _wd <= 0:
            gate_burndown = (f"{blocker_count} 个 Blocker（其中 {len(functional_blockers)} 个功能性）"
                             f"对 {_gate_name} gate（{_gate_iso_n}）：gate 日期已到，"
                             f"需要今天确认关闭状态。")
        else:
            _pace = round(blocker_count / _wd, 1)
            if blocker_count == 0:
                _verdict = "已达到 gate 的 Blocker 准入条件"
            elif _net_b is not None and _net_b >= 0:
                _verdict = f"未达节奏（较上一版 Blocker {_net_b:+g}）"
            elif _net_b is not None:
                _verdict = "方向改善"
            else:
                _verdict = "暂无上期基线，无法判断方向"
            gate_burndown = (f"{blocker_count} 个 Blocker（其中 {len(functional_blockers)} 个功能性）"
                             f"对 {_wd} 个工作日后的 {_gate_name}：需要 {_pace} 条/工作日关闭；{_verdict}。")

    # Gate 速率外推：用本地日快照的历史序列预测 Gate 当天还剩几条 Blocker
    try:
        _gate_forecast = forecast.build(project_key, gate=_next_gate, today=_today_day)
    except Exception as e:
        logger.warning("Gate 速率外推失败（本期不出这一行）: %s", e)
        _gate_forecast = None

    # 外部依赖：谁没交付、已经压着哪个 Gate
    try:
        _deps = dependencies.summary(project_key, today=_today_day)
    except Exception as e:
        logger.warning("外部依赖台账读取失败（本期不出这一节）: %s", e)
        _deps = None

    if small_sample:
        _plan_note = "" if plan_schedule else "；主计划未配置，无法评估 Gate"
        _bring_note = ""
        if _bringup_enabled:
            _bring_note = (f"bring up 已完成 {_bringup_done}/{len(_bringup_nodes)}"
                           + (f"，{_bringup_finish_txt}。" if _bringup_finish_txt else "。"))
        _phase_note = (f"{_phase_risk_txt}，是当前最需要升级的风险。"
                       if _phase_risk_txt else "")
        _sample_note = (f"在册 {total} 条中 {_noise_count} 条为测试/占位单，已过滤，"
                        f"有效未解决 {_valid_unresolved} 条" if _noise_count
                        else f"未解决 {unresolved} 条")
        assessment = (f"{project_name} 的 CR 有效样本仅 {_valid_total} 条（{_sample_note}），"
                      f"质量比率不具统计意义{_plan_note}。{_bring_note}{_phase_note}")
    elif health == "Red":
        _ev_parts = [
            f"健康分 {score}/100（{health_status}）",
            f"未解决 {unresolved} 条（{open_rate}%）",
            f"其中 Blocker {blocker_count} 个（分布在 {mods_with_blockers} 个模块"
            + (f"，{_blk_top_mods}" if _blk_top_mods else "")
            + (f"，功能性 {len(functional_blockers)} 个" if functional_blockers else "") + "）"
            + f"、Critical {critical_count} 个、未解决 BC {bc_count} 条",
        ]
        if metrics.get("stale"):
            _ev_parts.append(f"{metrics['stale']} 条 BC 已超 {STALE_DAYS} 天"
                             + (f"（{_oldest_stale_txt}）" if _oldest_stale_txt else ""))
        _ev_parts.append(f"{fail_modules}/{total_modules} 个模块 FAIL（通过率 {pass_rate}%）")
        if _net7 is not None:
            _ev_parts.append(f"近 7 天新增 {_added7} / 解决 {_resolved7}（未解决净变化 {_net7:+d}）")
        if _gate_wd and _gate_wd > 0 and _next_gate:
            _ev_parts.append(f"距 {_next_gate.get('name')}（{_gate_date_txt}）{_gate_wd} 个工作日、"
                             f"需每工作日净关 {_gate_pace} 个 Blocker")
        assessment = (f"{project_name} " + "；".join(_ev_parts)
                      + f"。需在 {dev_milestone} 前立即升级处理并收敛范围。")
    elif health == "Yellow":
        assessment = (f"{project_name} 健康分 {score}/100（{health_status}）：未解决 {unresolved} 条（{open_rate}%）中有 "
                      f"{blocker_count} 个 Blocker / {critical_count} 个 Critical / {bc_count} 条未解决 BC，"
                      f"{fail_modules}/{total_modules} 个模块 FAIL（通过率 {pass_rate}%）"
                      + (f"，{metrics['stale']} 条 BC 已超 {STALE_DAYS} 天" if metrics.get("stale") else "")
                      + f"。必须优先关闭这些项，才能保住 {dev_milestone} 窗口。")
    else:
        assessment = (f"{project_name} 健康分 {score}/100（{health_status}）：未解决 {unresolved} 条（{open_rate}%），"
                      f"其中 {blocker_count} 个 Blocker / {critical_count} 个 Critical / {bc_count} 条未解决 BC，"
                      f"{fail_modules}/{total_modules} 个模块 FAIL（通过率 {pass_rate}%），"
                      f"处于 {dev_milestone} 的正常关闭节奏内。")
    # 承诺闭环：台账回答“还挂着没有”，这里补“兑现了多少 + 哪些该升级”
    try:
        from services import commitment as _commitment_svc
        _commitment = _commitment_svc.summary(project_key, as_of=today)
    except Exception:
        _commitment = None

    # 判断层（V13 P0-1）：把上面的指标压成「结论 / 3 风险 / 3 动作」。
    # 规则在 services/report_judgement.py，这里是唯一的取数与组装点；
    # 任何一步失败都只让判断块消失，不影响既有摘要。
    _judgement = None
    try:
        _jg_snap_day = _sv_date(snap_data_time)
        _jg_lag_h = (max(0, (_today_day - _jg_snap_day).days) * 24) if _jg_snap_day else None
        _jg_prev_blocker = (int((prev or {}).get("blocker") or 0)
                            if (prev and baseline.get("available")) else None)
        _jg_gate = None
        if _next_gate and _next_gate.get("date"):
            _jg_gate = {
                "name": _next_gate.get("name") or _next_gate.get("id") or "下一个 Gate",
                "date": (_next_gate["date"].isoformat()
                         if hasattr(_next_gate["date"], "isoformat") else str(_next_gate["date"])),
                "days_left": (_next_gate["date"] - _today_day).days,
            }
        _jg_phase = None
        if _phase_risk:
            _ph, _pr = next(iter(_phase_risk.items()))
            _pb = _pr.get("block") or {}
            _jg_phase = {
                "phase": _ph,
                "gate": str(_pb.get("gate") or ""),
                "late_days": _pr.get("late"),
                "total": _pb.get("total"),
                "signed": len(_pb.get("signed") or []),
                "pct": _pb.get("pct"),
                "overdue": len(_pb.get("overdue") or []),
            }
        _jg_spm = None
        try:
            _spm_j = _spm_checklist_progress(project_key)
            if _spm_j and not _spm_j.get("error"):
                _jg_spm = {k: _spm_j.get(k) for k in ("total", "closed", "open", "in_progress")}
        except Exception:
            _jg_spm = None
        _judgement = report_judgement.assess({
            "project": project_name,
            "today": _today_day.isoformat(),
            "snap_time": snap_data_time,
            "snap_lag_hours": _jg_lag_h,
            "small_sample": bool(small_sample),
            "valid_total": _valid_total,
            "unresolved": unresolved,
            "blocker": blocker_count,
            "critical": critical_count,
            "bc_unresolved": bc_count,
            "prev_blocker": _jg_prev_blocker,
            "blocker_delta": ((blocker_count - _jg_prev_blocker)
                              if _jg_prev_blocker is not None else None),
            "blocker_items": [{"key": it.get("key") or it.get("id"),
                               "module": it.get("module"),
                               "created": str(it.get("created") or "")[:10]}
                              for it in blocker_list],
            "blocker_modules": mods_with_blockers,
            "functional_blockers": len(functional_blockers),
            "score": score,
            "next_gate": _jg_gate,
            "phase_risk": _jg_phase,
            "fail_modules": [{"module": m.get("module"),
                              "bc": m.get("bc") or 0,
                              "blocker": m.get("b") or 0,
                              "critical": m.get("c") or 0,
                              "unresolved": m.get("unresolved") or 0,
                              "total": m.get("total") or 0,
                              "fail_total": m.get("fail_count") or 0}
                             for m in fail_by_bc],
            "module_total": total_modules,
            "module_fail": fail_modules,
            "fail_rate": (fail_modules / total_modules) if total_modules else 0,
            "pass_rate": pass_rate,
            "stale_bc": (metrics or {}).get("stale") or 0,
            "stale_bc_items": [{"id": x.get("id"), "days": x.get("days"),
                                "sev": x.get("sev"), "module": x.get("module")}
                               for x in ((metrics or {}).get("stale_items") or [])],
            "commitment": _commitment,
            "gate_forecast": _gate_forecast,
            "dependencies": _deps,
            "net7": _net7,
            "added7": _added7,
            "resolved7": _resolved7,
            "trend": overall_trend,
            "spm": _jg_spm,
            "due_soon": _capped_due(2),
            "due_mid": _capped_due(5),
            "due_gate": _gate_cutoff,
        })
    except Exception as _jg_err:  # 判断层是增量，坏了不能影响日报主体
        logger.warning("judgement 生成失败：%s", _jg_err)
        _judgement = None
    return locals(), None


_SPM_CACHE = {}
SPM_CACHE_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "data", "spm_checklist.json")


def _spm_persist_enabled():
    """测试进程不读写这份落盘缓存：单测用的是假数据，写进去会污染真实组合视图。"""
    return not os.environ.get("PYTEST_CURRENT_TEST")


def _spm_cache_load():
    """把上次成功抓到的 Checklist 结果读回进程缓存。

    组合视图只读本地、不触网，重启后进程缓存是空的，没有这层兜底
    「Check List 完成率」会一直是 –。
    """
    try:
        if not _spm_persist_enabled():
            return
        if not os.path.exists(SPM_CACHE_FILE):
            return
        with open(SPM_CACHE_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f) or {}
    except Exception as e:
        logger.warning("SPM Checklist 本地缓存读取失败: %s", e)
        return
    for key, item in raw.items():
        data = (item or {}).get("data")
        if not data:
            continue
        # ts 置 0：日报侧仍会重新查询，这里只保证读得到上一次的值
        _SPM_CACHE.setdefault(str(key).upper(), (0.0, data))


def _spm_cache_store(key, result):
    """落盘，供组合视图与重启后的日报复用。失败不影响日报。"""
    try:
        if not _spm_persist_enabled():
            return
        os.makedirs(os.path.dirname(SPM_CACHE_FILE), exist_ok=True)
        raw = {}
        if os.path.exists(SPM_CACHE_FILE):
            try:
                with open(SPM_CACHE_FILE, "r", encoding="utf-8") as f:
                    raw = json.load(f) or {}
            except Exception:
                raw = {}
        raw[key] = {"saved_at": datetime.datetime.now().isoformat(timespec="seconds"),
                    "data": result}
        tmp = SPM_CACHE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(raw, f, ensure_ascii=False)
        os.replace(tmp, SPM_CACHE_FILE)
    except Exception as e:
        logger.warning("SPM Checklist 本地缓存写入失败: %s", e)
SPM_PHASE_ORDER = ["Concept", "PCL", "PEL", "SW POR/SQR1", "SQR1", "SQR2",
                   "SQR3a", "SQR3b", "SQR4", "CF/SQR5", "RRR", "Launch", "MR"]


def _spm_checklist_progress(project_key, component="SPM-checklist", ttl=600):
    """eDart 里 component=SPM-checklist 的 Check List 完成情况。

    返回总数、已关闭、进行中、待开始，以及按阶段（标题里的 [Concept] 之类前缀）的分布。
    日报每天生成一次，结果缓存 10 分钟。
    - 项目没有该组件（如 Santos）：返回 None，报告里不出现这一节；
    - 查询失败：返回带 error 的骨架，报告里写明「本期数据缺失」而不是整节消失，
      否则读者分不清是「没有这条清单」还是「eDart 挂了」。
    """
    key = str(project_key or "").strip().upper()
    if not key:
        return None
    now = time.time()
    if not _SPM_CACHE:
        _spm_cache_load()
    cached = _SPM_CACHE.get(key)
    if cached and now - cached[0] < ttl:
        return cached[1]
    try:
        from services.project_assistant import _client
        client, _cfg = _client()
        jql = (f'project = {key} AND issuetype = "Check List" '
               f'AND component = "{component}" ORDER BY key ASC')
        data = client._get("/rest/api/2/search", params={
            "jql": jql, "maxResults": 500, "fields": "summary,status",
        })
        issues = data.get("issues") or []
    except Exception as e:
        logger.warning("SPM Checklist 进度查询失败，本期日报该节标注数据缺失: %s", e)
        return {
            "total": 0, "closed": 0, "in_progress": 0, "open": 0, "other": 0,
            "by_phase": [], "error": str(e)[:80],
            "checked_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "component": component,
        }

    if not issues:
        # 空结果也缓存：没有该组件的项目（如 Santos）不必每份报告都再查一次
        _SPM_CACHE[key] = (now, None)
        return None

    def _bucket(name):
        low = str(name or "").strip().lower()
        if low in ("closed", "resolved", "done"):
            return "closed"
        if low in ("in progress", "in review", "in-progress"):
            return "in_progress"
        if low in ("new", "open", "todo", "to do", "reopened", "pending"):
            return "open"
        return "other"

    counts = {"closed": 0, "in_progress": 0, "open": 0, "other": 0}
    phases = {}
    for it in issues:
        f = it.get("fields") or {}
        b = _bucket((f.get("status") or {}).get("name"))
        counts[b] += 1
        m = re.match(r"^\[([^\]]+)\]", str(f.get("summary") or ""))
        phase = m.group(1).strip() if m else "其它"
        p = phases.setdefault(phase, {"phase": phase, "total": 0,
                                      "closed": 0, "in_progress": 0, "open": 0, "other": 0})
        p["total"] += 1
        p[b] += 1

    def _order(p):
        ph = p["phase"]
        return (SPM_PHASE_ORDER.index(ph) if ph in SPM_PHASE_ORDER else 99, ph)

    result = {
        "total": len(issues),
        **counts,
        "by_phase": sorted(phases.values(), key=_order),
        "checked_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "component": component,
    }
    _SPM_CACHE[key] = (now, result)
    _spm_cache_store(key, result)
    return result


def _render_daily(ctx):
    """渲染日报正文（数据上下文由 _daily_prepare 提供）。"""
    NA = ctx["NA"]
    _added7 = ctx["_added7"]
    _better = ctx["_better"]
    _bringup = ctx["_bringup"]
    _bringup_done = ctx["_bringup_done"]
    _bringup_due_dates = ctx["_bringup_due_dates"]
    _bringup_enabled = ctx["_bringup_enabled"]
    _bringup_finish_txt = ctx["_bringup_finish_txt"]
    _bringup_inprog = ctx["_bringup_inprog"]
    _bringup_nodes = ctx["_bringup_nodes"]
    _bringup_window = ctx["_bringup_window"]
    _capped_due = ctx["_capped_due"]
    _cell = ctx["_cell"]
    _commitment = ctx.get("_commitment")
    _ebl_enabled = ctx["_ebl_enabled"]
    _ebl_missing = ctx["_ebl_missing"]
    _ebl_sum = ctx["_ebl_sum"]
    _milestone_for_due = ctx["_milestone_for_due"]
    _ms_rows = ctx["_ms_rows"]
    _net7 = ctx["_net7"]
    _next_gate = ctx["_next_gate"]
    _noise_count = ctx["_noise_count"]
    _noise_ids = ctx["_noise_ids"]
    _noise_note = ctx["_noise_note"]
    _one_line = ctx["_one_line"]
    _phase_blocks = ctx["_phase_blocks"]
    _phase_risk = ctx["_phase_risk"]
    _phase_risk_txt = ctx["_phase_risk_txt"]
    _resolved7 = ctx["_resolved7"]
    _short_name = ctx["_short_name"]
    _trend_cn = ctx["_trend_cn"]
    _worse = ctx["_worse"]
    _zh_status = ctx["_zh_status"]
    assessment = ctx["assessment"]
    baseline = ctx["baseline"]
    bc_count = ctx["bc_count"]
    blocker_count = ctx["blocker_count"]
    blocker_list = ctx["blocker_list"]
    critical_count = ctx["critical_count"]
    daily_stats = ctx["daily_stats"]
    dev_milestone = ctx["dev_milestone"]
    dev_stage = ctx["dev_stage"]
    fail_by_bc = ctx["fail_by_bc"]
    fail_modules = ctx["fail_modules"]
    fail_rate = ctx["fail_rate"]
    functional_blockers = ctx["functional_blockers"]
    gate_burndown = ctx["gate_burndown"]
    _gate_forecast = ctx.get("_gate_forecast")
    _deps = ctx.get("_deps")
    health_status = ctx["health_status"]
    _oldest_stale_days = ctx.get("_oldest_stale_days")
    _oldest_blk_days = ctx.get("_oldest_blk_days")
    _oldest_stale_txt = ctx.get("_oldest_stale_txt") or ""
    _blk_top_mods = ctx.get("_blk_top_mods") or ""
    _gate_wd = ctx.get("_gate_wd")
    _gate_pace = ctx.get("_gate_pace")
    _gate_date_txt = ctx.get("_gate_date_txt") or ""
    metrics = ctx["metrics"]
    mgmt_actions = ctx["mgmt_actions"]
    mods_with_blockers = ctx["mods_with_blockers"]
    modules = ctx["modules"]
    open_rate = ctx["open_rate"]
    overall_trend = ctx["overall_trend"]
    pass_rate = ctx["pass_rate"]
    plan_schedule = ctx["plan_schedule"]
    prev = ctx["prev"]
    project_key = ctx["project_key"]
    project_name = ctx["project_name"]
    quality_impact = ctx["quality_impact"]
    reporter = ctx["reporter"]
    resolve_rate = ctx["resolve_rate"]
    risk_trend = ctx["risk_trend"]
    sample_bugs = ctx["sample_bugs"]
    schedule_impact = ctx["schedule_impact"]
    score = ctx["score"]
    small_sample = ctx["small_sample"]
    snap_data_time = ctx["snap_data_time"]
    stats = ctx["stats"]
    today = ctx["today"]
    today_new = ctx["today_new"]
    today_resolved = ctx["today_resolved"]
    total = ctx["total"]
    total_modules = ctx["total_modules"]
    trend_data = ctx["trend_data"]
    trend_detail = ctx["trend_detail"]
    unresolved = ctx["unresolved"]
    _valid_total = ctx["_valid_total"]
    _valid_unresolved = ctx["_valid_unresolved"]
    unresolved_bc = ctx["unresolved_bc"]

    lines = []
    # 固定骨架：1 摘要 / 2 关键问题 / 3 行动与决策 / 4 里程碑 /
    # 5 项目进展（EBL + bring up）/ 6 质量 / 7 附录。跨项目可直接横向对比。
    _quality_no, _appendix_no = 6, 7
    # Header（主标题保持英文，其余正文用中文）
    _snap_day = _sv_date(snap_data_time)
    _today_day = _sv_date(today) or datetime.date.today()
    _freshness_tag = ""
    if _snap_day and _snap_day < _today_day:
        _freshness_tag = f"（T-{( _today_day - _snap_day).days} 快照）"
    lines.append(f"## AIW Daily Executive Report — {project_name}")
    _daily_last_h = (daily_stats[-1].get("date") if daily_stats else "")
    _daily_lag_h = _age_days(_daily_last_h, snap_data_time) if _daily_last_h else None
    _trend_span_txt = (f"趋势窗口 7 天（问题日统计至 {_daily_last_h}"
                       + (f"，滞后 {_daily_lag_h} 天" if _daily_lag_h is not None and _daily_lag_h > 1 else "")
                       + f"，实际覆盖 {len(trend_data)} 天）")
    lines.append(f"汇报人：{reporter or _default_reporter()} | 日期：{today} | "
                 f"明细窗口 48 小时（CR 明细） | {_trend_span_txt}")
    lines.append(f"数据快照：{snap_data_time}{_freshness_tag} | 报告生成：{today}")
    lines.append("")
    lines.append("---")
    lines.append("")

    # 1. 执行摘要
    lines.append("### 1. 执行摘要")
    lines.append("")
    # 判断层先行：结论 / 3 风险 / 3 动作；规则见 services/report_judgement.py
    lines.extend(report_judgement.render_lines(ctx.get("_judgement")))
    # 一句话结论 + 一行硬指标，先给判断再给证据
    if small_sample:
        _sample_head = f"样本不足 · 有效 {_valid_total} 条 Bug"
        if _noise_count:
            _sample_head += f"（已过滤 {_noise_count} 条测试/占位单）"
        lines.append(f"> **{_sample_head}** — 有效未解决 {_valid_unresolved} 条 · "
                     f"{blocker_count} 个 Blocker / {critical_count} 个 Critical · 质量比率不参与判断")
    else:
        lines.append(f"> **{health_status} · {score}/100** — {unresolved} 条未解决（{open_rate}%） · "
                     f"{blocker_count} 个 Blocker / {critical_count} 个 Critical · {bc_count} 条未解决 BC")
    lines.append("")
    lines.append(f"**结论。** {assessment}")
    lines.append("")

    # 四问补齐：为什么 / 谁处理 / 是否影响交付。Q1（最大风险）已由上面的
    # 「三个风险」覆盖，这里只补剩下三问，口径与页面上的风险决策卡同一份。
    try:
        from services import risk_brief as _risk_brief
        _card = _risk_brief.build(project_key)
        if _card.get("data_ok"):
            _q2 = _card.get("q2") or {}
            _q3 = _card.get("q3") or {}
            _q4 = _card.get("q4") or {}
            if _q2.get("facts"):
                lines.append("**为什么。** " + "；".join(
                    f"{x['label']} {x['value']}" for x in _q2["facts"]))
                lines.append("")
            if _q3.get("summary"):
                lines.append(f"**谁在处理。** {_q3['summary']}")
                lines.append("")
            if _q4.get("summary"):
                lines.append(f"**是否影响交付。** {_q4['summary']}")
                lines.append("")
    except Exception:
        logger.warning("[silent] 日报四问渲染失败", exc_info=True)

    # 本期变化：把“变化”从一堆存量指标里单独拎出来
    # 样本不足时「0 → 0」的变化没有信息量，整段不进摘要。
    if not small_sample:
        _change_parts = []
        if baseline["available"] and prev:
            _du = unresolved - int(prev.get("unresolved") or 0)
            _change_parts.append(f"未解决（在册）{int(prev.get('unresolved') or 0)} → {unresolved}（{_du:+d}）")
        _change_parts.append(f"当日新增 {today_new}、关闭 {today_resolved}")
        _change_parts.append(f"重开存量 {metrics['reopen']}、超期 BC {metrics['stale']}")
        if baseline["available"] and prev:
            _change_parts.append(f"Blocker {int(prev.get('blocker') or 0)} → {blocker_count}")
            _change_parts.append(f"Critical {int(prev.get('critical') or 0)} → {critical_count}")
        lines.append("**本期变化。** " + "；".join(_change_parts) + "。")
        lines.append("")

    if _net7 is not None and not small_sample:
        _risk_extra = ""
        if _worse:
            _risk_extra += "；恶化项：" + "、".join(_worse[:2])
        if _better:
            _risk_extra += "；改善项：" + "、".join(_better[:2])
        _ratio_txt = (f"，解决/新增 {_resolved7 / _added7:.1f} 倍" if _added7 else "")
        _net_txt = (f"近 7 天未解决净变化 {_net7:+d}（同期新增 {_added7}、解决 {_resolved7}{_ratio_txt}）")
        # 主判定与「整体质量趋势」保持同一口径，结构性说明放括号里作补充
        _trend_head = _trend_cn.get(overall_trend, overall_trend)
        if overall_trend == "Worsening" and _net7 < 0:
            _trend_head += "（存量下降，但结构恶化）"
        elif overall_trend == "Improving" and _net7 > 0:
            _trend_head += "（存量上升，但结构改善）"
        lines.append(f"**风险趋势：** {_trend_head} — {_net_txt}{_risk_extra}。")
    elif not small_sample:
        lines.append(f"**风险趋势：** {_trend_cn.get(overall_trend, overall_trend)}。")
    lines.append("")

    _baseline_note = (f"基线 {baseline['day']}" if baseline["available"]
                      else f"基线不可用（{baseline['reason']}）")
    _non_bug_note = stats.get("non_bug_total")
    _legacy_note = ""
    if baseline["available"] and _archive_has_no_created(baseline.get("snap")):
        _legacy_note = "；基线归档缺少问题创建日期，超期对比从今天开始"
    _daily_last = (daily_stats[-1].get("date") if daily_stats else "")
    _daily_lag = _age_days(_daily_last, snap_data_time) if _daily_last else None
    _lag_note = (f"；问题日统计截至 {_daily_last}（滞后 {_daily_lag} 天）"
                 if _daily_lag is not None and _daily_lag > 1 else "")
    # 数据可信度是脚注性质的信息，挪到本节末尾以小字形式收尾（见下）

    # 计划进展：bring up + 阶段特性（CP0/CP1）先给结论，明细在第 5 节
    _prog_parts = []
    if _bringup_enabled and _bringup_nodes:
        _prog_parts.append(f"bring up 已完成 {_bringup_done}/{len(_bringup_nodes)}")
    for _ph in ("CP0", "CP1", "CP2"):
        _b = _phase_blocks.get(_ph)
        if not _b:
            continue
        _seg = f"{_ph} 集成签收 {len(_b['signed'])}/{_b['total']}（{_b['pct']}%）"
        if _b["gate"]:
            _seg += f"，阶段节点 {_b['gate'].isoformat()}"
        if _b["signed"] and not _b["open"]:
            _days = [d for d in (_datetime_str_to_date(n.get("cwvDate"))
                                 for n in _b["signed"]) if d]
            _last = max(_days) if _days else None
            _slip = (_last - _b["gate"]).days if (_last and _b["gate"]) else None
            if _last:
                _seg += f"，实际 {_last.isoformat()} 收口"
            if _slip is not None and _slip > 0:
                _seg += f"（晚 {_slip} 天"
                if _b.get("late"):
                    _seg += f"，{len(_b['late'])} 个特性延期签收"
                _seg += "）"
            elif _slip is not None:
                _seg += "（按期）"
        if _b["overdue"]:
            _seg += f"，逾期 {len(_b['overdue'])} 项"
        _prog_parts.append(_seg)
    if _prog_parts:
        lines.append("**计划进展。** " + "；".join(_prog_parts) + "。")
        lines.append("")

    # 优先关注：摘要给 Top 5，并明确总数；第 2 节列全量 Blocker，避免 4/5/6 三套数字
    _top_attention = blocker_list[:5]
    if small_sample:
        # 样本不足时的「优先关注」只是重复结论里那句「无有效 Bug」，不再单独占一段
        pass
    else:
        _head = (f"**优先关注（Top {len(_top_attention)} / 共 {len(blocker_list)} 个 Blocker）。**"
                 if blocker_list else "**优先关注。**")
        lines.append(_head)
        for _i, _it in enumerate(_top_attention, 1):
            _age = _age_days(_it.get("created"), snap_data_time)
            lines.append(f"{_i}. **{_it.get('id', '')}** — {_one_line(_it.get('title', ''))[:80]}"
                         f"（{_it.get('module', NA)}，{_zh_status(_it.get('status', ''))}"
                         f"{('，' + str(_age) + ' 天未解决') if _age is not None else ''}）")
        if not _top_attention:
            lines.append("1. 本期无未关闭 Blocker 或功能性阻塞；详见第 2 节。")
        lines.append("")
    lines.append(f"**排期影响。** {schedule_impact}")
    lines.append("")
    if gate_burndown and not small_sample:
        lines.append(f"**Gate 燃尽。** {gate_burndown}")
        lines.append("")
    # 摘要里的续航只在有数据时出现；没数据的情况第 5 节「EBL 待同步」会说明
    _ebl_has_data = bool(_ebl_enabled and _ebl_sum.get("available")
                         and _ebl_sum.get("latest_value") is not None)
    if _ebl_has_data:
        _ev = _ebl_sum.get("latest_value")
        _ed = _ebl_sum.get("latest_delta")
        _ed_txt = (f"，较上一版 {float(_ed):+.2f} {_ebl_sum.get('unit') or '天'}"
                   if _ed is not None else "")
        lines.append(f"**续航影响。** {_ebl_sum.get('latest_firmware') or '—'} "
                     f"{_ebl_sum.get('metric_label') or 'EBL 75th'} {_ev} {_ebl_sum.get('unit') or '天'}"
                     f"{_ed_txt}；数据时间 {_ebl_sum.get('source_as_of') or '—'}。")
        lines.append("")
    if not small_sample:
        lines.append(f"**质量影响。** {quality_impact}")
        lines.append("")
    if mgmt_actions:
        lines.append("**需要高管支持。** " + "；".join(a.rstrip("。") for a in mgmt_actions) + "（见第 3 节）。")
    elif _bringup_enabled and _bringup_inprog:
        lines.append("**需要高管支持。** 确认 bring up 资源与验证范围，避免 CP0/UI lock 被动顺延（见第 3 节）。")
    else:
        lines.append("**需要高管支持。** 无 — 项目按当前节奏推进。")
    lines.append("")
    # 数据可信度：一行小字收尾，说明数据能不能用来下结论
    if small_sample:
        lines.append(f"<sub>数据可信度：快照 {snap_data_time}；{_baseline_note}；"
                     + (f"{_non_bug_note} 条非 Bug 单不计入；"
                        if _non_bug_note is not None else "")
                     + f"有效样本 {_valid_total} 条"
                     + (f"（在册 {total} 条，{_noise_count} 条测试/占位单已过滤）"
                        if _noise_count else f"（在册 {total} 条）")
                     + "，健康分与比率本期不输出"
                     + (f"；问题日统计截至 {_daily_last}（滞后 {_daily_lag} 天）"
                        if _daily_lag is not None and _daily_lag > 1 else "")
                     + "。</sub>")
    else:
        lines.append(f"<sub>数据可信度：快照 {snap_data_time}；{_baseline_note}；"
                     f"历史覆盖 {baseline['coverage_days']} 天；"
                     f"{_non_bug_note if _non_bug_note is not None else NA} 条非 Bug 单不计入评分"
                     f"{_legacy_note}{_lag_note}；报告健康分 {score}/100（{health_status}）。</sub>")
    lines.append("")
    lines.append("---")
    lines.append("")

    # 2. 关键问题
    lines.append("### 2. 关键问题")
    lines.append("")
    key_rows = []
    for it in blocker_list:
        if not any(r["ref"] == it.get("id") for r in key_rows):
            key_rows.append(dict(prio="P1", issue=_one_line(it.get("title", "")),
                                 sched="阻断核心功能或 Gate 准入，需要优先关闭。",
                                 qual=f"Blocker — {it.get('module', NA)}；{_zh_status(it.get('status', ''))}。",
                                 ms=dev_milestone, owner=_short_name(it.get("developer")),
                                 ref=it.get("id") or "-"))
    if not blocker_list:
        for it in functional_blockers[:3]:
            if not any(r["ref"] == it.get("id") for r in key_rows):
                key_rows.append(dict(prio="P1", issue=_one_line(it.get("title", "")),
                                     sched="阻断功能性验证。",
                                     qual=f"功能性 Blocker — {it.get('module', NA)}；用户可感知失败，严重度高。",
                                     ms=dev_milestone, owner=_short_name(it.get("developer")),
                                     ref=it.get("id") or "-"))
    if not key_rows and small_sample and sample_bugs:
        for b in sample_bugs[:3]:
            _age = _age_days(b.get("created"), snap_data_time)
            key_rows.append(dict(
                prio="P2", issue=_one_line(b.get("title", "")),
                sched="先确认责任人与复现证据，再决定关闭或升级。",
                qual=(f"{b.get('sev_raw') or b.get('sev') or '未分级'} / New；"
                      f"{b.get('module', NA)}；"
                      f"{'未分派' if not b.get('developer') else _short_name(b.get('developer'))}；"
                      f"{('已存在 ' + str(_age) + ' 天') if _age is not None else '创建日期缺失'}。"),
                ms=dev_milestone, owner="待分派", ref=b.get("id") or "-"))
    if _bringup_enabled and _bringup_inprog:
        key_rows.insert(0, dict(
            prio="P1",
            issue=f"Bring up {len(_bringup_inprog)} 项集中在 {_bringup_window or '本周'} 到期，"
                  f"{_bringup_finish_txt or 'Bring up finish 日期未配置'}。",
            sched="节点滑移会直接顺延 CP0/UI lock。",
            qual=f"已完成 {_bringup_done}/{len(_bringup_nodes)}；"
                 f"最早 {min(_bringup_due_dates) if _bringup_due_dates else '—'} 到期。",
            ms=dev_milestone, owner="Bring-up 负责人", ref="bring up 计划"))
    if fail_by_bc and not key_rows:
        tf = fail_by_bc[0]
        key_rows.append(dict(prio="P2", issue=f"{tf.get('module', '')} 模块：{tf.get('bc', 0)} 条未解决 BC。",
                             sched="对下一个里程碑窗口构成模块级风险。",
                             qual=f"模块 FAIL（{tf.get('b', 0)} 个 Blocker / {tf.get('c', 0)} 个 Critical / "
                                  f"{tf.get('unresolved', 0)} 条未解决）。",
                             ms=dev_milestone, owner=NA, ref="-"))
    if _phase_risk:
        _ph0, _r0 = next(iter(_phase_risk.items()))
        _b0 = _r0["block"]
        key_rows.insert(0, dict(
            prio="P1",
            issue=f"{_ph0} 阶段节点已过 {_r0['late']} 天，{_b0['total']} 个特性仅签收 "
                  f"{len(_b0['signed'])} 个、{len(_b0['overdue'])} 项集成到期。",
            sched=f"继续以「进行中」挂起会顺延后续阶段与 {(_next_gate or {}).get('name') or dev_milestone}。",
            qual=f"集成签收 {_b0['pct']}%；节点日期 {_b0['gate'].isoformat()}；"
                 f"未签收 {len(_b0['open'])} 个特性。",
            ms=_ph0, owner="项目经理 + 集成负责人", ref=f"{_ph0} 计划"))
    if not key_rows:
        key_rows.append(dict(
            prio="—", issue="本期无需升级的关键问题。",
            sched="—",
            qual=(f"在册 {total} 条问题均为测试/占位单，已过滤。" if _noise_count
                  else "未关闭 Blocker 为 0。"),
            ms=dev_milestone, owner="—", ref="—"))
    _no_issue_at_all = (small_sample and not sample_bugs and not blocker_list
                        and not _phase_risk and not _bringup_inprog)
    if _no_issue_at_all:
        # 没有有效缺陷时，一张「本期无需升级」的空表只是占版面
        lines.append("本期没有可分析的有效缺陷，无需升级的关键问题"
                     + (f"（在册 {total} 条为测试/占位单，已过滤）" if _noise_count
                        else "（未关闭 Blocker 0 个）")
                     + "；风险判断以第 4 节里程碑和第 5 节阶段签收为准。")
        lines.append("")
    else:
        lines.append(f"**共 {len(key_rows)} 项。**" if key_rows else "")
        lines.append("| 优先级 | 关键问题 | 影响 | 负责人 / 里程碑 | CR |")
        lines.append("|---|---|---|---|---|")
        for r in key_rows:
            lines.append(f"| {r['prio']} | {_cell(r['issue'])} | {_cell(r['qual'])} | "
                         f"{_cell(r['owner'])} · {_cell(r['ms'])} | <span class='nb-nowrap'>{_cell(r['ref'])}</span> |")
        lines.append("")

        # 2.1 稳定性问题专项：死机 / 重启 / 冻屏类 CR 单列，避免被「关键问题」
        # 里的 Blocker 列表淹没（这类问题往往严重度不高但直接伤体验）。
        lines.extend(stability.render(ctx.get("snap") or {}))
    lines.append("---")
    lines.append("")

    # 3. 行动项与待决策
    lines.append("### 3. 行动项与待决策")
    lines.append("")
    lines.append("**行动项**")
    lines.append("")
    actions = []
    _covered = set()

    def _module_owner(m):
        _tl = m.get("top_list") or []
        if not _tl:
            _name = m.get("module")
            for _mod in modules:
                if _mod.get("module") == _name:
                    _tl = _mod.get("top_list") or []
                    break
        for it in _tl:
            _o = _short_name(it.get("developer"))
            if _o not in (NA, "待指派"):
                return _o
        return "模块负责人"

    for it in blocker_list[:3]:
        _owner = _short_name(it.get("developer"))
        if _owner == NA:
            _owner = "问题负责人"
        _due = _capped_due(3)
        actions.append(dict(
            key=f"issue:{it.get('id')}" if it.get("id") else "",
            prio="P1",
            act=f"关闭 {it.get('id', '')} —— {_shorten_title(_one_line(it.get('title', '')))}"
                f"（{it.get('module', '')}，Blocker/{_zh_status(it.get('status', ''))}）并完成验证。",
            owner=_owner, due=_due,
            outcome="Blocker 关闭，验证证据归档。",
            ms=_milestone_for_due(_due)))
        if it.get("id"):
            _covered.add(it.get("id"))
    _extra_func = [it for it in functional_blockers if it.get("id") not in _covered]
    if len(_extra_func) > 1:
        _func_owner = _short_name(_extra_func[0].get("developer"))
        if _func_owner == NA:
            _func_owner = "固件负责人"
        _due = _capped_due(3)
        actions.append(dict(
            key="functional_blockers",
            prio="P1",
            act=f"在 {dev_milestone} gate 前清掉剩余 {len(_extra_func)} 个用户可感知的功能性 Blocker。",
            owner=_func_owner,
            due=_due,
            outcome="功能性 Blocker 数量归零。",
            ms=_milestone_for_due(_due)))
    # 逾期 Gate 必须有恢复计划，不能只在里程碑表里标红。
    if plan_schedule and (blocker_count > 0 or functional_blockers):
        _today_d2 = _sv_date(today) or datetime.date.today()
        _late_ms = [m for m in plan_schedule["milestones"]
                    if m.get("date") and m["date"] < _today_d2
                    and m.get("status") == "in-progress"
                    and m.get("index") != plan_schedule["primary"]["index"]]
        if _late_ms:
            _m0 = _late_ms[0]
            _late_days = (_today_d2 - _m0["date"]).days
            _due_g = _capped_due(2)
            actions.append(dict(
                key=f"gate-recovery:{_m0['name']}",
                prio="P1",
                act=f"为逾期 {_m0['name']}（计划 {_m0['date'].isoformat()}，已过 {_late_days} 天）"
                    f"补恢复计划：确认剩余工作、责任人和新的完成日期。",
                owner="项目经理", due=_due_g,
                outcome="逾期 Gate 有明确恢复日期，不再以「进行中」挂起。",
                ms=_milestone_for_due(_due_g)))
    for tf in fail_by_bc[:2]:
        _due = _business_day_after(today, 10)
        actions.append(dict(
            key=f"module:{tf.get('module', '')}",
            prio="P2",
            act=f"对 {tf.get('module', '')} 发起专项冲刺，压降 {tf.get('open_bc_count', tf.get('bc', 0))} 条未解决 BC。",
            owner=_module_owner(tf), due=_due,
            outcome=f"{tf.get('module', '')} 恢复 PASS。",
            ms=_milestone_for_due(_due)))
    # 开发初期没有 Blocker 时，bring up 的进行中节点就是本期真正的执行动作。
    # 9 项集中在 11-28～30 到期，必须拆出 Top 3 + 汇总项，不能只写「保持节奏」。
    if _bringup_inprog:
        for _n in _bringup_inprog[:3]:
            _due_raw = str(_n.get("cwvDate") or _n.get("doneDate") or "")[:10]
            _due = _due_raw or _capped_due(3)
            _nm = _n.get("name") or _n.get("label") or "bring up 节点"
            actions.append(dict(
                key=f"bringup:{_nm}",
                prio="P1",
                act=f"完成 {_nm} bring up 并归档验证结果（计划完成日 {_due_raw or '未配置'}）。",
                owner=_short_name(_n.get("owner")) if _n.get("owner") else "Bring-up 负责人",
                due=_due,
                outcome=f"{_nm} 点亮/功能验证通过，风险关闭。",
                ms=_milestone_for_due(_due)))
        if len(_bringup_inprog) > 3:
            _rest = len(_bringup_inprog) - 3
            _last_due = _bringup_due_dates[-1] if _bringup_due_dates else _capped_due(5)
            actions.append(dict(
                key="bringup:remaining",
                prio="P1",
                act=f"其余 {_rest} 项 bring up 集中在 {_bringup_window or '本周'} 到期，按日跟踪并升级阻塞项。",
                owner="Bring-up 负责人",
                due=_last_due,
                outcome=f"{_rest} 项 bring up 按计划完成或提前暴露风险。",
                ms=_milestone_for_due(_last_due)))
    if small_sample and sample_bugs and not any(a.get("key", "").startswith("issue:") for a in actions):
        _b = sample_bugs[0]
        _due = _capped_due(3)
        actions.append(dict(
            key=f"triage:{_b.get('id')}",
            prio="P2",
            act=f"确认 {_b.get('id')}（{_one_line(_b.get('title', ''))[:50]}）的责任人与复现证据；"
                "证据不足则转设计确认，证据充分则给出修复日期。",
            owner="测试负责人",
            due=_due,
            outcome="有效缺陷有责任人与修复计划。",
            ms=_milestone_for_due(_due)))
    # 阶段节点已过而特性未签收：必须落成行动项，否则它只会以「进行中」挂在里程碑表里。
    if _phase_risk:
        _ph0, _r0 = next(iter(_phase_risk.items()))
        _b0 = _r0["block"]
        _due = _capped_due(2)
        actions.append(dict(
            key=f"phase:{_ph0}",
            prio="P1",
            act=f"逐条确认 {_ph0} 未签收 {len(_b0['open'])} 个特性的集成日期与责任人，"
                f"锁定 {_ph0}（节点 {_b0['gate'].isoformat()}，已过 {_r0['late']} 天）"
                "关门或顺延的结论。",
            owner="项目经理 + 集成负责人",
            due=_due,
            outcome=f"{_ph0} 签收状态与阶段日期一致，不再挂起。",
            ms=_milestone_for_due(_due)))
    # EBL 数据源已配但没数据时，唯一有意义的动作是把首次同步做掉，否则续航永远是空白。
    if _ebl_missing and not _ebl_enabled:
        _due = _capped_due(5)
        actions.append(dict(
            key="ebl:first-sync",
            prio="P2",
            act="完成 EBL 数据源首次同步并回填基线版本，让续航进入日报与周报。",
            owner="项目经理",
            due=_due,
            outcome="EBL 有同期数据，续航影响可量化。",
            ms=_milestone_for_due(_due)))
    if not actions:
        _due = _capped_due(10)
        actions.append(dict(
            key="general:cadence",
            prio="P2",
            act="按当前计划推进并保持每日 CR 增量复盘；本期无新增 Blocker，暂不调整资源。",
            owner="项目经理", due=_due,
            outcome="里程碑保持在基线。",
            ms=_milestone_for_due(_due)))
    # 同一条动作只留一次，最多 6 条，避免执行清单被重复行占满
    _seen_act, _uniq = set(), []
    for a in actions:
        _k = a.get("key") or a["act"][:80]
        if _k not in _seen_act:
            _seen_act.add(_k)
            _uniq.append(a)
    actions = _uniq[:6]
    ledger = _record_action_ledger(project_key, actions, today, modules,
                                   unresolved_bc, functional_blockers)
    if ledger and ledger.get('available'):
        lines.append(
            f"**行动连续性：** 上期 {ledger['prior_count']} 条"
            f"（结转 {ledger['carried']} 条、新增 {ledger['new']} 条） · "
            f"逾期 {ledger['overdue']} 条 · 已关闭 {ledger['cleared']} 条"
            f"（上期报告 {ledger.get('prior_date')}）。")
        lines.append("")
    # 没有上期台账是常态（首次报告或项目改名），不必在正式报告里解释内部存储状态
    _ledger_status_cn = {"new": "新增", "carried": "结转", "overdue": "逾期"}
    if len(actions) <= 2:
        # 只有一两条行动时，八列表格比内容还重，直接一句话一条
        for a in actions:
            _k = a.get('key')
            _status = _ledger_status_cn.get((ledger or {}).get('status', {}).get(_k, ''), '') if _k else ''
            lines.append(f"- **{a['prio']}｜{_cell(a['owner'])}，{a['due']} 前** — {_cell(a['act']).rstrip('。')}"
                         f"（保护 {_cell(a['ms'])}；完成标准：{_cell(a['outcome']).rstrip('。')}"
                         + (f"；{_status}" if _status else "") + "）")
    else:
        lines.append("| 优先级 | 后续行动 | 负责人 | 截止日 | 保护 Gate | 完成标准 | 状态 | 首次提出 |")
        lines.append("|---|---|---|---|---|---|---|---|")
        for a in actions:
            _k = a.get('key')
            _status = _ledger_status_cn.get((ledger or {}).get('status', {}).get(_k, ''), '-') if _k else '-'
            _first = (ledger or {}).get('first_seen', {}).get(_k, '-') if _k else '-'
            lines.append(f"| {a['prio']} | {_cell(a['act'])} | {_cell(a['owner'])} | {a['due']} | "
                         f"{_cell(a['ms'])} | {_cell(a['outcome'])} | {_status} | {_first} |")
    if ledger and ledger.get('cleared_rows'):
        lines.append("")
        lines.append("**本期已关闭**")
        for c in ledger['cleared_rows'][:5]:
            lines.append(f"- {c.get('action_key')} — {_shorten_title(c.get('title') or '', 80)}"
                         f"（{c.get('closed_reason') or '证据确认'}）")
    # 承诺兑现率：只看「已该有结果」的承诺，未到期的不算欠账。
    # 放在行动清单之后：先看这周要做什么，再看历史上答应的做到没有。
    if _commitment and _commitment.get('available'):
        try:
            from services import commitment as _commitment_svc
            _cnt_note = _commitment_svc.render_note(_commitment)
        except Exception:
            _cnt_note = ''
        if _cnt_note:
            lines.append("")
            lines.append(_cnt_note)
        _esc_rows = _commitment.get('escalations') or []
        if _esc_rows:
            lines.append("")
            lines.append("**需要升级的承诺**")
            lines.append("")
            for _e in _esc_rows[:3]:
                _late = (f"逾期 {_e['days_overdue']} 天" if _e.get('days_overdue')
                         else f"已挂 {_e.get('seen_count')} 期")
                lines.append(f"- {_e.get('short') or _shorten_title(_e.get('title') or _e.get('key') or '', 60)}"
                             f"（{_e.get('owner') or '未指派'}，承诺 {_e.get('due') or '无截止日'}；{_late}）")
    lines.append("")
    lines.append("**待决策**")
    lines.append("")
    dec_rows = []
    _dec_due = _capped_due(5)
    # 决策截止必须早于 Gate，否则「决策」本身就会拖过里程碑；Gate 已过时不再回压到今天之前。
    if plan_schedule:
        try:
            _gate_day = plan_schedule["primary"]["date"]
            _gate_cut = _business_day_before(_gate_day, 2)
            if _gate_cut >= _today_day and _dec_due > _gate_cut:
                _dec_due = _gate_cut
        except Exception as e:
            logger.debug('忽略异常: %s', e)
    if _phase_risk:
        _ph0, _r0 = next(iter(_phase_risk.items()))
        _b0 = _r0["block"]
        dec_rows.append(dict(
            dec=f"{_ph0} 带项过 Gate 还是顺延阶段节点。",
            why=f"{_ph0} 节点 {_b0['gate'].isoformat()} 已过 {_r0['late']} 天，"
                f"{_b0['total']} 个特性只签收 {len(_b0['signed'])} 个（{_b0['pct']}%）。",
            owner="项目经理 / 研发负责人", by=_capped_due(1), gate=_ph0,
            impact="继续挂起会让后续阶段与 SQR 节点整体后移。"))
    if blocker_count > 5:
        _whys = [f"{blocker_count} 个未关闭 Blocker 分布在 {mods_with_blockers} 个模块"
                 + (f"（{_blk_top_mods}）" if _blk_top_mods else "")]
        if _oldest_blk_days is not None:
            _whys.append(f"最久一条已 {_oldest_blk_days} 天")
        if _gate_wd and _gate_wd > 0 and _gate_pace is not None and _next_gate:
            _whys.append(f"距 {_next_gate.get('name')}（{_gate_date_txt}）仅 {_gate_wd} 个工作日，"
                         f"需每工作日净关 {_gate_pace} 个 Blocker")
        dec_rows.append(dict(dec="升级资源，清空 Blocker 积压。", why="；".join(_whys) + "。",
                             owner="项目经理 + 固件负责人", by=_dec_due, gate=dev_milestone,
                             impact=f"MR1 准入条件 Blocker=0 受阻断（当前 {blocker_count} 个）。"))
    if fail_rate > 0.4:
        dec_rows.append(dict(dec="批准针对 FAIL 模块的专项质量冲刺。",
                             why=f"模块通过率 {pass_rate}%（{fail_modules}/{total_modules} 个模块 FAIL）低于 80% 容忍线。",
                             owner="质量负责人", by=_dec_due, gate=dev_milestone,
                             impact="就绪度下降，存在排期滑移风险。"))
    if functional_blockers and len(functional_blockers) > 3:
        _fb_mods = len({str(it.get('module') or '') for it in functional_blockers if it.get('module')})
        _fb_share = round(len(functional_blockers) / max(blocker_count, 1) * 100)
        dec_rows.append(dict(dec="批准上调功能性 Blocker 优先级。",
                             why=f"{len(functional_blockers)} 个功能性 Blocker（占全部 Blocker 的 {_fb_share}%），"
                                 f"分布在 {_fb_mods} 个模块，功能流程被阻断。",
                             owner="项目经理", by=_dec_due, gate=dev_milestone,
                             impact="发布 gate 被阻断。"))
    if score < 60:
        dec_rows.append(dict(dec="重新校准里程碑或交付日期。",
                             why=f"健康分 {score}/100 低于阈值。",
                             owner="项目经理 / 管理层", by=_dec_due, gate=dev_milestone,
                             impact="里程碑滑移，需要治理评审。"))
    if not dec_rows and _bringup_enabled and _bringup_inprog:
        dec_rows.append(dict(
            dec="是否为 Bring up finish 加派资源或压缩验证范围。",
            why=f"{len(_bringup_inprog)} 项 bring up 集中在 {_bringup_window or '本周'} 到期，"
                f"{_bringup_finish_txt or 'finish 日期未配置'}；当前资源无法保证全部按期关闭。",
            owner="项目经理 / 硬件负责人", by=_capped_due(1), gate=dev_milestone,
            impact="Bring up finish 与 CP0/UI lock 顺延。"))
    if not dec_rows:
        # 没有真实决策时不再往表里塞「本期无需高管决策」这种占位行，直接给一句话。
        lines.append("本期无需高管决策；按当前计划节奏推进。")
        lines.append("")
        lines.append("---")
        lines.append("")
    else:
        _dec_options = {
            "升级资源": "A 加派 2 名固件并锁定关闭顺序（建议）；B 降级 2 个非核心 Blocker，保 Gate",
            "批准针对 FAIL": "A 启动 2 周专项冲刺（建议）；B 接受 FAIL 模块进入下一阶段并加监控",
            "批准上调功能性": "A 上调为 P0 并每日复盘（建议）；B 维持现优先级，接受体验风险",
            "重新校准": "A 校准 RRR 并砍非核心范围（建议）；B 保日期、追加资源",
            "是否为": "A 加派 2 名 bring-up 资源并保留缓冲（建议）；B 压缩验证范围，保 11-30 日期",
            "CP0 带项": "A 带项过 Gate，为未签收特性设定补救日期（建议）；B 顺延 CP0 节点并重排后续阶段",
            "CP1 带项": "A 带项过 Gate，为未签收特性设定补救日期（建议）；B 顺延 CP1 节点并重排后续阶段",
            "CP2 带项": "A 带项过 Gate，为未签收特性设定补救日期（建议）；B 顺延 CP2 节点并重排后续阶段",
        }
        for d in dec_rows:
            _opt = next((v for k, v in _dec_options.items() if str(d.get("dec", "")).startswith(k)), "—")
            d["option"] = _opt
        lines.append("| 待决策事项 | 选项与建议 | 决策负责人 | 决策截止 | 保护 Gate | 延迟影响 |")
        lines.append("|---|---|---|---|---|---|")
        for d in dec_rows[:5]:
            lines.append(f"| {_cell(d['dec'])} —— {_cell(d['why'])} | {_cell(d['option'])} | "
                         f"{_cell(d['owner'])} | {d['by']} | {_cell(d['gate'])} | {_cell(d['impact'])} |")
        lines.append("")
        lines.append("---")
        lines.append("")

    # 4. 里程碑就绪
    lines.append("### 4. 里程碑就绪")
    lines.append("")
    _milestones = get_project_milestones(project_key)
    _today_d = _datetime_str_to_date(today) or datetime.date.today()
    if _ms_rows:
        # 里程碑以计划库全部里程碑计划为准（bring up + Device SW），
        # 否则表里只有 bring up 起止两个节点，CP1/SQR 这些真正要排的 Gate 全都看不见。
        # 已经关闭的里程碑对未来决策没有价值，压成一行；表格只留还要盯的 Gate。
        _done_ms = [r for r in _ms_rows
                    if (r["status"] or "") in ("done", "completed", "closed")]
        _live_ms = [r for r in _ms_rows if r not in _done_ms]
        if _done_ms:
            _done_names = "、".join(
                f"{r['name']}（{r['date'].isoformat()}）" if r["date"] else r["name"]
                for r in _done_ms)
            lines.append(f"**已完成 {len(_done_ms)} 个：** {_done_names}。")
            lines.append("")
        if not _live_ms:
            lines.append("计划库中的里程碑已全部关闭，当前没有待跟踪的 Gate。")
            lines.append("")
        lines.append("| 里程碑 | 计划日期 | 状态 | 距 Gate | 计划来源 | 风险说明 |")
        lines.append("|---|---|---|---|---|---|")
        for _r in _live_ms:
            _status = _r["status"] or "pending"
            _name = _r["name"]
            _cat = _r["category"]
            # 阶段 Gate（CP0/CP1/CP2）统一以计划库 Feature 计划的阶段节点日期为准，
            # 避免同一封日报里摘要写 12-19、里程碑表写 12-25 两套日期。
            _r_date = _r["date"]
            _src = _r["plan"]
            _pb = _phase_blocks.get(str(_name or "").strip().upper())
            if _pb and _pb.get("gate") and str(_name or "").strip().upper() in _phase_risk:
                _r_date = _pb["gate"]
                _src = _pb.get("plan_name") or _src
                if _pb.get("signed") and not _pb.get("open"):
                    _status = "done"
                elif _r_date < _today_d:
                    _status = "delayed"
                else:
                    _status = "in-progress"
            # 「计划来源」列已经写明是哪份计划，名称里再带一次「Device SW」前缀只是噪声；
            # 只有分类既不在计划名里、也不在节点名里时才补前缀（如 Bring up 的子系统）。
            if (_cat and _cat.lower() not in _name.lower()
                    and _cat.lower() not in str(_src or "").lower()):
                _name = f"{_cat} {_name}"
            if not _r_date:
                lines.append(f"| {_cell(_name)} | — | {_zh_status(_status)} | — | "
                             f"{_cell(_src)} | 计划库未填写日期，待排期。 |")
                continue
            _days = (_r_date - _today_d).days
            if _status in ("done", "completed", "closed"):
                _days_txt = "已关闭"
                _reason = "已完成关闭。"
            elif _days < 0:
                _days_txt = _gate_gap_text(_days)
                _reason = f"{_gate_gap_text(_days)}仍未完成，需要给出恢复日期与责任人。"
            elif _days <= 3:
                _days_txt = _gate_gap_text(_days)
                _reason = "近期 Gate，先确认准入条件与签收证据。"
            else:
                _days_txt = _gate_gap_text(_days)
                _reason = "未来 Gate。"
            lines.append(f"| {_cell(_name)} | {_r_date.isoformat()} | {_zh_status(_status)} | "
                         f"{_days_txt} | {_cell(_src)} | {_cell(_reason)} |")
        lines.append("")
        _overdue = [r for r in _ms_rows
                    if r["date"] and r["date"] < _today_d
                    and r["status"] not in ("done", "completed", "closed")]
        _overdue_txt = (f"另有 {', '.join(r['name'] for r in _overdue)} 已过计划日期仍未关闭，需优先处理。"
                        if _overdue else "")
        if _next_gate:
            _gate_days = (_next_gate["date"] - _today_d).days
            _gate_txt = (f"下一个 Gate 是 **{_next_gate['name']}**（{_next_gate['plan']}，"
                         f"{_next_gate['date'].isoformat()}，{_gate_gap_text(_gate_days)}）")
        else:
            _gate_txt = "计划库里没有待关闭的里程碑"
        _phase_txt = f"{_phase_risk_txt}。" if _phase_risk_txt else ""
        _sign_cond = ""
        if _phase_blocks:
            _sign_parts = [f"{_p} {len(_b['signed'])}/{_b['total']}"
                           for _p, _b in _phase_blocks.items()]
            _sign_cond = "阶段准入：" + "、".join(f"{_s} 特性签收" for _s in _sign_parts) + "。"
        _gate_verdict = (
            f"Blocker {blocker_count} 个（{'已达到 0' if blocker_count == 0 else '未达到 0'}）、"
            f"功能性 Blocker {len(functional_blockers)} 个"
            f"（{'已达到 0' if not functional_blockers else '未达到 0'}）"
        )
        lines.append(
            f"**里程碑判断：** 计划库（{'、'.join(dict.fromkeys(r['plan'] for r in _ms_rows))}）"
            f"为本报告提供排期；{_gate_txt}。{_overdue_txt}{_phase_txt}"
            f"准入条件：{_gate_verdict}。{_sign_cond}"
        )
        # 速率外推：把「现在有几条」变成「按这个速度 Gate 当天剩几条」
        # 用的是绝对条数而不是比率，小样本项目同样成立，所以不受 small_sample 限制
        _fc_line = forecast.render_line(_gate_forecast)
        if _fc_line:
            lines.append("")
            lines.append(_fc_line)
    elif plan_schedule:
        lines.append("| 里程碑 | 计划日期 | 状态 | 距 Gate | 风险说明 |")
        lines.append("|---|---|---|---|---|")
        for _m in plan_schedule["milestones"]:
            _status = _m["status"] or "pending"
            _name = _m["name"]
            if _m["category"] and _m["category"].lower() not in _name.lower():
                _name = f"{_m['category']} {_name}"
            if not _m["date"]:
                lines.append(f"| {_cell(_name)} | — | {_zh_status(_status)} | — | "
                             f"计划库未填写日期，待排期。 |")
                continue
            _days = (_m["date"] - _today_d).days
            if _status == "done":
                _days_txt = "已关闭"
                _reason = "已完成关闭。"
            elif _status == "in-progress":
                _days_txt = f"{_days:+d} 天"
                if _days < 0:
                    _reason = f"已超过计划日期 {abs(_days)} 天，仍在进行；需要确认剩余工作量与恢复日期。"
                else:
                    _reason = "当前阶段；未关闭 Blocker 与超期问题是关键路径。"
            else:
                _days_txt = f"{_days:+d} 天"
                if _days < 0:
                    _reason = f"计划日期已过 {abs(_days)} 天仍未开始（状态待更新），需要确认是否已漏排或延期。"
                elif _m["date"] > plan_schedule["primary"]["date"]:
                    _reason = "未来 Gate。"
                else:
                    _reason = "下一个签核 Gate。"
            lines.append(f"| {_cell(_name)} | {_m['date'].isoformat()} | {_zh_status(_status)} | "
                         f"{_days_txt} | {_cell(_reason)} |")
        lines.append("")
        _primary = plan_schedule["primary"]
        _gate_days = (_primary["date"] - _today_d).days
        _overdue = [m for m in plan_schedule["milestones"]
                    if m["date"] and m["index"] != _primary["index"] and m["date"] < _today_d
                    and m["status"] in ("pending", "todo", "not-started", "in-progress")]
        _overdue_txt = (f"另有 {', '.join(m['name'] for m in _overdue)} 已逾期仍未关闭，需优先处理。"
                        if _overdue else "")
        _plan_check = ""
        if _bringup_enabled and _bringup_due_dates:
            _finish = next((m for m in plan_schedule["milestones"]
                            if "bring up finish" in str(m.get("name") or "").lower()), None)
            _last_task = _sv_date(max(_bringup_due_dates))
            if _finish and _finish.get("date") and _last_task and _last_task > _finish["date"]:
                _plan_check = (f"**计划校核：** Bring up finish 里程碑写 {_finish['date'].isoformat()}，"
                               f"但 bring up 子任务最晚 {_last_task.isoformat()} 完成，"
                               f"里程碑早于子任务，建议先在计划库校正日期。")
        lines.append(
            f"**里程碑判断：** 计划库 `{plan_schedule.get('plan_name', '')}` 为本报告提供排期；"
            f"当前阶段为 {plan_schedule['primary_label']}，下一个 Gate 是 **{_primary['name']}**，"
            f"计划日期 {_primary['date'].isoformat()}（{_gate_days:+d} 天）。"
            f"{_overdue_txt}"
            f"未关闭 Blocker / 超期问题是当前关键路径。"
            f"准入条件：Blocker 为 0（当前 {blocker_count} 个），功能性 Blocker 为 0"
            f"（当前 {len(functional_blockers)} 个）。"
        )
        if _plan_check:
            lines.append("")
            lines.append(_plan_check)
    else:
        lines.append("| 里程碑 | 计划日期 | 实际日期 | 排期偏差 | 偏差 / 风险说明 |")
        lines.append("|---|---|---|---|---|")
        if not _milestones:
            # 不再伪造 SQR3a / SQR3b 等旧 Gate：计划库缺失时如实提示，
            # 避免报告里出现与项目当前阶段（如 MR0）不一致的里程碑。
            lines.append(f"| {_cell(dev_stage or '计划未配置')} | — | — | — | "
                         f"计划库未找到 `{_cell(project_name)}` 计划；请在「计划库」中创建并保存"
                         f"（如 {_cell(dev_stage or 'MR0')} 计划）。 |")
            lines.append("")
            lines.append(f"**里程碑判断：** 计划库不可用；当前阶段为 {dev_milestone}，"
                         f"请先在「计划库」中保存该阶段计划，再据此评估 gate 准入。")
        else:
            dev_upper = dev_stage.upper()
            _cur_ms = None
            for _m in _milestones:
                _st = _m["name"]
                _planned = _m["planned"] or "—"
                _actual = _m["actual"] or "—"
                _gap = "—"
                try:
                    if _m["planned"] and _m["actual"]:
                        _pd = _datetime_str_to_date(_m["planned"])
                        _ad = _datetime_str_to_date(_m["actual"])
                        if _pd and _ad:
                            _gap = f"{(_ad - _pd).days:+d} 天"
                except Exception as e:
                    logger.debug('忽略异常: %s', e)
                _st_upper = _st.upper()
                _is_current = (_st_upper in dev_upper or dev_upper.startswith(_st_upper)
                               or (_st_upper.split('/')[0] in dev_upper))
                if _is_current:
                    _cur_ms = _st
                _reason = ("当前进行中的里程碑；未关闭 Blocker 与超期问题是关键路径。"
                           if _is_current else "历史 Gate；本快照中无关闭记录。")
                lines.append(f"| {_cell(_st)} | {_cell(_planned)} | {_cell(_actual)} | {_gap} | {_cell(_reason)} |")
            lines.append("")
            if _cur_ms:
                _ms_note = (f"当前进行中的里程碑是 {_cur_ms}；按上表偏差落后于计划，是本次质量签核的主要 Gate。"
                            f"未关闭 Blocker / Critical 问题是关键路径。")
            else:
                _ms_note = f"{dev_milestone} 是本次质量签核的主要就绪 Gate。"
            lines.append(f"**里程碑判断：** {_ms_note}")
    # 外部依赖：谁没交付在压着哪个 Gate（台账为空时不出这一节）
    _dep_lines = dependencies.render_lines(_deps)
    if _dep_lines:
        lines.append("")
        lines.extend(_dep_lines)
    lines.append("")
    lines.append("---")
    lines.append("")

    # 5. 项目进展（EBL / bring up / 阶段特性作为 5.x 子节，跨项目章节号保持一致）
    # 章节骨架固定输出，避免无专项数据的项目（如 Santos）缺少 5 被结构契约判失败
    lines.append("### 5. 项目进展")
    lines.append("")
    if _bringup_enabled or _ebl_enabled or _ebl_missing or _phase_blocks:
        # 阶段总览：老板先看这张表，再决定要不要往下翻 5.x
        if _phase_blocks:
            _ov = []
            for _ph in ("CP0", "CP1", "CP2"):
                _b = _phase_blocks.get(_ph)
                if not _b:
                    continue
                _days = [d for d in (_datetime_str_to_date(n.get("cwvDate"))
                                     for n in _b["signed"]) if d]
                _last = max(_days) if _days else None
                _gate_d = _b.get("gate")
                _slip = (_last - _gate_d).days if (_last and _gate_d) else None
                if _b["signed"] and not _b["open"]:
                    _state = "已完成"
                elif _b["signed"]:
                    _state = "进行中"
                else:
                    _state = "未开始"
                if _state == "已完成":
                    _note = (f"晚 {_slip} 天" if _slip and _slip > 0 else "按期收口")
                    if _b.get("late"):
                        _note += f"，{len(_b['late'])} 个延期签收"
                else:
                    _note = f"未签 {len(_b['open'])} 个"
                    _nxt = _b.get("next") or {}
                    _nxt_d = _datetime_str_to_date(_nxt.get("planDate") or _nxt.get("date"))
                    if _nxt_d:
                        _note += f"，最近 {_nxt_d.isoformat()} 到期"
                _ov.append(f"| {_ph} | {_b['total']} | {len(_b['signed'])} | "
                           f"{_gate_d.isoformat() if _gate_d else NA} | "
                           f"{(_last.isoformat() if (_last and _state == '已完成') else '—')} | "
                           f"{_state}（{_note}） |")
            if _ov:
                lines.append("**阶段总览。**")
                lines.append("")
                lines.append("| 阶段 | 特性数 | 已签收 | 计划 Gate | 实际收口 | 状态 |")
                lines.append("|---|---|---|---|---|---|")
                lines.extend(_ov)
                lines.append("")
    _sub_no = 0
    if not (_bringup_enabled or _ebl_enabled or _phase_blocks):
        if _ebl_missing:
            lines.append("本期 EBL 数据源已配置但尚未同步，无续航数据；其余进展以第 4 节里程碑为准。")
        else:
            lines.append("本期无 EBL 或 bring up 专项数据；项目进展以第 4 节里程碑和第 6 节质量指标为准。")
        lines.append("")
    if _bringup_enabled:
        _sub_no += 1
        lines.append(f"#### 5.{_sub_no} bring up 进展")
        lines.append("")
        _nodes = sorted(
            _bringup_nodes,
            key=lambda n: int(n.get("index")) if str(n.get("index", "")).isdigit() else 0
        )
        _start_dates = []
        _end_dates = []
        for _n in _nodes:
            _s = _datetime_str_to_date(_n.get("planDate") or _n.get("date"))
            _e = _datetime_str_to_date(_n.get("cwvDate") or _n.get("doneDate"))
            if _s:
                _start_dates.append(_s)
            if _e:
                _end_dates.append(_e)
        _base_start = min(_start_dates) if _start_dates else None
        _win_start = _base_start.isoformat() if _base_start else NA
        _win_end = max(_end_dates).isoformat() if _end_dates else NA

        _counts = {"done": 0, "in-progress": 0, "pending": 0, "delayed": 0, "other": 0}
        for _n in _nodes:
            _st = str(_n.get("status") or "").strip().lower()
            if _st in ("done", "completed", "closed"):
                _counts["done"] += 1
            elif _st in ("in-progress", "in progress", "doing"):
                _counts["in-progress"] += 1
            elif _st in ("pending", "todo", "not-started"):
                _counts["pending"] += 1
            elif _st in ("delayed", "delay", "overdue"):
                _counts["delayed"] += 1
            else:
                _counts["other"] += 1
        _total_nodes = len(_nodes)
        _done_pct = round(_counts["done"] / max(_total_nodes, 1) * 100, 1)

        _categories = []
        for _n in _nodes:
            _cat = str(_n.get("category") or "").strip()
            if _cat and _cat not in _categories:
                _categories.append(_cat)
        _cat_txt = " / ".join(_categories[:3]) if _categories else NA

        lines.append(f"**计划来源：** 计划库 `{_bringup.get('plan_name', '')}` · {_cat_txt} · "
                     f"计划窗口 {_win_start} → {_win_end}")
        lines.append("")
        lines.append(f"**进展概览：** 共 {_total_nodes} 项 · 已完成 {_counts['done']}"
                     f"（{_done_pct}%） · 进行中 {_counts['in-progress']} · "
                     f"待开始 {_counts['pending']} · 延期 {_counts['delayed']}")
        lines.append("")
        if _bringup_inprog and _bringup_window:
            lines.append(f"> **关键路径：** 进行中的 {len(_bringup_inprog)} 项集中在 {_bringup_window} 到期；"
                         "只要有一项滑移，就会顺延 bring up 完成窗口，需要按日跟踪。")
            lines.append("")
        lines.append("> 项目处于开发初期，CR 数据尚少；以下以 bring up 计划执行状态补足本期进展。")
        lines.append("")
        lines.append("| 序号 | 节点 | 型号 | 厂商 | 开始 | 计划完成（CWW） | 实测签收 | 状态 |")
        lines.append("|---|---|---|---|---|---|---|---|")
        for _i, _n in enumerate(_nodes, 1):
            _s = _datetime_str_to_date(_n.get("planDate") or _n.get("date"))
            _e = _datetime_str_to_date(_n.get("cwvDate") or _n.get("date"))
            _done_day = _datetime_str_to_date(_n.get("doneDate"))
            _model, _vendor = _node_model_vendor(_n)
            _st = str(_n.get("status") or "").strip().lower()
            if _st in ("done", "completed", "closed"):
                _status_txt = "已完成"
            elif _st in ("in-progress", "in progress", "doing"):
                _status_txt = "进行中"
            elif _st in ("delayed", "delay", "overdue"):
                _status_txt = "延期"
            else:
                _status_txt = _zh_status(_st)
            lines.append(f"| {_i} | {_cell(_n.get('name', ''))} | {_cell(_model)} | {_cell(_vendor)} | "
                         f"{_s.isoformat() if _s else NA} | {_e.isoformat() if _e else NA} | "
                         f"{_done_day.isoformat() if _done_day else '—'} | {_status_txt} |")
        lines.append("")
        lines.append("> 「计划完成」取计划库的 CWW 完成日；「实测签收」取节点的 doneDate，"
                     "计划库未登记实际完成日时留 —，不能拿计划日顶替实测。")
        lines.append("")
        lines.append("---")
        lines.append("")

    # 5.x 阶段特性进展（CP0 / CP1 / …）：来自计划库的阶段特性清单
    _phase_sign_note_pending = True
    for _ph in ("CP0", "CP1", "CP2"):
        _blk = _phase_blocks.get(_ph)
        if not _blk:
            continue
        _sub_no += 1
        _gate = _blk["gate"]
        _gate_txt = NA
        if _gate:
            if _blk["gate_days"] is None:
                _gate_txt = _gate.isoformat()
            elif _blk["gate_days"] < 0:
                _gate_txt = f"{_gate.isoformat()}（已过 {abs(_blk['gate_days'])} 天）"
            elif _blk["gate_days"] == 0:
                _gate_txt = f"{_gate.isoformat()}（今天）"
            else:
                _gate_txt = f"{_gate.isoformat()}（还有 {_blk['gate_days']} 天）"
        lines.append(f"#### 5.{_sub_no} {_ph} 进展")
        lines.append("")
        lines.append(f"**计划来源：** 计划库 `{_blk['plan_name']}` · 阶段节点 {_gate_txt}")
        lines.append("")
        _signed_n = len(_blk["signed"])
        _open_n = len(_blk["open"])
        _late = _blk.get("late") or []
        _signed_days = {}
        for _n in _blk["signed"]:
            _d = _datetime_str_to_date(_n.get("cwvDate"))
            if _d:
                _signed_days[_d] = _signed_days.get(_d, 0) + 1
        _last_signed = max(_signed_days) if _signed_days else None
        # 结论先行：只看这一行就知道这个阶段成没成、晚没晚
        if _signed_n and not _open_n:
            _slip = (_last_signed - _gate).days if (_last_signed and _gate) else None
            if _slip is None:
                _slip_txt = "已全部签收"
            elif _slip <= 0:
                _slip_txt = "按期收口"
            else:
                _slip_txt = f"晚 {_slip} 天收口"
            lines.append(f"**结论。** {_ph} 已完成：{_blk['total']} 个特性全部拿到 Integration Ready 签收，"
                         f"阶段 Gate {_gate.isoformat() if _gate else NA}，"
                         f"实际 {_last_signed.isoformat() if _last_signed else NA} {_slip_txt}"
                         f"{('；其中 ' + str(len(_late)) + ' 个特性签收晚于计划') if _late else ''}。")
        else:
            lines.append(f"**结论。** {_ph} 进行中：已签收 {_signed_n}/{_blk['total']}"
                         f"（{_blk['pct']}%），未签收 {_open_n} 个，已逾期 {len(_blk['overdue'])} 个。")
        lines.append("")
        if len(_signed_days) >= 2:
            _seq = " → ".join(f"{_d.strftime('%m-%d')} 签 {_c} 个"
                              for _d, _c in sorted(_signed_days.items()))
            _rhythm = f"**签收节奏。** {_seq}"
            if _gate:
                _tail = sum(_c for _d, _c in _signed_days.items() if (_gate - _d).days <= 2)
                if 2 <= _tail < _signed_n:
                    _rhythm += f"；{_tail} 个集中在 Gate 前 2 天内完成，收口风险集中"
            lines.append(_rhythm + "。")
            lines.append("")
        if _late:
            _late_parts = []
            for _n in _late:
                _lpd = _datetime_str_to_date(_n.get("planDate") or _n.get("date"))
                _lcd = _datetime_str_to_date(_n.get("cwvDate"))
                _lag = (_lcd - _lpd).days if (_lpd and _lcd) else None
                _late_parts.append(f"{_cell(_n.get('name', ''))}（计划 {_lpd.isoformat() if _lpd else NA}，"
                                   f"签收 {_lcd.isoformat() if _lcd else NA}"
                                   f"{('，晚 ' + str(_lag) + ' 天') if _lag else ''}）")
            lines.append(f"**延期项。** {'；'.join(_late_parts)}；原因未登记，需补充。")
            lines.append("")
        if _open_n:
            lines.append(f"**概览：** {_blk['total']} 个特性 · 集成签收 {_signed_n}"
                         f"（{_blk['pct']}%） · 未签收 {_open_n} · 已逾期 {len(_blk['overdue'])}")
            lines.append("")
        if _phase_sign_note_pending and _blk["signed"]:
            lines.append("> 签收判定只认 Integration Ready 的 CWW；其它轨（Protocol Define / "
                         "Companion App / Device）完成但集成列空白，仍计为未签收（下同）。")
            lines.append("")
            _phase_sign_note_pending = False
        # 已完成的特性要逐条贴出来：只说「9/9」看不出交付了什么，评审时无法对齐范围。
        if _blk["signed"]:
            _signed_sorted = sorted(
                _blk["signed"],
                key=lambda n: str(n.get("cwvDate") or n.get("planDate") or ""))
            lines.append(f"**已签收特性（{len(_signed_sorted)}）。**")
            lines.append("")
            lines.append("| 特性 | 计划集成 | 集成签收（CWW） | 剩余 | 状态 |")
            lines.append("|---|---|---|---|---|")
            for _n in _signed_sorted:
                _spd = _datetime_str_to_date(_n.get("planDate") or _n.get("date"))
                _sd = _datetime_str_to_date(_n.get("cwvDate"))
                # 状态跟计划库节点保持一致（生成器里签收晚于计划日会显示「已延期」）
                _sn_st = str(_n.get("status") or "done").lower()
                _sn_txt = "已延期" if _sn_st == "delayed" else "已完成"
                lines.append(f"| {_cell(_n.get('name', ''))} | {_spd.isoformat() if _spd else NA} | "
                             f"{_sd.isoformat() if _sd else NA} | — | {_sn_txt} |")
            lines.append("")
        if not _blk["open"]:
            lines.append(f"> {_ph} 的特性已全部拿到 Integration Ready 签收，可进入下一阶段。")
            lines.append("")
        else:
            _next = _blk["next"] or {}
            _next_day = _datetime_str_to_date(_next.get("planDate") or _next.get("date"))
            _next_txt = ""
            if _next_day:
                _gap = (_next_day - _today_d).days
                _next_txt = (f"最近到期的是 {_cell(_next.get('name', ''))}（{_next_day.isoformat()}，"
                             f"{_gate_gap_text(_gap)}）")
            if _next_txt:
                lines.append(f"> **下一个到期：** {_next_txt}；"
                             f"{_ph} 阶段节点前需完成全部 {_blk['total']} 个特性的集成签收。")
                lines.append("")
            if _phase_sign_note_pending:
                lines.append("> 签收判定只认 Integration Ready 的 CWW；其它轨（Protocol Define / "
                             "Companion App / Device）完成但集成列空白，仍计为未签收（下同）。")
                lines.append("")
                _phase_sign_note_pending = False
            lines.append(f"**未签收特性（{len(_blk['open'])}）。**")
            lines.append("")
            lines.append(f"| 特性 | 计划集成 | 集成签收（CWW） | 剩余 | 状态 |")
            lines.append("|---|---|---|---|---|")
            for _n in _blk["open"][:10]:
                _pd = _datetime_str_to_date(_n.get("planDate") or _n.get("date"))
                _st = str(_n.get("status") or "pending").lower()
                # 与生成器同一套口径：未开始 / 未完成 / 已延期
                _st_txt = {"pending": "未开始", "delayed": "已延期"}.get(_st, "未完成")
                _rest = NA
                if _pd:
                    _rest = _gate_gap_text((_pd - _today_d).days)
                lines.append(f"| {_cell(_n.get('name', ''))} | {_pd.isoformat() if _pd else NA} | "
                             f"— | {_rest} | {_st_txt} |")
            if len(_blk["open"]) > 10:
                lines.append(f"| 其余 {len(_blk['open']) - 10} 项 | — | — | — | 未完成 |")
            lines.append("")
        lines.append("---")
        lines.append("")

    # 5.x EBL 电池寿命（仅配置了数据源的项目）
    if _ebl_enabled:
        _sub_no += 1
        try:
            _ebl_lines = ebl_data.build_report_lines(project_key, 5)
            if _ebl_lines:
                _ebl_lines[0] = f"#### 5.{_sub_no} EBL 电池寿命"
            lines.extend(_ebl_lines)
        except Exception as _ebl_err:
            lines.append(f"#### 5.{_sub_no} EBL 电池寿命")
            lines.append("")
            lines.append(f"EBL 数据暂不可用（{str(_ebl_err)[:80]}）。")
            lines.append("")
        lines.append("---")
        lines.append("")

    # EBL 已配置但没数据：摘要里既然写了「待同步」，正文就要有对应小节和动作，不能悬空。
    if _ebl_missing and not _ebl_enabled:
        _sub_no += 1
        lines.append(f"#### 5.{_sub_no} 续航（EBL）待首次同步")
        lines.append("")
        lines.append("**数据状态：** 项目已配置 EBL 数据源，但尚未取到任何版本数据，本期无法给出续航结论。")
        lines.append("")
        lines.append("**需要的动作：** 完成一次数据源同步并回填基线版本，之后续航才能按版本对比。")
        lines.append("")
        lines.append("---")
        lines.append("")

    # 5.x SPM Checklist 进度（eDart 实时按 component 查；项目无该组件则不出节）
    _spm = _spm_checklist_progress(project_key)
    if _spm:
        _sub_no += 1
        lines.append(f"#### 5.{_sub_no} SPM Checklist 进度")
        lines.append("")
        if _spm.get("error"):
            lines.append(f"**本期数据缺失** — eDart 查询失败（{_spm['error']}），"
                         f"下次生成会自动重试；本条清单的完成情况请以 eDart 页面为准。")
            lines.append("")
        else:
            _spm_head = (f"**共 {_spm['total']} 条** — 已关闭 {_spm['closed']} 条 · "
                         f"进行中 {_spm['in_progress']} 条 · 待开始 {_spm['open']} 条")
            if _spm.get("other"):
                _spm_head += f" · 其它 {_spm['other']} 条"
            _spm_head += f"（eDart 实时查询 {_spm['checked_at']}）"
            lines.append(_spm_head)
            lines.append("")
            lines.append("| 阶段 | 总数 | 已关闭 | 进行中 | 待开始 |")
            lines.append("|---|---|---|---|---|")
            for _p in _spm["by_phase"]:
                lines.append(f"| {_cell(_p['phase'])} | {_p['total']} | {_p['closed']} | "
                             f"{_p['in_progress']} | {_p['open']} |")
            lines.append("")
        lines.append("---")
        lines.append("")

    # v13.12.1：邮件同步的项目进展（iOS 上架 / 审核 / 客户结论等 CR 快照看不到的信息）
    # 放在第 5 节末尾、第 6 节之前；LLM 可用时按 Copilot 风格归纳，否则退回原文摘录。
    if ctx.get("include_mail_intel"):
        _mail_brief_inner = ""
        try:
            from services import mail_intel as _mail_intel
            _mail_brief_inner = _mail_intel.build_daily_brief(
                project_name, days=30, allow_refresh=True, use_llm=True)
        except Exception as _mb_exc:
            logger.debug('日报并入邮箱情报失败（忽略）: %s', _mb_exc)
        if _mail_brief_inner:
            _sub_no += 1
            lines.append(f"#### 5.{_sub_no} 邮件同步的项目进展（自动识别，近 30 天）")
            lines.append("")
            lines.extend(str(_mail_brief_inner).splitlines())
            lines.append("")
            lines.append("---")
            lines.append("")

    # 质量指标与趋势
    lines.append(f"### {_quality_no}. 质量指标与趋势")
    lines.append("")
    if _no_issue_at_all:
        # 有效样本为 0 时，一张全是「暂不可用」的指标表只是占版面
        lines.append("**本期不计算质量比率。** 有效样本 " + str(_valid_total) + " 条"
                     + (f"（在册 {total} 条中 {_noise_count} 条为测试/占位单，已过滤）"
                        if _noise_count else "")
                     + "，健康分、关闭率、通过率均无统计意义；质量信号以第 5 节阶段签收和第 4 节 Gate 为准。")
        lines.append("")
    else:
        lines.append("| 指标 | 上期 | 当前 | 变化 | 就绪标准 | 质量差距 | 趋势 |")
        lines.append("|---|---|---|---|---|---|---|")
        # 质量指标：上期 / 变化 / 趋势全部由历史快照算出；无基线才降级为暂不可用。
        p = prev or {}

        def _fmt_row(label, prev_txt, cur_txt, delta, expectation, gap, higher=False, pct=False):
            d_txt = _signed(delta, "%" if pct else "")
            trend = _trend(delta, higher_is_better=higher)
            return (label, prev_txt, cur_txt, d_txt, expectation, gap,
                    _trend_cn.get(trend, NA if trend == NA_TEXT else trend))

        qrows = []
        if baseline["available"]:
            qrows.append(_fmt_row("Blocker（未解决）", p.get("blocker"), blocker_count,
                                  _delta(blocker_count, p.get("blocker")), "0",
                                  f"分布在 {mods_with_blockers} 个模块", False))
            qrows.append(_fmt_row("Critical（未解决）", p.get("critical"), critical_count,
                                  _delta(critical_count, p.get("critical")), "Gate 前为 0",
                                  f"当前 {critical_count} 个未解决", False))
            qrows.append(_fmt_row("未解决 BC", p.get("bc"), bc_count,
                                  _delta(bc_count, p.get("bc")), "持续下降",
                                  (f"近 7 天未解决整体净变化 {_net7:+d}" if _net7 is not None
                                   else "按近 7 天新增 / 解决对比"), False))
            qrows.append(_fmt_row("累计关闭率 %", p.get("resolve_rate"), resolve_rate,
                                  _delta(resolve_rate, p.get("resolve_rate")), "≥80（全周期）",
                                  f"{'低于' if resolve_rate < 80 else '达到/高于'}目标", True, pct=True))
            _prev_open = round((p.get("unresolved") or 0) / max(p.get("total") or 1, 1) * 100, 1)
            qrows.append(_fmt_row("未解决率 %", _prev_open, open_rate,
                                  _delta(open_rate, _prev_open), "≤10",
                                  f"{'高于' if open_rate > 10 else '达到/低于'}目标", False, pct=True))
            qrows.append(_fmt_row("模块通过率 %", p.get("pass_rate"), pass_rate,
                                  _delta(pass_rate, p.get("pass_rate")), "≥80",
                                  f"{fail_modules} 个模块 FAIL", True, pct=True))
            t_new, t_res = p.get("today_new", 0), p.get("today_resolved", 0)
            _cur_today_net = today_new - today_resolved
            _prev_today_net = t_new - t_res
            _today_delta = _cur_today_net - _prev_today_net
            qrows.append(_fmt_row("当日新增 / 解决", f"{t_new} / {t_res}",
                                  f"{today_new} / {today_resolved}", _today_delta,
                                  "解决 ≥ 新增", f"未解决存量净变化 {_cur_today_net:+d}", False))
            _cur7_net = metrics.get("net7") if metrics.get("net7") is not None else (_resolved7 - _added7)
            _prev7_net = p.get("net7")
            if _prev7_net is None:
                _prev7_net = int(p.get("resolved7", 0) or 0) - int(p.get("added7", 0) or 0)
            qrows.append(_fmt_row("近 7 天新增 / 解决", f"{p.get('added7', 0)} / {p.get('resolved7', 0)}",
                                  f"{_added7} / {_resolved7}", _cur7_net - _prev7_net,
                                  "净增 ≤ 0", f"未解决存量净变化 {_cur7_net:+d}", False))
            _reopen_share = round(metrics["reopen"] / max(unresolved, 1) * 100)
            qrows.append(_fmt_row("重开", p.get("reopen"), metrics["reopen"],
                                  _delta(metrics["reopen"], p.get("reopen")),
                                  "0", f"当前 {metrics['reopen']} 条为 Reopened 状态（占未解决 {_reopen_share}%）",
                                  False))
            _stale_gap = (f"{metrics['stale']} 条未解决 BC 已超 {STALE_DAYS} 天"
                          + (f"，最长 {_oldest_stale_days} 天" if _oldest_stale_days else "")
                          + (f"（{_oldest_stale_txt.lstrip('最长 ')}）" if _oldest_stale_txt else ""))
            qrows.append(_fmt_row("超期 BC（>30 天）", p.get("stale"), metrics["stale"],
                                  _delta(metrics["stale"], p.get("stale")),
                                  "0", _stale_gap, False))
        else:
            qrows = [
                ("Blocker（未解决）", NA, blocker_count, NA, "0",
                 f"分布在 {mods_with_blockers} 个模块", NA),
                ("Critical（未解决）", NA, critical_count, NA, "Gate 前为 0",
                 f"当前 {critical_count} 个未解决", NA),
                ("未解决 BC", NA, bc_count, NA, "持续下降",
                 (f"近 7 天未解决整体净变化 {_net7:+d}" if _net7 is not None
                  else "按近 7 天新增 / 解决对比"), _trend_cn.get(risk_trend, risk_trend)),
                ("累计关闭率 %", NA, resolve_rate, NA, "≥80（全周期）",
                 f"{'低于' if resolve_rate < 80 else '达到/高于'}目标", NA),
                ("未解决率 %", NA, open_rate, NA, "≤10",
                 f"{'高于' if open_rate > 10 else '达到/低于'}目标", NA),
                ("模块通过率 %", NA, pass_rate, NA, "≥80",
                 f"{fail_modules} 个模块 FAIL", NA),
                ("当日新增 / 解决", NA, f"{today_new} / {today_resolved}", NA,
                 "解决 ≥ 新增", f"净变化 {today_resolved - today_new:+d}", _trend_cn.get(risk_trend, risk_trend)),
                ("近 7 天新增 / 解决", NA, f"{_added7} / {_resolved7}", NA,
                 "净增 ≤ 0", "新增流入与关闭的对比", _trend_cn.get(risk_trend, risk_trend)),
                ("重开", NA, metrics["reopen"], NA, "0",
                 f"当前 {metrics['reopen']} 条为 Reopened 状态（占未解决 "
                 f"{round(metrics['reopen'] / max(unresolved, 1) * 100)}%）",
                 f"暂不可用（{baseline['reason']}）"),
                ("超期 BC（>30 天）", NA, metrics["stale"], NA, "0",
                 f"{metrics['stale']} 条未解决 BC 已超 {STALE_DAYS} 天"
                 + (f"（{_oldest_stale_txt}）" if _oldest_stale_txt else ""),
                 f"暂不可用（{baseline['reason']}）"),
            ]
        if small_sample:
            # 样本不足时只留两行：有效计数 + 一句「比率不计算」，不再摆三行「暂不可用」。
            _prev_total = p.get("total")
            _bug = sample_bugs[0] if sample_bugs else {}
            _bug_age = _age_days(_bug.get("created"), snap_data_time) if _bug else None
            qrows = [
                ("有效未解决 Bug 数", _prev_total if _prev_total is not None else "—", _valid_unresolved,
                 _delta(_valid_unresolved, _prev_total), "0",
                 (f"在册 {total} 条中 {_noise_count} 条测试/占位单已过滤"
                  if _noise_count else f"有效样本 {_valid_total} 条，<5 条不计算比率"),
                 _trend_cn.get(overall_trend, overall_trend)),
            ]
            if _bug:
                qrows.append(("唯一有效未解决 Bug", "—", f"{_bug.get('id', NA)} / New", "—", "0",
                              f"{_bug.get('module', NA)}；"
                              f"{'未分派' if not _bug.get('developer') else _short_name(_bug.get('developer'))}；"
                              f"{('已存在 ' + str(_bug_age) + ' 天') if _bug_age is not None else '创建日期缺失'}",
                              "—"))
            qrows.append(("质量比率（关闭率 / 通过率）", "—", "不计算", "—", "有效样本 ≥5 后再评估",
                          f"有效样本仅 {_valid_total} 条，0% / 100% 均无统计意义", "—"))
        for q in qrows:
            lines.append(f"| {_cell(q[0])} | {_cell(q[1])} | {_cell(q[2])} | {_cell(q[3])} | "
                         f"{_cell(q[4])} | {_cell(q[5])} | {_cell(q[6])} |")
        lines.append("")
        if blocker_list:
            most_gap = blocker_list[0].get('title') or NA
            _top_owner = _short_name(blocker_list[0].get("developer"))
            if _top_owner == NA:
                _top_owner = "问题负责人"
            _top_due = _capped_due(3)
        elif small_sample and sample_bugs:
            _b = sample_bugs[0]
            most_gap = _b.get("title") or NA
            _top_owner = _short_name(_b.get("developer")) if _b.get("developer") else "待分派"
            _top_due = _capped_due(3)
        elif small_sample:
            most_gap = None
            _top_owner = "—"
            _top_due = "—"
        elif blocker_count == 0:
            most_gap = "本期无未关闭 Blocker。"
            _top_owner = "—"
            _top_due = "—"
        else:
            most_gap = NA
            _top_owner = "问题负责人"
            _top_due = _capped_due(3)
        lines.append(f"**整体质量趋势：** {_trend_cn.get(overall_trend, overall_trend)}")
        lines.append("")
        if most_gap:
            _top_blk = blocker_list[0] if blocker_list else {}
            _top_bits = []
            if _top_blk.get("sev"):
                _top_bits.append(str(_top_blk.get("sev") or "").upper())
            if _top_blk.get("module"):
                _top_bits.append(_top_blk.get("module"))
            _top_age = _age_days(_top_blk.get("created"), snap_data_time) if _top_blk else None
            if _top_age is not None:
                _top_bits.append(f"已 {_top_age} 天未解决")
            if _top_blk.get("module"):
                _top_mod = next((m for m in modules if m.get("module") == _top_blk.get("module")), None)
                if _top_mod:
                    _top_bits.append(f"该模块未解决 BC {_top_mod.get('bc', 0)} 条 / Blocker {_top_mod.get('b', 0)} 个")
            _top_why = f"{'，'.join(_top_bits)}；" if _top_bits else ""
            lines.append(f"**第一优先关闭缺陷：** {_cell(most_gap)}（{_top_why}{_top_owner}，建议截止 {_top_due}）")
        else:
            lines.append("**第一优先关闭缺陷：** 本期无可分析的有效 Bug"
                         + ("（在册问题均为测试/占位单，已过滤）。" if _noise_count else "。"))
        if small_sample:
            lines.append("")
            lines.append(f"> 有效样本仅 {_valid_total} 条，本期不输出健康分与质量比率"
                         + (f"；在册 {_noise_count} 条测试/占位单已从统计中剔除。" if _noise_count else "。"))
        lines.append("")
        lines.append(f"**趋势说明：** {trend_detail}")
        lines.append("")
    lines.append("---")
    lines.append("")

    # 附录
    lines.append(f"### {_appendix_no}. 附录")
    lines.append("")
    if daily_stats:
        _last_date = daily_stats[-1].get('date', '暂无')
    else:
        _last_date = '暂无'
    _daily_lag2 = _age_days(_last_date, snap_data_time) if _last_date not in ("", "暂无") else None
    _lag2_txt = (f"问题日统计滞后快照 {_daily_lag2} 天，新增/关闭趋势不代表最近 {_daily_lag2} 天。"
                 if _daily_lag2 is not None and _daily_lag2 > 1 else "")
    lines.append(f"**数据来源追踪。** 数据取自项目 {project_key} 在 {snap_data_time} 生成的状态快照。"
                 f"共跟踪 {total} 个问题（{unresolved} 个未解决），覆盖 {total_modules} 个模块；"
                 f"最新一天（{_last_date}）新增 {today_new} 个、解决 {today_resolved} 个。"
                 f"{_lag2_txt}")
    lines.append("")
    if _noise_count:
        lines.append(f"**测试/占位单过滤。** 按标题特征（[TEST]/自动建单验证/可删除）剔除 "
                     f"{_noise_count} 条（{', '.join(_noise_ids)}），不计入关键问题、行动项与质量结论；"
                     f"有效样本 {_valid_total} 条（未解决 {_valid_unresolved} 条）。")
        lines.append("")
    if fail_by_bc:
        _shown = min(12, len(fail_by_bc))
        if len(fail_by_bc) > _shown:
            _fail_label = f"FAIL 模块（按未解决 BC 取前 {_shown} 个，共 {len(fail_by_bc)} 个）："
        else:
            _fail_label = f"FAIL 模块（共 {len(fail_by_bc)} 个，按未解决 BC 排序）："
        lines.append(f"**{_fail_label}**")
        lines.append("")
        lines.append("| 模块 | 未解决 BC | Blocker | Critical | 未解决 | 总数 |")
        lines.append("|---|---|---|---|---|---|")
        for m in fail_by_bc[:12]:
            lines.append(f"| {_cell(m.get('module', ''))} | {m.get('bc', 0)} | {m.get('b', 0)} | "
                         f"{m.get('c', 0)} | {m.get('unresolved', 0)} | {m.get('total', 0)} |")
    lines.append("")
    _maps = []
    for m in modules:
        tl = m.get("top_list") or []
        ids = [it.get('id') for it in tl[:3] if it.get('id')]
        if ids:
            _maps.append((m.get('module', ''), ids))
    if _maps:
        lines.append("**重点模块问题映射 —— 代表性未关闭问题**")
        lines.append("")
        lines.append("| 模块 | 未关闭问题 |")
        lines.append("|---|---|")
        for _mod, _ids in _maps[:12]:
            lines.append(f"| {_cell(_mod)} | {_cell(', '.join(_ids))} |")
        if len(_maps) > 12:
            lines.append("")
            lines.append(f"*另有 {len(_maps) - 12} 个模块的未关闭问题列在项目详情页。*")
        lines.append("")
    blocker_ids = [it.get('id') for it in blocker_list if it.get('id')]
    if blocker_count == 0:
        _acc = "当前没有未关闭 Blocker。"
    elif len(blocker_ids) >= blocker_count:
        _acc = f"全部 {blocker_count} 个未关闭 Blocker 已在模块明细中对上（{', '.join(blocker_ids)}）。"
    elif blocker_ids:
        _acc = (f"{blocker_count} 个未关闭 Blocker 中有 {len(blocker_ids)} 个已在模块明细中对上；"
                f"仍有 {blocker_count - len(blocker_ids)} 个未匹配到 CR（覆盖缺口），需在 Jira 核对"
                f"（已定位：{', '.join(blocker_ids)}）。")
    else:
        _acc = f"快照报告 {blocker_count} 个未关闭 Blocker，但未能取得 CR 明细（覆盖缺口），需在 Jira 核对。"
    lines.append(f"**Blocker 与 Critical 对账。** {_acc} 当前 {critical_count} 个未解决 Critical 问题（按问题去重）。")
    lines.append("")
    if metrics["reopen"]:
        lines.append(f"**重开追踪。** 快照中有 {metrics['reopen']} 个当前未关闭问题处于 Reopened 状态"
                     f"（时点状态，不是重开事件次数）。")
        lines.append("")
    else:
        lines.append("**重开追踪。** 快照中没有当前未关闭问题处于 Reopened 状态（时点检查）。")
        lines.append("")
    if metrics["stale_items"]:
        top_stale = "、".join(f"{s['id']}（{s['days']} 天）" for s in metrics["stale_items"][:5])
        lines.append(f"**超期缺陷追踪。** {metrics['stale']} 个未解决 BC 已超过 {STALE_DAYS} 天；"
                     f"最早的是：{top_stale}。")
    else:
        lines.append(f"**超期缺陷追踪。** 快照中没有超过 {STALE_DAYS} 天的未解决 BC。")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append(f"*由 Potential Tools 自动生成；数据截至 {snap_data_time}（快照），报告生成于 {today}。*")
    lines.append("")

    # 结构契约：缺段/乱序/表格断开直接抛错，不发出半成品日报
    _md = normalize_md_tables("\n".join(lines))
    # V12 P1-3：数据质量门只标注不阻断，避免用户拿到「看起来很干净」的错误报告
    _quality = check_snapshot(ctx.get("snap") or {})
    if not _quality['ok']:
        logger.warning('日报数据待核验 %s: %s', project_key,
                       '；'.join(i['message'] for i in _quality['issues'][:5]))
        _md = insert_notice(_md, _quality)
    if _bringup_enabled and _ebl_enabled:
        _sections = DAILY_REPORT_SECTIONS_WITH_BRINGUP_EBL
    elif _bringup_enabled:
        _sections = DAILY_REPORT_SECTIONS_WITH_BRINGUP
    elif _ebl_enabled:
        _sections = DAILY_REPORT_SECTIONS_WITH_EBL
    else:
        _sections = DAILY_REPORT_SECTIONS
    assert_report_structure(_md, _sections, target='日报 %s' % project_key)
    return _md




def _daily_exec_asks(ctx):
    """从日报上下文提炼「真正需要管理层拍板」的请求（最多 1 条）。

    规则：只收「阶段节点逾期未签收」和「健康分低于 60 的范围/日期调整」两类，
    每条必须带现状数字、具体对象、A/B 选项与建议、回复截止、不回复默认动作、不决影响。
    负责人是项目经理 / 模块负责人的日常动作不进入这里，避免「需要高管支持」写成泛化口号。
    """
    asks = []
    today_day = ctx.get("_today_day") or datetime.date.today()
    today_iso = today_day.isoformat() if hasattr(today_day, "isoformat") else str(today_day)[:10]
    capped = ctx.get("_capped_due")
    try:
        deadline = capped(1) if capped else _business_day_after(today_iso, 1)
    except Exception:
        deadline = _business_day_after(today_iso, 1)

    phase_risk = ctx.get("_phase_risk") or {}
    if phase_risk:
        ph, info = next(iter(phase_risk.items()))
        b = info.get("block") or {}
        late = info.get("late") or 0
        gate = b.get("gate")
        gate_txt = gate.isoformat() if hasattr(gate, "isoformat") else str(gate or "未配置")
        open_items = b.get("open") or []
        total = int(b.get("total") or 0)
        signed = len(b.get("signed") or [])
        pct = b.get("pct")
        overdue_n = len(b.get("overdue") or [])
        names = []
        for n in open_items[:3]:
            nm = str(n.get("name") or "").strip() or "未命名特性"
            pd = str(n.get("planDate") or n.get("date") or "")[:10]
            names.append(f"{nm}（计划 {pd}）" if pd else nm)
        if len(open_items) > 3:
            names.append(f"等 {len(open_items)} 项")
        open_txt = "、".join(names) if names else f"{len(open_items)} 项特性"
        remedy = _business_day_after(today_iso, 5)
        question = f"{ph} 是否带 {len(open_items)} 项未签收过 Gate？"
        asks.append({
            "kind": "phase_gate",
            "question": question,
            "facts": (f"{ph} 阶段节点 {gate_txt} 已过 {late} 天，{total} 个特性签收 {signed} 个"
                      f"（{pct}%）；未签收：{open_txt}；其中 {overdue_n} 项已逾期。"),
            "option_a": (f"带项过 Gate：{open_txt} 限 {remedy} 前补签，由特性负责人每日更新进展；"
                         f"后续阶段按计划推进。"),
            "option_b": f"顺延 {ph} 节点并重排后续阶段，下一 Gate 存在同步顺延风险。",
            "deadline": deadline,
            "default": f"未回复默认按 A 执行，每日跟踪 {open_txt} 的签收进展。",
            "impact": f"{ph} 继续挂起，后续阶段与 SQR 节点整体后移。",
            "owner": "管理层 / 项目决策人",
        })

    if not asks and not ctx.get("small_sample"):
        try:
            score_val = int(ctx.get("score") or 0)
        except (TypeError, ValueError):
            score_val = 0
        if 0 < score_val < 60:
            next_gate = ctx.get("_next_gate") or {}
            gate_name = str(next_gate.get("name") or ctx.get("dev_milestone") or "下一个 Gate")
            gate_date = str(ctx.get("_gate_date_txt") or "")
            gate_wd = ctx.get("_gate_wd")
            gate_pace = ctx.get("_gate_pace")
            blocker_n = int(ctx.get("blocker_count") or 0)
            critical_n = int(ctx.get("critical_count") or 0)
            bc_n = int(ctx.get("bc_count") or 0)
            unresolved_n = int(ctx.get("unresolved") or 0)
            fail_n = int(ctx.get("fail_modules") or 0)
            total_mod = int(ctx.get("total_modules") or 0)
            pass_rate = ctx.get("pass_rate")
            health_cn = {"Red": "阻塞", "Yellow": "预警", "Green": "正常"}.get(
                str(ctx.get("health") or ""), str(ctx.get("health") or ""))
            facts_parts = [
                f"健康分 {score_val}/100（{health_cn}）",
                f"未解决 {unresolved_n} 条，其中 Blocker {blocker_n} / Critical {critical_n} / 未解决 BC {bc_n}",
                f"{fail_n}/{total_mod} 个模块 FAIL（通过率 {pass_rate}%）",
            ]
            if gate_wd and gate_wd > 0:
                gate_bit = f"距 {gate_name}（{gate_date}）还有 {int(gate_wd)} 个工作日"
                if gate_pace is not None:
                    gate_bit += f"，按当前存量需每工作日净关 {gate_pace} 个 Blocker"
                facts_parts.append(gate_bit)
            elif gate_date:
                facts_parts.append(f"{gate_name} 计划 {gate_date}")
            asks.append({
                "kind": "scope_date",
                "question": f"{gate_name} 是否保日期并砍非核心范围？",
                "facts": "；".join(facts_parts) + "。",
                "option_a": (f"保 {gate_name} 日期：冻结非核心需求 / 新特性，集中清理 {blocker_n} 个 Blocker；"
                             f"RRR 视关闭速度再评估是否顺延。"),
                "option_b": (f"不调范围，追加资源（固件 / 测试加派）；若资源不到位，"
                             f"{gate_name} 存在阻断、RRR 顺延风险。"),
                "deadline": deadline,
                "default": "未回复默认按 A 执行：本周冻结非核心需求，并每日跟踪 Blocker 关闭数。",
                "impact": f"{gate_name} 准入条件 Blocker=0 无法满足，{gate_name} 阻断、RRR 顺延。",
                "owner": "管理层 / 项目决策人",
            })

    return asks[:1]


def _fmt_cn_date(value):
    s = str(value or "").strip()[:10]
    try:
        d = datetime.date.fromisoformat(s)
        wd = "一二三四五六日"[d.weekday()]
        return f"{s}（周{wd}）"
    except Exception:
        return s


def _render_daily_email(ctx):
    """给管理层看的 1 分钟决策简报（邮件专用，不改牛马笔记里的完整日报）。

    固定四块：邮件目的（要不要你决定）→ 需要你决定（最多 1 条）→ 今天只盯这 3 件事 → Gate / 关键数字。
    详细表格留在牛马笔记完整日报，避免邮件变成密密麻麻的数据墙。
    """
    project_name = str(ctx.get("project_name") or ctx.get("project_key") or "")
    reporter = str(ctx.get("reporter") or _default_reporter())
    today = str(ctx.get("today") or datetime.date.today().isoformat())[:10]
    snap_time = str(ctx.get("snap_data_time") or "")
    judgement = ctx.get("_judgement") or {}
    risks = judgement.get("risks") or []
    actions = judgement.get("actions") or []
    # 邮件版去掉「承诺过期但对应阶段已完成」的陈旧风险（如 CP0 已全部签收，
    # 承诺仍写逐条确认 CP0 未签收特性），避免高管看到互相矛盾的信息。
    phase_blocks = ctx.get("_phase_blocks") or {}
    done_phases = [str(ph) for ph, b in phase_blocks.items()
                   if b.get("signed") and not b.get("open")]
    def _stale_phase_risk(_r):
        if str(_r.get("id") or "") != "commitment" and "承诺" not in str(_r.get("title") or ""):
            return False
        _txt = str(_r.get("detail") or "") + " " + str(_r.get("title") or "")
        return any(re.search(r"(?<![0-9A-Za-z])" + re.escape(ph) + r"(?![0-9A-Za-z])", _txt)
                   for ph in done_phases)
    _all_risks = risks
    risks = [r for r in risks if not _stale_phase_risk(r)]
    stale_risk_dropped = len(risks) != len(_all_risks)
    asks = _daily_exec_asks(ctx)
    esc = _html.escape

    lines = [f"## AIW Daily Executive Report — {project_name}", ""]
    meta = f"{today} · 汇报人：{reporter}"
    if snap_time:
        meta += f" · 数据截至 {snap_time}（T-1 快照）"
    lines.append(f'<p style="margin:0 0 18px;font-size:12.5px;color:#86868b;">{esc(meta)}</p>')
    lines.append("")

    if asks:
        a0 = asks[0]
        dl = _fmt_cn_date(a0.get("deadline"))
        purpose_html = (
            '<div style="background:#fff7ec;border-left:4px solid #ff9500;border-radius:8px;'
            'padding:14px 18px;margin:0 0 22px;color:#7a4a00;font-size:16px;line-height:1.65;">'
            f'今天需要你做一个决定：<strong>{esc(a0["question"])}</strong>'
            f' · 请在 <strong>{esc(dl)}</strong> 前回复 A 或 B。</div>'
        )
    else:
        purpose_html = (
            '<div style="background:#eefaf0;border-left:4px solid #34c759;border-radius:8px;'
            'padding:14px 18px;margin:0 0 22px;color:#1c6b2f;font-size:16px;line-height:1.65;">'
            '今天不需要你做决策，以下内容仅供知会。</div>'
        )
    lines.append(purpose_html)
    lines.append("")

    headline = str(judgement.get("headline") or "").strip()
    if stale_risk_dropped:
        if risks:
            _lead = f"当前最紧的是「{risks[0].get('title') or ''}」"
            if ctx.get("small_sample"):
                _lead += f"；Bug 样本仅 {int(ctx.get('_valid_total') or 0)} 条，不给质量结论"
            else:
                _lead += (f"；Blocker {ctx.get('blocker_count')} / Critical {ctx.get('critical_count')}"
                          f" / 模块 FAIL {ctx.get('fail_modules')}/{ctx.get('total_modules')}"
                          f" / 健康分 {ctx.get('score')}/100")
            headline = _lead + "。"
        else:
            headline = "进度侧暂无待处理风险；Bug 样本不足，本期不做质量结论。" if ctx.get("small_sample") else ""
    if headline:
        lines.append(f"**一句话结论：** {headline}")
        lines.append("")

    if asks:
        lines.append("### 需要你决定")
        lines.append("")
        for idx, a in enumerate(asks, 1):
            dl = _fmt_cn_date(a.get("deadline"))
            card = (
                '<div style="border:1px solid #e5e5ea;border-radius:12px;padding:18px 20px;'
                'margin:0 0 22px;background:#fbfbfd;">'
                f'<div style="font-size:18px;font-weight:700;color:#1d1d1f;margin:0 0 12px;">'
                f'{idx}. {esc(a["question"])}</div>'
                f'<p style="margin:0 0 8px;line-height:1.7;"><strong>现状：</strong>{esc(a["facts"])}</p>'
                f'<p style="margin:0 0 6px;line-height:1.7;"><strong>选项 A（建议）：</strong>{esc(a["option_a"])}</p>'
                f'<p style="margin:0 0 8px;line-height:1.7;"><strong>选项 B：</strong>{esc(a["option_b"])}</p>'
                f'<p style="margin:0 0 8px;line-height:1.7;"><strong>回复截止：</strong>{esc(dl)}'
                f'　<strong>不回复：</strong>{esc(a["default"])}</p>'
                f'<p style="margin:0;line-height:1.7;"><strong>不决影响：</strong>{esc(a["impact"])}</p>'
                '</div>'
            )
            lines.append(card)
            lines.append("")

    if risks:
        lines.append(f"### 今天只盯这 {len(risks)} 件事")
        lines.append("")
        sev_cn = {"high": "高", "medium": "中", "low": "低"}
        for i, r in enumerate(risks, 1):
            title = str(r.get("title") or "").strip()
            detail = str(r.get("detail") or "").strip()
            sev = sev_cn.get(str(r.get("severity") or ""), str(r.get("severity") or ""))
            line = f"{i}. **[{sev}] {title}** — {detail}"
            act = next((x for x in actions if x.get("from") == r.get("id")), None)
            if act and act.get("text"):
                due = f"，截止 {act['due']}" if act.get("due") else ""
                line += f" → **下一步：** {act['text']}（{act.get('owner') or '项目组'}{due}）"
            lines.append(line)
        lines.append("")
    else:
        fallback = str(ctx.get("assessment") or "").strip()
        if fallback:
            lines.append("### 一句话状态")
            lines.append("")
            lines.append(fallback)
            lines.append("")

    # 接下来 Gate：逾期阶段风险 + 计划库里最近的未关闭里程碑（统一用阶段特性计划日期）
    gates = []
    today_day = ctx.get("_today_day") or datetime.date.today()
    for ph, info in (ctx.get("_phase_risk") or {}).items():
        b = info.get("block") or {}
        gate_day = b.get("gate")
        if gate_day:
            gates.append((
                f"{ph}（特性签收）",
                gate_day.isoformat() if hasattr(gate_day, "isoformat") else str(gate_day),
                f"已逾期 {info.get('late') or 0} 天 · 已签收 {len(b.get('signed') or [])}/{b.get('total') or 0}"
                f"（{b.get('pct')}%）",
                gate_day,
            ))
    seen_names = {g[0].split("（")[0].upper() for g in gates}
    future = []
    for r in (ctx.get("_ms_rows") or []):
        nm = str(r.get("name") or "").strip()
        if not nm or (r.get("status") or "") in ("done", "completed", "closed"):
            continue
        if nm.upper() in seen_names:
            continue
        d = r.get("date")
        if not d or d < today_day:
            continue
        days_left = (d - today_day).days
        if days_left > 45:
            continue
        future.append((days_left, nm, d))
    future.sort(key=lambda x: x[0])
    for days_left, nm, d in future[:3]:
        gates.append((nm, d.isoformat(), f"剩 {days_left} 天", d))
    if gates:
        lines.append("### 接下来的 Gate")
        lines.append("")
        lines.append("| Gate | 日期 | 状态 / 差距 |")
        lines.append("|---|---|---|")
        for nm, d_iso, status, _ in gates:
            lines.append(f"| {nm} | {d_iso} | {status} |")
        lines.append("")

    # 关键数字：小样本不堆无意义的质量表
    if ctx.get("small_sample"):
        valid_total = int(ctx.get("_valid_total") or 0)
        total_n = int(ctx.get("total") or 0)
        noise_n = int(ctx.get("_noise_count") or 0)
        sample_txt = f"CR 有效样本 {valid_total} 条"
        if total_n:
            sample_txt += f"（在册 {total_n} 条"
            if noise_n:
                sample_txt += f"中 {noise_n} 条为测试/占位单已过滤"
            sample_txt += "），本期不做质量结论"
        lines.append("### 关键数字")
        lines.append("")
        lines.append(f"- **质量口径：** {sample_txt}。")
    else:
        lines.append("### 关键数字")
        lines.append("")
        lines.append("| 健康分 | Blocker | Critical | 未解决 BC | 模块 FAIL |")
        lines.append("|---|---|---|---|---|")
        health_cn = {"Red": "阻塞", "Yellow": "预警", "Green": "正常"}.get(
            str(ctx.get("health") or ""), str(ctx.get("health") or ""))
        lines.append(
            f"| {ctx.get('score')}/100（{health_cn}） | {ctx.get('blocker_count')} | "
            f"{ctx.get('critical_count')} | {ctx.get('bc_count')} | "
            f"{ctx.get('fail_modules')}/{ctx.get('total_modules')}（{ctx.get('pass_rate')}%） |")
    lines.append("")
    if ctx.get("_bringup_enabled"):
        nodes = ctx.get("_bringup_nodes") or []
        lines.append(f"- **Bring up：** 已完成 {ctx.get('_bringup_done')}/{len(nodes)}。")
        lines.append("")

    note_title = f"《【项目日报】{project_name} - {today}》"
    lines.append(
        '<p style="margin:24px 0 0;padding-top:14px;border-top:1px solid #e8e8ed;font-size:12.5px;'
        'line-height:1.7;color:#86868b;">完整日报与所有明细表（特性清单、CR、稳定性专项）已同步到牛马笔记'
        f'{esc(note_title)}；本邮件只保留需要你关注与决策的内容。</p>')
    lines.append("")
    return "\n".join(lines)


def extract_daily_email_subject(report_md, project_label, report_date):
    """从邮件版日报正文提炼主题：有高管决策时前置「需你决定 + 截止日」。"""
    text = str(report_md or "")
    m = re.search(r'今天需要你做一个决定：<strong>(.*?)</strong>.*?<strong>(\d{4}-\d{2}-\d{2})', text)
    if not m:
        return f"【项目日报】{project_label} - {report_date}"
    question = re.sub(r"<[^>]+>", "", m.group(1))
    question = _html.unescape(question).strip().rstrip("？?")
    if len(question) > 30:
        question = question[:29].rstrip("，、；： ") + "…"
    deadline = m.group(2)[5:].replace("-", "/")
    return f"【需你决定｜{deadline} 前】{project_label}｜{question}？"


def save_daily_report_to_notes(project_key, reporter="", user_id=1, report=None, snap=None):
    """生成项目日报并保存到牛马笔记。

    调度器等调用方已经生成过日报时，可直接传入 report/snap，避免重复生成与重复读快照。
    """
    import datetime
    if snap is None:
        snap = load_snapshot(project_key)
    if report is None:
        report, err = generate_daily_report(project_key, reporter, chart_format="png", snap=snap,
                                            include_mail_intel=True)
        if err:
            return None, err

    note_uid = "daily-report-" + project_key + "-" + datetime.datetime.now().strftime("%Y%m%d")
    project_name = (snap or {}).get("project_name") or project_key
    title = "【项目日报】" + project_name + " - " + datetime.datetime.now().strftime("%Y-%m-%d")

    try:
        from db import notes as notes_db
        existing = notes_db.get_note_by_uid(user_id, note_uid)
        if existing:
            notes_db.update_note(user_id, note_uid, content=report)
            note = notes_db.get_note_by_uid(user_id, note_uid)
        else:
            note = notes_db.create_note(
                user_id=user_id,
                note_uid=note_uid,
                title=title,
                content=report,
                category="项目日报",
                tags=["项目日报", project_key],
                pinned=True,
            )
    except Exception as e:
        return None, "保存到牛马笔记失败: " + str(e)

    # 日报落库后，把当天项目状态交给知识库后台队列（覆盖更新，不阻塞保存）
    try:
        from services.project_status_sync import enqueue_sync
        if snap is None:
            snap = load_snapshot(project_key)
        if snap:
            enqueue_sync(snap, user_id=user_id)
    except Exception as e:
        logger.warning('日报保存后加入知识库同步队列失败（不影响主流程）: %s', e)

    return note, None




def generate_weekly_report(project_key, reporter="", snap=None):
    """基于项目状态快照生成项目周报，与日报共用六段高管结构。"""
    import datetime
    if snap is None:
        snap = load_snapshot(project_key)
    if not snap:
        return None, "项目状态尚未生成，请先生成项目状态"

    now = datetime.datetime.now()
    today = now.strftime("%Y-%m-%d")
    snap_data_time = snap.get("generated_at") or snap.get("built_ts") or today
    project_name = snap.get("project_name") or project_key
    stats = snap.get("stats", {})
    modules = snap.get("modules", [])
    unresolved_bc = snap.get("unresolved_bc", [])
    daily_stats = snap.get("daily_stats", [])

    metrics = _snap_metrics(snap)
    baseline = _load_baseline(project_key, snap, lookback_days=7)
    prev = _snap_metrics(baseline["snap"]) if baseline["available"] else None

    total = metrics["total"]
    unresolved = metrics["unresolved"]
    bc_count = metrics["bc"]
    blocker_count = metrics["blocker"]
    critical_count = metrics["critical"]
    fail_modules = metrics["fail"]
    pass_modules = metrics["pass"]
    total_modules = metrics["modules"]
    score = metrics["score"]
    resolve_rate = metrics["resolve_rate"]
    pass_rate = metrics["pass_rate"]
    open_rate = round(unresolved / max(total, 1) * 100, 1)
    fail_rate = round(fail_modules / max(total_modules, 1) * 100, 1)
    today_new = metrics["today_new"]
    today_resolved = metrics["today_resolved"]
    added7 = metrics["added7"]
    resolved7 = metrics["resolved7"]

    if score >= 80:
        health_status = "正常"
    elif score >= 60:
        health_status = "有风险"
    else:
        health_status = "阻塞"

    # 近 7 天未解决净变化：与日报同一套回溯算法，避免周报和日报口径打架
    recent = [d for d in daily_stats if isinstance(d, dict)][-7:]
    trend_diff = None
    if len(recent) >= 2:
        daily_unresolved = [0] * len(recent)
        daily_unresolved[-1] = unresolved
        for i in range(len(recent) - 2, -1, -1):
            nxt = recent[i + 1]
            daily_unresolved[i] = max(0, daily_unresolved[i + 1]
                                      - nxt.get("new_count", 0) + nxt.get("resolved_count", 0))
        trend_diff = daily_unresolved[-1] - daily_unresolved[0]

    if trend_diff is None:
        risk_trend = "Stable"
        trend_detail = "近 7 天数据不足，无法判断趋势。"
    elif trend_diff > 0:
        risk_trend = "Worsening"
        trend_detail = f"近 7 天未解决增加 {trend_diff}（新增 {added7}、解决 {resolved7}），新增流入快于关闭。"
    elif trend_diff < 0:
        risk_trend = "Improving"
        trend_detail = f"近 7 天未解决减少 {abs(trend_diff)}（新增 {added7}、解决 {resolved7}），关闭快于新增。"
    else:
        risk_trend = "Stable"
        trend_detail = f"近 7 天未解决持平（新增 {added7}、解决 {resolved7}）。"

    # 总判定：同时存在改善项与恶化项时给 Mixed，避免总判定只看单一指标
    overall_trend = risk_trend
    worse, better = [], []
    _labels = {"Blocker": "Blocker", "Critical": "Critical", "BC": "未解决 BC",
               "Stale": "Stale", "Reopen": "Reopen", "Resolve": "累计关闭率",
               "Pass": "模块通过率"}
    if baseline["available"] and prev:
        signals = [
            ("Blocker", _delta(metrics.get("blocker"), prev.get("blocker")), False, ""),
            ("Critical", _delta(metrics.get("critical"), prev.get("critical")), False, ""),
            ("BC", _delta(metrics.get("bc"), prev.get("bc")), False, ""),
            ("Stale", _delta(metrics.get("stale"), prev.get("stale")), False, ""),
            ("Reopen", _delta(metrics.get("reopen"), prev.get("reopen")), False, ""),
            ("Resolve", _delta(resolve_rate, prev.get("resolve_rate")), True, "%"),
            ("Pass", _delta(pass_rate, prev.get("pass_rate")), True, "%"),
        ]
        for label, d, higher, suffix in signals:
            if d is None or abs(d) < 0.05:
                continue
            good = d > 0 if higher else d < 0
            (better if good else worse).append(f"{_labels[label]} {_signed(d, suffix)}")
        if worse and better:
            overall_trend = "Mixed"
            _parts = [f"恶化：{', '.join(worse[:3])}", f"改善：{', '.join(better[:3])}"]
            if trend_diff is not None:
                _parts.append(f"近 7 天未解决 {trend_diff:+d}")
            trend_detail = "；".join(_parts) + "。"
        elif worse:
            overall_trend = "Worsening"
            trend_detail = f"恶化 — {', '.join(worse[:3])}；{trend_detail}"
        elif better:
            overall_trend = "Improving"
            trend_detail = f"改善 — {', '.join(better[:3])}；{trend_detail}"
        else:
            overall_trend = "Stable"

    _trend_cn = {"Improving": "改善", "Worsening": "恶化", "Stable": "持平", "Mixed": "混合"}
    _non_bug = stats.get("non_bug_total")
    _baseline_note = (f"基线 {baseline['day']}（上周同日，目标 {baseline.get('target_day')}，"
                      f"回退 {baseline.get('gap_days', 0)} 天）" if baseline["available"]
                      else f"无基线（{baseline['reason']}）")
    _legacy_note = ""
    if baseline["available"] and _archive_has_no_created(baseline.get("snap")):
        _legacy_note = "；基线归档缺少创建时间，Stale 对比从今天起算"

    # 计划库里程碑：主 gate、阶段序列、截止日一律以计划库为准
    plan_schedule = get_plan_schedule(project_name, project_key=project_key)
    dev_stage = get_project_dev_stage(project_key) or ""
    if plan_schedule:
        dev_milestone = plan_schedule["primary_label"]
    else:
        dev_milestone = dev_stage or "当前里程碑"
    _gate_iso = plan_schedule["gate_date"].isoformat() if plan_schedule else ""
    _gate_cutoff = _business_day_before(_gate_iso, 1) if _gate_iso else ""

    def _capped_due(days):
        due = _business_day_after(today, days)
        if _gate_cutoff and due > _gate_cutoff:
            return _gate_cutoff
        return due

    def _milestone_for_due(due):
        if not plan_schedule or not due:
            return dev_milestone
        gates = [m for m in plan_schedule["milestones"]
                 if m["date"] and m["date"].isoformat() <= due]
        if not gates:
            return dev_milestone
        gate = gates[-1]
        if gate["index"] == plan_schedule["primary"]["index"]:
            return dev_milestone
        if gate["index"] > plan_schedule["primary"]["index"]:
            return gate["name"]
        return gate["category"] or gate["name"]

    def _short_name(_e):
        if not _e:
            return "待指派"
        _l = str(_e).split('@')[0]
        _l = _l.replace('zhouhaismart_', '').replace('_tmp', '').replace('_', ' ').strip()
        return _l or "待指派"

    def _one_line(_t):
        _s = str(_t or "")
        for _sep in ['。(5/5)', '。（5/5）', '(5/5)', '（5/5）']:
            _i = _s.find(_sep)
            if _i > 0:
                return _s[:_i].strip()
        return _s

    def _cell(_v):
        return str(_v if _v is not None else "").replace("|", "/").replace("\n", " ")

    def _pct(_v):
        return "无基线" if _v is None else f"{_v}%"

    fail_by_bc = sorted([m for m in modules if m.get("fail")], key=lambda x: -x.get("bc", 0))
    mods_with_blockers = sum(1 for m in modules if m.get("b", 0) > 0)
    blockers = [it for it in unresolved_bc
                if str(it.get("sev", "")).lower() == "blocker"
                and str(it.get("status", "")) not in ("Resolved", "Closed")]
    functional_blockers = [
        it for it in unresolved_bc
        if str(it.get("sev", "")).lower() == "blocker"
        and _is_functional_issue(it.get("title", ""), it.get("module", ""))
    ]

    attention = []
    for it in blockers[:4]:
        attention.append(f"{it.get('id', '')} — {_shorten_title(_one_line(it.get('title', '')), 60)} "
                         f"（{it.get('module', '')}，{it.get('status', '')}）")
    _seen_att = set(it.get("id") for it in blockers[:4])
    for it in functional_blockers[:2]:
        if it.get("id") not in _seen_att:
            attention.append(f"{it.get('id', '')} — {_shorten_title(_one_line(it.get('title', '')), 60)} "
                             f"（{it.get('module', '')}，{it.get('status', '')}）")
    if not attention and fail_by_bc:
        tf = fail_by_bc[0]
        attention.append(f"{tf.get('module', '')} 模块：{tf.get('bc', 0)} 条未解决 BC"
                         f"（{tf.get('b', 0)} Blocker / {tf.get('c', 0)} Critical）。")
    if not attention:
        attention.append("本期无未关闭 Blocker 或功能性阻塞。")

    # Gate 可达成性：给工作日、需要关闭的 Blocker 和最近一版净变化
    gate_burndown = ""
    if plan_schedule:
        _gate = plan_schedule["primary"]
        _wd = _business_days_between(today, _gate["date"].isoformat())
        _net_b = _delta(blocker_count, prev.get("blocker")) if (prev and prev.get("blocker") is not None) else None
        if _wd is None or _wd <= 0:
            gate_burndown = (f"{blocker_count} 个 Blocker（其中 {len(functional_blockers)} 个功能性）"
                             f"对 {dev_milestone} gate（{_gate['date'].isoformat()}）：gate 日期已到，"
                             f"需要今天确认关闭状态。")
        else:
            _pace = round(blocker_count / _wd, 1)
            if blocker_count == 0:
                _verdict = "已达到 gate 的 Blocker 准入条件"
            elif _net_b is not None and _net_b >= 0:
                _verdict = f"未达节奏（较上一版 Blocker {_net_b:+g}）"
            else:
                _verdict = f"方向改善，需保持 {_pace} 条/工作日的关闭节奏"
            gate_burndown = (f"{blocker_count} 个 Blocker（其中 {len(functional_blockers)} 个功能性）"
                             f"对 {_wd} 个工作日后的 {_gate['name']}：需要 {_pace} 条/工作日关闭 — {_verdict}。")

    if score < 60:
        assessment = (f"结论先行：{project_name} 就绪度受 {blocker_count} 个未关闭 Blocker 和 "
                      f"{critical_count} 个 Critical 问题直接威胁，需要在 {dev_milestone} 前立即升级处理并收敛范围。")
    elif score < 80:
        assessment = (f"结论先行：{project_name} 存在风险，{blocker_count} 个 Blocker 和 "
                      f"{critical_count} 个 Critical 必须优先关闭，才能保住 {dev_milestone} 窗口。")
    else:
        assessment = (f"结论先行：{project_name} 状态正常，剩余 {blocker_count} 个 Blocker "
                      f"处于 {dev_milestone} 的正常关闭节奏内。")

    lines = []
    _week_no = now.isocalendar()[1]
    _chart_days = 30 if len([d for d in daily_stats if isinstance(d, dict)]) >= 30 else 14
    lines.append(f"## 【项目周报】{project_name} · 第{_week_no}周")
    lines.append(f"汇报人：{reporter or _default_reporter()} | 日期：{today} | 数据窗口：近 7 天 | 图表：{_chart_days} 天")
    lines.append(f"数据快照：{snap_data_time} | 报告生成：{today}")
    lines.append("")
    lines.append("---")
    lines.append("")

    # 一、执行摘要
    lines.append("## 一、执行摘要")
    lines.append("")
    lines.append(f"> **{health_status} · {score}/100** — {unresolved} 个未解决（{open_rate}%） · "
                 f"{blocker_count} Blocker / {critical_count} Critical · {bc_count} 条未解决 BC")
    lines.append("")
    lines.append("| 未解决 | 未解决率 | 未解决 BC | Blocker / Critical | 模块通过率 | 累计关闭率 |")
    lines.append("|---|---|---|---|---|---|")
    lines.append(f"| {unresolved} | {open_rate}% | {bc_count} | {blocker_count} / {critical_count} | "
                 f"{pass_rate}% ({pass_modules}/{total_modules}) | {resolve_rate}% |")
    lines.append("")
    lines.append(f"**总判定：** {_trend_cn.get(overall_trend, overall_trend)}（{overall_trend}） — {trend_detail}")
    lines.append("")
    lines.append(f"**数据可信度：** 快照 {snap_data_time}；{_baseline_note}；历史覆盖 {baseline['coverage_days']} 天；"
                 f"{_non_bug if _non_bug is not None else '未标注'} 条非 Bug 单不计入评分{_legacy_note}。"
                 f"健康分 {score}/100（{health_status}）。")
    lines.append("")
    lines.append(f"**优先关注 — 建议先清的 {min(len(attention), 4)} 个问题**")
    lines.append("")
    for i, a in enumerate(attention[:4], 1):
        _ref, _sep, _rest = a.partition(" — ")
        lines.append(f"{i}. **{_ref}** — {_rest}" if _sep else f"{i}. {a}")
    lines.append("")
    if gate_burndown:
        lines.append(f"**Gate Burn-down：** {gate_burndown}")
        lines.append("")
    lines.append(f"**本周判断：** {assessment}")
    lines.append("")
    lines.append(f"- **CR 总状态（仅 Bug）：** {total} 条 Bug 跟踪 · {unresolved} 条未解决（{open_rate}%） · "
                 f"{bc_count} 条未解决 BC（{blocker_count} Blocker / {critical_count} Critical） · "
                 f"模块通过 {pass_rate}%（{pass_modules}/{total_modules}） · 健康 {score}/100")
    lines.append("")
    lines.append("---")
    lines.append("")

    # 二、关键问题
    lines.append("## 二、关键问题")
    lines.append("")
    key_rows = []
    for it in blockers[:4]:
        key_rows.append(dict(prio="P1", issue=_one_line(it.get("title", "")),
                             impact=f"Blocker — {it.get('module', '待归属')}；阻断核心功能交付。",
                             owner=f"{_short_name(it.get('developer'))} · {dev_milestone}",
                             ref=it.get("id") or "-"))
    for it in functional_blockers[:3]:
        if not any(r["ref"] == it.get("id") for r in key_rows):
            key_rows.append(dict(prio="P1", issue=_one_line(it.get("title", "")),
                                 impact=f"功能性 Blocker — {it.get('module', '待归属')}；用户可感知失败。",
                                 owner=f"{_short_name(it.get('developer'))} · {dev_milestone}",
                                 ref=it.get("id") or "-"))
    if not key_rows and fail_by_bc:
        tf = fail_by_bc[0]
        key_rows.append(dict(prio="P2", issue=f"{tf.get('module', '')} 模块：{tf.get('bc', 0)} 条未解决 BC。",
                             impact=f"模块 FAIL（{tf.get('b', 0)} Blocker / {tf.get('c', 0)} Critical / {tf.get('unresolved', 0)} 未解决）。",
                             owner=f"模块负责人 · {dev_milestone}", ref="-"))
    if not key_rows:
        key_rows.append(dict(prio="P3", issue="本期无未关闭 Blocker 或功能性阻塞。",
                             impact="无直接交付阻断。", owner=f"Program Manager · {dev_milestone}", ref="-"))
    lines.append("| 优先级 | 关键问题 | 影响 | Owner / 里程碑 | CR |")
    lines.append("|---|---|---|---|---|")
    for r in key_rows[:7]:
        lines.append(f"| {r['prio']} | {_cell(_shorten_title(r['issue'], 70))} | {_cell(r['impact'])} | "
                     f"{_cell(r['owner'])} | <span class='nb-nowrap'>{_cell(r['ref'])}</span> |")
    lines.append("")
    lines.append("---")
    lines.append("")

    # 三、行动项与决策
    lines.append("## 三、行动项与决策")
    lines.append("")
    lines.append("**行动项**")
    lines.append("")
    actions = []
    _covered = set()

    def _module_owner(m):
        for it in (m.get("top_list") or []):
            _o = _short_name(it.get("developer"))
            if _o != "待指派":
                return _o
        return "模块负责人"

    for it in blockers[:3]:
        _owner = _short_name(it.get("developer"))
        if _owner == "待指派":
            _owner = "Issue Owner"
        _due = _capped_due(3)
        actions.append(dict(prio="P1",
                            key=f"issue:{it.get('id')}" if it.get("id") else "",
                            act=f"关闭 {it.get('id', '')} — {_shorten_title(_one_line(it.get('title', '')))}"
                                f"（{it.get('module', '')}，Blocker/{it.get('status', '')}）并验证。",
                            owner=_owner, due=_due,
                            outcome="Blocker 关闭，验证证据归档。",
                            ms=_milestone_for_due(_due)))
        if it.get("id"):
            _covered.add(it.get("id"))
    _extra_func = [it for it in functional_blockers if it.get("id") not in _covered]
    if len(_extra_func) > 1:
        _func_owner = _short_name(_extra_func[0].get("developer"))
        if _func_owner == "待指派":
            _func_owner = "FW Lead"
        _due = _capped_due(3)
        actions.append(dict(prio="P1",
                            key="functional_blockers",
                            act=f"在 {dev_milestone} gate 前清掉剩余 {len(_extra_func)} 个用户可感知的功能性 Blocker。",
                            owner=_func_owner, due=_due,
                            outcome="功能性 Blocker 数量归零。", ms=_milestone_for_due(_due)))
    for tf in fail_by_bc[:2]:
        _due = _business_day_after(today, 10)
        actions.append(dict(prio="P2",
                            key=f"module:{tf.get('module', '')}",
                            act=f"对 {tf.get('module', '')} 发起专项冲刺，压降 {tf.get('open_bc_count', tf.get('bc', 0))} 条未解决 BC。",
                            owner=_module_owner(tf), due=_due,
                            outcome=f"{tf.get('module', '')} 回到 PASS。", ms=_milestone_for_due(_due)))
    if not actions:
        _due = _business_day_after(today, 10)
        actions.append(dict(prio="P2", act="保持当前执行节奏并维持质量水位。",
                            owner="Program Manager", due=_due,
                            outcome="里程碑保持在基线。", ms=_milestone_for_due(_due)))
    _seen_act, _uniq = set(), []
    for a in actions:
        _k = a.get("key") or a["act"][:80]
        if _k not in _seen_act:
            _seen_act.add(_k)
            _uniq.append(a)
    actions = _uniq[:6]
    ledger = _record_action_ledger(project_key, actions, today, modules,
                                   unresolved_bc, functional_blockers)
    if ledger:
        if ledger.get('available'):
            lines.append(
                f"**行动连续性：** 上期 {ledger['prior_count']} 条（结转 {ledger['carried']}、"
                f"新增 {ledger['new']}）· 逾期 {ledger['overdue']} · 关闭 {ledger['cleared']} "
                f"（上期 {ledger.get('prior_date')}）。")
            _summary_line = (
                f"**上期行动：** {ledger['prior_count']} 条：关闭 {ledger['cleared']}、"
                f"逾期 {ledger['overdue']}、结转 {ledger['carried']}。")
        else:
            lines.append("**行动连续性：** 本项目首次报告，暂无上期行动基线。")
            _summary_line = "**上期行动：** 本项目首次报告，暂无上期行动基线。"
        lines.append("")
        # 把上期行动结论回填到执行摘要末尾，而不是另开一段。
        try:
            _start = next(i for i, l in enumerate(lines) if l.startswith("## 一、执行摘要"))
            _end = next(i for i in range(_start + 1, len(lines)) if lines[i] == "---")
            lines.insert(_end, _summary_line)
            lines.insert(_end + 1, "")
        except StopIteration:
            pass
    lines.append("| 优先级 | 后续行动 | Owner | 截止日 | 保护的 Gate | 完成标准 | 状态 | 首次提出 |")
    lines.append("|---|---|---|---|---|---|---|---|")
    _status_cn = {'new': '新增', 'carried': '结转', 'overdue': '逾期'}
    for a in actions:
        _k = a.get('key')
        _status = _status_cn.get((ledger or {}).get('status', {}).get(_k, ''), '-') if _k else '-'
        _first = (ledger or {}).get('first_seen', {}).get(_k, '-') if _k else '-'
        lines.append(f"| {a['prio']} | {_cell(a['act'])} | {_cell(a['owner'])} | {a['due']} | "
                     f"{_cell(a['ms'])} | {_cell(a['outcome'])} | {_status} | {_first} |")
    if ledger and ledger.get('cleared_rows'):
        lines.append("")
        lines.append("**本期关闭**")
        for c in ledger['cleared_rows'][:5]:
            lines.append(f"- {c.get('action_key')} — {_shorten_title(c.get('title') or '', 80)} "
                         f"（{c.get('closed_reason') or '证据确认'}）")
    lines.append("")
    lines.append("**待决策**")
    lines.append("")
    dec_rows = []
    _dec_due = _capped_due(5)
    # 决策截止必须早于 Gate，否则「决策」本身就会拖过里程碑。
    if plan_schedule:
        try:
            _gate_day = plan_schedule["primary"]["date"]
            _gate_cut = _business_day_before(_gate_day, 2)
            if _dec_due > _gate_cut:
                _dec_due = max(_sv_date(today) or _gate_cut, _gate_cut)
        except Exception as e:
            logger.debug('忽略异常: %s', e)
    if blocker_count > 5:
        dec_rows.append(dict(dec="升级资源，清空 Blocker 积压。",
                             why=f"{blocker_count} 个未关闭 Blocker 分布在 {mods_with_blockers} 个模块，超过当前关闭能力。",
                             owner="Program Manager + FW Lead", by=_dec_due, gate=dev_milestone,
                             impact="里程碑准入条件受阻断。"))
    if fail_rate > 40:
        dec_rows.append(dict(dec="批准针对 FAIL 模块的质量冲刺。",
                             why=f"模块通过率 {pass_rate}%（{fail_modules} 个模块 FAIL）低于容忍线。",
                             owner="Quality Lead", by=_dec_due, gate=dev_milestone,
                             impact="就绪度下降，存在排期滑移风险。"))
    if functional_blockers and len(functional_blockers) > 3:
        dec_rows.append(dict(dec="批准功能性 Blocker 优先级上调。",
                             why="核心体验受威胁，功能流程被阻断。",
                             owner="Program Manager", by=_dec_due, gate=dev_milestone,
                             impact="发布 gate 被阻断。"))
    if score < 60:
        dec_rows.append(dict(dec="重新校准里程碑或交付日期。",
                             why=f"健康分 {score}/100 低于阈值。",
                             owner="Program Manager / SLT", by=_dec_due, gate=dev_milestone,
                             impact="里程碑滑移，需要治理评审。"))
    if not dec_rows:
        dec_rows.append(dict(dec="本期无需高管决策。", why="项目按当前节奏推进。",
                             owner="Program Manager", by=_dec_due, gate=dev_milestone,
                             impact="无。"))
    lines.append("| 待决策事项 | 决策 Owner | 需要截止 | 保护的 Gate | 延迟影响 |")
    lines.append("|---|---|---|---|---|")
    for d in dec_rows[:5]:
        lines.append(f"| {_cell(d['dec'])} — {_cell(d['why'])} | {_cell(d['owner'])} | {d['by']} | "
                     f"{_cell(d['gate'])} | {_cell(d['impact'])} |")
    lines.append("")
    lines.append("---")
    lines.append("")

    # 四、里程碑就绪
    lines.append("## 四、里程碑就绪")
    lines.append("")
    if plan_schedule:
        lines.append("| 里程碑 | 计划日期 | 状态 | 距 Gate | 风险说明 |")
        lines.append("|---|---|---|---|---|")
        _today_d = _datetime_str_to_date(today) or datetime.date.today()
        for _m in plan_schedule["milestones"]:
            _status = _m["status"] or "pending"
            _status_cn = {"done": "已完成", "in-progress": "进行中", "pending": "待开始",
                          "todo": "待开始", "not-started": "待开始"}.get(_status, _status)
            _name = _m["name"]
            if _m["category"] and _m["category"].lower() not in _name.lower():
                _name = f"{_m['category']} {_name}"
            if not _m["date"]:
                lines.append(f"| {_cell(_name)} | — | {_status_cn} | — | 计划库未填写日期，待排期。 |")
                continue
            _days = (_m["date"] - _today_d).days
            if _status == "done":
                _days_txt = "已关闭"
                _reason = "已完成。"
            elif _status == "in-progress":
                _days_txt = f"{_days:+d} 天"
                _reason = (f"启动已较计划滑移 {abs(_days)} 天，尚无实际启动记录。"
                           if _days < 0 else "当前阶段；未关闭 Blocker / Stale 积压是关键路径。")
            else:
                _days_txt = f"{_days:+d} 天"
                if _days < 0:
                    _reason = f"已超过计划日期 {abs(_days)} 天，仍未关闭。"
                elif _m["date"] > plan_schedule["primary"]["date"]:
                    _reason = "未来 gate。"
                else:
                    _reason = "下一个签收 gate。"
            lines.append(f"| {_cell(_name)} | {_m['date'].isoformat()} | {_status_cn} | {_days_txt} | {_cell(_reason)} |")
        lines.append("")
        _primary = plan_schedule["primary"]
        _gate_days = (_primary["date"] - _today_d).days
        _overdue = [m for m in plan_schedule["milestones"]
                    if m["date"] and m["index"] != _primary["index"] and m["date"] < _today_d
                    and m["status"] in ("pending", "todo", "not-started", "in-progress")]
        _overdue_txt = (f"另有 {', '.join(m['name'] for m in _overdue)} 已逾期仍未关闭，需优先处理。"
                        if _overdue else "")
        lines.append(f"**下一 Gate：** {_primary['name']} | {_primary['date'].isoformat()} | {_gate_days:+d} 天")
        lines.append("")
        lines.append(f"**里程碑评估：** 计划库 `{plan_schedule.get('plan_name', '')}` 驱动本报告；"
                     f"当前阶段为 {plan_schedule['primary_label']}，下一个 gate 是 **{_primary['name']}**"
                     f"（{_primary['date'].isoformat()}，{_gate_days:+d} 天）。{_overdue_txt}"
                     f"关键路径是关闭未关闭 Blocker / Stale 问题。"
                     f"准入条件：0 个 Blocker（当前 {blocker_count}），0 个功能性 Blocker（当前 {len(functional_blockers)}）。")
    else:
        _milestones = get_project_milestones(project_key)
        lines.append("| 里程碑 | 计划日期 | 实际日期 | 偏差 | 说明 |")
        lines.append("|---|---|---|---|---|")
        if not _milestones:
            lines.append(f"| {_cell(dev_stage or '计划未配置')} | — | — | — | "
                         f"计划库未找到 `{_cell(project_name)}` 计划；请在「计划库」中创建并保存"
                         f"（如 {_cell(dev_stage or 'MR0')} 计划）。 |")
        for _m in _milestones:
            _planned = _m.get("planned") or "待配置"
            _actual = _m.get("actual") or "待配置"
            _gap = "—"
            if _m.get("planned") and _m.get("actual"):
                _pd = _datetime_str_to_date(_m["planned"])
                _ad = _datetime_str_to_date(_m["actual"])
                if _pd and _ad:
                    _gap = f"{(_ad - _pd).days:+d} 天"
            lines.append(f"| {_cell(_m.get('name', ''))} | {_planned} | {_actual} | {_gap} | "
                         f"计划库不可用，回退到里程碑配置。 |")
        lines.append("")
        if _milestones:
            lines.append(f"**里程碑评估：** 计划库不可用，本周报回退到项目里程碑配置；"
                         f"当前主 gate 为 {dev_milestone}，关闭未关闭 Blocker / Critical 是关键路径。")
        else:
            lines.append(f"**里程碑评估：** 计划库未找到 `{_cell(project_name)}` 计划；"
                         f"当前阶段为 {dev_milestone}，请先在「计划库」中保存该阶段计划，再评估 gate 准入。")
    lines.append("")
    lines.append("---")
    lines.append("")

    # 五、质量指标
    lines.append("## 五、质量指标")
    lines.append("")
    p = prev or {}
    _prev_open = round((p.get("unresolved") or 0) / max(p.get("total") or 1, 1) * 100, 1)
    _prev7_net = int(p.get("resolved7", 0) or 0) - int(p.get("added7", 0) or 0)
    _cur7_net = resolved7 - added7

    def _q(label, prev_txt, cur_txt, delta, target, gap, higher=False, pct=False):
        _pv = prev_txt if (baseline["available"] and prev_txt is not None) else "无基线"
        _dv = _signed(delta, "%" if pct else "") if delta is not None else "—"
        _tv = _trend(delta, higher_is_better=higher) if delta is not None else "—"
        _tv = _trend_cn.get(_tv, _tv)
        return (label, _pv, cur_txt, _dv, target, gap, _tv)

    qrows = [
        _q("Blocker（未关闭）", p.get("blocker"), blocker_count,
           _delta(blocker_count, p.get("blocker")), "0", f"分布在 {mods_with_blockers} 个模块", False),
        _q("Critical（未关闭）", p.get("critical"), critical_count,
           _delta(critical_count, p.get("critical")), "gate 前 0", f"{critical_count} 条未关闭", False),
        _q("未解决 BC", p.get("bc"), bc_count,
           _delta(bc_count, p.get("bc")), "持续下降", "近 7 天净变化", False),
        _q("累计关闭率 %", _pct(p.get("resolve_rate")), f"{resolve_rate}%",
           _delta(resolve_rate, p.get("resolve_rate")), "≥80（全周期）",
           "低于目标" if resolve_rate < 80 else "达到/高于目标", True, pct=True),
        _q("未解决率（当期） %", _pct(_prev_open) if baseline["available"] else None, f"{open_rate}%",
           _delta(open_rate, _prev_open) if baseline["available"] else None, "≤10",
           "高于目标" if open_rate > 10 else "达到/低于目标", False, pct=True),
        _q("模块通过率 %", _pct(p.get("pass_rate")), f"{pass_rate}%",
           _delta(pass_rate, p.get("pass_rate")), "≥80", f"{fail_modules} 个模块 FAIL", True, pct=True),
        _q("今日新增 / 解决", f"{p.get('today_new', 0)} / {p.get('today_resolved', 0)}" if baseline["available"] else None,
           f"{today_new} / {today_resolved}",
           (today_resolved - today_new) - (int(p.get("today_resolved", 0) or 0) - int(p.get("today_new", 0) or 0))
           if baseline["available"] else None, "解决 ≥ 新增", f"净 {today_resolved - today_new:+d}", True),
        _q("近 7 天新增 / 解决", f"{p.get('added7', 0)} / {p.get('resolved7', 0)}" if baseline["available"] else None,
           f"{added7} / {resolved7}", _cur7_net - _prev7_net if baseline["available"] else None,
           "净 ≤ 0", "新增流入 vs 关闭", False),
        _q("Reopen", p.get("reopen"), metrics["reopen"],
           _delta(metrics["reopen"], p.get("reopen")), "0", "当前状态为 Reopened 的问题", False),
        _q("Stale Critical", p.get("stale"), metrics["stale"],
           _delta(metrics["stale"], p.get("stale")), "0", f"超过 {STALE_DAYS} 天的未关闭 BC", False),
    ]
    lines.append("| 指标 | 上周基线 | 当前 | 周环比 | 目标 | 差距 | 趋势 |")
    lines.append("|---|---|---|---|---|---|---|")
    for q in qrows:
        lines.append(f"| {_cell(q[0])} | {_cell(q[1])} | {_cell(q[2])} | {_cell(q[3])} | "
                     f"{_cell(q[4])} | {_cell(q[5])} | {_cell(q[6])} |")
    lines.append("")
    if blockers:
        _top = blockers[0]
        _top_owner = _short_name(_top.get("developer"))
        _top_due = _capped_due(3)
        lines.append(f"**最需关闭的缺陷：** {_one_line(_top.get('title', ''))}（{_top.get('id', '')}，"
                     f"{_top_owner}，截止 {_top_due}）")
    else:
        lines.append("**最需关闭的缺陷：** 无未关闭 Blocker。")
    lines.append("")
    lines.append(f"**质量总趋势：** {_trend_cn.get(overall_trend, overall_trend)}（{overall_trend}）")
    lines.append("")
    lines.append(f"**趋势解释：** {trend_detail}")
    lines.append("")
    lines.append(_generate_daily_bug_svg(
        daily_stats, days=_chart_days,
        title=f"Bug Daily New vs Resolved (Bug-only, {_chart_days}d)"))
    lines.append("")
    lines.append("---")
    lines.append("")

    # 六、附录
    lines.append("## 六、附录")
    lines.append("")
    _last_date = daily_stats[-1].get("date", "n/a") if daily_stats else "n/a"
    lines.append(f"**数据来源：** 取自 {project_key} 项目状态快照（生成于 {snap_data_time}）。"
                 f"共 {total} 条问题跟踪（{unresolved} 条未解决），覆盖 {total_modules} 个模块；"
                 f"最新一天新增 {today_new} / 解决 {today_resolved}（{_last_date}）；"
                 f"每日统计截至 {_last_date}，图表窗口 {_chart_days} 天。")
    lines.append("")
    if fail_by_bc:
        _shown = min(12, len(fail_by_bc))
        if len(fail_by_bc) > _shown:
            _fail_label = f"FAIL 模块（按未解决 BC 排序，Top {_shown} / {len(fail_by_bc)}）"
        else:
            _fail_label = f"FAIL 模块（全部 {len(fail_by_bc)} 个，按未解决 BC 排序）"
        lines.append(f"**{_fail_label}**")
        lines.append("")
        lines.append("| 模块 | 未解决 BC | Blocker | Critical | 未解决 | 总数 |")
        lines.append("|---|---|---|---|---|---|")
        for m in fail_by_bc[:12]:
            lines.append(f"| {_cell(m.get('module', ''))} | {m.get('bc', 0)} | {m.get('b', 0)} | "
                         f"{m.get('c', 0)} | {m.get('unresolved', 0)} | {m.get('total', 0)} |")
    lines.append("")
    blocker_ids = [it.get("id") for it in blockers if it.get("id")]
    if len(blocker_ids) >= blocker_count:
        _acc = f"全部 {blocker_count} 个未关闭 Blocker 已在模块明细中对账（{', '.join(blocker_ids)}）。"
    else:
        _acc = (f"{len(blocker_ids)} / {blocker_count} 个未关闭 Blocker 出现在模块 Top-N 明细中；"
                f"缺口 {blocker_count - len(blocker_ids)} 个需回到 Jira 核对（{', '.join(blocker_ids)}）。")
    lines.append(f"**Blocker / Critical 对账：** {_acc} 另有 {critical_count} 个未关闭 Critical（按问题去重）。")
    lines.append("")
    if metrics["reopen"]:
        lines.append(f"**Reopen 溯源：** 快照中有 {metrics['reopen']} 个当前未关闭问题处于 Reopened 状态（时点值，不是重开事件数）。")
    else:
        lines.append("**Reopen 溯源：** 快照中没有当前未关闭问题处于 Reopened 状态（时点检查）。")
    lines.append("")
    if metrics["stale_items"]:
        _top_stale = ", ".join(f"{s['id']}（{s['days']} 天）" for s in metrics["stale_items"][:5])
        lines.append(f"**Stale 缺陷溯源：** {metrics['stale']} 个未关闭 BC 超过 {STALE_DAYS} 天；最老：{_top_stale}。")
    else:
        lines.append(f"**Stale 缺陷溯源：** 快照中没有超过 {STALE_DAYS} 天的未关闭 BC。")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append(f"*由 Potential Tools 自动生成；数据截至 {snap_data_time}（快照）· 报告生成 {today}。*")
    lines.append("")

    _md = normalize_md_tables("\n".join(lines))
    _quality = check_snapshot(snap)
    if not _quality['ok']:
        logger.warning('周报数据待核验 %s: %s', project_key,
                       '；'.join(i['message'] for i in _quality['issues'][:5]))
        _md = insert_notice(_md, _quality)
    assert_report_structure(_md, WEEKLY_REPORT_SECTIONS, target='周报 %s' % project_key)
    return _md, None


def save_weekly_report_to_notes(project_key, reporter="", user_id=1, report=None, snap=None):
    """生成项目周报并保存到牛马笔记。

    调度器等调用方已经生成过周报时，可直接传入 report/snap，避免重复生成与重复读快照。
    """
    import datetime
    if snap is None:
        snap = load_snapshot(project_key)
    if report is None:
        report, err = generate_weekly_report(project_key, reporter, snap=snap)
        if err:
            return None, err

    today = datetime.datetime.now()
    week_num = today.isocalendar()[1]
    note_uid = "weekly-report-" + project_key + "-" + today.strftime("%Y%m%d")
    project_name = (snap or {}).get("project_name") or project_key
    title = "【项目周报】" + project_name + " - 第" + str(week_num) + "周"
    
    try:
        from db import notes as notes_db
        existing = notes_db.get_note_by_uid(user_id, note_uid)
        if existing:
            notes_db.update_note(user_id, note_uid, content=report)
            note = notes_db.get_note_by_uid(user_id, note_uid)
        else:
            note = notes_db.create_note(
                user_id=user_id,
                note_uid=note_uid,
                title=title,
                content=report,
                category="项目周报",
                tags=["项目周报", project_key],
                pinned=True,
            )
        return note, None
    except Exception as e:
        return None, "保存到牛马笔记失败: " + str(e)


