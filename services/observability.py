# -*- coding: utf-8 -*-
"""运行可观测性聚合（V12 P1-1）。

只读模块：不写日志、不改任务文件，供 `GET /api/system/metrics` 与仪表盘卡片使用。

数据来源：
- `data/scheduler/logs.json`：任务执行记录（成功率、耗时、失败 Top、通知投递）
- `logs/app.log`：请求日志中的 JSON 行（duration_ms、path、status）
- `logs/watchdog.log`：守护进程启动与重启记录
"""
import json
import os
import re
from collections import defaultdict, deque
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG_DIR = os.path.join(ROOT, "logs")
APP_LOG = os.path.join(LOG_DIR, "app.log")
WATCHDOG_LOG = os.path.join(LOG_DIR, "watchdog.log")

_TS_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})")
_ID_RE = re.compile(r"/(?:task|note|doc|report|user)_[A-Za-z0-9_-]+")


def _read_lines(path, max_lines=200000):
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return list(deque(f, maxlen=max_lines))
    except OSError:
        return []


def _parse_ts(value):
    if not value:
        return None
    try:
        return datetime.strptime(str(value)[:19], "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None


def _percentile(values, ratio):
    if not values:
        return None
    ordered = sorted(values)
    index = int(round((len(ordered) - 1) * ratio))
    return round(ordered[index], 1)


def _mean(values):
    return round(sum(values) / len(values), 1) if values else None


def _normalize_path(path):
    """把 /tasks/123、/notes/task_xxx 这类路径收敛，避免慢接口被 id 打散。"""
    path = _ID_RE.sub("/:id", path or "")
    path = re.sub(r"/\d+", "/:id", path)
    return path


def http_metrics(days=7):
    """从 app.log 的 JSON 行统计接口耗时与慢接口。"""
    cutoff = datetime.now() - timedelta(days=days)
    durations = []
    status_counts = defaultdict(int)
    by_path = defaultdict(list)
    total_lines = 0

    for line in _read_lines(APP_LOG):
        if "duration_ms" not in line:
            continue
        ts_match = _TS_RE.match(line)
        ts = _parse_ts(ts_match.group(1)) if ts_match else None
        if ts and ts < cutoff:
            continue
        brace = line.find("{")
        if brace < 0:
            continue
        try:
            payload = json.loads(line[brace:])
        except (ValueError, TypeError):
            continue
        duration = payload.get("duration_ms")
        if not isinstance(duration, (int, float)):
            continue
        total_lines += 1
        durations.append(float(duration))
        status_counts[str(payload.get("status", "unknown"))] += 1
        by_path[_normalize_path(payload.get("path", ""))].append(float(duration))

    slow = []
    for path, values in by_path.items():
        if len(values) < 3:
            continue
        slow.append({
            "path": path,
            "count": len(values),
            "avg_ms": _mean(values),
            "p95_ms": _percentile(values, 0.95),
        })
    slow.sort(key=lambda item: (item["avg_ms"] or 0), reverse=True)

    return {
        "requests": total_lines,
        "p50_ms": _percentile(durations, 0.50),
        "p95_ms": _percentile(durations, 0.95),
        "slowest": slow[:5],
        "status": dict(sorted(status_counts.items(), key=lambda kv: -kv[1])[:6]),
    }


def task_metrics(days=7):
    """任务成功率、平均耗时、连续失败 Top3。"""
    from services import scheduler

    cutoff = datetime.now() - timedelta(days=days)
    logs = scheduler._load_logs()
    runs = []
    for log in logs:
        ts = _parse_ts(log.get("started_at"))
        if not ts or ts < cutoff:
            continue
        if log.get("status") not in ("success", "failed"):
            continue
        duration = None
        finished = _parse_ts(log.get("finished_at"))
        if finished and finished >= ts:
            duration = (finished - ts).total_seconds()
        runs.append((log, duration))

    success = sum(1 for log, _ in runs if log.get("status") == "success")
    failed = len(runs) - success
    durations = [d for _, d in runs if d is not None]

    failures = defaultdict(lambda: {"count": 0, "last_error": "", "last_at": ""})
    for log, _ in runs:
        if log.get("status") != "failed":
            continue
        name = log.get("task_name") or log.get("task_id") or "未知任务"
        item = failures[name]
        item["count"] += 1
        item["last_error"] = (log.get("message") or "")[:160]
        item["last_at"] = log.get("started_at") or ""
    top = [
        {"task": name, **value}
        for name, value in sorted(failures.items(), key=lambda kv: -kv[1]["count"])[:3]
    ]

    return {
        "runs": len(runs),
        "success": success,
        "failed": failed,
        "success_rate": round(success / len(runs), 3) if runs else None,
        "avg_duration_s": round(sum(durations) / len(durations), 1) if durations else None,
        "top_failures": top,
    }


def notification_metrics(days=7):
    """近 N 天邮件/飞书投递成败。优先用 deliveries 字段，旧日志用消息兜底。"""
    from services import scheduler

    cutoff = datetime.now() - timedelta(days=days)
    logs = scheduler._load_logs()
    counts = {
        "email": {"ok": 0, "failed": 0},
        "feishu": {"ok": 0, "failed": 0},
    }

    for log in logs:
        ts = _parse_ts(log.get("started_at"))
        if not ts or ts < cutoff:
            continue
        deliveries = log.get("deliveries") or {}
        seen = False
        for channel, info in deliveries.items():
            if channel not in counts or not isinstance(info, dict):
                continue
            state = info.get("state")
            if state == "ok":
                counts[channel]["ok"] += 1
                seen = True
            elif state == "failed":
                counts[channel]["failed"] += 1
                seen = True
        if seen:
            continue
        message = log.get("message") or ""
        if "SMTP未配置" in message or "SMTP 未配置" in message:
            counts["email"]["failed"] += 1
        elif "邮件已发送" in message:
            counts["email"]["ok"] += 1
        if "飞书未配置" in message or "webhook" in message.lower():
            counts["feishu"]["failed"] += 1
        elif "飞书已发送" in message:
            counts["feishu"]["ok"] += 1

    return counts


def process_metrics(days=7):
    """watchdog 启动/重启次数与最近一次启动时间。"""
    cutoff = datetime.now() - timedelta(days=days)
    starts = 0
    restarts = 0
    last_start = None
    for line in _read_lines(WATCHDOG_LOG):
        ts_match = _TS_RE.match(line)
        ts = _parse_ts(ts_match.group(1)) if ts_match else None
        if ts and ts < cutoff:
            continue
        if "starting server" in line:
            starts += 1
            if ts:
                last_start = ts.strftime("%Y-%m-%d %H:%M:%S")
        elif "watchdog started" in line:
            restarts += 1
    return {
        "server_starts": starts,
        "watchdog_starts": restarts,
        "last_start_at": last_start,
    }


def collect(days=7):
    """汇总所有指标，并给出可直接渲染的健康结论。"""
    days = max(1, min(int(days or 7), 90))
    tasks = task_metrics(days)
    http = http_metrics(days)
    process = process_metrics(days)
    notifications = notification_metrics(days)

    alerts = []
    if tasks["success_rate"] is not None and tasks["success_rate"] < 0.8:
        alerts.append(f"任务成功率 {tasks['success_rate'] * 100:.0f}%，低于 80%")
    if http["p95_ms"] is not None and http["p95_ms"] > 1500:
        alerts.append(f"接口 P95 {http['p95_ms']}ms，高于 1500ms")
    if process["server_starts"] > 3:
        alerts.append(f"近 {days} 天服务启动 {process['server_starts']} 次")
    email = notifications["email"]
    if email["failed"] and not email["ok"]:
        alerts.append("邮件全部投递失败，检查 SMTP 配置")

    return {
        "window_days": days,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "status": "warn" if alerts else "ok",
        "alerts": alerts,
        "tasks": tasks,
        "http": http,
        "process": process,
        "notifications": notifications,
    }
