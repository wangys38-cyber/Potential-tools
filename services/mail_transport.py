# -*- coding: utf-8 -*-
"""统一发信通道：**所有邮件一律走本机已登录的 Outlook**（v13.3.33 起）。

- 唯一通道 = 本机已登录的 Outlook 客户端（services/outlook_mail.py，Outlook COM，
  借用 Outlook 自己的登录态与 OAuth，邮件真实投递）；Outlook 没运行会自动拉起经典客户端；
- 公共邮箱 SMTP 默认完全不参与发信：Outlook 发不出去就明确报错，绝不偷偷换通道；
  仅排障时可用环境变量 PT_ALLOW_SMTP_FALLBACK=1 临时打开兜底；
- 所有发信入口（设置页测试邮件、/api/email/send、定时任务、报告推送、CR 催办、智能体
  send_email）都走这一层，行为一致。
"""
from __future__ import annotations

import base64
import logging
import os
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
    """Outlook 通道是否可用（保留函数名兼容旧调用；语义 = 本机 Outlook 是否可作为发信通道）。

    旧配置里的 outlook_fallback=False 已废弃并忽略：现在 Outlook 恒为首选通道。
    """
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


def self_cc_address():
    """「我自己」的邮箱地址（v13.3.43 抄送规则用）。

    优先级：邮件通讯录里标记 is_self 的联系人 → 发件邮箱配置（smtp_mail_config.username）
    → 本机 Outlook 默认账号。
    """
    try:
        from services import email_contacts
        em = str(email_contacts.self_email_hint() or '').strip()
        if em:
            return em
    except Exception as exc:
        logger.debug('读取自有邮箱（通讯录/发件配置）失败: %s', exc)
    try:
        accounts = outlook_mail.list_accounts() or []
        if accounts:
            return str(accounts[0]).strip()
    except Exception as exc:
        logger.debug('读取本机 Outlook 账号失败: %s', exc)
    return ''


def ensure_self_cc(mime_msg, self_addr=None):
    """规则：**所有发出的邮件都抄送自己**（v13.3.43）。幂等——已在 To/Cc/Bcc 里就不重复加。

    返回实际抄送的自有邮箱；找不到自有邮箱或消息为空时返回 ''（不阻断发信）。
    """
    if mime_msg is None:
        return ''
    addr = str(self_addr or self_cc_address() or '').strip()
    if not addr:
        return ''
    low = addr.lower()
    seen = []
    for hdr in ('To', 'Cc', 'Bcc'):
        try:
            raw = mime_msg.get(hdr)
        except Exception:
            raw = None
        if raw:
            try:
                seen += [a.strip().lower() for _, a in getaddresses([str(raw)]) if a]
            except Exception:
                seen += [s.strip().lower() for s in str(raw).split(',') if s.strip()]
    if low in seen:
        return addr
    cur = mime_msg.get('Cc')
    if cur is not None and str(cur).strip():
        merged = '%s, %s' % (str(cur).strip(), addr)
        try:
            mime_msg.replace_header('Cc', merged)
        except Exception:
            mime_msg['Cc'] = merged
    else:
        mime_msg['Cc'] = addr
    return addr


def _after_mail_sent():
    """发信成功后清掉邮件索引 / 总控台缓存，并后台预热一次，刚发 / 刚收的邮件立刻可见（v13.11.0）。"""
    try:
        from services import follow_up
        follow_up.invalidate_mail_cache()
    except Exception as exc:
        logger.debug('发信后清理邮件索引缓存失败: %s', exc)
    try:
        from services import today_cockpit
        today_cockpit.invalidate_today_cache()
        import threading as _th
        _tm = _th.Timer(3.0, today_cockpit.warm_today_cache, kwargs={'user_id': 1})
        _tm.daemon = True
        _tm.start()
    except Exception as exc:
        logger.debug('发信后清理总控台缓存失败: %s', exc)


def send_via_outlook(mime_msg, cfg=None):
    """只走本机 Outlook 通道（主通道，不尝试 SMTP）。返回 (ok, message)。

    v13.3.43：发送前统一抄送自己（ensure_self_cc），定时任务等直接调用这里也生效。
    """
    if not outlook_ready():
        return False, '本机未检测到 Outlook（仅 Windows 安装 Outlook 且装有 pywin32 时可用）'
    self_cc = ensure_self_cc(mime_msg)
    try:
        outlook_mail.send_mime_via_outlook(mime_msg)
        _after_mail_sent()
        return True, '已通过本机 Outlook 发送' + (('（已抄送 %s）' % self_cc) if self_cc else '')
    except Exception as exc:
        return False, str(exc)


def allow_smtp_fallback(cfg=None):
    """公共邮箱 SMTP 兜底是否启用。

    v13.3.32 起：**所有邮件一律走本机已登录的 Outlook**，代码里不再提供
    「Outlook 失败就悄悄改用公共邮箱」的分支。只有在排障时显式设置环境变量
    `PT_ALLOW_SMTP_FALLBACK=1` 才会启用兜底，日常运行永远是 False。

    参数 cfg 保留是为了兼容旧调用方（配置里的 allow_smtp_fallback 已不再生效）。
    """
    return str(os.environ.get('PT_ALLOW_SMTP_FALLBACK', '')).strip().lower() in ('1', 'true', 'yes', 'on')


def send_mail(mime_msg, recipients=None, cfg=None, timeout=25):
    """统一发信：所有邮件一律走本机已登录的 Outlook。

    只有排障时显式设置 PT_ALLOW_SMTP_FALLBACK=1，才会在 Outlook 失败后临时改用公共邮箱。

    v13.3.43：发送前统一抄送自己（ensure_self_cc），所有发信入口都经过这里。

    返回 dict: {'ok': bool, 'channel': 'outlook'|'smtp'|'', 'message': str, 'smtp_error': str, 'cc': str}
    """
    cfg = get_smtp_config() if cfg is None else (cfg or {})
    self_cc = ensure_self_cc(mime_msg)
    rcpt_list = None
    if recipients:
        rcpt_list = [str(r).strip() for r in recipients if str(r).strip()]
        if self_cc and self_cc.lower() not in [r.lower() for r in rcpt_list]:
            rcpt_list.append(self_cc)
    ok, omsg = send_via_outlook(mime_msg, cfg)
    if ok:
        return {'ok': True, 'channel': 'outlook', 'message': omsg, 'smtp_error': '', 'cc': self_cc}
    outlook_err = f'本机 Outlook 发送失败（{omsg}）' if outlook_ready() else omsg
    logger.warning('本机 Outlook 发送失败: %s', outlook_err)

    if not allow_smtp_fallback(cfg):
        return {
            'ok': False,
            'channel': '',
            'message': f'{outlook_err}；邮件只走本机 Outlook，公共邮箱未参与发信，邮件没有发出',
            'smtp_error': '',
            'cc': self_cc,
        }

    if smtp_ready(cfg):
        try:
            send_via_smtp(cfg, mime_msg, recipients=rcpt_list, timeout=timeout)
            return {
                'ok': True,
                'channel': 'smtp',
                'message': f'{outlook_err}，已改用公共邮箱 SMTP 发送' + (('（已抄送 %s）' % self_cc) if self_cc else ''),
                'smtp_error': '',
                'cc': self_cc,
            }
        except Exception as exc:
            smtp_err = _friendly_error(exc)
            return {
                'ok': False,
                'channel': '',
                'message': f'{outlook_err}；备用公共邮箱 SMTP 也发送失败：{smtp_err}',
                'smtp_error': smtp_err,
                'cc': self_cc,
            }
    smtp_note = '公共邮箱 SMTP 未配置（缺 %s）' % '/'.join(smtp_missing_fields(cfg))
    return {
        'ok': False,
        'channel': '',
        'message': f'{outlook_err}；{smtp_note}',
        'smtp_error': smtp_note,
        'cc': self_cc,
    }