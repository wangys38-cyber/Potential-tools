# -*- coding: utf-8 -*-
"""V12 P0-2：任务归属、跨用户隔离与审计。

覆盖：
- create_task 写入 owner_id；
- list_tasks 按归属过滤，管理员看全部；
- can_manage 的本人/管理员/他人三态；
- 历史任务缺 owner_id 时迁移为 1；
- 四类写操作（run/update/delete/resend）越权返回 403 且不落库；
- 写操作成功时记录 audit_logs。
"""
import json

import pytest
from flask import Flask, g

from routes import scheduler as routes
from services import scheduler as sched


@pytest.fixture
def task_file(tmp_path, monkeypatch):
    path = tmp_path / "tasks.json"
    path.write_text("[]", encoding="utf-8")
    monkeypatch.setattr(sched, "TASKS_FILE", str(path))
    monkeypatch.setattr(sched, "_OWNER_MIGRATION_DONE", True)
    return path


@pytest.fixture
def app():
    return Flask(__name__)


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def _seed(path, tasks):
    path.write_text(json.dumps(tasks, ensure_ascii=False, indent=2), encoding="utf-8")


def _task(**overrides):
    task = {
        "id": "t1",
        "owner_id": 1,
        "name": "日报",
        "type": "daily_report",
        "project_key": "EKSANTOS",
        "freq": "daily",
        "time": "07:00",
        "enabled": True,
    }
    task.update(overrides)
    return task


# ---------- 服务层 ----------

def test_create_task_records_owner(task_file):
    created = sched.create_task("daily_report", "EKSANTOS", "daily", owner_id=7)
    assert created["owner_id"] == 7
    assert _read(task_file)[0]["owner_id"] == 7


def test_create_task_defaults_to_first_account(task_file):
    created = sched.create_task("daily_report", "EKSANTOS", "daily")
    assert created["owner_id"] == sched.DEFAULT_OWNER_ID


def test_list_tasks_filters_by_owner(task_file):
    _seed(task_file, [_task(id="a", owner_id=1), _task(id="b", owner_id=2)])
    member = {"id": 1, "role": "member"}
    assert [t["id"] for t in sched.list_tasks(member)] == ["a"]


def test_list_tasks_admin_sees_all(task_file):
    _seed(task_file, [_task(id="a", owner_id=1), _task(id="b", owner_id=2)])
    admin = {"id": 99, "role": "admin"}
    assert {t["id"] for t in sched.list_tasks(admin)} == {"a", "b"}


def test_can_manage_matrix():
    task = _task(owner_id=5)
    assert sched.can_manage(task, {"id": 5, "role": "member"}) is True
    assert sched.can_manage(task, {"id": 6, "role": "member"}) is False
    assert sched.can_manage(task, {"id": 6, "role": "admin"}) is True
    assert sched.can_manage(task, {"id": 6, "is_admin": True}) is True
    assert sched.can_manage(task, None) is False


def test_legacy_task_without_owner_migrates(task_file, monkeypatch):
    _seed(task_file, [_task(id="legacy", owner_id=None)])
    monkeypatch.setattr(sched, "_OWNER_MIGRATION_DONE", False)
    sched._migrate_task_owners()
    assert _read(task_file)[0]["owner_id"] == 1
    assert sched._task_owner({}) == 1


# ---------- 路由层 ----------

def test_run_other_users_task_returns_403(app, monkeypatch):
    monkeypatch.setattr(routes.sched, "get_task", lambda tid: _task(owner_id=2))
    with app.test_request_context('/api/scheduler/tasks/t1/run', method='POST'):
        g.user = {"id": 1, "role": "member"}
        response, code = routes.run_task_now("t1")
    assert code == 403
    assert response.get_json()["error"] == "无权操作该任务"


def test_update_other_users_task_returns_403_and_keeps_data(app, monkeypatch):
    called = []
    monkeypatch.setattr(routes.sched, "get_task", lambda tid: _task(owner_id=2))
    monkeypatch.setattr(routes.sched, "update_task", lambda *a, **k: called.append(k))
    with app.test_request_context('/api/scheduler/tasks/t1', method='PUT', json={}):
        g.user = {"id": 1, "role": "member"}
        response, code = routes.update_task("t1")
    assert code == 403
    assert called == []


def test_delete_other_users_task_returns_403(app, monkeypatch):
    monkeypatch.setattr(routes.sched, "get_task", lambda tid: _task(owner_id=2))
    with app.test_request_context('/api/scheduler/tasks/t1', method='DELETE'):
        g.user = {"id": 1, "role": "member"}
        response, code = routes.delete_task("t1")
    assert code == 403


def test_resend_other_users_task_returns_403(app, monkeypatch):
    monkeypatch.setattr(routes.sched, "get_task", lambda tid: _task(owner_id=2))
    called = []
    monkeypatch.setattr(routes.sched, "resend_notifications", lambda *a: called.append(a))
    with app.test_request_context('/api/scheduler/tasks/t1/resend', method='POST',
                                  json={"channels": ["email"]}):
        g.user = {"id": 1, "role": "member"}
        response, code = routes.resend_task_notifications("t1")
    assert code == 403
    assert called == []


def test_update_strips_owner_and_id_fields(app, monkeypatch):
    captured = {}

    def fake_update(task_id, **kwargs):
        captured.update(kwargs)
        return _task(**kwargs)

    monkeypatch.setattr(routes.sched, "get_task", lambda tid: _task(owner_id=1))
    monkeypatch.setattr(routes.sched, "update_task", fake_update)
    with app.test_request_context('/api/scheduler/tasks/t1', method='PUT',
                                  json={"owner_id": 9, "id": "hacked", "enabled": False}):
        g.user = {"id": 1, "role": "member"}
        response = routes.update_task("t1")
    assert response.status_code == 200
    assert "owner_id" not in captured and "id" not in captured
    assert captured["enabled"] is False


def test_write_operation_records_audit(app, monkeypatch):
    events = []
    monkeypatch.setattr(routes.db, "add_audit_log", lambda *a, **k: events.append((a, k)))
    monkeypatch.setattr(routes.sched, "get_task", lambda tid: _task(owner_id=1))
    monkeypatch.setattr(routes.sched, "delete_task", lambda tid: True)
    with app.test_request_context('/api/scheduler/tasks/t1', method='DELETE'):
        g.user = {"id": 1, "role": "member"}
        routes.delete_task("t1")
    assert events and events[0][0][1] == "scheduler.task.delete"


def test_list_endpoint_only_returns_own_tasks(app, monkeypatch):
    own = _task(id="own", owner_id=1)
    monkeypatch.setattr(routes.sched, "list_tasks", lambda user: [own])
    with app.test_request_context('/api/scheduler/tasks'):
        g.user = {"id": 1, "role": "member"}
        response = routes.list_tasks()
    tasks = response.get_json()["data"]["tasks"]
    assert [t["id"] for t in tasks] == ["own"]
