# -*- coding: utf-8 -*-
"""v10.8 回归：周报六段同构、标题按词截断、邮件预填与项目助手去紫。"""
import os
import re

from services import pa_report as pa


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_weekly_report_uses_six_executive_sections():
    md, err = pa.generate_weekly_report("EKSANTOS")
    assert err is None
    for section in pa.WEEKLY_REPORT_SECTIONS:
        assert md.count(section) == 1, section
    # 旧中文周报的六段不应再出现
    for legacy in ("## 一、基础信息", "## 二、本周进展总结", "## 五、下周计划", "## 六、风险与建议"):
        assert legacy not in md


def test_weekly_action_rows_have_owner_and_due_and_gate():
    md, err = pa.generate_weekly_report("EKSANTOS")
    assert err is None
    sec = md.split("## 三、行动项与决策", 1)[1].split("## 四、里程碑就绪", 1)[0]
    rows = [l for l in sec.splitlines() if l.startswith("| P1 |") or l.startswith("| P2 |")]
    assert rows
    for row in rows:
        cells = [c.strip() for c in row.strip("|").split("|")]
        assert cells[2] and cells[2] not in ("待指派", "-")
        assert cells[3] and cells[3] != "-"
        assert cells[4] and cells[4] != "-"


def test_weekly_quality_rows_carry_baseline_and_target():
    md, err = pa.generate_weekly_report("EKSANTOS")
    assert err is None
    sec = md.split("## 五、质量指标", 1)[1].split("## 六、附录", 1)[0]
    for label in ("Blocker（未关闭）", "未解决 BC", "累计关闭率 %", "模块通过率 %"):
        assert label in sec
    assert "Not Available" not in sec
    assert "| 指标 | 上周基线 | 当前 | 周环比 |" in sec
    # 没有上周同日基线时显式写「无基线」，不能退化成昨日基线冒充周环比
    assert re.search(r"\| Blocker（未关闭） \| (?:\d+|无基线) \|", sec)


def test_shorten_title_does_not_split_english_word():
    title = "The watch crashed after answering a Voip call and got stuck at the call interface"
    out = pa._shorten_title(title, 55)
    assert len(out) <= 58
    assert out.endswith("…")
    assert "interfac" not in out


def test_shorten_title_keeps_short_and_cjk_titles():
    assert pa._shorten_title("来电持续震动", 55) == "来电持续震动"
    long_cn = "手表在接听来电之后持续震动并且无法停止"
    assert pa._shorten_title(long_cn, 10).endswith("…")


def test_email_assistant_link_and_prefill_source():
    js = open(os.path.join(ROOT, "static", "js", "project_assistant.js"), encoding="utf-8").read()
    assert "/email-assistant?body=" in js
    assert "/mail-assistant" not in js
    email_js = open(os.path.join(ROOT, "static", "js", "page", "email_assistant.js"), encoding="utf-8").read()
    assert '_params.get("body")' in email_js
    assert "_prefillBody" in email_js


def test_email_assistant_route_is_live():
    from app import app
    client = app.test_client()
    resp = client.get("/email-assistant")
    assert resp.status_code == 200


def test_project_assistant_css_has_no_purple_tokens():
    css = open(os.path.join(ROOT, "static", "css", "project_assistant.css"), encoding="utf-8").read().lower()
    assert "#8b7cf6" not in css
    assert "rgba(139,124,246" not in css
    assert "rgba(139, 124, 246" not in css
    assert "var(--pa-accent)" in css
    dashboard = open(os.path.join(ROOT, "static", "css", "project_assistant_dashboard.css"),
                     encoding="utf-8").read().lower()
    assert "#8b7cf6" not in dashboard
