# -*- coding: utf-8 -*-
"""系统预警：规则求值、静默窗口、开关、日志留痕。"""
import datetime
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from services import alerts_rules as ar  # noqa: E402
from services import forecast  # noqa: E402
from services import pa_snapshot  # noqa: E402
from services import portfolio  # noqa: E402
from services import scheduler  # noqa: E402
from db import report_actions  # noqa: E402

NOW = datetime.datetime(2026, 12, 14, 9, 30)


@pytest.fixture()
def files(monkeypatch, tmp_path):
    monkeypatch.setattr(ar, 'STATE_FILE', str(tmp_path / 'state.json'))
    monkeypatch.setattr(ar, 'RULES_FILE', str(tmp_path / 'rules.json'))
    monkeypatch.setattr(ar, 'JSONL_FILE', str(tmp_path / 'alerts.jsonl'))
    return tmp_path


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    """默认把所有数据源置空，避免测试命中真实快照/台账。"""
    monkeypatch.setattr(pa_snapshot, 'list_snapshot_summaries', lambda: [])
    monkeypatch.setattr(ar, '_overview_rows', lambda: [])
    monkeypatch.setattr(forecast, 'series', lambda key, days=30, root=None: [])
    monkeypatch.setattr(portfolio, 'next_gate', lambda key, today=None: None)
    monkeypatch.setattr(report_actions, 'ledger_summary', lambda key: {'open': 0})


def _task(**kw):
    t = {'id': 'task_1', 'name': 'Arceau Lite 每日日报', 'type': 'daily_report',
         'project_key': 'EKARCEAULT', 'freq': 'daily', 'time': '07:00',
         'enabled': True, 'feishu_notify': True, 'feishu_webhook': 'https://x/hook',
         'feishu_secret': '', 'last_success_at': '2026-12-13 07:00:20',
         'created_at': '2026-12-01 10:00:00', 'consecutive_fail_count': 0,
         'last_run': '2026-12-13 07:00:20'}
    t.update(kw)
    return t


def _patch_tasks(monkeypatch, tasks):
    monkeypatch.setattr(scheduler, 'list_tasks', lambda: tasks)


def _patch_snaps(monkeypatch, rows):
    monkeypatch.setattr(pa_snapshot, 'list_snapshot_summaries', lambda: rows)
    monkeypatch.setattr(ar, '_overview_rows', lambda: rows)


def test_rules_default_all_enabled(files):
    s = ar.rule_settings()
    assert set(s) == set(ar.RULES)
    assert all(v['enabled'] for v in s.values())


def test_disabled_rule_is_skipped(files, monkeypatch):
    _patch_tasks(monkeypatch, [_task()])
    ar.set_rule_enabled('report_missed', False)
    hits = [a for a in ar.evaluate(NOW) if a['rule'] == 'report_missed']
    assert hits == []
    ar.set_rule_enabled('report_missed', True)
    assert [a['rule'] for a in ar.evaluate(NOW)]


def test_report_missed_flags_task_without_success_today(files, monkeypatch):
    _patch_tasks(monkeypatch, [_task()])
    alerts = ar.evaluate(NOW)
    hit = [a for a in alerts if a['rule'] == 'report_missed']
    assert len(hit) == 1
    assert '今天' in hit[0]['title']
    assert hit[0]['link'] == '/scheduler'


def test_report_missed_respects_grace_and_success(files, monkeypatch):
    # 08:30 还在 2 小时宽限内
    _patch_tasks(monkeypatch, [_task()])
    early = datetime.datetime(2026, 12, 14, 8, 30)
    assert not [a for a in ar.evaluate(early) if a['rule'] == 'report_missed']
    # 今天已经成功过
    _patch_tasks(monkeypatch, [_task(last_success_at='2026-12-14 07:01:00')])
    assert not [a for a in ar.evaluate(NOW) if a['rule'] == 'report_missed']


def test_report_missed_skips_tasks_created_today(files, monkeypatch):
    _patch_tasks(monkeypatch, [_task(created_at='2026-12-14 08:00:00')])
    assert not [a for a in ar.evaluate(NOW) if a['rule'] == 'report_missed']


def test_snapshot_stale(files, monkeypatch):
    _patch_tasks(monkeypatch, [])
    _patch_snaps(monkeypatch, [{'key': 'EKARCEAULT', 'name': 'Arceau',
                                'age_hours': 40, 'generated_at': '2026-12-12 17:00'}])
    alerts = [a for a in ar.evaluate(NOW) if a['rule'] == 'snapshot_stale']
    assert len(alerts) == 1
    assert '40' in alerts[0]['title']


def test_bc_spike_threshold(files, monkeypatch):
    _patch_tasks(monkeypatch, [])
    _patch_snaps(monkeypatch, [{'key': 'EKARCEAULT', 'name': 'Arceau', 'age_hours': 2}])

    def series_big(key, days=30, root=None):
        return [{'day': '2026-12-13', 'bc': 90, 'blocker': 9},
                {'day': '2026-12-14', 'bc': 94, 'blocker': 9}]

    def series_small(key, days=30, root=None):
        return [{'day': '2026-12-13', 'bc': 90, 'blocker': 9},
                {'day': '2026-12-14', 'bc': 92, 'blocker': 9}]

    monkeypatch.setattr(forecast, 'series', series_big)
    assert [a for a in ar.evaluate(NOW) if a['rule'] == 'bc_spike']
    monkeypatch.setattr(forecast, 'series', series_small)
    assert not [a for a in ar.evaluate(NOW) if a['rule'] == 'bc_spike']


def test_bc_spike_only_watches_configured_projects(files, monkeypatch):
    """BC 突增目前只盯 Arceau Lite，其它项目涨得再快也不喊。"""
    _patch_tasks(monkeypatch, [])
    _patch_snaps(monkeypatch, [{'key': 'EKSANTOS', 'name': 'Santos', 'age_hours': 2}])
    monkeypatch.setattr(forecast, 'series', lambda key, days=30, root=None: [
        {'day': '2026-12-13', 'bc': 90, 'blocker': 9},
        {'day': '2026-12-14', 'bc': 99, 'blocker': 9},
    ])
    assert not [a for a in ar.evaluate(NOW) if a['rule'] == 'bc_spike']


def test_gate_overdue_needs_open_actions(files, monkeypatch):
    _patch_tasks(monkeypatch, [])
    _patch_snaps(monkeypatch, [{'key': 'EKARCEAULT', 'name': 'Arceau', 'age_hours': 2}])
    monkeypatch.setattr(portfolio, 'next_gate',
                        lambda key, today=None: {'name': 'CP1', 'date': '2026-12-10',
                                                 'days_left': -4})
    monkeypatch.setattr(report_actions, 'ledger_summary', lambda key: {'open': 0})
    assert not [a for a in ar.evaluate(NOW) if a['rule'] == 'gate_overdue']
    monkeypatch.setattr(report_actions, 'ledger_summary', lambda key: {'open': 2})
    hits = [a for a in ar.evaluate(NOW) if a['rule'] == 'gate_overdue']
    assert len(hits) == 1
    assert '已过 4 天' in hits[0]['title']


def test_delivery_flapping(files, monkeypatch):
    _patch_tasks(monkeypatch, [_task(consecutive_fail_count=2)])
    assert [a for a in ar.evaluate(NOW) if a['rule'] == 'delivery_flapping']


def test_silence_window_six_hours(files, monkeypatch):
    _patch_tasks(monkeypatch, [_task()])
    monkeypatch.setattr(ar, '_target_channel', lambda key: (None, None))
    first = ar.scan_and_push(now=NOW)
    assert first['sent'] == 0
    assert first['skipped_no_webhook'] >= 1
    # 6 小时内再跑一次：全部静默
    second = ar.scan_and_push(now=NOW + datetime.timedelta(hours=2))
    assert second['sent'] == 0
    assert second['skipped_no_webhook'] == 0
    assert second['muted'] >= 1


def test_send_path_and_jsonl(files, monkeypatch):
    _patch_tasks(monkeypatch, [_task()])
    sent = []

    def fake_send(title, content, webhook_url=None, secret=None):
        sent.append({'title': title, 'content': content, 'webhook': webhook_url})
        return True

    monkeypatch.setattr(scheduler, '_send_feishu_notification', fake_send)
    res = ar.scan_and_push(now=NOW, base_url='http://127.0.0.1:5000')
    assert res['sent'] == 1
    assert sent and '任务页' not in sent[0]['title']
    assert 'http://127.0.0.1:5000/scheduler' in sent[0]['content']

    with open(ar.JSONL_FILE, 'r', encoding='utf-8') as f:
        rows = [json.loads(x) for x in f if x.strip()]
    assert len(rows) == 1
    assert rows[0]['state'] == 'sent'
    assert ar.recent_events(days=3650)[0]['rule'] == 'report_missed'


def test_failed_send_is_logged_not_swallowed(files, monkeypatch):
    _patch_tasks(monkeypatch, [_task()])

    def boom(*a, **kw):
        raise RuntimeError('webhook 500')

    monkeypatch.setattr(scheduler, '_send_feishu_notification', boom)
    res = ar.scan_and_push(now=NOW)
    assert res['failed'] == 1
    rows = ar.recent_events(days=3650)
    assert rows and rows[0]['state'] == 'failed'
    assert 'webhook 500' in rows[0]['error']


def test_rule_failure_does_not_break_others(files, monkeypatch):
    _patch_tasks(monkeypatch, [_task(consecutive_fail_count=2)])

    def broken(now):
        raise RuntimeError('boom')

    monkeypatch.setitem(ar.CHECKS, 'report_missed', broken)
    rules = [a['rule'] for a in ar.evaluate(NOW)]
    assert 'delivery_flapping' in rules