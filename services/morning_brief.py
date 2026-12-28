# -*- coding: utf-8 -*-
"""每日早报 / 会前 briefing（v13.7.0）。

纯规则拼装、不调大模型（秒级返回，适合 8:30 定时推送和语音播报）：
1. **里程碑**：计划库里未来 N 天到期 + 最近已逾期未完成的节点（按计划分组）；
2. **行动项**：``services.action_items.summary`` 的逾期 / 3 天内到期 / 无日期未闭环数；
3. **项目快照**：各项目未解决 CR、Blocker/Critical、FAIL 模块、健康分 + 数据新鲜度。

入口::

    build_brief(user_id=1, today=None, ahead_days=7) -> dict
    build_meeting_brief(project, user_id=1, today=None) -> dict
    to_speech_text(markdown) -> str    # 去掉 Markdown 符号，给 TTS 朗读
"""
from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from services import action_items as ai_svc

logger = logging.getLogger(__name__)

_WEEKDAYS = ('周一', '周二', '周三', '周四', '周五', '周六', '周日')
_DONE_STATUS = ('done', '已完成', '完成', 'closed', '关闭', 'cancel', 'cancelled', '已取消')


def _as_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str) and value.strip():
        for fmt in ('%Y-%m-%d', '%Y/%m/%d'):
            try:
                return datetime.strptime(value.strip()[:10], fmt).date()
            except ValueError:
                continue
    return date.today()


def _node_done(node: Dict[str, Any]) -> bool:
    if str(node.get('doneDate') or '').strip():
        return True
    st = str(node.get('status') or '').strip().lower()
    if st in _DONE_STATUS:
        return True
    prog = str(node.get('progress') or '').strip().rstrip('%')
    try:
        if prog and float(prog) >= 100:
            return True
    except ValueError:
        pass
    return False


def _load_plans(user_id: int) -> List[Dict[str, Any]]:
    try:
        from routes import plans as plans_routes
        return plans_routes.list_plans(user_id) or []
    except Exception as exc:
        logger.debug('早报读取计划库失败: %s', exc)
        return []


def _load_projects() -> List[Dict[str, Any]]:
    try:
        from services import project_assistant as pa
        return pa.list_snapshot_summaries() or []
    except Exception as exc:
        logger.debug('早报读取项目快照失败: %s', exc)
        return []


def _plan_matches_scope(plan: Dict[str, Any], scope: str) -> bool:
    if not scope:
        return True
    s = scope.strip().lower()
    hay = ' '.join(str(plan.get(k) or '') for k in ('projectName', 'name', 'projectType')).lower()
    meta = plan.get('meta') or {}
    if isinstance(meta, dict):
        hay += ' ' + str(meta.get('project_key') or meta.get('projectKey') or '').lower()
    return s in hay


def collect_milestones(plans: List[Dict[str, Any]], today: date,
                       past_days: int = 7, ahead_days: int = 7) -> List[Dict[str, Any]]:
    """从计划库节点里找「最近 past_days 内已逾期未完成」+「未来 ahead_days 内到期」。"""
    out: List[Dict[str, Any]] = []
    lo = today - timedelta(days=past_days)
    hi = today + timedelta(days=ahead_days)
    for plan in plans or []:
        plan_name = str(plan.get('projectName') or plan.get('name') or '未命名计划')
        for node in plan.get('nodes') or []:
            if not isinstance(node, dict) or _node_done(node):
                continue
            raw = node.get('date') or node.get('planDate') or node.get('cwvDate') or ''
            d = None
            try:
                d = datetime.strptime(str(raw)[:10], '%Y-%m-%d').date()
            except (ValueError, TypeError):
                d = None
            if not d or d < lo or d > hi:
                continue
            days_left = (d - today).days
            if days_left < 0:
                state = 'overdue'
            elif days_left == 0:
                state = 'today'
            else:
                state = 'upcoming'
            cwv = str(node.get('cwvDate') or '')[:10]
            out.append({
                'plan': plan_name,
                'node': str(node.get('name') or '').strip() or '(未命名节点)',
                'date': d.strftime('%Y-%m-%d'),
                'days_left': days_left,
                'state': state,
                'owner': str(node.get('owner') or '').strip(),
                'cwv': cwv if cwv and cwv != d.strftime('%Y-%m-%d') else '',
                'is_milestone': bool(node.get('isMilestone')),
            })
    out.sort(key=lambda x: (x['date'], 0 if x['is_milestone'] else 1, x['plan'], x['node']))
    return out


def collect_primary_milestones(plans: List[Dict[str, Any]], today: date,
                               existing: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    """v13.9.0：每个计划当前的主里程碑倒计时（即使超出 ahead_days 窗口也前置提示）。"""
    from services import plan_schedule
    from services.milestone_ready import working_days_between
    seen = {(str(m.get('plan') or ''), str(m.get('node') or '')) for m in (existing or [])}
    out: List[Dict[str, Any]] = []
    for plan in plans or []:
        plan_name = str(plan.get('projectName') or plan.get('name') or '未命名计划')
        try:
            sched = plan_schedule.build_schedule(plan.get('nodes') or [], today=today)
        except Exception as exc:
            logger.debug('早报读取主里程碑失败: %s', exc)
            continue
        if not sched or not sched.get('primary'):
            continue
        p = sched['primary']
        d = p.get('date')
        if not d or d < today:
            continue
        nm = str(p.get('name') or '')
        if (plan_name, nm) in seen:
            continue
        out.append({
            'plan': plan_name, 'node': nm, 'date': d.strftime('%Y-%m-%d'),
            'days_left': (d - today).days, 'workdays': working_days_between(today, d),
        })
    out.sort(key=lambda x: (x['date'], x['plan'], x['node']))
    return out


def _milestone_line(m: Dict[str, Any]) -> str:
    dl = m['days_left']
    if dl < 0:
        head = f"🔴 已逾期 {abs(dl)} 天"
    elif dl == 0:
        head = '🟡 今天到期'
    else:
        head = f"⚪ 还有 {dl} 天"
    extra = []
    if m.get('owner'):
        extra.append(f"负责人 {m['owner']}")
    if m.get('cwv'):
        extra.append(f"CWV {m['cwv']}")
    tail = f"（{'，'.join(extra)}）" if extra else ''
    return f"- {head}：**{m['plan']}** · {m['node']}（{m['date']}）{tail}"


def _action_line(it: Dict[str, Any]) -> str:
    dl = it.get('days_left')
    if dl is not None and dl < 0:
        head = f"🔴 逾期 {abs(dl)} 天"
    elif dl == 0:
        head = '🟡 今天到期'
    elif dl is not None:
        head = f"🟡 还有 {dl} 天"
    else:
        head = '⚪ 无截止日期'
    who = it.get('owner') or '未指定'
    proj = f"[{it['project']}] " if it.get('project') else ''
    return f"- {head}：{proj}{it.get('title')}（{who}，{it.get('due_date') or '无日期'}）"


def _project_line(p: Dict[str, Any]) -> str:
    age = p.get('age_hours')
    age_txt = f'{age:.1f}h' if isinstance(age, (int, float)) else '—'
    stale = ' ⚠️陈旧' if isinstance(age, (int, float)) and age > 24 else ''
    return (f"| {p.get('name') or p.get('key')} | {p.get('unresolved', 0)} | "
            f"{p.get('bc_unresolved', 0)} | {p.get('fail_modules', 0)} | "
            f"{p.get('health_score', '—')} | {age_txt}{stale} |")


def plan_diff_markdown(changes: List[Dict[str, Any]], limit: int = 8) -> str:
    try:
        from services import plan_diff
        return plan_diff.format_changes_markdown(changes, limit=limit)
    except Exception as exc:
        logger.debug('格式化计划变更失败: %s', exc)
        return ''


def _pick_projects_by_scope(projects: List[Dict[str, Any]], scope: str) -> List[Dict[str, Any]]:
    if not scope:
        return projects
    s = scope.strip().lower()
    return [p for p in projects
            if s in str(p.get('key') or '').lower() or s in str(p.get('name') or '').lower()]


def build_brief(user_id: int = 1, today: Any = None, ahead_days: int = 7,
                scope: str = '', plans: Optional[List[Dict[str, Any]]] = None,
                projects: Optional[List[Dict[str, Any]]] = None,
                meeting: bool = False) -> Dict[str, Any]:
    t = _as_date(today)
    all_plans = _load_plans(user_id) if plans is None else plans
    all_projects = _load_projects() if projects is None else projects
    plans_scope = [p for p in all_plans if _plan_matches_scope(p, scope)]
    projects_scope = _pick_projects_by_scope(all_projects, scope)

    milestones = collect_milestones(plans_scope, t, past_days=7, ahead_days=ahead_days)
    primary_ms = collect_primary_milestones(plans_scope, t, existing=milestones)
    act_summary = ai_svc.summary(user_id, days=3, today=t)
    plan_changes: List[Dict[str, Any]] = []
    try:
        from services import plan_diff
        name_map = {str(p.get('id')): str(p.get('name') or p.get('projectName') or '')
                    for p in all_plans if p.get('id')}
        plan_changes = plan_diff.recent_changes(
            user_id, days=7, scope=scope, today=t, plan_names=name_map)
    except Exception as exc:
        logger.debug('早报读取计划变更失败: %s', exc)

    title = '会前简报' if meeting else '每日早报'
    head = f"# {title} · {t.strftime('%Y-%m-%d')}（{_WEEKDAYS[t.weekday()]}）"
    if scope:
        head += f" · {scope}"
    lines: List[str] = [head, '']

    # 一、里程碑
    lines.append(f'## 一、里程碑（近 7 天逾期 / 未来 {ahead_days} 天到期）')
    for pm in primary_ms[:5]:
        lines.append(f"- 🎯 主里程碑：**{pm['plan']}** · {pm['node']}（{pm['date']}，还有 "
                     f"{pm['days_left']} 天 / {pm['workdays']} 个工作日）")
    if milestones:
        lines += [_milestone_line(m) for m in milestones[:15]]
        if len(milestones) > 15:
            lines.append(f'- 其余 {len(milestones) - 15} 项见计划库')
    else:
        lines.append(f'- 近 7 天没有逾期，未来 {ahead_days} 天没有计划库节点到期')
    lines.append('')

    # 二、行动项
    overdue = act_summary['overdue']
    due_soon = act_summary['due_soon']
    lines.append('## 二、行动项')
    if overdue or due_soon:
        lines += [_action_line(x) for x in overdue[:10]]
        lines += [_action_line(x) for x in due_soon[:10]]
    else:
        lines.append('- 没有逾期或 3 天内到期的行动项')
    if act_summary['open_no_due']:
        lines.append(f"- 另有 {act_summary['open_no_due']} 项未闭环行动项未设截止日期")
    lines.append('')

    # 三、计划变更（v13.8.0）
    lines.append('## 三、计划变更（近 7 天）')
    if plan_changes:
        lines += [ln for ln in plan_diff_markdown(plan_changes, limit=8).splitlines() if ln.strip()]
    else:
        lines.append('- 近 7 天计划库没有记录到变更')
    lines.append('')

    # 四、项目快照
    lines.append('## 四、项目快照')
    if projects_scope:
        lines.append('| 项目 | 未解决 CR | Blocker/Critical | FAIL 模块 | 健康分 | 数据距现在 |')
        lines.append('|---|---|---|---|---|---|')
        for p in projects_scope[:10]:
            lines.append(_project_line(p))
    else:
        lines.append('- 暂无项目快照数据')
    lines.append('')

    # 五、今日风险变化（v13.10.0 风险雷达）
    risk_radar_data = None
    try:
        from services import risk_radar as _risk_svc
        risk_radar_data = _risk_svc.build_risk_radar(user_id=user_id, today=t, persist=plans is None)
    except Exception as exc:
        logger.debug('早报读取风险雷达失败: %s', exc)
    lines.append('## 五、今日风险变化（风险雷达）')
    if risk_radar_data:
        rc = risk_radar_data.get('counts') or {}
        rr_lines = risk_radar_data.get('markdown', '').splitlines()
        # 去掉风险雷达自己的标题、首条汇总行与页脚提示，只保留条目
        body = []
        for ln in rr_lines[2:]:
            s = ln.strip()
            if not s or s.startswith('（页面'):
                continue
            if s.startswith(f"今日风险：") or s.startswith('- 🟢 今日暂无'):
                body.append('- ' + s.lstrip('- '))
                continue
            body.append(ln)
        lines += body[:16] if body else ['- 今日暂无新增风险']
        if len(body) > 16:
            lines.append(f"- 其余 {len(body) - 16} 条见 /risk-radar")
    else:
        lines.append('- 风险雷达暂不可用')
    lines.append('')

    markdown = '\n'.join(lines).strip() + '\n'
    brief = {
        'title': title,
        'date': t.strftime('%Y-%m-%d'),
        'weekday': _WEEKDAYS[t.weekday()],
        'scope': scope,
        'milestones': milestones,
        'primary_milestones': primary_ms,
        'actions': {
            'overdue': overdue, 'due_soon': due_soon,
            'open_no_due': act_summary['open_no_due'], 'open': act_summary['open'],
        },
        'projects': projects_scope,
        'plan_changes': plan_changes,
        'risk_radar': ({k: risk_radar_data.get(k) for k in
                        ('level', 'level_label', 'counts', 'risks', 'improvements', 'readiness')}
                       if risk_radar_data else None),
        'counts': {
            'milestones': len(milestones),
            'milestones_overdue': sum(1 for m in milestones if m['state'] == 'overdue'),
            'actions_overdue': len(overdue),
            'actions_due_soon': len(due_soon),
            'plan_changes': len(plan_changes),
            'risk_red': ((risk_radar_data or {}).get('counts') or {}).get('red', 0),
            'risk_yellow': ((risk_radar_data or {}).get('counts') or {}).get('yellow', 0),
        },
        'markdown': markdown,
    }
    brief['text'] = to_speech_text(markdown)
    return brief


def build_meeting_brief(project: str, user_id: int = 1, today: Any = None) -> Dict[str, Any]:
    """会前 10 分钟简报：只看某个项目，里程碑窗口放宽到 14 天。"""
    return build_brief(user_id=user_id, today=today, ahead_days=14, scope=project or '', meeting=True)


_MD_PATTERNS = (
    (re.compile(r'^#{1,6}\s*', re.M), ''),
    (re.compile(r'\*\*(.+?)\*\*'), r'\1'),
    (re.compile(r'`([^`]+)`'), r'\1'),
    (re.compile(r'^\s*\|?\s*[-:|\s]+\|[^\n]*$', re.M), ''),
    (re.compile(r'^\s*\|\s*', re.M), ''),
    (re.compile(r'\s*\|\s*$', re.M), ''),
    (re.compile(r'\s*\|\s*'), '，'),
    (re.compile(r'^\s*[-*•]\s*', re.M), ''),
    (re.compile(r'[🔴🟡⚪]\s*'), ''),
)


def to_speech_text(markdown: str) -> str:
    """把早报 Markdown 压成适合语音播报的口语稿（无符号、不断句怪异）。"""
    s = str(markdown or '')
    for pat, repl in _MD_PATTERNS:
        s = pat.sub(repl, s)
    s = re.sub(r'\n{2,}', '\n', s)
    s = re.sub(r'[ \t]{2,}', ' ', s)
    return s.strip()