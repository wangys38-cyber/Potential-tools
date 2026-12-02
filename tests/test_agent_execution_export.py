# -*- coding: utf-8 -*-
"""Agent 执行记录导出 Markdown：不能 500，且每步要带“调用留痕”行。"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app import app
from db import agent_v2
from services import agent_trace


def _client():
    app.config['TESTING'] = True
    return app.test_client()


def _fake_execution(eid=9001):
    return {
        'id': eid,
        'task': '查询 EKSANTOS 未解决 BC',
        'status': 'completed',
        'agent_role': 'general',
        'created_at': 1793887000.0,
        'total_steps': 2,
        'completed_steps': 2,
        'final_result': '{"unresolved_bc": 83}',
    }


def _fake_steps():
    return [
        {
            'step_index': 0,
            'tool_name': 'query_project_status',
            'status': 'completed',
            'reasoning': '先取项目概览',
            'tool_output': json.dumps({'unresolved_bc': 83}, ensure_ascii=False),
            'trace': json.dumps(agent_trace.build_trace(
                'query_project_status',
                {'project_key': 'EKSANTOS'},
                {'unresolved_bc': 83, 'fail_modules': 26},
                started_at=0, duration_ms=3,
            ), ensure_ascii=False),
        },
        {
            'step_index': 1,
            'tool_name': 'query_unresolved_bc',
            'status': 'completed',
            'tool_output': '{"blocker_count": 16}',
            'trace': agent_trace.build_trace(
                'query_unresolved_bc',
                {'project_key': 'EKSANTOS'},
                {'blocker_count': 16},
                duration_ms=5,
            ),
        },
    ]


def test_export_endpoint_returns_markdown_with_trace(monkeypatch):
    monkeypatch.setattr(agent_v2, 'get_execution', lambda eid: _fake_execution(eid))
    monkeypatch.setattr(agent_v2, 'get_steps', lambda eid: _fake_steps())

    r = _client().get('/api/ai/agent/executions/9001/export')
    assert r.status_code == 200, r.data[:200]
    assert 'text/markdown' in r.headers.get('Content-Type', '')
    text = r.data.decode('utf-8')
    assert '# Agent 执行报告' in text
    assert text.count('**调用留痕**') == 2
    assert '工具 `query_project_status` · OK · 3ms' in text
    assert '出参: unresolved_bc=83; fail_modules=26' in text or 'fail_modules=26' in text


def test_trace_may_be_dict_or_json_string():
    raw = agent_trace.build_trace('t', {'a': 1}, {'b': 2}, duration_ms=7)
    for value in (raw, json.dumps(raw, ensure_ascii=False)):
        line = agent_trace.trace_line(agent_trace.parse_trace(value))
        assert '工具 `t`' in line and 'OK' in line and '7ms' in line


def test_export_handles_step_without_trace(monkeypatch):
    steps = _fake_steps()
    steps[1].pop('trace')
    monkeypatch.setattr(agent_v2, 'get_execution', lambda eid: _fake_execution(eid))
    monkeypatch.setattr(agent_v2, 'get_steps', lambda eid: steps)

    r = _client().get('/api/ai/agent/executions/9001/export')
    assert r.status_code == 200
    text = r.data.decode('utf-8')
    assert text.count('**调用留痕**') == 1
