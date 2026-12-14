# -*- coding: utf-8 -*-
"""Gate 速率外推的口径测试：全部用临时目录里的假快照，不碰真实 data。"""
import datetime
import json
import os

from services import forecast


def _seed(root, key, pairs):
    """pairs: [(day, blocker, bc)] -> 写 root/KEY/day.json"""
    d = os.path.join(str(root), key)
    os.makedirs(d, exist_ok=True)
    for day, blocker, bc in pairs:
        with open(os.path.join(d, day + '.json'), 'w', encoding='utf-8') as f:
            json.dump({'project_key': key, 'generated_at': day + ' 08:00',
                       'stats': {'bc_unresolved': bc, 'total': bc + 10, 'unresolved': bc},
                       'unresolved_severity_counts': {'blocker': blocker,
                                                      'critical': max(bc - blocker, 0)}},
                      f)


def _gate(name, date_str, days_left):
    return {'name': name, 'date': date_str, 'days_left': days_left}


def _days(days):
    return [(d, None, 0) for d in days]


def test_series_reads_old_to_new(tmp_path):
    _seed(tmp_path, 'EKT', [('2026-12-10', 30, 120), ('2026-12-11', 28, 118),
                            ('2026-12-12', 26, 116)])
    pts = forecast.series('EKT', root=str(tmp_path))
    assert [p['day'] for p in pts] == ['2026-12-10', '2026-12-11', '2026-12-12']
    assert [p['blocker'] for p in pts] == [30, 28, 26]
    assert [p['bc'] for p in pts] == [120, 118, 116]


def test_fast_decline_clears_before_gate(tmp_path):
    _seed(tmp_path, 'EKT', [('2026-12-08', 22, 120), ('2026-12-09', 19, 110),
                            ('2026-12-10', 16, 100), ('2026-12-11', 13, 90),
                            ('2026-12-12', 10, 80), ('2026-12-13', 7, 70),
                            ('2026-12-14', 4, 60)])
    r = forecast.build('EKT', gate=_gate('CP1', '2026-12-17', 3),
                       today=datetime.date(2026, 12, 14), root=str(tmp_path))
    assert r['verdict'] == 'on_track'
    assert r['blocker']['slope'] < 0
    assert '能清零' in r['text']


def test_rising_blockers_is_impossible(tmp_path):
    _seed(tmp_path, 'EKT', [('2026-12-10', 4, 40), ('2026-12-11', 6, 44),
                            ('2026-12-12', 8, 48), ('2026-12-13', 10, 52),
                            ('2026-12-14', 12, 56)])
    r = forecast.build('EKT', gate=_gate('CP1', '2026-12-24', 10),
                       today=datetime.date(2026, 12, 14), root=str(tmp_path))
    assert r['verdict'] == 'impossible'
    assert r['blocker']['slope'] > 0
    assert '止血' in r['text']


def test_slow_close_shows_required_rate(tmp_path):
    # 每天只减 1 条，剩 9 条、只剩 3 天 -> 要 3 条/天，提速 3 倍
    _seed(tmp_path, 'EKT', [('2026-12-08', 15, 90), ('2026-12-09', 14, 88),
                            ('2026-12-10', 13, 86), ('2026-12-11', 12, 84),
                            ('2026-12-12', 11, 82), ('2026-12-13', 10, 80),
                            ('2026-12-14', 9, 78)])
    r = forecast.build('EKT', gate=_gate('CP1', '2026-12-17', 3),
                       today=datetime.date(2026, 12, 14), root=str(tmp_path))
    assert r['verdict'] == 'slip'
    b = r['blocker']
    assert b['required_per_day'] == 3.0
    assert b['current_per_day'] == 1.0
    assert b['ratio'] == 3.0
    assert '需提速 3.0 倍' in r['text']


def test_decline_too_slow_is_slip(tmp_path):
    # 每天减 1 条，剩 8 条、还剩 5 天 -> 预测余 3 条，清不完
    _seed(tmp_path, 'EKT', [('2026-12-08', 14, 90), ('2026-12-09', 13, 88),
                            ('2026-12-10', 12, 86), ('2026-12-11', 11, 84),
                            ('2026-12-12', 10, 82), ('2026-12-13', 9, 80),
                            ('2026-12-14', 8, 78)])
    r = forecast.build('EKT', gate=_gate('CP1', '2026-12-19', 5),
                       today=datetime.date(2026, 12, 14), root=str(tmp_path))
    assert r['verdict'] == 'slip'
    assert r['blocker']['predicted'] == 3.0
    assert '当天预计还剩 3 条' in r['text']


def test_overdue_gate_says_overdue(tmp_path):
    _seed(tmp_path, 'EKT', [('2026-12-10', 9, 90), ('2026-12-12', 9, 92),
                            ('2026-12-14', 9, 92)])
    r = forecast.build('EKT', gate=_gate('Launch', '2026-12-10', -4),
                       today=datetime.date(2026, 12, 14), root=str(tmp_path))
    assert r['verdict'] == 'overdue'
    assert '已逾期 4 天' in r['text']
    assert '9 个 Blocker' in r['text']


def test_no_gate_gives_no_data(tmp_path):
    _seed(tmp_path, 'EKT', [('2026-12-12', 3, 10), ('2026-12-13', 2, 9),
                            ('2026-12-14', 1, 8)])
    r = forecast.build('EKT', gate=False, today=datetime.date(2026, 12, 14), root=str(tmp_path))
    assert r['verdict'] == 'no_data'
    assert r['gate'] is None


def test_too_few_points_no_forecast(tmp_path):
    _seed(tmp_path, 'EKT', [('2026-12-13', 20, 60), ('2026-12-14', 18, 58)])
    r = forecast.build('EKT', gate=_gate('CP1', '2026-12-19', 5),
                       today=datetime.date(2026, 12, 14), root=str(tmp_path))
    assert r['verdict'] == 'no_data'
    assert '样本不足' in r['text']


def test_zero_blocker_is_clear_but_flags_bc(tmp_path):
    _seed(tmp_path, 'EKT', [('2026-12-11', 0, 60), ('2026-12-12', 0, 62),
                            ('2026-12-13', 0, 64), ('2026-12-14', 0, 66)])
    r = forecast.build('EKT', gate=_gate('CP1', '2026-12-19', 5),
                       today=datetime.date(2026, 12, 14), root=str(tmp_path))
    assert r['verdict'] == 'clear'
    assert 'Blocker 已清零' in r['text']
    assert '缺陷收敛没跟上' in r['text']


def test_render_line_skips_without_gate():
    assert forecast.render_line(None) == ''
    assert forecast.render_line({'gate': None, 'text': 'x'}) == ''
    line = forecast.render_line({'gate': {'name': 'CP1'}, 'verdict': 'slip', 'text': '缺口'})
    assert line.startswith('**CP1 速率外推**')
    assert '时间不够' in line