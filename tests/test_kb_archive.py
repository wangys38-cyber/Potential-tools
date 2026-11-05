# -*- coding: utf-8 -*-
"""知识库历史版本归档：覆盖前落盘、同日只保留一份、过期清理、可回看。"""
import datetime
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from services import project_status_sync as sync


def _tmp_dir(monkeypatch):
    d = tempfile.mkdtemp(prefix='kb_archive_')
    monkeypatch.setattr(sync, 'ARCHIVE_DIR', d)
    return d


def test_archive_previous_writes_today_file(monkeypatch):
    d = _tmp_dir(monkeypatch)
    path = sync._archive_previous('project_status_EKSANTOS', '第一版内容')
    assert path and os.path.exists(path)
    assert os.path.basename(path) == datetime.date.today().strftime('%Y-%m-%d') + '.md'
    with open(path, encoding='utf-8') as f:
        assert f.read() == '第一版内容'
    assert os.path.basename(os.path.dirname(path)) == 'project_status_EKSANTOS'
    assert os.path.isdir(d)


def test_archive_previous_skips_empty(monkeypatch):
    _tmp_dir(monkeypatch)
    assert sync._archive_previous('project_status_EKSANTOS', '   ') is None


def test_archive_same_day_keeps_single_file(monkeypatch):
    _tmp_dir(monkeypatch)
    sync._archive_previous('doc_a', '旧内容 1')
    sync._archive_previous('doc_a', '旧内容 2')
    files = os.listdir(os.path.join(sync.ARCHIVE_DIR, 'doc_a'))
    assert len(files) == 1, files


def test_archive_purges_expired(monkeypatch):
    d = _tmp_dir(monkeypatch)
    folder = os.path.join(d, 'doc_b')
    os.makedirs(folder)
    old = (datetime.date.today() - datetime.timedelta(days=sync.ARCHIVE_KEEP_DAYS + 10)).strftime('%Y-%m-%d') + '.md'
    keep = (datetime.date.today() - datetime.timedelta(days=5)).strftime('%Y-%m-%d') + '.md'
    for name in (old, keep):
        with open(os.path.join(folder, name), 'w', encoding='utf-8') as f:
            f.write('x')

    sync._archive_previous('doc_b', '今天的内容')
    names = sorted(os.listdir(folder))
    assert old not in names, names
    assert keep in names
    assert datetime.date.today().strftime('%Y-%m-%d') + '.md' in names


def test_list_archived_newest_first(monkeypatch):
    d = _tmp_dir(monkeypatch)
    folder = os.path.join(d, 'doc_c')
    os.makedirs(folder)
    for name in ('2026-10-01.md', '2026-10-05.md', '2026-10-03.md'):
        with open(os.path.join(folder, name), 'w', encoding='utf-8') as f:
            f.write('x')
    items = sync.list_archived('doc_c')
    assert [i['date'] for i in items] == ['2026-10-05', '2026-10-03', '2026-10-01']
    assert sync.list_archived('doc_missing') == []
