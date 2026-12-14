# -*- coding: utf-8 -*-
"""开发阶段 / 里程碑配置（V10.0 P4 拆分自 services/project_assistant.py）。"""
import os
import json
import datetime
import logging

logger = logging.getLogger(__name__)


# ==================== 开发阶段配置 ====================

DEV_STAGES = ["Bring Up", "FC", "SQR3", "SQR4", "SQR5", "CF", "RRR"]

def _dev_stage_config_path():
    """获取开发阶段配置文件路径"""
    import os
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    data_dir = os.path.join(base_dir, "data")
    os.makedirs(data_dir, exist_ok=True)
    return os.path.join(data_dir, "dev_stage_config.json")

def get_project_dev_stage(project_key):
    """获取项目的开发阶段"""
    import json
    import os
    config_path = _dev_stage_config_path()
    if not os.path.exists(config_path):
        return ""
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            config = json.load(f)
        return config.get(project_key, "")
    except Exception:
        return ""

def save_project_dev_stage(project_key, stage):
    """保存项目的开发阶段"""
    import json
    import os
    config_path = _dev_stage_config_path()
    config = {}
    if os.path.exists(config_path):
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                config = json.load(f)
        except Exception:
            config = {}
    config[project_key] = stage
    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=2)


# ==================== 里程碑日期配置（来自 SWPD 工作簿 Schedule） ====================

def _milestone_config_path():
    """获取里程碑配置文件路径"""
    import os
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    data_dir = os.path.join(base_dir, "data")
    os.makedirs(data_dir, exist_ok=True)
    return os.path.join(data_dir, "milestone_config.json")

def get_project_milestones(project_key):
    """获取项目的里程碑日期列表（[{name, planned, actual}]）；未配置返回空列表"""
    import json
    import os
    config_path = _milestone_config_path()
    if not os.path.exists(config_path):
        return []
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            config = json.load(f)
        rows = config.get(project_key) or []
        out = []
        for r in rows:
            if not r or not r.get("name"):
                continue
            out.append({
                "name": str(r.get("name")),
                "planned": (str(r.get("planned")) if r.get("planned") else ""),
                "actual": (str(r.get("actual")) if r.get("actual") else ""),
            })
        return out
    except Exception:
        return []


def _datetime_str_to_date(value):
    """把里程碑日期字符串（YYYY-MM-DD 或带时间）解析为 date；失败返回 None"""
    try:
        if hasattr(value, "date"):
            return value.date()
        s = str(value).strip()
        if not s:
            return None
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y/%m/%d"):
            try:
                return datetime.datetime.strptime(s, fmt).date()
            except Exception:
                logger.debug("[silent] _datetime_str_to_date 忽略异常", exc_info=True)
                continue
        return None
    except Exception:
        return None

