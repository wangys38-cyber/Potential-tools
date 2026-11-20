# -*- coding: utf-8 -*-
"""S1 / P1 回归：数据契约必须拦住"看起来正常、其实是 0"的快照与文档。

运行方式（无需 pytest）：
    D:\\Potential-tools\\.venv\\Scripts\\python.exe tests\\test_snapshot_contract.py
也可被 pytest 直接收集。
"""
import copy
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from services.snapshot_contract import (  # noqa: E402
    ContractError, assert_kb_doc, assert_report_structure, assert_snapshot,
    assert_stored_text, kb_doc_errors, snapshot_errors,
)

REAL_SNAPSHOT = os.path.join(ROOT, 'data', 'project_cache', 'EKSANTOS.json')


def _real():
    with open(REAL_SNAPSHOT, 'r', encoding='utf-8') as f:
        return json.load(f)


def _empty_snapshot():
    return {
        'project_key': 'NEWPROJ', 'project_name': 'New Project',
        'built_ts': time.time(), 'generated_at': '2026-11-05 10:00',
        'total': 0,
        'stats': {'total': 0, 'unresolved': 0, 'bc_unresolved': 0,
                  'modules': 0, 'fail': 0, 'pass': 0},
        'modules': [], 'unresolved_bc': [],
    }


def _assert_raises(fn, *args, **kwargs):
    try:
        fn(*args, **kwargs)
    except ContractError as e:
        return str(e)
    return None


def _format(snap):
    from services.project_status_sync import _health_score, format_snapshot_for_kb
    score, _ = _health_score(snap)
    return format_snapshot_for_kb(snap), score


# ---------------------------------------------------------------- 快照契约

def test_real_snapshot_passes():
    snap = _real()
    errs = snapshot_errors(snap)
    assert not errs, '真实快照不应报错: %s' % errs
    assert_snapshot(snap)


def test_empty_project_snapshot_passes():
    """新项目 total=0 是合法状态，不能被误杀。"""
    snap = _empty_snapshot()
    assert not snapshot_errors(snap)
    assert_snapshot(snap)


def test_missing_stats_blocked():
    snap = _real()
    del snap['stats']
    msg = _assert_raises(assert_snapshot, snap)
    assert msg and 'stats' in msg, msg


def test_modules_count_mismatch_blocked():
    snap = _real()
    snap['modules'] = []
    msg = _assert_raises(assert_snapshot, snap)
    assert msg and 'modules' in msg, msg


def test_bc_count_without_list_blocked():
    snap = _real()
    snap['stats']['bc_unresolved'] = 7
    snap['unresolved_bc'] = []
    msg = _assert_raises(assert_snapshot, snap)
    assert msg and 'bc_unresolved' in msg, msg


def test_fail_flag_mismatch_blocked():
    """stats.fail 与实际标记 fail 的模块数量对不上，必须拦住。"""
    snap = _real()
    snap['stats']['fail'] = snap['stats']['fail'] + 1
    msg = _assert_raises(assert_snapshot, snap)
    assert msg and 'fail' in msg, msg


def test_fail_flag_flip_blocked():
    """把一个非 FAIL 模块翻成 FAIL，模块表与统计就会错位。"""
    snap = _real()
    for m in snap['modules']:
        if not m['fail']:
            m['fail'] = True
            break
    msg = _assert_raises(assert_snapshot, snap)
    assert msg and 'fail' in msg, msg


def test_bad_generated_at_blocked():
    snap = _real()
    snap['generated_at'] = '2026/11/05'
    msg = _assert_raises(assert_snapshot, snap)
    assert msg and 'generated_at' in msg, msg


def test_module_name_empty_blocked():
    snap = _real()
    snap['modules'][0]['module'] = ''
    msg = _assert_raises(assert_snapshot, snap)
    assert msg and 'module' in msg, msg


# ---------------------------------------------------------------- 文档结构

def test_doc_passes_for_real_snapshot():
    snap = _real()
    md, score = _format(snap)
    errs = kb_doc_errors(md, snap, score)
    assert not errs, '正常文档不应报错: %s' % errs
    assert_kb_doc(md, snap, score)


def test_doc_passes_for_empty_project():
    snap = _empty_snapshot()
    md, score = _format(snap)
    assert_kb_doc(md, snap, score)


def test_doc_score_mismatch_blocked():
    snap = _real()
    md, score = _format(snap)
    bad = md.replace('健康度评分：** %s/100' % score, '健康度评分：** 0/100')
    msg = _assert_raises(assert_kb_doc, bad, snap, score)
    assert msg and '健康度评分' in msg, msg


def test_doc_all_zero_module_table_blocked():
    """复刻历史事故：FAIL/PASS 全被写成 0。"""
    snap = _real()
    md, score = _format(snap)
    bad = md.replace('### FAIL 模块（%d 个）' % sum(1 for m in snap['modules'] if m['fail']),
                     '### FAIL 模块（0 个）')
    msg = _assert_raises(assert_kb_doc, bad, snap, score)
    assert msg and 'FAIL 模块' in msg, msg


def test_doc_none_cell_blocked():
    snap = _real()
    md, score = _format(snap)
    bad = md + '\n| None |\n'
    msg = _assert_raises(assert_kb_doc, bad, snap, score)
    assert msg and 'None' in msg, msg


# ---------------------------------------------------------------- 写后回读

def test_readback_full_text_passes():
    snap = _real()
    md, score = _format(snap)
    assert_stored_text(md, snap, score)


def test_readback_truncated_blocked():
    snap = _real()
    md, score = _format(snap)
    msg = _assert_raises(assert_stored_text, md[:150], snap, score)
    assert msg and '回读' in msg, msg


def test_readback_empty_blocked():
    snap = _real()
    _, score = _format(snap)
    msg = _assert_raises(assert_stored_text, '', snap, score)
    assert msg, msg


# ---------------------------------------------------------------- 日报/周报结构

def test_daily_report_structure_passes():
    from services import project_assistant as pa
    md, err = pa.generate_daily_report('EKSANTOS', reporter='Wang Yongshuo')
    assert md and err is None, err
    # Santos 配置了 EBL 数据源，日报为七段（EBL 作为第 5 节）
    assert_report_structure(md, pa.DAILY_REPORT_SECTIONS_WITH_EBL)


def test_daily_report_missing_section_blocked():
    from services import project_assistant as pa
    md, _ = pa.generate_daily_report('EKSANTOS', reporter='Wang Yongshuo')
    bad = md.replace('### 6. 质量指标与趋势', '### 6. QUALITY')
    msg = _assert_raises(assert_report_structure, bad, pa.DAILY_REPORT_SECTIONS_WITH_EBL)
    assert msg and '质量指标与趋势' in msg, msg


def test_daily_report_section_order_blocked():
    from services import project_assistant as pa
    md, _ = pa.generate_daily_report('EKSANTOS', reporter='Wang Yongshuo')
    head, _, tail = md.partition('### 2. 关键问题')
    moved = head + tail + '\n' + '### 2. 关键问题\n\n'
    msg = _assert_raises(assert_report_structure, moved, pa.DAILY_REPORT_SECTIONS)
    assert msg and '顺序' in msg, msg


def test_weekly_report_structure_passes():
    from services import project_assistant as pa
    md, err = pa.generate_weekly_report('EKSANTOS', reporter='Wang Yongshuo')
    assert md and err is None, err
    assert_report_structure(md, pa.WEEKLY_REPORT_SECTIONS)


def test_report_table_without_separator_blocked():
    md = '# T\n\n| A | B |\nplain text follows\n' + ('filler line ' * 40)
    msg = _assert_raises(assert_report_structure, md, ['# T'])
    assert msg and '分隔行' in msg, msg


# ---------------------------------------------------------------- 自检入口

def _main():
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith('test_') and callable(f)]
    passed, failed = 0, []
    lines = []
    each_start = time.time()
    for name, fn in tests:
        try:
            fn()
            passed += 1
            lines.append('PASS  %s' % name)
        except Exception as e:
            failed.append((name, '%s: %s' % (type(e).__name__, e)))
            lines.append('FAIL  %s -> %s: %s' % (name, type(e).__name__, e))
    total = len(tests)
    lines.append('')
    lines.append('TOTAL=%d PASSED=%d FAILED=%d COST=%.1fs' % (total, passed, len(failed), time.time() - each_start))
    lines.append('RESULT=%s' % ('ALL_PASS' if not failed else 'FAILED'))
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), '_last_run.txt')
    with open(out, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    print('\n'.join(lines))
    return 0 if not failed else 1


if __name__ == '__main__':
    sys.exit(_main())
