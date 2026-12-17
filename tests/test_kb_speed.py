# -*- coding: utf-8 -*-
"""数据源页卡顿 / 导入慢（v13.3.12）的回归测试。

锁定的三件事：
1. 文档列表不再走 collection.get（2 万 chunk 要 8s），改读 Chroma sqlite 元数据，并带 10 秒短缓存；
2. 数据源页的目录统计先给缓存（落盘 meta），不再每次实时扫盘；
3. 归档拷贝对已是最新的文件不再重复复制。
"""
import os
import time

from services.ai.knowledge_base import KnowledgeBase
from services import kb_sources


def test_fast_list_documents_missing_sqlite_returns_none(tmp_path):
    kb = KnowledgeBase.__new__(KnowledgeBase)
    kb.db_path = str(tmp_path)
    assert kb._fast_list_documents() is None


def test_list_documents_uses_short_cache_and_invalidates(tmp_path):
    kb = KnowledgeBase.__new__(KnowledgeBase)
    kb.db_path = str(tmp_path)
    kb._docs_cache = None
    kb._collection = None
    kb._client = None
    calls = []

    def fake_fast():
        calls.append(1)
        return [{'doc_id': 'd1', 'title': 't', 'category': '其他', 'chunk_count': 3,
                 'source_id': 1, 'source_type': 'dir'}]

    kb._fast_list_documents = fake_fast
    a = kb.list_documents()
    b = kb.list_documents()
    assert len(calls) == 1 and a[0]['doc_id'] == 'd1' and b == a
    # 返回的是副本：调用方（路由）往里塞 version 不会污染缓存
    b[0]['version'] = 2
    assert 'version' not in kb.list_documents()[0]
    # 过期后重新读
    kb._docs_cache = (time.time() - 60, kb._docs_cache[1])
    kb.list_documents()
    assert len(calls) == 2


def test_dir_stats_fast_serves_persisted_without_scan(monkeypatch):
    monkeypatch.setattr(kb_sources, 'get_source',
                        lambda sid, uid=1: {'id': sid, 'type': 'dir', 'config': {'path': 'X'}})
    monkeypatch.setattr(kb_sources, '_load_dir_stats',
                        lambda sid: {'status': 'success', 'supported': 25, 'indexed': 22,
                                     'missing': 3, 'stale': 1, 'superseded': 77,
                                     'total_files': 102, 'path': 'X', 'cached': True})
    monkeypatch.setattr(kb_sources, '_kick_dir_refresh', lambda sid, uid=1: None)
    kb_sources._DIR_SCAN_CACHE.pop(9999, None)
    info = kb_sources.dir_stats_fast(9999, 1)
    assert info and info['supported'] == 25 and info['missing'] == 3
    assert info.get('job') is not None


def test_dir_stats_fast_memory_cache_hit(monkeypatch):
    monkeypatch.setattr(kb_sources, 'get_source',
                        lambda sid, uid=1: {'id': sid, 'type': 'dir', 'config': {'path': 'X'}})
    kicked = []
    monkeypatch.setattr(kb_sources, '_kick_dir_refresh', lambda sid, uid=1: kicked.append(sid))
    kb_sources._DIR_SCAN_CACHE[8888] = (time.time(), {'status': 'success', 'supported': 10,
                                                      'indexed': 8, 'missing': 2})
    try:
        info = kb_sources.dir_stats_fast(8888, 1)
        assert info['supported'] == 10 and not kicked
    finally:
        kb_sources._DIR_SCAN_CACHE.pop(8888, None)
        kb_sources._DIR_SCAN_CACHE.pop(9999, None)


def test_archive_copy_skips_when_up_to_date(tmp_path, monkeypatch):
    src = tmp_path / 'a.txt'
    src.write_text('hello', encoding='utf-8')
    dest_dir = tmp_path / 'arch'
    monkeypatch.setattr(kb_sources, 'source_docs_dir', lambda sid: str(dest_dir))
    monkeypatch.setattr(kb_sources, 'is_archived', lambda p: False)
    dest = kb_sources.archive_copy(1, str(src), 'a.txt')
    assert os.path.exists(dest)

    called = []
    import shutil as _sh
    real_copy = _sh.copy2
    monkeypatch.setattr(_sh, 'copy2', lambda *a, **k: called.append(1) or real_copy(*a, **k))
    dest2 = kb_sources.archive_copy(1, str(src), 'a.txt')
    assert dest2 == dest and not called           # 大小 + mtime 一致 → 不再重复拷
    src.write_text('hello world', encoding='utf-8')   # 内容变了 → 要重新归档
    kb_sources.archive_copy(1, str(src), 'a.txt')
    assert called, '源文件更新后应重新复制'