# -*- coding: utf-8 -*-
"""计划进度回答的回归测试。

覆盖用户实际踩到的问题：「Arceau Lite 的 bringup 完成度是多少，用百分比表示」
原来被 CR 快照接管，答成了 bug 解决率。这里锁定进度问题必须走计划节点统计。
"""
import pytest

from services import plan_progress


def _plan(name, key, nodes, updated=1700000000):
    return {
        'id': 'pl_test_' + name,
        'projectName': name,
        'nodes': nodes,
        'meta': {'projectKey': key},
        'updatedAt': updated,
    }


def _nodes(done, in_progress=0, pending=0):
    out = []
    idx = 1
    for _ in range(done):
        out.append({'index': idx, 'name': 'done-%d' % idx, 'status': 'done'})
        idx += 1
    for _ in range(in_progress):
        out.append({'index': idx, 'name': 'doing-%d' % idx, 'status': 'in-progress'})
        idx += 1
    for _ in range(pending):
        out.append({'index': idx, 'name': 'todo-%d' % idx, 'status': 'pending'})
        idx += 1
    return out


@pytest.fixture
def fake_plans(monkeypatch):
    plans = [
        _plan('Bring up 计划（器件级）', 'EKARCEAULT', _nodes(6, 9)),
        _plan('Device SW 计划（ARL 里程碑）', 'EKARCEAULT', _nodes(4, 1, 8)),
        _plan('Santos MR0 plan', 'EKSANTOS', _nodes(4, 1, 1)),
    ]
    monkeypatch.setattr(plan_progress, '_load_plans', lambda user_id: plans)
    return plans


@pytest.mark.parametrize('question', [
    'Arceau Lite 的 bringup 完成度是多少，用百分比表示',
    'Arceau Lite 的 SW 计划完成度',
    'Santos 的 Device SW 计划进度',
    'Arceau Lite bring up 里程碑完成情况',
])
def test_progress_questions_detected(question):
    assert plan_progress.is_progress_question(question) is True


@pytest.mark.parametrize('question', [
    'Arceau Lite 当前项目状态如何',
    'Arceau Lite 有哪些未解决 Blocker',
    'Arceau Lite 的 bug 解决进度',
    'Arceau Lite 的性能数据如何',
])
def test_non_progress_questions_ignored(question):
    assert plan_progress.is_progress_question(question) is False
    assert plan_progress.answer_for_question(question) is None


def test_bringup_percentage(fake_plans):
    ans = plan_progress.answer_for_question('Arceau Lite 的 bringup 完成度是多少，用百分比表示')
    assert ans
    # Bring up 计划 6/15 = 40.0%
    assert '40.0%' in ans
    assert '6/15' in ans
    # 同项目其它计划也要列出来，避免被读成整体进度
    assert 'Device SW 计划' in ans
    assert '30.8%' in ans


def test_sw_scope_only(fake_plans):
    ans = plan_progress.answer_for_question('Arceau Lite 的 SW 计划完成度')
    assert '30.8%' in ans
    assert 'Device SW 计划' in ans


def test_project_isolation(fake_plans):
    ans = plan_progress.answer_for_question('Santos 的 Device SW 计划进度')
    assert '66.7%' in ans
    assert 'Santos' in ans
    assert 'Arceau' not in ans


def test_no_plans_returns_none(monkeypatch):
    monkeypatch.setattr(plan_progress, '_load_plans', lambda user_id: [])
    assert plan_progress.answer_for_question('Arceau Lite 的 bringup 完成度') is None


def test_bucket_counts():
    b = plan_progress._bucket(_nodes(2, 1, 3))
    assert (b['total'], b['done'], b['in_progress'], b['pending']) == (6, 2, 1, 3)
    assert round(b['pct'], 1) == 33.3