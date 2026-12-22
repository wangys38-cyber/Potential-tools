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
    wm = speech._model
    yield
    kb._embedding_model = emb
    kb._KB_LAST_USE = last
    speech._sv_model = sv
    speech._SV_LAST_USE = sv_last
    speech._model = wm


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


# ===== v13.4.2 运存优化 =====

def test_idle_thresholds_trimmed_to_15min():
    """闲时模型 15 分钟就还内存（原 30 分钟），下次使用自动重载。"""
    assert kb.KB_IDLE_UNLOAD_SECONDS <= 900
    assert speech.SENSEVOICE_IDLE_UNLOAD_SECONDS <= 900


def test_release_idle_also_releases_whisper_model():
    """faster-whisper 兜底模型同样要能空闲释放（之前只释放 SenseVoice）。"""
    speech._sv_model = None
    speech._model = object()
    speech._SV_LAST_USE = time.time() - 7200
    assert speech.release_idle(idle_seconds=1800) is True
    assert speech._model is None
    assert speech.release_idle(idle_seconds=1800) is False


def test_startup_does_not_preload_speech_model():
    """启动时不预加载语音识别模型（点麦克风才预热），不用语音就不占这份内存。"""
    src = open('app.py', encoding='utf-8').read()
    assert '_speech.warmup()' not in src
    # 点麦克风时的按需预热入口仍在
    kb_src = open('routes/knowledge_base.py', encoding='utf-8').read()
    assert 'speech_svc.warmup_async()' in kb_src


def test_trim_working_set_calls_heapmin_safely(monkeypatch):
    """trim_working_set 不抛异常，且会尝试 heapmin（Windows）。"""
    import types
    called = []
    fake = types.ModuleType('msvcrt')
    fake.heapmin = lambda: called.append(1)
    monkeypatch.setitem(sys.modules, 'msvcrt', fake)
    kb.trim_working_set()
    if os.name == 'nt':
        assert called == [1]


def test_desktop_webview_memory_flags():
    """悬浮窗 WebView2 启动参数带省内存开关 + 低内存模式。"""
    src = open('desktop_assistant.py', encoding='utf-8').read()
    assert '--renderer-process-limit=1' in src
    assert '--disable-gpu' in src and '--in-process-gpu' in src
    assert '--js-flags=--max-old-space-size=64' in src
    assert 'CoreWebView2MemoryUsageTargetLevel' in src
    assert 'def _trim_own_working_set' in src