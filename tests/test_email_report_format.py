from datetime import datetime
from email import message_from_string

from services import project_assistant
from services import scheduler


def _render(body="<p>body</p>"):
    return scheduler._wrap_report_email(
        body, "项目日报", "EKSANTOS", datetime(2026, 11, 11, 16, 0)
    )


def test_email_header_uses_project_display_name(monkeypatch):
    monkeypatch.setattr(
        project_assistant, "load_snapshot", lambda key: {"project_key": key, "project_name": "Santos"}
    )
    assert scheduler._project_display_name("EKSANTOS") == "Santos"
    html = scheduler._wrap_report_email(
        "<p>body</p>", "项目日报", "Santos", datetime(2026, 11, 11, 16, 0)
    )
    assert "Santos" in html
    assert ">EKSANTOS<" not in html


def test_project_display_name_falls_back_to_key(monkeypatch):
    monkeypatch.setattr(project_assistant, "load_snapshot", lambda key: None)
    assert scheduler._project_display_name("EKSANTOS") == "EKSANTOS"


def test_feishu_messages_use_project_display_name():
    import os
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "services", "scheduler.py")
    src = open(path, encoding="utf-8").read()
    assert "项目: {task['project_key']}" not in src
    # 日报/周报不再拼摘要行，正文直接用报告全文（里面自带项目显示名）；
    # 剩下的告警类任务仍然是「项目: {project_label}」逐行拼
    assert src.count("项目: {project_label}") >= 4
    assert "_report_md_to_feishu_text(report_md)" in src
    assert src.index("project_label = _project_display_name") < src.index("if task.get(\"feishu_notify\"")


def test_email_wrapper_matches_note_typography():
    html = _render()
    # 结论行与笔记同字号，且 blockquote 内段落不再带默认外边距
    assert "blockquote strong" in html
    assert "font-size:19px" in html
    assert "blockquote p {{ margin:0; }}" not in html  # 模板已渲染，不应残留转义花括号
    assert "blockquote p { margin:0; }" in html
    # 段落节奏与表格字阶
    assert "margin:0 0 14px; line-height:1.75" in html
    assert "font-size:19px; line-height:1.3" in html
    assert "h1:first-child" in html
    assert "font-size:13px; line-height:1.55" in html
    # 日期 / Reference ID 不拆行
    assert "td:nth-child(4)" in html
    assert "span.nb-nowrap" in html


def test_email_wrapper_keeps_quiet_palette_and_mobile_rules():
    html = _render()
    assert "#1d1d1f" in html
    assert "@media only screen and (max-width:600px)" in html
    for slop in ("#8b5cf6", "#a855f7", "linear-gradient"):
        assert slop not in html


def test_email_body_is_wrapped_inside_report_content():
    html = _render("<blockquote><p><strong>Red · 42/100</strong> — 352 open</p></blockquote>")
    assert '<div class="report-content">' in html
    assert "<blockquote>" in html
    assert "Red · 42/100" in html


def test_email_tags_only_action_table_for_mobile_column_trim():
    html = _render(
        '<table><thead><tr><th>优先级</th><th>后续行动</th><th>Owner</th></tr></thead></table>'
        '<table><thead><tr><th>指标</th><th>当前</th></tr></thead></table>'
    )
    assert html.count('class="action-table"') == 1
    assert html.index('class="action-table"') < html.index('<th>指标</th>')
    # 390 下隐藏 Gate / 完成标准 / 首次提出，只保留五列
    assert 'table.action-table th:nth-child(5)' in html
    assert 'table.action-table th:nth-child(8)' in html
    assert 'display:none !important' in html


def test_email_chart_replaces_svg_with_cid_image():
    body = (
        '<table><tbody><tr><td>353</td></tr></tbody></table>'
        '<svg xmlns="http://www.w3.org/2000/svg" aria-label="Bug 每日新增 vs 已解决（仅 Bug，近 30 天）">'
        '<polyline points="1,2 3,4"/></svg><p>after</p>'
    )
    updated, replaced = scheduler._replace_svg_chart_with_png(body, b'\x89PNG\r\n\x1a\nfake')
    assert replaced is True
    assert '<svg' not in updated
    assert 'src="cid:bug-trend-chart"' in updated
    assert updated.index('cid:bug-trend-chart') < updated.index('<p>after</p>')


def test_email_keeps_svg_when_chart_png_unavailable():
    body = '<svg aria-label="Bug Daily New vs Resolved"><polyline points="1,2 3,4"/></svg>'
    updated, replaced = scheduler._replace_svg_chart_with_png(body, b'')
    assert replaced is False
    assert updated == body


def test_email_message_is_multipart_related_with_cid(monkeypatch):
    import base64
    import smtplib
    from db import config as db_config

    monkeypatch.setattr(
        db_config, "get_config",
        lambda key: {"smtp_host": "smtp.example.com", "smtp_port": 2525,
                     "username": "bot@example.com",
                     "password": base64.b64encode(b"pw").decode(),
                     "use_tls": False, "from_name": "Potential Tools"},
    )

    class FakeSMTP:
        sent = None
        def __init__(self, *args, **kwargs): pass
        def ehlo(self): pass
        def starttls(self, context=None): pass
        def login(self, user, password): pass
        def sendmail(self, sender, recipients, message): FakeSMTP.sent = message
        def quit(self): pass

    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    from services import mail_transport
    # Outlook 为主通道；这里模拟本机无 Outlook，验证 SMTP 备用通道的 MIME 结构
    monkeypatch.setattr(mail_transport, "outlook_ready", lambda: False)
    ok, msg = scheduler._send_scheduler_email(
        ["to@example.com"], "日报", "<p>chart</p>",
        inline_images=[("bug-trend-chart", b"\x89PNG\r\n\x1a\nfake", "png")],
    )
    assert ok, msg
    sent = FakeSMTP.sent
    assert 'multipart/related' in sent
    assert 'Content-ID: <bug-trend-chart>' in sent
    assert 'src="cid:bug-trend-chart"' not in sent  # 正文单独测试，MIME 只验证图片段
    assert 'Content-Disposition: inline' in sent

    parsed = message_from_string(sent)
    assert parsed.get_content_type() == 'multipart/alternative'
    related = parsed.get_payload()[1]
    assert related.get_content_type() == 'multipart/related'
    assert related.get_payload()[0].get_content_type() == 'text/html'
    assert related.get_payload()[1].get('Content-ID') == '<bug-trend-chart>'

