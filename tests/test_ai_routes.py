# -*- coding: utf-8 -*-
"""V12 P1-2：备用供应商与用量路由。"""
import json
from datetime import datetime

import pytest
from flask import Flask

import ai_utils
import bp_ai
from services.ai import capabilities


@pytest.fixture
def store(monkeypatch):
    data = {}
    monkeypatch.setattr(bp_ai.db, 'get_config', lambda key, default=None: data.get(key, default))
    monkeypatch.setattr(bp_ai.db, 'set_config', lambda key, value: data.__setitem__(key, value))
    monkeypatch.setattr(bp_ai.db, 'delete_config', lambda key: data.pop(key, None))
    monkeypatch.setattr(bp_ai.auth, 'get_current_user',
                        lambda: {'id': 1, 'name': 'wangys38', 'is_admin': True})
    monkeypatch.setattr(ai_utils, 'get_ai_config', lambda *a, **k: {
        'enabled': True, 'base_url': 'https://api.moonshot.cn/v1',
        'api_key': 'sk-primary', 'model': 'kimi-k3'})
    monkeypatch.setattr(capabilities, '_fallback_source',
                        lambda: dict(data.get('ai_fallback') or {}))
    return data


@pytest.fixture
def client():
    app = Flask(__name__)
    app.register_blueprint(bp_ai.bp)
    app.config['TESTING'] = True
    return app.test_client()


def test_fallback_get_empty(client, store):
    resp = client.get('/api/ai-fallback')
    body = resp.get_json()
    assert resp.status_code == 200
    assert body['status'] == 'success'
    assert body['data']['has_key'] is False
    assert len(body['data']['chain']) == 1


def test_fallback_save_encrypts_key_and_masks(client, store):
    resp = client.post('/api/ai-fallback', json={
        'base_url': 'https://api.deepseek.com/v1', 'model': '',
        'api_key': 'sk-fallback'})
    assert resp.get_json()['status'] == 'success'
    assert store['ai_fallback']['model'] == 'deepseek-v4-flash'
    assert store['ai_fallback']['api_key'] != 'sk-fallback'

    body = client.get('/api/ai-fallback').get_json()['data']
    assert body['has_key'] is True
    assert body['key_masked'].endswith('****')
    assert body['model'] == 'deepseek-v4-flash'


def test_fallback_save_without_key_rejected(client, store):
    resp = client.post('/api/ai-fallback', json={'base_url': 'https://api.deepseek.com/v1'})
    assert resp.status_code == 400
    assert 'API Key' in resp.get_json()['error']


def test_fallback_clear(client, store):
    client.post('/api/ai-fallback', json={
        'base_url': 'https://api.deepseek.com/v1', 'api_key': 'sk-x'})
    assert 'ai_fallback' in store
    resp = client.post('/api/ai-fallback', json={'base_url': ''})
    assert resp.get_json()['status'] == 'success'
    assert 'ai_fallback' not in store


def test_ai_usage_endpoint_reads_jsonl(client, store, tmp_path, monkeypatch):
    from services.ai import usage as ai_usage
    path = tmp_path / 'usage.jsonl'
    # 用量按"最近 N 天"过滤，写死日期会随系统时间漂移而落到窗口外，这里用当前时间
    now_ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    path.write_text(json.dumps({
        'ts': now_ts, 'provider': 'moonshot', 'model': 'kimi-k3',
        'ok': True, 'fallback': False, 'latency_ms': 80,
        'tokens': {'total': 12}}) + '\n', encoding='utf-8')
    monkeypatch.setattr(ai_usage, 'USAGE_PATH', str(path))
    body = client.get('/api/ai-usage?days=7').get_json()
    assert body['status'] == 'success'
    assert body['data']['totals']['calls'] == 1
