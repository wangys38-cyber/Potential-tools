# -*- coding: utf-8 -*-
"""v13.3.39 检索提速回归：整库 chunk 快照缓存、全局缓存有上限。"""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

from services.ai import knowledge_base as kb  # noqa: E402

DOCS = [
    '【文档：NFC 设计规范】【分类：设计】NFC 天线设计与认证测试记录。',
    '【文档：Santos 稳定性周报】【分类：CR数据】本周新增 3 个 Blocker，续航问题待解决。',
    '【文档：Arceau Lite feature list】支持 NFC 支付、血氧、语音播报和 5ATM 防水。',
]


@pytest.fixture(autouse=True)
def _keep_caches():
    ans = dict(kb._answer_cache)
    emb = dict(kb._embedding_cache)
    yield
    kb._answer_cache.clear()
    kb._answer_cache.update(ans)
    kb._embedding_cache.clear()
    kb._embedding_cache.update(emb)


class _Col:
    def __init__(self, docs):
        self._ids = ['d%d' % i for i in range(len(docs))]
        self._metas = [{'doc_id': 'd%d' % i, 'title': 't%d' % i, 'category': '其他'} for i in range(len(docs))]
        self._docs = docs
        self.get_calls = 0

    def get(self, include=None, where=None, ids=None):
        self.get_calls += 1
        return {'ids': list(self._ids), 'documents': list(self._docs),
                'metadatas': [dict(m) for m in self._metas]}

    def query(self, **kw):
        return {'documents': [[self._docs[0]]], 'metadatas': [[dict(self._metas[0])]],
                'ids': [[self._ids[0]]], 'distances': [[0.1]]}


def _kb(tmp_path):
    inst = object.__new__(kb.KnowledgeBase)
    inst.db_path = str(tmp_path)
    inst.user_id = 1
    inst._collection = _Col(DOCS)
    inst._bm25 = kb.SimpleBM25(DOCS)
    inst._docs_cache = None
    inst._chunks_cache = None
    inst._chunks_lock = threading.Lock()
    return inst


def test_answer_cache_is_capped_and_evicts_oldest():
    kb._answer_cache.clear()
    for i in range(kb._ANSWER_CACHE_MAX + 5):
        kb._put_answer_cache('k%03d' % i, {'answer': 'a', 'timestamp': i})
    assert len(kb._answer_cache) == kb._ANSWER_CACHE_MAX
    assert 'k000' not in kb._answer_cache and 'k004' not in kb._answer_cache
    assert 'k%03d' % (kb._ANSWER_CACHE_MAX + 4) in kb._answer_cache


def test_embedding_cache_is_capped(tmp_path, monkeypatch):
    inst = _kb(tmp_path)
    kb._embedding_cache.clear()
    kb._embedding_cache.update({'old%d' % i: [[9.0]] for i in range(kb._EMBEDDING_CACHE_MAX + 1)})
    monkeypatch.setattr(kb, 'get_embedding_func', lambda: (lambda texts: [[0.1] * 4 for _ in texts]))
    res = inst.query('NFC 天线设计', top_k=2)
    assert len(kb._embedding_cache) <= kb._EMBEDDING_CACHE_MAX
    assert 'old0' not in kb._embedding_cache
    assert isinstance(res, list)


def test_query_second_call_is_served_from_snapshot(tmp_path, monkeypatch):
    inst = _kb(tmp_path)
    monkeypatch.setattr(kb, 'get_embedding_func', lambda: (lambda texts: [[0.1] * 4 for _ in texts]))
    assert inst.query('NFC 天线设计', top_k=2)
    assert inst._collection.get_calls == 1
    assert inst.query('Arceau Lite 防水', top_k=2) is not None
    assert inst._collection.get_calls == 1, '第二次检索不应再整表 get'