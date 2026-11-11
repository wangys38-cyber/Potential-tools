# -*- coding: utf-8 -*-
"""v10.9 行动台账：跨期状态、幂等、due 不漂移、证据关闭。"""
import os
import sys

import pytest
from sqlalchemy import create_engine, text

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from db import report_actions as ra


@pytest.fixture()
def ledger(monkeypatch, tmp_path):
    engine = create_engine('sqlite:///%s' % (tmp_path / 'ledger.db'))
    monkeypatch.setattr(ra, 'engine', engine)
    ra._ensure_tables()
    return ra


PROJECT = 'EKLEDGER'


def _action(key='issue:CR-1', due='2026-11-12', prio='P1', title='Close CR-1'):
    return {'key': key, 'prio': prio, 'act': title, 'owner': 'Wang', 'due': due,
            'ms': 'CF', 'outcome': 'done'}


def test_first_report_then_same_day_rerun_is_idempotent(ledger):
    stats = ledger.record_report_actions(PROJECT, [_action()], '2026-11-11')
    assert stats['available'] is False
    ledger.record_report_actions(PROJECT, [_action()], '2026-11-11')
    rows = ledger.list_actions(PROJECT)
    assert len(rows) == 1
    assert rows[0]['seen_count'] == 1
    assert rows[0]['first_seen'] == '2026-11-11'


def test_previous_report_counts_carried_and_new(ledger):
    ledger.record_report_actions(PROJECT, [
        _action('issue:CR-1', title='A'), _action('issue:CR-2', title='B')], '2026-11-10')
    stats = ledger.record_report_actions(PROJECT, [
        _action('issue:CR-1', title='A'), _action('module:M1', title='C')], '2026-11-11')
    assert stats['available'] is True
    assert stats['prior_count'] == 2
    assert stats['carried'] == 1
    assert stats['new'] == 1
    assert stats['not_re_raised'] == 1
    # CR-2 只是这期没进 top 清单，不代表关闭
    assert [r['status'] for r in ledger.list_actions(PROJECT) if r['action_key'] == 'issue:CR-2'] == ['open']


def test_due_is_fixed_at_first_seen_and_becomes_overdue(ledger):
    ledger.record_report_actions(PROJECT, [_action(due='2026-11-12')], '2026-11-11')
    ledger.record_report_actions(PROJECT, [_action(due='2026-11-20')], '2026-11-15')
    row = ledger.list_actions(PROJECT, as_of='2026-11-15')[0]
    assert row['due'] == '2026-11-12'
    assert row['overdue'] is True


def test_issue_closes_only_when_no_longer_unresolved(ledger):
    ledger.record_report_actions(PROJECT, [_action('issue:CR-1')], '2026-11-10')
    stats = ledger.record_report_actions(PROJECT, [], '2026-11-11',
                                         open_issue_ids={'CR-1'})
    assert stats['cleared'] == 0
    assert ledger.list_actions(PROJECT)[0]['status'] == 'open'

    stats = ledger.record_report_actions(PROJECT, [], '2026-11-12',
                                         open_issue_ids=set())
    assert stats['cleared'] == 1
    assert ledger.list_actions(PROJECT)[0]['status'] == 'cleared'


def test_module_and_functional_close_on_evidence(ledger):
    ledger.record_report_actions(PROJECT, [
        _action('module:M1', title='Module M1'), _action('functional_blockers', title='FW')],
        '2026-11-10')
    ledger.record_report_actions(PROJECT, [], '2026-11-11',
                                 pass_modules={'M1'}, functional_count=0)
    rows = {r['action_key']: r for r in ledger.list_actions(PROJECT)}
    assert rows['module:M1']['status'] == 'cleared'
    assert rows['functional_blockers']['status'] == 'cleared'


def test_keyless_cadence_action_is_not_recorded(ledger):
    stats = ledger.record_report_actions(
        PROJECT, [{'prio': 'P2', 'act': 'Keep cadence', 'owner': 'PM', 'due': '2026-11-21', 'ms': 'CF'}],
        '2026-11-11')
    assert stats['current_count'] == 0
    assert ledger.list_actions(PROJECT) == []


def test_daily_and_weekly_reports_render_continuity(monkeypatch):
    from services import pa_report
    md, err = pa_report.generate_daily_report('EKSANTOS')
    assert err is None
    assert 'Action Continuity:' in md
    assert '| Priority | Follow-up Action | Owner | Due Date | Gate | Status | First Seen |' in md

    wmd, werr = pa_report.generate_weekly_report('EKSANTOS')
    assert werr is None
    assert ('行动连续性：' in wmd or '首次报告，暂无上期行动基线' in wmd)
    assert '| 状态 | 首次提出 |' in wmd


def test_action_ledger_readonly_api():
    from app import app
    client = app.test_client()
    resp = client.get('/api/project/action-ledger?project_key=EKSANTOS')
    assert resp.status_code == 200
    payload = resp.get_json()
    assert payload['status'] == 'success'
    assert {'open', 'overdue', 'cleared', 'rows'} <= set(payload['data'])
