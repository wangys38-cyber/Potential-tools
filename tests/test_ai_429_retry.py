# -*- coding: utf-8 -*-
"""免费档 429 限流的重试与「错误提示不能当内容用」的护栏。"""
import json

import pytest
import requests

from services.ai import providers
from services.ai.base import AIError, ChatMessage
from services.ai.knowledge_base import _is_llm_error_text


class FakeResp:
    """够用的 requests.Response 替身：状态码、文本、json、raise_for_status。"""

    def __init__(self, status, body):
        self.status_code = status
        self._body = body
        self.text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)

    def json(self):
        return self._body if isinstance(self._body, dict) else json.loads(self._body)

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(response=self)

    def close(self):
        pass


def _ok(content='pong'):
    return FakeResp(200, {'choices': [{'message': {'content': content}}], 'usage': {'total_tokens': 3}})


@pytest.fixture
def provider():
    return providers.OpenAICompatibleProvider({
        'api_key': 'sk-test', 'base_url': 'https://open.bigmodel.cn/api/paas/v4',
        'model': 'glm-4.7-flash',
    })


def test_429_retries_then_succeeds(monkeypatch, provider):
    calls = []

    def fake_post(url, **kwargs):
        calls.append(url)
        return FakeResp(429, {'error': {'code': '1302', 'message': 'rate limit'}}) if len(calls) == 1 else _ok()

    monkeypatch.setattr(providers.requests, 'post', fake_post)
    monkeypatch.setattr(providers.time, 'sleep', lambda s: None)

    resp = provider.chat([ChatMessage(role='user', content='ping')])
    assert resp.content == 'pong'
    assert len(calls) == 2


def test_429_gives_up_after_retries(monkeypatch, provider):
    calls = []

    def fake_post(url, **kwargs):
        calls.append(url)
        return FakeResp(429, {'error': {'code': '1302', 'message': 'rate limit'}})

    monkeypatch.setattr(providers.requests, 'post', fake_post)
    monkeypatch.setattr(providers.time, 'sleep', lambda s: None)

    with pytest.raises(AIError):
        provider.chat([ChatMessage(role='user', content='ping')], model='glm-5.3')
    assert len(calls) == 3


def test_insufficient_balance_is_not_retried(monkeypatch, provider):
    calls = []

    def fake_post(url, **kwargs):
        calls.append(url)
        return FakeResp(429, {'error': {'message': '余额不足，请充值'}})

    monkeypatch.setattr(providers.requests, 'post', fake_post)
    monkeypatch.setattr(providers.time, 'sleep', lambda s: None)

    with pytest.raises(AIError):
        provider.chat([ChatMessage(role='user', content='ping')])
    assert len(calls) == 1


def test_free_model_switches_when_overloaded(monkeypatch, provider):
    """GLM-4.7 Flash 报 1305 时，自动换同供应商的免费型号继续。"""
    calls = []

    def fake_post(url, **kwargs):
        model = kwargs.get('json', {}).get('model')
        calls.append(model)
        if model == 'glm-4.7-flash':
            return FakeResp(429, {'error': {'code': '1305', 'message': '该模型当前访问量过大'}})
        return _ok('从备用免费档返回')

    monkeypatch.setattr(providers.requests, 'post', fake_post)
    monkeypatch.setattr(providers.time, 'sleep', lambda s: None)

    resp = provider.chat([ChatMessage(role='user', content='ping')], model='glm-4.7-flash')
    assert resp.content == '从备用免费档返回'
    assert calls[0] == 'glm-4.7-flash' and calls[-1] != 'glm-4.7-flash'


def test_paid_model_does_not_switch(monkeypatch, provider):
    """付费档不参与免费档互切，避免把用户账单换到别的型号上。"""
    calls = []

    def fake_post(url, **kwargs):
        calls.append(kwargs.get('json', {}).get('model'))
        return FakeResp(429, {'error': {'code': '1305', 'message': '该模型当前访问量过大'}})

    monkeypatch.setattr(providers.requests, 'post', fake_post)
    monkeypatch.setattr(providers.time, 'sleep', lambda s: None)

    with pytest.raises(AIError):
        provider.chat([ChatMessage(role='user', content='ping')], model='glm-5.3')
    assert set(calls) == {'glm-5.3'}


def test_error_text_guard():
    assert _is_llm_error_text('模型调用超限（429），请稍后再试或检查 API 额度。')
    assert _is_llm_error_text('模型账户余额不足（429）：该模型需付费资源包')
    assert _is_llm_error_text('AI 服务未配置。')
    assert not _is_llm_error_text('CP1 在 2026-12-25 到期，剩 9 天。')
    assert not _is_llm_error_text('')