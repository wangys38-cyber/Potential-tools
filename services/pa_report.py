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

from services.pa_snapshot import load_snapshot
from services.pa_common import _is_functional_issue, _is_ios_module
from services.pa_config import (
    get_project_dev_stage, get_project_milestones, _datetime_str_to_date,
)
from services.snapshot_contract import assert_report_structure
from services.health_score import health_score
from services import snapshot_history
from services.plan_schedule import get_plan_schedule

NA_TEXT = "Not Available"
STALE_DAYS = 30          # 未解决 BC 超过该天数记为 stale
BASELINE_MAX_GAP = 7     # 历史基线最多回退 7 天，再久不冒充「昨日」

logger = logging.getLogger(__name__)

# 日报 / 周报的结构契约：六段固定，顺序固定（路线图 10.0 · P1）
DAILY_REPORT_SECTIONS = (
    '### 1. EXECUTIVE SUMMARY',
    '### 2. KEY ISSUES',
    '### 3. ACTION ITEMS & DECISIONS NEEDED',
    '### 4. MILESTONE READINESS',
    '### 5. QUALITY METRICS & TRENDS',
    '### 6. APPENDIX',
)
WEEKLY_REPORT_SECTIONS = (
    '## 一、基础信息',
    '## 二、本周进展总结',
    '## 三、模块状态概览',
    '## 四、每日趋势与BUG曲线',
    '## 五、下周计划',
    '## 六、风险与建议',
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

    return {
        "score": score, "label": "Green" if score >= 80 else ("Yellow" if score >= 60 else "Red"),
        "total": total, "unresolved": unresolved, "bc": bc,
        "fail": fail, "pass": pass_n, "modules": modules_n,
        "blocker": blocker, "critical": critical, "reopen": reopen,
        "stale": len(stale), "stale_items": stale,
        "resolve_rate": round((total - unresolved) / max(total, 1) * 100, 1),
        "pass_rate": round(pass_n / max(modules_n, 1) * 100, 1),
        "today_new": today_new, "today_resolved": today_resolved,
        "added7": added7, "resolved7": resolved7,
    }


def _load_baseline(project_key, snap):
    """取报告对比基线：快照日前一天，最远回退 BASELINE_MAX_GAP 天。

    返回 dict：available / day / snap / gap_days / reason / coverage_days。
    """
    day = _sv_date((snap or {}).get("generated_at"))
    if day is None:
        return {"available": False, "day": None, "snap": None,
                "reason": "Snapshot has no valid generated_at", "coverage_days": 0}
    try:
        coverage = len(snapshot_history.list_history(project_key))
    except Exception as e:
        logger.warning("读取快照历史失败 %s: %s", project_key, e)
        coverage = 0
    if coverage < 2:
        return {"available": False, "day": None, "snap": None,
                "reason": "Fewer than 2 archived snapshots", "coverage_days": coverage}

    target = _shift_day(day, -1)
    base_day, base_snap = snapshot_history.load_latest_before(project_key, target)
    if not base_snap:
        return {"available": False, "day": None, "snap": None,
                "reason": "No archived snapshot before the report date", "coverage_days": coverage}
    bd = _sv_date(base_day)
    gap = (day - bd).days if bd else 999
    if gap > BASELINE_MAX_GAP:
        return {"available": False, "day": base_day, "snap": base_snap,
                "reason": f"Latest baseline {base_day} is {gap} days old (> {BASELINE_MAX_GAP})",
                "coverage_days": coverage}
    return {"available": True, "day": base_day, "snap": base_snap,
            "reason": "", "gap_days": gap, "coverage_days": coverage}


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


def _generate_daily_bug_svg(daily_stats, days=14, width=720, height=240,
                           title="Bug Daily New vs Resolved"):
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

    def circles(pts, color, val):
        x, y = pts[-1]
        return (f'<circle cx="{x}" cy="{y}" r="3.2" fill="{color}"/>'
                f'<text x="{x}" y="{y - 7}" text-anchor="middle" font-size="11" '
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
        f'<text x="{width - 162}" y="22" font-size="11" font-family="-apple-system,Segoe UI,Roboto,sans-serif" fill="currentColor" fill-opacity="0.65">New</text>'
        f'<circle cx="{width - 108}" cy="18" r="4" fill="#16a34a"/>'
        f'<text x="{width - 98}" y="22" font-size="11" font-family="-apple-system,Segoe UI,Roboto,sans-serif" fill="currentColor" fill-opacity="0.65">Resolved</text>'
        + ''.join(grid)
        + f'<polyline points="{poly(new_pts)}" fill="none" stroke="#0071e3" stroke-width="2" stroke-linejoin="round"/>'
        + f'<polyline points="{poly(res_pts)}" fill="none" stroke="#16a34a" stroke-width="2" stroke-linejoin="round"/>'
        + circles(new_pts, '#0071e3', new_vals[-1])
        + circles(res_pts, '#16a34a', res_vals[-1])
        + ''.join(xlabels)
        + '</svg>'
    )
    return svg


def generate_daily_report(project_key, reporter=""):
    """基于项目状态快照生成项目日报，返回Markdown格式的日报内容"""
    import datetime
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
    for m in modules:
        top_list = m.get("top_list", [])
        for it in top_list:
            if it.get("sev") == "blocker" and it.get("status") not in ["Resolved", "Closed"]:
                blocker_list.append(it)

    # 健康度状态
    if score >= 80:
        health_status = "正常"
        health_color = "绿色"
    elif score >= 60:
        health_status = "有风险"
        health_color = "黄色"
    else:
        health_status = "阻塞"
        health_color = "红色"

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
    NA = "Not Available"
    # Primary Milestone 以 /plan-generator 的计划库为准（如 Santos 的 MR0 FC），
    # 计划库不可用时才回退到 dev_stage 配置。
    plan_schedule = get_plan_schedule(project_name)
    dev_stage = get_project_dev_stage(project_key) or ""
    if plan_schedule:
        dev_milestone = plan_schedule["primary_label"]
    else:
        dev_milestone = dev_stage or "Active Milestone"

    # gate 前的最后一个工作日：动作 / 决策的截止日不能晚于它，否则「before the gate」自相矛盾
    _gate_iso = plan_schedule["gate_date"].isoformat() if plan_schedule else ""
    _gate_cutoff = _business_day_before(_gate_iso, 1) if _gate_iso else ""

    def _capped_due(days):
        due = _business_day_after(today, days)
        if _gate_cutoff and due > _gate_cutoff:
            return _gate_cutoff
        return due

    def _milestone_for_due(due):
        """按 Due 落在哪个 gate 区间推导该行里程碑，避免整表都写当前 gate。"""
        if not plan_schedule or not due:
            return dev_milestone
        gates = [m for m in plan_schedule["milestones"] if m["date"].isoformat() <= due]
        if not gates:
            return dev_milestone
        gate = gates[-1]
        if gate["index"] == plan_schedule["primary"]["index"]:
            return dev_milestone
        if gate["index"] > plan_schedule["primary"]["index"]:
            return gate["name"]
        return gate["category"] or gate["name"]

    # 健康度 / 风险趋势
    health = "Green" if score >= 80 else ("Yellow" if score >= 60 else "Red")
    # Executive Summary 末尾的一行总状态：只统计 Bug 单，数字与 KPI / 快照同源
    _sev = snap.get("severity_totals") or {}
    _b_open = int((_sev.get("blocker") or {}).get("total", 0)) - int((_sev.get("blocker") or {}).get("resolved", 0))
    _c_open = int((_sev.get("critical") or {}).get("total", 0)) - int((_sev.get("critical") or {}).get("resolved", 0))
    _non_bug = stats.get("non_bug_total")
    cr_overall_line = (
        f"{total} bug{'s' if total != 1 else ''} tracked · {unresolved} open "
        f"({round(unresolved / max(total, 1) * 100, 1)}%) · {bc_count} open BC "
        f"({_b_open} Blocker / {_c_open} Critical) · module pass {pass_rate}% "
        f"({pass_modules}/{total_modules}) · health {health} {score}/100"
    )
    if _non_bug is not None:
        cr_overall_line += f" · {_non_bug} non-Bug issue(s) excluded (Story / Task / Check List)"
    risk_trend = "Stable"
    trend_detail = "Insufficient daily data for trend comparison."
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
            trend_detail = f"Open unresolved rose by {diff} over the last 7 days (added {added}, resolved {resolved}); new inflow outpaces closure."
        elif diff < 0:
            risk_trend = "Improving"
            trend_detail = f"Open unresolved decreased by {abs(diff)} over the last 7 days (added {added}, resolved {resolved}); closure outpaces new inflow."
        else:
            risk_trend = "Stable"
            trend_detail = f"Open unresolved held flat over the last 7 days (added {added}, resolved {resolved})."
    elif daily_stats and len(daily_stats) >= 2:
        last = daily_stats[-1]
        prev_d = daily_stats[-2]
        net = (last.get("new_count", 0) - last.get("resolved_count", 0)) - (prev_d.get("new_count", 0) - prev_d.get("resolved_count", 0))
        risk_trend = "Worsening" if net > 0 else ("Improving" if net < 0 else "Stable")
        trend_detail = f"Latest day net change vs prior day: {net:+d}."

    # 总判定：不能只看未解决总数。Blocker / Critical / Stale / 解决率各自有方向，
    # 只要同时存在改善项与恶化项，就输出 Mixed，避免「Risk Trend 恶化、Quality Trend 改善」自相矛盾。
    overall_trend = risk_trend
    _worse, _better = [], []
    if baseline["available"] and prev:
        _signals = [
            ("Blocker", _delta(metrics.get("blocker"), prev.get("blocker")), False, ""),
            ("Critical", _delta(metrics.get("critical"), prev.get("critical")), False, ""),
            ("BC", _delta(metrics.get("bc"), prev.get("bc")), False, ""),
            ("Stale", _delta(metrics.get("stale"), prev.get("stale")), False, ""),
            ("Reopen", _delta(metrics.get("reopen"), prev.get("reopen")), False, ""),
            ("Resolve", _delta(resolve_rate, prev.get("resolve_rate")), True, "%"),
            ("Pass", _delta(pass_rate, prev.get("pass_rate")), True, "%"),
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
            trend_detail = (f"Mixed — worsening: {', '.join(_worse[:3])}; improving: {', '.join(_better[:3])}; "
                            f"net unresolved {_net7:+g} over 7 days." if _net7 is not None else
                            f"Mixed — worsening: {', '.join(_worse[:3])}; improving: {', '.join(_better[:3])}.")
        else:
            _vtxt = f"{risk_trend} on open unresolved over 7 days"
            if _worse:
                _vtxt += "; worsening: " + ", ".join(_worse[:3])
            if _better:
                _vtxt += "; improving: " + ", ".join(_better[:3])
            trend_detail = _vtxt + "."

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
        attention.append(f"{it.get('id', '')} — {_one_line(it.get('title', ''))[:90]} ({it.get('module', '')}, {it.get('status', '')})")
    for it in functional_blockers[:2]:
        if it.get('id') and it.get('id') not in [b.get('id') for b in blocker_list]:
            attention.append(f"{it.get('id', '')} — {_one_line(it.get('title', ''))[:90]} ({it.get('module', '')}, {it.get('status', '')})")
    if fail_by_bc and not attention:
        tf = fail_by_bc[0]
        attention.append(f"{tf.get('module', '')} module: {tf.get('bc', 0)} unresolved BC ({tf.get('b', 0)} Blocker / {tf.get('c', 0)} Critical).")
    if not attention:
        attention.append("No open Blocker or functional issue in scope this window.")

    # Schedule / Quality / SLT impact（更具体）
    if blocker_count > 0 or functional_blockers:
        schedule_impact = (f"{blocker_count} active Blocker(s) across {mods_with_blockers} module(s) are compressing the "
                           f"{dev_milestone} integration buffer; advancement is contingent on priority closure.")
    elif fail_rate > 0.3:
        schedule_impact = f"{fail_modules} module(s) in FAIL compress the {dev_milestone} readiness window."
    else:
        schedule_impact = f"On track against the {dev_milestone} baseline; no schedule buffer compression detected."

    quality_impact = (f"{blocker_count} Blocker / {critical_count} Critical / {bc_count} unresolved BC in scope; "
                      f"open rate {open_rate}% (target ≤10%), cumulative closure {resolve_rate}%, module pass {pass_rate}% ({pass_modules}/{total_modules}); "
                      f"{fail_modules} module(s) in FAIL.")
    if fail_by_bc:
        quality_impact += (" Top FAIL modules by open BC: " + ", ".join(m.get('module', '') for m in fail_by_bc[:3]) + ".")

    mgmt_actions = []
    if blocker_count > 5:
        mgmt_actions.append(f"Escalate resources to clear {blocker_count} accumulated Blocker(s).")
    if fail_rate > 0.4:
        mgmt_actions.append(f"Approve a focused quality sprint to lift module pass rate ({fail_modules} modules in FAIL).")
    if functional_blockers and len(functional_blockers) > 3:
        mgmt_actions.append("Uplift functional-issue priority to protect core experience.")
    slt_needed = " ".join(a.rstrip(".") + "." for a in mgmt_actions) if mgmt_actions else "None — project on track; no executive intervention required this window."

    # Gate 可达成性：给出到 gate 的工作日、需要关的 Blocker 数和最近一版净变化
    gate_burndown = ""
    if plan_schedule:
        _gate = plan_schedule["primary"]
        _wd = _business_days_between(today, _gate["date"].isoformat())
        _net_b = _delta(blocker_count, prev.get("blocker")) if (prev and prev.get("blocker") is not None) else None
        if _wd is None or _wd <= 0:
            gate_burndown = (f"{blocker_count} Blocker ({len(functional_blockers)} functional) against "
                             f"{dev_milestone} gate on {_gate['date'].isoformat()}: gate date reached; "
                             f"closure status must be confirmed today.")
        else:
            _pace = round(blocker_count / _wd, 1)
            if blocker_count == 0:
                _verdict = "gate Blocker criteria met"
            elif _net_b is not None and _net_b >= 0:
                _verdict = f"not on track (latest Blocker change {_net_b:+g})"
            else:
                _verdict = f"direction improving, required pace {_pace}/working day"
            gate_burndown = (f"{blocker_count} Blocker ({len(functional_blockers)} functional) vs "
                             f"{_wd} working day(s) to {_gate['name']}; need "
                             f"{_pace} closure(s)/working day — {_verdict}.")

    if health == "Red":
        assessment = (f"Conclusion first: {project_name} readiness is critically threatened by {blocker_count} active Blocker(s) and {critical_count} Critical issue(s), "
                      f"demanding immediate escalation and scope governance before {dev_milestone} can be qualified.")
    elif health == "Yellow":
        assessment = (f"Conclusion first: {project_name} is at risk; {blocker_count} Blocker(s) and {critical_count} Critical issue(s) must be prioritized to protect the {dev_milestone} window.")
    else:
        assessment = (f"Conclusion first: {project_name} is healthy and on track; {blocker_count} Blocker(s) remaining are within normal closure cadence for {dev_milestone}.")

    lines = []
    # Header
    _chart_days = 30 if len([d for d in daily_stats if isinstance(d, dict)]) >= 30 else 14
    lines.append(f"## AIW Daily Executive Report — {project_name}")
    lines.append(f"Program Manager: {reporter or 'Wang Yongshuo'} | Date: {today} | Detail 48h | Trend 7d | Chart {_chart_days}d")
    lines.append(f"Data snapshot: {snap_data_time} | Report generated: {today}")
    lines.append("")
    lines.append("---")
    lines.append("")

    # 1. Executive Summary
    lines.append("### 1. EXECUTIVE SUMMARY")
    lines.append("")
    # 一句话结论 + 一行硬指标，先给判断再给证据，避免九条同构 bullet
    lines.append(f"> **{health} · {score}/100** — {unresolved} open ({open_rate}%) · {blocker_count} Blocker / {critical_count} Critical · {bc_count} unresolved BC")
    lines.append("")
    lines.append("| Open | Open rate | Unresolved BC | Blocker / Critical | Module pass | Cumulative closure |")
    lines.append("|---|---|---|---|---|---|")
    lines.append(f"| {unresolved} | {open_rate}% | {bc_count} | {blocker_count} / {critical_count} | {pass_rate}% ({pass_modules}/{total_modules}) | {resolve_rate}% |")
    lines.append("")
    if _net7 is not None:
        _risk_extra = ""
        if _worse:
            _risk_extra += "; worse " + ", ".join(_worse[:2])
        if _better:
            _risk_extra += "; better " + ", ".join(_better[:2])
        lines.append(f"**Risk Trend:** {overall_trend} — unresolved {_net7:+d} over 7 days{_risk_extra}.")
    else:
        lines.append(f"**Risk Trend:** {overall_trend}.")
    lines.append("")
    _baseline_note = (f"baseline {baseline['day']}" if baseline["available"]
                      else f"baseline unavailable ({baseline['reason']})")
    _non_bug_note = stats.get("non_bug_total")
    _legacy_note = ""
    if baseline["available"] and _archive_has_no_created(baseline.get("snap")):
        _legacy_note = "; baseline archive lacks issue create dates, so Stale comparison starts today"
    lines.append(
        f"**Data Confidence:** snapshot {snap_data_time}; {_baseline_note}; "
        f"history coverage {baseline['coverage_days']} day(s); "
        f"{_non_bug_note if _non_bug_note is not None else NA} non-Bug issue(s) excluded from scoring"
        f"{_legacy_note}. Report health (score {score}/100): {health}."
    )
    lines.append("")
    lines.append(f"**Top Attention — {min(len(attention), 4)} issues to clear first**")
    lines.append("")
    for i, a in enumerate(attention[:4], 1):
        _ref, _sep, _rest = a.partition(" — ")
        lines.append(f"{i}. **{_ref}** — {_rest}" if _sep else f"{i}. {a}")
    lines.append("")
    lines.append(f"**Schedule.** {schedule_impact}")
    lines.append("")
    if gate_burndown:
        lines.append(f"**Gate Burn-down:** {gate_burndown}")
        lines.append("")
    lines.append(f"**Quality.** {quality_impact}")
    lines.append("")
    lines.append(f"**Ask.** {slt_needed}")
    lines.append("")
    lines.append(f"**Assessment.** {assessment}")
    lines.append("")
    lines.append(_generate_daily_bug_svg(
        daily_stats, days=_chart_days,
        title=f"Bug Daily New vs Resolved (Bug-only, {_chart_days}d)"))
    lines.append("")
    lines.append(f"- **CR Overall Status (Bug-only):** {cr_overall_line}")
    lines.append("")
    lines.append("---")
    lines.append("")

    # 2. Key Issues
    lines.append("### 2. KEY ISSUES")
    lines.append("")
    key_rows = []
    for it in blocker_list[:4]:
        if not any(r['ref'] == it.get('id') for r in key_rows):
            key_rows.append(dict(prio="P1", issue=_one_line(it.get('title', '')),
                                 sched="Compresses milestone integration margin; requires priority closure.",
                                 qual=f"Blocker — {it.get('module', NA)}; blocks core function delivery.",
                                 ms=dev_milestone, owner=_short_name(it.get('developer')), ref=it.get('id') or "-"))
    for it in functional_blockers[:3]:
        if not any(r['ref'] == it.get('id') for r in key_rows):
            key_rows.append(dict(prio="P1", issue=_one_line(it.get('title', '')),
                                 sched="Blocking functional qualification.",
                                 qual=f"Functional Blocker — {it.get('module', NA)}; user-facing failure, high severity.",
                                 ms=dev_milestone, owner=_short_name(it.get('developer')), ref=it.get('id') or "-"))
    if fail_by_bc and not key_rows:
        tf = fail_by_bc[0]
        key_rows.append(dict(prio="P2", issue=f"{tf.get('module', '')} module: {tf.get('bc', 0)} unresolved BC.",
                             sched="Module-level risk to the next milestone window.",
                             qual=f"Module FAIL ({tf.get('b', 0)} Blocker / {tf.get('c', 0)} Critical / {tf.get('unresolved', 0)} open).",
                             ms=dev_milestone, owner=NA, ref="-"))
    lines.append("| Priority | Key Issue | Impact | Owner / Milestone | Reference ID |")
    lines.append("|---|---|---|---|---|")
    for r in key_rows[:7]:
        lines.append(f"| {r['prio']} | {r['issue']} | {r['qual']} | {r['owner']} · {r['ms']} | <span class='nb-nowrap'>{r['ref']}</span> |")
    lines.append("")
    lines.append("---")
    lines.append("")

    # 3. Action Items & Decisions Needed
    lines.append("### 3. ACTION ITEMS & DECISIONS NEEDED")
    lines.append("")
    lines.append("**ACTION ITEMS**")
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
            if _o != NA:
                return _o
        return "Module Owner"

    for it in blocker_list[:3]:
        _owner = _short_name(it.get("developer"))
        if _owner == NA:
            _owner = "Issue Owner"
        _due = _capped_due(3)
        actions.append(dict(
            prio="P1",
            act=f"Close {it.get('id', '')} — {_one_line(it.get('title', ''))[:55]} ({it.get('module', '')}, Blocker/{it.get('status', '')}) and verify.",
            owner=_owner, due=_due,
            outcome="Blocker closed; verification evidence attached.",
            ms=_milestone_for_due(_due)))
        if it.get("id"):
            _covered.add(it.get("id"))
    _extra_func = [it for it in functional_blockers if it.get("id") not in _covered]
    if len(_extra_func) > 1:
        _func_owner = _short_name(_extra_func[0].get("developer"))
        if _func_owner == NA:
            _func_owner = "FW Lead"
        _due = _capped_due(3)
        actions.append(dict(
            prio="P1",
            act=f"Burn down the remaining {len(_extra_func)} user-facing functional Blocker(s) before the {dev_milestone} gate.",
            owner=_func_owner,
            due=_due,
            outcome="Functional blocker count reaches zero.",
            ms=_milestone_for_due(_due)))
    for tf in fail_by_bc[:2]:
        _due = _business_day_after(today, 10)
        actions.append(dict(
            prio="P2",
            act=f"Run a focused sprint on {tf.get('module', '')} to cut {tf.get('open_bc_count', tf.get('bc', 0))} unresolved BC.",
            owner=_module_owner(tf), due=_due,
            outcome=f"{tf.get('module', '')} returns to PASS.",
            ms=_milestone_for_due(_due)))
    if not actions:
        _due = _business_day_after(today, 10)
        actions.append(dict(prio="P2", act="Continue on-track execution and maintain current quality.",
                            owner="Program Manager", due=_due,
                            outcome="Milestone stays on baseline.",
                            ms=_milestone_for_due(_due)))
    # 同一条动作只留一次，最多 6 条，避免执行清单被重复行占满
    _seen_act, _uniq = set(), []
    for a in actions:
        _k = a["act"][:80]
        if _k not in _seen_act:
            _seen_act.add(_k)
            _uniq.append(a)
    actions = _uniq[:6]
    lines.append("| Priority | Follow-up Action | Owner | Due Date | Gate |")
    lines.append("|---|---|---|---|---|")
    for a in actions:
        lines.append(f"| {a['prio']} | {a['act']} | {a['owner']} | {a['due']} | {a['ms']} |")
    lines.append("")
    lines.append("**DECISIONS NEEDED**")
    lines.append("")
    dec_rows = []
    _dec_due = _capped_due(5)
    if blocker_count > 5:
        dec_rows.append(dict(dec="Escalate resources to clear the Blocker backlog.",
                             why=f"{blocker_count} open Blockers across {mods_with_blockers} module(s) exceed current closure capacity.",
                             owner="Program Manager + FW Lead", by=_dec_due, gate=dev_milestone,
                             impact="Milestone entrance criteria blocked."))
    if fail_rate > 0.4:
        dec_rows.append(dict(dec="Approve a focused quality sprint for FAIL modules.",
                             why=f"Module pass rate {pass_rate}% ({fail_modules} FAIL) below tolerance.",
                             owner="Quality Lead", by=_dec_due, gate=dev_milestone,
                             impact="Readiness degraded; schedule slip risk."))
    if functional_blockers and len(functional_blockers) > 3:
        dec_rows.append(dict(dec="Approve priority uplift for functional blockers.",
                             why="Core experience at risk; functional flow blocked.",
                             owner="Program Manager", by=_dec_due, gate=dev_milestone,
                             impact="Release gate blocked."))
    if score < 60:
        dec_rows.append(dict(dec="Re-baseline the milestone or delivery date.",
                             why=f"Health score {score}/100 below threshold.",
                             owner="Program Manager / SLT", by=_dec_due, gate=dev_milestone,
                             impact="Milestone slip; governance review required."))
    if not dec_rows:
        dec_rows.append(dict(dec="No executive decision required this window.",
                             why="Project on track.", owner="Program Manager", by=_dec_due,
                             gate=dev_milestone, impact="None."))
    lines.append("| Decision Required | Decision Owner | Required By | Gate Protected | Impact if Delayed |")
    lines.append("|---|---|---|---|---|")
    for d in dec_rows[:5]:
        lines.append(f"| {d['dec']} — {d['why']} | {d['owner']} | {d['by']} | {d['gate']} | {d['impact']} |")
    lines.append("")
    lines.append("---")
    lines.append("")

    # 4. Milestone Readiness
    lines.append("### 4. MILESTONE READINESS")
    lines.append("")
    _milestones = get_project_milestones(project_key)
    if plan_schedule:
        lines.append("| Milestone | Planned Date | Status | Days to Gate | Risk Reason |")
        lines.append("|---|---|---|---|---|")
        _today_d = _datetime_str_to_date(today) or datetime.date.today()
        for _m in plan_schedule["milestones"]:
            _status = _m["status"] or "pending"
            _days = (_m["date"] - _today_d).days
            if _status == "done":
                _days_txt = "Closed"
                _reason = "Closed."
            elif _status == "in-progress":
                _days_txt = f"{_days:+d}d"
                if _days < 0:
                    _reason = f"Start slipped {abs(_days)}d vs plan; no actual start recorded."
                else:
                    _reason = "Current phase; open Blocker/Stale backlog is the critical path."
            else:
                _days_txt = f"{_days:+d}d"
                _reason = "Future gate." if _m["date"] > plan_schedule["primary"]["date"] else "Next sign-off gate."
            lines.append(f"| {_m['name']} | {_m['date'].isoformat()} | {_status} | {_days_txt} | {_reason} |")
        lines.append("")
        _primary = plan_schedule["primary"]
        _gate_days = (_primary["date"] - _today_d).days
        lines.append(
            f"**Milestone Assessment:** Plan library `{plan_schedule.get('plan_name', '')}` drives this report; "
            f"current phase is {plan_schedule['primary_label']}, next gate **{_primary['name']}** on "
            f"{_primary['date'].isoformat()} ({_gate_days:+d} days). Closure of open Blockers/Stale issues is the critical path. "
            f"Entrance criteria: 0 Blocker (currently {blocker_count}), 0 functional Blocker (currently {len(functional_blockers)})."
        )
    else:
        lines.append("| Milestone | Planned Date | Actual Date | Schedule Gap | Gap / Risk Reason |")
        lines.append("|---|---|---|---|---|")
        if not _milestones:
            _milestones = [{"name": st, "planned": "", "actual": ""}
                           for st in ["SQR3a", "SQR3b", "SQR4", "CF/SQR5", "RRR"]]
        dev_upper = dev_stage.upper()
        _cur_ms = None
        for _m in _milestones:
            _st = _m["name"]
            _planned = _m["planned"] or NA
            _actual = _m["actual"] or NA
            _gap = "NA"
            try:
                if _m["planned"] and _m["actual"]:
                    _pd = _datetime_str_to_date(_m["planned"])
                    _ad = _datetime_str_to_date(_m["actual"])
                    if _pd and _ad:
                        _gap = f"{(_ad - _pd).days:+d}d"
            except Exception:
                pass
            _st_upper = _st.upper()
            _is_current = (_st_upper in dev_upper or dev_upper.startswith(_st_upper)
                           or (_st_upper.split('/')[0] in dev_upper))
            if _is_current:
                _cur_ms = _st
            _reason = ("Current active milestone; open Blocker/Stale backlog is the critical path."
                       if _is_current else "Historical gate; closure record not in this snapshot.")
            lines.append(f"| {_st} | {_planned} | {_actual} | {_gap} | {_reason} |")
        lines.append("")
        if _cur_ms:
            _ms_note = (f"Current active milestone is {_cur_ms}; it is running behind plan by the gap above and is the primary "
                        f"quality sign-off gate. Closure of open Blockers/Critical issues is the critical path.")
        else:
            _ms_note = f"{dev_milestone} is the primary readiness gate for quality sign-off."
        lines.append(f"**Milestone Assessment:** {_ms_note}")
    lines.append("")
    lines.append("---")
    lines.append("")

    # 5. Quality Metrics & Trends
    lines.append("### 5. QUALITY METRICS & TRENDS")
    lines.append("")
    lines.append("| Metric | Previous | Current | Change | Readiness Expectation | Quality Gap | Trend |")
    lines.append("|---|---|---|---|---|---|---|")
    # 质量指标：Previous / Change / Trend 全部由历史快照算出；无基线才降级为 Not Available。
    p = prev or {}

    def _fmt_row(label, prev_txt, cur_txt, delta, expectation, gap, higher=False, pct=False):
        d_txt = _signed(delta, "%" if pct else "")
        trend = _trend(delta, higher_is_better=higher)
        return (label, prev_txt, cur_txt, d_txt, expectation, gap, trend)

    qrows = []
    if baseline["available"]:
        qrows.append(_fmt_row("Blocker (open)", p.get("blocker"), blocker_count,
                              _delta(blocker_count, p.get("blocker")), "0",
                              f"Open in {mods_with_blockers} module(s)", False))
        qrows.append(_fmt_row("Critical (open)", p.get("critical"), critical_count,
                              _delta(critical_count, p.get("critical")), "0 at gate",
                              f"{critical_count} open", False))
        qrows.append(_fmt_row("Unresolved BC", p.get("bc"), bc_count,
                              _delta(bc_count, p.get("bc")), "Decreasing",
                              "7-day net open BC change", False))
        qrows.append(_fmt_row("Cumulative Closure %", p.get("resolve_rate"), resolve_rate,
                              _delta(resolve_rate, p.get("resolve_rate")), "≥80 (all-time)",
                              f"{'Below' if resolve_rate < 80 else 'At/above'} target", True, pct=True))
        _prev_open = round((p.get("unresolved") or 0) / max(p.get("total") or 1, 1) * 100, 1)
        qrows.append(_fmt_row("Open Rate %", _prev_open, open_rate,
                              _delta(open_rate, _prev_open), "≤10",
                              f"{'Above' if open_rate > 10 else 'At/below'} target", False, pct=True))
        qrows.append(_fmt_row("Module Pass %", p.get("pass_rate"), pass_rate,
                              _delta(pass_rate, p.get("pass_rate")), "≥80",
                              f"{fail_modules} module(s) in FAIL", True, pct=True))
        t_new, t_res = p.get("today_new", 0), p.get("today_resolved", 0)
        _today_delta = (today_resolved - today_new) - (t_res - t_new)
        qrows.append(_fmt_row("Today Added / Resolved", f"{t_new} / {t_res}",
                              f"{today_new} / {today_resolved}", _today_delta,
                              "Resolved ≥ Added", f"Net {today_resolved - today_new:+d}", True))
        _cur7_net = _resolved7 - _added7
        _prev7_net = int(p.get("resolved7", 0) or 0) - int(p.get("added7", 0) or 0)
        qrows.append(_fmt_row("7-Day Added / Resolved", f"{p.get('added7', 0)} / {p.get('resolved7', 0)}",
                              f"{_added7} / {_resolved7}", _cur7_net - _prev7_net,
                              "Net ≤ 0", "New inflow vs closure", False))
        qrows.append(_fmt_row("Reopen", p.get("reopen"), metrics["reopen"],
                              _delta(metrics["reopen"], p.get("reopen")),
                              "0", "Currently open with Reopened status", False))
        qrows.append(_fmt_row("Stale Critical Issues", p.get("stale"), metrics["stale"],
                              _delta(metrics["stale"], p.get("stale")),
                              "0", f"Open BC older than {STALE_DAYS} days", False))
    else:
        qrows = [
            ("Blocker (open)", NA_TEXT, blocker_count, NA_TEXT, "0",
             f"Open in {mods_with_blockers} module(s)", NA_TEXT),
            ("Critical (open)", NA_TEXT, critical_count, NA_TEXT, "0 at gate",
             f"{critical_count} open", NA_TEXT),
            ("Unresolved BC", NA_TEXT, bc_count, NA_TEXT, "Decreasing",
             "7-day net open BC change", risk_trend),
            ("Cumulative Closure %", NA_TEXT, resolve_rate, NA_TEXT, "≥80 (all-time)",
             f"{'Below' if resolve_rate < 80 else 'At/above'} target", NA_TEXT),
            ("Open Rate %", NA_TEXT, open_rate, NA_TEXT, "≤10",
             f"{'Above' if open_rate > 10 else 'At/below'} target", NA_TEXT),
            ("Module Pass %", NA_TEXT, pass_rate, NA_TEXT, "≥80",
             f"{fail_modules} module(s) in FAIL", NA_TEXT),
            ("Today Added / Resolved", NA_TEXT, f"{today_new} / {today_resolved}", NA_TEXT,
             "Resolved ≥ Added", f"Net {today_resolved - today_new:+d}", risk_trend),
            ("7-Day Added / Resolved", NA_TEXT, f"{_added7} / {_resolved7}", NA_TEXT,
             "Net ≤ 0", "New inflow vs closure", risk_trend),
            ("Reopen", NA_TEXT, metrics["reopen"], NA_TEXT, "0",
             f"Not Available ({baseline['reason']})", NA_TEXT),
            ("Stale Critical Issues", NA_TEXT, metrics["stale"], NA_TEXT, "0",
             f"Not Available ({baseline['reason']})", NA_TEXT),
        ]
    for q in qrows:
        lines.append(f"| {q[0]} | {q[1]} | {q[2]} | {q[3]} | {q[4]} | {q[5]} | {q[6]} |")
    lines.append("")
    most_gap = (blocker_list[0].get('title') or NA) if blocker_list else ("No blocker reported." if blocker_count == 0 else NA)
    _top_owner = _short_name(blocker_list[0].get("developer")) if blocker_list else "Issue Owner"
    if _top_owner == NA:
        _top_owner = "Issue Owner"
    _top_due = _capped_due(3) if blocker_list else NA
    lines.append(f"**Overall Quality Trend:** {overall_trend}")
    lines.append("")
    lines.append(f"**Top Defect Owned For Closure:** {most_gap} ({_top_owner}, due {_top_due})")
    lines.append("")
    lines.append(f"**Trend Explanation:** {trend_detail}")
    lines.append("")
    lines.append("---")
    lines.append("")

    # 6. Appendix
    lines.append("### 6. APPENDIX")
    lines.append("")
    if daily_stats:
        _last_date = daily_stats[-1].get('date', 'n/a')
    else:
        _last_date = 'n/a'
    lines.append(f"**Data Source Traceability.** Extracted from the project status snapshot for {project_key} generated at {snap_data_time}. {total} issues tracked ({unresolved} open) across {total_modules} modules; {today_new} added / {today_resolved} resolved on the latest day ({_last_date}); daily stats run through {_last_date}, chart window {_chart_days} day(s).")
    lines.append("")
    if fail_by_bc:
        _shown = min(12, len(fail_by_bc))
        if len(fail_by_bc) > _shown:
            _fail_label = f"FAIL Modules (Top {_shown} of {len(fail_by_bc)} by open BC):"
        else:
            _fail_label = f"FAIL Modules (all {len(fail_by_bc)}, by open BC):"
        lines.append(f"**{_fail_label}**")
        lines.append("")
        lines.append("| Module | Open BC | Blocker | Critical | Open | Total |")
        lines.append("|---|---|---|---|---|---|")
        for m in fail_by_bc[:12]:
            lines.append(f"| {m.get('module', '')} | {m.get('bc', 0)} | {m.get('b', 0)} | {m.get('c', 0)} | {m.get('unresolved', 0)} | {m.get('total', 0)} |")
    lines.append("")
    _maps = []
    for m in modules:
        tl = m.get("top_list") or []
        ids = [it.get('id') for it in tl[:3] if it.get('id')]
        if ids:
            _maps.append((m.get('module', ''), ids))
    if _maps:
        lines.append("**Focal Area Defect Mapping — representative open issues**")
        lines.append("")
        lines.append("| Module | Open issues |")
        lines.append("|---|---|")
        for _mod, _ids in _maps[:12]:
            lines.append(f"| {_mod} | {', '.join(_ids)} |")
        if len(_maps) > 12:
            lines.append("")
            lines.append(f"*{len(_maps) - 12} further module(s) with open issues are listed in the project detail view.*")
        lines.append("")
    blocker_ids = [it.get('id') for it in blocker_list if it.get('id')]
    if len(blocker_ids) >= blocker_count:
        _acc = f"all {blocker_count} open Blocker(s) reconciled in module detail ({', '.join(blocker_ids)})."
    else:
        _acc = (f"{len(blocker_ids)} of {blocker_count} open Blocker(s) appear in module top-N detail; "
                f"coverage gap {blocker_count - len(blocker_ids)} must be checked in Jira ({', '.join(blocker_ids)}).")
    lines.append(f"**Blocker & Critical Accounting.** {_acc} {critical_count} open Critical issue(s) (deduplicated by issue).")
    lines.append("")
    if metrics["reopen"]:
        lines.append(f"**Reopen Traceability.** {metrics['reopen']} currently open issue(s) carry a Reopened status in the snapshot (point-in-time, not a reopen event count).")
        lines.append("")
    else:
        lines.append("**Reopen Traceability.** No currently open issue carries a Reopened status in the snapshot (point-in-time check).")
        lines.append("")
    if metrics["stale_items"]:
        top_stale = ", ".join(f"{s['id']} ({s['days']}d)" for s in metrics["stale_items"][:5])
        lines.append(f"**Stale Defect Traceability.** {metrics['stale']} open BC older than {STALE_DAYS} days; oldest: {top_stale}.")
    else:
        lines.append(f"**Stale Defect Traceability.** No open BC older than {STALE_DAYS} days in the snapshot.")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append(f"*Auto-generated by Potential Tools; data as of {snap_data_time} (snapshot) · report generated {today}.*")
    lines.append("")

    # 结构契约：缺段/乱序/表格断开直接抛错，不发出半成品日报
    _md = "\n".join(lines)
    assert_report_structure(_md, DAILY_REPORT_SECTIONS, target='日报 %s' % project_key)
    return _md, None


def save_daily_report_to_notes(project_key, reporter="", user_id=1):
    """生成项目日报并保存到牛马笔记"""
    import datetime
    report, err = generate_daily_report(project_key, reporter)
    if err:
        return None, err

    note_uid = "daily-report-" + project_key + "-" + datetime.datetime.now().strftime("%Y%m%d")
    project_name = (load_snapshot(project_key) or {}).get("project_name") or project_key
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

    # 日报落库后，把当天项目状态同步一份到智能知识库（与拉数据时共用同一份文档，覆盖更新）
    try:
        from services.project_status_sync import sync_project_status_to_kb
        sync_project_status_to_kb(project_key, user_id=user_id)
    except Exception as e:
        logger.warning('日报保存后同步知识库失败（不影响主流程）: %s', e)

    return note, None




def generate_weekly_report(project_key, reporter=""):
    """基于项目状态快照生成项目周报，返回Markdown格式的周报内容"""
    import datetime
    snap = load_snapshot(project_key)
    if not snap:
        return None, "项目状态尚未生成，请先生成项目状态"

    today = datetime.datetime.now()
    today_str = today.strftime("%Y-%m-%d")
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

    plan_schedule = get_plan_schedule(project_name)
    dev_milestone = plan_schedule["primary_label"] if plan_schedule else "未配置"
    gate_name = gate_date = gate_days = ""
    if plan_schedule:
        gate_name = plan_schedule["primary"]["name"]
        gate_date = plan_schedule["primary"]["date"].isoformat()
        gate_days = _business_days_between(today_str, gate_date)

    metrics = _snap_metrics(snap)
    score = metrics["score"]
    blocker_count = metrics["blocker"]
    critical_count = metrics["critical"]

    if score >= 80:
        health_status = "正常"
    elif score >= 60:
        health_status = "有风险"
    else:
        health_status = "阻塞"

    # 本周趋势（最近7天）
    week_data = daily_stats[-7:] if daily_stats and len(daily_stats) >= 7 else daily_stats
    week_new = sum(d.get("new_count", 0) for d in week_data) if week_data else 0
    week_resolved = sum(d.get("resolved_count", 0) for d in week_data) if week_data else 0
    net_change = week_resolved - week_new

    # FAIL模块列表（按BC数量排序）
    fail_module_list = [m for m in modules if m.get("fail")]
    fail_module_list.sort(key=lambda x: -x.get("bc", 0))

    # 问题老化分析
    all_unresolved = []
    for m in modules:
        top = m.get("top_list", [])
        for it in top:
            if it.get("status") not in ["Resolved", "Closed"]:
                all_unresolved.append(it)
    new_status_count = sum(1 for it in all_unresolved if it.get("status") == "New")
    in_progress_count = sum(1 for it in all_unresolved if it.get("status") in ["In Progress", "Open", "Reopened"])

    # 生成周报内容
    lines = []
    
    # 标题
    lines.append("# 项目周报")
    lines.append("")
    lines.append(f"**{project_name}** | 第{today.isocalendar()[1]}周")
    lines.append("")
    snap_data_time = snap.get("generated_at") or snap.get("built_ts") or today_str
    lines.append(f"> 数据来源：项目状态快照 · 快照时间 {snap_data_time} · 报告生成于 {today_str}")
    lines.append("")
    
    lines.append("---")
    lines.append("")
    
    # 一、基础信息
    lines.append("## 一、基础信息")
    lines.append("")
    lines.append("| 项目 | 内容 |")
    lines.append("|------|------|")
    lines.append(f"| 项目名称 | {project_name} |")
    lines.append(f"| 报告周期 | 第 {today.isocalendar()[1]} 周 |")
    lines.append(f"| 汇报人 | {reporter or '自动生成'} |")
    lines.append(f"| 生成时间 | {today.strftime('%Y-%m-%d %H:%M')} |")
    lines.append(f"| 整体状态 | {health_status}（{score}分） |")
    lines.append(f"| 当前阶段 | {dev_milestone} |")
    if plan_schedule:
        lines.append(f"| 下一 Gate | {gate_name} · {gate_date}（{gate_days:+d} 工作日） |")
    lines.append("")
    
    # 关键指标
    lines.append("### 本周关键指标")
    lines.append("")
    lines.append("| 指标 | 数值 | 说明 |")
    lines.append("|------|------|------|")
    lines.append(f"| Bug总数 | {total} | 累计问题数 |")
    lines.append(f"| 未解决CR | {unresolved} | 待处理问题 |")
    lines.append(f"| 未解决率（当期） | {open_rate}% | 未解决 / 全部，目标 ≤10% |")
    lines.append(f"| 累计关闭率 | {resolve_rate}% | 历史累计，不代表当期关闭速度 |")
    lines.append(f"| 未解决BC | {bc_count} | Blocker+Critical |")
    lines.append(f"| Blocker | {blocker_count} | 阻塞性问题 |")
    lines.append(f"| Critical | {critical_count} | 严重问题 |")
    lines.append(f"| 模块状态 | {fail_modules}FAIL / {pass_modules}PASS | 共{total_modules}个模块 |")
    lines.append("")
    
    lines.append("---")
    lines.append("")
    
    # 二、本周进展总结
    lines.append("## 二、本周进展总结")
    lines.append("")
    lines.append(f"- **本周新增**：{week_new} 条CR")
    lines.append(f"- **本周解决**：{week_resolved} 条CR")
    if net_change > 0:
        lines.append(f"- **净减少**：{net_change} 条（解决速度 > 新增速度，趋势向好）")
    elif net_change < 0:
        lines.append(f"- **净增加**：{abs(net_change)} 条（新增速度 > 解决速度，需要关注）")
    else:
        lines.append("- **基本持平**：新增和解决数量相当")
    lines.append(f"- **问题老化**：{new_status_count} 个新问题，{in_progress_count} 个进行中")
    lines.append("")
    
    lines.append("---")
    lines.append("")
    
    # 三、模块状态概览
    lines.append("## 三、模块状态概览")
    lines.append("")
    
    if fail_module_list:
        lines.append("### FAIL模块 Top 10")
        lines.append("")
        lines.append("| 排名 | 模块 | 未解决BC | Blocker | Critical | 未解决总数 |")
        lines.append("|------|------|----------|---------|----------|------------|")
        top_fail = fail_module_list[:10]
        for i, m in enumerate(top_fail, 1):
            lines.append(f"| {i} | {m.get('module','')} | {m.get('bc',0)} | {m.get('b',0)} | {m.get('c',0)} | {m.get('unresolved',0)} |")
        lines.append("")
    else:
        lines.append("所有模块状态正常（PASS）")
        lines.append("")
    
    lines.append("---")
    lines.append("")
    
    # 四、每日趋势与BUG曲线
    lines.append("## 四、每日趋势与BUG曲线")
    lines.append("")
    
    # 计算趋势数据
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
            trend_data.append({
                "date": d.get("date", ""),
                "new": d.get("new_count", 0),
                "resolved": d.get("resolved_count", 0),
                "unresolved": daily_unresolved[i],
            })
    
    if trend_data:
        # 与日报共用同一套内联 SVG（蓝新增 / 绿解决），不再输出紫色柱状表
        lines.append("")
        lines.append(_generate_daily_bug_svg(
            recent_daily, days=7, height=220,
            title="Bug 每日新增 / 解决（近 7 天）"))
        lines.append("")

        # 趋势分析
        if len(trend_data) >= 2:
            first_unresolved = trend_data[0]["unresolved"]
            last_unresolved = trend_data[-1]["unresolved"]
            diff = last_unresolved - first_unresolved
            if diff < 0:
                trend_analysis = f"**趋势向好**：本周未解决BUG减少 {abs(diff)} 条"
            elif diff > 0:
                trend_analysis = f"**需关注**：本周未解决BUG增加 {diff} 条"
            else:
                trend_analysis = "**持平**：本周未解决BUG数量保持稳定"
            lines.append(f"**趋势分析**：{trend_analysis}")
            lines.append("")
    else:
        lines.append("暂无每日趋势数据")
        lines.append("")
    
    lines.append("---")
    lines.append("")
    
    # 五、下周计划
    lines.append("## 五、下周计划")
    lines.append("")
    if plan_schedule and gate_days and gate_days > 0:
        _pace = round(blocker_count / gate_days, 1)
        lines.append(f"- **保护 {gate_name}（{gate_date}）**："
                     f"{gate_days} 个工作日内关闭 {blocker_count} 个 Blocker，需 {_pace} 条/工作日")
    else:
        lines.append(f"- **优先处理**：{min(blocker_count, 10)} 条 Blocker 阻塞性问题")
    lines.append(f"- **重点关注**：{min(bc_count, 20)} 条 BC（Blocker+Critical）严重问题")
    lines.append(f"- **模块攻坚**：{len(fail_module_list)} 个 FAIL 模块需要重点跟进")
    if open_rate > 10:
        _goal = f"把未解决率从 {open_rate}% 压到 ≤10%"
    else:
        _goal = f"保持未解决率 {open_rate}% 在 ≤10% 目标内"
    lines.append(f"- **目标**：{_goal}，提升模块通过率")
    lines.append("")
    
    lines.append("---")
    lines.append("")
    
    # 六、风险与建议
    lines.append("## 六、风险与建议")
    lines.append("")
    
    risks = []
    if blocker_count > 0:
        risks.append(f"**阻塞风险**：存在 {blocker_count} 个 Blocker 级问题，可能影响项目进度")
    if bc_count > 30:
        risks.append(f"**严重问题过多**：未解决BC达 {bc_count} 个，质量风险较高")
    fail_ratio = fail_modules / max(total_modules, 1)
    if fail_ratio > 0.3:
        risks.append(f"**模块健康度差**：FAIL模块占比 {round(fail_ratio * 100, 1)}%，超过30%预警线")
    if open_rate > 10:
        risks.append(f"**未解决率过高**：当期未解决占比 {open_rate}%，超过10%目标线")
    if plan_schedule and gate_days and gate_days > 0 and blocker_count > 0:
        _pace = round(blocker_count / gate_days, 1)
        risks.append(f"**Gate 风险**：{blocker_count} 个 Blocker 对 {gate_days} 个工作日，"
                     f"需 {_pace} 条/工作日才能清空；{gate_name} 准入条件为 0 Blocker")
    
    if risks:
        for r in risks:
            lines.append(f"- {r}")
    else:
        lines.append("- 当前无重大风险")
    lines.append("")
    
    lines.append("---")
    lines.append("")
    lines.append(f"*本报告由 Potential Tools 自动生成，数据截止 {snap_data_time}（快照）；报告生成于 {today_str}*")
    lines.append("")

    _md = "\n".join(lines)
    assert_report_structure(_md, WEEKLY_REPORT_SECTIONS, target='周报 %s' % project_key)
    return _md, None



def save_weekly_report_to_notes(project_key, reporter="", user_id=1):
    """生成项目周报并保存到牛马笔记"""
    import datetime
    report, err = generate_weekly_report(project_key, reporter)
    if err:
        return None, err
    
    today = datetime.datetime.now()
    week_num = today.isocalendar()[1]
    note_uid = "weekly-report-" + project_key + "-" + today.strftime("%Y%m%d")
    project_name = (load_snapshot(project_key) or {}).get("project_name") or project_key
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


