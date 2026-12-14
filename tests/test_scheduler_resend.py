# -*- coding: utf-8 -*-
"""P0-3 通知补发：产物落盘、只重发不重跑、通道路由与冷却。"""
import os

import pytest

from services import scheduler as sched


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, tmp_path):
    """隔离产物目录与日志写入，避免测试污染真实 data/。"""
    monkeypatch.setattr(sched, "ARTIFACT_DIR", str(tmp_path / "artifacts"))
    monkeypatch.setattr(sched, "record_resend", lambda *a, **k: None)
    sched._last_resend.clear()
    yield
    sched._last_resend.clear()


def _task(**overrides):
    task = {
        "id": "t1",
        "name": "每日日报",
        "type": "daily_report",
        "email_recipients": ["a@b.com"],
        "feishu_notify": False,
    }
    task.update(overrides)
    return task


def _run(tmp_path, email_html=None, feishu_text=None, started_at="2026-12-03 08:00:00"):
    folder = tmp_path / "artifacts" / "t1"
    folder.mkdir(parents=True, exist_ok=True)
    artifacts = {}
    for kind, content in (("email_html", email_html), ("feishu_text", feishu_text)):
        if content is None:
            continue
        path = folder / f"run.{kind}"
        path.write_text(content, encoding="utf-8")
        artifacts[kind] = str(path)
    return {
        "task_id": "t1",
        "status": "success",
        "started_at": started_at,
        "artifacts": artifacts,
    }


def test_resend_email_uses_artifact_without_rerun(monkeypatch, tmp_path):
    sent = {}

    def fake_send(to, subject, html, inline_images=None):
        sent.update(to=to, subject=subject, html=html)
        return True, "sent"

    monkeypatch.setattr(sched, "get_task", lambda tid: _task())
    monkeypatch.setattr(sched, "get_latest_run", lambda tid: _run(tmp_path, email_html="<p>正文</p>"))
    monkeypatch.setattr(sched, "_send_scheduler_email", fake_send)

    results, error = sched.resend_notifications("t1", ["email"])

    assert error is None
    assert results["email"]["ok"] is True
    assert sent["to"] == ["a@b.com"]
    assert "【补发】" in sent["subject"]
    assert sent["html"] == "<p>正文</p>"


def test_resend_email_without_artifact_asks_for_rerun(monkeypatch, tmp_path):
    monkeypatch.setattr(sched, "get_task", lambda tid: _task())
    monkeypatch.setattr(sched, "get_latest_run", lambda tid: _run(tmp_path))

    results, error = sched.resend_notifications("t1", ["email"])

    assert error is None
    assert results["email"]["ok"] is False
    assert "重新执行" in results["email"]["message"]


def test_resend_feishu_requires_enabled_notify(monkeypatch, tmp_path):
    monkeypatch.setattr(sched, "get_task", lambda tid: _task(feishu_notify=False))
    monkeypatch.setattr(sched, "get_latest_run", lambda tid: _run(tmp_path, feishu_text="内容"))

    results, _ = sched.resend_notifications("t1", ["feishu"])

    assert results["feishu"]["ok"] is False
    assert "未启用" in results["feishu"]["message"]


def test_resend_unknown_task_reports_error(monkeypatch):
    monkeypatch.setattr(sched, "get_task", lambda tid: None)

    results, error = sched.resend_notifications("missing", ["email"])

    assert results is None
    assert error == "任务不存在"


def test_resend_cooldown_blocks_second_send(monkeypatch, tmp_path):
    calls = []

    def fake_send(*args, **kwargs):
        calls.append(1)
        return True, "sent"

    monkeypatch.setattr(sched, "get_task", lambda tid: _task())
    monkeypatch.setattr(sched, "get_latest_run", lambda tid: _run(tmp_path, email_html="<p>x</p>"))
    monkeypatch.setattr(sched, "_send_scheduler_email", fake_send)

    first, _ = sched.resend_notifications("t1", ["email"])
    second, _ = sched.resend_notifications("t1", ["email"])

    assert first["email"]["ok"] is True
    assert second["email"]["ok"] is False
    assert "1 分钟" in second["email"]["message"]
    assert len(calls) == 1


def test_save_artifact_keeps_latest_ten(tmp_path):
    for index in range(12):
        path = sched._save_artifact(
            "t1", f"2026-12-03 08:{index:02d}:00", "email_html", f"<p>{index}</p>"
        )
        assert path and os.path.exists(path)

    folder = tmp_path / "artifacts" / "t1"
    files = [f for f in os.listdir(folder) if f.endswith(".email_html")]
    assert len(files) == 10
