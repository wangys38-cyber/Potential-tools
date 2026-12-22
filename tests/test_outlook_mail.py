# -*- coding: utf-8 -*-
"""本机 Outlook 主发信通道（v13.3.19：Outlook 优先，SMTP 备用）的回归测试。

锁定的五件事：
1. MIME 解析：html / plain / cid 内嵌图 / 普通附件 都能正确拆出来交给 Outlook；
2. 统一发信通道 mail_transport.send_mail：本机 Outlook 优先，Outlook 不可用/失败时才用公共邮箱 SMTP 兜底，两路都失败给出可读错误；
3. 旧开关 outlook_fallback=False 已废弃、不再关闭 Outlook；
4. 通知配置检查：SMTP 未配全但 Outlook 可用时，不算缺邮件渠道；
5. 提供 SMTP 配置时也必须先走 Outlook。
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


def test_send_mail_prefers_outlook_even_when_smtp_ready(monkeypatch):
    called = {}
    monkeypatch.setattr(mail_transport, 'outlook_ready', lambda: True)
    monkeypatch.setattr(outlook_mail, 'send_mime_via_outlook', lambda msg: called.setdefault('outlook', 1) or 'outlook')
    monkeypatch.setattr(mail_transport, 'send_via_smtp', lambda *a, **k: (_ for _ in ()).throw(AssertionError('不应走 SMTP')))
    cfg = {'smtp_host': 'smtp.example.com', 'username': 'a@b.com', 'password': 'cHc='}
    res = mail_transport.send_mail(_sample_mime(), cfg=cfg)
    assert res['ok'] is True and res['channel'] == 'outlook' and called.get('outlook') == 1
    assert 'Outlook' in res['message']


def test_send_mail_falls_back_to_smtp_only_when_env_opt_in(monkeypatch):
    """兜底只能靠环境变量显式打开（排障用），日常永远不碰公共邮箱。"""
    called = {}
    monkeypatch.setenv('PT_ALLOW_SMTP_FALLBACK', '1')
    monkeypatch.setattr(mail_transport, 'outlook_ready', lambda: True)
    monkeypatch.setattr(outlook_mail, 'send_mime_via_outlook', lambda msg: (_ for _ in ()).throw(
        outlook_mail.OutlookMailError('无法连接本机 Outlook 客户端')))
    monkeypatch.setattr(mail_transport, 'send_via_smtp', lambda *a, **k: called.setdefault('smtp', 1))
    cfg = {'smtp_host': 'smtp.example.com', 'username': 'a@b.com', 'password': 'cHc='}
    res = mail_transport.send_mail(_sample_mime(), cfg=cfg)
    assert res['ok'] is True and res['channel'] == 'smtp' and called.get('smtp') == 1
    assert 'Outlook' in res['message'] and '公共邮箱 SMTP' in res['message']


def test_send_mail_does_not_silently_use_smtp_by_default(monkeypatch):
    """v13.3.33：邮件只走本机 Outlook，Outlook 发不出去就明确报错。"""
    monkeypatch.delenv('PT_ALLOW_SMTP_FALLBACK', raising=False)
    monkeypatch.setattr(mail_transport, 'outlook_ready', lambda: True)
    monkeypatch.setattr(outlook_mail, 'send_mime_via_outlook', lambda msg: (_ for _ in ()).throw(
        outlook_mail.OutlookMailError('无法连接本机 Outlook 客户端（服务器运行失败）')))
    monkeypatch.setattr(mail_transport, 'send_via_smtp', lambda *a, **k: (_ for _ in ()).throw(
        AssertionError('默认不允许走 SMTP')))
    cfg = {'smtp_host': 'smtp.example.com', 'username': 'a@b.com', 'password': 'cHc='}
    res = mail_transport.send_mail(_sample_mime(), cfg=cfg)
    assert res['ok'] is False and res['channel'] == ''
    assert '无法连接本机 Outlook' in res['message'] and '邮件只走本机 Outlook' in res['message']


def test_outlook_connect_auto_launches_classic_client(monkeypatch):
    """Outlook 没运行时先自动拉起经典客户端，再重连。"""
    import services.outlook_mail as om
    attempts = {'n': 0}

    class FakeWin32:
        class client:
            @staticmethod
            def Dispatch(name):
                attempts['n'] += 1
                if attempts['n'] == 1:
                    raise RuntimeError('(-2146959355, 服务器运行失败)')
                return 'OUTLOOK-APP'

    monkeypatch.setitem(__import__('sys').modules, 'win32com', FakeWin32)
    monkeypatch.setitem(__import__('sys').modules, 'win32com.client', FakeWin32.client)
    monkeypatch.setattr(om, '_launch_outlook', lambda: (True, r'C:\OUTLOOK.EXE'))
    monkeypatch.setattr(om.time, 'sleep', lambda s: None)
    assert om._connect_outlook(wait=10) == 'OUTLOOK-APP'
    assert attempts['n'] >= 2


def test_send_mail_uses_smtp_when_outlook_unavailable(monkeypatch):
    called = {}
    monkeypatch.setenv('PT_ALLOW_SMTP_FALLBACK', '1')
    monkeypatch.setattr(mail_transport, 'outlook_ready', lambda: False)
    monkeypatch.setattr(mail_transport, 'send_via_smtp', lambda *a, **k: called.setdefault('smtp', 1))
    cfg = {'smtp_host': 'smtp.example.com', 'username': 'a@b.com', 'password': 'cHc='}
    res = mail_transport.send_mail(_sample_mime(), cfg=cfg)
    assert res['ok'] is True and res['channel'] == 'smtp' and called.get('smtp') == 1
    assert '未检测到 Outlook' in res['message'] and '公共邮箱 SMTP' in res['message']


def test_send_mail_reports_missing_smtp_when_outlook_unavailable(monkeypatch):
    monkeypatch.delenv('PT_ALLOW_SMTP_FALLBACK', raising=False)
    monkeypatch.setattr(mail_transport, 'outlook_ready', lambda: False)
    res = mail_transport.send_mail(_sample_mime(), cfg={})
    assert res['ok'] is False and res['channel'] == ''
    assert '未检测到 Outlook' in res['message'] and '邮件只走本机 Outlook' in res['message']


def test_send_mail_ignores_legacy_switch_and_reports_both_errors(monkeypatch):
    # 旧配置 outlook_fallback=False 不再关闭 Outlook：仍然先尝试 Outlook
    monkeypatch.setenv('PT_ALLOW_SMTP_FALLBACK', '1')
    monkeypatch.setattr(mail_transport, 'outlook_ready', lambda: True)
    monkeypatch.setattr(outlook_mail, 'send_mime_via_outlook', lambda msg: 'outlook')
    cfg = {'smtp_host': 'smtp.example.com', 'username': 'a@b.com', 'password': 'cHc=',
           'outlook_fallback': False}
    res0 = mail_transport.send_mail(_sample_mime(), cfg=cfg)
    assert res0['ok'] is True and res0['channel'] == 'outlook'

    # Outlook 与 SMTP 都失败 → 两段错误都在消息里
    def boom(*a, **k):
        raise RuntimeError('554 5.7.1 Client host rejected')
    monkeypatch.setattr(mail_transport, 'send_via_smtp', boom)
    monkeypatch.setattr(outlook_mail, 'send_mime_via_outlook', lambda msg: (_ for _ in ()).throw(
        outlook_mail.OutlookMailError('无法连接本机 Outlook 客户端')))
    res = mail_transport.send_mail(_sample_mime(), cfg=cfg)
    assert res['ok'] is False and res['channel'] == ''
    assert '554' in res['message'] and '无法连接本机 Outlook' in res['message']
    assert '554' in res['smtp_error']


def test_outlook_fallback_enabled_ignores_legacy_flag(monkeypatch):
    monkeypatch.setattr(outlook_mail, 'available', lambda: True)
    assert mail_transport.outlook_fallback_enabled({'outlook_fallback': False}) is True
    monkeypatch.setattr(outlook_mail, 'available', lambda: False)
    assert mail_transport.outlook_fallback_enabled({}) is False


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

def test_no_module_bypasses_the_outlook_channel():
    """v13.3.33 硬约束：除 mail_transport 外，任何模块都不许自己发 SMTP 邮件。"""
    import pathlib
    root = pathlib.Path(__file__).resolve().parent.parent
    offenders = []
    for path in list(root.glob('services/*.py')) + list(root.glob('routes/*.py')) + list(root.glob('*.py')):
        if path.name == 'mail_transport.py':
            continue
        text = path.read_text(encoding='utf-8')
        if '.sendmail(' in text or 'send_via_smtp(' in text:
            offenders.append(path.name)
    assert offenders == [], '这些文件绕过了 Outlook 通道直接发信: %s' % offenders
