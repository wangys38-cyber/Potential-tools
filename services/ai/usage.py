"""AI 调用用量台账（V12 P1-2）：读取 data/ai_usage.jsonl 的只读聚合。

记录由 ai_utils._record_usage 追加，本模块只负责汇总展示，不参与调用决策。
"""
import json
import os
from datetime import datetime, timedelta

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
USAGE_PATH = os.path.join(DATA_DIR, 'data', 'ai_usage.jsonl')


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


def summary(days=7):
    """按服务商/模型聚合调用数、成功率、降级次数、token 与平均耗时。"""
    rows = _read_rows(days)
    buckets = {}
    totals = {'calls': 0, 'ok': 0, 'failed': 0, 'fallback': 0, 'tokens': 0}
    latencies = []
    for row in rows:
        key = (row.get('provider') or '?', row.get('model') or '?')
        bucket = buckets.setdefault(key, {
            'provider': key[0], 'model': key[1],
            'calls': 0, 'ok': 0, 'failed': 0, 'fallback': 0, 'tokens': 0,
            '_latency': [],
        })
        bucket['calls'] += 1
        totals['calls'] += 1
        if row.get('ok'):
            bucket['ok'] += 1
            totals['ok'] += 1
        else:
            bucket['failed'] += 1
            totals['failed'] += 1
        if row.get('fallback'):
            bucket['fallback'] += 1
            totals['fallback'] += 1
        tokens = (row.get('tokens') or {}).get('total') or 0
        bucket['tokens'] += int(tokens)
        totals['tokens'] += int(tokens)
        latency = row.get('latency_ms')
        if isinstance(latency, (int, float)):
            bucket['_latency'].append(latency)
            latencies.append(latency)

    items = []
    for bucket in buckets.values():
        lat = bucket.pop('_latency')
        bucket['avg_latency_ms'] = round(sum(lat) / len(lat)) if lat else None
        items.append(bucket)
    items.sort(key=lambda x: x['calls'], reverse=True)
    return {
        'days': int(days),
        'totals': dict(totals, avg_latency_ms=round(sum(latencies) / len(latencies)) if latencies else None),
        'providers': items,
    }
