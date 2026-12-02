# -*- coding: utf-8 -*-
"""OneDrive 云盘集成回归：token 加密存储，状态接口不泄露 token。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from services import onedrive


def test_status_never_exposes_tokens(monkeypatch):
    records = {}
    monkeypatch.setattr(onedrive, '_load_record', lambda uid: records.get(uid, {}))
    monkeypatch.setattr(onedrive, '_save_record', lambda uid, rec: records.__setitem__(uid, rec))
    monkeypatch.setattr(onedrive, '_account_info', lambda token: ('Alice', 'alice@example.com'))
    onedrive.save_tokens(7, {'access_token': 'raw-access', 'refresh_token': 'raw-refresh',
                             'expires_in': 3600})
    status = onedrive.get_status(7)
    assert status['bound'] is True
    assert status['account_name'] == 'Alice'
    assert 'raw-access' not in str(status)
    assert 'raw-refresh' not in str(status)
    assert 'access_token' not in status


def test_tokens_are_encrypted_at_rest(monkeypatch):
    records = {}
    monkeypatch.setattr(onedrive, '_load_record', lambda uid: records.get(uid, {}))
    monkeypatch.setattr(onedrive, '_save_record', lambda uid, rec: records.__setitem__(uid, rec))
    monkeypatch.setattr(onedrive, '_account_info', lambda token: ('', ''))
    onedrive.save_tokens(1, {'access_token': 'raw-access', 'refresh_token': 'raw-refresh',
                             'expires_in': 3600})
    assert records[1]['access_token'] != 'raw-access'
    assert records[1]['refresh_token'] != 'raw-refresh'


def test_placeholder_credentials_are_not_considered_configured(monkeypatch):
    monkeypatch.setattr(onedrive, 'CLIENT_ID', 'xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx')
    monkeypatch.setattr(onedrive, 'CLIENT_SECRET', 'your_secret_here')
    monkeypatch.setattr(onedrive, 'REDIRECT_URI', 'http://localhost:5000/knowledge-base/onedrive/callback')
    assert onedrive.is_configured() is False


def test_local_folder_fallback_copies_file(tmp_path, monkeypatch):
    monkeypatch.setattr(onedrive, 'LOCAL_DIR_OVERRIDE', str(tmp_path))
    monkeypatch.setattr(onedrive, '_load_record', lambda uid: {})
    monkeypatch.setattr(onedrive, 'get_valid_token', lambda uid: None)
    source = tmp_path / 'source.txt'
    source.write_text('hello', encoding='utf-8')
    assert onedrive.is_backup_available(1) is True
    assert onedrive.get_status(1)['mode'] == 'local'
    result = onedrive.upload_file(1, str(source), 'backup.txt')
    target = tmp_path / 'Potential-tools-KB' / 'backup.txt'
    assert result == 'local:' + str(target)
    assert target.read_text(encoding='utf-8') == 'hello'


def test_unbind_removes_record(monkeypatch):
    records = {1: {'access_token': 'x'}}
    monkeypatch.setattr(onedrive, '_token_key', lambda uid: 'k%s' % uid)
    removed = []
    monkeypatch.setattr(onedrive, 'delete_config', lambda key: removed.append(key))
    onedrive.unbind(1)
    assert removed == ['k1']
