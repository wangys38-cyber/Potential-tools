# -*- coding: utf-8 -*-
"""多项目值班台的派生洞察：快照趋势与软件计划达成。

数据契约：
- 趋势只读 data/project_cache/history/<KEY>/*.json，加上当前 overview 摘要；
  不创建、不推算任何快照里没有的数字。
- 计划只读计划生成器落库的 plans 表；按期 = 已完成且 Plan 日期不晚于 CWV，
  逾期 = 计划日期已过但状态未完成。
"""
import glob
import json
import os
import re
from datetime import date, datetime

from services.health_score import health_score as compute_health_score
from services.pa_snapshot import CACHE_DIR

HISTORY_DIR = os.path.join(CACHE_DIR, 'history')
MAX_TREND_POINTS = 8
TREND_SPAN_DAYS = 9

_SOFTWARE_CATEGORY_RE = re.compile(
    r'(\bsw\b|software|firmware|\bfw\b|\bapp\b|ios|android|companion|\bfit\b)', re.I)
_YMD_RE = re.compile(r'(\d{4})-(\d{2})-(\d{2})')


def _load_json(path):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _date_from(value):
    m = _YMD_RE.search(str(value or ''))
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def _snapshot_point(snap, fallback_date=''):
    """把一个快照压成趋势点；健康分与摘要在同一口径上算。"""
    if not isinstance(snap, dict):
        return None
    stats = snap.get('stats') or {}
    score, _ = compute_health_score(snap)
    generated = _date_from(snap.get('generated_at')) or _date_from(fallback_date)
    if not generated:
        return None
    return {
        'date': generated.isoformat(),
        'health': int(round(score)),
        'unresolved': int(stats.get('unresolved') or 0),
        'bc': int(stats.get('bc_unresolved') or 0),
        'fail': int(stats.get('fail') or 0),
    }


def _history_points(key, current, today):
    """读取最近 9 天的历史快照，并用当前摘要覆盖同一天。"""
    points = {}
    pattern = os.path.join(HISTORY_DIR, key, '*.json')
    for path in sorted(glob.glob(pattern)):
        filename_date = os.path.basename(path)[:10]
        d = _date_from(filename_date)
        if not d or (today - d).days > TREND_SPAN_DAYS:
            continue
        point = _snapshot_point(_load_json(path), filename_date)
        if point:
            points[point['date']] = point

    if current:
        d = _date_from(current.get('generated_at')) or today
        points[d.isoformat()] = {
            'date': d.isoformat(),
            'health': int(round(float(current.get('health_score') or 0))),
            'unresolved': int(current.get('unresolved') or 0),
            'bc': int(current.get('bc_unresolved') or 0),
            'fail': int(current.get('fail_modules') or 0),
        }

    ordered = sorted(points.values(), key=lambda p: p['date'])
    return ordered[-MAX_TREND_POINTS:]


def _trend_from_points(points):
    if len(points) < 2:
        return {
            'direction': 'unknown',
            'label': '样本不足',
            'delta_score': None,
            'delta_unresolved': None,
            'points': len(points),
            'first': points[0]['date'] if points else '',
            'last': points[-1]['date'] if points else '',
            'outlook': '等待更多快照',
        }
    first, last = points[0], points[-1]
    delta_score = last['health'] - first['health']
    delta_unresolved = last['unresolved'] - first['unresolved']
    if delta_score >= 2:
        direction, label = 'up', '向好'
    elif delta_score <= -2:
        direction, label = 'down', '向差'
    else:
        direction, label = 'flat', '持平'

    recent = last['health'] - points[-2]['health']
    if direction == 'up':
        outlook = '延续改善' if recent >= 0 else '改善放缓'
    elif direction == 'down':
        outlook = '仍在走弱' if recent <= 0 else '出现回升'
    else:
        outlook = '基线持平' if abs(recent) < 2 else '小幅波动'

    return {
        'direction': direction,
        'label': label,
        'delta_score': delta_score,
        'delta_unresolved': delta_unresolved,
        'points': len(points),
        'first': first['date'],
        'last': last['date'],
        'first_health': first['health'],
        'last_health': last['health'],
        'first_unresolved': first['unresolved'],
        'last_unresolved': last['unresolved'],
        'outlook': outlook,
    }


def compute_trends(summaries, today=None):
    """按项目 Key 返回趋势预判；数据不足时明确返回 unknown。"""
    today = today or date.today()
    out = {}
    for item in summaries or []:
        key = item.get('key')
        if not key:
            continue
        out[key] = _trend_from_points(_history_points(key, item, today))
    return out


def _normalize_name(value):
    s = str(value or '').lower()
    s = re.sub(r'软件计划|软件排期|项目计划|计划|排期', ' ', s)
    s = re.sub(r'\bmr\s*\d+\b', ' ', s)
    s = re.sub(r'[^a-z0-9\u4e00-\u9fa5]+', ' ', s)
    return re.sub(r'\s+', ' ', s).strip()


def _numeric(value):
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _plan_project_key(plan):
    """计划显式绑定的项目 Key；空值表示仍按计划名匹配。"""
    meta = plan.get('meta') if isinstance(plan, dict) else None
    if not isinstance(meta, dict):
        return ''
    return str(meta.get('projectKey') or '').strip()


def _match_plans(plans, summaries):
    """计划 ↔ 项目匹配。

    优先级：显式 meta.projectKey > 计划名归一化匹配；仍然一一分配，
    一个计划最多主关联一个项目，一个项目也只取一份计划。
    返回 (matched, diagnostics)，diagnostics 只用于覆盖口径，不进入计划摘要。
    """
    projects = [p for p in (summaries or []) if p.get('key')]
    by_key = {str(p.get('key')).strip().upper(): p for p in projects}
    candidates = []
    project_candidates = set()
    plan_ids = set()
    invalid_links = []

    for plan in plans or []:
        pid = plan.get('id')
        if pid:
            plan_ids.add(pid)
        explicit_key = _plan_project_key(plan).upper()
        if explicit_key:
            project = by_key.get(explicit_key)
            if not project:
                invalid_links.append({
                    'plan_id': pid or '',
                    'plan_name': plan.get('projectName') or '',
                    'project_key': explicit_key,
                })
                continue
            project_candidates.add(project.get('key'))
            candidates.append((1000, _numeric(plan.get('updatedAt')), plan, project))
            continue

        base = _normalize_name(plan.get('projectName'))
        if not base:
            continue
        for project in projects:
            pname = _normalize_name(project.get('name'))
            if not pname:
                continue
            if pname == base:
                score = 100
            elif pname.startswith(base + ' ') or base.startswith(pname + ' '):
                score = 75
            elif base in pname or pname in base:
                score = 45
            else:
                continue
            project_candidates.add(project.get('key'))
            candidates.append((score, _numeric(plan.get('updatedAt')), plan, project))

    candidates.sort(key=lambda c: (c[0], c[1]), reverse=True)
    used_plans, used_projects, matched = set(), set(), {}
    for score, _updated, plan, project in candidates:
        pid, key = plan.get('id'), project.get('key')
        if pid in used_plans or key in used_projects:
            continue
        used_plans.add(pid)
        used_projects.add(key)
        matched[key] = plan

    linked_keys = set(matched)
    unlinked_projects = project_candidates - linked_keys
    no_plan_projects = {p.get('key') for p in projects} - linked_keys - unlinked_projects
    invalid_plan_ids = {item['plan_id'] for item in invalid_links if item.get('plan_id')}
    unlinked_plans = [
        {'plan_id': plan.get('id') or '', 'plan_name': plan.get('projectName') or ''}
        for plan in (plans or [])
        if plan.get('id') and plan.get('id') not in used_plans
        and plan.get('id') not in invalid_plan_ids
    ]

    diagnostics = {
        'matched': matched,
        'project_count': len(projects),
        'linked_count': len(linked_keys),
        'unlinked_project_count': len(unlinked_projects),
        'no_plan_count': len(no_plan_projects),
        'unlinked_plan_count': len(unlinked_plans),
        'unlinked_projects': sorted(
            [by_key[str(key).upper()].get('name') or key for key in unlinked_projects if str(key).upper() in by_key]
        ),
        'no_plan_projects': sorted(
            [by_key[str(key).upper()].get('name') or key for key in no_plan_projects if str(key).upper() in by_key]
        ),
        'unlinked_plans': unlinked_plans,
        'invalid_links': invalid_links,
    }
    return matched, diagnostics


def build_plan_coverage(plans, summaries):
    """计划覆盖口径；与 build_plan_insights 共用同一套匹配结果。"""
    _matched, diagnostics = _match_plans(plans, summaries)
    project_count = diagnostics['project_count']
    linked_count = diagnostics['linked_count']
    return {
        'project_count': project_count,
        'linked_count': linked_count,
        'unlinked_project_count': diagnostics['unlinked_project_count'],
        'no_plan_count': diagnostics['no_plan_count'],
        'unlinked_plan_count': diagnostics['unlinked_plan_count'],
        'linked_rate': round(linked_count / project_count * 100) if project_count else 0,
        'unlinked_projects': diagnostics['unlinked_projects'],
        'no_plan_projects': diagnostics['no_plan_projects'],
        'unlinked_plans': diagnostics['unlinked_plans'],
        'invalid_links': diagnostics['invalid_links'],
    }


def build_plan_dashboard(plans, summaries, today=None):
    """一次匹配同时返回计划摘要与覆盖口径，避免路由层匹配两遍。"""
    today = today or date.today()
    matched, diagnostics = _match_plans(plans, summaries)
    insights = {key: _plan_summary(plan, today) for key, plan in matched.items()}
    project_count = diagnostics['project_count']
    linked_count = diagnostics['linked_count']
    coverage = {
        'project_count': project_count,
        'linked_count': linked_count,
        'unlinked_project_count': diagnostics['unlinked_project_count'],
        'no_plan_count': diagnostics['no_plan_count'],
        'unlinked_plan_count': diagnostics['unlinked_plan_count'],
        'linked_rate': round(linked_count / project_count * 100) if project_count else 0,
        'unlinked_projects': diagnostics['unlinked_projects'],
        'no_plan_projects': diagnostics['no_plan_projects'],
        'unlinked_plans': diagnostics['unlinked_plans'],
        'invalid_links': diagnostics['invalid_links'],
    }
    return insights, coverage



def _node_dates(node):
    plan = _date_from(node.get('planDate') or node.get('date'))
    cwv = _date_from(node.get('cwvDate'))
    return plan, cwv


def _category_summary(name, nodes, today):
    dated = [n for n in nodes if any(_node_dates(n))]
    on_time = late = overdue = upcoming = actual_done = 0
    basis_actual = basis_plan = 0
    next_node = None
    for node in dated:
        plan, cwv = _node_dates(node)
        if not plan and not cwv:
            continue
        due_date = plan or cwv
        status = str(node.get('status') or 'pending').lower()
        if status == 'done':
            done = _date_from(node.get('doneDate'))
            if done:
                actual_done += 1
                basis_actual += 1
                # 有实际完成日时，用实际完成日对 CWV；没有 CWV 才退回 Plan 日期。
                bench = cwv or plan
                if bench and done > bench:
                    late += 1
                else:
                    on_time += 1
            else:
                basis_plan += 1
                if plan and cwv and plan > cwv:
                    late += 1
                else:
                    on_time += 1
        elif due_date and due_date < today:
            overdue += 1
        else:
            upcoming += 1
            candidate = {
                'name': node.get('name') or '',
                'date': due_date.isoformat() if due_date else '',
            }
            if not next_node or (candidate['date'] and candidate['date'] < next_node['date']):
                next_node = candidate

    due = on_time + late + overdue
    rate = round(on_time / due * 100) if due else None
    if overdue:
        state = 'danger'
    elif late:
        state = 'warning'
    elif due:
        state = 'good'
    else:
        state = 'idle'
    if basis_actual and basis_plan:
        basis = 'mixed'
    elif basis_actual:
        basis = 'actual'
    elif basis_plan:
        basis = 'plan'
    else:
        basis = 'none'
    return {
        'name': name,
        'due': due,
        'on_time': on_time,
        'late': late,
        'overdue': overdue,
        'upcoming': upcoming,
        'actual_done': actual_done,
        'basis': basis,
        'rate': rate,
        'state': state,
        'next': next_node,
    }


def _plan_summary(plan, today):
    nodes = plan.get('nodes') if isinstance(plan.get('nodes'), list) else []
    grouped = {}
    for node in nodes:
        cat = str(node.get('category') or '').strip()
        grouped.setdefault(cat, []).append(node)

    software_cats = [c for c in grouped if c and _SOFTWARE_CATEGORY_RE.search(c)]
    if software_cats:
        selected = [(c, grouped[c]) for c in software_cats]
    else:
        selected = [('整体计划', nodes)]

    modules = [_category_summary(name, items, today) for name, items in selected]
    due = sum(m['due'] for m in modules)
    on_time = sum(m['on_time'] for m in modules)
    late = sum(m['late'] for m in modules)
    overdue = sum(m['overdue'] for m in modules)
    actual_done = sum(m['actual_done'] for m in modules)
    next_nodes = [m['next'] for m in modules if m['next']]
    next_node = min(next_nodes, key=lambda n: n['date']) if next_nodes else None
    if overdue:
        state = 'danger'
    elif late:
        state = 'warning'
    elif due:
        state = 'good'
    else:
        state = 'idle'
    bases = {m['basis'] for m in modules if m['basis'] != 'none'}
    if 'mixed' in bases or ('actual' in bases and 'plan' in bases):
        basis = 'mixed'
    elif 'actual' in bases:
        basis = 'actual'
    elif 'plan' in bases:
        basis = 'plan'
    else:
        basis = 'none'
    return {
        'id': plan.get('id') or '',
        'name': plan.get('projectName') or '',
        'updated_at': plan.get('updatedAt') or 0,
        'modules': modules,
        'due': due,
        'on_time': on_time,
        'late': late,
        'overdue': overdue,
        'actual_done': actual_done,
        'basis': basis,
        'rate': round(on_time / due * 100) if due else None,
        'state': state,
        'next': next_node,
    }


def build_plan_insights(plans, summaries, today=None):
    """返回 {project_key: 计划达成摘要}，没有关联计划的项目不出现在结果里。"""
    today = today or date.today()
    matched, _diagnostics = _match_plans(plans, summaries)
    return {key: _plan_summary(plan, today) for key, plan in matched.items()}
