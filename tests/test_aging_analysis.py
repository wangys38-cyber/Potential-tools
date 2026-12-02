# -*- coding: utf-8 -*-
"""老化分析回归：错误分支（无 key / 无快照 / 缺 CSV）与分桶口径。"""
import datetime
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from services import pa_snapshot


def _clear_cache():
    pa_snapshot._AGING_CACHE.clear()


def test_empty_project_key():
    _clear_cache()
    result, err = pa_snapshot.analyze_issue_aging('')
    assert result is None
    assert 'Project Key' in err


def test_missing_snapshot_returns_error(monkeypatch):
    _clear_cache()
    monkeypatch.setattr(pa_snapshot, 'load_snapshot', lambda key: None)
    result, err = pa_snapshot.analyze_issue_aging('EKSANTOS')
    assert result is None
    assert '尚无状态快照' in err


def test_missing_csv_returns_error(monkeypatch):
    _clear_cache()
    monkeypatch.setattr(pa_snapshot, 'load_snapshot', lambda key: {'csv_file_id': 'not_exist'})
    monkeypatch.setattr(pa_snapshot, 'UPLOAD_DIR', tempfile.mkdtemp(prefix='aging_empty_'))
    result, err = pa_snapshot.analyze_issue_aging('EKSANTOS')
    assert result is None
    assert 'CR 数据文件缺失' in err


def test_aging_buckets_by_create_date(monkeypatch):
    _clear_cache()
    tmp = tempfile.mkdtemp(prefix='aging_data_')
    csv_path = os.path.join(tmp, 'excel_f1.csv')
    with open(csv_path, 'w', encoding='utf-8') as f:
        f.write('issue_id\n')  # 只要文件存在，内容由打桩的解析函数负责

    today = datetime.date.today()

    def fake_analyze(path, sheet):
        return {'all_issues': [
            {'issue_id': 'A-1', 'status': 'Open', 'create_date': str(today - datetime.timedelta(days=40))},
            {'issue_id': 'A-2', 'status': 'Open', 'create_date': str(today - datetime.timedelta(days=20))},
            {'issue_id': 'A-3', 'status': 'Open', 'create_date': str(today - datetime.timedelta(days=10))},
            {'issue_id': 'A-4', 'status': 'Open', 'create_date': str(today - datetime.timedelta(days=3))},
            {'issue_id': 'A-5', 'status': 'Resolved', 'create_date': str(today - datetime.timedelta(days=40))},
            {'issue_id': 'A-6', 'status': 'Open', 'create_date': ''},
        ]}

    monkeypatch.setattr(pa_snapshot, 'load_snapshot', lambda key: {'csv_file_id': 'f1'})
    monkeypatch.setattr(pa_snapshot, 'UPLOAD_DIR', tmp)
    monkeypatch.setattr(pa_snapshot, '_analyze_issue_sheet', fake_analyze)

    result, err = pa_snapshot.analyze_issue_aging('EKSANTOS')
    assert err is None, err
    assert result['total'] == 6
    assert result['unresolved'] == 5          # Resolved 被跳过
    assert result['unknown_create_date'] == 1
    assert result['aging_7_days']['count'] == 3   # 40 / 20 / 10 天
    assert result['aging_14_days']['count'] == 2  # 40 / 20 天
    assert result['aging_30_days']['count'] == 1  # 40 天
    assert result['aging_7_days']['items'][0]['issue_id'] == 'A-1'

    # 缓存命中：同 file_id 第二次不再解析
    calls = {'n': 0}

    def counting(path, sheet):
        calls['n'] += 1
        return fake_analyze(path, sheet)

    monkeypatch.setattr(pa_snapshot, '_analyze_issue_sheet', counting)
    second, err2 = pa_snapshot.analyze_issue_aging('EKSANTOS')
    assert err2 is None and second == result and calls['n'] == 0
