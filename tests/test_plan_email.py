# -*- coding: utf-8 -*-
"""v13.3.42：把「生成计划」计划库里的项目计划整理成邮件发给通讯录里的人。

「发个邮件告诉丰华，Arceau lite 的新的项目计划，整理发给丰华」：
1) 收件人从通讯录按姓名/拼音匹配（丰华 → 杨丰华 yangfh@motorola.com）；
2) 正文从计划库取该项目最近更新的计划（不是 CR 快照、不是知识库片段）；
3) 整理成「概要 + 关键里程碑表 + 全部节点表」的 Markdown，弹确认后走本机 Outlook 发出；
4) get_plan 工具独立可用：按项目名 / 计划名关键词 / plan_id 取计划，同项目多份取最新。
"""
import json

import pytest

from services import kb_agent, unified_agent as ua
from services.agent_engine import tool_registry

_PLANS = [
    {'id': 'pl_new', 'projectName': 'Feature Dev Plan（ARL CP0-CP2）', 'projectType': 'IOT-watch',
     'startDate': '2026-12-03', 'updatedAt': 1797912912.0,
     'meta': {'projectKey': 'EKARCEAULT',
              'note': 'ARL 特性开发计划，四轨：Protocol Define / Companion App / Device / Integration Ready'},
     'nodes': [
         {'index': 1, 'name': 'CP0 节点', 'category': 'CP0', 'date': '2026-12-07', 'isMilestone': True,
          'owner': '', 'status': 'done', 'note': '4/9 个特性已集成签收'},
         {'index': 2, 'name': 'Protocol Define', 'category': 'Protocol Define', 'date': '2026-12-10',
          'isMilestone': False, 'owner': '张三', 'status': 'in-progress', 'note': '协议定义'},
         {'index': 3, 'name': 'CP1 节点', 'category': 'CP1', 'date': '2026-12-19', 'isMilestone': True,
          'owner': '', 'status': 'in-progress', 'note': ''},
     ]},
    {'id': 'pl_old', 'projectName': 'Bring up 计划（器件级）', 'projectType': 'IOT-watch',
     'startDate': '2026-11-17', 'updatedAt': 1796668948.0, 'meta': {'projectKey': 'EKARCEAULT'},
     'nodes': [{'index': 1, 'name': 'Bring up 开始', 'category': 'Bring up', 'date': '2026-11-17',
                'isMilestone': True, 'status': 'done'}]},
    {'id': 'pl_santos', 'projectName': 'Santos MR0 plan', 'projectType': '', 'startDate': '2026-12-02',
     'updatedAt': 1797576980.0, 'meta': {'projectKey': 'EKSANTOS'},
     'nodes': [{'index': 1, 'name': 'MR0 start', 'date': '2026-10-26', 'isMilestone': True, 'status': 'done'}]},
]

_ROWS = [{'key': 'EKSANTOS', 'project': 'Santos', 'total': 10, 'unresolved': 3},
         {'key': 'EKARCEAULT', 'project': 'Arceau_lite', 'total': 5, 'unresolved': 1}]


@pytest.fixture(autouse=True)
def _clear_caches():
    kb_agent.clear_cache()
    ua.clear_cache()
    yield
    kb_agent.clear_cache()
    ua.clear_cache()


def _patch_llm(monkeypatch, replies):
    calls = []

    def fake_llm(prompt, system=None, temperature=0.3, max_tokens=2000):
        calls.append(prompt)
        idx = min(len(calls) - 1, len(replies) - 1)
        return replies[idx]

    def fake_stream(prompt, system=None, temperature=0.3, max_tokens=2000):
        yield fake_llm(prompt, system, temperature, max_tokens)

    monkeypatch.setattr('services.ai.knowledge_base.get_llm_response', fake_llm)
    monkeypatch.setattr('services.ai.knowledge_base.get_llm_stream', fake_stream)
    monkeypatch.setattr(kb_agent, '_all_rows', lambda: list(_ROWS))
    return calls


@pytest.mark.parametrize('q,expected', [
    ('发个邮件告诉丰华，Arceau lite 的新的项目计划，整理发给丰华', True),
    ('把 Arceau lite 的新项目计划发给丰华', True),
    ('把 ARL 的 bring up 计划发飞书', True),
    ('把 Santos 的稳定性问题发我邮箱', False),          # 稳定性数据 → 走数据工具
    ('把 Santos 近 20 天 CR 趋势发我邮箱 a@b.com', False),
    ('把 Santos 的计划进度发我邮箱', False),            # 进度数据 → 走数据工具
    ('把 Santos 的周报发给丰华', False),                 # 日报/周报 → 走定时任务同口径报告
])
def test_wants_plan_email(q, expected):
    assert ua._wants_plan_email(q) is expected


def test_plan_send_without_word_email_is_email_action():
    # 口语省略「邮件」二字：「把 Arceau lite 的新项目计划发给丰华」也要识别成发邮件任务
    assert ua.detect_action_intent('把 Arceau lite 的新项目计划发给丰华') == ['email']
    assert ua.detect_action_intent('发个邮件告诉丰华，Arceau lite 的新的项目计划，整理发给丰华') == ['email']


def test_get_plan_tool_picks_newest_plan_of_project(monkeypatch):
    from routes import plans as plans_route
    monkeypatch.setattr(plans_route, 'list_plans', lambda uid, limit=100: list(_PLANS))
    monkeypatch.setattr(plans_route, 'get_plan',
                        lambda uid, pid: next((p for p in _PLANS if p['id'] == pid), None))
    monkeypatch.setattr(kb_agent, '_intent_hint',
                        lambda q: {'tools': [], 'key': 'EKARCEAULT' if 'arceau' in q.lower() else ''})
    handler = tool_registry.get('get_plan').handler
    ctx = type('Ctx', (), {'data': {'user_id': 1}})()

    r = handler({'keyword': 'Arceau Lite'}, ctx)
    assert r['plan_id'] == 'pl_new' and r['node_count'] == 3 and len(r['milestones']) == 2
    assert r['project_key'] == 'EKARCEAULT' and r['nodes'][1]['owner'] == '张三'

    r2 = handler({'keyword': 'Arceau Lite Bring up'}, ctx)      # 点名计划名 → 挑对应的旧计划
    assert r2['plan_id'] == 'pl_old'

    r3 = handler({'plan_id': 'pl_santos'}, ctx)
    assert r3['name'] == 'Santos MR0 plan' and r3['nodes'][0]['name'] == 'MR0 start'

    r4 = handler({'keyword': 'Nokia'}, ctx)
    assert 'error' in r4 and r4.get('available')


def test_force_email_sends_plan_from_plan_library(monkeypatch, tmp_path):
    from routes import plans as plans_route
    monkeypatch.setattr(plans_route, 'list_plans', lambda uid, limit=100: list(_PLANS))
    contacts_file = tmp_path / 'contacts.json'
    contacts_file.write_text(json.dumps({
        'version': 1,
        'contacts': [{'id': 'ct1', 'name': '杨丰华', 'email': 'yangfh@motorola.com',
                      'aliases': ['fenghua'], 'is_self': False}],
    }, ensure_ascii=False), encoding='utf-8')
    monkeypatch.setenv('PT_EMAIL_CONTACTS_FILE', str(contacts_file))
    from services import email_contacts as _ec
    monkeypatch.setattr(_ec, 'self_email_hint', lambda: '')

    monkeypatch.setattr(kb_agent, '_intent_hint', lambda q: {'tools': [], 'key': 'EKARCEAULT'})
    sent = {}

    def fake_send(params, ctx):
        sent['params'] = params
        return {'sent': True, 'to': params['to'], 'subject': params['subject'],
                'channel': 'outlook', 'message': '已通过本机 Outlook 发送'}

    monkeypatch.setattr(tool_registry.get('send_email'), 'handler', fake_send)
    replies = [json.dumps({'action': 'final', 'answer': '好的，我来把计划整理发过去。'}),
               json.dumps({'action': 'final', 'answer': '好的，我来把计划整理发过去。'})]
    _patch_llm(monkeypatch, replies)

    q = '发个邮件告诉丰华，Arceau lite 的新的项目计划，然后这个计划从生成计划中取，整理发给丰华'
    gen = ua.run_stream(q, user_id=1)
    events, confirm_ev = [], None
    for ev in gen:
        events.append(ev)
        if ev['type'] == 'confirm':
            confirm_ev = ev
            assert 'params' not in sent
            assert 'yangfh@motorola.com' in ev['details']
            assert 'Feature Dev Plan' in ev['details'] and 'CP0 节点' in ev['details']
            assert ua.resolve_confirmation(ev['confirm_id'], True, user_id=1) is True
            break
    events += list(gen)

    assert confirm_ev is not None and confirm_ev['tool'] == 'send_email'
    p = sent['params']
    assert p['to'] == 'yangfh@motorola.com'
    assert '项目计划' in p['subject'] and 'Feature Dev Plan' in p['subject']
    body = p['body']
    assert '## 关键里程碑' in body and '## 全部节点' in body
    assert 'CP0 节点' in body and 'Protocol Define' in body and '张三' in body
    assert '已完成' in body and '进行中' in body
    assert 'pl_new' in body and '计划库' in body
    fin = [e for e in events if e['type'] == 'final'][0]
    assert fin.get('forced') is True and '已把' in fin['answer'] and 'Outlook' in fin['answer']
    assert '杨丰华' in fin['answer'] and 'Feature Dev Plan' in fin['answer']
    assert [s['action'] for s in fin['steps']] == ['get_plan', 'send_email']


def test_force_email_plan_missing_gives_clear_message(monkeypatch, tmp_path):
    from routes import plans as plans_route
    monkeypatch.setattr(plans_route, 'list_plans', lambda uid, limit=100: [
        p for p in _PLANS if p['id'] == 'pl_santos'])          # 只有 Santos 的计划
    contacts_file = tmp_path / 'contacts.json'
    contacts_file.write_text(json.dumps({
        'version': 1,
        'contacts': [{'id': 'ct1', 'name': '杨丰华', 'email': 'yangfh@motorola.com',
                      'aliases': ['fenghua'], 'is_self': False}],
    }, ensure_ascii=False), encoding='utf-8')
    monkeypatch.setenv('PT_EMAIL_CONTACTS_FILE', str(contacts_file))
    from services import email_contacts as _ec
    monkeypatch.setattr(_ec, 'self_email_hint', lambda: '')
    monkeypatch.setattr(kb_agent, '_intent_hint', lambda q: {'tools': [], 'key': 'EKARCEAULT'})
    called = {'n': 0}
    monkeypatch.setattr(tool_registry.get('send_email'), 'handler',
                        lambda p, c: called.__setitem__('n', called['n'] + 1))
    _patch_llm(monkeypatch, [json.dumps({'action': 'final', 'answer': '好的，我来发。'})])
    events = list(ua.run_stream('把 Arceau lite 的新项目计划发给丰华', user_id=1))
    fin = [e for e in events if e['type'] == 'final'][0]
    assert called['n'] == 0 and not any(e['type'] == 'confirm' for e in events)
    assert '计划库' in fin['answer'] and '没有发送' in fin['answer']