# -*- coding: utf-8 -*-
"""create_cr 批量建单：负责人与截止日要能按行对齐。

真实诉求（2026-12-11）：把 SPM Checklist 表格里 30 行建成 eDart Check List，
每行负责人和截止日都不一样，而工具原本只暴露标题/描述/组件/优先级，
结果 30 条只能全挂到同一个人、日期全丢。
"""
import pytest

from services.agent_engine import ExecutionContext
from services.agent_tools import register_builtin_tools


class FakeClient:
    def __init__(self):
        self.created = []

    def search(self, jql, fields=None, page_size=200):
        return []

    def create_issue(self, **kwargs):
        self.created.append(kwargs)
        return {'key': f'EKARCEAULT-{100 + len(self.created)}'}


@pytest.fixture
def env(monkeypatch):
    register_builtin_tools()
    fake = FakeClient()
    monkeypatch.setattr('services.project_assistant._client', lambda: (fake, {}))
    monkeypatch.setattr('services.pa_snapshot.resolve_project_context',
                        lambda key, explicit_key=None: {'key': key})
    ctx = ExecutionContext(agent_id='agent_test', task='test')
    ctx.data['project_key'] = 'EKARCEAULT'
    from services.agent_engine import tool_registry
    return tool_registry.get('create_cr'), ctx, fake


def test_assignee_and_due_are_paired_per_row(env):
    tool, ctx, fake = env
    res = tool.handler({
        'project_key': 'EKARCEAULT',
        'summary': ['A 行', 'B 行', 'C 行'],
        'assignee': ['liwen16@example.com', 'sunkl5@example.com', 'wangys38@example.com'],
        'duedate': ['2027-01-02', '2027-03-01', '2027-05-30'],
    }, ctx)

    assert res['count'] == 3
    by_summary = {c['summary']: c for c in fake.created}
    assert by_summary['A 行']['extra_fields']['assignee'] == {'name': 'liwen16@example.com'}
    assert by_summary['A 行']['extra_fields']['duedate'] == '2027-01-02'
    assert by_summary['B 行']['extra_fields']['assignee'] == {'name': 'sunkl5@example.com'}
    assert by_summary['B 行']['extra_fields']['duedate'] == '2027-03-01'
    assert by_summary['C 行']['extra_fields']['assignee'] == {'name': 'wangys38@example.com'}
    assert by_summary['C 行']['extra_fields']['duedate'] == '2027-05-30'


def test_single_assignee_applies_to_whole_batch(env):
    tool, ctx, fake = env
    tool.handler({
        'project_key': 'EKARCEAULT',
        'summary': ['A 行', 'B 行'],
        'assignee': 'wangys38@example.com',
    }, ctx)
    assert [c['extra_fields']['assignee'] for c in fake.created] == [
        {'name': 'wangys38@example.com'}, {'name': 'wangys38@example.com'}]
    assert all('duedate' not in c['extra_fields'] for c in fake.created)


def test_duedate_is_normalized_and_invalid_dropped(env):
    tool, ctx, fake = env
    tool.handler({
        'project_key': 'EKARCEAULT',
        'summary': ['A 行', 'B 行'],
        'duedate': ['2027/1/2', '待定'],
    }, ctx)
    assert fake.created[0]['extra_fields']['duedate'] == '2027-01-02'
    assert 'duedate' not in fake.created[1]['extra_fields']


def test_short_array_leaves_missing_row_without_assignee(env):
    tool, ctx, fake = env
    tool.handler({
        'project_key': 'EKARCEAULT',
        'summary': ['A 行', 'B 行'],
        'assignee': ['liwen16@example.com'],
    }, ctx)
    assert fake.created[0]['extra_fields']['assignee'] == {'name': 'liwen16@example.com'}
    assert 'assignee' not in fake.created[1]['extra_fields']
