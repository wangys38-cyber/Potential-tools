from datetime import datetime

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
    assert src.count("项目: {project_label}") == 6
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
