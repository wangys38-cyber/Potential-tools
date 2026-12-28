# -*- coding: utf-8 -*-
"""v13.11.0：缓存提速 + 沟通画像 + 风险雷达趋势/周度复盘 + 今日汇报定时推送。"""
import datetime
import json
import os

import pytest

from services import follow_up as fu
from services import mail_transport as mt
from services import risk_radar as rr
from services import today_cockpit as tc

TODAY = datetime.date(2026, 12, 28)
SELF = 'me@example.com'


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv('DB_DIR', str(tmp_path))
    monkeypatch.setattr(fu, '_self_emails', lambda user_id=1: {SELF})
    fu._MAIL_CACHE.update({'ts': 0.0, 'days': 0, 'sent': [], 'inbox': [],
                           'available': False, 'reason': '', 'ttl': fu._MAIL_CACHE_TTL,
                           'disk_checked': True})
    tc.invalidate_today_cache()
    yield


def _sent(subject, to='丰华', email='fenghua@example.com', sent_time='2026-12-23 10:00:00',
          conv='C1', entry_id='S1'):
    return {'entry_id': entry_id, 'subject': subject, 'body': '请确认排期', 'sent_time': sent_time,
            'conversation_id': conv, 'recipients': [{'name': to, 'email': email}], 'to': to}


def _inbox(subject, sender, sender_name='丰华', received_time='2026-12-24 09:00:00', conv='C1',
           entry_id='I1'):
    return {'entry_id': entry_id, 'subject': subject, 'sender': sender, 'sender_name': sender_name,
            'received_time': received_time, 'conversation_id': conv, 'unread': False}


# ==================== P0-1 Outlook 索引缓存 ====================

def test_mail_cache_hits_once_and_rescans_on_expand(monkeypatch):
    calls = []

    def fake_scan(days):
        calls.append(days)
        return ([_sent('A')], [_inbox('Re: A', 'fenghua@example.com')], True, '')

    monkeypatch.setattr(fu, '_scan_outlook', fake_scan)
    s1, i1, ok1, _ = fu._fetch_from_outlook(14)
    s2, i2, ok2, _ = fu._fetch_from_outlook(14)
    s3, i3, ok3, _ = fu._fetch_from_outlook(7)   # 缓存覆盖 14 天，7 天直接命中
    assert calls == [14] and ok1 and ok2 and ok3 and len(s1) == 1 and len(i2) == 1 and len(s3) == 1
    fu._fetch_from_outlook(30)                   # 需要更长时间窗 → 重新扫描
    assert calls == [14, 30]
    assert os.path.exists(fu._cache_file())


def test_mail_cache_invalidate_and_disk_reload(monkeypatch):
    calls = []

    def fake_scan(days):
        calls.append(days)
        return ([_sent('A')], [], True, '')

    monkeypatch.setattr(fu, '_scan_outlook', fake_scan)
    fu._fetch_from_outlook(14)
    assert calls == [14]
    # 模拟进程重启：内存清空、disk_checked=False → 从磁盘恢复，不再扫描
    fu._MAIL_CACHE.update({'ts': 0.0, 'days': 0, 'sent': [], 'inbox': [], 'available': False,
                           'reason': '', 'ttl': fu._MAIL_CACHE_TTL, 'disk_checked': False})
    s, _, ok, _ = fu._fetch_from_outlook(14)
    assert ok and len(s) == 1 and calls == [14]
    # 失效后强制重扫，磁盘缓存文件被删除
    fu.invalidate_mail_cache()
    assert not os.path.exists(fu._cache_file())
    fu._fetch_from_outlook(14)
    assert calls == [14, 14]


def test_mail_cache_unavailable_short_ttl(monkeypatch):
    calls = []

    def fake_scan(days):
        calls.append(days)
        return ([], [], False, '未检测到 Outlook')

    monkeypatch.setattr(fu, '_scan_outlook', fake_scan)
    _, _, ok1, reason = fu._fetch_from_outlook(14)
    _, _, ok2, _ = fu._fetch_from_outlook(14)
    assert not ok1 and 'Outlook' in reason and calls == [14]
    assert not ok2 and calls == [14]             # 15s 内的失败结果也命中缓存
    fu._MAIL_CACHE['ts'] -= fu._MAIL_CACHE_TTL_DOWN + 1
    fu._fetch_from_outlook(14)
    assert calls == [14, 14]


def test_after_mail_sent_invalidates_caches(monkeypatch):
    warm = {}
    monkeypatch.setattr(tc, 'warm_today_cache', lambda **kw: warm.update(kw) or False)
    fu._MAIL_CACHE['ts'] = 123.0
    tc._TODAY_CACHE[(1, '2026-12-28')] = {'ts': 9999999999.0, 'ttl': 60, 'data': {}}
    mt._after_mail_sent()
    assert fu._MAIL_CACHE['ts'] == 0.0
    assert (1, '2026-12-28') not in tc._TODAY_CACHE


# ==================== P0-1 总控台缓存 ====================

def test_today_cache_hit_and_refresh(monkeypatch):
    calls = {'n': 0}

    def fake_brief(**kw):
        calls['n'] += 1
        return {'risk_radar': {'counts': {'red': 1, 'yellow': 2}}, 'plan_changes': []}

    monkeypatch.setattr('services.morning_brief.build_brief', fake_brief)
    monkeypatch.setattr('services.milestone_ready.build_readiness', lambda **kw: {})
    monkeypatch.setattr('services.inbox_brief.build_inbox_brief', lambda **kw: {})
    monkeypatch.setattr('services.follow_up.build_followups', lambda **kw: {})
    monkeypatch.setattr('services.action_items.summary', lambda *a, **kw: {})

    d1 = tc.build_today(user_id=1, today=TODAY)
    d2 = tc.build_today(user_id=1, today=TODAY)
    assert calls['n'] == 1 and not d1.get('cached') and d2.get('cached') is True
    assert d2['summary']['risk_red'] == 1
    d3 = tc.build_today(user_id=1, today=TODAY, refresh=True)
    assert calls['n'] == 2 and not d3.get('cached')
    d4 = tc.build_today(user_id=1, today=TODAY, use_cache=False)
    assert calls['n'] == 3 and not d4.get('cached')
    tc.invalidate_today_cache()
    tc.build_today(user_id=1, today=TODAY)
    assert calls['n'] == 4


def test_today_cache_partial_short_ttl(monkeypatch):
    calls = {'n': 0}

    def fake_brief(**kw):
        calls['n'] += 1
        return {}

    monkeypatch.setattr('services.morning_brief.build_brief', fake_brief)
    monkeypatch.setattr('services.milestone_ready.build_readiness', lambda **kw: {})
    monkeypatch.setattr('services.inbox_brief.build_inbox_brief', lambda **kw: {})
    monkeypatch.setattr('services.follow_up.build_followups', lambda **kw: {'available': False})
    monkeypatch.setattr('services.action_items.summary', lambda *a, **kw: {})

    tc.build_today(user_id=1, today=TODAY)
    key = (1, TODAY.strftime('%Y-%m-%d'))
    # Outlook 不可用 → TTL 退化为 15 秒
    assert tc._TODAY_CACHE[key]['ttl'] == tc._TODAY_TTL_PARTIAL
    tc._TODAY_CACHE[key]['ts'] -= tc._TODAY_TTL_PARTIAL + 1
    tc.build_today(user_id=1, today=TODAY)
    assert calls['n'] == 2


# ==================== P1-3 沟通画像 ====================

def test_contact_profiles_stats():
    sent = [
        _sent('MR1 计划评审', sent_time='2026-12-23 10:00:00', conv='C1', entry_id='S1'),
        _sent('OTA 确认', sent_time='2026-12-24 10:00:00', conv='C2', entry_id='S2'),
        _sent('周报抄送', to='王永硕', email=SELF, conv='C3', entry_id='S3'),
    ]
    inbox = [
        _inbox('Re: MR1 计划评审', 'fenghua@example.com', received_time='2026-12-23 12:00:00',
               conv='C1', entry_id='I1'),                       # 2 小时回复
        _inbox('MR1 计划评审', SELF, sender_name='王永硕', received_time='2026-12-23 10:01:00',
               conv='C1', entry_id='I2'),                       # 自己的抄送副本不算回复
    ]
    d = fu.build_contact_profiles(user_id=1, today=TODAY, sent_items=sent, inbox_index=inbox,
                                  self_emails={SELF})
    assert d['available'] and d['total'] == 1
    p = d['profiles'][0]
    assert p['name'] == '丰华' and p['email'] == 'fenghua@example.com'
    assert p['sent_count'] == 2 and p['replied'] == 1 and p['waiting'] == 1
    assert abs(p['avg_reply_hours'] - 2.0) < 0.01
    assert p['reply_rate'] == 0.5
    assert '丰华' in d['markdown'] and '沟通画像' in d['markdown']
    # who 过滤
    d2 = fu.build_contact_profiles(user_id=1, today=TODAY, sent_items=sent, inbox_index=inbox,
                                   self_emails={SELF}, who='丰华')
    assert d2['total'] == 1
    d3 = fu.build_contact_profiles(user_id=1, today=TODAY, sent_items=sent, inbox_index=inbox,
                                   self_emails={SELF}, who='不存在的人')
    assert d3['total'] == 0
    # build_followups 一并返回 contacts
    fu_out = fu.build_followups(user_id=1, today=TODAY, sent_items=sent, inbox_index=inbox)
    assert fu_out['contacts']['total'] == 1


def test_contact_profile_route(monkeypatch):
    from routes import knowledge_base as kb
    called = {}

    def fake_profiles(**kw):
        called.update(kw)
        return {'available': True, 'total': 1, 'profiles': [], 'markdown': '# 沟通画像\n- 丰华 回复率 50%'}

    monkeypatch.setattr(fu, 'build_contact_profiles', fake_profiles)
    r = kb.deterministic_route('谁经常不回邮件', user_id=1)
    assert r and r['route'] == 'contact_profile' and '沟通画像' in r['answer']
    assert called.get('who') == ''
    r2 = kb.deterministic_route('丰华平均多久回我', user_id=1)
    assert r2 and r2['route'] == 'contact_profile' and called.get('who') == '丰华'
    # 不劫持：普通催办仍是 follow_up
    monkeypatch.setattr(fu, 'build_followups', lambda **kw: {'available': True, 'total': 0,
                                                             'items': [], 'markdown': '# 等待回复雷达'})
    r3 = kb.deterministic_route('催一下丰华', user_id=1)
    assert r3 and r3['route'] == 'follow_up'


# ==================== P1-4 风险趋势 + 周度复盘 ====================

def _archive(day, red=2, yellow=3, bc=50, score=55, risks=None):
    root = rr._root_dir()
    os.makedirs(root, exist_ok=True)
    payload = {
        'day': day, 'generated_at': day + ' 08:00', 'level': 'red',
        'counts': {'red': red, 'yellow': yellow, 'green': 1},
        'risks': risks if risks is not None else [
            {'level': 'red', 'project': 'Santos', 'category': 'bc', 'title': 'BC +3（47→50）'},
            {'level': 'yellow', 'project': 'Santos', 'category': 'snapshot', 'title': '快照 30h 未更新'},
        ],
        'improvements': [],
        'projects': [{'key': 'EKSANTOS', 'name': 'Santos', 'level': 'red',
                      'metrics': {'bc': bc, 'blocker': 1, 'critical': 8, 'unresolved': 7,
                                  'fail': 1, 'score': score},
                      'items': [{'level': 'red', 'category': 'bc', 'title': 'BC +3'}]}],
        'readiness': {'scope': 'Arceau_lite', 'milestone': 'CP2 节点', 'level': 'red',
                      'risk_label': '高风险', 'days_left': 5},
    }
    with open(os.path.join(root, day + '.json'), 'w', encoding='utf-8') as fh:
        json.dump(payload, fh, ensure_ascii=False)
    return payload


def _snap(bc, blocker=1, critical=8, fail_mods=('FW_Call',), score=55,
          generated_at='2026-12-27 09:00'):
    mods = [{'module': m, 'fail': True, 'bc': 3} for m in fail_mods]
    mods.append({'module': 'FW_OK', 'fail': False, 'bc': 0})
    return {
        'project_key': 'EKSANTOS', 'generated_at': generated_at,
        'summary': {'total_unresolved': bc + critical + 5, 'blocker_unresolved': blocker},
        'unresolved_severity_counts': {'blocker': blocker, 'critical': critical, 'major': 3, 'minor': 1},
        'health': {'score': score, 'blocker_count': blocker,
                   'detail': {'unresolved': bc + critical + 5, 'bc': bc, 'fail': len(fail_mods),
                              'pass': 1, 'total': len(fail_mods) + 1}},
        'modules': mods,
    }


def test_risk_trend_saved_and_loaded():
    _archive('2026-12-26', red=3, yellow=2, bc=47, score=52)
    _archive('2026-12-27', red=2, yellow=4, bc=48, score=53)
    pts = rr.load_trend(14, TODAY, ensure_today=False)
    assert [p['day'] for p in pts] == ['2026-12-26', '2026-12-27']
    assert pts[0]['counts']['red'] == 3 and pts[0]['projects']['Santos']['bc'] == 47
    assert pts[0]['readiness']['milestone'] == 'CP2 节点'
    # build_risk_radar 末尾附带 trend，且今天作为最新一点出现
    projects = [{'key': 'EKSANTOS', 'name': 'Santos', 'age_hours': 2}]
    cur = {'EKSANTOS': _snap(bc=50, blocker=1, critical=8, score=55, fail_mods=('FW_Call',))}
    base = {'EKSANTOS': _snap(bc=48, blocker=1, critical=8, score=53, fail_mods=('FW_Call',))}
    d = rr.build_risk_radar(user_id=1, today=TODAY, persist=True, projects=projects, plans=[],
                            snapshots=cur, baselines=base)
    days = [p['day'] for p in d['trend']]
    assert days[-1] == '2026-12-28' and len(days) == 3
    assert d['trend'][-1]['projects']['Santos']['bc'] == 50


def test_weekly_review_markdown(monkeypatch):
    _archive('2026-12-22', red=4, yellow=2, bc=44, score=58)
    _archive('2026-12-25', red=3, yellow=3, bc=46, score=57)
    fake = {
        'counts': {'red': 2, 'yellow': 4, 'green': 1}, 'level': 'red',
        'projects': [{'key': 'EKSANTOS', 'name': 'Santos', 'level': 'red',
                      'metrics': {'bc': 50, 'blocker': 1, 'critical': 8, 'unresolved': 7,
                                  'fail': 1, 'score': 55},
                      'items': [{'level': 'red', 'category': 'bc', 'title': 'BC +3'}]}],
        'readiness': {'scope': 'Arceau_lite', 'milestone': 'CP2 节点', 'level': 'red',
                      'risk_label': '高风险', 'days_left': 5},
        'risks': [{'level': 'red', 'project': 'Santos', 'category': 'bc', 'title': 'BC +3（47→50）'},
                  {'level': 'yellow', 'project': 'Santos', 'category': 'snapshot', 'title': '快照 30h 未更新'}],
        'improvements': [],
    }
    monkeypatch.setattr(rr, 'build_risk_radar', lambda **kw: fake)
    out = rr.weekly_review(user_id=1, today=TODAY, days=7)
    md = out['markdown']
    assert out['available'] and out['records'] == 3       # 22、25 两日归档 + 今日
    for token in ('风险走势 · 近 7 天', '每日一览', '项目变化', '首尾对比', 'BC 总量 44 → 50',
                  '趋势判断', 'Santos', 'CP2 节点'):
        assert token in md, token
    assert '本周期质量指标整体走弱' in md
    # 单日数据也能正常出结果：换一天、新周期内只有 25 日一条归档 + 今日实时点
    fake['counts'] = {'red': 2, 'yellow': 4, 'green': 1}


def test_weekly_review_route(monkeypatch):
    from routes import knowledge_base as kb
    monkeypatch.setattr(rr, 'weekly_review', lambda **kw: {'markdown': '# 风险走势 · 近 7 天',
                                                           'days': kw.get('days', 7)})
    r = kb.deterministic_route('这周风险走势', user_id=1)
    assert r and r['route'] == 'weekly_review' and '风险走势' in r['answer']
    r2 = kb.deterministic_route('本周质量回顾', user_id=1)
    assert r2 and r2['route'] == 'weekly_review'
    r3 = kb.deterministic_route('看下两周的风险趋势', user_id=1)
    assert r3 and r3['route'] == 'weekly_review'
    # 不劫持：今日风险变化仍走 risk_radar
    monkeypatch.setattr(rr, 'build_risk_radar', lambda **kw: {'markdown': '# 风险雷达'})
    r4 = kb.deterministic_route('今天比昨天多了哪些风险', user_id=1)
    assert r4 and r4['route'] == 'risk_radar'


def test_context_guard_v1311():
    from services import conversation
    recent = [{'question': 'Santos 状态', 'answer': 'Santos ...'}]
    for q in ('谁经常不回邮件', '丰华平均多久回我', '这周风险走势', '本周质量回顾', '沟通画像'):
        assert conversation.context_project_name(q, recent) == '', q


# ==================== P0-2 今日汇报定时推送 ====================

def test_scheduler_today_cockpit_branch(tmp_path, monkeypatch):
    from services import scheduler as sc
    tasks_file = tmp_path / 'tasks.json'
    logs_file = tmp_path / 'logs.json'
    task = {'id': 't_today', 'name': '今日工作汇报', 'type': sc.TASK_TYPE_TODAY_COCKPIT,
            'project_key': '', 'owner_id': 1, 'email_recipients': [], 'enabled': True,
            'freq': 'daily', 'time': '08:45', 'run_count': 0}
    tasks_file.write_text(json.dumps([task], ensure_ascii=False), encoding='utf-8')
    monkeypatch.setattr(sc, 'TASKS_FILE', str(tasks_file))
    monkeypatch.setattr(sc, 'LOGS_FILE', str(logs_file))
    monkeypatch.setattr(tc, 'build_today', lambda **kw: {
        'markdown': '# 今日工作汇报 · 2026-12-28', 'cached': False,
        'summary': {'primary_milestone': {'scope': 'Arceau_lite', 'name': 'CP2 节点',
                                           'days_left': 5, 'risk_label': '高风险'},
                    'followups_waiting': 2, 'risk_red': 1, 'risk_yellow': 3}})
    res = sc._execute_task_once(task)
    assert res['status'] == 'success'
    assert res['report_content'].startswith('# 今日工作汇报')
    assert 'CP2 节点' in res['message'] and '剩余 5 天' in res['message']
    assert res['today_counts']['followups_waiting'] == 2
    assert sc.TASK_TYPE_TODAY_COCKPIT in sc._REPORT_TYPE_CN


def test_frontend_hooks_present():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, 'templates', 'follow_ups.html'), encoding='utf-8') as fh:
        fu_html = fh.read()
    for token in ('tabPeople', 'renderPeople', 'filterPerson', '按人（回复画像）'):
        assert token in fu_html, token
    with open(os.path.join(root, 'templates', 'risk_radar.html'), encoding='utf-8') as fh:
        rr_html = fh.read()
    for token in ('renderTrend', 'lineChart', 'btnWeekly', '/api/risk-radar/weekly', '近 14 天趋势'):
        assert token in rr_html, token
    with open(os.path.join(root, 'templates', 'scheduler.html'), encoding='utf-8') as fh:
        sc_html = fh.read()
    assert 'today_cockpit' in sc_html and '今日工作汇报' in sc_html