# -*- coding: utf-8 -*-
"""v13.6.0：综述两段式（快照先出 + 续流综述）+ 综述缓存（stale-while-revalidate）+ 确认卡片持久化。"""
import json
import time

import pytest

from services import conversation as conv
from services import kb_synthesis as syn
from services import unified_agent as ua


_ROWS = [{'key': 'EKSANTOS', 'project': 'Santos', 'total': 10, 'unresolved': 3,
          'health_score': 70, 'rate': 70.0, 'update_time': '2026-12-27 10:00'}]


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv('DB_DIR', str(tmp_path))
    monkeypatch.setattr('services.kb_sources.cr_projects', lambda: [dict(r) for r in _ROWS])
    syn._cache.clear()
    yield
    syn._cache.clear()
    for uid in (1, 2, 7):
        conv.clear_user(uid)


# ==================== 综述两段式 ====================
def test_summary_two_stage_emits_snapshot_first_then_llm(monkeypatch):
    from routes import knowledge_base as rk
    calls = {'llm': 0}

    def _fake_stream(kb, q, row):
        calls['llm'] += 1
        yield {'type': 'token', 'token': '## 综述正文'}
        yield {'type': 'done', 'contexts': [], 'citations': [], 'insufficient': False,
               'cached': False, 'answer': '## 综述正文'}
    monkeypatch.setattr(syn, 'synthesize_stream', _fake_stream)

    hit = rk.deterministic_route('Santos 状态综述', user_id=7, doc_filter=[], kb=object())
    assert hit and hit['route'] == 'status_row' and hit['events'] is not None
    evs = list(hit['events'])
    assert evs[0]['type'] == 'status' and evs[0]['stage'] == 'live'
    # 第一段：快照 token 最先出来，不依赖模型
    assert evs[1]['type'] == 'token' and '未解决 3 个' in evs[1]['token']
    assert evs[1]['token'].endswith('\n\n---\n\n')
    # 第二段：模型综述接在后面
    assert evs[2] == {'type': 'token', 'token': '## 综述正文'}
    assert calls['llm'] == 1
    # 把事件按顺序拼起来就是最终回答：快照在前，综述在后
    full = ''.join(e.get('token') or '' for e in evs if e.get('type') == 'token')
    assert full.index('未解决 3 个') < full.index('## 综述正文')
    # done.answer 是客户端最终显示口径：必须也包含第一段快照，不能被模型正文覆盖掉
    done = [e for e in evs if e.get('type') == 'done'][0]
    assert done['answer'].index('未解决 3 个') < done['answer'].index('## 综述正文')


# ==================== 综述缓存 stale-while-revalidate ====================
def test_cache_get_stale_respects_max_age():
    syn._cache_put('Santos 状态综述', 'EKSANTOS', '2026-12-27T00:00', {'answer': '旧综述', 'contexts': []})
    assert syn._cache_get_stale('Santos 状态综述', 'EKSANTOS') is not None
    assert syn._cache_get_stale('Santos 状态综述', 'EKSANTOS', max_age=-1) is None
    assert syn._cache_get_stale('别的问题', 'EKSANTOS') is None


def _fake_live_and_facts(monkeypatch, asof='2026-12-28T10:00'):
    def _fake_live(row):
        return ('实时数据块', {'name': 'Santos', 'key': 'EKSANTOS', 'asof': asof, 'total': 10,
                              'unresolved': 3, 'blocker': 1, 'critical': 2, 'bc': 3, 'health': 70})
    monkeypatch.setattr(syn, 'build_live_block', _fake_live)


def test_stream_serves_stale_summary_and_refreshes_in_background(monkeypatch):
    _fake_live_and_facts(monkeypatch, asof='2026-12-28T10:00')
    # 上一次（数据时间更旧）的综述还在缓存里
    syn._cache_put('Santos 状态综述', 'EKSANTOS', '2026-12-27T10:00',
                   {'answer': '上次的综述正文', 'contexts': [], 'citations': []})
    refreshed = []
    monkeypatch.setattr(syn, '_refresh_stale_in_background',
                        lambda kb, q, row: (refreshed.append((q, row.get('key'))) or True))
    monkeypatch.setattr('services.ai.knowledge_base.build_suggestions', lambda q, c: [])

    evs = list(syn.synthesize_stream(object(), 'Santos 状态综述', dict(_ROWS[0])))
    tokens = [e for e in evs if e.get('type') == 'token']
    done = [e for e in evs if e.get('type') == 'done'][0]
    assert tokens and tokens[0]['token'] == '上次的综述正文'
    assert done.get('stale') is True and done.get('cached') is True
    assert refreshed == [('Santos 状态综述', 'EKSANTOS')]


def test_stale_entry_too_old_triggers_fresh_path(monkeypatch):
    _fake_live_and_facts(monkeypatch, asof='2026-12-28T10:00')
    syn._cache_put('Santos 状态综述', 'EKSANTOS', '2026-12-27T10:00',
                   {'answer': '很旧的综述', 'contexts': [], 'citations': []})
    syn._cache[('Santos 状态综述', 'EKSANTOS')]['ts'] = time.time() - syn._STALE_MAX_AGE - 10
    called = {'refresh': 0}
    monkeypatch.setattr(syn, '_refresh_stale_in_background',
                        lambda kb, q, row: (called.__setitem__('refresh', called['refresh'] + 1) or True))
    monkeypatch.setattr(syn, 'prepare', lambda *a, **k: None)          # 走失败回退，不真调模型
    evs = list(syn.synthesize_stream(object(), 'Santos 状态综述', dict(_ROWS[0])))
    text = ''.join(e.get('token') or '' for e in evs if e.get('type') == 'token')
    assert '很旧的综述' not in text
    assert called['refresh'] == 0


def test_refresh_same_key_only_once(monkeypatch):
    started = []
    monkeypatch.setattr(syn, 'synthesize', lambda kb, q, row: started.append(1))
    assert syn._refresh_stale_in_background(object(), 'Santos 状态综述', {'key': 'EKSANTOS'}) is True
    deadline = time.time() + 2
    while time.time() < deadline and not started:
        time.sleep(0.02)
    # 第一轮刷新结束后允许再次触发；同一时刻只允许一个线程（这里只验证能跑起来并结束）
    assert started


# ==================== 确认卡片持久化 ====================
_ARGS = {'to': 'am@example.com', 'subject': '测试', 'body': '正文', 'to_resolved': ['阿明（am@example.com）']}


def test_persisted_confirmation_survives_memory_loss_and_executes(monkeypatch):
    ua.request_confirmation('cid-p1', user_id=1, action='send_email', args=_ARGS,
                            label='发送邮件', details='收件人：am@example.com')
    ua._CONFIRM_STATE.clear()                       # 模拟服务重启：内存等待丢失，只剩落库记录
    assert ua.resolve_confirmation('cid-p1', True, user_id=1) is False
    executed = []
    monkeypatch.setattr(ua, '_run_agent_tool',
                        lambda name, args, ctx: (executed.append((name, args, ctx.data.get('user_id')))
                                                 or {'sent': True, 'message': '邮件已发送'}))
    res = ua.resolve_persisted_confirmation('cid-p1', True, user_id=1)
    assert res['ok'] is True and res['executed'] is True and res['result'] == '邮件已发送'
    assert executed == [('send_email', _ARGS, 1)]
    # 已处理 → 再点一次不重复执行
    assert ua.resolve_persisted_confirmation('cid-p1', True, user_id=1)['ok'] is False
    assert len(executed) == 1


def test_persisted_confirmation_cancel_does_not_execute(monkeypatch):
    ua.request_confirmation('cid-p2', user_id=1, action='send_email', args=_ARGS, label='发送邮件')
    ua._CONFIRM_STATE.clear()
    called = []
    monkeypatch.setattr(ua, '_run_agent_tool', lambda *a, **k: called.append(1))
    res = ua.resolve_persisted_confirmation('cid-p2', False, user_id=1)
    assert res['ok'] is True and res['executed'] is False
    assert called == []
    assert ua.resolve_persisted_confirmation('cid-p2', False, user_id=1)['ok'] is False


def test_persisted_confirmation_expired_is_rejected():
    ua.request_confirmation('cid-p3', user_id=1, action='create_note', args={'title': 'x'}, label='写笔记')
    rec = conv.load_state(1, 'confirm:cid-p3')
    rec['expires_at'] = time.time() - 5
    conv.save_state(1, 'confirm:cid-p3', rec)
    ua._CONFIRM_STATE.clear()
    res = ua.resolve_persisted_confirmation('cid-p3', True, user_id=1)
    assert res['ok'] is False and '超时' in res['reason']
    assert conv.load_state(1, 'confirm:cid-p3') is None


def test_persisted_confirmation_is_user_scoped():
    ua.request_confirmation('cid-p4', user_id=1, action='send_email', args=_ARGS, label='发送邮件')
    ua._CONFIRM_STATE.clear()
    assert ua.resolve_persisted_confirmation('cid-p4', True, user_id=2)['ok'] is False
    assert ua.resolve_persisted_confirmation('cid-p4', True, user_id=1)['ok'] is True


def test_drop_confirmation_removes_db_record():
    ua.request_confirmation('cid-p5', user_id=1, action='send_email', args=_ARGS, label='发送邮件')
    assert conv.load_state(1, 'confirm:cid-p5') is not None
    ua.drop_confirmation('cid-p5')
    assert conv.load_state(1, 'confirm:cid-p5') is None


def test_confirm_http_endpoint_handles_persisted_card(monkeypatch):
    from app import app as flask_app
    c = flask_app.test_client()
    with c.session_transaction() as s:
        s['user_id'] = 1
        s['user_name'] = 'smoke'
        s['_csrf_token'] = 'tok-test-v136'
    h = {'X-CSRF-Token': 'tok-test-v136'}
    ua.request_confirmation('cid-http-persist', user_id=1, action='create_note',
                            args={'title': 'T', 'content': 'C'}, label='写笔记')
    ua._CONFIRM_STATE.pop('cid-http-persist', None)       # 模拟重启
    monkeypatch.setattr(ua, '_run_agent_tool',
                        lambda name, args, ctx: {'created': True, 'message': '笔记已创建'})
    r = c.post('/knowledge-base/api/agent/confirm', headers=h,
               json={'confirm_id': 'cid-http-persist', 'approved': True})
    data = r.get_json()
    assert r.status_code == 200 and data['status'] == 'success'
    assert data['persisted'] is True and data['executed'] is True and data['result'] == '笔记已创建'
    r2 = c.post('/knowledge-base/api/agent/confirm', headers=h,
                json={'confirm_id': 'cid-http-persist', 'approved': True})
    assert r2.status_code == 404


# ==================== 取消写操作后不能说成「已发送」 ====================
def _patch_llm(monkeypatch, replies):
    def fake_llm(prompt, system=None, temperature=0.3, max_tokens=2000):
        fake_llm.calls += 1
        return replies[min(fake_llm.calls - 1, len(replies) - 1)]
    fake_llm.calls = 0
    monkeypatch.setattr('services.ai.knowledge_base.get_llm_response', fake_llm)
    monkeypatch.setattr('services.ai.knowledge_base.get_llm_stream', lambda *a, **k: iter([fake_llm(*a, **k)]))


def test_cancelled_email_never_claims_sent(monkeypatch):
    from services.agent_engine import tool_registry
    sent = []
    monkeypatch.setattr(tool_registry.get('send_email'), 'handler', lambda p, ctx: sent.append(p) or {'sent': True})
    # 模型在取消后仍「汇报」说已发送（真实出现过的错误）
    _patch_llm(monkeypatch, [
        json.dumps({'action': 'send_email', 'input': {'to': 'am@example.com', 'subject': 's', 'body': 'b'}}),
        json.dumps({'action': 'final', 'answer': '已通过本机 Outlook 发送，已自动抄送你本人。'}),
    ])
    gen = ua.run_stream('给阿明发邮件说明天开会', user_id=1)
    events = []
    for ev in gen:
        events.append(ev)
        if ev['type'] == 'confirm':
            assert ua.resolve_confirmation(ev['confirm_id'], False, user_id=1) is True
            break
    events += list(gen)
    fin = [e for e in events if e['type'] == 'final'][0]
    assert sent == []                                    # 取消 → 没发
    assert '已取消' in fin['answer'] and '已发送' not in fin['answer']
    assert 'Outlook' not in fin['answer']
    # 取消后模型那句「已发送」不能被流式吐给前端（先出字就收不回了）
    assert not any(e['type'] == 'token' for e in events)


def test_cancelled_email_with_bad_final_uses_cancel_message(monkeypatch):
    from services.agent_engine import tool_registry
    sent = []
    monkeypatch.setattr(tool_registry.get('send_email'), 'handler', lambda p, ctx: sent.append(p) or {'sent': True})
    _patch_llm(monkeypatch, [
        json.dumps({'action': 'send_email', 'input': {'to': 'am@example.com', 'subject': 's', 'body': 'b'}}),
        json.dumps({'action': 'final', 'answer': '信息足够'}),        # 异常 final → 触发重新汇总
    ])
    monkeypatch.setattr(ua.kb_agent, '_compose_answer',
                        lambda q, h, llm: '已通过本机 Outlook 发送，已自动抄送你本人。')
    gen = ua.run_stream('给阿明发邮件说周会改期', user_id=1)
    events = []
    for ev in gen:
        events.append(ev)
        if ev['type'] == 'confirm':
            assert ua.resolve_confirmation(ev['confirm_id'], False, user_id=1) is True
            break
    events += list(gen)
    fin = [e for e in events if e['type'] == 'final'][0]
    assert sent == []
    assert fin['answer'] == '已取消：发送邮件没有执行。'


def test_ask_stream_done_carries_final_answer(monkeypatch):
    """SSE 路由：done 事件带最终回答（前端/评测以 done.answer 覆盖流式草稿）。"""
    from app import app as flask_app
    import routes.knowledge_base as kb_routes

    monkeypatch.setattr(kb_routes, 'save_chat_history', lambda *a, **k: None)
    monkeypatch.setattr(kb_routes, 'build_suggestions', lambda q, c: [])

    def _fake_run_stream(question, user_id=1, doc_filter=None, history=None, **k):
        yield {'type': 'token', 'token': 'Arceau Lite 计划已发送给丰华。'}
        yield {'type': 'final', 'answer': '已取消：发送邮件没有执行。', 'contexts': [],
               'steps': [{'action': 'send_email', 'label': '发送邮件', 'ok': False, 'cancelled': True}]}
    monkeypatch.setattr(ua, 'run_stream', _fake_run_stream)

    c = flask_app.test_client()
    with c.session_transaction() as s:
        s['user_id'] = 1
        s['user_name'] = 'smoke'
        s['_csrf_token'] = 'tok-test-v136-sse'
    r = c.post('/knowledge-base/api/ask-stream', headers={'X-CSRF-Token': 'tok-test-v136-sse'},
               json={'question': '把 Arceau lite 的计划发给丰华', 'agent': True}, buffered=True)
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    events = [json.loads(line[6:]) for line in body.split('\n') if line.startswith('data: ')]
    done = [e for e in events if e.get('type') == 'done'][0]
    assert done['answer'] == '已取消：发送邮件没有执行。'
    assert done['steps'][0]['cancelled'] is True