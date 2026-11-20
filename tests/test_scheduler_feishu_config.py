# -*- coding: utf-8 -*-
"""定时任务飞书机器人独立配置回归。"""
import json
import urllib.request

import db.config
from services import scheduler


def _fake_response(payload=b'{"code": 0, "msg": "ok"}', captured=None, url=None):
    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return payload

    def _urlopen(req, timeout=10):
        if captured is not None:
            captured["url"] = req.full_url
            captured["body"] = json.loads(req.data.decode("utf-8"))
        return _Resp()

    return _urlopen


def test_task_level_feishu_fields_are_persisted(tmp_path, monkeypatch):
    monkeypatch.setattr(scheduler, "TASKS_FILE", str(tmp_path / "tasks.json"))
    monkeypatch.setattr(scheduler, "LOGS_FILE", str(tmp_path / "logs.json"))

    task = scheduler.create_task(
        "daily_report", "EKSANTOS", "daily", time_str="07:00",
        email_recipients=["a@example.com"], feishu_notify=True,
        feishu_webhook="https://open.feishu.cn/open-apis/bot/v2/hook/task-bot",
        feishu_secret="task-secret",
    )
    assert task["feishu_webhook"].endswith("task-bot")
    assert task["feishu_secret"] == "task-secret"

    # 旧任务没有这两个字段时，编辑保存也要能补上
    legacy = dict(task)
    legacy.pop("feishu_webhook")
    legacy.pop("feishu_secret")
    (tmp_path / "tasks.json").write_text(
        json.dumps([legacy], ensure_ascii=False), encoding="utf-8"
    )
    updated = scheduler.update_task(
        task["id"],
        feishu_webhook="https://open.feishu.cn/open-apis/bot/v2/hook/new-bot",
        feishu_secret="new-secret",
    )
    assert updated["feishu_webhook"].endswith("new-bot")
    assert updated["feishu_secret"] == "new-secret"


def test_task_webhook_overrides_default_and_empty_falls_back(monkeypatch):
    monkeypatch.setattr(
        db.config, "get_config",
        lambda key, default=None: {
            "webhook_url": "https://open.feishu.cn/open-apis/bot/v2/hook/default",
            "secret": "default-secret",
        },
    )
    captured = {}
    monkeypatch.setattr(urllib.request, "urlopen", _fake_response(captured=captured))

    ok, msg = scheduler._send_feishu_notification(
        "title", "body",
        webhook_url="https://open.feishu.cn/open-apis/bot/v2/hook/task",
        secret="task-secret",
    )
    assert ok, msg
    assert captured["url"].endswith("/task")
    assert captured["body"].get("sign"), "任务专属 secret 应参与签名"

    ok, msg = scheduler._send_feishu_notification("title", "body", webhook_url="", secret="")
    assert ok, msg
    assert captured["url"].endswith("/default")
    assert captured["body"].get("sign"), "默认机器人 secret 应参与签名"
