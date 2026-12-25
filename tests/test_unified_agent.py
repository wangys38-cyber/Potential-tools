# -*- coding: utf-8 -*-
"""统一智能体（v13.3.18）：AI Agent 行动工具 + 知识库只读工具合到一个 JSON 协议循环。

不连真实模型、不发真实邮件：
1) 行动意图识别（发邮件 / 生成计划 / 写笔记 / 发飞书 / 建 CR vs 纯查询）；
2) 确认卡片文案（邮件正文截断、飞书 webhook 脱敏）；
3) 参数补全（项目 key 取上下文、send_email 正文缺省用最近一次查询 / 报告结果）；
4) 完整流转：查数据 → send_email（弹确认 → 同意才执行 → 汇报结果）；
5) 取消确认：不执行工具、步骤标记已取消、模型如实告知；
6) 任务请求模型只回文字不调工具 → 被提醒后重试；
7) 生成计划（无需确认的行动工具）真的调 create_plan 并以 final 汇报；
8) 纯问答仍走只读工具 + 单工具直达 + 答案缓存，且不污染缓存。
"""
import json

import pytest

from services import kb_agent, unified_agent as ua
from services.agent_engine import tool_registry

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
    """把统一智能体的 LLM 调用换成脚本回复（同时接管非流式与流式两个入口）。

    chunk_size > 0 时流式入口把回复切成小片吐出，用来测 v13.3.40 的流式 answer 解码。
    """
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


# ==================== 行动意图识别 ====================
@pytest.mark.parametrize('q,expected', [
    ('把 Santos 未解决的 Blocker 发到我邮箱', ['email']),
    ('生成一份 Santos 周报发到我的邮箱 a@b.com', ['email']),
    ('把这段排期做成计划：需求评审 2 周 @张三；开发 4 周', ['plan']),
    ('帮我在牛马笔记里记一下：明天开评审会', ['note']),
    ('给 Santos 建一个 CR：NFC 认证失败', ['cr']),
    ('把 Santos 的项目状态推送到飞书群', ['feishu']),
    ('把 Santos 的未解决列表发飞书', ['feishu']),
])
def test_detect_action_intent_positive(q, expected):
    assert ua.detect_action_intent(q) == expected


@pytest.mark.parametrize('q', [
    'Santos 当前有哪些 Blocker 问题？',
    'Santos 的续航 EBL 数据怎么样？',
    '所有项目的状态汇总',
    'Santos 的计划进度怎么样',
    '我有哪些计划？',
    '查询 Santos 近 20 天 CR 趋势',
    'Arceau Lite 的 feature list',
    '定时任务里有哪些日报？',
    'Santos 的日报是什么内容',
    '',
])
def test_detect_action_intent_negative(q):
    assert ua.detect_action_intent(q) == []
    assert ua.has_action_intent(q) is False


# ---------- v13.3.46：口语化「发给某人 / 给某人发 / 发一份给某人」默认发邮件 ----------
@pytest.mark.parametrize('q', [
    '发给丰华',
    '发给 Fenghua Yang',
    '把 Santos 的稳定性报告发给丰华',
    '给丰华发 Arceau Lite 的状态',
    '给丰华发一下',
    '把计划发一份给丰华',
    '把 Santos 的稳定性报告发一份给丰华',
    '转给王永硕',
    '抄送给丰华',
    '抄送丰华',
    '把 Santos 的 Blocker 发给我',
    '发给我的邮箱',
])
def test_send_to_someone_defaults_to_email(q):
    assert 'email' in ua.detect_action_intent(q)
    assert ua.has_action_intent(q) is True


@pytest.mark.parametrize('q', [
    '把 Santos 的日报发到飞书',            # 明确说飞书 → 飞书通知，不是邮件
    '把 Santos 的项目状态推送到飞书群',
    '把 Santos 的未解决列表发飞书',
    'Santos 开发到哪一步了',               # 「开发到」不是「发到」
    'Santos 开发到 CP1 的进度怎么样',
    '研发到 MR 阶段需要多久',
    '抄送谁比较合适？',
])
def test_send_to_someone_guard_negatives(q):
    assert 'email' not in ua.detect_action_intent(q)


def test_looks_like_send_to_someone_helper():
    assert ua.looks_like_send_to_someone('发给丰华') is True
    assert ua.looks_like_send_to_someone('给丰华发一份') is True
    assert ua.looks_like_send_to_someone('把周报发到飞书') is False
    assert ua.looks_like_send_to_someone('开发到 CP1 了') is False


# ---------- v13.4.0：口述正文（「发给丰华：明天评审改到 15:00」）直接当邮件正文 ----------
@pytest.mark.parametrize('q,expected', [
    ('发给丰华：明天评审改到 15:00', '明天评审改到 15:00'),
    ('给丰华发一下：本周五我不在，有事找王永硕', '本周五我不在，有事找王永硕'),
    ('发给丰华，内容：请把 ARL CP1 的物料清单发我', '请把 ARL CP1 的物料清单发我'),
    ('告诉丰华，明天下午开会', '明天下午开会'),
    ('通知丰华一下，评审改到周四', '评审改到周四'),
])
def test_explicit_message_body_extracted(q, expected):
    assert ua._explicit_message_body(q) == expected


@pytest.mark.parametrize('q', [
    '把 Santos 的稳定性问题发给丰华',                 # 要发的是数据
    '把 Arceau Lite 的新项目计划发给丰华',            # 要发的是计划库里的计划
    '发给丰华，主题：Arceau 计划',                    # 主题不是正文
    '发给丰华 15:00 开会',                            # 时间里的冒号不算正文分隔
    '发给丰华',
    '',
])
def test_explicit_message_body_not_triggered(q):
    assert ua._explicit_message_body(q) == ''


def test_forced_email_uses_dictated_body_not_data(monkeypatch):
    """任务请求：模型没调行动工具 → 确定性补跑时，口述正文直接作为邮件正文（不走查数据 / 计划库）。"""
    from services import email_contacts as ec
    monkeypatch.setattr(ec, 'recipient_from_text', lambda text, **kw: {
        'status': 'ok', 'token': '丰华', 'emails': ['fh@example.com'], 'names': ['丰华']})
    monkeypatch.setattr(ec, 'self_email_hint', lambda: 'me@example.com')
    sent = {}
    monkeypatch.setattr(ua, '_run_agent_tool', lambda name, args, ctx: sent.update(args) or {'sent': True, 'cc': 'me@example.com'})

    def fake_wait(action, args, user_id, label):        # 模拟用户点了确认
        sent['confirmed'] = args
        return True
        yield  # pragma: no cover

    monkeypatch.setattr(ua, '_await_confirm', lambda *a, **k: fake_wait(*a, **k))
    ctx = ua._new_ctx('发给丰华：明天评审改到 15:00', 1, {})
    events = list(ua._force_action(['email'], '发给丰华：明天评审改到 15:00', 1, ctx, {}, None, 'CR 状态摘要（不应被使用）'))
    fin = [e for e in events if e.get('type') == '_forced_final'][0]
    assert sent.get('body') == '明天评审改到 15:00'
    assert sent.get('to') == 'fh@example.com'
    assert '明天评审改到 15:00' in (sent.get('subject') or '')
    assert 'CR 状态摘要' not in fin.get('answer', '')
    assert any(e.get('type') == 'confirm' for e in events) or sent.get('confirmed')


# ==================== 发送日报 / 周报：与定时任务同口径 ====================
@pytest.mark.parametrize('q,kind', [
    ('发送日报', 'daily_report'),
    ('发送 Santos 日报', 'daily_report'),
    ('发一份 Santos 的每日日报给我', 'daily_report'),
    ('把 Santos 的日报发我邮箱', 'daily_report'),
    ('把 Santos 的日报发我邮箱 a@b.com', 'daily_report'),
    ('把 Santos 的周报发我邮箱', 'weekly_report'),
    ('发送周报', 'weekly_report'),
])
def test_detect_report_request_positive(q, kind):
    assert ua.detect_report_request(q) == kind
    assert 'email' in ua.detect_action_intent(q)


@pytest.mark.parametrize('q', [
    'Santos 当前有哪些 Blocker 问题？',
    '定时任务里有哪些日报？',
    '发送日报的定时任务怎么配置',
    '把 Santos 的日报发到飞书',
    '把 Santos 未解决的 Blocker 发到我邮箱 a@b.com',
    '',
])
def test_detect_report_request_negative(q):
    assert ua.detect_report_request(q) is None


def test_send_report_flow_uses_scheduler_report_pipeline(monkeypatch):
    """「发送 Santos 日报」：按定时任务同口径生成 → 确认卡片展示报告 → 本机 Outlook 发出。"""
    monkeypatch.setattr(kb_agent, '_intent_hint', lambda q: {'tools': [], 'key': 'EKSANTOS'})
    monkeypatch.setattr(kb_agent, '_resolve_key', lambda k: k)
    monkeypatch.setattr(ua, '_report_tasks', lambda rt, uid: [])
    monkeypatch.setattr(ua, '_report_display_name', lambda k: 'Santos')
    monkeypatch.setattr(ua, '_self_resolved_recipient',
                        lambda uid: (['me@company.com'], ['我（me@company.com）']))

    rep = {
        'ok': True, 'project_key': 'EKSANTOS', 'project_label': 'Santos',
        'report_type': 'daily_report', 'report_type_cn': '项目日报',
        'subject': '【项目日报】Santos - 2026-12-22',
        'markdown': '# AIW Daily Executive Report — Santos\n\n**判断：Red**',
        'html': '<html><body>report</body></html>',
        'inline_images': [('bug-trend-chart', b'png', 'png')],
        'snapshot_generated_at': '2026-12-22 07:00',
    }
    calls = {}
    from services import scheduler as sched

    def fake_build(project_key, report_type='daily_report', **kw):
        calls['build'] = (project_key, report_type)
        return rep

    def fake_send(to_emails, subject, html_content, inline_images=None):
        calls['send'] = {'to': to_emails, 'subject': subject, 'html': html_content,
                         'inline_images': inline_images}
        return True, '已通过本机 Outlook 发送'

    monkeypatch.setattr(sched, 'build_report_email', fake_build)
    monkeypatch.setattr(sched, '_send_scheduler_email', fake_send)
    monkeypatch.setattr(sched, 'find_report_task', lambda *a, **k: {
        'name': 'santos 每日日报', 'project_key': 'EKSANTOS', 'type': 'daily_report',
        'email_recipients': ['other@company.com']})

    def fake_llm(*a, **k):
        raise AssertionError('发送日报不应再调用模型拼正文')

    monkeypatch.setattr('services.ai.knowledge_base.get_llm_response', fake_llm)

    gen = ua.run_stream('发送 Santos 日报', user_id=1)
    events, confirm_ev = [], None
    for ev in gen:
        events.append(ev)
        if ev['type'] == 'confirm':
            confirm_ev = ev
            assert 'send' not in calls
            assert '定时任务「santos 每日日报」同口径' in ev['details']
            assert '【项目日报】Santos - 2026-12-22' in ev['details']
            assert 'AIW Daily Executive Report — Santos' in ev['details']
            assert 'me@company.com' in ev['details']
            assert ua.resolve_confirmation(ev['confirm_id'], True, user_id=1) is True
            break
    events += list(gen)

    assert confirm_ev is not None and confirm_ev['tool'] == 'send_email'
    assert calls['build'] == ('EKSANTOS', 'daily_report')
    assert calls['send']['to'] == ['me@company.com']
    assert calls['send']['subject'] == '【项目日报】Santos - 2026-12-22'
    assert calls['send']['html'] == rep['html']
    assert calls['send']['inline_images'] == rep['inline_images']
    fin = [e for e in events if e['type'] == 'final'][0]
    assert '本机 Outlook' in fin['answer'] and 'Santos' in fin['answer']
    assert [s['action'] for s in fin['steps']] == ['daily_report', 'send_email']
    assert all(s['ok'] for s in fin['steps'])


def test_send_report_flow_cancel_does_not_send(monkeypatch):
    monkeypatch.setattr(kb_agent, '_intent_hint', lambda q: {'tools': [], 'key': 'EKSANTOS'})
    monkeypatch.setattr(kb_agent, '_resolve_key', lambda k: k)
    monkeypatch.setattr(ua, '_report_tasks', lambda rt, uid: [])
    monkeypatch.setattr(ua, '_report_display_name', lambda k: 'Santos')
    monkeypatch.setattr(ua, '_self_resolved_recipient',
                        lambda uid: (['me@company.com'], ['我（me@company.com）']))
    from services import scheduler as sched
    monkeypatch.setattr(sched, 'build_report_email', lambda *a, **k: {
        'ok': True, 'subject': '【项目日报】Santos - 2026-12-22', 'markdown': '# 日报',
        'html': '<html></html>', 'inline_images': None})
    sent = {'n': 0}
    monkeypatch.setattr(sched, '_send_scheduler_email',
                        lambda *a, **k: sent.__setitem__('n', sent['n'] + 1) or (True, 'ok'))

    gen = ua.run_stream('发送 Santos 日报', user_id=1)
    events = []
    for ev in gen:
        events.append(ev)
        if ev['type'] == 'confirm':
            assert ua.resolve_confirmation(ev['confirm_id'], False, user_id=1) is True
            break
    events += list(gen)
    assert sent['n'] == 0
    fin = [e for e in events if e['type'] == 'final'][0]
    assert '取消' in fin['answer']
    assert fin['steps'][-1].get('cancelled') is True


def test_send_report_flow_asks_which_project_when_multiple(monkeypatch):
    monkeypatch.setattr(kb_agent, '_intent_hint', lambda q: {'tools': [], 'key': ''})
    monkeypatch.setattr(ua, '_report_tasks', lambda rt, uid: [
        {'project_key': 'EKSANTOS', 'type': 'daily_report', 'enabled': True, 'owner_id': 1},
        {'project_key': 'EKARCEAULT', 'type': 'daily_report', 'enabled': True, 'owner_id': 1},
    ])
    monkeypatch.setattr(ua, '_report_display_name',
                        lambda k: {'EKSANTOS': 'Santos', 'EKARCEAULT': 'Arceau_lite'}.get(k, k))
    events = list(ua.run_stream('发送日报', user_id=1))
    fin = [e for e in events if e['type'] == 'final'][0]
    assert '哪个项目' in fin['answer'] and 'Santos' in fin['answer'] and 'Arceau_lite' in fin['answer']
    assert not any(e['type'] == 'confirm' for e in events)


def test_scheduler_build_report_email_matches_task_pipeline(monkeypatch):
    """build_report_email 与定时任务同源：generate_daily_report → HTML → 趋势图 PNG → 邮件外框。"""
    from services import scheduler as sched
    import services.project_assistant as pa
    import services.pa_report as parity

    markdown_md = ('# AIW Daily Executive Report — Santos\n\n'
                   '<svg aria-label="Bug 每日新增 vs 已解决" width="720"></svg>\n\n| A | B |\n|---|---|\n| 1 | 2 |')
    monkeypatch.setattr(pa, 'load_snapshot', lambda k: {'project_name': 'Santos', 'generated_at': '2026-12-22 07:00'})
    monkeypatch.setattr(pa, 'snapshot_age_hours', lambda s: 2.0)
    monkeypatch.setattr(pa, 'generate_daily_report', lambda k, snap=None: (markdown_md, None))
    monkeypatch.setattr(parity, 'generate_bug_trend_png', lambda k: b'\x89PNGfake')

    rep = sched.build_report_email('EKSANTOS', 'daily_report')
    assert rep['ok'] is True
    assert rep['subject'] == '【项目日报】Santos - %s' % __import__('datetime').datetime.now().strftime('%Y-%m-%d')
    assert 'cid:bug-trend-chart' in rep['html'] and '<table>' in rep['html']
    assert rep['inline_images'] and rep['inline_images'][0][0] == 'bug-trend-chart'
    assert rep['snapshot_generated_at'] == '2026-12-22 07:00'
    assert 'AIW Daily Executive Report' in rep['markdown']


# ==================== 确认卡片文案 & 参数补全 ====================
def test_confirm_details_email_truncates_body():
    body = '一二三四五六七八九十' * 100
    text = ua._format_confirm_details('send_email', {'to': 'a@b.com', 'subject': '周报', 'body': body})
    assert '收件人：a@b.com' in text and '主题：周报' in text
    assert '共 1000 字' in text


def test_confirm_details_feishu_masks_webhook():
    text = ua._format_confirm_details('send_feishu_notification', {
        'title': '告警', 'content': '内容', 'webhook_url': 'https://open.feishu.cn/open-apis/bot/v2/hook/SECRET-TOKEN'})
    assert 'open.feishu.cn' in text and 'SECRET-TOKEN' not in text
    assert '标题：告警' in text


def test_normalize_args_fills_project_key_and_email_body():
    from services.agent_engine import ExecutionContext
    ctx = ExecutionContext(agent_id='t', task='t')
    ctx.data['project_key'] = 'EKSANTOS'
    args = ua._normalize_action_args('send_email', {'to': 'a@b.com', 'subject': '周报'}, ctx,
                                     last_data_text='最近一次查询结果正文')
    assert args['body'] == '最近一次查询结果正文'
    # 有报告时优先用报告正文
    ctx.data['last_report'] = '# 项目状态报告'
    args2 = ua._normalize_action_args('send_email', {'to': 'a@b.com', 'body': 'AUTO_DETECT'}, ctx)
    assert args2['body'] == '# 项目状态报告'
    # create_cr / search_by_label 等带 project_key 的工具回填上下文 key
    args3 = ua._normalize_action_args('search_by_label', {'label': 'stability_blocker'}, ctx)
    assert args3['project_key'] == 'EKSANTOS'


# ==================== 主循环：发邮件（确认 → 执行 → 汇报） ====================
def test_email_flow_requires_confirmation_and_sends(monkeypatch):
    obs = '**Santos 未解决 Blocker（2 个）**：\n- EKS-101 NFC 认证超时\n- EKS-102 开机卡死'
    tool_calls = []

    def fake_kb_exec(action, args, user_id, doc_filter=None):
        tool_calls.append((action, args))
        return obs, [], '查询项目 CR 快照'

    monkeypatch.setattr(kb_agent, '_execute', fake_kb_exec)

    sent = {}

    def fake_send(params, ctx):
        sent['params'] = params
        return {'sent': True, 'to': params.get('to'), 'subject': params.get('subject'),
                'channel': 'outlook', 'message': '公共邮箱不可用，已改用本机 Outlook 发送'}

    email_tool = tool_registry.get('send_email')
    monkeypatch.setattr(email_tool, 'handler', fake_send)

    replies = [
        json.dumps({'thought': '先查 Blocker', 'action': 'query_cr_status',
                    'input': {'project_key': 'EKSANTOS'}}),
        json.dumps({'thought': '发邮件', 'action': 'send_email',
                    'input': {'to': 'me@company.com', 'subject': 'Santos 未解决 Blocker'}}),
        json.dumps({'thought': '汇报', 'action': 'final',
                    'answer': '已把 Santos 未解决 Blocker 发给 me@company.com（走本机 Outlook）。'}),
    ]
    _patch_llm(monkeypatch, replies)

    gen = ua.run_stream('把 Santos 未解决的 Blocker 发到我邮箱 me@company.com', user_id=1)
    events = []
    confirm_ev = None
    for ev in gen:
        events.append(ev)
        if ev['type'] == 'confirm':
            confirm_ev = ev
            assert 'me@company.com' in ev['details']
            assert 'EKS-101' in ev['details']          # 正文缺省用了最近一次查询结果
            assert 'params' not in sent                 # 确认前绝不能执行
            assert ua.resolve_confirmation(ev['confirm_id'], True, user_id=1) is True
            break
    events += list(gen)

    assert confirm_ev is not None and confirm_ev['tool'] == 'send_email'
    assert tool_calls and tool_calls[0][0] == 'query_cr_status'
    assert sent['params']['to'] == 'me@company.com'
    assert sent['params']['body'] == obs
    fin = [e for e in events if e['type'] == 'final'][0]
    assert 'Outlook' in fin['answer']
    assert [s['action'] for s in fin['steps']] == ['query_cr_status', 'send_email']
    assert all(s['ok'] for s in fin['steps'])
    # 确认失效后再点不会重复放行
    assert ua.resolve_confirmation(confirm_ev['confirm_id'], True, user_id=1) is False


def test_email_flow_cancel_does_not_send(monkeypatch):
    monkeypatch.setattr(kb_agent, '_execute',
                        lambda action, args, user_id, doc_filter=None: ('数据：Santos 已解决 8/10。', [], '查询项目 CR 快照'))
    called = {'n': 0}

    def fake_send(params, ctx):
        called['n'] += 1
        return {'sent': True}

    monkeypatch.setattr(tool_registry.get('send_email'), 'handler', fake_send)
    replies = [
        json.dumps({'action': 'query_cr_status', 'input': {'project_key': 'EKSANTOS'}}),
        json.dumps({'action': 'send_email', 'input': {'to': 'me@company.com', 'subject': '状态', 'body': '正文'}}),
        json.dumps({'action': 'final', 'answer': '已取消，邮件没有发送。'}),
    ]
    _patch_llm(monkeypatch, replies)

    gen = ua.run_stream('把 Santos 的状态发到我邮箱 me@company.com', user_id=1)
    events = []
    for ev in gen:
        events.append(ev)
        if ev['type'] == 'confirm':
            assert ua.resolve_confirmation(ev['confirm_id'], False, user_id=1) is True
            break
    events += list(gen)

    assert called['n'] == 0
    fin = [e for e in events if e['type'] == 'final'][0]
    assert '取消' in fin['answer']
    step = [s for s in fin['steps'] if s['action'] == 'send_email'][0]
    assert step['cancelled'] is True


def test_confirm_rejects_other_user(monkeypatch):
    st = ua.request_confirmation('cid-x', user_id=1)
    assert ua.resolve_confirmation('cid-x', True, user_id=2) is False
    assert not st['event'].is_set()
    assert ua.resolve_confirmation('cid-x', True, user_id=1) is True
    assert st['event'].is_set() and st['approved'] is True
    ua.drop_confirmation('cid-x')
    assert ua.resolve_confirmation('cid-x', True, user_id=1) is False


# ==================== 任务请求先回了文字 → 提醒后重试 ====================
def test_action_request_nudges_model_then_force_plan_fallback(monkeypatch):
    """模型两次都只回文字不调工具 → 先被提醒；仍不调则确定性补跑 create_plan（这里桩成解析失败）。"""
    replies = [
        json.dumps({'action': 'final', 'answer': '好的，我可以帮你生成计划。'}),
        json.dumps({'action': 'final', 'answer': '请把排期的具体节点和工期发给我。'}),
    ]
    calls = _patch_llm(monkeypatch, replies)
    captured = {}

    def fake_plan(params, ctx):
        captured['params'] = params
        return {'error': '没有可写入的节点'}

    monkeypatch.setattr(tool_registry.get('create_plan'), 'handler', fake_plan)
    events = list(ua.run_stream('把这段排期做成计划：需求评审 2 周；开发 4 周', user_id=1))
    fin = [e for e in events if e['type'] == 'final'][0]
    assert len(calls) == 2
    assert '任务请求' in calls[1] and 'create_plan' in calls[1]
    assert captured['params']['text'] == '把这段排期做成计划：需求评审 2 周；开发 4 周'
    assert '计划没有生成成功' in fin['answer']
    assert fin.get('forced') is True
    assert fin['steps'] == [{'action': 'create_plan', 'label': '生成并保存计划', 'ok': False, 'cancelled': False}]


# ==================== 行动工具：生成计划 ====================
def test_create_plan_flow_executes_and_reports(monkeypatch):
    captured = {}

    def fake_plan(params, ctx):
        captured['params'] = params
        return {'created': True, 'plan_id': 'p123', 'message': '已创建计划「排期测试」，共 2 个节点'}

    monkeypatch.setattr(tool_registry.get('create_plan'), 'handler', fake_plan)
    nodes = [{'name': '需求评审', 'duration': 2, 'owner': '张三'},
             {'name': '开发', 'duration': 4, 'owner': '李四'}]
    replies = [
        json.dumps({'thought': '建计划', 'action': 'create_plan',
                    'input': {'project_key': 'EKSANTOS', 'title': '排期测试', 'title_plan': '排期测试',
                              'nodes': nodes}}),
        json.dumps({'action': 'final', 'answer': '已生成计划「排期测试」，共 2 个节点，可在计划库查看。'}),
    ]
    _patch_llm(monkeypatch, replies)
    events = list(ua.run_stream('把这段排期做成计划：需求评审 2 周 @张三；开发 4 周 @李四', user_id=1))
    fin = [e for e in events if e['type'] == 'final'][0]
    assert captured['params']['nodes'] == nodes
    assert [s['action'] for s in fin['steps']] == ['create_plan']
    assert fin['steps'][0]['ok'] is True
    assert '排期测试' in fin['answer']


# ==================== 纯问答：只读工具 + 单工具直达 + 缓存 ====================
def test_question_direct_answer_and_cache(monkeypatch):
    long_ans = '**Santos 稳定性问题**：未解决 22 条，历史累计命中 1075 条（死机/卡死 451、重启 659）。'
    monkeypatch.setattr(kb_agent, '_execute',
                        lambda action, args, user_id, doc_filter=None: (long_ans, [], '查询稳定性问题'))
    monkeypatch.setattr(kb_agent, '_intent_hint',
                        lambda q: {'tools': ['query_stability'], 'key': 'EKSANTOS'})
    replies = [json.dumps({'thought': '查稳定性', 'action': 'query_stability',
                           'input': {'project_key': 'EKSANTOS'}})]
    calls = _patch_llm(monkeypatch, replies)

    events = list(ua.run_stream('Santos 有哪些稳定性问题', user_id=1))
    fin = [e for e in events if e['type'] == 'final'][0]
    assert fin['answer'] == long_ans and fin.get('direct') is True
    assert len(calls) == 1                      # 单工具直达：没有再调汇总模型

    events2 = list(ua.run_stream('Santos 有哪些稳定性问题', user_id=1))
    fin2 = [e for e in events2 if e['type'] == 'final'][0]
    assert fin2.get('cached') is True and fin2['answer'] == long_ans
    assert len(calls) == 1                      # 第二次完全没调模型


def test_action_requests_are_not_cached(monkeypatch):
    monkeypatch.setattr(ua, 'CONFIRM_TIMEOUT', 0.2)      # 确认超时=自动取消，不阻塞
    monkeypatch.setattr(kb_agent, '_execute',
                        lambda action, args, user_id, doc_filter=None: ('数据一', [], '查询项目 CR 快照'))
    monkeypatch.setattr(kb_agent, '_intent_hint',
                        lambda q: {'tools': ['query_cr_status'], 'key': 'EKSANTOS'})
    replies = [json.dumps({'action': 'final', 'answer': '已取消，没有发邮件。'})]
    calls = _patch_llm(monkeypatch, replies)
    list(ua.run_stream('把 Santos 的状态发到我邮箱 a@b.com', user_id=1))
    assert '任务请求' in calls[1]
    # 同样的任务请求再来一次，不能命中缓存（必须重新执行）
    calls.clear()
    list(ua.run_stream('把 Santos 的状态发到我邮箱 a@b.com', user_id=1))
    assert len(calls) >= 1
    assert '已取消' not in json.dumps(ua._CACHE, ensure_ascii=False)


# ==================== 确定性补跑：小模型不调工具时也能把事办成 ====================
def test_force_email_runs_when_model_never_calls_tools(monkeypatch):
    """复现真实模型的表现：第一轮反问项目 key，提醒后仍只回「正在准备发送…」→ 补跑查数据 + 发邮件。"""
    obs = '**Santos 未解决 Blocker（2 个）**：\n- EKS-101 NFC 认证超时\n- EKS-102 开机卡死'
    monkeypatch.setattr(kb_agent, '_execute',
                        lambda action, args, user_id, doc_filter=None: (obs, [], '查询项目 CR 快照'))
    monkeypatch.setattr(kb_agent, '_intent_hint',
                        lambda q: {'tools': ['query_cr_status'], 'key': 'EKSANTOS'})
    sent = {}

    def fake_send(params, ctx):
        sent['params'] = params
        return {'sent': True, 'to': params['to'], 'subject': params['subject'],
                'channel': 'outlook', 'message': '公共邮箱 SMTP 未配置，已改用本机 Outlook 发送'}

    monkeypatch.setattr(tool_registry.get('send_email'), 'handler', fake_send)
    replies = [
        json.dumps({'action': 'final', 'answer': '请提供 Santos 项目的 key，以便我查询。'}),
        json.dumps({'action': 'final', 'answer': '正在准备发送包含Santos未解决Blocker的邮件，请稍等。'}),
    ]
    _patch_llm(monkeypatch, replies)

    gen = ua.run_stream('把 Santos 未解决的 Blocker 发到我邮箱 me@company.com', user_id=1)
    events = []
    confirm_ev = None
    for ev in gen:
        events.append(ev)
        if ev['type'] == 'confirm':
            confirm_ev = ev
            assert 'params' not in sent
            assert 'me@company.com' in ev['details'] and 'EKS-101' in ev['details']
            assert 'Santos 未解决 Blocker' in ev['details']       # 主题带项目名和主题词
            assert ua.resolve_confirmation(ev['confirm_id'], True, user_id=1) is True
            break
    events += list(gen)

    assert confirm_ev is not None and confirm_ev['tool'] == 'send_email'
    assert sent['params']['to'] == 'me@company.com'
    assert sent['params']['body'] == obs
    fin = [e for e in events if e['type'] == 'final'][0]
    assert fin.get('forced') is True
    assert '已把' in fin['answer'] and 'me@company.com' in fin['answer'] and 'Outlook' in fin['answer']
    assert '正在准备发送' not in fin['answer']
    assert [s['action'] for s in fin['steps']] == ['query_cr_status', 'send_email']


def test_force_email_asks_for_recipient_when_missing(monkeypatch, tmp_path):
    # 隔离真实通讯录与配置：没有任何「我的邮箱」，应反问收件人
    monkeypatch.setenv('PT_EMAIL_CONTACTS_FILE', str(tmp_path / 'empty_contacts.json'))
    from services import email_contacts as _ec
    monkeypatch.setattr(_ec, 'self_email_hint', lambda: '')
    monkeypatch.setattr(kb_agent, '_intent_hint',
                        lambda q: {'tools': ['query_cr_status'], 'key': 'EKSANTOS'})
    called = {'n': 0}
    monkeypatch.setattr(tool_registry.get('send_email'), 'handler', lambda p, c: called.__setitem__('n', called['n'] + 1))
    replies = [json.dumps({'action': 'final', 'answer': '好的，我来帮你发送邮件。'}),
               json.dumps({'action': 'final', 'answer': '好的，我来帮你发送邮件。'})]
    _patch_llm(monkeypatch, replies)
    events = list(ua.run_stream('把 Santos 未解决的 Blocker 发到我邮箱', user_id=1))
    fin = [e for e in events if e['type'] == 'final'][0]
    assert called['n'] == 0
    assert '邮箱地址' in fin['answer']
    assert not any(e['type'] == 'confirm' for e in events)


def test_force_plan_creates_plan_when_model_never_calls_tools(monkeypatch):
    captured = {}

    def fake_plan(params, ctx):
        captured['params'] = params
        return {'plan_id': 'p1', 'name': '排期测试', 'node_count': 2,
                'preview': [{'name': '需求评审', 'date': '2026-12-18', 'owner': '张三'}],
                'message': '已生成并保存计划「排期测试」，共 2 个节点'}

    monkeypatch.setattr(tool_registry.get('create_plan'), 'handler', fake_plan)
    replies = [json.dumps({'action': 'final', 'answer': '好的，我可以帮你把排期生成计划。'}),
               json.dumps({'action': 'final', 'answer': '好的，我可以帮你把排期生成计划。'})]
    _patch_llm(monkeypatch, replies)
    q = '把这段排期做成计划：需求评审 2 周 @张三；开发 4 周 @李四'
    events = list(ua.run_stream(q, user_id=1))
    fin = [e for e in events if e['type'] == 'final'][0]
    assert captured['params']['text'] == q
    assert fin.get('forced') is True
    assert '已生成并保存计划' in fin['answer'] and '需求评审' in fin['answer']
    assert not any(e['type'] == 'confirm' for e in events)


def test_force_note_saves_note_when_model_never_calls_tools(monkeypatch):
    captured = {}

    def fake_note(params, ctx):
        captured['params'] = params
        return {'created': True, 'id': 'n1', 'title': params.get('title')}

    monkeypatch.setattr(tool_registry.get('create_note'), 'handler', fake_note)
    replies = [json.dumps({'action': 'final', 'answer': '好的，我帮你记到牛马笔记里。'}),
               json.dumps({'action': 'final', 'answer': '好的，我帮你记到牛马笔记里。'})]
    _patch_llm(monkeypatch, replies)
    events = list(ua.run_stream('帮我在牛马笔记里记一下：明天 10 点评审 NFC 方案', user_id=1))
    fin = [e for e in events if e['type'] == 'final'][0]
    assert captured['params']['content'] == '明天 10 点评审 NFC 方案'
    assert '笔记' in captured['params']['title']
    assert '已记到牛马笔记' in fin['answer'] and fin.get('forced') is True


def test_question_without_tool_call_hands_back_to_default_pipeline(monkeypatch):
    """纯问答但模型拒不调工具（真实小模型会这样）→ 交回路由走旧 RAG 链路，而不是输出拒答。"""
    replies = [json.dumps({'action': 'final', 'answer': '很抱歉，我无法直接回答这个问题，请提供更多信息。'})]
    calls = _patch_llm(monkeypatch, replies)
    events = list(ua.run_stream('Arceau Lite 的 feature list', user_id=1))
    assert events[-1]['type'] == 'error'
    assert not any(e['type'] == 'final' for e in events)
    assert len(calls) == 2          # 先提醒过一次才放弃


def test_pick_data_tool_routes_doc_questions_to_knowledge(monkeypatch):
    assert ua._pick_data_tool('把 Arceau Lite 的 feature list 发我邮箱 a@b.com', {'tools': []}) == 'search_knowledge'
    assert ua._pick_data_tool('把 Santos 的稳定性问题发我邮箱 a@b.com', {'tools': []}) == 'query_stability'
    assert ua._pick_data_tool('把 Santos 近 20 天的 CR 趋势发我邮箱 a@b.com', {'tools': []}) == 'query_cr_trend'
    assert ua._data_args_for('query_cr_trend', 'EKSANTOS', '近 20 天 CR 趋势')['days'] == 20
    assert ua._data_args_for('query_cr_trend', 'EKSANTOS', '近 2 周 CR 趋势')['days'] == 14
    assert ua._data_args_for('search_knowledge', 'EKSANTOS', 'feature list') == {'query': 'feature list'}


def test_force_email_asks_project_when_unknown(monkeypatch):
    monkeypatch.setattr(kb_agent, '_intent_hint', lambda q: {'tools': [], 'key': ''})
    _patch_llm(monkeypatch, [json.dumps({'action': 'final', 'answer': '好的，我来处理。'})])
    events = list(ua.run_stream('把未解决的 Blocker 发到我邮箱 a@b.com', user_id=1))
    fin = [e for e in events if e['type'] == 'final'][0]
    assert '哪个项目' in fin['answer']


def test_ask_stream_route_streams_unified_events(monkeypatch):
    """SSE 路由：agent=true 时走统一智能体，确认卡片 / 步骤 / 最终回答都以 SSE 事件吐出。

    确认超时调短为 0.3 秒（不自动同意）→ 走「用户未确认」分支，请求正常收口不阻塞。
    """
    from app import app as flask_app
    import routes.knowledge_base as kb_routes

    monkeypatch.setattr(kb_routes, 'save_chat_history', lambda *a, **k: None)
    monkeypatch.setattr(kb_routes, 'build_suggestions', lambda q, c: [])
    monkeypatch.setattr(ua, 'CONFIRM_TIMEOUT', 0.3)
    monkeypatch.setattr(kb_agent, '_intent_hint',
                        lambda q: {'tools': ['query_cr_status'], 'key': 'EKSANTOS'})
    monkeypatch.setattr(kb_agent, '_execute',
                        lambda action, args, user_id, doc_filter=None: ('数据：Santos 未解决 3 个。', [], '查询项目 CR 快照'))
    replies = [
        json.dumps({'action': 'query_cr_status', 'input': {'project_key': 'EKSANTOS'}}),
        json.dumps({'action': 'send_email', 'input': {'to': 'a@b.com', 'subject': 'Santos 状态', 'body': '正文'}}),
        json.dumps({'action': 'final', 'answer': '已取消，邮件没有发送。Santos 当前未解决 3 个，需要我再整理成邮件内容吗？'}),
    ]
    _patch_llm(monkeypatch, replies)

    c = flask_app.test_client()
    with c.session_transaction() as s:
        s['user_id'] = 1
        s['user_name'] = 'smoke'
        s['_csrf_token'] = 'tok-test-unified'
    r = c.post('/knowledge-base/api/ask-stream', headers={'X-CSRF-Token': 'tok-test-unified'},
               json={'question': '把 Santos 的状态发我邮箱 a@b.com', 'agent': True}, buffered=True)
    assert r.status_code == 200
    body = r.get_data(as_text=True)
    events = [json.loads(line[6:]) for line in body.split('\n') if line.startswith('data: ')]
    types = [e.get('type') for e in events]
    assert 'confirm' in types and 'done' in types
    cf = [e for e in events if e['type'] == 'confirm'][0]
    assert cf['tool'] == 'send_email' and 'a@b.com' in cf['details']
    done = [e for e in events if e['type'] == 'done'][0]
    assert [s['action'] for s in done['steps']] == ['query_cr_status', 'send_email']
    assert done['steps'][1]['cancelled'] is True
    token = ''.join(e.get('token', '') for e in events if e['type'] == 'token')
    assert '已取消，邮件没有发送' in token


def test_question_route_fast_path_not_skipped_for_action(monkeypatch):
    """行动意图识别：任务请求不能走「确定性直达」（否则发邮件请求只会秒回一段数据）。"""
    q_action = '把 Santos 未解决的 Blocker 发到我邮箱 a@b.com'
    q_plain = 'Santos 当前有哪些 Blocker 问题？'
    assert ua.has_action_intent(q_action) is True
    assert ua.has_action_intent(q_plain) is False


# ==================== 内容生成型邮件（v13.4.7） ====================
@pytest.mark.parametrize('q,expected', [
    ('发个邮件给我，告诉我要完成ios的上架工作', True),
    ('发邮件提醒我明天要提交审核', True),
    ('发邮件给丰华，告诉他明天下午3点评审', True),
    ('发个邮件给丰华', False),                            # 没说内容 → 不硬编正文
    ('把 Santos 的 Blocker 发我邮箱', False),              # 项目数据
    ('把 Santos 的稳定性问题发我邮箱', False),              # 项目数据
    ('把 Arceau Lite 的计划整理一下发给丰华', False),        # 计划库
    ('把 Arceau Lite 的新项目计划整理发给丰华', False),
])
def test_is_content_email(q, expected):
    assert ua._is_content_email(q, {'tools': [], 'key': ''}) is expected


@pytest.mark.parametrize('q,parts', [
    ('发个邮件给我，告诉我要完成ios的上架工作', ['iOS', '上架工作']),
    ('发邮件给我，要完成iOS上架的工作有哪些', ['iOS', '上架']),
    ('发邮件提醒我明天开会', ['明天开会']),
])
def test_content_topic(q, parts):
    topic = ua._content_topic(q)
    for p in parts:
        assert p in topic
    assert '邮件' not in topic and '告诉' not in topic and '有哪些' not in topic


def _fake_content_confirm(auto_approve=True, capture=None):
    def fake_wait(action, args, user_id, label):
        if capture is not None:
            capture.update(args)
        yield {'type': 'confirm', 'confirm_id': 'cid-content', 'tool': action, 'label': label, 'details': ''}
        return auto_approve
    return fake_wait


def test_content_email_to_self_drafts_body_confirms_and_sends(monkeypatch):
    """「发个邮件给我，告诉我要完成ios的上架工作」：收件人=本人 → 检索知识库 → 起草正文 → 确认 → 发送。"""
    calls = _patch_llm(monkeypatch, [
        '以下是你需要完成的 iOS 上架工作：\n1. 在 App Store Connect 创建 App 记录并确认正式 Bundle ID\n'
        '2. Archive 上传构建版本，配置 TestFlight 内测\n3. 补齐隐私政策、截图与审核信息后提交审核'])
    monkeypatch.setattr(kb_agent, '_intent_hint', lambda q: {'tools': [], 'key': ''})
    from services import email_contacts as ec
    monkeypatch.setattr(ec, 'recipient_from_text', lambda text, **kw: {
        'status': 'ok', 'token': '我', 'emails': ['me@example.com'], 'names': ['我']})
    monkeypatch.setattr(ua, '_self_name_for', lambda uid: '我')
    monkeypatch.setattr(ua, '_content_kb_lookup', lambda *a, **k: (
        [{'title': 'Santos_26_SWPD_Executive_Summary_W51',
          'snippet': 'iOS Watch App not ready yet for launch, pending by APP store submission'}], []))
    sent, confirm_args = {}, {}
    monkeypatch.setattr(ua, '_run_agent_tool',
                        lambda name, args, ctx: sent.update({'name': name, **args}) or
                        {'sent': True, 'cc': 'me@example.com'})
    monkeypatch.setattr(ua, '_await_confirm', _fake_content_confirm(True, confirm_args))
    q = '发个邮件给我，告诉我要完成ios的上架工作'
    evs = list(ua.run_stream(q, user_id=1))
    types = [e['type'] for e in evs]
    assert evs[0]['type'] == 'tool' and evs[0]['name'] == 'search_knowledge'
    assert 'confirm' in types and types[-1] == 'final'
    conf = next(e for e in evs if e['type'] == 'confirm')
    assert conf['tool'] == 'send_email'
    assert confirm_args['to'] == 'me@example.com' and confirm_args['to_resolved'] == ['我（me@example.com）']
    assert confirm_args['subject'].startswith('iOS 上架工作') and 'App Store Connect' in confirm_args['body']
    fin = evs[-1]
    assert '已把' in fin['answer'] and 'me@example.com' in fin['answer'] and 'App Store Connect' in fin['answer']
    assert [s['action'] for s in fin['steps']] == ['search_knowledge', 'send_email']
    assert sent['name'] == 'send_email' and sent['to'] == 'me@example.com'
    # 提示词把用户原话和相关知识库片段交给了模型；没有反问项目
    assert calls and all('发个邮件给我' in p for p in calls)
    assert any('Santos_26_SWPD_Executive_Summary_W51' in p for p in calls)


def test_content_email_cancel_does_not_send(monkeypatch):
    _patch_llm(monkeypatch, ['1. 创建工作清单\n2. 提交审核'])
    monkeypatch.setattr(kb_agent, '_intent_hint', lambda q: {'tools': [], 'key': ''})
    from services import email_contacts as ec
    monkeypatch.setattr(ec, 'recipient_from_text', lambda text, **kw: {
        'status': 'ok', 'token': '我', 'emails': ['me@example.com'], 'names': ['我']})
    monkeypatch.setattr(ua, '_content_kb_lookup', lambda *a, **k: ([], []))
    called = {}
    monkeypatch.setattr(ua, '_run_agent_tool', lambda *a, **k: called.update({'hit': 1}) or {'sent': True})
    monkeypatch.setattr(ua, '_await_confirm', _fake_content_confirm(False))
    evs = list(ua.run_stream('发邮件提醒我明天要提交审核', user_id=1))
    assert evs[-1]['type'] == 'final' and '已取消' in evs[-1]['answer']
    assert 'tool' in [e['type'] for e in evs] and any(e.get('status') == 'cancelled' for e in evs if e['type'] == 'tool')
    assert not called


def test_normalize_send_email_falls_back_to_question_recipient(monkeypatch):
    """模型把 to 填成「收件人 / 空」解析不出来时，回到用户原话里找收件人（「给我」→ 本人邮箱）。"""
    from services import email_contacts as ec
    monkeypatch.setattr(ec, 'recipient_from_text', lambda text, **kw: {
        'status': 'ok', 'token': '我', 'emails': ['me@example.com'], 'names': ['我']})
    ctx = ua._new_ctx('发个邮件给我，告诉我要完成ios的上架工作', 1, {})
    args = ua._normalize_action_args('send_email', {'to': '收件人', 'subject': 'S', 'body': 'B'}, ctx)
    assert args['to'] == 'me@example.com' and args['to_resolved'] == ['我（me@example.com）']
    args2 = ua._normalize_action_args('send_email', {'subject': 'S', 'body': 'B'}, ctx)
    assert args2['to'] == 'me@example.com'


# ==================== 确认接口（HTTP） ====================
def test_agent_confirm_endpoint():
    """确认接口：缺参数 400；无效 confirm_id 404；有效时放行等待中的事件。"""
    from app import app as flask_app
    c = flask_app.test_client()
    with c.session_transaction() as s:
        s['user_id'] = 1
        s['user_name'] = 'smoke'
        s['_csrf_token'] = 'tok-test-unified'
    h = {'X-CSRF-Token': 'tok-test-unified'}
    r = c.post('/knowledge-base/api/agent/confirm', headers=h, json={})
    assert r.status_code == 400
    r2 = c.post('/knowledge-base/api/agent/confirm', headers=h, json={'confirm_id': 'nope', 'approved': True})
    assert r2.status_code == 404
    st = ua.request_confirmation('cid-http', user_id=1)
    try:
        r3 = c.post('/knowledge-base/api/agent/confirm', headers=h, json={'confirm_id': 'cid-http', 'approved': True})
        assert r3.status_code == 200 and r3.get_json()['status'] == 'success'
        assert st['event'].is_set() and st['approved'] is True
    finally:
        ua.drop_confirmation('cid-http')