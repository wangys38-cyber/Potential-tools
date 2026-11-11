# -*- coding: utf-8 -*-
"""计划库里程碑（/plan-generator）读取。

日报的主里程碑以计划库为准：优先取「最新进行中阶段」之后的里程碑序列，
下一个待完成 gate 作为 Primary Milestone（例如 Santos 的 MR0 FC）。
计划库不可用时返回 None，调用方回退到 data/milestone_config.json。
"""
import json
import datetime
import logging

from sqlalchemy import text
from db.base import engine

logger = logging.getLogger(__name__)

UPCOMING = ("in-progress", "pending", "todo", "not-started")


def _to_date(value):
    try:
        s = str(value or "").strip()
        if not s:
            return None
        return datetime.datetime.strptime(s[:10], "%Y-%m-%d").date()
    except Exception:
        return None


def _milestones(nodes):
    out = []
    for pos, n in enumerate(nodes or []):
        if not isinstance(n, dict) or not n.get("isMilestone"):
            continue
        d = _to_date(n.get("date") or n.get("planDate"))
        if not d:
            continue
        out.append({
            "name": str(n.get("name") or "").strip(),
            "category": str(n.get("category") or "").strip(),
            "date": d,
            "status": str(n.get("status") or "").strip().lower(),
            "index": int(n.get("index") if n.get("index") is not None else pos),
        })
    return sorted(out, key=lambda x: x["date"])


def build_schedule(nodes, today=None):
    """从计划节点里选出当前阶段与 Primary Milestone。

    规则：先取不早于今天的第一个 pending 里程碑作为主 gate（跳过 xxx start），
    再以该里程碑所属分类的最早节点为阶段起点，按节点顺序取之后的里程碑。
    没有 pending 时取最晚一个 in-progress。
    """
    today = today or datetime.date.today()
    ms = _milestones(nodes)
    if not ms:
        return None

    active = [m for m in ms if m["status"] == "in-progress"]
    pending = [m for m in ms if m["date"] >= today and m["status"] in UPCOMING
               and "start" not in m["name"].lower()]

    if pending:
        primary = pending[0]
    elif active:
        primary = max(active, key=lambda x: x["date"])
    else:
        primary = ms[-1]

    category = primary["category"]
    if category:
        same = [m for m in ms if m["category"] == category]
        start_index = min(m["index"] for m in same)
    else:
        prior = [m for m in ms if m["index"] <= primary["index"]]
        start_index = max((m["index"] for m in prior if m["status"] == "in-progress"),
                          default=primary["index"])

    phase = [m for m in ms if m["index"] >= start_index]
    label = primary["category"] or primary["name"]
    return {
        "primary": primary,
        "primary_label": label,
        "gate_date": primary["date"],
        "phase_start": phase[0]["date"],
        "milestones": phase,
    }


def get_plan_schedule(project_name, user_id=1):
    """按项目名匹配计划库（如 Santos -> Santos 软件计划），返回 build_schedule 结果。"""
    name = str(project_name or "").strip()
    if not name:
        return None
    try:
        with engine.connect() as conn:
            row = conn.execute(text(
                "SELECT name, nodes FROM plans WHERE user_id = :uid AND name LIKE :pat "
                "ORDER BY updated_at DESC LIMIT 1"
            ), {"uid": user_id, "pat": f"%{name}%"}).fetchone()
        if not row:
            return None
        nodes = json.loads(row._mapping["nodes"] or "[]")
        schedule = build_schedule(nodes)
        if schedule:
            schedule["plan_name"] = row._mapping["name"]
        return schedule
    except Exception as e:
        logger.warning("读取计划库里程碑失败: %s", e)
        return None
