# -*- coding: utf-8 -*-
"""Agent 项目类工具的严重度/状态口径：真实快照里 sev 是 blocker/critical，
模块用 fail 布尔判定，早期实现按 B/C 短码与 status 文本匹配会静默返回 0。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from services.agent_engine import ExecutionContext
from services.agent_tools import register_builtin_tools, _module_failed, _sev_key


def _ctx_with(snapshot):
    register_builtin_tools()
    ctx = ExecutionContext(agent_id='agent_test', task='test')
    ctx.data['project_snapshot'] = snapshot
    ctx.data['project_key'] = 'EKSANTOS'
    return ctx


SNAP = {
    'project_key': 'EKSANTOS',
    'modules': [
        {'module': 'FW_蓝牙电话_Call', 'fail': True, 'total': 289, 'unresolved': 29,
         'bc': 16, 'b': 2, 'c': 14, 'open_bc_count': 16, 'top_list': []},
        {'module': 'FW_显示_Display', 'fail': False, 'total': 120, 'unresolved': 3,
         'bc': 0, 'b': 0, 'c': 0, 'open_bc_count': 0, 'top_list': []},
        {'module': 'FW_音频_Audio', 'fail': True, 'total': 80, 'unresolved': 7,
         'bc': 4, 'b': 0, 'c': 4, 'open_bc_count': 4, 'top_list': []},
    ],
    'unresolved_bc': [
        {'id': 'EKSANTOS-1', 'title': 'b1', 'sev': 'blocker'},
        {'id': 'EKSANTOS-2', 'title': 'b2', 'sev': 'blocker'},
        {'id': 'EKSANTOS-3', 'title': 'c1', 'sev': 'critical'},
        {'id': 'EKSANTOS-4', 'title': 'c2', 'sev': 'critical'},
        {'id': 'EKSANTOS-5', 'title': 'c3', 'sev': 'critical'},
    ],
}


def _tool(name):
    from services.agent_engine import tool_registry
    return tool_registry.get(name)


def test_sev_key_normalizes_both_forms():
    assert _sev_key({'sev': 'blocker'}) == 'blocker'
    assert _sev_key({'sev': 'B'}) == 'blocker'
    assert _sev_key({'severity': 'Critical'}) == 'critical'
    assert _sev_key({'sev': 'c'}) == 'critical'
    assert _sev_key({}) == ''


def test_module_failed_prefers_bool():
    assert _module_failed({'fail': True}) is True
    assert _module_failed({'fail': False}) is False
    assert _module_failed({'status': 'FAIL'}) is True
    assert _module_failed({'status': 'PASS'}) is False


def test_unresolved_bc_counts_match_severity():
    ctx = _ctx_with(SNAP)
    res = _tool('query_unresolved_bc').handler({}, ctx)
    assert res['total'] == 5
    assert res['blocker_count'] == 2
    assert res['critical_count'] == 3


def test_unresolved_bc_severity_filter():
    ctx = _ctx_with(SNAP)
    tool = _tool('query_unresolved_bc')
    assert len(tool.handler({'severity': 'blocker'}, ctx)['items']) == 2
    assert len(tool.handler({'severity': 'critical'}, ctx)['items']) == 3


def test_module_status_counts_and_filter():
    ctx = _ctx_with(SNAP)
    tool = _tool('query_module_status')
    res = tool.handler({}, ctx)
    assert res['total_modules'] == 3
    assert res['fail_count'] == 2
    assert res['pass_count'] == 1
    assert res['modules'][0]['module'] == 'FW_蓝牙电话_Call'  # 按未解决 BC 降序
    only_fail = tool.handler({'status': 'fail'}, ctx)
    assert {m['module'] for m in only_fail['modules']} == {'FW_蓝牙电话_Call', 'FW_音频_Audio'}
    only_pass = tool.handler({'status': 'pass'}, ctx)
    assert [m['module'] for m in only_pass['modules']] == ['FW_显示_Display']
