# -*- coding: utf-8 -*-
"""v13.5.0：会话状态持久化（conversation_state）与确定性路由表 / 综述降级。

覆盖：
- 待澄清追问落库：清掉内存热缓存（模拟服务重启）后仍能把短答合并回原问题；
- 过期（TTL）/清空对话会清库；
- 路由表优先级：全项目汇总优先；单项目「状态怎么样」先给 0.1s 快照并提示「状态综述」；
  明确说「综述」才走流式综述；
- 某个路由 handler 抛异常时按表继续往下试，不炸整条链路。
"""
import time

import pytest

from services import conversation as conv
from services import unified_agent as ua


_ROWS = [{'key': 'EKSANTOS', 'project': 'Santos', 'total': 10, 'unresolved': 3,
          'health_score': 70, 'rate': 70.0, 'update_time': '2026-12-27 10:00'},
         {'key': 'EKARCEAULT', 'project': 'Arceau_lite', 'total': 5, 'unresolved': 1,
          'health_score': 90, 'rate': 80.0, 'update_time': '2026-12-27 10:00'}]

_UIDS = (1, 7, 11, 12, 9125)


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    """会话状态写到临时库，不碰真实 data/users.db。"""
    monkeypatch.setenv('DB_DIR', str(tmp_path))
    monkeypatch.setattr('services.kb_sources.cr_projects', lambda: [dict(r) for r in _ROWS])
    for uid in _UIDS:
        conv.clear_user(uid)
    yield
    for uid in _UIDS:
        conv.clear_user(uid)


# ==================== 会话层：落库 / 重启恢复 ====================
def test_clarify_state_survives_memory_loss():
    conv.note_clarify(7, '看一下sos的状态。', '你问的是哪个项目？当前有实时数据的项目：Atlas、Santos、Pasha…')
    conv.CLARIFY_CACHE.clear()                      # 模拟服务重启：内存热缓存丢了
    assert conv.merge_clarify(7, 'Santos') == '看一下sos的状态。 Santos'
    # 合并后状态被清掉，下一句短答不会再被合并
    conv.CLARIFY_CACHE.clear()
    assert conv.merge_clarify(7, 'Pasha') is None


def test_expired_clarify_state_from_db_is_dropped():
    conv._save(9125, 'clarify', {'question': '看一下sos的状态。', 'answer': '哪个项目？',
                                'ts': time.time() - conv.CLARIFY_TTL - 5})
    conv.CLARIFY_CACHE.pop('9125', None)
    assert conv.merge_clarify(9125, 'Santos') is None
    assert conv._load(9125, 'clarify') is None


def test_clear_user_wipes_memory_and_db():
    conv.note_clarify(9125, '给丰华发计划', '要发给谁？')
    conv.clear_user(9125)
    assert '9125' not in conv.CLARIFY_CACHE
    assert conv._load(9125, 'clarify') is None


def test_resolve_followup_after_restart():
    conv.note_clarify(9125, '看一下sos的状态。', '你问的是哪个项目？')
    conv.CLARIFY_CACHE.clear()
    assert conv.resolve_followup(9125, 'Santos', []) == '看一下sos的状态。 Santos'


def test_unified_agent_aliases_share_same_state():
    conv.note_clarify(12, '看一下sos的状态。', '你问的是哪个项目？')
    assert ua._CLARIFY_STATE is conv.CLARIFY_CACHE
    assert ua.merge_pending_clarify(12, 'Pasha') == '看一下sos的状态。 Pasha'


# ==================== 路由表 / 综述降级 ====================
def _route(question, kb=None, doc_filter=None):
    from routes import knowledge_base as rk
    return rk.deterministic_route(question, user_id=7, doc_filter=doc_filter, kb=kb)


def test_wants_summary_vs_is_summary():
    from services import kb_synthesis as syn
    assert syn.is_summary_question('Santos 状态怎么样')
    assert not syn.wants_summary('Santos 状态怎么样')
    assert syn.wants_summary('Santos 状态综述')
    assert syn.wants_summary('Santos 最近进展详细总结一下')
    assert not syn.wants_summary('Santos 未解决多少')


def test_status_question_returns_fast_snapshot_with_summary_hint(monkeypatch):
    from services import kb_synthesis as syn
    called = {'n': 0}

    def _boom(*a, **k):
        called['n'] += 1
        raise AssertionError('宽泛问法不应该走 LLM 综述')
    monkeypatch.setattr(syn, 'synthesize_stream', _boom)

    hit = _route('Santos 状态怎么样', kb=object())
    assert hit and hit['route'] == 'status_row'
    assert hit['events'] is None
    assert 'Santos' in hit['answer'] and '未解决' in hit['answer']
    assert '状态综述' in hit['answer']
    assert called['n'] == 0


def test_explicit_summary_streams_when_kb_given(monkeypatch):
    from services import kb_synthesis as syn
    monkeypatch.setattr(syn, 'synthesize_stream',
                        lambda kb, q, row: iter([{'type': 'token', 'token': '综述'},
                                                 {'type': 'done'}]))
    hit = _route('Santos 状态综述', kb=object())
    assert hit and hit['route'] == 'status_row' and hit['events'] is not None
    evs = list(hit['events'])
    # v13.6.0 两段式：先 status(live) + 实时快照 token，再续流模型综述
    assert evs[0]['type'] == 'status' and evs[0]['stage'] == 'live'
    assert evs[1]['type'] == 'token' and '未解决' in evs[1]['token']
    assert evs[2] == {'type': 'token', 'token': '综述'}


def test_explicit_summary_without_kb_skips_fast_path():
    """快速路径（kb=None）不做综述，返回 None 让主链路走同一张表。"""
    assert _route('Santos 状态综述', kb=None) is None


def test_all_projects_has_top_priority():
    hit = _route('看看所有项目的状态')
    assert hit and hit['route'] == 'all_projects' and hit['answer']


def test_doc_filter_blocks_deterministic_routes():
    assert _route('Santos 状态怎么样', doc_filter=['doc-1']) is None
    assert _route('Santos 状态综述', kb=object(), doc_filter=['doc-1']) is None


def test_handler_exception_falls_through(monkeypatch):
    from routes import knowledge_base as rk

    def _boom(*a, **k):
        raise RuntimeError('simulated')
    monkeypatch.setattr(rk, '_ebl_answer', _boom)
    # EBL 路由炸了也应继续往后面的路由走，不能把整个 deterministic_route 抛出去
    hit = _route('EBL 离基线还有多少')
    assert hit is None or hit['route'] != 'ebl'