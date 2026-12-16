# -*- coding: utf-8 -*-
"""会话持久化回归测试。

背景：SESSION_SECRET 未配置时每次启动都会生成随机密钥，Flask session cookie
验签失败，表现为「服务一重启，所有人被退出登录」。这里锁定两条行为：
1. 密钥落盘后，重复加载（模拟进程重启）必须得到同一个密钥；
2. 空/残缺的密钥文件要能自愈，且不能把坏值当密钥用。
"""
import importlib

import pytest

import auth


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    """隔离配置与数据目录，避免读到真实 data/session_secret.txt。"""
    monkeypatch.setattr(auth, '_config', {})
    monkeypatch.delenv('SESSION_SECRET', raising=False)
    monkeypatch.setenv('DB_DIR', str(tmp_path))
    return tmp_path


def test_secret_survives_restart(isolated):
    first, source_first = auth._load_session_secret()
    second, source_second = auth._load_session_secret()

    assert source_first == 'file-new'
    assert source_second == 'file'
    assert first == second
    assert len(first) == 64
    assert (isolated / 'session_secret.txt').read_text(encoding='utf-8').strip() == first


def test_env_secret_wins(monkeypatch, isolated):
    monkeypatch.setenv('SESSION_SECRET', 'x' * 40)
    secret, source = auth._load_session_secret()
    assert secret == 'x' * 40
    assert source == 'env'
    assert not (isolated / 'session_secret.txt').exists()


def test_broken_secret_file_regenerated(isolated):
    path = isolated / 'session_secret.txt'
    path.write_text('short', encoding='utf-8')

    secret, source = auth._load_session_secret()
    assert source == 'file-new'
    assert len(secret) == 64
    assert path.read_text(encoding='utf-8').strip() == secret


def test_idle_timeout_defaults_to_12_hours(monkeypatch, isolated):
    monkeypatch.delenv('PT_SESSION_IDLE_MIN', raising=False)
    assert auth._idle_timeout_seconds() == 12 * 3600


def test_idle_timeout_env_override(monkeypatch, isolated):
    monkeypatch.setenv('PT_SESSION_IDLE_MIN', '60')
    assert auth._idle_timeout_seconds() == 3600
    monkeypatch.setenv('PT_SESSION_IDLE_MIN', '0')
    assert auth._idle_timeout_seconds() == 0


def test_idle_timeout_reads_config(monkeypatch, isolated):
    monkeypatch.delenv('PT_SESSION_IDLE_MIN', raising=False)
    monkeypatch.setattr(auth, '_config', {'session_idle_minutes': 30})
    assert auth._idle_timeout_seconds() == 1800