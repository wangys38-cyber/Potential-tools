# -*- coding: utf-8 -*-
"""知识库问答智能体（v13.3.7）：JSON 协议 ReAct 循环的单测。

不连真实模型：get_llm_response 全部用桩替换，只验证
1) 模型输出解析（裸 JSON / 代码块 / 前后带废话）；
2) 工具调用 → 观察回填 → final 的完整流转；
3) 重复调用去重、未知工具不崩、LLM 报错串透传为 error；
4) search_knowledge 收集上下文并去重。
"""
import json

import pytest

from services import kb_agent


@pytest.fixture(autouse=True)
def _clear_agent_cache():
    """智能体有答案缓存（v13.3.10），用例之间互相隔离。"""
    kb_agent.clear_cache()
    yield
    kb_agent.clear_cache()


# ==================== JSON 解析 ====================
def test_parse_action_plain():
    obj = kb_agent._parse_action('{"thought":"t","action":"final","answer":"ok"}')
    assert obj['action'] == 'final' and obj['answer'] == 'ok'


def test_parse_action_code_fence():
    raw = '```json\n{"thought":"t","action":"search_knowledge","input":{"query":"NFC"}}\n```'
    obj = kb_agent._parse_action(raw)
    assert obj['action'] == 'search_knowledge'
    assert obj['input']['query'] == 'NFC'


def test_parse_action_with_prefix_text():
    raw = '好的，我来查一下：{"thought":"t","action":"list_projects","input":{}} 以上。'
    obj = kb_agent._parse_action(raw)
    assert obj['action'] == 'list_projects'


@pytest.mark.parametrize('raw', ['', '我不知道', '{不是 json}', '[]'])
def test_parse_action_garbage(raw):
    assert kb_agent._parse_action(raw) is None


# ==================== 项目 key 归一 ====================
def test_resolve_key_aliases():
    rows = [{'key': 'EKARCEAULT', 'project': 'Arceau_lite'},
            {'key': 'EKSANTOS', 'project': 'Santos'}]
    assert kb_agent._resolve_key('arceau lite', rows) == 'EKARCEAULT'
    assert kb_agent._resolve_key('Arceau_lite', rows) == 'EKARCEAULT'
    assert kb_agent._resolve_key('EKARCEAULT', rows) == 'EKARCEAULT'
    assert kb_agent._resolve_key('santos', rows) == 'EKSANTOS'
    assert kb_agent._resolve_key('ARCEAU', rows) == 'EKARCEAULT'
    assert kb_agent._resolve_key('', rows) == ''


# ==================== 主循环 ====================
_ROWS = [{'key': 'EKARCEAULT', 'project': 'Arceau_lite', 'total': 10,
          'unresolved': 1, 'health_score': 80}]


class _FakeKB:
    def query(self, q, top_k=8, category=None, doc_filter=None):
        return [
            {'content': 'NFC 认证流程：先过 TTIA，再过 Fidesmo。',
             'metadata': {'title': 'NFC 认证', 'category': '流程', 'doc_id': 'd1'}, 'score': 0.9},
            {'content': 'NFC 认证流程补充说明。',
             'metadata': {'title': 'NFC 认证', 'category': '流程', 'doc_id': 'd1'}, 'score': 0.8},
            {'content': 'Fidesmo SDK 接入注意事项。',
             'metadata': {'title': 'Fidesmo SDK', 'category': '方案', 'doc_id': 'd2'}, 'score': 0.7},
        ]


def _patch_base(monkeypatch, replies):
    calls = []

    def fake_llm(prompt, system=None, temperature=0.3, max_tokens=2000):
        calls.append(prompt)
        idx = min(len(calls) - 1, len(replies) - 1)
        return replies[idx]

    monkeypatch.setattr('services.ai.knowledge_base.get_llm_response', fake_llm)
    monkeypatch.setattr(kb_agent, '_all_rows', lambda: list(_ROWS))
    monkeypatch.setattr('services.plan_progress._load_plans', lambda user_id=1: [])
    return calls


def test_tool_then_final(monkeypatch):
    replies = [
        json.dumps({'thought': '先看项目', 'action': 'list_projects', 'input': {}}),
        json.dumps({'thought': '够了', 'action': 'final', 'answer': 'Arceau Lite 当前未解决 1 个。'}),
    ]
    calls = _patch_base(monkeypatch, replies)
    events = list(kb_agent.run_stream('Arceau Lite 现在几个未解决'))
    finals = [e for e in events if e['type'] == 'final']
    statuses = [e for e in events if e['type'] == 'status']
    assert len(finals) == 1
    assert '未解决 1 个' in finals[0]['answer']
    assert statuses and statuses[0]['stage'] == 'read'
    assert len(calls) == 2
    # 第二轮 prompt 里带上了工具观察
    assert 'list_projects' in calls[1] and 'EKARCEAULT' in calls[1]


def test_search_knowledge_collects_contexts(monkeypatch):
    replies = [
        json.dumps({'thought': '查文档', 'action': 'search_knowledge', 'input': {'query': 'NFC 认证'}}),
        json.dumps({'thought': '答', 'action': 'final', 'answer': 'NFC 认证先过 TTIA。'}),
    ]
    _patch_base(monkeypatch, replies)
    monkeypatch.setattr('services.ai.knowledge_base.get_knowledge_base', lambda user_id=1: _FakeKB())
    events = list(kb_agent.run_stream('NFC 认证流程是什么'))
    fin = [e for e in events if e['type'] == 'final'][0]
    titles = [c['title'] for c in fin['contexts']]
    assert titles == ['NFC 认证', 'Fidesmo SDK']     # 同名文档只留一份
    assert fin['steps'][0]['action'] == 'search_knowledge'


def test_duplicate_tool_call_not_reexecuted(monkeypatch):
    replies = [
        json.dumps({'thought': '1', 'action': 'list_projects', 'input': {}}),
        json.dumps({'thought': '2', 'action': 'list_projects', 'input': {}}),
        json.dumps({'thought': '完', 'action': 'final', 'answer': '只有 Arceau Lite 一个项目。'}),
    ]
    _patch_base(monkeypatch, replies)
    calls = {'n': 0}
    real_exec = kb_agent._execute

    def counting_exec(action, args, user_id, doc_filter=None):
        calls['n'] += 1
        return real_exec(action, args, user_id, doc_filter=doc_filter)

    monkeypatch.setattr(kb_agent, '_execute', counting_exec)
    events = list(kb_agent.run_stream('有哪些项目'))
    assert calls['n'] == 1
    assert [e for e in events if e['type'] == 'final'][0]['answer'].startswith('只有')


def test_unknown_tool_is_ignored(monkeypatch):
    replies = [
        json.dumps({'thought': '1', 'action': 'delete_everything', 'input': {}}),
        json.dumps({'thought': '完', 'action': 'final', 'answer': '这个操作我不能执行，系统只支持只读查询。'}),
    ]
    calls = _patch_base(monkeypatch, replies)
    events = list(kb_agent.run_stream('删库'))
    assert [e for e in events if e['type'] == 'final'][0]['answer'] == '这个操作我不能执行，系统只支持只读查询。'
    assert '未知工具' in calls[1]


def test_llm_error_text_yields_error(monkeypatch):
    _patch_base(monkeypatch, ['模型调用超限（429）。请等 30–60 秒再问'])
    events = list(kb_agent.run_stream('任意问题'))
    assert events and events[-1]['type'] == 'error'
    assert '429' in events[-1]['error']


def test_invalid_json_gets_one_repair_chance(monkeypatch):
    replies = [
        '不是 JSON',
        json.dumps({'thought': '修好了', 'action': 'final', 'answer': '修好了的回答'}),
    ]
    calls = _patch_base(monkeypatch, replies)
    events = list(kb_agent.run_stream('问题'))
    assert [e for e in events if e['type'] == 'final'][0]['answer'] == '修好了的回答'
    assert any('不是合法 JSON' in c for c in calls)


def test_force_finalize_when_steps_exhausted(monkeypatch):
    # 模型每轮都还在调工具，用完 max_steps 后强制收口
    replies = [json.dumps({'thought': '查', 'action': 'list_projects', 'input': {}}),
               json.dumps({'thought': '查', 'action': 'list_projects', 'input': {}}),
               '当前只有 Arceau Lite 一个项目，未解决 1 个 Bug，健康分 80。']
    _patch_base(monkeypatch, replies)
    events = list(kb_agent.run_stream('问题', max_steps=2))
    fin = [e for e in events if e['type'] == 'final'][0]
    assert fin['answer'].startswith('当前只有 Arceau Lite')
    assert len(fin['steps']) == 2


def test_query_cr_status_unknown_project_lists_keys(monkeypatch):
    monkeypatch.setattr(kb_agent, '_all_rows', lambda: list(_ROWS))
    obs, ctxs, _status = kb_agent._tool_query_cr_status({'project_key': 'EKNOPE'}, 1)
    assert isinstance(obs, dict) and '未找到项目' in obs['error']
    assert 'EKARCEAULT' in obs['error']


# ==================== 回答质量兜底（v13.3.8） ====================
@pytest.mark.parametrize('ans', ['', '  ', '足够', '足够。', 'OK', 'final', '好',
                                 '{"action":"final","answer":"x"}', '{"thought":"t"}',
                                 '短', '8.19'])
def test_looks_bad_answer_rejects(ans):
    assert kb_agent._looks_bad_answer(ans) is True


@pytest.mark.parametrize('ans', [
    'Arceau Lite 的 bringup 完成度为 100.0%。',
    'Santos 的 DOU 最新值为 8.19 天（固件 v1.101.17.11）。',
    'Arceau Lite 当前还有 1 个未解决 Bug，健康分 80。',
])
def test_looks_bad_answer_accepts(ans):
    assert kb_agent._looks_bad_answer(ans) is False


def test_garbage_final_is_recomposed(monkeypatch):
    """复现用户截图：模型调完 search_knowledge 后 final 回了「足够」。"""
    replies = [
        json.dumps({'thought': '查文档', 'action': 'search_knowledge', 'input': {'query': 'Arceau Lite 功能'}}),
        json.dumps({'thought': '', 'action': 'final', 'answer': '足够'}),
        'Arceau Lite 的功能列表包括：血氧监测、睡眠跟踪、NFC 支付、消息通知等。',
    ]
    calls = _patch_base(monkeypatch, replies)
    monkeypatch.setattr('services.ai.knowledge_base.get_knowledge_base', lambda user_id=1: _FakeKB())
    events = list(kb_agent.run_stream('Arceau Lite 的功能 list'))
    fin = [e for e in events if e['type'] == 'final'][0]
    assert fin['answer'].startswith('Arceau Lite 的功能列表包括')
    assert '足够' not in fin['answer']
    # 第三次是散文汇总调用，不是 JSON 协议那套
    assert '只输出回答正文' in calls[2]


def test_recompose_garbage_falls_back_to_raw_data(monkeypatch):
    replies = [
        json.dumps({'thought': '查文档', 'action': 'search_knowledge', 'input': {'query': 'Arceau Lite 功能'}}),
        json.dumps({'thought': '', 'action': 'final', 'answer': '足够'}),
        '足够',                      # 汇总又给垃圾 → 退回原始数据
    ]
    _patch_base(monkeypatch, replies)
    monkeypatch.setattr('services.ai.knowledge_base.get_knowledge_base', lambda user_id=1: _FakeKB())
    events = list(kb_agent.run_stream('Arceau Lite 的功能 list'))
    fin = [e for e in events if e['type'] == 'final'][0]
    assert '我查到了以下数据' in fin['answer']


# ==================== 单工具直达 + 答案缓存（v13.3.10） ====================
def test_single_tool_direct_answer_skips_final_llm(monkeypatch):
    replies = [json.dumps({'thought': '查稳定性', 'action': 'query_stability',
                           'input': {'project_key': 'EKSANTOS'}})]
    calls = _patch_base(monkeypatch, replies)
    long_ans = '**Santos 的稳定性问题**：历史累计命中 1075 条（死机/卡死 451、重启 659），未解决 22 条。'
    monkeypatch.setattr('services.stability.answer_for_project', lambda key: long_ans)
    events = list(kb_agent.run_stream('Santos 有哪些稳定性问题'))
    fin = [e for e in events if e['type'] == 'final'][0]
    assert fin['answer'] == long_ans
    assert fin.get('direct') is True
    assert len(calls) == 1                     # 只调了一次模型（规划），没有再调汇总


def test_direct_shortcut_skipped_when_question_has_multiple_intents(monkeypatch):
    # 「进度 + EBL」两个意图都有，不能只拿第一个工具的输出当答案
    replies = [
        json.dumps({'thought': '查进度', 'action': 'query_plan_progress',
                    'input': {'project_key': 'EKARCEAULT'}}),
        json.dumps({'thought': '汇总', 'action': 'final',
                    'answer': 'Arceau Lite 的 bringup 进度 100%，EBL 数据未同步。'}),
    ]
    calls = _patch_base(monkeypatch, replies)
    import services.plan_progress as pp
    monkeypatch.setattr(pp, 'answer_for',
                        lambda project_key=None, scope=None, user_id=1:
                        '**Arceau Lite 计划进度**：完成度 100%（12/12 节点已完成）。')
    events = list(kb_agent.run_stream('Arceau Lite 的 bringup 进度和 EBL 数据'))
    fin = [e for e in events if e['type'] == 'final'][0]
    assert fin.get('direct') is not True
    assert len(calls) == 2


def test_agent_cache_second_call_is_free(monkeypatch):
    replies = [
        json.dumps({'thought': '查', 'action': 'list_projects', 'input': {}}),
        json.dumps({'thought': '完', 'action': 'final',
                    'answer': '目前只有 Arceau Lite 一个项目，未解决 1 个 Bug。'}),
    ]
    calls = _patch_base(monkeypatch, replies)
    list(kb_agent.run_stream('有哪些项目'))
    n1 = len(calls)
    events2 = list(kb_agent.run_stream('有哪些项目'))
    assert len(calls) == n1                    # 第二次完全没调模型
    fin = [e for e in events2 if e['type'] == 'final'][0]
    assert fin.get('cached') is True
    assert 'Arceau Lite' in fin['answer']


def test_agent_cache_key_changes_with_data(monkeypatch):
    _patch_base(monkeypatch, ['x'])
    monkeypatch.setattr(kb_agent, '_all_rows', lambda: [
        {'key': 'EKSANTOS', 'project': 'Santos', 'total': 10, 'unresolved': 3, 'update_time': '12-17 12:00'}])
    s1 = kb_agent._data_stamp(1)
    monkeypatch.setattr(kb_agent, '_all_rows', lambda: [
        {'key': 'EKSANTOS', 'project': 'Santos', 'total': 10, 'unresolved': 2, 'update_time': '12-17 12:05'}])
    s2 = kb_agent._data_stamp(1)
    assert s1 != s2