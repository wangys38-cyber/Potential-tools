# -*- coding: utf-8 -*-
"""v13.3.37 内存优化回归：Embedding 走 ONNX int8（不再 import torch）、闲时释放 embedding / SenseVoice。"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

from services.ai import knowledge_base as kb  # noqa: E402
from services import speech  # noqa: E402


@pytest.fixture(autouse=True)
def _keep_state():
    emb, last = kb._embedding_model, kb._KB_LAST_USE
    sv, sv_last = speech._sv_model, speech._SV_LAST_USE
    yield
    kb._embedding_model = emb
    kb._KB_LAST_USE = last
    speech._sv_model = sv
    speech._SV_LAST_USE = sv_last


def test_no_torch_import_at_module_level():
    """模块顶部不能再 import torch：torch 一进来就多开 30+ 线程、常驻近 1GB。"""
    import re
    src = open('services/ai/knowledge_base.py', encoding='utf-8').read()
    head = src.split('def get_embedding_func', 1)[0]
    assert not re.search(r'(?m)^\s*(?:import torch|from torch\b)', head)


def test_get_embedding_func_prefers_onnx(monkeypatch):
    sentinel = object()
    monkeypatch.setattr(kb, '_embedding_model', None)
    monkeypatch.setattr(kb, '_build_onnx_embedder', lambda: sentinel)
    monkeypatch.setattr(kb, '_ONNX_EMBED_ENGINE', 'onnx')
    assert kb.get_embedding_func() is sentinel
    assert kb._embedding_model is sentinel


def test_get_embedding_func_falls_back_to_sentence_transformers(monkeypatch):
    """ONNX 模型缺失时仍能回退旧的 sentence-transformers 路径（不抛异常）。"""
    import types
    calls = []

    class FakeST:
        def __init__(self, name, **kw):
            calls.append(name)

        def encode(self, texts, **kw):
            import numpy as np
            return np.array([[0.0, 1.0] for _ in texts], dtype='float32')

    fake_mod = types.ModuleType('sentence_transformers')
    fake_mod.SentenceTransformer = FakeST
    monkeypatch.setitem(sys.modules, 'sentence_transformers', fake_mod)
    monkeypatch.setattr(kb, '_embedding_model', None)
    monkeypatch.setattr(kb, '_build_onnx_embedder', lambda: None)
    fn = kb.get_embedding_func()
    assert callable(fn) and fn(['你好']) == [[0.0, 1.0]]
    assert calls and 'bge-large-zh-v1.5' in calls[0]


def test_onnx_embedder_works_when_model_present():
    """本机有 ONNX 模型时：输出 1024 维、已归一化；没有模型（CI/新机器）就跳过。"""
    if not kb._ONNX_EMBED_DIR or not os.path.isdir(kb._ONNX_EMBED_DIR):
        pytest.skip('ONNX embedding 模型未安装')
    emb = kb._OnnxBgEmbedder(kb._ONNX_EMBED_DIR, threads=2)
    vecs = emb(['Santos 最近有哪些 Blocker', 'Arceau Lite 的 feature list'])
    assert len(vecs) == 2 and len(vecs[0]) == 1024
    norm = sum(x * x for x in vecs[0]) ** 0.5
    assert abs(norm - 1.0) < 1e-3
    # 同义/同项目文本相似度明显高于无关文本
    dot = lambda a, b: sum(x * y for x, y in zip(a, b))
    v = emb(['Santos 最近有哪些 Blocker', 'Santos 有哪些未解决的 Blocker', '今天天气怎么样'])
    assert dot(v[0], v[1]) > dot(v[0], v[2])


def test_trim_working_set_is_safe():
    kb.trim_working_set()   # 不抛异常即可（非 Windows 为空操作）


def test_speech_idle_release_frees_model():
    speech._sv_model = object()
    speech._SV_LAST_USE = time.time()
    assert speech.release_idle(idle_seconds=1800) is False
    assert speech._sv_model is not None
    speech._SV_LAST_USE = time.time() - 7200
    assert speech.release_idle(idle_seconds=1800) is True
    assert speech._sv_model is None
    assert speech.release_idle(idle_seconds=1800) is False   # 幂等


def test_speech_warm_endpoint_and_frontend_trigger(monkeypatch):
    import app as app_mod
    called = []
    monkeypatch.setattr(speech, 'warmup_async', lambda: called.append(1))
    a = app_mod.app
    a.config['TESTING'] = True
    c = a.test_client()
    with c.session_transaction() as s:
        tok = 'mem-test-token'
        s['user_id'] = 1
        s['user_name'] = 'smoke'
        s['last_activity'] = time.time()
        s['_csrf_token'] = tok
    r = c.post('/knowledge-base/api/speech-warm', headers={'X-CSRF-Token': tok})
    assert r.status_code == 200 and r.get_json()['status'] == 'success'
    assert called == [1]
    with open('templates/knowledge_base.html', encoding='utf-8') as f:
        html = f.read()
    assert '/knowledge-base/api/speech-warm' in html