# -*- coding: utf-8 -*-
"""OneDrive 云盘集成 - Microsoft Graph API。

配置方式（Azure Portal → Microsoft Entra ID → 应用注册）：
- 环境变量 ONEDRIVE_CLIENT_ID
- 环境变量 ONEDRIVE_CLIENT_SECRET
- 回调地址默认 http://localhost:5000/knowledge-base/onedrive/callback
  线上部署请设置 ONEDRIVE_REDIRECT_URI
"""
import glob
import logging
import os
import shutil
import time
from datetime import datetime
from urllib.parse import quote, urlencode

import requests

from crypto_utils import decrypt, encrypt
from db.config import delete_config, get_config, set_config

logger = logging.getLogger(__name__)

CLIENT_ID = os.environ.get('ONEDRIVE_CLIENT_ID', '').strip()
CLIENT_SECRET = os.environ.get('ONEDRIVE_CLIENT_SECRET', '').strip()
REDIRECT_URI = os.environ.get(
    'ONEDRIVE_REDIRECT_URI',
    'http://localhost:5000/knowledge-base/onedrive/callback',
).strip()
AUTHORITY = 'https://login.microsoftonline.com/common'
GRAPH_BASE = 'https://graph.microsoft.com/v1.0'
SCOPES = 'offline_access Files.ReadWrite.All User.Read'
FOLDER = os.environ.get('ONEDRIVE_FOLDER', 'Potential-tools-KB').strip() or 'Potential-tools-KB'
LOCAL_DIR_OVERRIDE = os.environ.get('ONEDRIVE_LOCAL_DIR', '').strip()


def get_local_root():
    """本机 OneDrive 同步目录；没有桌面客户端时返回空字符串。

    优先 ONEDRIVE_LOCAL_DIR，其次 OneDrive / OneDriveCommercial 环境变量，
    最后探测用户目录下的 OneDrive* 文件夹。
    """
    if LOCAL_DIR_OVERRIDE:
        return LOCAL_DIR_OVERRIDE if os.path.isdir(LOCAL_DIR_OVERRIDE) else ''
    for key in ('OneDrive', 'OneDriveCommercial', 'OneDriveConsumer'):
        value = os.environ.get(key, '').strip()
        if value and os.path.isdir(value):
            return value
    home = os.path.expanduser('~')
    for path in sorted(glob.glob(os.path.join(home, 'OneDrive*'))):
        if os.path.isdir(path):
            return path
    return ''


def get_local_folder(folder=None):
    root = get_local_root()
    if not root:
        return ''
    return os.path.join(root, (folder or FOLDER).strip() or FOLDER)


def is_backup_available(user_id):
    """OAuth 已绑定，或本机存在 OneDrive 同步目录，都视为可备份。"""
    record = _load_record(user_id)
    if record.get('access_token') or record.get('refresh_token'):
        return True
    return bool(get_local_root())


def backup_mode(user_id):
    record = _load_record(user_id)
    if record.get('access_token') or record.get('refresh_token'):
        return 'oauth'
    return 'local' if get_local_root() else 'none'


def _safe_remote_name(remote_name):
    return os.path.basename(str(remote_name or '').replace('\\', '/')) or 'untitled'


def is_configured():
    """OAuth 应用是否已配置（仅检查服务端环境变量）。"""
    def _real(value):
        text = str(value or '').strip()
        low = text.lower()
        return bool(text) and 'xxxx' not in low and 'your_' not in low and 'change_me' not in low
    return bool(_real(CLIENT_ID) and _real(CLIENT_SECRET) and _real(REDIRECT_URI))


def _token_key(user_id):
    return 'onedrive_token_%s' % int(user_id or 1)


def _load_record(user_id):
    value = get_config(_token_key(user_id), {})
    return value if isinstance(value, dict) else {}


def _save_record(user_id, record):
    set_config(_token_key(user_id), record)


def get_auth_url(state=''):
    """获取 OAuth 授权 URL；未配置应用时返回空字符串。"""
    if not is_configured():
        return ''
    params = {
        'client_id': CLIENT_ID,
        'response_type': 'code',
        'redirect_uri': REDIRECT_URI,
        'scope': SCOPES,
        'response_mode': 'query',
        'prompt': 'select_account',
    }
    if state:
        params['state'] = state
    return '%s/oauth2/v2.0/authorize?%s' % (AUTHORITY, urlencode(params))


def exchange_code(code):
    """用授权码换 token。"""
    data = {
        'client_id': CLIENT_ID,
        'client_secret': CLIENT_SECRET,
        'code': code,
        'redirect_uri': REDIRECT_URI,
        'grant_type': 'authorization_code',
        'scope': SCOPES,
    }
    response = requests.post('%s/oauth2/v2.0/token' % AUTHORITY, data=data, timeout=15)
    response.raise_for_status()
    return response.json()


def _graph_get(url, token, timeout=10):
    return requests.get(url, headers={'Authorization': 'Bearer %s' % token}, timeout=timeout)


def _account_info(token):
    try:
        response = _graph_get('%s/me' % GRAPH_BASE, token, timeout=10)
        if response.ok:
            me = response.json()
            return (
                str(me.get('displayName') or ''),
                str(me.get('userPrincipalName') or me.get('mail') or ''),
            )
    except Exception as exc:
        logger.warning('读取 OneDrive 账号信息失败: %s', exc)
    return '', ''


def save_tokens(user_id, tokens):
    """加密保存 access/refresh token。"""
    access_token = str(tokens.get('access_token') or '')
    refresh_token = str(tokens.get('refresh_token') or '')
    if not access_token:
        return
    old = _load_record(user_id)
    account_name, account_email = _account_info(access_token)
    _save_record(user_id, {
        'access_token': encrypt(access_token),
        'refresh_token': encrypt(refresh_token) if refresh_token else old.get('refresh_token', ''),
        'expires_at': time.time() + int(tokens.get('expires_in', 3600)) - 300,
        'account_name': account_name or old.get('account_name', ''),
        'account_email': account_email or old.get('account_email', ''),
        'created_at': old.get('created_at') or datetime.now().isoformat(),
    })


def refresh_access_token(user_id):
    """刷新 access token，失败返回 None。"""
    record = _load_record(user_id)
    refresh_token = decrypt(str(record.get('refresh_token') or ''))
    if not refresh_token or not is_configured():
        return None
    data = {
        'client_id': CLIENT_ID,
        'client_secret': CLIENT_SECRET,
        'refresh_token': refresh_token,
        'grant_type': 'refresh_token',
        'scope': SCOPES,
    }
    try:
        response = requests.post('%s/oauth2/v2.0/token' % AUTHORITY, data=data, timeout=15)
        response.raise_for_status()
        tokens = response.json()
    except Exception as exc:
        logger.warning('刷新 OneDrive token 失败: %s', exc)
        return None
    record['access_token'] = encrypt(str(tokens.get('access_token') or ''))
    record['expires_at'] = time.time() + int(tokens.get('expires_in', 3600)) - 300
    if tokens.get('refresh_token'):
        record['refresh_token'] = encrypt(str(tokens['refresh_token']))
    _save_record(user_id, record)
    return str(tokens.get('access_token') or '') or None


def get_valid_token(user_id):
    """获取有效 access token，过期自动刷新。"""
    record = _load_record(user_id)
    if not record:
        return None
    token = decrypt(str(record.get('access_token') or ''))
    expires_at = record.get('expires_at') or 0
    if token and expires_at and time.time() < float(expires_at):
        return token
    return refresh_access_token(user_id)


def get_status(user_id):
    """返回绑定/可用状态；不向前端暴露 token。"""
    configured = is_configured()
    record = _load_record(user_id)
    bound = bool(record.get('access_token') or record.get('refresh_token'))
    local_root = get_local_root()
    return {
        'bound': bound,
        'configured': configured,
        'mode': 'oauth' if bound else ('local' if local_root else 'none'),
        'provider': 'onedrive',
        'provider_name': 'OneDrive',
        'account_name': str(record.get('account_name') or ''),
        'account_email': str(record.get('account_email') or ''),
        'folder': FOLDER,
        'redirect_uri': REDIRECT_URI,
        'local_available': bool(local_root),
        'local_root': local_root,
        'local_folder': get_local_folder(),
    }


def unbind(user_id):
    delete_config(_token_key(user_id))


def _ensure_folder(token, folder=FOLDER):
    """确保目标文件夹存在，返回错误响应或 None。"""
    url = '%s/me/drive/root:/%s:' % (GRAPH_BASE, quote(folder))
    response = _graph_get(url, token, timeout=10)
    if response.ok:
        return None
    response = requests.post(
        '%s/me/drive/root/children' % GRAPH_BASE,
        headers={'Authorization': 'Bearer %s' % token, 'Content-Type': 'application/json'},
        json={'name': folder, 'folder': {}, '@microsoft.graph.conflictBehavior': 'replace'},
        timeout=10,
    )
    return None if response.ok else response


def _upload_local(local_path, remote_name, folder=FOLDER):
    target_dir = get_local_folder(folder)
    if not target_dir:
        return None
    try:
        os.makedirs(target_dir, exist_ok=True)
        target = os.path.join(target_dir, _safe_remote_name(remote_name))
        if os.path.abspath(local_path) != os.path.abspath(target):
            shutil.copy2(local_path, target)
        return 'local:' + target
    except Exception as exc:
        logger.error('写入本地 OneDrive 文件夹失败: %s', exc)
        return None


def upload_file(user_id, local_path, remote_name, folder=FOLDER):
    """上传文件到 OneDrive，返回 file_id；没有 OAuth 时写入本地同步目录。"""
    token = get_valid_token(user_id)
    if not token:
        return _upload_local(local_path, remote_name, folder)
    folder_error = _ensure_folder(token, folder)
    if folder_error is not None:
        logger.error('OneDrive 文件夹创建失败: %s %s', folder_error.status_code, folder_error.text[:200])
        return None

    file_size = os.path.getsize(local_path)
    if file_size < 4 * 1024 * 1024:
        url = '%s/me/drive/root:/%s/%s:/content' % (
            GRAPH_BASE, quote(folder), quote(str(remote_name)))
        with open(local_path, 'rb') as file_obj:
            response = requests.put(
                url,
                headers={'Authorization': 'Bearer %s' % token},
                data=file_obj,
                timeout=60,
            )
    else:
        response = _upload_large(token, local_path, folder, remote_name)

    if response is not None and response.ok:
        try:
            return response.json().get('id')
        except Exception:
            return ''
    if response is not None:
        logger.error('OneDrive 上传失败: %s %s', response.status_code, response.text[:200])
    return None


def _upload_large(token, local_path, folder, remote_name):
    """大文件分片上传。"""
    file_size = os.path.getsize(local_path)
    url = '%s/me/drive/root:/%s/%s:/createUploadSession' % (
        GRAPH_BASE, quote(folder), quote(str(remote_name)))
    response = requests.post(
        url,
        headers={'Authorization': 'Bearer %s' % token, 'Content-Type': 'application/json'},
        json={},
        timeout=15,
    )
    if not response.ok:
        return response
    upload_url = response.json()['uploadUrl']

    chunk_size = 320 * 1024
    with open(local_path, 'rb') as file_obj:
        offset = 0
        while offset < file_size:
            chunk = file_obj.read(chunk_size)
            end = min(offset + len(chunk), file_size) - 1
            response = requests.put(
                upload_url,
                headers={
                    'Content-Length': str(len(chunk)),
                    'Content-Range': 'bytes %s-%s/%s' % (offset, end, file_size),
                },
                data=chunk,
                timeout=60,
            )
            if not response.ok and response.status_code != 202:
                return response
            offset = end + 1
    return response


def download_file(user_id, remote_name, local_path, folder=FOLDER):
    """从 OneDrive 下载文件。"""
    token = get_valid_token(user_id)
    if not token:
        return False
    url = '%s/me/drive/root:/%s/%s:/content' % (
        GRAPH_BASE, quote(folder), quote(str(remote_name)))
    response = _graph_get(url, token, timeout=60)
    if not response.ok:
        return False
    os.makedirs(os.path.dirname(local_path), exist_ok=True)
    with open(local_path, 'wb') as file_obj:
        file_obj.write(response.content)
    return True


def list_files(user_id, folder=FOLDER):
    """列出云盘文件夹内容。"""
    token = get_valid_token(user_id)
    if not token:
        return []
    url = '%s/me/drive/root:/%s:/children' % (GRAPH_BASE, quote(folder))
    response = _graph_get(url, token, timeout=15)
    if response.ok:
        return response.json().get('value', [])
    return []
