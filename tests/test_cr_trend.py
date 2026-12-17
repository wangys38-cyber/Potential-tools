# -*- coding: utf-8 -*-
"""CR 新增 / 解决趋势（v13.3.11）的回归测试。

用户认可的回答范式：「Santos 项目的近 20 天的 CR 新增和解决数据」那条——
一句话结论 → 汇总指标表 → 每日明细表 → 2~3 条观察 → 口径说明。

锁定：
1. 趋势类问题能识别，解决率 / 稳定性 / 进度类不被误接管；
2. parse_days 正确解析「近 20 天 / 最近 7 天 / 近两周」；
3. answer_for 汇总数字、每日明细、峰值观察正确；
4. 路由 / 智能体接好：确定性直达 + query_cr_trend 工具 + 预判。
"""
import pytest

from services import cr_trend


@pytest.mark.parametrize('question', [
    'Santos项目的近20天的CR新增和解决数据',
    'Santos 最近一周 CR 新增和解决',
    'SANTOS 近两周 bug 趋势',
    'Santos 最近7天的CR解决趋势',
    'Arceau Lite 近 30 天新增和解决了多少 CR',
    '最近的 CR 新增趋势',
])
def test_trend_questions_detected(question):
    assert cr_trend.is_trend_question(question) is True


@pytest.mark.parametrize('question', [
    'Santos CR 解决率多少',
    'Santos 有哪些未解决的 CR',
    'Santos 有哪些稳定性问题',
    'Santos 的 DOU 数据',
    'Arceau Lite 的 bringup 完成度',
    'Santos 当前项目状态如何',
    '近 20 天小米生态的动态',          # 没有 CR / Bug 对象
    'Santos CR 有多少条',               # 没有趋势类词，也没问新增 + 解决
])
def test_non_trend_questions_ignored(question):
    assert cr_trend.is_trend_question(question) is False


def test_parse_days():
    assert cr_trend.parse_days('Santos 近20天的CR新增和解决数据') == 20
    assert cr_trend.parse_days('最近 7 天的 CR 趋势') == 7
    assert cr_trend.parse_days('近 3 周 CR 新增') == 21
    assert cr_trend.parse_days('近两周 CR 新增和解决') == 14
    assert cr_trend.parse_days('最近 CR 新增') == 7
    assert cr_trend.parse_days('CR 新增和解决趋势') == cr_trend.DEFAULT_DAYS
    assert cr_trend.parse_days('近 9999 天 CR 新增') == cr_trend.MAX_DAYS


def _snap():
    return {
        'project_key': 'EKSANTOS', 'project_name': 'Santos',
        'generated_at': '2026-12-17 12:06:00',
        'stats': {'unresolved': 358},
        'health': {'score': 41, 'label': '风险'},
        'daily_stats': [
            {'date': '2026-11-25', 'new_count': 50, 'resolved_count': 50},   # 窗口外
            {'date': '2026-11-29', 'new_count': 4, 'resolved_count': 0},
            {'date': '2026-11-30', 'new_count': 8, 'resolved_count': 5},
            {'date': '2026-12-03', 'new_count': 12, 'resolved_count': 8},
            {'date': '2026-12-14', 'new_count': 3, 'resolved_count': 15},
            {'date': '2026-12-16', 'new_count': 2, 'resolved_count': 29},
        ],
    }


def test_answer_contains_summary_detail_and_observation(monkeypatch):
    monkeypatch.setattr('services.pa_snapshot.load_snapshot', lambda key: _snap())
    ans = cr_trend.answer_for('EKSANTOS', 20)
    assert ans
    assert '近 20 天' in ans and '2026-11-28' in ans and '2026-12-17' in ans
    assert '**29** 条' in ans and '**57** 条' in ans          # 窗口内新增 29 / 解决 57
    assert '| 日期 | 新增 | 解决 |' in ans
    assert '| 11-29 | 4 | 0 |' in ans and '| 12-16 | 2 | 29 |' in ans
    assert '11-25' not in ans                                 # 窗口外的行不列
    assert '新增峰值' in ans and '12-03（12 条）' in ans
    assert '解决高峰' in ans and '12-16（29 条）' in ans
    assert '358' in ans and '41' in ans and '风险' in ans
    assert '口径' in ans


def test_answer_missing_snapshot(monkeypatch):
    monkeypatch.setattr('services.pa_snapshot.load_snapshot', lambda key: None)
    assert cr_trend.answer_for('EKNOPE', 20) is None


def test_answer_empty_daily_stats(monkeypatch):
    snap = _snap()
    snap['daily_stats'] = []
    monkeypatch.setattr('services.pa_snapshot.load_snapshot', lambda key: snap)
    ans = cr_trend.answer_for('EKSANTOS', 20)
    assert ans and '没有每日趋势数据' in ans


def test_agent_hint_points_to_trend_tool(monkeypatch):
    from services import kb_agent
    monkeypatch.setattr(kb_agent, '_all_rows', lambda: [
        {'key': 'EKSANTOS', 'project': 'Santos'}, {'key': 'EKARCEAULT', 'project': 'Arceau_lite'}])
    hint = kb_agent._intent_hint('Santos项目的近20天的CR新增和解决数据')
    assert hint['tools'] == ['query_cr_trend']
    assert hint['key'] == 'EKSANTOS'


def test_agent_trend_tool_direct(monkeypatch):
    from services import kb_agent
    monkeypatch.setattr('services.pa_snapshot.load_snapshot', lambda key: _snap())
    obs, _ctxs, status = kb_agent._execute('query_cr_trend', {'project_key': 'EKSANTOS', 'days': 20}, 1)
    assert isinstance(obs, str) and '每日明细' in obs and status
    assert 'query_cr_trend' in kb_agent._TOOL_NAMES
    assert 'query_cr_trend' in kb_agent._DIRECT_TOOLS


def test_fast_deterministic_hits_trend(monkeypatch):
    from routes import knowledge_base as kb_routes
    monkeypatch.setattr(kb_routes, '_cr_trend_answer',
                        lambda q: '**Santos 近 20 天 CR**：新增 82、解决 88。')
    res = kb_routes._fast_deterministic_answer('Santos项目的近20天的CR新增和解决数据', 1, None)
    assert res and '新增 82' in res[0]
    assert kb_routes._fast_deterministic_answer('Santos项目的近20天的CR新增和解决数据', 1, ['doc1']) is None