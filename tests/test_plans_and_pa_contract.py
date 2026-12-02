# -*- coding: utf-8 -*-
"""v10.2.1 回归：计划库的日期补齐契约 + 项目助手「全部模块」口径。

运行：
    .venv\\Scripts\\python.exe -m pytest tests/test_plans_and_pa_contract.py -q
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from routes.plans import _fill_dates, parse_excel  # noqa: E402


# ---------------------------------------------------------------- 日期补齐

def test_fill_dates_keeps_existing_and_fills_blanks():
    """已有的日期一律不动，只补空；这是 save_plan 的核心承诺。"""
    nodes = [
        {'name': 'A', 'duration': 1, 'date': '2026-03-02'},
        {'name': 'B', 'duration': 1, 'date': ''},
        {'name': 'C', 'duration': 2, 'date': ''},
    ]
    out = _fill_dates(nodes, '2026-03-01')
    assert out[0]['date'] == '2026-03-02', out
    assert out[1]['date'], '空日期必须被补上'
    assert out[2]['date'], '空日期必须被补上'
    assert out[1]['date'] > out[0]['date']
    assert out[2]['date'] > out[1]['date']


def test_fill_dates_skips_weekend():
    """补出来的日期不能落在周六周日。"""
    import datetime
    nodes = [{'name': 'A', 'duration': 1, 'date': ''}, {'name': 'B', 'duration': 1, 'date': ''}]
    out = _fill_dates(nodes, '2026-03-06')  # 周五
    for n in out:
        d = datetime.datetime.strptime(n['date'], '%Y-%m-%d').date()
        assert d.weekday() < 5, (n, d.weekday())


# ---------------------------------------------------------------- 表格解析

def test_parse_excel_basic_columns():
    """中英文表头都要认，节点名/工期至少能解出来。"""
    csv_bytes = '节点,工期,负责人\n需求评审,1,张三\n开发,2,李四\n'.encode('utf-8-sig')
    nodes, _info, _meta = parse_excel(csv_bytes, 'plan.csv', start_date='2026-03-02')
    assert len(nodes) == 2, nodes
    assert nodes[0]['name'] == '需求评审'
    assert nodes[0]['duration'] == 1
    assert nodes[1]['duration'] == 2
    assert nodes[0]['date'], '有起始日期时必须补出日期'


def test_parse_excel_without_header_falls_back():
    """无表头时退化为「第0列节点名 / 第1列工期 / 第2列日期」。"""
    csv_bytes = b'Alpha,1,\nBeta,2,\n'
    nodes, _info, _meta = parse_excel(csv_bytes, 'plan.csv', start_date='2026-03-02')
    assert len(nodes) == 2, nodes
    assert nodes[0]['name'] == 'Alpha'
    assert nodes[1]['name'] == 'Beta'


# ---------------------------------------------------------------- 项目助手口径

def _snapshot_path():
    cache = os.path.join(ROOT, 'data', 'project_cache')
    if not os.path.isdir(cache):
        return None
    for name in sorted(os.listdir(cache)):
        if name.upper().endswith('.JSON'):
            return os.path.join(cache, name)
    return None


def test_module_cr_rows_star_matches_project_totals():
    """module='*' 是「整个项目」，totals 必须和快照顶层 KPI 同口径。"""
    import json
    path = _snapshot_path()
    if not path:
        return  # 无快照数据时跳过（不失败）
    with open(path, 'r', encoding='utf-8') as f:
        snap = json.load(f)
    from services.pa_snapshot import module_cr_rows
    payload, err = module_cr_rows(snap['project_key'], '*', 'all')
    assert not err, err
    assert payload['module'] == '全部模块'
    stats = snap.get('stats') or {}
    assert payload['totals']['total'] == snap.get('total', 0)
    assert payload['totals']['unresolved'] == stats.get('unresolved', 0)
    assert payload['totals']['bc'] == stats.get('bc_unresolved', 0)
    assert payload['count'] == stats.get('unresolved', 0)
    assert isinstance(payload['items'], list)


def test_module_cr_rows_rejects_unknown_module():
    import json
    path = _snapshot_path()
    if not path:
        return
    with open(path, 'r', encoding='utf-8') as f:
        snap = json.load(f)
    from services.pa_snapshot import module_cr_rows
    payload, err = module_cr_rows(snap['project_key'], 'NoSuchModule__x', 'all')
    assert payload is None
    assert '不在' in (err or ''), err
