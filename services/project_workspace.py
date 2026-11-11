# -*- coding: utf-8 -*-
"""v11.0 项目工作台聚合层。

只编排已有的快照、健康分、计划与行动台账，不复制任何计算：
- 健康分：services.health_score.health_score（唯一口径）
- 计划：services.mm_insights.build_plan_dashboard
- 行动：db.report_actions.ledger_summary
- 快照：services.pa_snapshot.load_snapshot / list_snapshot_summaries
"""
from datetime import datetime

from services import mm_insights, pa_snapshot
from services.health_score import health_label, health_score as compute_health_score


FRESH_HOURS = {
    'snapshot': 24,
    'plan': 24,
    'actions': 24 * 7,
}
SOURCE_LABEL = {
    'snapshot': '项目快照',
    'plan': '计划生成器',
    'actions': '行动台账',
}


def _as_of_text(value):
    """把快照字符串或 epoch 秒统一成可读时间。"""
    if not value:
        return ''
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value)).strftime('%Y-%m-%d %H:%M')
        except (ValueError, OSError, OverflowError):
            return ''
    text = str(value).strip()
    if not text:
        return ''
    # 已经带日期时间的字符串，原样保留到分钟。
    if len(text) >= 16 and text[:4].isdigit():
        return text[:16].replace('T', ' ')
    return text


def _parse_as_of(value):
    text = _as_of_text(value)
    if not text:
        return None
    for fmt in ('%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _freshness(as_of, source, max_age_hours, now=None):
    """单个区块的新鲜度；没有时间就是 missing，不冒充 fresh。"""
    now = now or datetime.now()
    parsed = _parse_as_of(as_of)
    if not parsed:
        return {
            'as_of': _as_of_text(as_of),
            'source': source,
            'state': 'missing',
            'age_hours': None,
            'max_age_hours': max_age_hours,
        }
    age = max(0.0, (now - parsed).total_seconds() / 3600)
    return {
        'as_of': _as_of_text(as_of),
        'source': source,
        'state': 'fresh' if age <= max_age_hours else 'stale',
        'age_hours': round(age, 1),
        'max_age_hours': max_age_hours,
    }


def _choice_map():
    choices = pa_snapshot.list_project_choices()
    return choices, {str(c.get('key') or '').upper(): c for c in choices}


def _summary_map(summaries):
    return {str(p.get('key') or '').upper(): p for p in (summaries or []) if p.get('key')}


def _health_payload(snap, summary):
    if snap:
        score, detail = compute_health_score(snap)
    elif summary:
        score = int(summary.get('health_score') or 0)
        detail = {}
    else:
        return None
    return {
        'score': score,
        'label': health_label(score),
        'status': 'good' if score >= 80 else ('warning' if score >= 60 else 'danger'),
        'detail': detail,
    }


def _top_risks(snap, limit=3):
    rows = []
    for item in (snap or {}).get('unresolved_bc') or []:
        if str(item.get('status') or '') in ('Resolved', 'Closed'):
            continue
        rows.append({
            'id': item.get('id') or '',
            'title': item.get('title') or '',
            'module': item.get('module') or '',
            'severity': item.get('sev') or '',
            'status': item.get('status') or '',
        })
    rank = {'blocker': 0, 'critical': 1}
    rows.sort(key=lambda r: (rank.get(str(r['severity']).lower(), 9), r['id']))
    return rows[:limit]


def _action_source(row):
    key = str(row.get('action_key') or '')
    if key.startswith('issue:'):
        return 'CR %s' % key.split(':', 1)[1]
    if key.startswith('module:'):
        return '模块 %s' % key.split(':', 1)[1]
    if key == 'functional_blockers':
        return '功能性 Blocker'
    return '行动台账'


def _next_actions(rows, limit=3):
    open_rows = [r for r in (rows or []) if r.get('status') == 'open']
    priority_rank = {'p0': 0, 'p1': 1, 'p2': 2, 'high': 0, 'medium': 1, 'low': 2}

    def sort_key(row):
        due = str(row.get('due') or '')
        return (
            0 if row.get('overdue') else 1,
            priority_rank.get(str(row.get('priority') or '').lower(), 9),
            due or '9999-99-99',
            str(row.get('id') or ''),
        )

    open_rows.sort(key=sort_key)
    return [{
        'key': r.get('action_key') or '',
        'title': r.get('title') or '',
        'priority': r.get('priority') or '',
        'owner': r.get('owner') or '',
        'due': r.get('due') or '',
        'gate': r.get('gate') or '',
        'status': r.get('status') or '',
        'overdue': bool(r.get('overdue')),
        'source': _action_source(r),
        'first_seen': r.get('first_seen') or '',
    } for r in open_rows[:limit]]


def _plan_payload(plan, choice, project_key):
    if not plan:
        return {
            'state': 'missing',
            'basis': 'none',
            'name': '',
            'id': '',
            'updated_at': '',
            'due': 0,
            'on_time': 0,
            'late': 0,
            'overdue': 0,
            'actual_done': 0,
            'rate': None,
            'state_class': 'idle',
            'next': None,
            'modules': [],
            'href': '/plan-generator?project=%s' % project_key,
        }
    return {
        'state': 'linked',
        'id': plan.get('id') or '',
        'name': plan.get('name') or '',
        'updated_at': _as_of_text(plan.get('updated_at')),
        'basis': plan.get('basis') or 'none',
        'due': plan.get('due') or 0,
        'on_time': plan.get('on_time') or 0,
        'late': plan.get('late') or 0,
        'overdue': plan.get('overdue') or 0,
        'actual_done': plan.get('actual_done') or 0,
        'rate': plan.get('rate'),
        'state_class': plan.get('state') or 'idle',
        'next': plan.get('next'),
        'modules': plan.get('modules') or [],
        'href': '/plan-generator?project=%s' % project_key,
    }


def build_ai_context(payload):
    """把工作台聚合结果压成只读上下文，供项目内问答引用。

    只放已经算好的事实与来源时间；不生成建议，也不允许写操作。
    """
    if not payload:
        return ''
    project = payload.get('project') or {}
    health = project.get('health') or {}
    plan = payload.get('plan') or {}
    actions = payload.get('actions') or {}
    freshness = payload.get('freshness') or {}
    lines = [
        '项目工作台（只读上下文，数字与时间均来自本页聚合）：',
        '项目 %s（%s）健康分 %s（%s）。' % (
            project.get('key') or '', project.get('name') or '',
            health.get('score', '—'), health.get('label') or '—'),
        '快照时间 %s；计划时间 %s；行动台账时间 %s。' % (
            (freshness.get('snapshot') or {}).get('as_of') or '无',
            (freshness.get('plan') or {}).get('as_of') or '无',
            (freshness.get('actions') or {}).get('as_of') or '无'),
    ]
    if plan.get('state') == 'missing':
        lines.append('软件计划：这个项目还没有关联计划。')
    else:
        lines.append(
            '软件计划：到期 %s，按期 %s，延期 %s，逾期 %s，达成率 %s，完成口径 %s；下一节点 %s。'
            % (plan.get('due'), plan.get('on_time'), plan.get('late'), plan.get('overdue'),
               ('%s%%' % plan.get('rate')) if plan.get('rate') is not None else '—',
               plan.get('basis') or 'none',
               ('%s %s' % ((plan.get('next') or {}).get('name') or '', (plan.get('next') or {}).get('date') or ''))
               if plan.get('next') else '无'))
    lines.append('行动台账：open %s，overdue %s，已关闭 %s。'
                 % (actions.get('open'), actions.get('overdue'), actions.get('cleared')))
    for i, row in enumerate((actions.get('next') or [])[:3], 1):
        lines.append('%s. %s（%s，%s，%s，来源 %s）' % (
            i, row.get('title') or '', row.get('priority') or '—', row.get('owner') or '未指派',
            row.get('due') or '无截止', row.get('source') or '行动台账'))
    risks = payload.get('risks') or []
    if risks:
        lines.append('优先 BC：' + '；'.join(
            '%s %s（%s·%s）' % (r.get('id') or '', r.get('title') or '', r.get('severity') or '', r.get('module') or '')
            for r in risks))
    lines.append('回答规则：只引用上面的数字和时间；数据缺失就说缺失；本工作台只读，可以基于 Next 3 说明优先级，但不要新增行动或执行任何写操作。')
    return '\n'.join(lines)


def build_workspace(project_key, user_id=None, today=None):
    """返回项目工作台数据；未知项目返回 None。"""
    key, choice = '', None
    choices, by_key = _choice_map()
    resolved = pa_snapshot.resolve_project_context(explicit_key=project_key)
    key = str(resolved.get('key') or '').strip().upper()
    if not key:
        return None
    choice = by_key.get(key) or {'key': key, 'name': key}

    summaries = pa_snapshot.list_snapshot_summaries()
    summary = _summary_map(summaries).get(key)
    snap = pa_snapshot.load_snapshot(key)

    # 计划：只有登录用户才有个人计划库；访客明确显示缺计划。
    project_for_match = summary or {'key': key, 'name': choice.get('name') or key}
    plans = []
    if user_id:
        try:
            from routes.plans import list_plans
            plans = list_plans(user_id)
        except Exception:
            plans = []
    try:
        plan_map, _coverage = mm_insights.build_plan_dashboard(
            plans, summaries if summary else [project_for_match], today=today)
    except Exception:
        plan_map = {}
    plan = plan_map.get(key)

    # 行动台账
    try:
        from db import report_actions
        ledger = report_actions.ledger_summary(key)
    except Exception:
        ledger = {'open': 0, 'overdue': 0, 'cleared': 0, 'rows': []}
    rows = ledger.get('rows') or []
    actions_as_of = ''
    seen = [str(r.get('last_seen') or '') for r in rows if r.get('last_seen')]
    if seen:
        actions_as_of = max(seen)

    snapshot_as_of = _as_of_text((snap or {}).get('generated_at'))
    plan_as_of = _as_of_text(plan.get('updated_at')) if plan else ''
    now = datetime.now()
    freshness = {
        'snapshot': _freshness(snapshot_as_of, SOURCE_LABEL['snapshot'], FRESH_HOURS['snapshot'], now),
        'plan': _freshness(plan_as_of, SOURCE_LABEL['plan'], FRESH_HOURS['plan'], now)
        if plan else dict(_freshness('', SOURCE_LABEL['plan'], FRESH_HOURS['plan'], now)),
        'actions': _freshness(actions_as_of, SOURCE_LABEL['actions'], FRESH_HOURS['actions'], now)
        if actions_as_of else dict(_freshness('', SOURCE_LABEL['actions'], FRESH_HOURS['actions'], now)),
    }

    health = _health_payload(snap, summary)
    stats = (snap or {}).get('stats') or {}
    project = {
        'key': key,
        'name': (snap or {}).get('project_name') or (summary or {}).get('name') or choice.get('name') or key,
        'health': health,
        'snapshot_at': snapshot_as_of,
        'has_snapshot': bool(snap),
        'stats': {
            'total': stats.get('total') or (summary or {}).get('total') or 0,
            'unresolved': stats.get('unresolved') or (summary or {}).get('unresolved') or 0,
            'bc_unresolved': stats.get('bc_unresolved') or (summary or {}).get('bc_unresolved') or 0,
            'fail_modules': stats.get('fail') or (summary or {}).get('fail_modules') or 0,
            'pass_modules': stats.get('pass') or (summary or {}).get('pass_modules') or 0,
            'modules': stats.get('modules') or (summary or {}).get('modules') or 0,
            'resolve_rate': (summary or {}).get('resolve_rate'),
            'pass_rate': (summary or {}).get('pass_rate'),
        } if snap or summary else None,
    }

    trend = {'direction': 'unknown', 'label': '样本不足', 'points': 0}
    if summary:
        try:
            trend = mm_insights.compute_trends([summary]).get(key, trend)
        except Exception:
            pass

    actions = {
        'open': ledger.get('open') or 0,
        'overdue': ledger.get('overdue') or 0,
        'cleared': ledger.get('cleared') or 0,
        'next': _next_actions(rows),
        'as_of': actions_as_of,
        'href': '/project-assistant?project=%s' % key,
    }

    return {
        'project': project,
        'trend': trend,
        'risks': _top_risks(snap),
        'plan': _plan_payload(plan, choice, key),
        'actions': actions,
        'evidence': {
            'snapshot_at': snapshot_as_of,
            'plan_at': plan_as_of,
            'actions_at': actions_as_of,
            'links': [
                {'label': '项目助手', 'href': '/project-assistant?project=%s' % key},
                {'label': '计划生成器', 'href': '/plan-generator?project=%s' % key},
            ],
        },
        'freshness': freshness,
        'freshness_stale': sum(1 for f in freshness.values() if f.get('state') == 'stale'),
        'projects': choices,
    }
