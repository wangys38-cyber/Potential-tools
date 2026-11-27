# -*- coding: utf-8 -*-
"""快照历史归档（V10.0 P3）。

每次快照落盘时，额外写一份按日归档：

    data/project_cache/history/<PROJECT_KEY>/<YYYY-MM-DD>.json

规则：
- 每天一份，同一天重复拉取时用 generated_at 较新的那份覆盖（旧的不留）；
- 保留 30 天，超期文件在每次归档时清理；
- 归档失败只记日志，绝不阻断主快照落盘（历史是旁路能力）。

对外能力：
- archive_snapshot(snap)         写入归档并清理过期文件
- list_history(project_key)      列出可用日期（新→旧）
- load_day(project_key, day)     还原某天快照
- load_latest_before(key, day)   取某天及之前最近一份（用于"与上周对比"）
- compare_with_last_week(key)    当前 vs 上周同日（缺失时回退到最近一份）
"""
import json
import logging
import os
import re
import time

logger = logging.getLogger(__name__)

RETENTION_DAYS = 30
DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def history_root():
    from services.project_assistant import CACHE_DIR
    return os.path.join(CACHE_DIR, 'history')


def _key_dir(project_key, root=None):
    root = root or history_root()
    return os.path.join(root, str(project_key))


def _day_of(snap):
    raw = str((snap or {}).get('generated_at') or '').strip()
    if DATE_RE.match(raw[:10]):
        return raw[:10]
    built = (snap or {}).get('built_ts')
    if built:
        return time.strftime('%Y-%m-%d', time.localtime(built))
    return time.strftime('%Y-%m-%d')


def _read_json(path):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        logger.warning('历史快照读取失败 %s: %s', path, e)
        return None


def _prune(key_dir, keep_days=RETENTION_DAYS, today=None):
    cutoff = (today or time.strftime('%Y-%m-%d'))
    try:
        cutoff_ts = time.mktime(time.strptime(cutoff, '%Y-%m-%d'))
    except Exception:
        return 0
    removed = 0
    try:
        names = os.listdir(key_dir)
    except Exception:
        return 0
    for name in names:
        if not name.endswith('.json'):
            continue
        day = name[:-5]
        if not DATE_RE.match(day):
            continue
        try:
            ts = time.mktime(time.strptime(day, '%Y-%m-%d'))
        except Exception:
            continue
        if (cutoff_ts - ts) / 86400.0 > keep_days:
            try:
                os.remove(os.path.join(key_dir, name))
                removed += 1
            except Exception as e:
                logger.warning('清理过期历史失败 %s: %s', name, e)
    return removed


def archive_snapshot(snap, root=None):
    """归档一份快照，返回归档路径；失败返回 ''（不抛异常）。"""
    key = str((snap or {}).get('project_key') or '').strip()
    if not key:
        logger.warning('快照归档跳过：缺少 project_key')
        return ''
    dir_path = _key_dir(key, root)
    try:
        os.makedirs(dir_path, exist_ok=True)
    except Exception as e:
        logger.warning('快照归档目录创建失败 %s: %s', dir_path, e)
        return ''

    day = _day_of(snap)
    path = os.path.join(dir_path, day + '.json')

    # 同一天已存在：只保留 generated_at 更新的一份，避免回滚旧数据
    if os.path.exists(path):
        old = _read_json(path) or {}
        old_gen = str(old.get('generated_at') or '')
        new_gen = str(snap.get('generated_at') or '')
        if old_gen and new_gen and new_gen <= old_gen:
            _prune(dir_path)
            return path

    tmp = path + '.tmp'
    try:
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(snap, f, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception as e:
        logger.warning('快照归档写入失败 %s: %s', path, e)
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception as e:
            logger.debug('忽略异常: %s', e)
        return ''

    _prune(dir_path)
    return path


def list_history(project_key, root=None):
    """返回 [{day, generated_at, path}]，按日期从新到旧。"""
    dir_path = _key_dir(project_key, root)
    if not os.path.isdir(dir_path):
        return []
    items = []
    for name in os.listdir(dir_path):
        if not name.endswith('.json'):
            continue
        day = name[:-5]
        if not DATE_RE.match(day):
            continue
        path = os.path.join(dir_path, name)
        snap = _read_json(path) or {}
        items.append({
            'day': day,
            'generated_at': snap.get('generated_at', ''),
            'path': path,
        })
    items.sort(key=lambda x: x['day'], reverse=True)
    return items


def load_day(project_key, day, root=None):
    day = str(day or '')[:10]
    if not DATE_RE.match(day):
        return None
    return _read_json(os.path.join(_key_dir(project_key, root), day + '.json'))


def load_latest_before(project_key, day, root=None):
    """取 <= day 的最近一份：(day, snap)，没有则 (None, None)。"""
    target = str(day or '')[:10]
    for item in list_history(project_key, root):
        if item['day'] <= target:
            return item['day'], (_read_json(item['path']) or None)
    return None, None


def _shift_day(day, delta_days):
    try:
        ts = time.mktime(time.strptime(day, '%Y-%m-%d'))
    except Exception:
        ts = time.time()
    return time.strftime('%Y-%m-%d', time.localtime(ts + delta_days * 86400))


def compare_with_last_week(project_key, today=None, root=None):
    """当前快照 vs 上周同日（缺失时回退到 <= 该日最近一份）。

    返回 {'current_day','baseline_day','current','baseline','delta'}；
    任一侧缺失时对应字段为 None，`available` 为 False。
    """
    from services.health_score import health_snapshot

    history = list_history(project_key, root)
    if not history:
        return {'available': False, 'reason': '没有历史归档', 'current_day': None,
                'baseline_day': None, 'current': None, 'baseline': None, 'delta': None}

    current_day = str(today or '')[:10] if DATE_RE.match(str(today or '')[:10]) else history[0]['day']
    current_snap = load_day(project_key, current_day, root)
    if current_snap is None:
        current_day = history[0]['day']
        current_snap = _read_json(history[0]['path'])

    baseline_target = _shift_day(current_day, -7)
    baseline_day, baseline_snap = load_latest_before(project_key, baseline_target, root)

    current = health_snapshot(current_snap)
    baseline = health_snapshot(baseline_snap) if baseline_snap else None
    delta = None
    if baseline:
        delta = {k: round(current[k] - baseline[k], 1) if isinstance(current[k], (int, float)) else None
                 for k in ('score', 'total', 'unresolved', 'unresolved_rate', 'bc_unresolved',
                           'blocker_count', 'fail', 'pass')}
    return {
        'available': baseline is not None,
        'current_day': current_day,
        'baseline_day': baseline_day,
        'current': current,
        'baseline': baseline,
        'delta': delta,
    }
