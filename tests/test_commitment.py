# -*- coding: utf-8 -*-
"""承诺闭环：兑现率口径、逾期升级、空库降级。"""
import os
import sys

import pytest
from sqlalchemy import create_engine

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from db import report_actions as ra  # noqa: E402
from services import commitment as cm  # noqa: E402

PROJECT = 'EKCOMMIT'


@pytest.fixture()
def env(monkeypatch, tmp_path):
    engine = create_engine('sqlite:///%s' % (tmp_path / 'commit.db'))
    monkeypatch.setattr(ra, 'engine', engine)
    monkeypatch.setattr(cm, 'engine', engine)
    ra._ensure_tables()
    return engine


def _action(key, due='', title='', owner='Wang'):
    return {'key': key, 'prio': 'P1', 'act': title or key, 'owner': owner,
            'due': due, 'ms': 'CF', 'outcome': 'done'}


def test_kept_rate_ignores_pending(env):
    ra.record_report_actions(PROJECT, [
        _action('issue:CR-1', '2026-11-03'),
        _action('issue:CR-2', '2026-11-30'),
    ], '2026-11-01')
    # CR-1 在大盘里消失 → 证据关闭；CR-2 还没到期
    ra.record_report_actions(PROJECT, [_action('issue:CR-2', '2026-11-30')],
                             '2026-11-05', open_issue_ids={'CR-2'})
    s = cm.summary(PROJECT, as_of='2026-11-06')
    assert s['promised'] == 2
    assert s['kept'] == 1
    assert s['pending'] == 1
    assert s['overdue'] == 0
    assert s['decided'] == 1
    assert s['kept_rate'] == 1.0, '未到期的不该进分母'


def test_overdue_escalates_after_two_days(env):
    ra.record_report_actions(PROJECT, [_action('issue:CR-9', '2026-11-01')], '2026-11-01')
    s = cm.summary(PROJECT, as_of='2026-11-06')
    assert s['overdue'] == 1
    assert s['kept_rate'] == 0.0
    assert s['escalation_count'] == 1
    esc = s['escalations'][0]
    assert esc['days_overdue'] == 5
    assert esc['reason'] == 'overdue'
    note = cm.render_note(s)
    assert '兑现率 0%' in note and '逾期 1 条' in note


def test_one_day_late_does_not_escalate(env):
    ra.record_report_actions(PROJECT, [_action('issue:CR-8', '2026-11-05')], '2026-11-01')
    s = cm.summary(PROJECT, as_of='2026-11-06')
    assert s['overdue'] == 1
    assert s['escalations'] == [], '当天到期先留在台账，不算失约'


def test_no_due_but_repeated_escalates(env):
    for day in ('2026-11-01', '2026-11-02', '2026-11-03', '2026-11-04', '2026-11-05'):
        ra.record_report_actions(PROJECT, [_action('module:BT')], day)
    s = cm.summary(PROJECT, as_of='2026-11-06')
    assert s['escalation_count'] == 1
    assert s['escalations'][0]['reason'] == 'no_due'


def test_empty_ledger_is_safe(env):
    s = cm.summary(PROJECT, as_of='2026-11-06')
    assert s['available'] is False
    assert s['kept_rate'] is None
    assert cm.render_note(s) == ''