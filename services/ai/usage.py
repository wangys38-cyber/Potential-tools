"""AI 调用用量台账（V12 P1-2 / V13 P1-4）：读取 data/ai_usage.jsonl 的只读聚合。

记录由 ai_utils._record_usage 追加，本模块只负责汇总展示与预算判定，
不参与调用决策（超预算只告警，不阻断）。
"""
import json
import os
from datetime import datetime, timedelta

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
USAGE_PATH = os.path.join(DATA_DIR, 'data', 'ai_usage.jsonl')
BUDGET_PATH = os.path.join(DATA_DIR, 'data', 'ai_usage_budget.json')

UNLABELED = '未标注'


def _parse_ts(value):
    try:
        return datetime.strptime(value, '%Y-%m-%d %H:%M:%S')
    except (TypeError, ValueError):
        return None


def _read_rows(days=7):
    if not os.path.exists(USAGE_PATH):
        return []
    cutoff = datetime.now() - timedelta(days=max(1, int(days)))
    rows = []
    try:
        with open(USAGE_PATH, 'r', encoding='utf-8') as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except (json.JSONDecodeError, TypeError):
                    continue
                ts = _parse_ts(row.get('ts'))
                if ts and ts >= cutoff:
                    rows.append(row)
    except OSError:
        return []
    return rows


def _bucket():
    return {'calls': 0, 'ok': 0, 'failed': 0, 'fallback': 0, 'tokens': 0, '_latency': []}


def _fill(bucket, row):
    bucket['calls'] += 1
    if row.get('ok'):
        bucket['ok'] += 1
    else:
        bucket['failed'] += 1
    if row.get('fallback'):
        bucket['fallback'] += 1
    bucket['tokens'] += int((row.get('tokens') or {}).get('total') or 0)
    latency = row.get('latency_ms')
    if isinstance(latency, (int, float)):
        bucket['_latency'].append(latency)


def _finish(buckets, sort_key='tokens'):
    items = []
    for bucket in buckets.values():
        lat = bucket.pop('_latency', [])
        bucket['avg_latency_ms'] = round(sum(lat) / len(lat)) if lat else None
        items.append(bucket)
    items.sort(key=lambda x: (x.get(sort_key) or 0, x.get('calls') or 0), reverse=True)
    return items


def summary(days=7):
    """按服务商/模型、项目、用途三个维度聚合调用数、成功率、降级次数、token 与平均耗时。"""
    rows = _read_rows(days)
    providers, projects, features = {}, {}, {}
    totals = {'calls': 0, 'ok': 0, 'failed': 0, 'fallback': 0, 'tokens': 0}
    latencies = []
    for row in rows:
        key = (row.get('provider') or '?', row.get('model') or '?')
        _fill(providers.setdefault(key, dict(_bucket(), provider=key[0], model=key[1])), row)

        pkey = (row.get('project_key') or '').upper() or UNLABELED
        _fill(projects.setdefault(pkey, dict(_bucket(), project_key=pkey)), row)

        fkey = row.get('feature') or UNLABELED
        _fill(features.setdefault(fkey, dict(_bucket(), feature=fkey)), row)

        totals['calls'] += 1
        if row.get('ok'):
            totals['ok'] += 1
        else:
            totals['failed'] += 1
        if row.get('fallback'):
            totals['fallback'] += 1
        totals['tokens'] += int((row.get('tokens') or {}).get('total') or 0)
        latency = row.get('latency_ms')
        if isinstance(latency, (int, float)):
            latencies.append(latency)

    return {
        'days': int(days),
        'totals': dict(totals, avg_latency_ms=round(sum(latencies) / len(latencies)) if latencies else None),
        'providers': _finish(providers, 'calls'),
        'projects': _finish(projects),
        'features': _finish(features),
        'unlabeled_calls': projects.get(UNLABELED, {}).get('calls', 0),
    }


# ---------------- 月度预算（只提醒，不阻断） ----------------

def load_budget():
    """{monthly_tokens: int, monthly_calls: int}；0 或缺失表示不限制。"""
    default = {'monthly_tokens': 0, 'monthly_calls': 0}
    try:
        with open(BUDGET_PATH, 'r', encoding='utf-8') as fh:
            data = json.load(fh) or {}
    except FileNotFoundError:
        return default
    except Exception:
        return default
    for k in default:
        try:
            default[k] = max(0, int(data.get(k) or 0))
        except (TypeError, ValueError):
            pass
    return default


def save_budget(monthly_tokens=None, monthly_calls=None):
    current = load_budget()
    if monthly_tokens is not None:
        current['monthly_tokens'] = max(0, int(monthly_tokens))
    if monthly_calls is not None:
        current['monthly_calls'] = max(0, int(monthly_calls))
    os.makedirs(os.path.dirname(BUDGET_PATH), exist_ok=True)
    tmp = BUDGET_PATH + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump(current, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, BUDGET_PATH)
    return current


def month_usage(now=None):
    """本月（自然月）的 token / 调用数。"""
    now = now or datetime.now()
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    cutoff_days = max(1, (now - start).days + 1)
    tokens = calls = failed = 0
    for row in _read_rows(cutoff_days):
        ts = _parse_ts(row.get('ts'))
        if not ts or ts < start:
            continue
        calls += 1
        if not row.get('ok'):
            failed += 1
        tokens += int((row.get('tokens') or {}).get('total') or 0)
    return {'month': start.strftime('%Y-%m'), 'tokens': tokens, 'calls': calls, 'failed': failed}


def budget_status(now=None):
    """当前月度用量与阈值的关系；超限时 over=True。"""
    budget = load_budget()
    used = month_usage(now)
    limits = {}
    for key, used_key in (('monthly_tokens', 'tokens'), ('monthly_calls', 'calls')):
        limit = budget.get(key) or 0
        limits[key] = {
            'limit': limit,
            'used': used[used_key],
            'ratio': round(used[used_key] / limit, 3) if limit else None,
            'over': bool(limit and used[used_key] >= limit),
        }
    return {
        'month': used['month'],
        'tokens': used['tokens'],
        'calls': used['calls'],
        'failed': used['failed'],
        'configured': any(v['limit'] for v in limits.values()),
        'limits': limits,
        'over': any(v['over'] for v in limits.values()),
    }