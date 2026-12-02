# -*- coding: utf-8 -*-
"""V12 P1-3：数据质量门。"""
from datetime import datetime

from services.data_quality import check_snapshot, insert_notice


def _snap(**overrides):
    base = {
        'project_key': 'EKSANTOS',
        'project_name': 'Santos',
        'generated_at': '2026-12-03 02:00',
        'total': 100,
        'stats': {'total': 100, 'unresolved': 30, 'bc_unresolved': 2,
                  'modules': 5, 'fail': 2, 'pass': 3},
        'modules': [
            {'module': 'M1', 'fail': True},
            {'module': 'M2', 'fail': True},
            {'module': 'M3', 'fail': False},
            {'module': 'M4', 'fail': False},
            {'module': 'M5', 'fail': False},
        ],
        'unresolved_bc': [
            {'id': 'BC-1', 'sev': 'Blocker'},
            {'id': 'BC-2', 'sev': 'Critical'},
        ],
    }
    base.update(overrides)
    return base


def test_clean_snapshot_passes():
    result = check_snapshot(_snap(), now=datetime(2026, 12, 3, 3, 0))
    assert result['ok'] is True
    assert result['issues'] == []
    assert result['metrics']['age_hours'] == 1.0


def test_stale_snapshot_warns():
    result = check_snapshot(_snap(generated_at='2026-11-30 02:00'),
                            now=datetime(2026, 12, 3, 3, 0))
    assert result['ok'] is False
    assert any(i['code'] == 'freshness.stale' for i in result['issues'])


def test_total_mismatch_and_module_sum():
    snap = _snap(total=120)
    snap['stats']['fail'] = 1
    result = check_snapshot(snap, now=datetime(2026, 12, 3, 3, 0))
    codes = {i['code'] for i in result['issues']}
    assert 'total.mismatch' in codes
    assert 'modules.sum' in codes


def test_bc_declared_without_list_is_error():
    snap = _snap(unresolved_bc=[], stats={'total': 100, 'unresolved': 30,
                                          'bc_unresolved': 3, 'modules': 5,
                                          'fail': 2, 'pass': 3})
    result = check_snapshot(snap, now=datetime(2026, 12, 3, 3, 0))
    level = [i['level'] for i in result['issues'] if i['code'] == 'bc.mismatch']
    assert level and level[0] == 'error'


def test_field_missing_rate():
    snap = _snap(modules=[{'module': 'M1', 'fail': True},
                          {'module': '', 'fail': False},
                          {'module': '', 'fail': False}])
    snap['stats'].update({'modules': 3, 'fail': 1, 'pass': 2})
    result = check_snapshot(snap, now=datetime(2026, 12, 3, 3, 0))
    codes = {i['code'] for i in result['issues']}
    assert 'modules.fields' in codes


def test_insert_notice_after_title_without_changing_sections():
    md = '# 项目日报 - Santos\n\n## 一、核心指标\n\n| A | B |\n| --- | --- |\n| 1 | 2 |\n'
    quality = check_snapshot(_snap(generated_at='2026-11-01 00:00'),
                             now=datetime(2026, 12, 3, 3, 0))
    out = insert_notice(md, quality)
    assert out.splitlines()[0] == '# 项目日报 - Santos'
    assert '数据待核验' in out
    assert out.find('## 一、核心指标') > out.find('数据待核验')


def test_insert_notice_keeps_clean_report_untouched():
    md = '# 项目日报\n\n正文'
    assert insert_notice(md, {'ok': True, 'issues': []}) == md
