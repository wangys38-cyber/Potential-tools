# -*- coding: utf-8 -*-
"""V12 P0-3：通知配置前置校验。

覆盖：
- SMTP 三要素缺失判定；
- 飞书任务级 webhook 优先、全局兜底；
- 有收件人才要求 SMTP，只发飞书不被邮件阻塞；
- 保存任务未配置返回 409 + missing；
- allow_unconfigured 放行并写 delivery_blocked。
"""
import pytest
from flask import Flask, g

from routes import scheduler as routes
from services import notify_config


@pytest.fixture
def app():
    return Flask(__name__)


def _smtp(**overrides):
    cfg = {'smtp_host': 'smtp.example.com', 'username': 'a@b.com', 'password': 'cHc='}
    cfg.update(overrides)
    return cfg


def test_email_status_reports_each_missing_field(monkeypatch):
    monkeypatch.setattr(notify_config, 'get_config',
                        lambda key: {'smtp_host': '', 'username': 'a@b.com'} if key == 'smtp_mail_config' else {})
    status = notify_config.email_status()
    assert status['configured'] is False
    assert status['missing'] == ['smtp_host', 'password']


def test_email_status_configured(monkeypatch):
    monkeypatch.setattr(notify_config, 'get_config',
                        lambda key: _smtp() if key == 'smtp_mail_config' else {})
    assert notify_config.email_status()['configured'] is True


def test_feishu_task_webhook_beats_global(monkeypatch):
    monkeypatch.setattr(notify_config, 'get_config', lambda key: {'webhook_url': 'https://global'})
    status = notify_config.feishu_status({'feishu_webhook': 'https://task'})
    assert status['configured'] is True and status['source'] == 'task'


def test_feishu_falls_back_to_global(monkeypatch):
    monkeypatch.setattr(notify_config, 'get_config', lambda key: {'webhook_url': 'https://global'})
    status = notify_config.feishu_status({'feishu_webhook': ''})
    assert status['configured'] is True and status['source'] == 'global'


def test_feishu_unconfigured(monkeypatch):
    monkeypatch.setattr(notify_config, 'get_config', lambda key: {})
    status = notify_config.feishu_status({'feishu_webhook': '', 'feishu_notify': True})
    assert status['configured'] is False
    assert status['missing'] == ['feishu_webhook']


def test_check_task_delivery_email_only(monkeypatch):
    monkeypatch.setattr(notify_config, 'email_status',
                        lambda: {'configured': False, 'missing': ['password']})
    monkeypatch.setattr(notify_config, 'get_config', lambda key: {})
    result = notify_config.check_task_delivery({'email_recipients': ['a@b.com']})
    assert result['ok'] is False
    assert result['missing'] == ['smtp']


def test_check_task_delivery_feishu_only_not_blocked_by_smtp(monkeypatch):
    monkeypatch.setattr(notify_config, 'email_status',
                        lambda: {'configured': False, 'missing': ['password']})
    monkeypatch.setattr(notify_config, 'get_config', lambda key: {'webhook_url': 'https://global'})
    result = notify_config.check_task_delivery({'email_recipients': [], 'feishu_notify': True})
    assert result['ok'] is True


def test_check_task_delivery_missing_feishu(monkeypatch):
    monkeypatch.setattr(notify_config, 'email_status',
                        lambda: {'configured': True, 'missing': []})
    monkeypatch.setattr(notify_config, 'get_config', lambda key: {})
    result = notify_config.check_task_delivery({'email_recipients': [], 'feishu_notify': True})
    assert result['missing'] == ['feishu']


def test_create_returns_409_when_unconfigured(app, monkeypatch):
    monkeypatch.setattr(routes.notify_cfg, 'check_task_delivery', lambda task: {
        'ok': False, 'missing': ['smtp'],
        'email': {'configured': False, 'missing': ['password']},
        'feishu': {'configured': True, 'missing': []},
    })
    with app.test_request_context('/api/scheduler/tasks', method='POST',
                                  json={'type': 'daily_report', 'project_key': 'EKSANTOS',
                                        'email_recipients': ['a@b.com']}):
        g.user = {'id': 1, 'role': 'member'}
        response, code = routes.create_task()
    body = response.get_json()
    assert code == 409
    assert body['missing'] == ['smtp']
    assert body['hint'].startswith('allow_unconfigured')


def test_create_with_allow_unconfigured_marks_blocked(app, monkeypatch):
    monkeypatch.setattr(routes.notify_cfg, 'check_task_delivery', lambda task: {
        'ok': False, 'missing': ['smtp'],
        'email': {'configured': False, 'missing': ['password']},
        'feishu': {'configured': True, 'missing': []},
    })
    captured = {}
    monkeypatch.setattr(routes.sched, 'create_task',
                        lambda **kwargs: captured.update(kwargs) or {'id': 't1', 'owner_id': 1})
    with app.test_request_context('/api/scheduler/tasks', method='POST',
                                  json={'type': 'daily_report', 'project_key': 'EKSANTOS',
                                        'email_recipients': ['a@b.com'],
                                        'allow_unconfigured': True}):
        g.user = {'id': 1, 'role': 'member'}
        response = routes.create_task()
    assert response.status_code == 200
    assert captured['delivery_blocked'] == ['smtp']

