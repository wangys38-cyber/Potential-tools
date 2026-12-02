# -*- coding: utf-8 -*-
"""项目缓存与预警域（V10.0 P4 拆分自 services/project_assistant.py）。

职责：增量缓存读写、多项目对比、智能预警。行为不变。
"""
import os
import json
import time
import datetime
import logging

from services.pa_snapshot import load_snapshot
from services.health_score import health_label, health_score

logger = logging.getLogger(__name__)

# ==================== V9.1 数据缓存与增量拉取 ====================
import json
import os
import time

_CACHE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "cache")
os.makedirs(_CACHE_DIR, exist_ok=True)

def _get_cache_path(project_key):
    safe_key = project_key.replace("/", "_").replace("\\", "_")
    return os.path.join(_CACHE_DIR, f"snapshot_{safe_key}.json")

def get_cached_snapshot(project_key, max_age_seconds=300):
    """从本地缓存读取项目状态快照，max_age_seconds默认5分钟"""
    cache_path = _get_cache_path(project_key)
    if not os.path.exists(cache_path):
        return None
    try:
        mtime = os.path.getmtime(cache_path)
        if time.time() - mtime > max_age_seconds:
            return None
        with open(cache_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return None

def save_snapshot_to_cache(project_key, snapshot):
    """保存项目状态快照到本地缓存"""
    try:
        cache_path = _get_cache_path(project_key)
        with open(cache_path, 'w', encoding='utf-8') as f:
            json.dump(snapshot, f, ensure_ascii=False, default=str)
        return True
    except Exception:
        return False

def get_cache_info(project_key):
    """获取缓存信息（用于前端显示）"""
    cache_path = _get_cache_path(project_key)
    if not os.path.exists(cache_path):
        return {"exists": False}
    try:
        mtime = os.path.getmtime(cache_path)
        size = os.path.getsize(cache_path)
        age = int(time.time() - mtime)
        return {
            "exists": True,
            "cached_at": datetime.fromtimestamp(mtime).strftime("%Y-%m-%d %H:%M:%S"),
            "age_seconds": age,
            "size_kb": round(size / 1024, 1),
        }
    except Exception:
        return {"exists": False}

def clear_cache(project_key=None):
    """清除缓存，project_key为None时清除全部"""
    try:
        if project_key:
            cache_path = _get_cache_path(project_key)
            if os.path.exists(cache_path):
                os.remove(cache_path)
                return True
        else:
            for f in os.listdir(_CACHE_DIR):
                if f.startswith("snapshot_") and f.endswith(".json"):
                    os.remove(os.path.join(_CACHE_DIR, f))
            return True
    except Exception:
        return False
    return False


# ==================== V9.1 多项目对比 ====================
def compare_projects(project_keys):
    """对比多个项目的健康度状态"""
    results = []
    for key in project_keys:
        snap = load_snapshot(key) or get_cached_snapshot(key, max_age_seconds=3600)
        if not snap:
            results.append({"project_key": key, "error": "无数据"})
            continue
        
        stats = snap.get("stats", {})
        modules = snap.get("modules", [])
        
        # 统计Blocker
        blocker_count = 0
        for m in modules:
            for it in m.get("top_list", []):
                if it.get("sev") == "blocker" and it.get("status") not in ["Resolved", "Closed"]:
                    blocker_count += 1
        
        bc_count = stats.get("bc_unresolved", 0)
        fail_modules = stats.get("fail", 0)
        pass_modules = stats.get("pass", 0)
        total = stats.get("total", 0)
        unresolved = stats.get("unresolved", 0)
        
        # 计算健康度
        score = 100
        score -= min(bc_count * 5, 40)
        if total > 0 and unresolved / total > 0.3:
            score -= min((unresolved / total - 0.3) * 50, 20)
        total_mods = fail_modules + pass_modules
        if total_mods > 0 and fail_modules / total_mods > 0.2:
            score -= min((fail_modules / total_mods - 0.2) * 50, 25)
        score -= min(blocker_count * 3, 15)
        health_score = max(0, min(100, round(score)))
        
        results.append({
            "project_key": key,
            "project_name": snap.get("project_name") or key,
            "total": total,
            "unresolved": unresolved,
            "bc_unresolved": bc_count,
            "blocker": blocker_count,
            "fail_modules": fail_modules,
            "pass_modules": pass_modules,
            "health_score": health_score,
            "resolve_rate": round((total - unresolved) / max(total, 1) * 100, 1),
        })
    
    # 按健康度排序
    results.sort(key=lambda x: x.get("health_score", 0), reverse=True)
    return results



# ==================== V9.1 智能预警中心 ====================
def check_project_alerts(project_key):
    """检查项目预警状态，返回所有触发的预警"""
    alerts = []
    snap = load_snapshot(project_key) or get_cached_snapshot(project_key, max_age_seconds=3600)
    if not snap:
        return [{"level": "info", "code": "NO_DATA", "message": "项目状态数据不存在，请先生成状态"}]
    
    stats = snap.get("stats", {})
    modules = snap.get("modules", [])
    project_name = snap.get("project_name") or project_key
    
    # 统计Blocker
    blocker_count = 0
    for m in modules:
        for it in m.get("top_list", []):
            if it.get("sev") == "blocker" and it.get("status") not in ["Resolved", "Closed"]:
                blocker_count += 1
    
    bc_count = stats.get("bc_unresolved", 0)
    fail_modules = stats.get("fail", 0)
    total = stats.get("total", 0)
    unresolved = stats.get("unresolved", 0)
    
    # 预警1: Blocker数量过多
    if blocker_count >= 5:
        alerts.append({
            "level": "critical",
            "code": "BLOCKER_OVERLOAD",
            "message": f"存在 {blocker_count} 个未解决的 Blocker 问题，可能严重阻塞项目进度",
            "suggestion": "立即组织专项会议，优先闭环所有Blocker问题",
        })
    elif blocker_count >= 3:
        alerts.append({
            "level": "warning",
            "code": "BLOCKER_ATTENTION",
            "message": f"存在 {blocker_count} 个未解决的 Blocker 问题，需要关注",
            "suggestion": "本周内优先解决Blocker问题",
        })
    
    # 预警2: BC数量过多
    if bc_count >= 50:
        alerts.append({
            "level": "critical",
            "code": "BC_OVERLOAD",
            "message": f"未解决 BC 问题达 {bc_count} 个，数量严重超标",
            "suggestion": "启动BC问题专项清理行动，目标本周下降20%",
        })
    elif bc_count >= 30:
        alerts.append({
            "level": "warning",
            "code": "BC_ATTENTION",
            "message": f"未解决 BC 问题达 {bc_count} 个，需要加快解决速度",
            "suggestion": "关注BC问题最多的模块，优先处理",
        })
    
    # 预警3: FAIL模块过多
    if fail_modules >= 15:
        alerts.append({
            "level": "critical",
            "code": "FAIL_MODULES_OVERLOAD",
            "message": f"{fail_modules} 个模块处于 FAIL 状态，问题分布广泛",
            "suggestion": "按模块BC数量排序，逐个攻坚",
        })
    elif fail_modules >= 10:
        alerts.append({
            "level": "warning",
            "code": "FAIL_MODULES_ATTENTION",
            "message": f"{fail_modules} 个模块处于 FAIL 状态，需要关注",
            "suggestion": "优先处理BC数量最多的TOP3模块",
        })
    
    # 预警4: 未解决率过高
    if total > 0:
        unresolved_rate = unresolved / total * 100
        if unresolved_rate >= 40:
            alerts.append({
                "level": "critical",
                "code": "UNRESOLVED_RATE_HIGH",
                "message": f"未解决率达 {unresolved_rate:.1f}%，解决速度严重不足",
                "suggestion": "增加解决资源，控制新增问题数量",
            })
        elif unresolved_rate >= 30:
            alerts.append({
                "level": "warning",
                "code": "UNRESOLVED_RATE_ATTENTION",
                "message": f"未解决率达 {unresolved_rate:.1f}%，需要关注",
                "suggestion": "确保解决速度 >= 新增速度",
            })
    
    # 预警5: 问题老化检查（老化分析函数由 CR 分析域提供，缺失时跳过该项，不影响其它预警）
    try:
        from services.pa_snapshot import analyze_issue_aging  # noqa: F401
        aging_result, _ = analyze_issue_aging(project_key)
    except (ImportError, AttributeError, NameError):
        aging_result = None
    if aging_result:
        a30 = aging_result.get("aging_30_days", {})
        a14 = aging_result.get("aging_14_days", {})
        if a30.get("count", 0) >= 5:
            alerts.append({
                "level": "critical",
                "code": "AGING_OVER_30D",
                "message": f"{a30['count']} 个问题超过30天未解决，存在技术难点或资源不足",
                "suggestion": "专项review长期未解决问题，评估是否需要升级处理",
            })
        elif a14.get("count", 0) >= 10:
            alerts.append({
                "level": "warning",
                "code": "AGING_OVER_14D",
                "message": f"{a14['count']} 个问题超过14天未解决，需要关注",
                "suggestion": "每周定期review老化问题，避免问题被遗忘",
            })
    
    # 计算整体预警等级
    critical_count = sum(1 for a in alerts if a["level"] == "critical")
    warning_count = sum(1 for a in alerts if a["level"] == "warning")
    
    if critical_count > 0:
        overall_level = "critical"
        overall_message = f"项目存在 {critical_count} 个严重预警，需要立即处理"
    elif warning_count > 0:
        overall_level = "warning"
        overall_message = f"项目存在 {warning_count} 个警告预警，需要关注"
    else:
        overall_level = "healthy"
        overall_message = "项目状态健康，无触发预警"
    
    return {
        "project_key": project_key,
        "project_name": project_name,
        "overall_level": overall_level,
        "overall_message": overall_message,
        "critical_count": critical_count,
        "warning_count": warning_count,
        "alerts": alerts,
        "checked_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


