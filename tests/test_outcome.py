# -*- coding: utf-8 -*-
"""转型成效：周归位、提前量、闭环率、替代工时、签核计数。"""
import datetime
import os
import sys
import time

import pytest
from sqlalchemy import create_engine, text

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from db import gates as db_gates  # noqa: E402
from db import report_actions as db_actions  # noqa: E402
from services import outcome  # noqa: E402

PROJECT = 'EKOUT'
TODAY = datetime.date(2026, 12, 16)      # 周三，本周一 = 12-14


@pytest.fixture()
def env(monkeypatch, tmp_path):
    engine = create_engine('sqlite:///%s' % (tmp_path / 'outcome.db'))
    monkeypatch.setattr(db_actions, 'engine', engine)
    monkeypatch.setattr(db_gates, 'engine', engine)
    db_actions._ensure_tables()
    db_gates._ensure_tables()
    return engine


def _action(engine, action_key, first_seen, due='', status='open', closed_at=0.0):
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO report_action_ledger (project_key, action_key, first_seen, "
            " due, status, closed_at, created_at, updated_at) "
            "VALUES (:k, :a, :f, :d, :s, :c, 0, 0)"),
            {'k': PROJECT, 'a': action_key, 'f': first_seen, 'd': due,
             's': status, 'c': closed_at})


def _run(engine, report_date):
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT OR REPLACE INTO report_action_runs "
            "(project_key, report_date, action_key, created_at) "
            "VALUES (:k, :d, 'a1', 0)"), {'k': PROJECT, 'd': report_date})


def _signoff(engine, at):
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO project_gate_signoff (project_key, phase, item_key, status, "
            " signed_by, signed_at, evidence_text) "
            "VALUES (:k, 'CP1', 'cert_plan', 'met', 'x', :at, 'ok')"),
            {'k': PROJECT, 'at': at})


def _ts(day):
    return time.mktime(datetime.datetime(day.year, day.month, day.day).timetuple())


def test_empty_is_safe(env):
    d = outcome.weekly(PROJECT, weeks=4, today=TODAY)
    assert d['current']['new_actions'] == 0
    assert d['current']['closure_rate'] is None
    assert d['text']


def test_new_actions_and_lead_days(env):
    _action(env, 'a1', '2026-12-14', due='2026-12-20')   # 本周，提前 6 天
    _action(env, 'a2', '2026-12-15', due='2026-12-21')   # 本周，提前 6 天
    _action(env, 'a3', '2026-12-01', due='2026-12-05')   # 两周前（W49）
    d = outcome.weekly(PROJECT, weeks=4, today=TODAY)
    cur = d['current']
    assert cur['new_actions'] == 2
    assert cur['lead_days'] == 6.0
    weeks = [b['week'] for b in d['series']]
    assert d['series'][weeks.index('2026-W49')]['new_actions'] == 1


def test_closed_and_closure_rate(env):
    # 周初在册 2 条：一条本周关闭，一条仍开着
    _action(env, 'a1', '2026-12-01', due='2026-12-18', status='cleared',
            closed_at=_ts(datetime.date(2026, 12, 15)))
    _action(env, 'a2', '2026-12-02', due='2026-12-25')
    d = outcome.weekly(PROJECT, weeks=4, today=TODAY)
    cur = d['current']
    assert cur['closed'] == 1
    assert cur['open_at_start'] == 2
    assert cur['closure_rate'] == 0.5


def test_reports_become_hours(env):
    for day in ('2026-12-14', '2026-12-15', '2026-12-16'):
        _run(env, day)
    d = outcome.weekly(PROJECT, weeks=4, today=TODAY)
    assert d['current']['reports'] == 3
    assert d['current']['hours'] == round(3 * outcome.MINUTES_PER_DAILY / 60.0, 1)


def test_signoffs_counted(env):
    _signoff(env, _ts(datetime.date(2026, 12, 15)))
    _signoff(env, _ts(datetime.date(2026, 12, 1)))
    d = outcome.weekly(PROJECT, weeks=4, today=TODAY)
    assert d['current']['signoffs'] == 1


def test_delta_against_previous_week(env):
    _action(env, 'a1', '2026-12-08')
    _action(env, 'a2', '2026-12-09')
    _action(env, 'a3', '2026-12-14')
    d = outcome.weekly(PROJECT, weeks=4, today=TODAY)
    assert d['prev']['new_actions'] == 2
    assert d['delta']['new_actions'] == -1.0


def test_weeks_window_is_capped(env):
    d = outcome.weekly(PROJECT, weeks=100, today=TODAY)
    assert d['weeks'] == 26
    assert len(d['series']) == 26


def test_other_project_rows_excluded(env):
    with env.begin() as conn:
        conn.execute(text(
            "INSERT INTO report_action_ledger (project_key, action_key, first_seen, "
            " status, created_at, updated_at) VALUES ('OTHER', 'x', '2026-12-15', 'open', 0, 0)"))
    d = outcome.weekly(PROJECT, weeks=4, today=TODAY)
    assert d['current']['new_actions'] == 0