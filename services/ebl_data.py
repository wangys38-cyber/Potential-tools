"""EBL 数据存储、同步状态与日报模块。

Looker Studio 的 EBL 页面需要 Google 登录，抓取本身在 services/ebl_scraper.py。
本模块只负责：
- 读写项目 EBL 快照（沿用 data/ebl_santos.json 作为 Santos 的单一数据源）
- 记录同步状态、登录状态与历史同步记录
- 给 EBL 页面、项目工作台和日报提供同一份 payload / Markdown 片段
"""
import copy
import json
import os
import re
import threading
from datetime import datetime
import logging

logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
EBL_DIR = os.path.join(DATA_DIR, "ebl")
os.makedirs(EBL_DIR, exist_ok=True)

SANTOS_PATH = os.path.join(DATA_DIR, "ebl_santos.json")
SYNC_STATE_PATH = os.path.join(DATA_DIR, "ebl_sync_state.json")
AUTH_STATE_PATH = os.path.join(DATA_DIR, "ebl_auth_state.json")
HISTORY_PATH = os.path.join(DATA_DIR, "ebl_history.json")
PROJECT_CONFIG_PATH = os.path.join(DATA_DIR, "ebl_projects.json")

DEFAULT_PROJECT = "EKSANTOS"
LATEST_LIMIT = 3

EBL_CHART_TITLE = "The improvement comparison of each firmware of EBL75th compared to the previous firmware"
REPORT_BASE = "https://datastudio.google.com/reporting/5f1d526c-52f9-4f22-8cae-28e420b5b9dc"

# 多项目监控里的每个项目都要能在 EBL 页被选中。Looker 报表页已确认的项目直接接上；
# 其余项目先留空 report_url，在 EBL 页填一次报表页链接即可同步，不需要改代码。
_PROJECT_DEFS = (
    ("EKSANTOS", "Santos", "p_eeno230x5d", SANTOS_PATH),
    ("EKANDES", "Andes", "", ""),
    ("EKARCEAULT", "Arceau_lite", "", ""),
    ("EKATLAS", "Atlas", "", ""),
    ("EKHARMONY", "Harmony", "", ""),
    ("EKPASHA", "Pasha", "", ""),
)


def _build_projects():
    items = {}
    for key, name, page, legacy_path in _PROJECT_DEFS:
        url = f"{REPORT_BASE}/page/{page}" if page else ""
        items[key] = {
            "key": key,
            "name": name,
            "report_url": url,
            "report": f"IoT SW Dev › {name}" if url else "",
            "chart": EBL_CHART_TITLE,
            "data_path": legacy_path or os.path.join(EBL_DIR, f"{key}.json"),
            "configured": bool(url),
        }
    # Atlas 的 EBL75th 图是「Atlas_上市」子页上的双系列折线图（all / LTE）。
    # 文字层拿不到「哪条线是 all」，改用 Vega 图元的坐标反算，并固定取 all 的橙色线。
    items["EKATLAS"].update({
        "extract": "vega_line",
        "series_color": "#f59e52",
        "firmware_hint": "bw2aa",
        "metric": {
            "key": "ebl75_hours",
            "label": "EBL 75th",
            "unit": "小时",
            "description": "Atlas 报表纵轴为 75th，取 all 聚合线；该报表未标 _day，按小时口径",
        },
    })
    return items


def _apply_project_overrides(projects):
    """data/ebl_projects.json 里按 key 覆盖名称 / 报表页链接；新 key 也可直接追加。"""
    raw = _read_json(PROJECT_CONFIG_PATH, None)
    rows = []
    if isinstance(raw, list):
        rows = raw
    elif isinstance(raw, dict) and isinstance(raw.get("projects"), list):
        rows = raw["projects"]
    for row in rows:
        if not isinstance(row, dict):
            continue
        key = str(row.get("key") or "").strip()
        if not key:
            continue
        url = str(row.get("report_url") or "").strip()
        base = projects.get(key) or {
            "key": key,
            "name": str(row.get("name") or key),
            "data_path": os.path.join(EBL_DIR, f"{key}.json"),
        }
        if row.get("name"):
            base["name"] = str(row["name"]).strip()
        if "report_url" in row:
            # 显式空值表示"清除数据源"，不能被默认配置覆盖回来
            base["report_url"] = url
            base["report"] = (str(row.get("report") or f"IoT SW Dev › {base['name']}")
                              if url else "")
            base["chart"] = str(row.get("chart") or base.get("chart") or EBL_CHART_TITLE)
        base["configured"] = bool(base.get("report_url"))
        projects[key] = base
    return projects


_BATCH_STATE = {"running": False, "started_at": "", "finished_at": "", "keys": [], "current": ""}

_STATE_LOCK = threading.RLock()
_SYNC_LOCK = threading.Lock()


def get_project(project_key):
    return PROJECTS.get((project_key or "").strip())


def project_options():
    return [{"key": p["key"], "name": p["name"], "configured": bool(p.get("configured"))}
            for p in PROJECTS.values()]


def _read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            value = json.load(fh)
        return value if isinstance(value, (dict, list)) else default
    except Exception:
        return default


def _write_json(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(value, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


PROJECTS = _apply_project_overrides(_build_projects())


def _float(value):
    try:
        return round(float(value), 2)
    except Exception:
        return None


def _now_text():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _parse_time(text):
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M"):
        try:
            return datetime.strptime(str(text).strip(), fmt)
        except Exception:
            logger.debug("[silent] _parse_time 忽略异常", exc_info=True)
            continue
    return None


def _normalize_series(items):
    series = []
    for index, item in enumerate(items or []):
        if not isinstance(item, dict):
            continue
        firmware = str(item.get("firmware") or item.get("version") or "").strip()
        value = _float(item.get("ebl75_days", item.get("value")))
        if not firmware or value is None:
            continue
        previous = series[-1]["value"] if series else None
        series.append({
            "firmware": firmware,
            "value": value,
            "ebl75_days": value,
            "record_count": item.get("record_count"),
            "delta": round(value - previous, 2) if previous is not None else None,
            "index": index,
        })
    return series


def load_raw(project_key):
    project = get_project(project_key)
    if not project:
        return None
    raw = _read_json(project["data_path"], None)
    if not isinstance(raw, dict) or not raw.get("series"):
        # 兼容未来按项目拆分的数据文件
        raw = _read_json(os.path.join(EBL_DIR, f"{project['key']}.json"), None)
    return raw if isinstance(raw, dict) else None


def load_series(project_key):
    raw = load_raw(project_key)
    return _normalize_series(raw.get("series") if raw else [])


def load_sync_state(project_key):
    all_state = _read_json(SYNC_STATE_PATH, {})
    state = all_state.get(project_key) if isinstance(all_state, dict) else None
    return state if isinstance(state, dict) else {}


def _save_sync_state(project_key, **patch):
    with _STATE_LOCK:
        all_state = _read_json(SYNC_STATE_PATH, {})
        if not isinstance(all_state, dict):
            all_state = {}
        current = all_state.get(project_key) if isinstance(all_state.get(project_key), dict) else {}
        current.update(patch)
        current["project_key"] = project_key
        current["updated_at"] = _now_text()
        all_state[project_key] = current
        _write_json(SYNC_STATE_PATH, all_state)
        return current


def load_auth_state(project_key=None):
    state = _read_json(AUTH_STATE_PATH, {})
    if not isinstance(state, dict):
        state = {}
    if project_key:
        state = state.get(project_key) if isinstance(state.get(project_key), dict) else {}
    return state


def _save_auth_state(project_key, **patch):
    with _STATE_LOCK:
        all_state = _read_json(AUTH_STATE_PATH, {})
        if not isinstance(all_state, dict):
            all_state = {}
        current = all_state.get(project_key) if isinstance(all_state.get(project_key), dict) else {}
        current.update(patch)
        current["project_key"] = project_key
        current["updated_at"] = _now_text()
        all_state[project_key] = current
        _write_json(AUTH_STATE_PATH, all_state)
        return current


def auth_payload(project_key):
    project = get_project(project_key)
    if not project:
        return {"logged_in": False, "pending": False, "profile_exists": False, "message": "项目未配置 EBL 数据源"}
    if not project.get("configured"):
        return {"logged_in": False, "pending": False, "profile_exists": False,
                "message": "该项目尚未配置 EBL 报表页"}
    state = load_auth_state(project_key)
    from services.ebl_scraper import profile_exists
    return {
        "logged_in": bool(state.get("logged_in")),
        "pending": bool(state.get("pending")),
        "profile_exists": profile_exists(),
        "checked_at": state.get("checked_at") or state.get("updated_at") or "",
        "message": state.get("message") or "",
    }


def _freshness(captured_at):
    parsed = _parse_time(captured_at)
    if not parsed:
        return {"state": "unknown", "age_hours": None, "label": "数据时间未知"}
    age_hours = round((datetime.now() - parsed).total_seconds() / 3600, 1)
    if age_hours < 0:
        age_hours = 0
    if age_hours <= 24:
        state, label = "fresh", f"{age_hours}h 前更新"
    elif age_hours <= 72:
        state, label = "aging", f"{age_hours}h 前更新"
    else:
        state, label = "stale", f"{age_hours}h 前更新"
    return {"state": state, "age_hours": age_hours, "label": label}


def _latest_delta(series, count=LATEST_LIMIT):
    rows = []
    for offset in range(min(count, len(series))):
        idx = len(series) - 1 - offset
        item = series[idx]
        rows.append({
            **item,
            "is_latest": offset == 0,
            "delta": item.get("delta"),
        })
    return rows


def build_payload(project_key):
    project = get_project(project_key)
    if not project:
        return {"ok": False, "error": "项目未配置 EBL 数据源", "projects": project_options()}
    raw = load_raw(project_key) or {}
    series = _normalize_series(raw.get("series") or [])
    latest_limit = int(raw.get("latest_limit") or LATEST_LIMIT)
    latest = _latest_delta(series, latest_limit)
    state = load_sync_state(project_key)
    auth = auth_payload(project_key)
    captured_at = raw.get("captured_at") or (raw.get("source") or {}).get("as_of") or ""
    freshness = _freshness((raw.get("source") or {}).get("as_of") or captured_at)

    summary = {
        "series_count": len(series),
        "latest_firmware": series[-1]["firmware"] if series else "",
        "latest_value": series[-1]["value"] if series else None,
        "latest_delta": series[-1]["delta"] if series else None,
        "avg_latest_3": round(sum(r["value"] for r in latest) / len(latest), 2) if latest else None,
        "best": max(series, key=lambda x: x["value"])["value"] if series else None,
        "best_firmware": max(series, key=lambda x: x["value"])["firmware"] if series else "",
        "worst": min(series, key=lambda x: x["value"])["value"] if series else None,
        "worst_firmware": min(series, key=lambda x: x["value"])["firmware"] if series else "",
        "sample_total": sum(int(r["record_count"] or 0) for r in latest) if latest else 0,
        "sample_known": sum(1 for r in latest if r.get("record_count") is not None),
        "delta_vs_3ago": None,
    }
    if len(series) >= 4:
        summary["delta_vs_3ago"] = round(series[-1]["value"] - series[-4]["value"], 2)

    history = _read_json(HISTORY_PATH, [])
    if not isinstance(history, list):
        history = []
    sync_history = [h for h in history if isinstance(h, dict) and h.get("project_key") == project_key][-8:]
    sync_history.reverse()

    schedule = _schedule_payload(project_key)
    auth["required"] = (state.get("status") == "auth_required")
    configured = bool(project.get("configured"))
    if not configured:
        state = {"status": "not_configured",
                 "message": "该项目尚未配置 EBL 报表页，填写 Looker 链接后即可同步"}
    return {
        "ok": True,
        "configured": configured,
        "project": {
            "key": project["key"],
            "name": project["name"],
            "report": project.get("report") or "",
            "report_url": project.get("report_url") or "",
            "chart": project.get("chart") or EBL_CHART_TITLE,
        },
        "metric": raw.get("metric") or {
            "key": "ebl75_days", "label": "EBL 75th", "unit": "天",
        },
        "source": raw.get("source") or {
            "label": f"Looker Studio · {project['name']}" if configured else "未配置数据源",
            "url": project.get("report_url") or "",
        },
        "latest_limit": latest_limit,
        "selection_note": raw.get("selection_note") or "按图表横轴由旧到新，取最后 3 个固件",
        "captured_at": captured_at,
        "freshness": freshness,
        "series": series,
        "latest": latest,
        "summary": summary,
        "sync": state or {"status": "never", "message": "尚未同步"},
        "auth": auth,
        "schedule": schedule,
        "history": sync_history,
        "projects": project_options(),
    }


def summary_for(project_key):
    """多项目监控用的轻量 EBL 摘要：只读本地快照，不触发浏览器。"""
    project = get_project(project_key)
    if not project:
        return {"key": project_key, "name": project_key, "configured": False,
                "available": False, "sync_status": "not_configured", "sync_message": "未知项目"}
    raw = load_raw(project_key) or {}
    series = _normalize_series(raw.get("series") or [])
    state = load_sync_state(project_key) or {}
    source = raw.get("source") or {}
    latest = series[-1] if series else None
    configured = bool(project.get("configured"))
    status = state.get("status") or ("not_configured" if not configured else "never")
    metric = raw.get("metric") or project.get("metric") or {}
    return {
        "key": project["key"],
        "name": project["name"],
        "configured": configured,
        "available": bool(latest),
        "latest_firmware": latest["firmware"] if latest else "",
        "latest_value": latest["value"] if latest else None,
        "latest_delta": latest["delta"] if latest else None,
        "series_count": len(series),
        "source_as_of": source.get("as_of") or raw.get("captured_at") or "",
        "sync_status": status,
        "sync_message": state.get("message") or ("尚未配置数据源" if not configured else ""),
        "last_success_at": state.get("last_success_at") or "",
        "report_url": project.get("report_url") or "",
        "spark": [r["value"] for r in series[-8:]],
        "metric_label": metric.get("label") or "EBL 75th",
        "unit": metric.get("unit") or "天",
    }


def _normalize_source_url(raw):
    """清理粘贴来的链接：去空白与引号；缺协议时补 https。"""
    url = str(raw or "").strip().strip('"').strip("'").strip()
    if url and not re.match(r"^https?://", url, re.I):
        if re.match(r"^(?:www\.)?(?:lookerstudio|datastudio)\.google\.com/", url, re.I):
            url = "https://" + url
    return url


_LOOKER_HOSTS = ("lookerstudio.google.com", "datastudio.google.com")


def set_project_source(project_key, report_url):
    """保存用户提交的报表链接。

    以用户提交的链接为准：只要求是 http(s) 地址，页面 ID 缺失或不是常见 p_… 形式
    都照原样保存，仅返回 warning 供界面提示；抓取时直接打开这个地址。
    """
    project = get_project(project_key)
    if not project:
        return {"ok": False, "error": "未知项目"}
    url = _normalize_source_url(report_url)
    warning = ""
    if url:
        if not re.match(r"^https?://", url, re.I):
            return {"ok": False, "error": "链接需要以 http:// 或 https:// 开头"}
        if not any(host in url.lower() for host in _LOOKER_HOSTS):
            warning = "该地址不是 Looker Studio 域名，已按提交内容保存；同步时会直接打开这个地址。"
        elif not re.search(r"/page/", url, re.I):
            warning = "链接未带 /page/… 页面 ID，同步会从报表首页开始找图；若图表不在首页会提示未找到图表。"
        elif not re.search(r"/page/p_[A-Za-z0-9]+", url, re.I):
            warning = "页面 ID 不是常见的 p_… 形式，仍按提交的链接同步。"
    project["report_url"] = url
    project["configured"] = bool(url)
    project["report"] = f"IoT SW Dev › {project['name']}" if url else ""
    with _STATE_LOCK:
        rows = [{
            "key": p["key"], "name": p["name"],
            "report_url": p.get("report_url") or "",
            "report": p.get("report") or "",
            "chart": p.get("chart") or EBL_CHART_TITLE,
        } for p in PROJECTS.values()]
        _write_json(PROJECT_CONFIG_PATH, {"projects": rows})
    if not url:
        _save_sync_state(project_key, status="not_configured",
                         message="已清除数据源，尚未配置 EBL 报表页")
    elif (load_sync_state(project_key) or {}).get("status") == "not_configured":
        _save_sync_state(project_key, status="never",
                         message="已配置数据源，尚未同步")
    return {"ok": True, "warning": warning,
            "project": {"key": project_key, "name": project["name"],
                        "report_url": url, "configured": bool(url)}}


def start_sync_all():
    """依次同步所有已配置数据源的项目；同一时间仍只有一个浏览器实例。"""
    keys = [k for k, p in PROJECTS.items() if p.get("configured")]
    if not keys:
        return {"started": False, "status": "error", "message": "没有已配置数据源的项目"}
    with _STATE_LOCK:
        if _BATCH_STATE["running"]:
            return {"started": False, "status": "running", "message": "批量同步正在进行"}
        _BATCH_STATE.update(running=True, started_at=_now_text(), finished_at="",
                            keys=list(keys), current="")

    def _worker():
        try:
            for key in keys:
                _BATCH_STATE["current"] = key
                try:
                    sync_project(key)
                except Exception as exc:
                    _save_sync_state(key, status="error", message=f"批量同步失败：{exc}"[:500],
                                     error_type="batch_error", last_attempt_at=_now_text())
            _BATCH_STATE["current"] = ""
        finally:
            _BATCH_STATE.update(running=False, finished_at=_now_text())

    threading.Thread(target=_worker, name="ebl-sync-all", daemon=True).start()
    return {"started": True, "status": "running", "keys": keys,
            "message": f"将依次同步 {len(keys)} 个项目"}


def sync_all_status():
    rows = []
    for key, project in PROJECTS.items():
        state = load_sync_state(key) or {}
        configured = bool(project.get("configured"))
        rows.append({
            "key": key,
            "name": project["name"],
            "configured": configured,
            "status": state.get("status") or ("not_configured" if not configured else "never"),
            "message": state.get("message") or "",
            "last_success_at": state.get("last_success_at") or "",
        })
    return {
        "running": bool(_BATCH_STATE["running"]),
        "current": _BATCH_STATE["current"],
        "started_at": _BATCH_STATE["started_at"],
        "finished_at": _BATCH_STATE["finished_at"],
        "projects": rows,
    }


def _schedule_payload(project_key):
    try:
        from services import scheduler as sched
        tasks = sched.get_all_tasks()
    except Exception:
        tasks = []
    matched = [
        t for t in tasks
        if t.get("type") == "ebl_sync" and t.get("project_key") == project_key
    ]
    matched.sort(key=lambda t: t.get("next_run") or "")
    if not matched:
        return {"configured": False, "count": 0, "tasks": []}
    return {
        "configured": True,
        "count": len(matched),
        "next_run": matched[0].get("next_run") or "",
        "tasks": [
            {
                "id": t.get("id"), "name": t.get("name"), "enabled": t.get("enabled", True),
                "freq": t.get("freq"), "time": t.get("time"), "next_run": t.get("next_run"),
            }
            for t in matched[:3]
        ],
    }


def save_series(project_key, series, source_patch=None, captured_at=None, pull_meta=None):
    """把一次抓取结果写回项目快照，保留原有样本数并追加历史记录。"""
    project = get_project(project_key)
    if not project:
        raise ValueError("项目未配置 EBL 数据源")
    if not series:
        raise ValueError("抓取结果为空")
    raw = load_raw(project_key) or {}
    old_counts = {
        str(item.get("firmware")): item.get("record_count")
        for item in (raw.get("series") or []) if isinstance(item, dict)
    }
    rows = []
    for item in _normalize_series(series):
        count = item.get("record_count")
        if count is None:
            count = old_counts.get(item["firmware"])
        rows.append({
            "firmware": item["firmware"],
            "ebl75_days": item["value"],
            "record_count": count,
        })
    source = copy.deepcopy(raw.get("source") or {})
    source.update({
        "label": f"Looker Studio · {project['name']}",
        "url": project["report_url"],
        "report": project["report"],
        "chart": project["chart"],
        "timezone": source.get("timezone") or "Asia/Shanghai",
    })
    if source_patch:
        source.update({k: v for k, v in source_patch.items() if v})
    captured_at = captured_at or _now_text()
    source["as_of"] = (source_patch or {}).get("as_of") or captured_at
    payload = {
        "project_key": project["key"],
        "project_name": project["name"],
        "metric": project.get("metric") or raw.get("metric") or {
            "key": "ebl75_days",
            "label": "EBL 75th",
            "unit": "天",
            "description": "EBL 75th percentile，按固件对比图取数",
        },
        "source": source,
        "latest_limit": int(raw.get("latest_limit") or LATEST_LIMIT),
        "selection_note": raw.get("selection_note") or "按图表横轴由旧到新，取最后 3 个固件；样本数来自 Firmware 控件 Record Count",
        "captured_at": captured_at,
        "series": rows,
        "last_pull": pull_meta or {},
    }
    _write_json(project["data_path"], payload)
    # 项目拆分目录留一份镜像，便于以后扩展多项目数据源
    _write_json(os.path.join(EBL_DIR, f"{project['key']}.json"), payload)

    history = _read_json(HISTORY_PATH, [])
    if not isinstance(history, list):
        history = []
    history.append({
        "project_key": project["key"],
        "captured_at": captured_at,
        "source_as_of": source.get("as_of"),
        "series_count": len(rows),
        "latest": [
            {"firmware": r["firmware"], "value": r["ebl75_days"]}
            for r in rows[-int(payload["latest_limit"]):]
        ],
    })
    _write_json(HISTORY_PATH, history[-200:])
    return payload


def _run_sync_locked(project_key):
    project = get_project(project_key)
    if not project:
        return {"status": "error", "error_type": "not_configured", "message": "项目未配置 EBL 数据源"}
    if not project.get("configured"):
        message = "该项目尚未配置 EBL 报表页，请在 EBL 数据页填写 Looker 链接后再同步"
        _save_sync_state(project_key, status="not_configured", message=message, error_type="not_configured")
        return {"status": "error", "error_type": "not_configured", "message": message}
    started = _now_text()
    _save_sync_state(project_key, status="running", message="正在从 Looker Studio 拉取 EBL 数据", error_type="", started_at=started)
    try:
        from services.ebl_scraper import fetch_project
        result = fetch_project(project_key, headless=True)
        status = result.get("status")
        if status == "ok":
            saved = save_series(
                project_key,
                result.get("series") or [],
                source_patch={
                    "as_of": result.get("data_updated") or "",
                },
                captured_at=_now_text(),
                pull_meta={
                    "status": "ok",
                    "data_updated": result.get("data_updated"),
                    "duration_sec": result.get("duration_sec"),
                    "chart_title": result.get("chart_title"),
                },
            )
            _save_auth_state(
                project_key,
                logged_in=True,
                pending=False,
                checked_at=_now_text(),
                message="Looker Studio 登录有效",
            )
            state = _save_sync_state(
                project_key,
                status="ok",
                message=f"已同步 {len(saved.get('series') or [])} 个固件",
                error_type="",
                last_attempt_at=started,
                last_success_at=_now_text(),
                source_as_of=(saved.get("source") or {}).get("as_of"),
                series_count=len(saved.get("series") or []),
                duration_sec=result.get("duration_sec"),
            )
            return {"status": "ok", "message": state["message"], "series": saved.get("series"), "state": state}
        if status == "auth_required":
            _save_auth_state(
                project_key,
                logged_in=False,
                pending=False,
                checked_at=_now_text(),
                message=result.get("message") or "Looker Studio 需要 Google 登录",
            )
            state = _save_sync_state(
                project_key,
                status="auth_required",
                message=result.get("message") or "Looker Studio 需要 Google 登录，请在 EBL 页面完成登录后重试",
                error_type="auth_required",
                last_attempt_at=started,
                duration_sec=result.get("duration_sec"),
            )
            return {"status": "auth_required", "message": state["message"], "state": state}
        message = result.get("message") or "未解析到 EBL 固件序列"
        state = _save_sync_state(
            project_key,
            status="error",
            message=message,
            error_type=result.get("error_type") or "parse_failed",
            last_attempt_at=started,
            duration_sec=result.get("duration_sec"),
        )
        return {"status": "error", "message": message, "error_type": state.get("error_type"), "state": state}
    except Exception as exc:
        message = f"拉取 EBL 数据失败：{exc}"
        state = _save_sync_state(
            project_key,
            status="error",
            message=message[:500],
            error_type="source_unavailable",
            last_attempt_at=started,
        )
        return {"status": "error", "message": state["message"], "error_type": "source_unavailable", "state": state}


def _login_window_open(project_key):
    """登录窗口（独立 browser profile）仍占用时，headless 拉取会卡在 Page.goto。"""
    try:
        if load_auth_state(project_key).get("pending"):
            return True
        from services.ebl_scraper import profile_in_use
        return profile_in_use()
    except Exception:
        return False


def sync_project(project_key):
    """阻塞式同步，供定时任务和手动同步线程共用。"""
    project = get_project(project_key)
    if project and not project.get("configured"):
        message = "该项目尚未配置 EBL 报表页，请在 EBL 数据页填写 Looker 链接后再同步"
        _save_sync_state(project_key, status="not_configured", message=message, error_type="not_configured")
        return {"status": "not_configured", "message": message, "duration_sec": 0}
    if _login_window_open(project_key):
        return {
            "status": "auth_required",
            "message": "EBL 登录窗口仍打开，请完成 Google 登录并等待窗口自动关闭后再同步",
            "duration_sec": 0,
        }
    if not _SYNC_LOCK.acquire(blocking=False):
        return {"status": "running", "message": "已有 EBL 同步任务正在执行"}
    try:
        return _run_sync_locked(project_key)
    finally:
        _SYNC_LOCK.release()


def start_sync(project_key):
    """后台同步，接口立即返回，页面轮询 sync 状态。"""
    project = get_project(project_key)
    if not project:
        return {"started": False, "status": "error", "message": "项目未配置 EBL 数据源"}
    if not project.get("configured"):
        message = "该项目尚未配置 EBL 报表页，请先填写 Looker 链接"
        _save_sync_state(project_key, status="not_configured", message=message, error_type="not_configured")
        return {"started": False, "status": "not_configured", "message": message}
    if _login_window_open(project_key):
        message = "EBL 登录窗口仍打开，请完成 Google 登录并等待窗口自动关闭后再同步"
        _save_sync_state(
            project_key,
            status="auth_required",
            message=message,
            error_type="auth_required",
            last_attempt_at=_now_text(),
        )
        return {"started": False, "status": "auth_required", "message": message}
    if not _SYNC_LOCK.acquire(blocking=False):
        return {"started": False, "status": "running", "message": "已有 EBL 同步任务正在执行"}
    _save_sync_state(project_key, status="running", message="正在从 Looker Studio 拉取 EBL 数据", error_type="")

    def _worker():
        try:
            _run_sync_locked(project_key)
        finally:
            _SYNC_LOCK.release()

    threading.Thread(target=_worker, name=f"ebl-sync-{project_key}", daemon=True).start()
    return {"started": True, "status": "running", "message": "同步已启动"}


def start_login(project_key):
    """在桌面打开一个正常 Chrome 窗口，让用户完成 Google 登录。"""
    project = get_project(project_key)
    if not project:
        return {"started": False, "message": "项目未配置 EBL 数据源"}
    if not project.get("configured"):
        return {"started": False, "message": "该项目尚未配置 EBL 报表页，请先填写 Looker 链接"}
    state = load_auth_state(project_key)
    if state.get("pending"):
        return {"started": False, "status": "pending", "message": "登录窗口已打开，请完成 Google 登录"}
    _save_auth_state(project_key, pending=True, logged_in=False, message="登录窗口已打开，等待完成 Google 登录")

    def _worker():
        try:
            from services.ebl_scraper import open_login_window
            result = open_login_window(project_key, timeout_sec=600)
            _save_auth_state(
                project_key,
                pending=False,
                logged_in=bool(result.get("ok")),
                checked_at=_now_text(),
                message=result.get("message") or ("登录成功" if result.get("ok") else "登录未完成"),
            )
        except Exception as exc:
            _save_auth_state(project_key, pending=False, logged_in=False, checked_at=_now_text(), message=f"打开登录窗口失败：{exc}")

    threading.Thread(target=_worker, name=f"ebl-login-{project_key}", daemon=True).start()
    return {"started": True, "status": "pending", "message": "登录窗口已打开，请在 Chrome 中完成 Google 登录"}


def build_report_lines(project_key, section_no=5):
    """日报里的独立 EBL 模块（Markdown 行列表）。任何异常都不能让日报失败。"""
    number = int(section_no)
    lines = [f"### {number}. EBL 电池寿命", ""]
    try:
        payload = build_payload(project_key)
        if not payload.get("ok") or not payload.get("series"):
            lines.append("尚未同步 EBL 数据，本节暂无数据。可在 EBL 数据页执行首次同步；"
                         "Looker Studio 需要 Google 登录。")
            lines.append("")
            return lines
        summary = payload["summary"]
        latest = payload["latest"]
        sync = payload.get("sync") or {}
        freshness = payload.get("freshness") or {}
        lines.append(f"**当前版本：** {summary.get('latest_firmware') or '—'} — "
                     f"EBL 75th **{summary.get('latest_value')} 天**，"
                     f"较上一版 {_signed(summary.get('latest_delta'))} 天。")
        lines.append("")
        lines.append("| 指标 | 当前 | 说明 |")
        lines.append("|---|---|---|")
        lines.append(f"| 最新版本 EBL 75th | {summary.get('latest_value')} 天 | {summary.get('latest_firmware')} |")
        lines.append(f"| 最新 3 个版本均值 | {summary.get('avg_latest_3')} 天 | "
                     f"{summary.get('series_count')} 个固件中取最新 3 个 |")
        lines.append(f"| 区间最好 / 最差 | {summary.get('best')} / {summary.get('worst')} 天 | "
                     f"{summary.get('best_firmware')} / {summary.get('worst_firmware')} |")
        _fresh_txt = (f"距报告生成 {freshness.get('age_hours')}h"
                      if freshness.get('age_hours') is not None else (freshness.get('label') or '—'))
        lines.append(f"| 数据时间 | {(payload.get('source') or {}).get('as_of') or payload.get('captured_at') or '—'} | {_fresh_txt} |")
        lines.append("")
        lines.append(f"**最新 {len(latest)} 个固件**")
        lines.append("")
        _has_sample = any(row.get("record_count") is not None for row in latest)
        if _has_sample:
            lines.append("| 固件 | EBL 75th（天） | 样本 | 环比 |")
            lines.append("|---|---|---|---|")
        else:
            lines.append("| 固件 | EBL 75th（天） | 环比 |")
            lines.append("|---|---|---|")
        for row in latest:
            sample = row.get("record_count")
            sample_txt = str(sample) if sample is not None else "—"
            delta = row.get("delta")
            delta_txt = _signed(delta)
            flag = ""
            if delta is not None and abs(delta) > 0:
                flag = "改善" if delta > 0 else "回退"
            if _has_sample:
                lines.append(f"| {row.get('firmware')} | {row.get('value')} | {sample_txt} | "
                             f"{delta_txt}{('（' + flag + '）') if flag else ''} |")
            else:
                lines.append(f"| {row.get('firmware')} | {row.get('value')} | "
                             f"{delta_txt}{('（' + flag + '）') if flag else ''} |")
        lines.append("")
        if sync.get("status") == "auth_required":
            lines.append("**同步状态：** Looker Studio 登录已失效，需在 EBL 数据页完成 Google 登录后重新同步。")
        elif sync.get("status") == "error":
            lines.append(f"**同步状态：** 最近一次同步失败 — {sync.get('message') or '原因未知'}；"
                         f"以上为 {payload.get('captured_at') or '上次成功'} 的数据。")
        elif freshness.get("state") == "stale":
            lines.append(f"**同步状态：** 数据已 {freshness.get('age_hours')} 小时未更新，请检查 EBL 定时同步任务。")
        else:
            lines.append(f"**同步状态：** 正常；最近成功 {sync.get('last_success_at') or payload.get('captured_at') or '—'}。")
        lines.append("")
    except Exception as exc:
        lines.append(f"EBL 数据暂不可用（{str(exc)[:80]}）。")
        lines.append("")
    return lines


def _signed(value):
    if value is None:
        return "—"
    try:
        return f"{float(value):+.2f}"
    except Exception:
        return "—"
