# -*- coding: utf-8 -*-
"""v13.3.40：统一智能体流式回答 + 纯文档问答跳过智能体。

1) `_AnswerSniffer`：从流式 JSON 文本里增量解码 "answer" 字段（转义 / \\uXXXX / emoji 代理对 / 跨 chunk 切断 / 闭合引号后忽略）；
2) `needs_tool_agent`：数据类问题走智能体，普通文档 / 概念问答不走（英文关键词整词匹配，不误伤 describe/screen）；
3) `run_stream`：有工具结果后 final 边生成边 yield token；首轮被 nudge 否决的 final 不流式；
4) 路由：数据问题转发 token（不重复整段补发）；流式中途失败也不回退普通链路重答；纯文档问答直接落到知识库 RAG。
"""
import json
import sqlite3
from types import SimpleNamespace

import pytest

from services import kb_agent, unified_agent as ua
from services.agent_engine import tool_registry  # noqa: F401  (保持与其它智能体测试一致的导入顺序)

_ROWS = [{'key': 'EKSANTOS', 'project': 'Santos', 'total': 10, 'unresolved': 3, 'health_score': 70},
         {'key': 'EKARCEAULT', 'project': 'Arceau_lite', 'total': 5, 'unresolved': 1, 'health_score': 90}]


@pytest.fixture(autouse=True)
def _clear_caches():
    kb_agent.clear_cache()
    ua.clear_cache()
    yield
    kb_agent.clear_cache()
    ua.clear_cache()


def _patch_llm(monkeypatch, replies, chunk_size=0):
    calls = []

    def fake_llm(prompt, system=None, temperature=0.3, max_tokens=2000):
        calls.append(prompt)
        idx = min(len(calls) - 1, len(replies) - 1)
        return replies[idx]

    def fake_llm_stream(prompt, system=None, temperature=0.3, max_tokens=2000):
        text = fake_llm(prompt, system, temperature, max_tokens)
        if chunk_size and chunk_size > 0:
            for i in range(0, len(text), chunk_size):
                yield text[i:i + chunk_size]
        else:
            yield text

    monkeypatch.setattr('services.ai.knowledge_base.get_llm_response', fake_llm)
    monkeypatch.setattr('services.ai.knowledge_base.get_llm_stream', fake_llm_stream)
    monkeypatch.setattr(kb_agent, '_all_rows', lambda: list(_ROWS))
    return calls


# ==================== 1) _AnswerSniffer ====================
def test_sniffer_decodes_answer_with_escapes_across_chunks():
    answer = '第一行\n含 "引号" 和 \\反斜杠 与 emoji 😀，以及【要点】\t结束'
    raw = json.dumps({'thought': '整理', 'action': 'final', 'answer': answer}, ensure_ascii=True)
    # ensure_ascii=True：中文 / emoji 都是 \uXXXX，顺带测代理对解码
    sn = ua._AnswerSniffer()
    out = []
    for ch in raw:                         # 逐字符喂：所有转义都被 chunk 切断
        piece = sn.feed(ch)
        if piece:
            out.append(piece)
    assert ''.join(out) == answer
    assert sn.full_text() == answer


def test_sniffer_ignores_non_final_and_tail_after_closing_quote():
    raw = json.dumps({'thought': '查稳定性', 'action': 'query_stability',
                      'input': {'project_key': 'EKSANTOS'}}, ensure_ascii=False)
    sn = ua._AnswerSniffer()
    assert sn.feed(raw) == '' and sn.full_text() == ''
    # answer 结束后（模型多吐了尾巴）不再输出
    sn2 = ua._AnswerSniffer()
    raw2 = '{"action":"final","answer":"结论一","extra":"不应输出"}'
    got = sn2.feed(raw2[:20]) + sn2.feed(raw2[20:])
    assert got == '结论一'
    assert sn2.feed('再来一段') == ''


def test_sniffer_answer_key_inside_thought_string_is_not_picked():
    # thought 里的引号是转义的（\"answer\"），不是真正的字段
    raw = '{"thought":"用户想要 \\"answer\\": \\"x\\"","action":"query_stability","input":{}}'
    sn = ua._AnswerSniffer()
    assert sn.feed(raw) == ''


# ==================== 2) needs_tool_agent ====================
def test_needs_tool_agent_gating(monkeypatch):
    """v13.3.41：纯问答不进智能体循环（路由的确定性直达 / 综述 / RAG 更快更稳），
    只有路由完全没有对应能力的「计划库 / 我的计划」类问题才交给 agent。"""
    monkeypatch.setattr(kb_agent, '_intent_hint', lambda q: {'tools': ['query_stability'], 'key': 'EKSANTOS'})
    assert ua.needs_tool_agent('Arceau Lite 的 feature list') is False
    assert ua.needs_tool_agent('describe the screen design in the doc') is False
    assert ua.needs_tool_agent('Santos 有哪些稳定性问题') is False          # 路由确定性直达
    assert ua.needs_tool_agent('给我做个 Santos 项目的风险评估') is False    # 路由综述合成
    assert ua.needs_tool_agent('帮我按标签看看当前未解决的 CR 分布') is False
    assert ua.needs_tool_agent('我的计划库里有哪些计划') is True
    assert ua.needs_tool_agent('列出我的计划') is True


def test_system_prompt_is_slim_and_keeps_core_rules():
    p = ua._system_prompt()
    assert len(p) < 4600                                   # v13.3.40 时为 5474
    for t in ('query_stability', 'query_cr_trend', 'query_plan_progress', 'query_ebl',
              'search_by_label', 'search_knowledge', 'send_email', 'search_email_contacts',
              'create_plan', 'create_note', 'send_feishu_notification', 'create_cr', '"action"'):
        assert t in p, t
    assert '本机 Outlook' in p


def test_clarify_projects_skips_cross_project_questions(monkeypatch):
    import routes.knowledge_base as kb_routes
    monkeypatch.setattr('services.kb_sources.cr_projects', lambda: [
        {'key': 'EKSANTOS', 'project': 'Santos'}, {'key': 'EKANDES', 'project': 'Andes'}])
    assert kb_routes._clarify_projects('当前有哪些未解决的 CR')          # 普通问法仍反问项目
    assert kb_routes._clarify_projects('帮我按标签看看当前未解决的 CR 分布') is None
    assert kb_routes._clarify_projects('各项目未解决的 CR 对比') is None


# ==================== 3) run_stream 流式 token ====================
def test_run_stream_streams_final_answer_after_tool_call(monkeypatch):
    answer = '**Santos 稳定性**：\n- 未解决 22 条\n- 死机 451 / 重启 659'
    # 两个候选工具 → 不走「单工具直达」（那条路径不调模型写 final，也就没有流式流程）
    monkeypatch.setattr(kb_agent, '_intent_hint',
                        lambda q: {'tools': ['query_stability', 'search_knowledge'], 'key': 'EKSANTOS'})
    monkeypatch.setattr(kb_agent, '_execute', lambda action, args, user_id, doc_filter=None: (
        '未解决 22 条（死机 451、重启 659）' * 2, [], '查询稳定性问题'))
    replies = [json.dumps({'thought': '查稳定性', 'action': 'query_stability', 'input': {'project_key': 'EKSANTOS'}}),
               json.dumps({'thought': '整理', 'action': 'final', 'answer': answer}, ensure_ascii=False)]
    _patch_llm(monkeypatch, replies, chunk_size=9)
    events = list(ua.run_stream('Santos 有哪些稳定性问题', user_id=1))
    toks = [e['token'] for e in events if e['type'] == 'token']
    fin = [e for e in events if e['type'] == 'final'][0]
    assert len(toks) >= 3                       # 真的分多段吐出，而不是整段一次
    assert ''.join(toks) == answer
    assert fin['answer'] == answer
    assert all(not e.get('token', '').startswith('{"') for e in events if e['type'] == 'token')


def test_run_stream_first_round_final_is_not_streamed(monkeypatch):
    """首轮直接 final（会被 nudge 重答）不能先把内容流给用户。"""
    replies = [json.dumps({'action': 'final', 'answer': '很抱歉，我无法直接回答这个问题。'})]
    _patch_llm(monkeypatch, replies, chunk_size=5)
    events = list(ua.run_stream('Arceau Lite 的 feature list', user_id=1))
    assert not any(e['type'] == 'token' for e in events)
    assert events[-1]['type'] == 'error'


def test_run_stream_truncated_json_keeps_streamed_text(monkeypatch):
    """模型输出的 JSON 被截断（没收尾），但 answer 已边生成边发出 → 以已输出正文收口，不重试。"""
    answer = '**结论**：' + '数据要点' * 40
    monkeypatch.setattr(kb_agent, '_intent_hint',
                        lambda q: {'tools': ['query_stability', 'search_knowledge'], 'key': 'EKSANTOS'})
    monkeypatch.setattr(kb_agent, '_execute', lambda action, args, user_id, doc_filter=None: ('数据', [], '查询'))
    good_final = json.dumps({'thought': '整理', 'action': 'final', 'answer': answer}, ensure_ascii=False)
    truncated = good_final[:-5]                # 截断收尾，JSON 不再合法、answer 字符串也没闭合
    expected = truncated.split('"answer": "', 1)[1]
    replies = [json.dumps({'thought': '查', 'action': 'query_stability', 'input': {'project_key': 'EKSANTOS'}}),
               truncated]
    _patch_llm(monkeypatch, replies, chunk_size=11)
    events = list(ua.run_stream('Santos 有哪些稳定性问题', user_id=1))
    toks = ''.join(e['token'] for e in events if e['type'] == 'token')
    fin = [e for e in events if e['type'] == 'final'][0]
    assert fin['answer'] == expected and toks == expected


def test_action_readonly_final_not_streamed_before_forced_action(monkeypatch):
    """v13.4.0：任务请求里模型只查了只读数据、就 final 一句泄气话（「信息不足，无法直接发送邮件…」）
    → 不能先流给用户；这句话会被确定性补跑（查数据 → 确认 → 发送）的结果取代。"""
    monkeypatch.setattr(kb_agent, '_intent_hint',
                        lambda q: {'tools': ['query_stability', 'search_knowledge'], 'key': 'EKSANTOS'})
    monkeypatch.setattr(kb_agent, '_execute', lambda action, args, user_id, doc_filter=None: (
        '未解决 22 条（死机 451、重启 659）', [], '查询稳定性问题'))
    replies = [
        json.dumps({'thought': '查稳定性', 'action': 'query_stability', 'input': {'project_key': 'EKSANTOS'}}),
        json.dumps({'thought': '整理', 'action': 'final',
                    'answer': '信息不足，无法直接发送邮件。需要查询 Santos 的稳定性问题详情。'}, ensure_ascii=False),
    ]

    def fake_force(action_kinds, question, user_id, ctx, hint, doc_filter=None, fallback_obs=''):
        assert 'email' in action_kinds
        yield {'type': 'status', 'stage': 'read', 'text': '已取到数据，准备发送邮件…'}
        yield {'type': '_forced_final', 'answer': '已把 Santos 稳定性问题整理好，确认后发邮件。'}

    monkeypatch.setattr(ua, '_force_action', fake_force)
    _patch_llm(monkeypatch, replies, chunk_size=7)
    events = list(ua.run_stream('把 Santos 的稳定性问题发给丰华', user_id=1))
    assert not any(e['type'] == 'token' for e in events)
    fin = [e for e in events if e['type'] == 'final'][0]
    assert fin['answer'] == '已把 Santos 稳定性问题整理好，确认后发邮件。'
    assert fin.get('forced') is True


# ==================== 4) 路由：转发 token / 不回退重答 / 纯文档跳过智能体 ====================
def _client():
    from app import app as flask_app
    c = flask_app.test_client()
    with c.session_transaction() as s:
        s['user_id'] = 1
        s['user_name'] = 'smoke'
        s['_csrf_token'] = 'tok-test-stream'
    return c, {'X-CSRF-Token': 'tok-test-stream'}


def _parse_sse(body):
    return [json.loads(line[6:]) for line in body.split('\n') if line.startswith('data: ')]


def test_route_streams_unified_tokens_without_duplicate(monkeypatch):
    import routes.knowledge_base as kb_routes
    monkeypatch.setattr(kb_routes, 'save_chat_history', lambda *a, **k: None)
    monkeypatch.setattr(kb_routes, 'build_suggestions', lambda q, c: [])
    monkeypatch.setattr(kb_routes, '_fast_deterministic_answer', lambda q, uid, df: None)
    monkeypatch.setattr(kb_routes, 'get_knowledge_base', lambda uid: SimpleNamespace())
    monkeypatch.setattr(ua, 'needs_tool_agent', lambda q: True)   # 本用例只测路由的 token 透传
    monkeypatch.setattr(kb_agent, '_intent_hint', lambda q: {'tools': ['query_stability'], 'key': 'EKSANTOS'})

    def fake_run(*a, **k):
        yield {'type': 'status', 'stage': 'read', 'text': '查询数据…'}
        yield {'type': 'token', 'token': '第一段'}
        yield {'type': 'token', 'token': '第二段'}
        yield {'type': 'final', 'answer': '第一段第二段', 'contexts': [], 'steps': [{'action': 'query_stability'}]}

    monkeypatch.setattr(ua, 'run_stream', fake_run)
    c, h = _client()
    r = c.post('/knowledge-base/api/ask-stream', headers=h,
               json={'question': 'Santos 有哪些稳定性问题', 'agent': True}, buffered=True)
    events = _parse_sse(r.get_data(as_text=True))
    toks = [e['token'] for e in events if e.get('type') == 'token']
    assert toks == ['第一段', '第二段']          # 已流式输出，不再整段补发一遍
    done = [e for e in events if e.get('type') == 'done'][0]
    assert [s['action'] for s in done['steps']] == ['query_stability']


def test_route_does_not_fall_back_after_streaming_failed(monkeypatch):
    import routes.knowledge_base as kb_routes
    monkeypatch.setattr(kb_routes, 'save_chat_history', lambda *a, **k: None)
    monkeypatch.setattr(kb_routes, 'build_suggestions', lambda q, c: [])
    monkeypatch.setattr(kb_routes, '_fast_deterministic_answer', lambda q, uid, df: None)
    monkeypatch.setattr(kb_agent, '_intent_hint', lambda q: {'tools': ['query_stability'], 'key': 'EKSANTOS'})
    monkeypatch.setattr(ua, 'needs_tool_agent', lambda q: True)   # 本用例只测流式失败后不回退重答

    def fake_run(*a, **k):
        yield {'type': 'token', 'token': '半段回答'}
        yield {'type': 'error', 'error': '模型连接中断'}

    monkeypatch.setattr(ua, 'run_stream', fake_run)
    monkeypatch.setattr(kb_routes, 'get_knowledge_base', lambda uid: SimpleNamespace(
        ask_stream=lambda *a, **k: (_ for _ in ()).throw(
            AssertionError('已经流式输出过，不应回退普通链路重答'))))
    c, h = _client()
    r = c.post('/knowledge-base/api/ask-stream', headers=h,
               json={'question': 'Santos 有哪些稳定性问题', 'agent': True}, buffered=True)
    events = _parse_sse(r.get_data(as_text=True))
    toks = ''.join(e['token'] for e in events if e.get('type') == 'token')
    assert toks == '半段回答'
    assert events[-1]['type'] == 'done'


def test_route_skips_unified_agent_for_plain_doc_question(monkeypatch):
    import routes.knowledge_base as kb_routes
    monkeypatch.setattr(kb_routes, 'save_chat_history', lambda *a, **k: None)
    monkeypatch.setattr(kb_routes, 'build_suggestions', lambda q, c: [])
    monkeypatch.setattr(kb_routes, '_fast_deterministic_answer', lambda q, uid, df: None)
    monkeypatch.setattr(kb_routes, '_wants_all_projects', lambda q: False)
    monkeypatch.setattr(kb_routes, '_compare_rows', lambda q: [])
    monkeypatch.setattr(kb_routes, '_ebl_answer', lambda q: None)
    monkeypatch.setattr(kb_routes, '_plan_progress_answer', lambda q, uid: None)
    monkeypatch.setattr(kb_routes, '_cr_trend_answer', lambda q: None)
    monkeypatch.setattr(kb_routes, '_stability_answer', lambda q: None)
    monkeypatch.setattr(kb_routes, '_status_row', lambda q: None)
    monkeypatch.setattr(kb_routes, '_clarify_projects', lambda q: None)
    monkeypatch.setattr(kb_routes, 'detect_intent', lambda q: ('question', ''))
    monkeypatch.setattr(kb_routes, '_get_chat_history_from_db', lambda *a, **k: [])
    monkeypatch.setattr(kb_routes.kb_synthesis, 'metric_block', lambda q: '')
    monkeypatch.setattr(kb_routes.kb_synthesis, 'ebl_block', lambda q: '')

    def _fake_db():
        conn = sqlite3.connect(':memory:')
        conn.execute('CREATE TABLE user_facts (id INTEGER PRIMARY KEY, user_id INTEGER, fact TEXT)')
        return conn

    monkeypatch.setattr(kb_routes, '_get_db', _fake_db)
    monkeypatch.setattr(kb_agent, '_intent_hint', lambda q: {'tools': [], 'key': ''})
    monkeypatch.setattr(ua, 'run_stream', lambda *a, **k: (_ for _ in ()).throw(
        AssertionError('纯文档问答不应进入统一智能体循环')))

    def fake_ask_stream(*a, **k):
        yield {'type': 'token', 'token': 'RAG 流式回答'}
        yield {'type': 'done', 'contexts': [], 'suggestions': []}

    monkeypatch.setattr(kb_routes, 'get_knowledge_base', lambda uid: SimpleNamespace(ask_stream=fake_ask_stream))
    c, h = _client()
    r = c.post('/knowledge-base/api/ask-stream', headers=h,
               json={'question': 'Arceau Lite 的 feature list', 'agent': True}, buffered=True)
    events = _parse_sse(r.get_data(as_text=True))
    toks = ''.join(e['token'] for e in events if e.get('type') == 'token')
    assert toks == 'RAG 流式回答'
    assert events[-1]['type'] == 'done'
    assert not any(e.get('type') == 'status' for e in events)   # 没有智能体的「思考/查数据」状态