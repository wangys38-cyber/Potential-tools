# -*- coding: utf-8 -*-
"""本机 Outlook 兜底发信（v13.3.17）的回归测试。

锁定的四件事：
1. MIME 解析：html / plain / cid 内嵌图 / 普通附件 都能正确拆出来交给 Outlook；
2. 统一发信通道 mail_transport.send_mail：公共邮箱 SMTP 优先，失败或未配置时回退本机 Outlook，两路都失败给出可读错误；
3. 设置开关 outlook_fallback 关闭时不再回退；
4. 通知配置检查：SMTP 未配全但 Outlook 兜底可用时，不算缺邮件渠道。
"""
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.header import Header
from email.utils import formataddr

from services import mail_transport, notify_config, outlook_mail


def _sample_mime():
    msg = MIMEMultipart('related')
    msg['From'] = formataddr((str(Header('测试发件人', 'utf-8')), 'sender@example.com'))
    msg['To'] = 'a@example.com, b@example.com'
    msg['Cc'] = 'c@example.com'
    msg['Subject'] = Header('周报测试', 'utf-8')
    msg.attach(MIMEText('<p>正文 <img src="cid:img1"></p>', 'html', 'utf-8'))
    img = MIMEImage(b'\x89PNG\r\n\x1a\nfake', _subtype='png')
    img.add_header('Content-ID', '<img1>')
    img.add_header('Content-Disposition', 'inline', filename='chart.png')
    msg.attach(img)
    att = MIMEText('%PDF-1.4 fake', 'plain', 'utf-8')
    att.add_header('Content-Disposition', 'attachment', filename='report.pdf')
    msg.attach(att)
    return msg


def test_collect_splits_html_inline_and_attachment():
    html_body, text_body, inline_images, attachments = outlook_mail._collect(_sample_mime())
    assert '正文' in html_body and 'cid:img1' in html_body
    assert text_body == ''
    assert len(inline_images) == 1
    cid, subtype, payload, filename = inline_images[0]
    assert cid == 'img1' and subtype == 'png' and payload.startswith(b'\x89PNG') and filename == 'chart.png'
    assert len(attachments) == 1
    name, ctype, data = attachments[0]
    assert name == 'report.pdf' and data.startswith(b'%PDF')


def test_safe_name_strips_path_and_bad_chars(tmp_path):
    assert outlook_mail._safe_name('../../etc/passwd', 'x.bin') == 'passwd'
    assert outlook_mail._safe_name('a<b>:c?.txt', 'x.bin') == 'abc.txt'
    assert outlook_mail._safe_name('', 'fallback.bin') == 'fallback.bin'


def test_send_mail_prefers_smtp(monkeypatch):
    called = {}
    monkeypatch.setattr(mail_transport, 'send_via_smtp', lambda *a, **k: called.setdefault('smtp', 1))
    monkeypatch.setattr(mail_transport, 'send_via_outlook', lambda *a, **k: (_ for _ in ()).throw(AssertionError('不应走 Outlook')))
    cfg = {'smtp_host': 'smtp.example.com', 'username': 'a@b.com', 'password': 'cHc='}
    res = mail_transport.send_mail(_sample_mime(), cfg=cfg)
    assert res['ok'] is True and res['channel'] == 'smtp' and called.get('smtp') == 1


def test_send_mail_falls_back_to_outlook_when_smtp_fails(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError('535 5.7.3 Authentication unsuccessful')
    monkeypatch.setattr(mail_transport, 'send_via_smtp', boom)
    monkeypatch.setattr(mail_transport, 'outlook_fallback_enabled', lambda cfg=None: True)
    monkeypatch.setattr(outlook_mail, 'send_mime_via_outlook', lambda msg: 'outlook')
    cfg = {'smtp_host': 'smtp.example.com', 'username': 'a@b.com', 'password': 'cHc='}
    res = mail_transport.send_mail(_sample_mime(), cfg=cfg)
    assert res['ok'] is True and res['channel'] == 'outlook'
    assert '公共邮箱' in res['message'] and 'Outlook' in res['message']
    assert '535' in res['smtp_error']


def test_send_mail_uses_outlook_when_smtp_not_configured(monkeypatch):
    monkeypatch.setattr(mail_transport, 'outlook_fallback_enabled', lambda cfg=None: True)
    monkeypatch.setattr(outlook_mail, 'send_mime_via_outlook', lambda msg: 'outlook')
    res = mail_transport.send_mail(_sample_mime(), cfg={})
    assert res['ok'] is True and res['channel'] == 'outlook'
    assert '未配置' in res['message']


def test_send_mail_respects_switch_off_and_reports_both_errors(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError('554 5.7.1 Client host rejected')
    monkeypatch.setattr(mail_transport, 'send_via_smtp', boom)
    # 开关关闭：outlook_fallback=False，不检查本机 pywin32，直接不回退
    monkeypatch.setattr(outlook_mail, 'available', lambda: True)
    cfg = {'smtp_host': 'smtp.example.com', 'username': 'a@b.com', 'password': 'cHc=', 'outlook_fallback': False}
    res = mail_transport.send_mail(_sample_mime(), cfg=cfg)
    assert res['ok'] is False and res['channel'] == ''
    assert 'Outlook' in res['message']

    # 开关开启但 Outlook 也失败 → 两段错误都在消息里
    cfg_on = dict(cfg, outlook_fallback=True)
    monkeypatch.setattr(outlook_mail, 'send_mime_via_outlook', lambda msg: (_ for _ in ()).throw(
        outlook_mail.OutlookMailError('无法连接本机 Outlook 客户端')))
    res2 = mail_transport.send_mail(_sample_mime(), cfg=cfg_on)
    assert res2['ok'] is False
    assert '554' in res2['message'] and '无法连接本机 Outlook' in res2['message']


def test_notify_config_counts_outlook_fallback_as_ready(monkeypatch):
    monkeypatch.setattr(notify_config, 'email_status',
                        lambda: {'configured': False, 'missing': ['password'], 'outlook_ready': True})
    monkeypatch.setattr(notify_config, 'get_config', lambda key: {})
    result = notify_config.check_task_delivery({'email_recipients': ['a@b.com']})
    assert result['ok'] is True
    assert result['missing'] == []


def test_email_status_has_outlook_ready_field(monkeypatch):
    monkeypatch.setattr(notify_config, 'get_config',
                        lambda key: {'smtp_host': 'smtp.example.com', 'username': 'a@b.com', 'password': 'x'} if key == 'smtp_mail_config' else {})
    st = notify_config.email_status()
    assert st['configured'] is True and 'outlook_ready' in st