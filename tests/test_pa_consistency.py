# -*- coding: utf-8 -*-
"""P0 回归：同一个项目在同一套 UI 上不能再出现两个健康分。

覆盖三件事：
1. 概览/多项目监控/详情/AI 报告的健康分统一来自 services/health_score.py；
   概览里的分数必须与 health_score() 完全相等（历史上差 15 分）。
2. 内存缓存按条数淘汰，不随"每次重建生成新 csv_file_id"无限增长。
3. 上一份快照的 CSV 会被回收，但被任何快照引用的文件不删。

运行方式：
    D:\\Potential-tools\\.venv\\Scripts\\python.exe -m pytest tests/test_pa_consistency.py -q
"""
import json
import os
import shutil
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from services import pa_snapshot as ps  # noqa: E402
from services.cr_status_summary import _is_resolved  # noqa: E402
from services.health_score import health_score  # noqa: E402

REAL_SNAPSHOT = os.path.join(ROOT, 'data', 'project_cache', 'EKHARMONY.json')
_NEW_HEADER = ','.join([
    'Issue key', 'Summary', 'Issue Type', 'Status', 'Assignee', 'Component/s',
    'Labels', 'Created', 'Resolved', 'Fix Version/s', 'Priority',
    'Custom field (Severity)', 'Custom field (Closed Date)',
])


def _real():
    with open(REAL_SNAPSHOT, 'r', encoding='utf-8') as f:
        return json.load(f)


def _snap():
    """优先用真实快照；没有就造一份最小可算分的快照。"""
    if os.path.exists(REAL_SNAPSHOT):
        return _real()
    return {
        'project_key': 'DEMO', 'project_name': 'Demo', 'built_ts': time.time(),
        'generated_at': '2026-11-10 10:00', 'total': 100,
        'stats': {'total': 100, 'unresolved': 40, 'bc_unresolved': 12,
                  'fail': 5, 'pass': 5},
        'modules': [], 'unresolved_bc': [],
    }


def test_overview_score_equals_canonical():
    snap = _snap()
    expected, _ = health_score(snap)
    tmp = tempfile.mkdtemp()
    old_cache = ps.CACHE_DIR
    try:
        ps.CACHE_DIR = tmp
        with open(os.path.join(tmp, f'{snap["project_key"]}.json'), 'w', encoding='utf-8') as f:
            json.dump(snap, f, ensure_ascii=False)
        rows = ps.list_snapshot_summaries()
        assert len(rows) == 1, rows
        row = rows[0]
        assert row['health_score'] == expected, (row['health_score'], expected)
        assert row['modules'] == row['fail_modules'] + row['pass_modules']
        assert row['health_status'] == (
            'good' if expected >= 80 else 'warning' if expected >= 60 else 'danger')
    finally:
        ps.CACHE_DIR = old_cache
        shutil.rmtree(tmp, ignore_errors=True)


def test_stats_answer_score_equals_canonical():
    from services.project_assistant import generate_stat_answer
    snap = _snap()
    expected, _ = health_score(snap)
    text = generate_stat_answer(snap, '项目健康度怎么样')
    assert f'**{expected}**' in text or f'**{expected} 分**' in text, text[:200]


def test_review_terminal_states_are_resolved():
    """Verified 是已解决；Review 给出的终态结论（Invalid / Won't Fix）同样不再阻塞。"""
    assert _is_resolved('Verified') is True
    assert _is_resolved('Resolved') is True
    assert _is_resolved('Review Invalid') is True
    assert _is_resolved("Review Won't Fix") is True
    assert _is_resolved('In Progress') is False
    assert _is_resolved('New') is False


def test_priority_fallback_fills_missing_severity():
    issues = [
        {'issue_id': 'A-1', 'severity': '', 'status': 'New'},
        {'issue_id': 'A-2', 'severity': '', 'status': 'New'},
        {'issue_id': 'A-3', 'severity': 'Major', 'status': 'New'},
        {'issue_id': 'A-4', 'severity': '', 'status': 'New'},
    ]
    pmap = {'A-1': 'P0', 'A-2': 'High', 'A-3': 'Highest', 'A-4': ''}
    n = ps.apply_priority_fallback(issues, pmap)
    assert n == 2, n
    assert issues[0]['severity'] == 'blocker' and issues[0]['severity_source'] == 'priority'
    assert issues[1]['severity'] == 'critical'
    assert issues[2]['severity'] == 'Major', '已有 severity 不能被 Priority 覆盖'
    assert issues[3]['severity'] == '', 'Priority 也没有时保持原值'


def test_snapshot_csv_keeps_last_n_versions():
    tmp = tempfile.mkdtemp()
    old_upload, old_cache = ps.UPLOAD_DIR, ps.CACHE_DIR
    try:
        ps.UPLOAD_DIR = tmp
        ps.CACHE_DIR = os.path.join(tmp, 'cache')
        os.makedirs(ps.CACHE_DIR, exist_ok=True)
        manifest = {}
        for i in range(1, 5):
            fid = f'v{i}'
            with open(os.path.join(tmp, f'excel_{fid}.csv'), 'w', encoding='utf-8') as f:
                f.write('a\n')
            manifest[fid] = {'key': 'P1', 'ts': i, 'size': 2}
        with open(os.path.join(tmp, 'pa_csv_manifest.json'), 'w', encoding='utf-8') as f:
            json.dump(manifest, f)
        with open(os.path.join(tmp, 'excel_new.csv'), 'w', encoding='utf-8') as f:
            f.write('a\n')
        ps.register_snapshot_csv('new', 'P1', keep=3)
        left = sorted(n[6:-4] for n in os.listdir(tmp) if n.startswith('excel_'))
        assert left == ['new', 'v3', 'v4'], left
    finally:
        ps.UPLOAD_DIR, ps.CACHE_DIR = old_upload, old_cache
        shutil.rmtree(tmp, ignore_errors=True)


def test_cache_is_bounded():
    ps._MODULE_CR_CACHE.clear()
    for i in range(20):
        ps._MODULE_CR_CACHE[f'csv-{i}'] = {'ts': i, 'mtime': i, 'modules': {}, 'total': i}
    ps._prune_cache(ps._MODULE_CR_CACHE, ps._MODULE_CR_CACHE_MAX)
    assert len(ps._MODULE_CR_CACHE) == ps._MODULE_CR_CACHE_MAX
    assert 'csv-0' not in ps._MODULE_CR_CACHE
    assert 'csv-19' in ps._MODULE_CR_CACHE
    assert ps._AGING_CACHE_MAX >= 1


def test_drop_orphan_csv_only_when_unreferenced():
    tmp = tempfile.mkdtemp()
    old_upload, old_cache = ps.UPLOAD_DIR, ps.CACHE_DIR
    try:
        ps.UPLOAD_DIR = tmp
        ps.CACHE_DIR = tmp
        old_csv = os.path.join(tmp, 'excel_old.csv')
        with open(old_csv, 'w', encoding='utf-8') as f:
            f.write('a,b\n')
        with open(os.path.join(tmp, 'P1.json'), 'w', encoding='utf-8') as f:
            json.dump({'project_key': 'P1', 'csv_file_id': 'new'}, f)
        ps._drop_orphan_csv('old', 'new')
        assert not os.path.exists(old_csv), '无引用的旧 CSV 应被回收'

        with open(old_csv, 'w', encoding='utf-8') as f:
            f.write('a,b\n')
        with open(os.path.join(tmp, 'P2.json'), 'w', encoding='utf-8') as f:
            json.dump({'project_key': 'P2', 'csv_file_id': 'old'}, f)
        ps._drop_orphan_csv('old', 'new')
        assert os.path.exists(old_csv), '仍被其他快照引用的 CSV 不能删'
    finally:
        ps.UPLOAD_DIR, ps.CACHE_DIR = old_upload, old_cache
        shutil.rmtree(tmp, ignore_errors=True)


def test_load_snapshot_injects_health_for_old_files():
    """老快照没有 health 字段时，读取处用唯一算法补上，前端不再自己算。"""
    snap = _snap()
    snap.pop('health', None)
    tmp = tempfile.mkdtemp()
    old_cache = ps.CACHE_DIR
    try:
        ps.CACHE_DIR = tmp
        key = 'OLDSNAP01'
        snap = dict(snap, project_key=key)
        with open(os.path.join(tmp, f'{key}.json'), 'w', encoding='utf-8') as f:
            json.dump(snap, f, ensure_ascii=False)
        loaded = ps.load_snapshot(key)
        expected, detail = health_score(loaded)
        assert loaded['health']['score'] == expected
        assert loaded['health']['blocker_count'] == detail['blocker_count']
        assert loaded['health']['label'] in ('健康', '关注', '风险')
    finally:
        ps.CACHE_DIR = old_cache
        shutil.rmtree(tmp, ignore_errors=True)


def test_prune_project_csvs_ignores_user_uploads():
    """同一项目的快照 CSV 只保留最近 3 份；表头不一致的用户上传永远不动。"""
    tmp = tempfile.mkdtemp()
    old_upload, old_cache = ps.UPLOAD_DIR, ps.CACHE_DIR
    try:
        ps.UPLOAD_DIR = tmp
        ps.CACHE_DIR = os.path.join(tmp, 'cache')
        os.makedirs(ps.CACHE_DIR, exist_ok=True)
        for i in range(5):
            p = os.path.join(tmp, f'excel_hist{i}.csv')
            with open(p, 'w', encoding='utf-8') as f:
                f.write(_NEW_HEADER + '\nEKTEST-1,x\n')
            os.utime(p, (1000 + i, 1000 + i))
        user = os.path.join(tmp, 'excel_user.csv')
        with open(user, 'w', encoding='utf-8') as f:
            f.write('Project,Issue key,Summary\nEKTEST,EKTEST-9,y\n')
        ps._prune_project_csvs('EKTEST')
        left = sorted(n for n in os.listdir(tmp) if n.startswith('excel_'))
        assert 'excel_user.csv' in left, left
        assert len([n for n in left if n.startswith('excel_hist')]) == 3, left
    finally:
        ps.UPLOAD_DIR, ps.CACHE_DIR = old_upload, old_cache
        shutil.rmtree(tmp, ignore_errors=True)


def test_bug_only_scoring_excludes_story_and_checklist():
    """评分只吃 Bug 单：Story（需求）、Check List、Engineering Work 不计入 BC/FAIL。"""
    from services.cr_status_summary import build_module_summary, is_bug_issue

    assert is_bug_issue({'issue_type': 'Bug'}) is True
    assert is_bug_issue({'issue_type': 'Sub-task'}) is False
    assert is_bug_issue({'issue_type': 'Story'}) is False
    assert is_bug_issue({'issue_type': 'Check List'}) is False
    assert is_bug_issue({'issue_type': 'Engineering Work'}) is False
    assert is_bug_issue({'issue_type': ''}) is True, '旧 CSV 没有类型时保持原口径'

    mixed = [
        {'id': 'P-1', 'title': 'bug1', 'module': 'M1', 'severity': 'P0', 'status': 'New', 'issue_type': 'Bug'},
        {'id': 'P-2', 'title': 'story1', 'module': 'M1', 'severity': 'P0', 'status': 'New', 'issue_type': 'Story'},
        {'id': 'P-3', 'title': 'check1', 'module': 'M2', 'severity': 'P0', 'status': 'New', 'issue_type': 'Check List'},
        {'id': 'P-4', 'title': 'bug closed', 'module': 'M2', 'severity': 'P1', 'status': 'Closed', 'issue_type': 'Bug'},
    ]
    bugs = [it for it in mixed if is_bug_issue(it)]
    md, stats = build_module_summary(bugs, project_name='P')
    assert stats['total'] == 2, stats
    assert stats['unresolved'] == 1, stats
    assert stats['bc_unresolved'] == 1, stats
    fail_modules = [line for line in md.splitlines() if '❌' in line]
    assert fail_modules, md


def test_aging_unresolved_matches_kpi():
    """老化分析的未解决数必须等于 KPI 的未解决数（此前 Deferred/取消/延期 被算成已解决）。"""
    if not os.path.exists(REAL_SNAPSHOT):
        return
    snap = _real()
    file_id = snap.get('csv_file_id') or ''
    csv_path = os.path.join(ROOT, 'uploads', f'excel_{file_id}.csv')
    if not os.path.exists(csv_path):
        return
    result, err = ps.analyze_issue_aging(snap['project_key'], force=True)
    assert err is None, err
    assert result['unresolved'] == (snap.get('stats') or {}).get('unresolved'), (
        result['unresolved'], (snap.get('stats') or {}).get('unresolved'))
