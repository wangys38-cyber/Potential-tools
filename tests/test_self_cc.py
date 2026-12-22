# -*- coding: utf-8 -*-
"""v13.3.43 规则：**所有发出的邮件都要抄送我自己**。

锁定：
1. ensure_self_cc：没有 Cc 就补上；已有 Cc 就追加；已在 To/Cc 里不重复；幂等；
2. send_mail（统一发信层）→ 交给 Outlook 的 MIME 必须带自己的 Cc，结果里带 cc；
3. send_via_outlook（定时任务直连）同样生效；
4. SMTP 兜底（排障开关）时 RCPT 列表也包含自己；
5. self_cc_address：通讯录 is_self → 发件配置 → 本机 Outlook 默认账号 的优先级。
"""
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

import pytest

from services import mail_transport, outlook_mail


def _mime(to='a@example.com', cc=None):
    msg = MIMEMultipart()
    msg['From'] = 'sender@example.com'
    msg['To'] = to
    if cc:
        msg['Cc'] = cc
    msg['Subject'] = '抄送自己测试'
    msg.attach(MIMEText('正文', 'plain', 'utf-8'))
    return msg


@pytest.fixture
def me(monkeypatch):
    monkeypatch.setattr(mail_transport, 'self_cc_address', lambda: 'me@example.com')
    return 'me@example.com'


def test_ensure_self_cc_adds_cc_header_when_missing(me):
    msg = _mime()
    assert mail_transport.ensure_self_cc(msg) == 'me@example.com'
    assert msg['Cc'] == 'me@example.com'


def test_ensure_self_cc_merges_existing_cc(me):
    msg = _mime(cc='c@example.com')
    assert mail_transport.ensure_self_cc(msg) == 'me@example.com'
    assert str(msg['Cc']) == 'c@example.com, me@example.com'


def test_ensure_self_cc_is_idempotent(me):
    msg = _mime(cc='c@example.com')
    mail_transport.ensure_self_cc(msg)
    mail_transport.ensure_self_cc(msg)
    mail_transport.ensure_self_cc(msg)
    cc = str(msg['Cc'])
    assert cc.count('me@example.com') == 1 and cc == 'c@example.com, me@example.com'


def test_ensure_self_cc_does_not_duplicate_when_already_in_to(me):
    msg = _mime(to='a@example.com, ME@example.com')
    mail_transport.ensure_self_cc(msg)
    assert msg.get('Cc') is None


def test_ensure_self_cc_skips_when_already_cc(me):
    msg = _mime(cc='me@example.com')
    mail_transport.ensure_self_cc(msg)
    assert str(msg['Cc']) == 'me@example.com'


def test_ensure_self_cc_without_self_address_is_noop(monkeypatch):
    monkeypatch.setattr(mail_transport, 'self_cc_address', lambda: '')
    msg = _mime()
    assert mail_transport.ensure_self_cc(msg) == ''
    assert msg.get('Cc') is None


def test_send_mail_adds_self_cc_to_outlook_message(monkeypatch, me):
    captured = {}
    monkeypatch.setattr(mail_transport, 'outlook_ready', lambda: True)
    monkeypatch.setattr(outlook_mail, 'send_mime_via_outlook',
                        lambda msg: captured.setdefault('msg', msg) and 'outlook')
    res = mail_transport.send_mail(_mime(), recipients=['a@example.com'], cfg={})
    assert res['ok'] is True and res['channel'] == 'outlook'
    assert res['cc'] == 'me@example.com'
    assert str(captured['msg']['Cc']) == 'me@example.com'
    assert 'me@example.com' in res['message']


def test_send_via_outlook_also_adds_self_cc(monkeypatch, me):
    """定时任务走 mail_transport.send_via_outlook 直连，也要抄送自己。"""
    captured = {}
    monkeypatch.setattr(mail_transport, 'outlook_ready', lambda: True)
    monkeypatch.setattr(outlook_mail, 'send_mime_via_outlook',
                        lambda msg: captured.setdefault('msg', msg) and 'outlook')
    msg = _mime(cc='c@example.com')
    ok, text = mail_transport.send_via_outlook(msg, cfg={})
    assert ok is True
    assert str(captured['msg']['Cc']) == 'c@example.com, me@example.com'
    assert '已抄送 me@example.com' in text


def test_smtp_fallback_recipients_include_self(monkeypatch, me):
    monkeypatch.setenv('PT_ALLOW_SMTP_FALLBACK', '1')
    monkeypatch.setattr(mail_transport, 'outlook_ready', lambda: True)
    monkeypatch.setattr(outlook_mail, 'send_mime_via_outlook',
                        lambda msg: (_ for _ in ()).throw(outlook_mail.OutlookMailError('无法连接本机 Outlook 客户端')))
    seen = {}

    def fake_smtp(cfg, mime_msg, recipients=None, timeout=25):
        seen['recipients'] = list(recipients or [])
        seen['cc'] = str(mime_msg.get('Cc') or '')

    monkeypatch.setattr(mail_transport, 'send_via_smtp', fake_smtp)
    cfg = {'smtp_host': 'smtp.example.com', 'username': 'a@b.com', 'password': 'cHc='}
    res = mail_transport.send_mail(_mime(), recipients=['a@example.com'], cfg=cfg)
    assert res['ok'] is True and res['channel'] == 'smtp'
    assert seen['recipients'] == ['a@example.com', 'me@example.com']
    assert seen['cc'] == 'me@example.com'


def test_self_cc_address_prefers_self_contact(monkeypatch):
    from services import email_contacts
    monkeypatch.setattr(email_contacts, 'self_email_hint', lambda: 'me@example.com')
    assert mail_transport.self_cc_address() == 'me@example.com'


def test_self_cc_address_falls_back_to_outlook_account(monkeypatch):
    from services import email_contacts
    monkeypatch.setattr(email_contacts, 'self_email_hint', lambda: '')
    monkeypatch.setattr(outlook_mail, 'list_accounts', lambda: ['fallback@example.com'])
    assert mail_transport.self_cc_address() == 'fallback@example.com'


def test_self_cc_address_empty_when_nothing_known(monkeypatch):
    from services import email_contacts
    monkeypatch.setattr(email_contacts, 'self_email_hint', lambda: '')
    monkeypatch.setattr(outlook_mail, 'list_accounts', lambda: [])
    assert mail_transport.self_cc_address() == ''