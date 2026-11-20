# -*- coding: utf-8 -*-
"""多项目值班台洞察的单元测试：趋势方向与计划达成口径。"""
from datetime import date

from services.mm_insights import (
    _normalize_name,
    _trend_from_points,
    build_plan_insights,
)


def _point(d, health, unresolved=0, bc=0, fail=0):
    return {'date': d, 'health': health, 'unresolved': unresolved, 'bc': bc, 'fail': fail}


def test_trend_up_uses_health_span_and_keeps_cr_note():
    points = [
        _point('2026-11-05', 16, 230),
        _point('2026-11-09', 15, 251),
        _point('2026-11-12', 20, 193),
    ]
    trend = _trend_from_points(points)
    assert trend['direction'] == 'up'
    assert trend['label'] == '向好'
    assert trend['delta_score'] == 4
    assert trend['delta_unresolved'] == -37
    assert trend['points'] == 3
    assert trend['outlook'] == '延续改善'


def test_trend_down_needs_two_point_health_drop():
    points = [_point('2026-11-05', 43, 417), _point('2026-11-11', 41, 353)]
    trend = _trend_from_points(points)
    assert trend['direction'] == 'down'
    assert trend['label'] == '向差'
    assert trend['delta_score'] == -2


def test_trend_flat_when_score_moves_less_than_two():
    points = [_point('2026-11-05', 31, 1866), _point('2026-11-11', 30, 1628)]
    trend = _trend_from_points(points)
    assert trend['direction'] == 'flat'
    assert trend['delta_unresolved'] == -238


def test_trend_single_point_is_unknown():
    trend = _trend_from_points([_point('2026-11-12', 45, 100)])
    assert trend['direction'] == 'unknown'
    assert trend['label'] == '样本不足'


def test_plan_names_match_one_to_one():
    summaries = [
        {'key': 'EKSANTOS', 'name': 'Santos'},
        {'key': 'EKPASHA', 'name': 'Pasha'},
        {'key': 'EKPASHALOC', 'name': 'Pasha Row'},
        {'key': 'EKARCEAULT', 'name': 'Arceau_lite'},
    ]
    plans = [
        {'id': 'p1', 'projectName': 'Santos 软件计划', 'updatedAt': 1, 'nodes': []},
        {'id': 'p2', 'projectName': 'Pasha MR3 软件计划', 'updatedAt': 2, 'nodes': []},
        {'id': 'p3', 'projectName': 'Arceau Lite 软件计划', 'updatedAt': 3, 'nodes': []},
    ]
    data = build_plan_insights(plans, summaries, today=date(2026, 11, 12))
    assert data['EKSANTOS']['id'] == 'p1'
    assert data['EKPASHA']['id'] == 'p2'
    assert data['EKARCEAULT']['id'] == 'p3'
    assert 'EKPASHALOC' not in data


def test_plan_name_normalization_removes_stage_and_suffix():
    assert _normalize_name('Pasha MR3 软件计划') == 'pasha'
    assert _normalize_name('Arceau Lite 软件计划') == 'arceau lite'


def _node(name, category, plan, cwv='', status='pending', done_date=''):
    return {
        'name': name, 'category': category, 'planDate': plan, 'cwvDate': cwv,
        'doneDate': done_date, 'status': status, 'isMilestone': True,
    }


def test_plan_summary_counts_on_time_late_and_overdue():
    plan = {
        'id': 'p1', 'projectName': 'Santos 软件计划', 'updatedAt': 1,
        'nodes': [
            _node('FC1', 'Device SW', '2026-09-14', '2026-09-14', 'done'),
            _node('FC2', 'Device SW', '2026-09-14', '2026-09-28', 'done', done_date='2026-09-30'),
            _node('CF', 'Device SW', '2026-10-25', '2026-10-25', 'pending'),
            _node('TR', 'Device HW', '2026-11-01', '', 'pending'),
            _node('UI lock', 'IOS APP', '2026-11-30', '', 'pending'),
        ],
    }
    summaries = [{'key': 'EKSANTOS', 'name': 'Santos'}]
    data = build_plan_insights([plan], summaries, today=date(2026, 11, 12))
    summary = data['EKSANTOS']

    assert [m['name'] for m in summary['modules']] == ['Device SW', 'IOS APP']
    assert summary['due'] == 3
    assert summary['on_time'] == 1
    assert summary['late'] == 1
    assert summary['overdue'] == 1
    assert summary['state'] == 'danger'
    assert summary['next']['name'] == 'UI lock'
    device_sw = summary['modules'][0]
    assert device_sw['rate'] == 33


def test_plan_without_categories_falls_back_to_overall():
    plan = {
        'id': 'p2', 'projectName': 'Pasha MR3 软件计划', 'updatedAt': 1,
        'nodes': [_node('MR0 start', '', '2026-11-04', '', 'in-progress')],
    }
    data = build_plan_insights([plan], [{'key': 'EKPASHA', 'name': 'Pasha'}], today=date(2026, 11, 12))
    summary = data['EKPASHA']
    assert summary['modules'][0]['name'] == '整体计划'
    assert summary['overdue'] == 1
