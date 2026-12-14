# -*- coding: utf-8 -*-
"""外部依赖台账：越线判定、Gate 滑期、汇总口径。"""
import datetime
import os
import sys

import pytest
from sqlalchemy import create_engine

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from db import dependencies as db_dep  # noqa: E402
from services import dependencies as dep  # noqa: E402

PROJECT = 'EKDEPS'
TODAY = datetime.date(2026, 12, 14)


@pytest.fixture()
def env(monkeypatch, tmp_path):
    engine = create_engine('sqlite:///%s' % (tmp_path / 'deps.db'))
    monkeypatch.setattr(db_dep, 'engine', engine)
    db_dep._ensure_tables()
    return engine


def _add(name, promised='', needed_by='', gate='CP1', status='pending'):
    return db_dep.upsert(PROJECT, {'name': name, 'provider': 'Fidesmo',
                                   'promised': promised, 'needed_by': needed_by,
                                   'blocks_gate': gate, 'status': status})


def test_upsert_and_list(env):
    _add('Fidesmo SDK', '2026-12-05', '2026-12-12')
    rows = db_dep.list_items(PROJECT)
    assert len(rows) == 1
    assert rows[0]['name'] == 'Fidesmo SDK'
    assert rows[0]['blocks_gate'] == 'CP1'


def test_upsert_same_name_updates(env):
    _add('Fidesmo SDK', '2026-12-05', '2026-12-12')
    _add('Fidesmo SDK', '2026-12-09', '2026-12-15', status='delivered')
    rows = db_dep.list_items(PROJECT, include_closed=True)
    assert len(rows) == 1, "同名不新增"
    assert rows[0]['promised'] == '2026-12-09'
    assert rows[0]['status'] == 'delivered'


def test_breached_means_gate_already_slipping(env):
    _add('Cloud IDP 环境', '2026-12-05', '2026-12-12')
    s = dep.summary(PROJECT, today=TODAY)
    assert s['breached'] == 1
    item = s['items'][0]
    assert item['state'] == 'breached'
    assert item['breach_days'] == 2
    assert item['slip_days'] == 2, "过了最晚需要日 2 天，Gate 就滑 2 天"
    assert s['max_slip_days'] == 2


def test_late_but_within_buffer(env):
    # 承诺日已过 3 天，但最晚需要日是 12-20，缓冲还没吃完
    _add('TTIA 认证工具', '2026-12-11', '2026-12-20')
    s = dep.summary(PROJECT, today=TODAY)
    assert s['breached'] == 0
    assert s['late'] == 1
    item = s['items'][0]
    assert item['state'] == 'late'
    assert item['late_days'] == 3
    assert item['days_left'] == 6
    assert item['slip_days'] == 0


def test_due_soon_within_a_week(env):
    _add('eSE 测试应用', '2026-12-20', '2026-12-22')
    s = dep.summary(PROJECT, today=TODAY)
    assert s['due_soon'] == 1
    assert s['items'][0]['state'] == 'due_soon'


def test_delivered_is_not_counted_as_open(env):
    _add('Fidesmo SDK', '2026-12-01', '2026-12-10', status='delivered')
    s = dep.summary(PROJECT, today=TODAY)
    assert s['total'] == 0, "已交付的不算未交付"
    assert dep.render_lines(s) == []


def test_summary_text_names_the_worst(env):
    _add('Cloud IDP 环境', '2026-12-05', '2026-12-12', gate='CP1')
    _add('eSE 测试应用', '2026-12-20', '2026-12-22', gate='CP2')
    s = dep.summary(PROJECT, today=TODAY)
    assert '1 条已越线' in s['text']
    assert 'Cloud IDP 环境' in s['text']
    assert 'CP1 已滑 2 天' in s['text']


def test_render_lines_layout_and_rank(env):
    _add('正常项', '2026-12-25', '2026-12-28', gate='SQR3a')
    _add('Cloud IDP 环境', '2026-12-05', '2026-12-12', gate='CP1')
    lines = dep.render_lines(dep.summary(PROJECT, today=TODAY))
    text = '\n'.join(lines)
    assert text.startswith('**外部依赖：**')
    # 越线的排在正常项前面
    assert text.index('Cloud IDP 环境') < text.index('正常项')
    assert '压 CP1' in text


def test_delete_item(env):
    row = _add('Fidesmo SDK', '2026-12-05', '2026-12-12')
    assert db_dep.delete_item(row['id'], PROJECT) == 1
    assert db_dep.list_items(PROJECT) == []


def test_assess_without_dates_does_not_raise():
    r = dep.assess({'name': 'x', 'status': 'pending'}, today=TODAY)
    assert r['state'] == 'ok'
    assert r['slip_days'] == 0