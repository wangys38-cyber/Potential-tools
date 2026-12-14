# -*- coding: utf-8 -*-
"""组合视图派生字段：排序、撞车识别、组合周报结构。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from services import portfolio as pf  # noqa: E402


def _p(key, name, score=72, age=2, gate=None, commitment=None):
    return {
        'key': key, 'name': name, 'health_score': score, 'age_hours': age,
        'unresolved': 10, 'total': 100, 'bc_unresolved': 3,
        'next_gate': gate, 'checklist': None, 'commitment': commitment,
    }


def test_build_sorts_red_first_and_stale_last():
    rows = pf.build([
        _p('A', 'Arceau', 85),
        _p('B', 'Santos', 55),
        _p('C', 'Atlas', 70, age=100),
    ])
    assert [r['key'] for r in rows] == ['B', 'A', 'C']
    assert rows[-1]['severity'] == 'stale'
    assert rows[-1]['stale'] is True


def test_two_gates_in_same_week_is_a_collision():
    rows = pf.build([
        _p('A', 'Arceau', gate={'name': 'MR0', 'date': '2026-12-17', 'days_left': 3}),
        _p('B', 'Santos', gate={'name': 'CP1', 'date': '2026-12-19', 'days_left': 5}),
    ])
    col = pf.collisions(rows)
    assert [c['type'] for c in col] == ['gate_week']
    assert set(col[0]['projects']) == {'A', 'B'}
    assert 'MR0' in col[0]['detail'] and 'CP1' in col[0]['detail']


def test_gates_in_different_weeks_are_not_collision():
    rows = pf.build([
        _p('A', 'Arceau', gate={'name': 'MR0', 'date': '2026-12-17', 'days_left': 3}),
        _p('B', 'Santos', gate={'name': 'CP1', 'date': '2027-01-08', 'days_left': 25}),
    ])
    assert pf.collisions(rows) == []


def test_same_owner_overdue_across_projects():
    c1 = {'open': 3, 'overdue': 2, 'escalations': 2,
          'items': [{'owner': 'Wang', 'title': 'CP0 收口', 'days_overdue': 4}]}
    c2 = {'open': 2, 'overdue': 1, 'escalations': 1,
          'items': [{'owner': 'Wang', 'title': 'EBL 同步', 'days_overdue': 2}]}
    rows = pf.build([_p('A', 'Arceau', commitment=c1),
                     _p('B', 'Santos', commitment=c2)])
    col = pf.collisions(rows)
    assert [c['type'] for c in col] == ['owner_overdue']
    assert 'Wang' in col[0]['title']


def test_single_owner_single_project_is_not_collision():
    c1 = {'open': 2, 'overdue': 1, 'escalations': 1,
          'items': [{'owner': 'Wang', 'title': 'CP0 收口', 'days_overdue': 4}]}
    rows = pf.build([_p('A', 'Arceau', commitment=c1)])
    assert pf.collisions(rows) == []


def test_weekly_markdown_has_project_blocks_and_collisions():
    md = pf.weekly_markdown([
        _p('A', 'Arceau', 55, gate={'name': 'MR0', 'date': '2026-12-17', 'days_left': 3},
           commitment={'open': 3, 'overdue': 2, 'escalations': 2, 'worst_overdue_days': 4,
                       'items': []}),
        _p('B', 'Santos', 82, gate={'name': 'CP1', 'date': '2026-12-19', 'days_left': 5}),
    ], as_of='2026-12-14')
    assert md.startswith('# 组合周报 · 2026-12-14')
    assert '## Arceau（A）· 红' in md
    assert '**判断：**' in md
    assert '## 跨项目提示' in md
    assert 'gate_week' not in md  # 输出的是人话，不是内部类型名


def test_empty_projects_is_safe():
    md = pf.weekly_markdown([])
    assert '本地没有已同步的项目快照' in md
    assert pf.collisions([]) == []