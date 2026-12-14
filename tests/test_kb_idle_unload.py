# -*- coding: utf-8 -*-
"""知识库模型空闲释放：只释放真正用过的模型，未到阈值不动。"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

from services.ai import knowledge_base as kb  # noqa: E402


@pytest.fixture(autouse=True)
def _keep_models():
    """测试会改全局模型状态，结束后还原，避免影响同进程其它用例。"""
    emb, rrk, last, disabled = kb._embedding_model, kb._rerank_model, kb._KB_LAST_USE, kb._RERANK_DISABLED
    yield
    kb._embedding_model = emb
    kb._rerank_model = rrk
    kb._KB_LAST_USE = last
    kb._RERANK_DISABLED = disabled


def test_idle_releases_both_models():
    kb._embedding_model = lambda texts: []
    kb._rerank_model = object()
    kb._KB_LAST_USE = time.time() - 7200

    released = kb.release_idle_models(idle_seconds=3600)

    assert set(released) == {"embedding", "reranker"}
    assert kb._embedding_model is None
    assert kb._rerank_model is None


def test_recent_use_keeps_models():
    sentinel = lambda texts: []
    kb._embedding_model = sentinel
    kb._rerank_model = object()
    kb._KB_LAST_USE = time.time()

    assert kb.release_idle_models(idle_seconds=3600) == []
    assert kb._embedding_model is sentinel


def test_touch_model_use_resets_clock():
    kb._KB_LAST_USE = time.time() - 7200
    kb.touch_model_use()
    assert time.time() - kb._KB_LAST_USE < 5


def test_release_is_idempotent_when_nothing_loaded():
    kb._embedding_model = None
    kb._rerank_model = None
    kb._KB_LAST_USE = time.time() - 7200
    assert kb.release_idle_models(idle_seconds=3600) == []


def test_release_resets_rerank_disabled_flag():
    kb._embedding_model = lambda texts: []
    kb._rerank_model = None
    kb._RERANK_DISABLED = True
    kb._KB_LAST_USE = time.time() - 7200

    kb.release_idle_models(idle_seconds=3600)
    assert kb._RERANK_DISABLED is False