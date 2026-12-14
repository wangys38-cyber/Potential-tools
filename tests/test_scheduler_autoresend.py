# -*- coding: utf-8 -*-
"""投递失败自动补发：开机后 DNS 未就绪导致日报邮件整批失败时，稍后自动重发。

真实事故（2026-12-11 08:01）：定时任务在开机 3 分钟内触发，smtp.qq.com 解析不到，
两条日报的邮件和飞书全部失败；报告与笔记都生成了，只是没送出去。原来是等人工点补发。
"""
import json
from datetime import datetime, timedelta

import pytest

from services import scheduler as sched


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    logs_file = tmp_path / "logs.json"
    monkeypatch.setattr(sched, "LOGS_FILE", str(logs_file))
    monkeypatch.setattr(sched, "ARTIFACT_DIR", str(tmp_path / "artifacts"))
    monkeypatch.setattr(sched, "record_resend", lambda *a, **k: None)
    monkeypatch.setattr(sched.reliability, "claim", lambda *a, **k: None)
    monkeypatch.setattr(sched.reliability, "daily_key",
                        lambda *a, **k: "k")
    return tmp_path


def _seed(tmp_path, started, deliveries=None, message="日报已生成并保存"):
    folder = tmp_path / "artifacts" / "t1"
    folder.mkdir(parents=True, exist_ok=True)
    mail = folder / "run.email_html"
    mail.write_text("<p>日报正文</p>", encoding="utf-8")
    log = {
        "task_id": "t1",
        "task_name": "每日日报",
        "task_type": "daily_report",
        "project_key": "EKARCEAULT",
        "status": "success",
        "started_at": started.strftime("%Y-%m-%d %H:%M:%S"),
        "message": message + "，邮件发送失败: [Errno 11001] getaddrinfo failed",
        "partial": True,
        "artifacts": {"email_html": str(mail)},
        "deliveries": deliveries if deliveries is not None else {
            "email": {"state": "failed", "reason": "邮件发送失败: [Errno 11001] getaddrinfo failed"},
        },
    }
    with open(sched.LOGS_FILE, "w", encoding="utf-8") as f:
        json.dump([log], f, ensure_ascii=False)
    return log


def _read_log():
    with open(sched.LOGS_FILE, encoding="utf-8") as f:
        return json.load(f)[0]


def _task():
    return {"id": "t1", "name": "每日日报", "type": "daily_report",
            "project_key": "EKARCEAULT", "email_recipients": ["a@b.com"],
            "feishu_notify": False}


def test_failed_email_is_auto_resent_after_backoff(monkeypatch, tmp_path):
    started = datetime(2026, 12, 11, 8, 1, 19)
    _seed(tmp_path, started)
    sent = {}

    def fake_send(to, subject, html, inline_images=None):
        sent.update(to=to, subject=subject, html=html)
        return True, "邮件发送成功"

    monkeypatch.setattr(sched, "get_task", lambda tid: _task())
    monkeypatch.setattr(sched, "_send_scheduler_email", fake_send)

    handled = sched._auto_resend_pending(now=started + timedelta(minutes=5))

    assert handled and handled[0][2] is True
    assert sent["to"] == ["a@b.com"]
    assert "项目日报" in sent["subject"] and "2026-12-11" in sent["subject"]
    assert sent["html"] == "<p>日报正文</p>"
    log = _read_log()
    assert log["deliveries"]["email"]["state"] == "ok"
    assert log["partial"] is False
    assert "自动补发成功" in log["message"]


def test_no_resend_before_backoff_window(monkeypatch, tmp_path):
    started = datetime(2026, 12, 11, 8, 1, 19)
    _seed(tmp_path, started)
    calls = []
    monkeypatch.setattr(sched, "get_task", lambda tid: _task())
    monkeypatch.setattr(sched, "_send_scheduler_email",
                        lambda *a, **k: (calls.append(1), (True, "ok"))[1])

    handled = sched._auto_resend_pending(now=started + timedelta(minutes=1))

    assert handled == []
    assert calls == []
    assert _read_log()["deliveries"]["email"]["state"] == "failed"


def test_auto_resend_gives_up_after_max_attempts(monkeypatch, tmp_path):
    started = datetime(2026, 12, 11, 8, 0, 0)
    _seed(tmp_path, started, deliveries={
        "email": {"state": "failed", "reason": "getaddrinfo failed",
                  "auto_retry": len(sched.AUTO_RESEND_DELAYS_MIN)}})
    calls = []
    monkeypatch.setattr(sched, "get_task", lambda tid: _task())
    monkeypatch.setattr(sched, "_send_scheduler_email",
                        lambda *a, **k: (calls.append(1), (True, "ok"))[1])

    assert sched._auto_resend_pending(now=started + timedelta(hours=2)) == []
    assert calls == []


def test_auto_resend_counts_failed_attempt(monkeypatch, tmp_path):
    started = datetime(2026, 12, 11, 8, 0, 0)
    _seed(tmp_path, started)
    monkeypatch.setattr(sched, "get_task", lambda tid: _task())
    monkeypatch.setattr(sched, "_send_scheduler_email",
                        lambda *a, **k: (False, "邮件发送失败: timed out"))

    sched._auto_resend_pending(now=started + timedelta(minutes=4))

    log = _read_log()
    assert log["deliveries"]["email"]["auto_retry"] == 1
    assert log["deliveries"]["email"]["state"] == "failed"


def test_transient_error_classification():
    assert sched._is_transient("邮件发送失败: [Errno 11001] getaddrinfo failed")
    assert sched._is_transient("<urlopen error [Errno 11001] getaddrinfo failed>")
    assert sched._is_transient("timed out")
    assert not sched._is_transient("SMTP密码未配置")
    assert not sched._is_transient("(535, b'Error: authentication failed')")


def test_wait_dns_fails_fast_when_unresolvable(monkeypatch):
    monkeypatch.setattr(sched, "_dns_ready", lambda host, port=None: False)
    assert sched._wait_dns("no-such-host.invalid", wait_seconds=0) is False


def test_feishu_text_keeps_full_report_content():
    """飞书正文必须和邮件正文同源：完整日报，而不是几行摘要。"""
    md = (
        "## AIW Daily Executive Report — Arceau_lite\n\n"
        "### 1. 执行摘要\n\n"
        "**结论。** CP0 集成签收 9/9。\n\n"
        "### 4. 里程碑就绪\n\n"
        "| 里程碑 | 计划日期 | 状态 |\n"
        "|---|---|---|\n"
        "| CP1 | 2026-12-19 | 进行中 |\n\n"
        "![趋势图](data:image/svg+xml)<svg aria-label=\"Bug 每日新增\"><path d=\"M0 0\"/></svg>\n\n"
        "<sub>数据可信度：快照 2026-12-10</sub>\n"
    )
    text = sched._report_md_to_feishu_text(md)
    assert "AIW Daily Executive Report" in text
    assert "执行摘要" in text and "CP0 集成签收 9/9" in text
    assert "数据可信度：快照 2026-12-10" in text
    # 表格转成可读的单行，不再留竖线；Markdown 标记和 SVG 都清掉
    assert "CP1｜2026-12-19｜进行中" in text
    assert "**" not in text
    assert not any(line.startswith("|") for line in text.splitlines())
    assert "<svg" not in text and "path" not in text


def test_feishu_text_truncates_overlong_report():
    md = "\n".join(f"第 {i} 行：某某问题的说明" for i in range(3000))
    text = sched._report_md_to_feishu_text(md, limit=200)
    assert len(text) < 300
    assert "完整版请查看邮件" in text