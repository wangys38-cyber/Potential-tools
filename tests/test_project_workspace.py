# -*- coding: utf-8 -*-
"""V11.0 项目工作台与 doneDate/basis 口径测试。"""
from datetime import date, datetime

from services.mm_insights import build_plan_dashboard
from services.project_workspace import _freshness, _next_actions, build_ai_context
from routes.plans import _clean_node


SUMMARIES = [{'key': 'EKA', 'name': 'Alpha'}]


def _plan(nodes):
    return {'id': 'p1', 'projectName': 'Alpha 软件计划', 'updatedAt': 1, 'nodes': nodes}


def _node(name, status='done', plan='2026-11-01', cwv='2026-11-05', done=None):
    node = {
        'name': name, 'category': 'Device SW', 'status': status,
        'planDate': plan, 'cwvDate': cwv,
    }
    if done:
        node['doneDate'] = done
    return node


def test_actual_done_date_decides_on_time_and_late():
    plan = _plan([
        _node('早于 CWV 完成', done='2026-11-03'),
        _node('晚于 CWV 完成', done='2026-11-07'),
    ])
    insights, _coverage = build_plan_dashboard([plan], SUMMARIES, today=date(2026, 11, 12))
    summary = insights['EKA']
    assert summary['on_time'] == 1
    assert summary['late'] == 1
    assert summary['actual_done'] == 2
    assert summary['basis'] == 'actual'


def test_done_without_actual_date_uses_plan_date():
    plan = _plan([
        _node('计划晚于 CWV', plan='2026-11-07', cwv='2026-11-05'),
        _node('计划等于 CWV', plan='2026-11-05', cwv='2026-11-05'),
    ])
    insights, _coverage = build_plan_dashboard([plan], SUMMARIES, today=date(2026, 11, 12))
    summary = insights['EKA']
    assert summary['late'] == 1
    assert summary['on_time'] == 1
    assert summary['actual_done'] == 0
    assert summary['basis'] == 'plan'


def test_mixed_actual_and_plan_basis():
    plan = _plan([
        _node('有实际完成日', done='2026-11-04'),
        _node('无实际完成日'),
    ])
    insights, _coverage = build_plan_dashboard([plan], SUMMARIES, today=date(2026, 11, 12))
    summary = insights['EKA']
    assert summary['basis'] == 'mixed'
    assert summary['actual_done'] == 1


def test_freshness_marks_missing_and_stale_explicitly():
    now = datetime(2026, 11, 12, 12, 0)
    missing = _freshness('', '计划生成器', 24, now)
    assert missing['state'] == 'missing'
    assert missing['age_hours'] is None

    stale = _freshness('2026-11-10 12:00', '计划生成器', 24, now)
    assert stale['state'] == 'stale'
    assert stale['age_hours'] == 48.0

    fresh = _freshness('2026-11-12 08:00', '计划生成器', 24, now)
    assert fresh['state'] == 'fresh'


def test_next_actions_prioritizes_overdue_then_priority_then_due():
    rows = [
        {'action_key': 'issue:1', 'title': '普通 P1', 'priority': 'p1', 'due': '2026-11-20', 'status': 'open'},
        {'action_key': 'issue:2', 'title': '逾期 P2', 'priority': 'p2', 'due': '2026-11-01', 'status': 'open', 'overdue': True},
        {'action_key': 'issue:3', 'title': '今天 P0', 'priority': 'p0', 'due': '2026-11-12', 'status': 'open'},
        {'action_key': 'issue:4', 'title': '已关闭', 'priority': 'p0', 'due': '2026-11-01', 'status': 'cleared'},
    ]
    next_rows = _next_actions(rows, limit=3)
    assert [r['title'] for r in next_rows] == ['逾期 P2', '今天 P0', '普通 P1']
    assert next_rows[0]['source'] == 'CR 2'


def test_plan_node_keeps_actual_done_date():
    node = {
        'name': '实际完成节点', 'category': 'Device SW', 'status': 'done',
        'planDate': '2026-11-01', 'cwvDate': '2026-11-05', 'doneDate': '2026/11/07',
    }
    cleaned = _clean_node(node, 1)
    assert cleaned['doneDate'] == '2026-11-07'
    assert cleaned['planDate'] == '2026-11-01'
    assert cleaned['cwvDate'] == '2026-11-05'


def test_ai_context_carries_evidence_and_read_only_rule():
    payload = {
        'project': {'key': 'EKA', 'name': 'Alpha', 'health': {'score': 41, 'label': '风险'}},
        'plan': {'state': 'missing'},
        'actions': {'open': 7, 'overdue': 2, 'cleared': 1, 'next': []},
        'freshness': {'snapshot': {'as_of': '2026-11-11 18:00', 'state': 'fresh'}},
        'risks': [],
    }
    text = build_ai_context(payload)
    assert 'EKA' in text
    assert '41' in text
    assert '还没有关联计划' in text
    assert 'open 7' in text
    assert '只读' in text
    assert 'Next 3' in text
    assert '不要新增行动' in text
