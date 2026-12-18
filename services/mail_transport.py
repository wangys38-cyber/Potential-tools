# -*- coding: utf-8 -*-
"""统一发信通道：公共邮箱 SMTP 优先，不可用时自动回退本机 Outlook 客户端。

- 公共邮箱 = 设置页「邮件发送」里配置的 SMTP（smtp_mail_config：smtp_host / smtp_port /
  username / password(base64) / use_tls / from_name）；
- 开关 smtp_mail_config.outlook_fallback（默认开启）：SMTP 没配 / 连不上 / 鉴权失败（535 等）时，
  把同一封 MIME 邮件交给本机已登录的 Outlook 客户端发出（services/outlook_mail.py，
  借 Outlook 自己的现代认证 OAuth，邮件真实投递）；
- 所有发信入口（设置页测试邮件、/api/email/send、定时任务、报告推送、CR 催办、智能体
  send_email）都走这一层，行为一致。
"""
from __future__ import annotations

import base64
import logging
import smtplib
import ssl
from email.utils import getaddresses

from services import outlook_mail

logger = logging.getLogger(__name__)


def get_smtp_config():
    try:
        from db.config import get_config
        return get_config('smtp_mail_config') or {}
    except Exception:
        logger.debug('读取 smtp_mail_config 失败', exc_info=True)
        return {}


def decode_password(cfg):
    raw = (cfg or {}).get('password') or ''
    if not raw:
        return ''
    try:
        return base64.b64decode(raw).decode('utf-8')
    except Exception:
        # 兼容历史明文保存的密码
        return raw


def smtp_missing_fields(cfg):
    cfg = cfg or {}
    missing = []
    if not (cfg.get('smtp_host') or '').strip():
        missing.append('smtp_host')
    if not (cfg.get('username') or '').strip():
        missing.append('username')
    if not (cfg.get('password') or '').strip():
        missing.append('password')
    return missing


def smtp_ready(cfg):
    return not smtp_missing_fields(cfg)


def outlook_ready():
    return outlook_mail.available()


def outlook_fallback_enabled(cfg=None):
    """设置里没关掉 Outlook 兜底 + 本机具备 pywin32（Windows）→ 可回退。"""
    cfg = get_smtp_config() if cfg is None else (cfg or {})
    if 'outlook_fallback' in cfg and not cfg.get('outlook_fallback'):
        return False
    return outlook_ready()


def connect_smtp(cfg, timeout=25):
    """按端口选 SSL/STARTTLS 建立 SMTP 连接并登录。"""
    host = (cfg.get('smtp_host') or '').strip()
    port = int(cfg.get('smtp_port') or 587)
    use_tls = cfg.get('use_tls', True) or port == 587
    context = ssl.create_default_context()
    if port == 465:
        server = smtplib.SMTP_SSL(host, port, timeout=timeout, context=context)
    else:
        server = smtplib.SMTP(host, port, timeout=timeout)
        server.ehlo()
        if use_tls:
            server.starttls(context=context)
            server.ehlo()
    password = decode_password(cfg)
    if password:
        server.login(str(cfg.get('username') or ''), password)
    return server


def _recipients_of(mime_msg, recipients=None):
    if recipients:
        return [r for r in recipients if r]
    raw = []
    for hdr in ('To', 'Cc', 'Bcc'):
        val = mime_msg.get(hdr)
        if val:
            raw.append(str(val))
    return [addr for _, addr in getaddresses(raw) if addr]


def _friendly_error(err_text):
    t = str(err_text or '')
    low = t.lower()
    if '535' in t or 'authentication' in low:
        return f'公共邮箱认证失败（{t}）'
    if '554' in t or 'client host rejected' in low:
        return f'公共邮箱拒绝本机发信（{t}）'
    if 'timed out' in low or 'timeout' in low:
        return f'连接公共邮箱 SMTP 超时（{t}）'
    if 'getaddrinfo' in low:
        return f'公共邮箱 SMTP 域名解析失败（{t}）'
    return f'公共邮箱 SMTP 发送失败（{t}）'


def send_via_smtp(cfg, mime_msg, recipients=None, timeout=25):
    """公共邮箱 SMTP 发送：逐地址 RCPT 探测，只对收下的收件人投递一次。

    避免「部分人被拒 → 整封报错 → 用户重发 → 收下的人收到两遍」。
    """
    sender = str(cfg.get('username') or '').strip()
    rcpts = _recipients_of(mime_msg, recipients)
    if not rcpts:
        raise RuntimeError('没有收件人')
    server = connect_smtp(cfg, timeout=timeout)
    try:
        accepted, refused = [], {}
        server.mail(sender)
        for addr in rcpts:
            code, resp = server.rcpt(addr)
            if code in (250, 251):
                accepted.append(addr)
            else:
                refused[addr] = f'{code} {resp}'.strip()
        if not accepted:
            raise RuntimeError('所有收件人被拒：' + '；'.join(f'{k} → {v}' for k, v in refused.items()))
        server.data(mime_msg.as_bytes())
    finally:
        try:
            server.quit()
        except Exception:
            logger.debug('SMTP 会话关闭失败，邮件可能已发出', exc_info=True)
    return {'accepted': accepted, 'refused': refused}


def send_via_outlook(mime_msg, cfg=None):
    """只走本机 Outlook 通道（不尝试 SMTP）。返回 (ok, message)。"""
    cfg = get_smtp_config() if cfg is None else (cfg or {})
    if not outlook_fallback_enabled(cfg):
        return False, '本机 Outlook 兜底不可用（非 Windows / 未装 pywin32）或已在设置中关闭'
    try:
        outlook_mail.send_mime_via_outlook(mime_msg)
        return True, '已改用本机 Outlook 发送'
    except Exception as exc:
        return False, str(exc)


def send_mail(mime_msg, recipients=None, cfg=None, timeout=25):
    """统一发信：公共邮箱 SMTP 优先 → 未配置/失败且允许时回退本机 Outlook。

    返回 dict: {'ok': bool, 'channel': 'smtp'|'outlook'|'', 'message': str, 'smtp_error': str}
    """
    cfg = get_smtp_config() if cfg is None else (cfg or {})
    smtp_err = ''
    if smtp_ready(cfg):
        try:
            send_via_smtp(cfg, mime_msg, recipients=recipients, timeout=timeout)
            return {'ok': True, 'channel': 'smtp', 'message': '已通过公共邮箱 SMTP 发送', 'smtp_error': ''}
        except Exception as exc:
            smtp_err = _friendly_error(exc)
            logger.warning('公共邮箱 SMTP 不可用，尝试本机 Outlook 兜底: %s', smtp_err)
    else:
        smtp_err = '公共邮箱 SMTP 未配置（缺 %s）' % '/'.join(smtp_missing_fields(cfg))

    if outlook_fallback_enabled(cfg):
        ok, omsg = send_via_outlook(mime_msg, cfg)
        if ok:
            return {
                'ok': True,
                'channel': 'outlook',
                'message': f'{smtp_err}，{omsg}',
                'smtp_error': smtp_err,
            }
        return {
            'ok': False,
            'channel': '',
            'message': f'{smtp_err}；本机 Outlook 兜底也失败：{omsg}',
            'smtp_error': smtp_err,
        }
    return {
        'ok': False,
        'channel': '',
        'message': f'{smtp_err}，且未开启（或本机不可用）Outlook 兜底',
        'smtp_error': smtp_err,
    }