# -*- coding: utf-8 -*-
"""定时任务列表接口只读回归：轮询读取不能推进 next_run，否则会抢跑并跳过到点任务。"""
from flask import Flask

from routes import scheduler as scheduler_routes


def test_list_tasks_does_not_advance_overdue_next_run(monkeypatch):
    overdue_task = {
        "id": "task_test_overdue",
        "name": "EKSANTOS每日日报",
        "type": "daily_report",
        "project_key": "EKSANTOS",
        "freq": "daily",
        "time": "07:00",
        "enabled": True,
        "next_run": "2026-11-17 07:00:00",
    }
    updates = []

    monkeypatch.setattr(scheduler_routes.sched, "list_tasks", lambda user=None: [overdue_task])
    monkeypatch.setattr(
        scheduler_routes.sched,
        "update_task",
        lambda *args, **kwargs: updates.append((args, kwargs)),
    )

    app = Flask(__name__)
    with app.app_context():
        response = scheduler_routes.list_tasks()

    assert response.status_code == 200
    assert updates == [], "GET /tasks 只能读取，不能推进 next_run"
    assert response.get_json()["data"]["tasks"][0]["next_run"] == "2026-11-17 07:00:00"
