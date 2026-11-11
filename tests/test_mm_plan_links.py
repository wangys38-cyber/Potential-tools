# -*- coding: utf-8 -*-
"""V10.10 计划显式关联与覆盖口径测试。"""
from datetime import date

from services.mm_insights import build_plan_dashboard


SUMMARIES = [
    {'key': 'EKA', 'name': 'Alpha'},
    {'key': 'EKB', 'name': 'Beta'},
    {'key': 'EKC', 'name': 'Gamma'},
    {'key': 'EKD', 'name': 'Delta'},
]


def _plan(pid, name, updated=1, project_key=None):
    plan = {'id': pid, 'projectName': name, 'updatedAt': updated, 'nodes': []}
    if project_key is not None:
        plan['meta'] = {'projectKey': project_key}
    return plan


def test_explicit_key_wins_over_project_name():
    plans = [
        _plan('p1', 'Alpha 软件计划', project_key='EKC'),
        _plan('p2', 'Alpha 软件计划', updated=2),
    ]
    insights, coverage = build_plan_dashboard(plans, SUMMARIES, today=date(2026, 11, 12))
    assert insights['EKC']['id'] == 'p1'
    assert insights['EKA']['id'] == 'p2'
    assert coverage['linked_count'] == 2
    assert coverage['invalid_links'] == []


def test_duplicate_explicit_key_keeps_newest_and_leaves_one_plan_unmatched():
    plans = [
        _plan('p1', 'Alpha 旧计划', updated=1, project_key='EKA'),
        _plan('p2', 'Alpha 新计划', updated=2, project_key='EKA'),
    ]
    _insights, coverage = build_plan_dashboard(plans, SUMMARIES, today=date(2026, 11, 12))
    assert coverage['linked_count'] == 1
    assert coverage['unlinked_plan_count'] == 1
    assert coverage['unlinked_plans'][0]['plan_id'] == 'p1'
    assert coverage['unlinked_project_count'] == 0


def test_invalid_explicit_key_does_not_fall_back_to_name():
    plans = [_plan('p1', 'Alpha 软件计划', project_key='EKNOWHERE')]
    insights, coverage = build_plan_dashboard(plans, SUMMARIES, today=date(2026, 11, 12))
    assert insights == {}
    assert coverage['linked_count'] == 0
    assert coverage['no_plan_count'] == 4
    assert coverage['invalid_links'][0]['project_key'] == 'EKNOWHERE'
    assert coverage['invalid_links'][0]['plan_id'] == 'p1'


def test_coverage_invariant_and_current_shape():
    plans = [
        _plan('p1', 'Alpha 软件计划'),
        _plan('p2', 'Beta 软件计划'),
        _plan('p3', 'Gamma 软件计划'),
    ]
    _insights, coverage = build_plan_dashboard(plans, SUMMARIES, today=date(2026, 11, 12))
    assert coverage['project_count'] == 4
    assert coverage['linked_count'] == 3
    assert coverage['unlinked_project_count'] == 0
    assert coverage['no_plan_count'] == 1
    assert coverage['unlinked_plan_count'] == 0
    assert (coverage['linked_count'] + coverage['unlinked_project_count'] +
            coverage['no_plan_count']) == coverage['project_count']
    assert coverage['no_plan_projects'] == ['Delta']


def test_unlinked_plan_when_no_project_matches_name():
    plans = [_plan('p1', 'Zeta 独立计划')]
    _insights, coverage = build_plan_dashboard(plans, SUMMARIES, today=date(2026, 11, 12))
    assert coverage['linked_count'] == 0
    assert coverage['no_plan_count'] == 4
    assert coverage['unlinked_project_count'] == 0
    assert coverage['unlinked_plan_count'] == 1
    assert coverage['unlinked_plans'][0]['plan_id'] == 'p1'


def test_unlinked_project_when_candidate_plan_loses_one_to_one():
    plans = [_plan('p1', 'Alpha 软件计划', updated=5)]
    summaries = [
        {'key': 'EKA', 'name': 'Alpha'},
        {'key': 'EKALPHA2', 'name': 'Alpha 2'},
    ]
    _insights, coverage = build_plan_dashboard(plans, summaries, today=date(2026, 11, 12))
    assert coverage['linked_count'] == 1
    assert coverage['unlinked_project_count'] == 1
    assert coverage['unlinked_projects'] == ['Alpha 2']
    assert coverage['no_plan_count'] == 0
