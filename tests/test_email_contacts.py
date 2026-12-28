# -*- coding: utf-8 -*-
"""邮件通讯录（v13.3.28）：姓名/同音字/「我」→ 邮箱解析、API、发信链路接入。"""
import time

import pytest

from services import email_contacts as ec


@pytest.fixture
def store(tmp_path, monkeypatch):
    path = tmp_path / 'email_contacts.json'
    monkeypatch.setenv('PT_EMAIL_CONTACTS_FILE', str(path))
    monkeypatch.setattr(ec, 'self_email_hint', lambda: '')
    return ec


def test_crud_and_dedupe(store):
    c = store.add_contact('张伟', 'zhangwei@corp.com', aliases=['老张'])
    assert c['id'].startswith('ct_') and c['name'] == '张伟'
    # 同邮箱再添加 → 合并别名，不新增
    store.add_contact('张伟', 'zhangwei@corp.com', aliases=['Wei'])
    items = store.list_contacts()
    assert len(items) == 1 and set(items[0]['aliases']) == {'老张', 'Wei'}
    # 非法邮箱
    with pytest.raises(ValueError):
        store.add_contact('坏邮箱', 'not-an-email')
    # 更新
    up = store.update_contact(c['id'], name='张大伟', favorite=True)
    assert up['name'] == '张大伟' and up['favorite'] is True
    assert store.update_contact('ct_nope', name='x') is None
    # 删除
    assert store.delete_contact(c['id']) is True
    assert store.delete_contact(c['id']) is False


def test_resolve_exact_alias_and_homophone(store):
    store.add_contact('张伟', 'zhangwei@corp.com', aliases=['老张', 'Wei'])
    store.add_contact('李娜', 'lina@corp.com')
    assert store.resolve_to_emails('张伟')[0] == ['zhangwei@corp.com']
    assert store.resolve_to_emails('老张')[0] == ['zhangwei@corp.com']
    # 同音字：张威 → 张伟（拼音 zhangwei）
    emails, recips, err = store.resolve_to_emails('张威')
    assert not err and emails == ['zhangwei@corp.com'] and recips[0]['name'] == '张伟'
    # 多个收件人
    emails, _, err = store.resolve_to_emails('张伟、李娜')
    assert not err and set(emails) == {'zhangwei@corp.com', 'lina@corp.com'}
    # 直接邮箱
    emails, _, err = store.resolve_to_emails('other@x.com')
    assert not err and emails == ['other@x.com']


def test_ambiguous_returns_candidates_without_guessing(store):
    store.add_contact('张伟', 'zw1@corp.com')
    store.add_contact('张伟', 'zw2@corp.com')
    emails, _, err = store.resolve_to_emails('张伟')
    assert emails == [] and '多个联系人' in err
    hit = store.recipient_from_text('把 Santos 的 Blocker 发给张伟', self_name='王永硕', self_email='me@x.com')
    assert hit['status'] == 'ambiguous' and len(hit['candidates']) == 2


def test_unresolved_and_empty(store):
    emails, _, err = store.resolve_to_emails('路人甲')
    assert emails == [] and '没找到' in err
    emails, _, err = store.resolve_to_emails('')
    assert emails == [] and err


def test_self_resolution(store, monkeypatch):
    store.add_contact('张伟', 'zhangwei@corp.com')
    # 设置里的发件邮箱
    monkeypatch.setattr(ec, 'self_email_hint', lambda: 'me@corp.com')
    emails, _, err = store.resolve_to_emails('我', self_name='王永硕', self_email='me@corp.com')
    assert not err and emails == ['me@corp.com']
    # 通讯录里标记 is_self 优先于兜底邮箱
    me = store.add_contact('王永硕', 'wys@corp.com', is_self=True)
    emails, _, err = store.resolve_to_emails('我自己', self_name='王永硕', self_email='me@corp.com')
    assert not err and emails == ['wys@corp.com']
    assert me['is_self'] is True
    # 整句「发我邮箱」
    hit = store.recipient_from_text('把 Santos 的 Blocker 发我邮箱', self_name='王永硕', self_email='me@corp.com')
    assert hit['status'] == 'ok' and hit['emails'] == ['wys@corp.com']


def test_recipient_from_text_self_phrasings(store):
    """v13.4.7：「发个邮件给我 / 发邮件提醒我 / 给我发邮件」等口语都要认成本人邮箱，且不被「告诉我」带偏。"""
    store.add_contact('张伟', 'zhangwei@corp.com')
    me = 'me@corp.com'
    for q in (
        '发个邮件给我，告诉我要完成ios的上架工作',
        '发邮件给我，告诉我要完成 iOS 上架工作',
        '发邮件提醒我明天要提交审核',
        '给我发一封邮件，整理一下 iOS 上架清单',
        '整理一下发我邮箱',
        '发到我自己的邮箱',
        '把 iOS 上架的工作清单抄送我',
    ):
        hit = store.recipient_from_text(q, self_name='王永硕', self_email=me)
        assert hit['status'] == 'ok' and hit['emails'] == [me], (q, hit)
    # 点名了别人就发给别人，不能被「告诉我」抢成本人
    hit2 = store.recipient_from_text('发个邮件给张伟，告诉他明天评审', self_name='王永硕', self_email=me)
    assert hit2['status'] == 'ok' and hit2['emails'] == ['zhangwei@corp.com']
    # 「告诉我们」不是本人
    hit3 = store.recipient_from_text('把日报发给我们', self_name='王永硕', self_email=me)
    assert hit3['emails'] != [me]


def test_recipient_from_text_voice_sentence(store):
    store.add_contact('张伟', 'zhangwei@corp.com', aliases=['老张'])
    hit = store.recipient_from_text('把 Santos 的 Blocker 发给张伟', self_name='王永硕', self_email='me@corp.com')
    assert hit['status'] == 'ok' and hit['emails'] == ['zhangwei@corp.com'] and hit['names'] == ['张伟']
    # 同音字出现在「发给 XXX」后面
    hit2 = store.recipient_from_text('把 Santos 的稳定性问题发给张威', self_name='王永硕', self_email='me@corp.com')
    assert hit2['status'] == 'ok' and hit2['emails'] == ['zhangwei@corp.com']
    # 明确邮箱优先
    hit3 = store.recipient_from_text('把日报发给 boss@corp.com', self_name='王永硕', self_email='me@corp.com')
    assert hit3['status'] == 'ok' and hit3['emails'] == ['boss@corp.com']
    # 找不到
    hit4 = store.recipient_from_text('把 Santos 的报告发给路人甲', self_name='王永硕', self_email='me@corp.com')
    assert hit4['status'] != 'ok' and not hit4['emails']


def test_import_from_text_formats(store):
    txt = '张伟, zhangwei@corp.com\n李娜 <lina@corp.com>\nboss@corp.com, 老板\n王五：wangwu@corp.com\n无邮箱的行\n# 注释\n'
    stats = store.import_from_text(txt)
    assert stats['added'] == 4
    by_email = {c['email']: c['name'] for c in store.list_contacts()}
    assert by_email['zhangwei@corp.com'] == '张伟'
    assert by_email['lina@corp.com'] == '李娜'
    assert by_email['boss@corp.com'] == '老板'
    assert by_email['wangwu@corp.com'] == '王五'
    # 重复导入 → 合并，不新增
    stats2 = store.import_from_text('张伟, zhangwei@corp.com')
    assert stats2['added'] == 0 and stats2['updated'] == 1
    assert len(store.list_contacts()) == 4


def test_usage_record_and_names_for_prompt(store):
    store.add_contact('张伟', 'zhangwei@corp.com', aliases=['老张'])
    store.add_contact('李娜', 'lina@corp.com')
    store.record_usage_by_emails(['zhangwei@corp.com'])
    assert store.list_contacts()[0]['email'] == 'zhangwei@corp.com'
    names = store.names_for_prompt()
    assert '张伟' in names and '老张' in names


# ==================== API ====================
def _client():
    import app as app_mod
    a = app_mod.app
    a.config['TESTING'] = True
    c = a.test_client()
    with c.session_transaction() as s:
        tok = 'contacts-test-token'
        s['user_id'] = 1
        s['user_name'] = 'smoke'
        s['last_activity'] = time.time()
        s['_csrf_token'] = tok
    return c, {'X-CSRF-Token': tok}


def test_api_contacts_crud_and_resolve(store, monkeypatch):
    monkeypatch.setattr(ec, 'self_email_hint', lambda: '')
    c, h = _client()
    r = c.post('/api/email/contacts', json={'name': '张伟', 'email': 'zhangwei@corp.com', 'aliases': '老张,Wei'}, headers=h)
    assert r.status_code == 200 and r.get_json()['status'] == 'success'
    cid = r.get_json()['contact']['id']
    r = c.get('/api/email/contacts?q=张威')
    body = r.get_json()
    assert r.status_code == 200 and body['status'] == 'success' and len(body['contacts']) == 1
    # 解析同音字
    r = c.post('/api/email/contacts/resolve', json={'text': '把 Santos 发给张威'}, headers=h)
    b = r.get_json()
    assert b['matched'] is True and b['recipients'][0]['email'] == 'zhangwei@corp.com'
    # 修改
    r = c.put('/api/email/contacts/' + cid, json={'favorite': True}, headers=h)
    assert r.status_code == 200 and r.get_json()['contact']['favorite'] is True
    # 删除
    r = c.delete('/api/email/contacts/' + cid, headers=h)
    assert r.status_code == 200 and c.get('/api/email/contacts').get_json()['count'] == 0


def test_api_email_send_resolves_contact_name(store, monkeypatch):
    store.add_contact('张伟', 'zhangwei@corp.com')
    monkeypatch.setattr(ec, 'self_email_hint', lambda: '')
    c, h = _client()
    sent = {}

    from services import mail_transport
    monkeypatch.setattr(mail_transport, 'outlook_ready', lambda: True)
    monkeypatch.setattr(mail_transport, 'smtp_ready', lambda cfg: False)

    def fake_send(msg, recipients=None, cfg=None, timeout=25):
        sent['to'] = msg['To']
        sent['recipients'] = recipients
        return {'ok': True, 'channel': 'outlook', 'message': '已通过 Outlook 发送'}

    monkeypatch.setattr(mail_transport, 'send_mail', fake_send)
    r = c.post('/api/email/send', json={'to': '张威', 'subject': '日报', 'body': '内容'}, headers=h)
    b = r.get_json()
    assert r.status_code == 200 and b['status'] == 'success'
    assert sent['recipients'] == ['zhangwei@corp.com']
    assert b['resolved_to'][0]['name'] == '张伟'
    # 找不到的联系人 → 400 明确提示，不发出
    sent.clear()
    r = c.post('/api/email/send', json={'to': '路人甲', 'subject': '日报', 'body': '内容'}, headers=h)
    assert r.status_code == 400 and '没找到' in r.get_json()['error'] and not sent


def test_agent_send_email_and_search_tool_resolve_name(store, monkeypatch):
    store.add_contact('张伟', 'zhangwei@corp.com')
    monkeypatch.setattr(ec, 'self_email_hint', lambda: '')

    from services import mail_transport
    from services.agent_engine import ExecutionContext, tool_registry
    from services.agent_tools import register_builtin_tools
    sent = {}

    def fake_send(msg, recipients=None, cfg=None, timeout=25):
        sent['recipients'] = recipients
        return {'ok': True, 'channel': 'outlook', 'message': 'ok'}

    monkeypatch.setattr(mail_transport, 'send_mail', fake_send)
    register_builtin_tools()
    ctx = ExecutionContext(agent_id='agent_test', task='test')
    ctx.data['user_id'] = 1
    res = tool_registry.get('search_email_contacts').handler({'query': '张威'}, ctx)
    assert res['count'] == 1 and res['contacts'][0]['email'] == 'zhangwei@corp.com'
    res = tool_registry.get('send_email').handler({'to': '张威', 'subject': 'S', 'body': 'B'}, ctx)
    assert res.get('sent') is True and sent['recipients'] == ['zhangwei@corp.com']
    # 通讯录没有 → 返回可读错误，不发信
    sent.clear()
    res = tool_registry.get('send_email').handler({'to': '路人甲', 'subject': 'S', 'body': 'B'}, ctx)
    assert 'error' in res and not sent


def test_force_action_email_uses_contact_and_asks_when_missing(store, monkeypatch):
    store.add_contact('张伟', 'zhangwei@corp.com')
    monkeypatch.setattr(ec, 'self_email_hint', lambda: '')
    from services import unified_agent as ua

    ctx = ua._new_ctx('把 Santos 的稳定性问题发给张威', 1, {})
    ctx.data['project_key'] = 'SANTOS'

    # 通讯录里没有：不发信，直接反问
    evs = list(ua._force_action(['email'], '把 Santos 的报告发给路人甲', 1, ctx, {'projects': ['SANTOS']}, None, '正文'))
    final = [e for e in evs if e.get('type') == '_forced_final']
    assert final and '没找到' in final[-1]['answer']

    # 同音字能解析：走到确认环节，确认卡片里展示真实邮箱
    gen = ua._force_action(['email'], '把 Santos 的报告发给张威', 1, ctx, {'projects': ['SANTOS']}, None, '正文')
    evs = []
    for ev in gen:
        evs.append(ev)
        if ev.get('type') == 'confirm':
            break
    gen.close()
    conf = [e for e in evs if e.get('type') == 'confirm']
    assert conf, evs
    details = conf[0].get('details') or ''
    assert 'zhangwei@corp.com' in details and '张伟' in details
    ua.drop_confirmation(conf[0].get('confirm_id'))


def test_speech_prompt_includes_contact_names(store, monkeypatch):
    store.add_contact('张伟', 'zhangwei@corp.com')
    from services import speech
    assert '张伟' in speech._contact_words()


def test_settings_page_has_contacts_section():
    with open('templates/settings.html', encoding='utf-8') as fh:
        html = fh.read()
    assert 'id="sec-contacts"' in html and 'email_contacts.js' in html
    assert 'ecSave' in html and 'ecImportOutlook' in html


# ==================== v13.12.2：抄送通讯录所有人 / 指定抄送人 ====================
def test_cc_from_text_all_contacts_and_specific_names(store):
    store.add_contact('杨丰华', 'yangfh@corp.com')
    store.add_contact('李娜', 'lina@corp.com')
    store.add_contact('王五', 'wangwu@corp.com')
    store.add_contact('王永硕', 'me@corp.com', is_self=True)

    hit = store.cc_from_text('将Santos的日报发送给丰华，抄送通讯录中的所有人')
    assert hit['status'] == 'ok' and hit['scope'] == 'all'
    assert set(hit['emails']) == {'yangfh@corp.com', 'lina@corp.com', 'wangwu@corp.com', 'me@corp.com'}
    assert len(hit['recipients']) == 4

    hit2 = store.cc_from_text('把报告发给丰华，抄送李娜、王五')
    assert hit2['status'] == 'ok' and hit2['scope'] == 'specific'
    assert set(hit2['emails']) == {'lina@corp.com', 'wangwu@corp.com'}

    hit3 = store.cc_from_text('把报告发给丰华，抄送我')
    assert hit3['status'] == 'none'
    emails, _, err = store.resolve_cc_emails('所有人')
    assert not err and len(emails) == 4
    assert store.cc_from_text('把报告发给丰华')['status'] == 'none'


def test_agent_send_email_cc_all_sets_cc_header_and_reports_count(store, monkeypatch):
    store.add_contact('张伟', 'zhangwei@corp.com')
    store.add_contact('李娜', 'lina@corp.com')
    store.add_contact('王五', 'wangwu@corp.com')
    from services import mail_transport
    from services.agent_engine import ExecutionContext, tool_registry
    from services.agent_tools import register_builtin_tools
    monkeypatch.setattr(mail_transport, 'outlook_ready', lambda: True)
    monkeypatch.setattr(mail_transport, 'smtp_ready', lambda cfg: False)
    sent = {}

    def fake_send(msg, recipients=None, cfg=None, timeout=25):
        sent['to'] = msg['To']
        sent['cc'] = msg.get('Cc')
        sent['recipients'] = recipients
        return {'ok': True, 'channel': 'outlook', 'message': 'ok', 'cc': 'me@corp.com'}

    monkeypatch.setattr(mail_transport, 'send_mail', fake_send)
    register_builtin_tools()
    ctx = ExecutionContext(agent_id='agent_cc', task='test')
    ctx.data['user_id'] = 1
    res = tool_registry.get('send_email').handler(
        {'to': '张伟', 'cc': '通讯录中的所有人', 'subject': 'S', 'body': 'B'}, ctx)
    assert res.get('sent') is True
    assert sent['to'] == 'zhangwei@corp.com'
    assert set(sent['cc'].split(', ')) == {'lina@corp.com', 'wangwu@corp.com'}
    assert res['cc_count'] == 2
    assert 'lina@corp.com' in res['cc_resolved'][0]


def test_confirm_details_shows_explicit_cc_and_self_cc(store, monkeypatch):
    from services import mail_transport, unified_agent as ua
    monkeypatch.setattr(mail_transport, 'self_cc_address', lambda: 'me@corp.com')
    text = ua._format_confirm_details('send_email', {
        'source_note': '按定时任务生成',
        'to': 'yangfh@corp.com', 'to_resolved': ['杨丰华（yangfh@corp.com）'],
        'cc': 'lina@corp.com, wangwu@corp.com',
        'cc_resolved': ['李娜（lina@corp.com）', '王五（wangwu@corp.com）'],
        'subject': 'S', 'body': 'B'})
    assert '收件人：杨丰华（yangfh@corp.com）' in text
    assert '抄送：李娜（lina@corp.com）；王五（wangwu@corp.com）；me@corp.com（自动抄送你本人）' in text

    text2 = ua._format_confirm_details('send_email', {
        'to': 'a@x.com', 'to_resolved': ['a@x.com'],
        'cc': 'me@corp.com', 'cc_resolved': ['我（me@corp.com）'],
        'subject': 'S', 'body': 'B'})
    assert text2.count('me@corp.com') == 1 and '自动抄送你本人' not in text2


def test_normalize_action_args_adds_cc_from_user_task(store):
    store.add_contact('张伟', 'zhangwei@corp.com')
    store.add_contact('李娜', 'lina@corp.com')
    store.add_contact('王五', 'wangwu@corp.com')
    from services import unified_agent as ua
    from services.agent_engine import ExecutionContext
    ctx = ExecutionContext(agent_id='norm', task='把报告发给张伟，抄送通讯录中的所有人')
    ctx.data['user_id'] = 1
    out = ua._normalize_action_args('send_email', {'to': '张伟', 'subject': 'S', 'body': 'B'}, ctx, '')
    assert out['to'] == 'zhangwei@corp.com'
    # 收件人张伟不重复进抄送，其余联系人都进
    assert set(x.strip() for x in out['cc'].split(',')) == {'lina@corp.com', 'wangwu@corp.com'}
    assert len(out['cc_resolved']) == 2


def test_scheduler_email_sets_cc_header(monkeypatch):
    from services import scheduler as sch, mail_transport
    monkeypatch.setattr(mail_transport, 'outlook_ready', lambda: True)
    captured = {}

    def fake_outlook(msg, cfg=None):
        captured['to'] = msg.get('To')
        captured['cc'] = msg.get('Cc')
        return True, '已通过本机 Outlook 发送'

    monkeypatch.setattr(mail_transport, 'send_via_outlook', fake_outlook)
    ok, msg = sch._send_scheduler_email(
        ['yangfh@corp.com'], 'S', '<p>x</p>', cc_emails=['lina@corp.com', 'wangwu@corp.com'])
    assert ok is True
    assert captured['to'] == 'yangfh@corp.com'
    assert captured['cc'] == 'lina@corp.com, wangwu@corp.com'