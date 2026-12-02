# -*- coding: utf-8 -*-
"""项目工作台聚合层回归：未知项目不落到 Santos，缺失数据不冒充新鲜。"""
import datetime
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from services.project_workspace import _as_of_text, _freshness, build_ai_context, build_workspace


def test_unknown_project_returns_none_instead_of_defaulting_to_santos():
    assert build_workspace('NOT_A_REAL_PROJECT') is None


def test_freshness_without_timestamp_is_missing():
    payload = _freshness('', '项目快照', 24)
    assert payload['state'] == 'missing'
    assert payload['age_hours'] is None


def test_freshness_marks_stale_after_window():
    now = datetime.datetime(2026, 11, 20, 12, 0)
    payload = _freshness('2026-11-18 12:00', '项目快照', 24, now=now)
    assert payload['state'] == 'stale'
    assert payload['age_hours'] == 48


def test_epoch_and_iso_timestamps_normalize_to_minute():
    assert _as_of_text('2026-11-20T10:31:00') == '2026-11-20 10:31'
    assert _as_of_text(1763600000).startswith('2025-')


def test_ai_context_marks_missing_plan_and_is_read_only():
    context = build_ai_context({
        'project': {'key': 'EKHARMONY', 'name': 'Harmony', 'health': {'score': 82, 'label': 'Green'}},
        'plan': {'state': 'missing'},
        'actions': {'open': 3, 'overdue': 1, 'cleared': 0, 'next': []},
        'freshness': {},
    })
    assert '这个项目还没有关联计划' in context
    assert '只读' in context
