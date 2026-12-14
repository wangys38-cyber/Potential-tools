# -*- coding: utf-8 -*-
"""OneDrive 工作目录扫描与导入队列的基础行为。"""
import os

import services.kb_workspace as kbw


def test_doc_id_is_stable_and_path_based():
    path = r'C:\Users\demo\OneDrive - Contoso\A\B.xlsx'
    assert kbw.doc_id_for(path) == kbw.doc_id_for(path)
    assert kbw.doc_id_for(path).startswith('doc_')
    assert kbw.doc_id_for(path) != kbw.doc_id_for(path.replace('B.xlsx', 'C.xlsx'))


def test_skip_rules():
    assert kbw._skip_dir('Potential-tools-KB')
    assert kbw._skip_dir('.git')
    assert not kbw._skip_dir('98_AIW_IOT_Kownledge_Base')
    assert kbw._skip_file('~$Santos.xlsx')
    assert not kbw._skip_file('Santos.xlsx')


def test_summary_counts_supported_only():
    rows = [
        {'supported': True, 'indexed': True, 'folder': '工作目录', 'sub_folder': 'A', 'size': 10},
        {'supported': True, 'indexed': False, 'folder': '工作目录', 'sub_folder': 'A', 'size': 20},
        {'supported': False, 'indexed': False, 'folder': '工作目录', 'sub_folder': 'A', 'size': 30},
    ]
    data = kbw.summary(rows)
    assert data['total_files'] == 3
    assert data['supported'] == 2
    assert data['indexed'] == 1
    assert data['missing'] == 1
    assert data['folders'][0]['folder'] == '工作目录 / A'


def test_source_dir_can_be_set_and_validated(tmp_path, monkeypatch):
    monkeypatch.setenv('DB_DIR', str(tmp_path))
    assert kbw.set_source_dir(str(tmp_path))['status'] == 'success'
    cfg = kbw.get_source_config()
    assert cfg['custom'] and cfg['exists']
    assert cfg['effective'] == os.path.abspath(str(tmp_path))
    bad = kbw.set_source_dir(str(tmp_path / 'nope'))
    assert bad['status'] == 'error'


def test_version_key_groups_weekly_versions():
    same = [
        'Santos_26_SWPD_Executive_Summary_W35_20250907.docx',
        'Santos_26_SWPD_Executive_Summary_W41_20251117.docx',
        'Santos_26_SWPD_Executive_Summary_W35_20250907 (1).docx',
    ]
    assert len({kbw.version_key(n) for n in same}) == 1
    assert kbw.version_key('Santos_26_SWPD_Workbook_W32.pptx') == \
        kbw.version_key('Santos_26_SWPD_Workbook_W35.pptx')
    # 不同工况的测试报告不能被并成一份
    assert kbw.version_key('DOU 25HZ V1.101.11 报告-1015.xlsx') != \
        kbw.version_key('DOU 100HZ V1.101.11 报告-1015.xlsx')


def test_prefer_newest_keeps_one_per_folder():
    rows = [
        {'folder': '工作目录', 'sub_folder': 'A', 'file_name': 'R_W1_20250101.docx',
         'supported': True, 'mtime': 1, 'size': 10},
        {'folder': '工作目录', 'sub_folder': 'A', 'file_name': 'R_W2_20250108.docx',
         'supported': True, 'mtime': 5, 'size': 12},
        {'folder': '工作目录', 'sub_folder': 'B', 'file_name': 'R_W2_20250108.docx',
         'supported': True, 'mtime': 3, 'size': 12},
    ]
    superseded = kbw._prefer_newest(rows)
    assert superseded == 1
    winners = [r for r in rows if r['selected']]
    assert len(winners) == 2
    assert {r['sub_folder'] for r in winners} == {'A', 'B'}
    assert [r for r in winners if r['sub_folder'] == 'A'][0]['mtime'] == 5


def test_prefer_newest_uses_filename_week_over_mtime():
    """OneDrive 会刷新旧文件 mtime，最新应看文件名里的周次/日期。"""
    rows = [
        {'folder': '工作目录', 'sub_folder': 'A', 'file_name': 'P_SWPD_Workbook_W47.pptx',
         'supported': True, 'mtime': 100, 'size': 5},
        {'folder': '工作目录', 'sub_folder': 'A', 'file_name': 'P_SWPD_Workbook_W44.pptx',
         'supported': True, 'mtime': 900, 'size': 6},
    ]
    kbw._prefer_newest(rows)
    kept = [r for r in rows if r['selected']]
    assert kept[0]['file_name'].endswith('W47.pptx')
