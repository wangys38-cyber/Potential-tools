# -*- coding: utf-8 -*-
"""S2 无人值守可靠性：失败分类、重试退避、幂等去重、故障告警文案、任务健康度。

设计约束（与 10.0 路线图一致）：
- 只做确定性逻辑，不引入 LLM 判断"这次失败要不要重试"；
- 重试只针对瞬时错误（网络/超时/限流/5xx），配置与鉴权错误立即失败；
- 幂等只覆盖"一天一份"的产物（日报、周报及其通知），不干扰按间隔巡检类任务；
- 告警只在**最终失败**时发一次，避免重试期间连续轰炸。
"""
import json
import os
import threading
from datetime import datetime, timedelta
import logging

logger = logging.getLogger(__name__)

SCHEDULER_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data', 'scheduler')
IDEMPOTENCY_FILE = os.path.join(SCHEDULER_DIR, 'idempotency.json')

# 重试策略：指数退避，最多 2 次重试（合计最多 3 次尝试）
MAX_RETRIES = 2
RETRY_BASE_SECONDS = 5          # 5s -> 10s
RETRY_MAX_SECONDS = 60          # 单次退避上限
IDEMPOTENCY_TTL_HOURS = 20      # 当天的产物在 20 小时内不重复发送
IDEMPOTENCY_KEEP_DAYS = 7       # 幂等记录保留 7 天

# 不可重试：配置缺失、鉴权、参数/结构错误。命中即立即失败。
FATAL_PATTERNS = (
    '未配置', '未设置', 'not configured', 'missing config',
    '401', '403', 'unauthorized', 'forbidden', 'invalid token',
    'invalid_client', '认证失败', '鉴权', '没有权限', 'permission denied',
    '不存在', 'not found', '404', '参数错误', 'invalid argument',
    '契约校验失败', 'contract', 'no such file', 'filenotfounderror',
    '未找到', '路径',
)

# 可重试：网络、连接、超时、限流、服务端 5xx。
RETRYABLE_PATTERNS = (
    'timeout', 'timed out', '超时',
    'connection', 'connect ', 'connectionrefused', 'connectionreset',
    '远程', 'remote end closed', 'broken pipe', 'network', 'unreachable',
    'temporarily', 'temporary failure',
    'rate limit', 'ratelimit', 'too many requests', '429',
    '500', '502', '503', '504', 'max retries', 'ssl',
)

_idem_lock = threading.Lock()


# ------------------------------------------------------------------ 失败分类

def classify_failure(text):
    """把错误文本分成 'fatal'（不重试）或 'retryable'（可重试）。

    判定顺序：先看不可重试特征，再看可重试特征；两者都没有时按可重试处理，
    因为真实失败里瞬时错误占多数，而多试两次的代价远小于静默漏发。
    """
    low = str(text or '').lower()
    if not low.strip():
        return 'retryable'
    for p in FATAL_PATTERNS:
        if p in low:
            return 'fatal'
    for p in RETRYABLE_PATTERNS:
        if p in low:
            return 'retryable'
    return 'retryable'


def retry_delay(attempt):
    """第 attempt 次重试前的等待秒数（attempt 从 0 开始）。"""
    delay = RETRY_BASE_SECONDS * (2 ** attempt)
    return min(delay, RETRY_MAX_SECONDS)


# ------------------------------------------------------------------ 幂等去重

def _load_idem():
    if not os.path.exists(IDEMPOTENCY_FILE):
        return {}
    try:
        with open(IDEMPOTENCY_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_idem(data):
    os.makedirs(os.path.dirname(IDEMPOTENCY_FILE), exist_ok=True)
    tmp = IDEMPOTENCY_FILE + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, IDEMPOTENCY_FILE)


def daily_key(task_type, project_key, channel='email', day=None):
    """同一天、同一任务类型、同一项目的幂等键。"""
    d = day or datetime.now().strftime('%Y-%m-%d')
    return '%s:%s:%s:%s' % (task_type, project_key or '-', channel, d)


def is_claimed(key, ttl_hours=None):
    if not key:
        return False
    ttl = IDEMPOTENCY_TTL_HOURS if ttl_hours is None else ttl_hours
    with _idem_lock:
        data = _load_idem()
        rec = data.get(key)
        if not rec:
            return False
        try:
            at = datetime.strptime(rec.get('at', ''), '%Y-%m-%d %H:%M:%S')
        except Exception:
            return False
        return (datetime.now() - at) <= timedelta(hours=ttl)


def claim(key, task_id='', channel=''):
    """占用幂等键。已占用（且未过期）返回 False。"""
    if not key:
        return True
    with _idem_lock:
        data = _load_idem()
        rec = data.get(key)
        if rec:
            try:
                at = datetime.strptime(rec.get('at', ''), '%Y-%m-%d %H:%M:%S')
                if (datetime.now() - at) <= timedelta(hours=IDEMPOTENCY_TTL_HOURS):
                    return False
            except Exception:
                logger.debug("[silent] claim 忽略异常", exc_info=True)
        data[key] = {
            'at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
            'task_id': task_id,
            'channel': channel,
        }
        _save_idem(_purge(data))
        return True


def release(key):
    """释放幂等键（发送失败时用，避免占位却没发出去）。"""
    if not key:
        return
    with _idem_lock:
        data = _load_idem()
        if key in data:
            data.pop(key, None)
            _save_idem(_purge(data))


def _purge(data):
    cutoff = datetime.now() - timedelta(days=IDEMPOTENCY_KEEP_DAYS)
    out = {}
    for k, rec in data.items():
        try:
            at = datetime.strptime(rec.get('at', ''), '%Y-%m-%d %H:%M:%S')
        except Exception:
            logger.debug("[silent] _purge 忽略异常", exc_info=True)
            continue
        if at >= cutoff:
            out[k] = rec
    return out


# ------------------------------------------------------------------ 告警文案

def failure_alert_text(task, result, consecutive_failures=0, last_success=None):
    """最终失败时的告警正文：错误摘要 + 最近成功时间 + 连续失败次数。"""
    err = (result.get('error') or result.get('message') or '未知错误')
    lines = [
        '🚨 定时任务执行失败',
        '任务: %s（%s）' % (task.get('name', ''), task.get('type', '')),
        '项目: %s' % task.get('project_key', '-'),
        '连续失败: %s 次' % consecutive_failures,
        '最近成功: %s' % (last_success or '无记录'),
        '本次尝试: %s 次（重试 %s 次）' % (result.get('attempts', 1),
                                       max(0, int(result.get('attempts', 1)) - 1)),
        '失败分类: %s' % result.get('failure_category', 'unknown'),
        '时间: %s' % result.get('finished_at', ''),
        '',
        '错误摘要:',
        str(err)[:600],
    ]
    return '\n'.join(lines)


def failure_alert_subject(task, result):
    return '【定时任务失败】%s %s' % (task.get('project_key', ''),
                                task.get('name', task.get('type', '')))


# ------------------------------------------------------------------ 任务健康度

def task_health(task, logs, stale_hours=26, now=None):
    """单个任务的健康快照（成功率、连续失败、最近产物时间、数据新鲜度）。"""
    now = now or datetime.now()
    tid = task.get('id')
    runs = [l for l in (logs or []) if l.get('task_id') == tid]
    ok_runs = [l for l in runs if l.get('status') == 'success']
    rate = round(len(ok_runs) / len(runs) * 100, 1) if runs else None
    last_success = max((l.get('started_at', '') for l in ok_runs), default=None) or None

    age = task.get('snapshot_age_hours')
    stale = None
    if age is not None:
        stale = age > stale_hours
    next_run = task.get('next_run')
    overdue = False
    if next_run:
        try:
            overdue = (now - datetime.strptime(next_run, '%Y-%m-%d %H:%M:%S')).total_seconds() > 600
        except Exception:
            overdue = False

    return {
        'id': tid,
        'name': task.get('name', ''),
        'type': task.get('type', ''),
        'project_key': task.get('project_key', ''),
        'enabled': task.get('enabled', True),
        'run_count': task.get('run_count', 0),
        'success_count': task.get('success_count', 0),
        'fail_count': task.get('fail_count', 0),
        'consecutive_failures': task.get('consecutive_fail_count', 0),
        'success_rate': rate,
        'recent_runs': len(runs),
        'last_run': task.get('last_run'),
        'last_success': last_success or task.get('last_success_at'),
        'next_run': next_run,
        'overdue': overdue,
        'snapshot_age_hours': age,
        'data_stale': stale,
    }


def health_summary(tasks, logs, stale_hours=26):
    items = [task_health(t, logs, stale_hours=stale_hours) for t in (tasks or [])]
    unhealthy = [i for i in items if (i['consecutive_failures'] or 0) >= 3 or (i['data_stale'])]
    return {
        'total': len(items),
        'enabled': len([i for i in items if i['enabled']]),
        'unhealthy': len(unhealthy),
        'tasks': items,
    }
