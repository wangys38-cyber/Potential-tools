# -*- coding: utf-8 -*-
"""手机控制入口支撑（v13.4.1）。

提供四件小事，统一给 /m 页面、/mobile 控制台和前置中间件用：
1. 手机端免密 token（持久化在 data/mobile_token.json，重新生成即让旧链接失效）
2. 局域网地址探测（手机连同一 Wi-Fi 时直接访问）
3. 公网隧道访问白名单（经隧道进来的请求只允许手机极简页及其接口，其它页面一律 404）
4. 链接二维码生成（纯 Python qrcode + Pillow，本机生成 PNG）
"""
import hmac
import io
import json
import logging
import os
import secrets
import socket
import time

logger = logging.getLogger(__name__)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKEN_FILE = 'mobile_token.json'

# 经公网隧道可以访问的路径：只放手机极简页需要的，其余（设置/数据源/管理/邮件等）全部挡住
_TUNNEL_ALLOW_EXACT = frozenset({
    '/m', '/m/entry', '/m/gate', '/login', '/favicon.ico', '/privacy',
})
_TUNNEL_ALLOW_PREFIX = (
    '/static/', '/assets/',
    '/knowledge-base/api/ask-stream',
    '/knowledge-base/api/agent/confirm',
    '/knowledge-base/api/tts',
    '/knowledge-base/api/speech-to-text',
    '/knowledge-base/api/speech-warm',
    '/knowledge-base/api/mic-start',
    '/knowledge-base/api/mic-status',
    '/knowledge-base/api/mic-stop',
    '/knowledge-base/api/feedback',
    '/knowledge-base/api/export',
)
_TUNNEL_HOST_SUFFIXES = ('.lhr.life', '.localhost.run', '.trycloudflare.com', '.loca.lt')


def runtime_dir():
    env = os.environ.get('DB_DIR', '').strip()
    return env if env else os.path.join(ROOT, 'data')


def _token_path():
    return os.path.join(runtime_dir(), TOKEN_FILE)


def _save_token(token):
    path = _token_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as fh:
            json.dump({'token': token, 'updated_at': time.time()}, fh)
    except Exception:
        logger.debug('保存手机免密 token 失败', exc_info=True)


def get_token(create=True):
    """读取手机免密 token；不存在时按需生成并落盘。"""
    path = _token_path()
    try:
        with open(path, 'r', encoding='utf-8') as fh:
            info = json.load(fh) or {}
        tok = str(info.get('token') or '')
        if tok:
            return tok
    except Exception:
        info = None
    if not create:
        return ''
    tok = secrets.token_urlsafe(24)
    _save_token(tok)
    return tok


def rotate_token():
    """重新生成 token（旧二维码/旧链接立即失效）。"""
    tok = secrets.token_urlsafe(24)
    _save_token(tok)
    return tok


def token_valid(candidate):
    expected = get_token(create=False)
    if not candidate or not expected:
        return False
    try:
        return hmac.compare_digest(str(candidate), str(expected))
    except Exception:
        return False


def lan_ip():
    """取本机当前出网网卡的内网 IP（失败则退回主机名解析）。"""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(('8.8.8.8', 80))
            ip = s.getsockname()[0]
        finally:
            s.close()
        if ip and not ip.startswith('127.'):
            return ip
    except Exception:
        logger.debug('局域网 IP 探测失败，退回主机名解析', exc_info=True)
    try:
        return socket.gethostbyname(socket.gethostname())
    except Exception:
        return '127.0.0.1'


def lan_base(port=None):
    port = int(port or os.environ.get('PORT', 5000))
    return 'http://%s:%d' % (lan_ip(), port)


def entry_link(base, token=None):
    """手机打开即免密登录的入口链接。"""
    token = token or get_token()
    return '%s/m/entry?t=%s' % (str(base).rstrip('/'), token)


def is_tunnel_request(headers):
    """判断请求是否来自公网隧道。

    两种通道的识别方式不同：
    - SSH 反代（localhost.run）：请求从本机回环进来，但 Host 仍是公网域名（*.lhr.life）
    - Cloudflare 隧道：带 Cf-Connecting-Ip / CF-Ray 转发头
    """
    host = ''
    has_cf = False
    try:
        for k, v in headers.items():
            lk = str(k).lower()
            if lk == 'host':
                host = str(v or '')
            elif lk in ('cf-connecting-ip', 'cf-ray') and v:
                has_cf = True
    except Exception:
        return False
    host = host.split(':')[0].strip().lower()
    if host and any(host.endswith(suf) for suf in _TUNNEL_HOST_SUFFIXES):
        return True
    return has_cf


def tunnel_path_allowed(path):
    if path in _TUNNEL_ALLOW_EXACT:
        return True
    return any(path.startswith(p) for p in _TUNNEL_ALLOW_PREFIX)


def make_qr_png(text, box_size=10, border=2):
    """文本 → 二维码 PNG 字节（本机生成，不依赖外网服务）。"""
    import qrcode
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M,
                       box_size=box_size, border=border)
    qr.add_data(str(text))
    qr.make(fit=True)
    img = qr.make_image(fill_color='#111111', back_color='#ffffff')
    buf = io.BytesIO()
    img.save(buf, format='PNG')
    return buf.getvalue()