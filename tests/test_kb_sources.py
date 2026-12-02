# -*- coding: utf-8 -*-
"""数据源：类型校验、CR 渲染、定时拉取时间。"""
import os

import pytest

import services.kb_sources as ks


@pytest.fixture()
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setenv('DB_DIR', str(tmp_path))
    yield tmp_path


@pytest.fixture(autouse=True)
def pa_cache(tmp_path, monkeypatch):
    """隔离项目助手快照目录，测试不读取仓库里的真实项目数据。"""
    from services import pa_snapshot
    path = tmp_path / 'project_cache'
    os.makedirs(path, exist_ok=True)
    monkeypatch.setattr(pa_snapshot, 'CACHE_DIR', str(path))
    return path


def test_create_source_validates_url(temp_db):
    assert ks.create_source('url', 'x', {'url': 'ftp://x'})['status'] == 'error'
    ok = ks.create_source('url', 'Site', {'url': 'https://example.com'})
    assert ok['status'] == 'success'
    assert ok['source']['type'] == 'url'


def test_cr_source_render_and_id():
    data = {
        'project_name': 'Santos_26_SWPD_Dailyreport',
        'summary': {'total_issues': 10, 'total_unresolved': 4, 'resolution_rate': 60},
        'module_stats': [{'name': 'BT', 'total': 3, 'unresolved': 1}],
        'issues': [{'title': 'A', 'status': 'Open', 'severity': 'High'}],
    }
    content = ks.render_cr(data)
    assert '项目名称' in content
    assert '=== 未解决问题列表' in content
    assert ks.cr_doc_id('Santos') == 'cr_santos'
    assert ks._guess_project('Santos_26_SWPD') == 'Santos'
    assert ks._guess_project('Atlas工作簿') == 'Atlas'


def test_scheduler_next_run_is_future(temp_db):
    state = ks.scheduler_state()
    from datetime import datetime
    assert datetime.strptime(state['next_run'], '%Y-%m-%d %H:%M') > datetime.now()


def test_dir_source_defaults_to_workspace_config(temp_db, monkeypatch):
    from services import kb_workspace
    tmp = temp_db / 'docs'
    os.makedirs(tmp)
    monkeypatch.setattr(kb_workspace, 'get_source_config', lambda: {'effective': str(tmp)})
    src = ks.dir_source(1)
    assert src['type'] == 'dir'
    assert src['config']['path'] == str(tmp)


def test_multiple_dir_sources_each_scanned(temp_db):
    a = temp_db / 'a'
    b = temp_db / 'b'
    for folder, count in ((a, 2), (b, 3)):
        os.makedirs(folder)
        for i in range(count):
            (folder / ('f%d.txt' % i)).write_text('hello', encoding='utf-8')
    first = ks.create_source('dir', 'A', {'path': str(a)})
    second = ks.create_source('dir', 'B', {'path': str(b)})
    assert first['status'] == 'success' and second['status'] == 'success'
    assert first['source']['id'] != second['source']['id']

    info_a = ks.dir_scan(first['source']['id'], force=True)
    info_b = ks.dir_scan(second['source']['id'], force=True)
    assert info_a['supported'] == 2
    assert info_b['supported'] == 3
    # 两个源各自的任务状态互不影响
    assert ks.dir_job(first['source']['id'])['job']['status'] != 'running'
    assert ks.dir_job(second['source']['id'])['job']['status'] != 'running'


def test_duplicate_dir_path_rejected(temp_db):
    folder = temp_db / 'dup'
    os.makedirs(folder)
    assert ks.create_source('dir', 'Dup', {'path': str(folder)})['status'] == 'success'
    again = ks.create_source('dir', 'Dup2', {'path': str(folder)})
    assert again['status'] == 'error'
    assert '已经是数据源' in again['error']


def test_cr_stats_reads_snapshot(temp_db):
    import json
    src = ks.create_source('cr', 'Santos', {'project': 'Santos'})['source']
    snapshot = os.path.join(ks._cr_dir(), 'santos.json')
    with open(snapshot, 'w', encoding='utf-8') as f:
        json.dump({'summary': {'total_issues': 10, 'total_resolved': 6, 'total_unresolved': 4,
                               'resolution_rate': 60},
                   'update_time': '2026-11-20 09:00'}, f)
    out = ks.cr_stats(1)
    info = out[src['id']]
    assert info['total'] == 10
    assert info['unresolved'] == 4
    assert info['rate'] == 60
    assert info['update_time'] == '2026-11-20 09:00'


def test_cr_projects_reads_project_assistant_snapshot(temp_db, pa_cache):
    import json, time
    snap = {
        'project_key': 'EKSANTOS', 'project_name': 'Santos',
        'built_ts': time.time(), 'generated_at': '2026-11-20 18:04',
        'total': 10, 'stats': {'total': 10, 'unresolved': 3, 'bc_unresolved': 1,
                               'fail': 1, 'pass': 4},
        'unresolved_bc': [], 'modules': [],
    }
    with open(os.path.join(str(pa_cache), 'EKSANTOS.json'), 'w', encoding='utf-8') as f:
        json.dump(snap, f, ensure_ascii=False)

    out = ks.cr_projects(1)
    assert len(out) == 1
    row = out[0]
    assert row['project'] == 'Santos'
    assert row['key'] == 'EKSANTOS'
    assert row['total'] == 10
    assert row['resolved'] == 7
    assert row['unresolved'] == 3
    assert row['rate'] == 70.0
    assert row['update_time'] == '2026-11-20 18:04'


def test_cr_stats_prefers_project_assistant(temp_db, pa_cache):
    import json, time
    ks.create_source('cr', 'Santos', {'project': 'Santos'})
    snap = {
        'project_key': 'EKSANTOS', 'project_name': 'Santos',
        'built_ts': time.time(), 'generated_at': '2026-11-20 18:04',
        'total': 9, 'stats': {'total': 9, 'unresolved': 2, 'bc_unresolved': 0,
                              'fail': 0, 'pass': 2},
        'unresolved_bc': [], 'modules': [],
    }
    with open(os.path.join(str(pa_cache), 'EKSANTOS.json'), 'w', encoding='utf-8') as f:
        json.dump(snap, f, ensure_ascii=False)
    src_id = [s for s in ks.list_sources(1) if s['type'] == 'cr'][0]['id']
    info = ks.cr_stats(1)[src_id]
    assert info['total'] == 9
    assert info['unresolved'] == 2
    assert info['update_time'] == '2026-11-20 18:04'


def test_archive_copy_and_text_under_docs_dir(temp_db):
    folder = temp_db / 'origin'
    os.makedirs(folder / 'sub')
    src_file = folder / 'sub' / 'x.txt'
    src_file.write_text('hello', encoding='utf-8')
    src = ks.create_source('dir', 'A', {'path': str(folder)})['source']
    dest = ks.archive_copy(src['id'], str(src_file), 'sub/x.txt')
    assert os.path.abspath(dest).startswith(ks.docs_dir())
    assert os.path.exists(dest)
    assert ks.is_archived(dest)
    # 已在归档目录内不再重复复制
    assert ks.archive_copy(src['id'], dest, 'sub/x.txt') == dest

    text_dest = ks.archive_text(src['id'], 'web_demo.txt', 'body')
    assert os.path.exists(text_dest)
    assert open(text_dest, encoding='utf-8').read() == 'body'
