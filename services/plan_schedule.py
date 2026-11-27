# -*- coding: utf-8 -*-
"""计划库里程碑（/plan-generator）读取。

日报的主里程碑以计划库为准：优先取「最新进行中阶段」之后的里程碑序列，
下一个待完成 gate 作为 Primary Milestone（例如 Santos 的 MR0 FC）。
计划库不可用时返回 None，调用方回退到 data/milestone_config.json。
"""
import json
import datetime
import logging
import re
import threading
import time

from sqlalchemy import text
from db.base import engine

logger = logging.getLogger(__name__)

UPCOMING = ("in-progress", "pending", "todo", "not-started")

# 计划库读取缓存：日报、周报、飞书通知会连续读同一批计划，
# 60 秒内复用一次查询结果；计划保存/删除时主动失效。
_PLAN_CACHE = {}
_PLAN_CACHE_TTL = 60
_PLAN_CACHE_LOCK = threading.Lock()


def invalidate_plan_cache(user_id=None):
    with _PLAN_CACHE_LOCK:
        if user_id is None:
            _PLAN_CACHE.clear()
        else:
            _PLAN_CACHE.pop(int(user_id), None)


def _load_plans(user_id):
    uid = int(user_id)
    now = time.monotonic()
    with _PLAN_CACHE_LOCK:
        hit = _PLAN_CACHE.get(uid)
        if hit and now - hit[0] < _PLAN_CACHE_TTL:
            return hit[1]
    with engine.connect() as conn:
        rows = conn.execute(text(
            "SELECT id, name, nodes, meta, updated_at FROM plans "
            "WHERE user_id = :uid ORDER BY updated_at DESC"
        ), {"uid": uid}).fetchall()
    plans = []
    for row in rows:
        m = row._mapping
        try:
            nodes = json.loads(m["nodes"] or "[]")
        except (json.JSONDecodeError, TypeError):
            nodes = []
        try:
            meta = json.loads(m["meta"] or "{}")
        except (json.JSONDecodeError, TypeError):
            meta = {}
        if not isinstance(meta, dict):
            meta = {}
        plans.append({
            "id": m["id"],
            "name": str(m["name"] or ""),
            "nodes": nodes if isinstance(nodes, list) else [],
            "meta": meta,
            "project_key": str(meta.get("projectKey") or meta.get("project_key") or "").strip().upper(),
            "updated_at": float(m["updated_at"] or 0),
        })
    with _PLAN_CACHE_LOCK:
        _PLAN_CACHE[uid] = (now, plans)
    return plans


def _norm_name(value):
    return re.sub(r"[\s_\-]+", " ", str(value or "").strip().lower())


def _match_score(plan_name, project_name):
    """计划名与项目名的匹配分：整名最高，其次按词边界包含，避免子串误配。"""
    plan = _norm_name(plan_name)
    project = _norm_name(project_name)
    if not plan or not project:
        return 0
    if plan == project:
        return 100
    if re.search(r"(?<![0-9a-z])" + re.escape(project) + r"(?![0-9a-z])", plan):
        return 60 + len(project)
    return 0


def _find_plan(project_name, keyword=None, user_id=1, project_key=None):
    """按项目名/项目代号匹配计划。

    计划名不一定包含项目名（如 Arceau lite 的「bring up 计划」），
    因此额外支持用计划 meta.projectKey 精确匹配 project_key。
    """
    project = str(project_name or "").strip()
    key = str(project_key or "").strip().upper()
    if not project and not key:
        return None
    kw = _norm_name(keyword) if keyword else ""
    best = None
    best_score = 0
    for plan in _load_plans(user_id):
        if kw and kw not in _norm_name(plan["name"]):
            continue
        score = _match_score(plan["name"], project) if project else 0
        if key and plan.get("project_key") == key:
            score = max(score, 100)
        if score > best_score:
            best, best_score = plan, score
    if not best:
        return None
    return dict(best)


def _to_date(value):
    try:
        s = str(value or "").strip()
        if not s:
            return None
        return datetime.datetime.strptime(s[:10], "%Y-%m-%d").date()
    except Exception:
        return None


def _milestones(nodes):
    """返回计划中的里程碑节点，保留未填日期的节点（date=None）。

    报告里的里程碑表要完整呈现计划库中的阶段（如 MR0 的 CF / RRR 可能尚未排期），
    因此这里不再丢弃无日期节点；排期计算只使用有日期的节点。
    顺序按计划节点 index，保证与「生成计划」中的先后一致。
    """
    out = []
    for pos, n in enumerate(nodes or []):
        if not isinstance(n, dict) or not n.get("isMilestone"):
            continue
        out.append({
            "name": str(n.get("name") or "").strip(),
            "category": str(n.get("category") or "").strip(),
            "date": _to_date(n.get("date") or n.get("planDate")),
            "status": str(n.get("status") or "").strip().lower(),
            "index": int(n.get("index") if n.get("index") is not None else pos),
        })
    return sorted(out, key=lambda x: (x["index"], x["date"] or datetime.date.max))


def build_schedule(nodes, today=None):
    """从计划节点里选出当前阶段与 Primary Milestone。

    规则：先取不早于今天的第一个 pending 里程碑作为主 gate（跳过 xxx start），
    再以该里程碑所属分类的最早节点为阶段起点，按节点顺序取之后的里程碑。
    没有 pending 时取最晚一个 in-progress。
    """
    today = today or datetime.date.today()
    ms = _milestones(nodes)
    dated = [m for m in ms if m["date"]]
    if not dated:
        return None

    active = [m for m in dated if m["status"] == "in-progress"]
    pending = [m for m in dated if m["date"] >= today and m["status"] in UPCOMING
               and "start" not in m["name"].lower()]

    if pending:
        primary = pending[0]
    elif active:
        primary = max(active, key=lambda x: x["date"])
    else:
        primary = dated[-1]

    category = primary["category"]
    if category:
        same = [m for m in ms if m["category"] == category and m["date"]]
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
        "phase_start": next((m["date"] for m in phase if m["date"]), None),
        "milestones": phase,
    }


def get_plan_schedule(project_name, user_id=1, today=None, project_key=None):
    """按项目名/项目代号匹配计划库（如 Santos -> Santos 软件计划），返回 build_schedule 结果。"""
    name = str(project_name or "").strip()
    key = str(project_key or "").strip().upper()
    if not name and not key:
        return None
    try:
        plan = _find_plan(name, user_id=user_id, project_key=key)
        if not plan:
            return None
        schedule = build_schedule(plan["nodes"], today=today)
        if schedule:
            schedule["plan_name"] = plan["name"]
            schedule["plan_id"] = plan["id"]
        return schedule
    except Exception as e:
        logger.warning("读取计划库里程碑失败: %s", e)
        return None


def get_plan_detail(project_name, keyword=None, user_id=1, project_key=None):
    """返回匹配到的计划明细（nodes 原样），用于 bring up 等专题段落。"""
    name = str(project_name or "").strip()
    if not name and not project_key:
        return None
    try:
        plan = _find_plan(name, keyword=keyword, user_id=user_id, project_key=project_key)
        if not plan:
            return None
        plan["plan_name"] = plan["name"]
        return plan
    except Exception as e:
        logger.warning("读取计划库明细失败: %s", e)
        return None
