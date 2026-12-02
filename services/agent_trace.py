# -*- coding: utf-8 -*-
"""Agent 工具调用留痕（V10.0 P3）。

每一步工具调用写一条可回看的 trace：
    工具名 / 入参摘要 / 出参摘要 / 耗时(ms) / 成败 / 错误摘要 / 开始时间

完整入参和完整出参仍由 agent_execution_steps 的 tool_input / tool_output 承担，
trace 只保存"一眼能看懂"的摘要，避免会话详情被大 JSON 淹没。
"""
import json
import re

INPUT_LIMIT = 160
OUTPUT_LIMIT = 220

_SECRET_KEY_RE = re.compile(r'(token|secret|password|passwd|api[_-]?key|cookie|authorization)', re.I)
_SECRET_VALUE_RE = re.compile(
    r'(?i)((?:token|secret|password|api[_-]?key)\s*[=:]\s*)["\']?[^\s"\',}]{4,}')


def mask_secrets(text):
    return _SECRET_VALUE_RE.sub(lambda m: m.group(1) + '***', str(text))


def summarize(value, limit=OUTPUT_LIMIT):
    """把任意工具入参/出参压成一行摘要。"""
    try:
        if isinstance(value, str):
            text = value
        elif isinstance(value, dict):
            parts = []
            for k in sorted(value.keys()):
                v = value[k]
                if isinstance(v, (dict, list)):
                    v = json.dumps(v, ensure_ascii=False)
                parts.append('%s=%s' % (k, v))
            text = '; '.join(parts)
        elif isinstance(value, (list, tuple)):
            text = '; '.join(summarize(v, OUTPUT_LIMIT) for v in value[:3])
            if len(value) > 3:
                text += ' …(+%d)' % (len(value) - 3)
        else:
            text = str(value)
    except Exception:
        text = repr(value)
    text = ' '.join(mask_secrets(text).split())
    if len(text) > limit:
        text = text[:limit] + '…'
    return text


def build_trace(tool_name, tool_input, tool_output=None, started_at=0.0,
                duration_ms=None, error=None, skipped=False):
    """构造一步的 trace dict（可 JSON 序列化）。"""
    import time as _time

    if duration_ms is None:
        duration_ms = int((_time.time() - started_at) * 1000) if started_at else 0
    if skipped:
        success = False
    else:
        success = error is None
    return {
        'tool': str(tool_name or ''),
        'input_summary': summarize(tool_input, INPUT_LIMIT),
        'output_summary': '' if tool_output is None else summarize(tool_output),
        'duration_ms': max(0, int(duration_ms or 0)),
        'success': success,
        'skipped': bool(skipped),
        'error': summarize(error, INPUT_LIMIT) if error else '',
        'started_at': round(started_at, 3) if started_at else 0,
    }


def trace_json(**kwargs):
    return json.dumps(build_trace(**kwargs), ensure_ascii=False)


def parse_trace(raw):
    """从 DB 里取回 trace（可能是 JSON 字符串），失败返回 {}。"""
    if not raw:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        return json.loads(raw)
    except Exception:
        return {}


def trace_line(trace):
    """执行记录导出用的一行描述。"""
    if not trace:
        return ''
    status = 'SKIPPED' if trace.get('skipped') else ('OK' if trace.get('success') else 'FAILED')
    return '工具 `%s` · %s · %dms · 入参: %s · 出参: %s%s' % (
        trace.get('tool', ''), status, int(trace.get('duration_ms') or 0),
        trace.get('input_summary', '') or '-', trace.get('output_summary', '') or '-',
        (' · 错误: ' + trace.get('error', '')) if trace.get('error') else '',
    )
