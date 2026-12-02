# -*- coding: utf-8 -*-
"""V12 P1-1：可观测性聚合（只读）。"""
import json
from datetime import datetime, timedelta

import pytest

from services import observability
from services import scheduler as sched


def _line(ts, path, duration, status=200):
    payload = {"method": "GET", "path": path, "status": status, "duration_ms": duration}
    return "%s - INFO - %s\n" % (ts.strftime("%Y-%m-%d %H:%M:%S"), json.dumps(payload))


@pytest.fixture
def app_log(tmp_path, monkeypatch):
    path = tmp_path / "app.log"
    monkeypatch.setattr(observability, "APP_LOG", str(path))
    return path


def test_http_metrics_percentiles_and_slowest(app_log):
    now = datetime.now()
    rows = []
    # /api/a 3 次，平均 100ms；/api/b 1 次，超高但样本不足不进 Top
    for i, ms in enumerate([80, 100, 120]):
        rows.append(_line(now - timedelta(minutes=i), "/api/a", ms))
    rows.append(_line(now, "/api/tasks/12345", 900))
    rows.append(_line(now - timedelta(days=9), "/api/old", 5))
    app_log.write_text("".join(rows), encoding="utf-8")

    metrics = observability.http_metrics(days=7)
    assert metrics["requests"] == 4
    assert metrics["p50_ms"] is not None
    assert metrics["p95_ms"] >= metrics["p50_ms"]
    assert metrics["slowest"][0]["path"] == "/api/a"
    assert metrics["slowest"][0]["count"] == 3
    assert str(metrics["status"]["200"]) == "4"


def test_http_metrics_handles_missing_log(tmp_path, monkeypatch):
    monkeypatch.setattr(observability, "APP_LOG", str(tmp_path / "nope.log"))
    assert observability.http_metrics(7)["requests"] == 0


def _log(**overrides):
    base = {
        "task_id": "t1",
        "task_name": "santos 每日日报",
        "status": "success",
        "started_at": "2026-12-02 19:23:12",
        "finished_at": "2026-12-02 19:25:12",
        "message": "邮件已发送",
        "deliveries": {"email": {"state": "ok"}, "feishu": {"state": "failed"}},
    }
    base.update(overrides)
    return base


def test_task_metrics_success_rate_and_top_failures(monkeypatch):
    logs = [
        _log(),
        _log(status="failed", started_at="2026-12-01 19:00:00",
             finished_at="2026-12-01 19:00:30", message="SMTP 超时"),
        _log(status="failed", started_at="2026-12-01 20:00:00",
             finished_at="2026-12-01 20:00:30", message="登录失败"),
    ]
    monkeypatch.setattr(sched, "_load_logs", lambda: logs)
    metrics = observability.task_metrics(days=30)
    assert metrics["runs"] == 3
    assert metrics["success"] == 1 and metrics["failed"] == 2
    assert metrics["success_rate"] == 0.333
    assert metrics["top_failures"][0]["count"] == 2
    assert metrics["avg_duration_s"] in (30.0, 60.0, 120.0)


def test_notification_metrics_prefers_deliveries(monkeypatch):
    monkeypatch.setattr(sched, "_load_logs", lambda: [
        _log(),
        _log(deliveries={"email": {"state": "failed"}, "feishu": {"state": "ok"}}),
    ])
    counts = observability.notification_metrics(days=30)
    assert counts["email"] == {"ok": 1, "failed": 1}
    assert counts["feishu"] == {"ok": 1, "failed": 1}


def test_notification_metrics_falls_back_to_message(monkeypatch):
    monkeypatch.setattr(sched, "_load_logs", lambda: [
        _log(deliveries={}, message="日报已生成，SMTP未配置，请先在设置中配置邮箱"),
    ])
    counts = observability.notification_metrics(days=30)
    assert counts["email"]["failed"] == 1


def test_process_metrics_counts_starts(tmp_path, monkeypatch):
    path = tmp_path / "watchdog.log"
    now = datetime.now()
    path.write_text(
        "%s watchdog started (pid=1)\n"
        "%s port 5000 not listening, starting server\n"
        "%s port 5000 not listening, starting server\n"
        % ((now - timedelta(minutes=50)).strftime("%Y-%m-%d %H:%M:%S"),
           (now - timedelta(minutes=40)).strftime("%Y-%m-%d %H:%M:%S"),
           (now - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S")),
        encoding="utf-8",
    )
    monkeypatch.setattr(observability, "WATCHDOG_LOG", str(path))
    result = observability.process_metrics(days=7)
    assert result["server_starts"] == 2
    assert result["watchdog_starts"] == 1
    assert result["last_start_at"] is not None


def test_collect_marks_warning_when_success_rate_low(monkeypatch):
    monkeypatch.setattr(observability, "http_metrics", lambda days: {
        "requests": 0, "p50_ms": None, "p95_ms": None, "slowest": [], "status": {}})
    monkeypatch.setattr(observability, "process_metrics", lambda days: {
        "server_starts": 6, "watchdog_starts": 2, "last_start_at": "2026-12-03 01:48:59"})
    monkeypatch.setattr(observability, "task_metrics", lambda days: {
        "runs": 10, "success": 3, "failed": 7, "success_rate": 0.3,
        "avg_duration_s": 12.0, "top_failures": []})
    monkeypatch.setattr(observability, "notification_metrics", lambda days: {
        "email": {"ok": 0, "failed": 2}, "feishu": {"ok": 0, "failed": 0}})
    result = observability.collect(7)
    assert result["status"] == "warn"
    assert len(result["alerts"]) >= 2
