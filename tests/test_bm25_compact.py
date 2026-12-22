# -*- coding: utf-8 -*-
"""v13.3.38 内存优化回归：BM25 紧凑倒排索引 + 缓存签名不再整表取 id/正文。"""
import os
import pickle
import sqlite3
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

from services.ai import knowledge_base as kb  # noqa: E402


def _naive_bm25_search(index: "kb.SimpleBM25", documents, query, top_k=20):
    """旧实现的公式：逐文档 Counter 词频打分，用来做等价性对照。"""
    q = index._tokenize(query)
    scores = []
    for i, d in enumerate(documents):
        toks = index._tokenize(d)
        if not toks:
            continue
        tf = Counter(toks)
        dl = len(toks)
        score = 0.0
        for t in q:
            f = tf.get(t)
            if not f:
                continue
            df = sum(1 for x in documents if t in index._tokenize(x))
            N = len(documents)
            idf = __import__('math').log(1 + (N - df + 0.5) / (df + 0.5))
            score += idf * (f * (index.k1 + 1)) / (f + index.k1 * (1 - index.b + index.b * dl / max(index.avgdl, 1)))
        if score > 0:
            scores.append((score, i))
    scores.sort(reverse=True)
    return scores[:top_k]


DOCS = [
    '【文档：Santos 稳定性周报】本周新增 3 个 Blocker，续航和死机问题待解决。',
    '【文档：Arceau Lite feature list】支持 NFC 支付、血氧、语音播报和 5ATM 防水。',
    '【文档：Pasha NFC 认证进度】TTIA 认证材料已提交，Fidesmo SDK 联调中。',
    '【文档：Qira 多语言适配】新增日语、韩语、西班牙语，待翻译文案 120 条。',
    '【文档：OTA 部署】Campaign 分阶段灰度 5% -> 20% -> 100%。',
    '',
]


def test_simple_bm25_matches_naive_reference():
    idx = kb.SimpleBM25(DOCS)
    assert idx.n_docs == len(DOCS)
    # 紧凑数组的类型与上限保护
    assert idx.post_docs.dtype.name == 'uint32'
    assert idx.post_tfs.dtype.name == 'uint16'
    for q in ['Santos 稳定性问题', 'Arceau Lite feature list', 'NFC 认证 进度', 'Qira 多语言', '不存在的词xyz']:
        new = idx.search(q)
        old = _naive_bm25_search(idx, DOCS, q)
        assert [i for _, i in new] == [i for _, i in old]
        for (ns, ni), (os_, oi) in zip(new, old):
            assert ni == oi and abs(ns - os_) < 1e-3
    assert idx.search('') == []
    assert idx.search('完全不沾边的查询词') == []


def test_simple_bm25_pickle_roundtrip_and_empty_input():
    assert kb.SimpleBM25([]).search('任意') == []
    idx = kb.SimpleBM25([None, 123, 'NFC 认证'])
    assert idx.search('NFC') != []
    idx2 = pickle.loads(pickle.dumps(kb.SimpleBM25(DOCS), protocol=4))
    for q in ['Santos 稳定性', 'NFC 认证']:
        assert idx2.search(q) == kb.SimpleBM25(DOCS).search(q)
    # 序列化体积应远小于旧版（旧格式约 39MB；这里 6 条文档只是冒烟检查）
    assert len(pickle.dumps(idx2, protocol=4)) < 200_000


def test_collection_ids_fast_reads_sqlite_in_rowid_order(tmp_path):
    inst = object.__new__(kb.KnowledgeBase)
    inst.db_path = str(tmp_path)
    db = tmp_path / 'chroma.sqlite3'
    con = sqlite3.connect(str(db))
    con.execute('create table embeddings (id integer primary key, embedding_id text)')
    con.executemany('insert into embeddings (embedding_id) values (?)', [('a',), ('b',), ('c',)])
    con.commit()
    con.close()

    class _Boom:
        def get(self, **kw):
            raise AssertionError('sqlite 可用时不应调用 chroma get')

    inst._collection = _Boom()
    assert inst._collection_ids_fast() == ['a', 'b', 'c']


def test_collection_ids_fast_falls_back_to_chroma(tmp_path):
    inst = object.__new__(kb.KnowledgeBase)
    inst.db_path = str(tmp_path)  # 没有 chroma.sqlite3

    class _Col:
        def get(self, include=None):
            assert include == []
            return {'ids': ['x', 'y']}

    inst._collection = _Col()
    assert inst._collection_ids_fast() == ['x', 'y']


class _FakeCollection:
    def __init__(self, docs):
        self._docs = docs
        self._ids = ['d%d' % i for i in range(len(docs))]
        self._metas = [{'doc_id': 'd%d' % i, 'title': 't%d' % i, 'category': '其他'}
                       for i in range(len(docs))]
        self.doc_calls = 0

    def get(self, include=None, where=None, ids=None):
        if where is not None:   # delete_document 按 doc_id 查 id
            want = where.get('doc_id')
            return {'ids': [i for i, m in zip(self._ids, self._metas) if m.get('doc_id') == want]}
        assert 'documents' in (include or []), '签名字段应走 sqlite，不应向 chroma 要 ids/全文'
        self.doc_calls += 1
        return {'ids': list(self._ids), 'documents': list(self._docs),
                'metadatas': [dict(m) for m in self._metas]}

    def delete(self, ids=None):
        self.deleted = list(ids or [])


def _new_kb(tmp_path, docs):
    import threading
    inst = object.__new__(kb.KnowledgeBase)
    inst.db_path = str(tmp_path)
    inst.user_id = 1
    inst._collection = _FakeCollection(docs)
    inst._bm25 = None
    inst._docs_cache = None
    inst._chunks_cache = None
    inst._chunks_lock = threading.Lock()
    return inst


def test_chunks_snapshot_cached_and_reused(tmp_path):
    """整库快照只取一次：第二次直接命中内存，不再 collection.get。"""
    inst = _new_kb(tmp_path, DOCS)
    a = inst._get_all_chunks()
    b = inst._get_all_chunks()
    assert a is b and inst._collection.doc_calls == 1
    assert len(a['ids']) == len(DOCS) and a['documents'] == DOCS
    inst._chunks_cache = None   # 失效后重新取
    c = inst._get_all_chunks()
    assert c is not a and inst._collection.doc_calls == 2


def test_delete_document_invalidates_chunks_cache(tmp_path):
    inst = _new_kb(tmp_path, DOCS)
    inst._get_all_chunks()
    assert inst._chunks_cache is not None
    assert inst.delete_document('d0') is True
    assert inst._chunks_cache is None and inst._bm25 is None
    assert inst._collection.deleted == ['d0']


def test_add_document_invalidates_chunks_cache(tmp_path, monkeypatch):
    inst = _new_kb(tmp_path, DOCS)
    inst._get_all_chunks()
    inst.list_documents = lambda: []
    monkeypatch.setattr(kb, 'get_embedding_func', lambda: (lambda texts: [[0.1] * 4 for _ in texts]))
    upserted = []
    inst._collection.upsert = lambda **kw: upserted.append(kw)
    ok = inst.add_document('new_doc', 'NFC 设计文档', 'NFC 天线设计与认证测试记录。' * 5)
    assert ok is True and upserted
    assert inst._chunks_cache is None and inst._bm25 is None


def test_query_reuses_chunks_snapshot(tmp_path):
    """连续两次 query 只向 chroma 取一次全库（旧版每次都整表 get）。"""
    inst = _new_kb(tmp_path, DOCS)
    col = inst._collection
    col.query = lambda **kw: {
        'documents': [[DOCS[1], DOCS[2]]], 'metadatas': [[col._metas[1], col._metas[2]]],
        'ids': [[col._ids[1], col._ids[2]]], 'distances': [[0.1, 0.2]],
    }
    inst._bm25 = kb.SimpleBM25(DOCS)
    r1 = inst.query('Arceau Lite NFC 认证', top_k=3)
    r2 = inst.query('Pasha NFC 认证进度', top_k=3)
    assert r1 and r2
    assert col.doc_calls == 1, '第二次查询应直接用内存快照'


def test_rebuild_bm25_cache_hit_does_not_fetch_documents(tmp_path):
    docs = list(DOCS)
    inst = _new_kb(tmp_path, docs)
    # 造 sqlite 让 fast 路径工作
    con = sqlite3.connect(str(tmp_path / 'chroma.sqlite3'))
    con.execute('create table embeddings (id integer primary key, embedding_id text)')
    con.executemany('insert into embeddings (embedding_id) values (?)', [('d%d' % i,) for i in range(len(docs))])
    con.commit()
    con.close()
    ids = inst._collection_ids_fast()
    sig = inst._bm25_sig({'ids': ids})
    with open(tmp_path / 'bm25_cache_v2.pkl', 'wb') as f:
        pickle.dump({'sig': sig, 'index': kb.SimpleBM25(docs)}, f, protocol=4)
    (tmp_path / 'bm25_cache.pkl').write_bytes(b'old')

    inst._rebuild_bm25()
    assert inst._bm25 is not None
    assert inst._collection.doc_calls == 0, '缓存命中时不该再取 18580 条正文'
    assert inst._bm25.search('NFC 认证')[0][1] == kb.SimpleBM25(docs).search('NFC 认证')[0][1]
    # 旧格式缓存文件保留/清理由重建分支处理，命中分支不动它，也不影响结果


def test_rebuild_bm25_miss_builds_v2_cache_and_drops_old(tmp_path):
    docs = list(DOCS)
    inst = _new_kb(tmp_path, docs)
    con = sqlite3.connect(str(tmp_path / 'chroma.sqlite3'))
    con.execute('create table embeddings (id integer primary key, embedding_id text)')
    con.executemany('insert into embeddings (embedding_id) values (?)', [('d%d' % i,) for i in range(len(docs))])
    con.commit()
    con.close()
    old_cache = tmp_path / 'bm25_cache.pkl'
    old_cache.write_bytes(b'old-format')

    inst._rebuild_bm25()
    assert inst._collection.doc_calls == 1
    assert inst._bm25 is not None and inst._bm25.search('Qira 多语言') != []
    assert (tmp_path / 'bm25_cache_v2.pkl').is_file()
    assert not old_cache.exists(), '旧格式缓存应被清理'
    with open(tmp_path / 'bm25_cache_v2.pkl', 'rb') as f:
        payload = pickle.load(f)
    assert payload['sig'] == inst._bm25_sig({'ids': inst._collection_ids_fast()})
    assert isinstance(payload['index'], kb.SimpleBM25)

    # 第二次（新实例）应直接命中缓存，不再取正文
    inst2 = _new_kb(tmp_path, docs)
    inst2._rebuild_bm25()
    assert inst2._collection.doc_calls == 0
    assert inst2._bm25 is not None


def test_rebuild_bm25_cache_mismatch_rebuilds(tmp_path):
    docs = list(DOCS)
    inst = _new_kb(tmp_path, docs)
    con = sqlite3.connect(str(tmp_path / 'chroma.sqlite3'))
    con.execute('create table embeddings (id integer primary key, embedding_id text)')
    con.executemany('insert into embeddings (embedding_id) values (?)', [('d%d' % i,) for i in range(len(docs))])
    con.commit()
    con.close()
    with open(tmp_path / 'bm25_cache_v2.pkl', 'wb') as f:
        pickle.dump({'sig': 'stale', 'index': kb.SimpleBM25(['旧内容'])} , f, protocol=4)
    inst._rebuild_bm25()
    assert inst._collection.doc_calls == 1
    assert inst._bm25.n_docs == len(docs)