# -*- coding: utf-8 -*-
"""V12 P1-2：AI 多供应商降级与用量台账。"""
import json
from datetime import datetime

import pytest

import ai_utils
from services.ai import capabilities
from services.ai import usage as ai_usage


class _Resp:
    def __init__(self, status, body=None):
        self.status_code = status
        self.text = json.dumps(body or {})
        self._body = body or {}

    def json(self):
        return self._body


def _ok(content='备用回答'):
    return _Resp(200, {'choices': [{'message': {'content': content}}],
                       'usage': {'prompt_tokens': 10, 'completion_tokens': 5, 'total_tokens': 15}})


@pytest.fixture
def primary(monkeypatch):
    monkeypatch.setattr(ai_utils, 'get_ai_config', lambda *a, **k: {
        'enabled': True, 'base_url': 'https://api.moonshot.cn/v1',
        'api_key': 'sk-primary', 'model': 'kimi-k3'})
    monkeypatch.setattr(capabilities, '_fallback_source', lambda: {
        'base_url': 'https://api.deepseek.com/v1', 'api_key': 'sk-fallback',
        'model': 'deepseek-v4-flash'})


@pytest.fixture
def usage_file(tmp_path, monkeypatch):
    path = tmp_path / 'ai_usage.jsonl'
    monkeypatch.setattr(ai_utils, '_USAGE_PATH', str(path))
    return path


def test_resolve_chain_primary_only(monkeypatch):
    monkeypatch.setattr(capabilities, '_fallback_source', lambda: {})
    chain = capabilities.resolve_chain({
        'base_url': 'https://api.deepseek.com/v1', 'api_key': 'k', 'model': 'deepseek-v4-flash'})
    assert len(chain) == 1
    assert chain[0]['role'] == 'primary'
    assert chain[0]['provider'] == 'deepseek'


def test_resolve_chain_skips_duplicate(monkeypatch):
    monkeypatch.setattr(capabilities, '_fallback_source', lambda: {
        'base_url': 'https://api.deepseek.com/v1', 'api_key': 'k2', 'model': 'deepseek-v4-flash'})
    chain = capabilities.resolve_chain({
        'base_url': 'https://api.deepseek.com/v1', 'api_key': 'k', 'model': 'deepseek-v4-flash'})
    assert len(chain) == 1


def test_resolve_chain_appends_fallback(monkeypatch):
    monkeypatch.setattr(capabilities, '_fallback_source', lambda: {
        'base_url': 'https://api.deepseek.com/v1', 'api_key': 'k2', 'model': ''})
    chain = capabilities.resolve_chain({
        'base_url': 'https://api.moonshot.cn/v1', 'api_key': 'k', 'model': 'kimi-k3'})
    assert len(chain) == 2
    assert chain[1]['role'] == 'fallback'
    assert chain[1]['model'] == 'deepseek-v4-flash'


def test_call_ai_switches_on_500(primary, usage_file, monkeypatch):
    calls = []

    def fake_post(url, **kwargs):
        calls.append(url)
        if len(calls) == 1:
            return _Resp(503, {'error': 'upstream'})
        return _ok()

    monkeypatch.setattr(ai_utils.requests, 'post', fake_post)
    assert ai_utils.call_ai([{'role': 'user', 'content': 'hi'}]) == '备用回答'
    assert len(calls) == 2
    rows = [json.loads(x) for x in usage_file.read_text(encoding='utf-8').splitlines()]
    assert rows[0]['ok'] is False and rows[1]['fallback'] is True
    assert rows[1]['tokens']['total'] == 15


def test_call_ai_does_not_switch_on_400(primary, usage_file, monkeypatch):
    calls = []

    def fake_post(url, **kwargs):
        calls.append(url)
        return _Resp(400, {'error': 'bad request'})

    monkeypatch.setattr(ai_utils.requests, 'post', fake_post)
    with pytest.raises(RuntimeError):
        ai_utils.call_ai([{'role': 'user', 'content': 'hi'}])
    assert len(calls) == 1


def test_call_ai_switches_on_429(primary, usage_file, monkeypatch):
    calls = []

    def fake_post(url, **kwargs):
        calls.append(url)
        if len(calls) == 1:
            return _Resp(429, {'error': 'rate limited'})
        return _ok('ok-after-429')

    monkeypatch.setattr(ai_utils.requests, 'post', fake_post)
    assert ai_utils.call_ai([{'role': 'user', 'content': 'hi'}]) == 'ok-after-429'
    assert len(calls) == 2


def test_usage_summary_aggregates(tmp_path, monkeypatch):
    path = tmp_path / 'usage.jsonl'
    monkeypatch.setattr(ai_usage, 'USAGE_PATH', str(path))
    # 统计窗口是"最近 N 天"，写死日期会随系统时间漂移落到窗口外，用当天时间
    today = datetime.now().strftime('%Y-%m-%d')
    rows = [
        {'ts': f'{today} 10:00:00', 'provider': 'moonshot', 'model': 'kimi-k3',
         'ok': True, 'fallback': False, 'latency_ms': 100, 'tokens': {'total': 10}},
        {'ts': f'{today} 10:01:00', 'provider': 'moonshot', 'model': 'kimi-k3',
         'ok': False, 'fallback': False, 'latency_ms': 300, 'tokens': {'total': 0}},
        {'ts': f'{today} 10:02:00', 'provider': 'deepseek', 'model': 'deepseek-v4-flash',
         'ok': True, 'fallback': True, 'latency_ms': 200, 'tokens': {'total': 20}},
    ]
    path.write_text('\n'.join(json.dumps(r) for r in rows) + '\n', encoding='utf-8')
    result = ai_usage.summary(7)
    assert result['totals']['calls'] == 3
    assert result['totals']['fallback'] == 1
    assert result['totals']['tokens'] == 30
    assert result['providers'][0]['model'] == 'kimi-k3'
