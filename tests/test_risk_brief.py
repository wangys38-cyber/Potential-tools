# -*- coding: utf-8 -*-
"""风险决策卡（四问）的口径测试。

约束：全部用内存假数据 + monkeypatch，不依赖 data/project_cache 里的真实快照，
也不触网。改阈值/改字段时应先看这里的断言。
"""
import datetime

from services import risk_brief as rb

TODAY = datetime.date(2026, 12, 15)


def _snap(**over):
    snap = {
        'project_key': 'EKTEST',
        'project_name': 'Test Watch',
        'generated_at': '2026-12-15 12:00:00',
        'built_ts': '2026-12-15 12:00:00',
        'total': 100,
        'stats': {'total': 100, 'unresolved': 20, 'bc_unresolved': 6},
        'health': {'score': 55, 'label': '风险',
                   'detail': {'total': 100, 'unresolved': 20, 'bc': 6,
                              'fail': 3, 'pass': 7, 'blocker_count': 3}},
        'summary': {'total_issues': 100, 'total_unresolved': 20,
                    'blocker_unresolved': 3, 'critical_total': 8, 'critical_resolved': 4},
        'daily_stats': [
            {'date': '2026-12-09', 'new_count': 2, 'resolved_count': 1},
            {'date': '2026-12-10', 'new_count': 3, 'resolved_count': 1},
            {'date': '2026-12-11', 'new_count': 1, 'resolved_count': 2},
        ],
        'modules': [
            {'module': 'FW_BT', 'fail': True, 'total': 300, 'bc': 4},
            {'module': 'App', 'fail': False, 'total': 200, 'bc': 1},
        ],
        'unresolved_bc': [
            {'id': 'EKTEST-1', 'module': 'FW_BT', 'sev': 'blocker', 'sev_raw': 'Blocker',
             'developer': 'alice_tmp@example.com', 'created': '2026-11-01 10:00:00'},
            {'id': 'EKTEST-2', 'module': 'FW_BT', 'sev': 'blocker', 'sev_raw': 'Blocker',
             'developer': 'alice_tmp@example.com', 'created': '2026-12-10 10:00:00'},
            {'id': 'EKTEST-3', 'module': 'App', 'sev': 'critical', 'sev_raw': 'Critical',
             'developer': 'bob@example.com', 'created': '2026-12-12 10:00:00'},
        ],
    }
    snap.update(over)
    return snap


def _patch(monkeypatch, snap, forecast=None, deps=None, commit=None):
    monkeypatch.setattr(rb, '_load_snapshot', lambda key: snap)
    monkeypatch.setattr(rb, '_lag_hours', lambda s: 3.0)
    monkeypatch.setattr(rb, '_delivery', lambda facts, key, today: forecast or {
        'impact': 'at_risk', 'verdict': 'slip', 'gate': 'CP1', 'days_left': 5,
        'text': '按近 7 天速度，CP1 当天预计还剩 2 条', 'ratio': 1.4, 'predicted': 2.0})
    monkeypatch.setattr(rb, '_deps', lambda key, today: deps)
    monkeypatch.setattr(rb, '_commitment', lambda key, today: commit)


def test_empty_snapshot_degrades(monkeypatch):
    monkeypatch.setattr(rb, '_load_snapshot', lambda key: {})
    card = rb.build('EKTEST', today=TODAY)
    assert card['data_ok'] is False
    assert card['verdict'] == 'Gray'
    assert card['q1']['risks'] == []


def test_four_questions_filled(monkeypatch):
    _patch(monkeypatch, _snap())
    card = rb.build('EKTEST', today=TODAY)
    assert card['data_ok'] is True
    assert card['key'] == 'EKTEST'
    # Q1：Blocker 存量风险必须出现
    titles = [r['title'] for r in card['q1']['risks']]
    assert any('Blocker' in t for t in titles)
    # Q2：为什么 —— 至少给出存量与最老天数
    labels = [f['label'] for f in card['q2']['facts']]
    assert '未关闭 Blocker' in labels
    assert '最老 Blocker 挂了' in labels
    assert card['q2']['summary']
    # Q3：谁处理 —— 按 blocker 数排序，alice 在前
    assert card['q3']['owners'], '应该有 owner 聚合'
    assert card['q3']['owners'][0]['owner'] == 'alice_tmp'
    assert card['q3']['owners'][0]['blocker'] == 2
    # Q4：是否影响交付
    assert card['q4']['impact'] == 'at_risk'
    assert card['q4']['gate'] == 'CP1'


def test_owner_without_developer_is_unassigned(monkeypatch):
    snap = _snap(unresolved_bc=[
        {'id': 'EKTEST-9', 'module': 'App', 'sev': 'critical', 'sev_raw': 'Critical',
         'developer': '', 'created': '2026-12-14 10:00:00'},
    ])
    _patch(monkeypatch, snap)
    card = rb.build('EKTEST', today=TODAY)
    assert card['q3']['owners'][0]['owner'] == '未指派'


def test_render_lines_contains_four_questions(monkeypatch):
    _patch(monkeypatch, _snap())
    text = '\n'.join(rb.render_lines(rb.build('EKTEST', today=TODAY)))
    assert rb.Q1 in text
    assert '为什么' in text
    assert '谁在处理' in text
    assert '是否影响交付' in text


def test_render_lines_empty_when_no_data(monkeypatch):
    monkeypatch.setattr(rb, '_load_snapshot', lambda key: {})
    assert rb.render_lines(rb.build('EKTEST', today=TODAY)) == []


def test_impact_mapping_unknown_without_gate(monkeypatch):
    _patch(monkeypatch, _snap(), forecast={
        'impact': 'unknown', 'verdict': 'no_data', 'gate': None,
        'days_left': None, 'text': '没有未完成的里程碑，无法外推'})
    card = rb.build('EKTEST', today=TODAY)
    assert card['q4']['impact'] == 'unknown'
    assert '无法外推' in card['q4']['summary']