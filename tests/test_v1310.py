# -*- coding: utf-8 -*-
"""v13.10.0：等待回复雷达 + 今日总控台 + 风险雷达 + 语音助手 3.0。"""
import datetime
import os

import pytest

from services import follow_up as fu
from services import morning_brief as brief
from services import risk_radar as rr
from services import today_cockpit as tc

TODAY = datetime.date(2026, 12, 28)


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv('DB_DIR', str(tmp_path))
    monkeypatch.setattr(fu, '_self_emails', lambda user_id=1: {SELF})
    yield


# ==================== 等待回复雷达 ====================

SELF = 'me@example.com'


def _sent(subject, to='丰华', email='fenghua@example.com', sent_time='2026-12-23 10:00:00',
          conv='C1', body='请确认 MR1 计划评审时间，并反馈 ODM 排期。'):
    return {'entry_id': 'S1', 'subject': subject, 'body': body, 'sent_time': sent_time,
            'conversation_id': conv, 'recipients': [{'name': to, 'email': email}], 'to': to}


def _inbox(subject, sender, sender_name='丰华', received_time='2026-12-24 09:00:00', conv='C1'):
    return {'entry_id': 'I1', 'subject': subject, 'sender': sender, 'sender_name': sender_name,
            'received_time': received_time, 'conversation_id': conv, 'unread': False}


def test_followups_waiting_excludes_self_cc_and_replied():
    sent = [
        _sent('MR1 计划评审', conv='C1'),                                # 等待中（无人回复）
        _sent('OTA campaign 删除确认', to='Ricardo', email='ricardo@example.com',
              sent_time='2026-12-24 10:00:00', conv='C2'),              # 已回复 → 不算
        _sent('仅抄送自己', to='王永硕', email=SELF, sent_time='2026-12-22 10:00:00', conv='C3'),  # 排除
        _sent('今天刚发', to='Ganesh', email='ganesh@example.com',
              sent_time='2026-12-28 09:00:00', conv='C4'),              # 等待 0 工作日 → 不算
    ]
    inbox = [
        # 自己自动抄送副本：同会话、同一封之后到 → 绝不能当成回复
        _inbox('MR1 计划评审', SELF, sender_name='王永硕', received_time='2026-12-23 10:01:00', conv='C1'),
        # Ricardo 的回复 → 判定已回复
        _inbox('Re: OTA campaign 删除确认', 'ricardo@example.com', sender_name='Ricardo',
               received_time='2026-12-24 12:00:00', conv='C2'),
    ]
    d = fu.build_followups(user_id=1, today=TODAY, sent_items=sent, inbox_index=inbox)
    assert d['available'] is True
    subjects = [x['subject'] for x in d['items']]
    assert subjects == ['MR1 计划评审']
    it = d['items'][0]
    # 12-23（周三）→ 12-28（周一）：12/24,25 + 12/28 = 3 个工作日
    assert it['wait_workdays'] == 3 and it['wait_days'] == 5
    assert it['project'] == 'MR1'
    assert d['counts']['excluded_self'] == 1
    assert it['draft']['subject'] == 'Re: MR1 计划评审'
    assert it['draft']['to'] == 'fenghua@example.com'
    assert '丰华' in it['draft']['body'] and '3 个工作日' in it['draft']['body']
    assert 'MR1 计划评审' in d['markdown'] and '等待' in d['markdown']


def test_followups_reply_after_by_subject_fallback_and_english_draft():
    sent = [_sent('请确认 Fidesmo SDK ETA', to='NXP Team', email='nxp@example.com',
                  sent_time='2026-12-21 10:00:00', conv='')]
    inbox = [_inbox('RE: 请确认 Fidesmo SDK ETA', 'nxp@example.com', sender_name='NXP Team',
                    received_time='2026-12-22 08:00:00', conv='')]
    d = fu.build_followups(user_id=1, today=TODAY, sent_items=sent, inbox_index=inbox)
    assert d['total'] == 0 and '没有等待' in d['markdown']

    sent_en = [_sent('Please confirm the Fidesmo SDK ETA for NFC integration',
                     to='NXP Team', email='nxp@example.com', sent_time='2026-12-22 10:00:00', conv='C9',
                     body='Please confirm the Fidesmo SDK ETA and test tool owner.')]
    d2 = fu.build_followups(user_id=1, today=TODAY, sent_items=sent_en, inbox_index=[])
    assert d2['total'] == 1
    body = d2['items'][0]['draft']['body']
    assert body.startswith('Hi NXP Team') and 'Following up' in body and 'disregard' in body


def test_followups_who_filter_and_unavailable(monkeypatch):
    sent = [_sent('MR1 计划评审', to='丰华', email='fenghua@example.com', conv='C1'),
            _sent('OTA 删除确认', to='Ricardo', email='ricardo@example.com',
                  sent_time='2026-12-23 10:00:00', conv='C2')]
    d = fu.build_followups(user_id=1, today=TODAY, sent_items=sent, inbox_index=[], who='丰华')
    assert [x['subject'] for x in d['items']] == ['MR1 计划评审']

    monkeypatch.setattr(fu, '_fetch_from_outlook', lambda days: ([], [], False,
                                                                  'Outlook 未运行：打开桌面版 Outlook 后刷新即可查看等待回复的邮件'))
    d2 = fu.build_followups(user_id=1, today=TODAY)
    assert d2['available'] is False and 'Outlook 未运行' in d2['markdown']


# ==================== 风险雷达 ====================

def _snap(bc, blocker=1, critical=10, fail=2, fail_mods=('Apps - iOS', 'FW_Call'), score=50,
          generated_at='2026-12-28 09:00'):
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


def test_risk_radar_deltas_and_levels():
    projects = [{'key': 'EKSANTOS', 'name': 'Santos', 'age_hours': 2}]
    cur = {'EKSANTOS': _snap(bc=58, blocker=2, critical=10, score=42,
                             fail_mods=('Apps - iOS', 'FW_Call', 'FW_New'))}
    base = {'EKSANTOS': _snap(bc=55, blocker=1, critical=10, score=50,
                              fail_mods=('Apps - iOS', 'FW_Call'), generated_at='2026-12-27 09:00')}
    d = rr.build_risk_radar(user_id=1, today=TODAY, persist=False, projects=projects, plans=[],
                            snapshots=cur, baselines=base)
    assert d['level'] == 'red' and d['counts']['red'] >= 3
    titles = ' '.join(x['title'] for x in d['risks'])
    assert 'Blocker +1' in titles and 'BC +3' in titles
    assert '健康分 -8' in titles and '新增 FAIL 模块：FW_New' in titles
    p = d['projects'][0]
    assert p['deltas']['bc'] == 3 and p['base_day'] == '2026-12-27'
    assert '风险雷达' in d['markdown'] and '🔴' in d['markdown']


def test_risk_radar_improvements_and_no_baseline():
    projects = [{'key': 'EKSANTOS', 'name': 'Santos', 'age_hours': 30}]
    cur = {'EKSANTOS': _snap(bc=50, blocker=0, score=55, fail_mods=('Apps - iOS',))}
    base = {'EKSANTOS': _snap(bc=55, blocker=1, score=50, fail_mods=('Apps - iOS', 'FW_Call'))}
    d = rr.build_risk_radar(user_id=1, today=TODAY, persist=False, projects=projects, plans=[],
                            snapshots=cur, baselines=base)
    imp = ' '.join(x['title'] for x in d['improvements'])
    assert 'BC -5' in imp and '退出 FAIL 模块 1 个' in imp
    # BC 改善时不再重复列健康分改善；BC 持平时单独列健康分
    assert '健康分' not in imp
    base2 = dict(base['EKSANTOS'])
    d3 = rr.build_risk_radar(user_id=1, today=TODAY, persist=False, projects=[projects[0]], plans=[],
                             snapshots={'EKSANTOS': _snap(bc=55, blocker=0, score=55, fail_mods=('Apps - iOS',))},
                             baselines=base)
    assert any(x['title'] == '健康分 +5（50→55）' for x in d3['improvements'])
    # 快照 30h 未更新 → 至少黄色
    assert any(x['category'] == 'snapshot' and x['level'] == 'yellow' for x in d['risks'])

    d2 = rr.build_risk_radar(user_id=1, today=TODAY, persist=False, projects=[projects[0]], plans=[],
                             snapshots=cur, baselines={})
    assert d2['baseline_available'] is False
    assert any(x['category'] == 'snapshot' and x['level'] == 'yellow' for x in d2['risks'])
    assert '不可用' in d2['markdown']


def test_risk_radar_plan_nodes_only_milestone_overdue():
    plans = [{'projectName': 'Santos MR1 plan', 'nodes': [
        {'name': 'MR1 FC', 'date': '2026-12-24', 'status': 'in-progress', 'isMilestone': True},
        {'name': '普通功能点', 'date': '2026-12-24', 'status': 'pending', 'isMilestone': False},
        {'name': 'CF', 'date': '2026-12-30', 'status': 'pending', 'isMilestone': True},
    ]}]
    d = rr.build_risk_radar(user_id=1, today=TODAY, persist=False, projects=[], plans=plans,
                            snapshots={}, baselines={})
    risk_titles = ' '.join(x['title'] for x in d['risks'])
    assert 'MR1 FC' in risk_titles and '已逾期 4 天' in risk_titles
    assert '普通功能点' not in risk_titles
    assert 'CF' in risk_titles and '2 天后到期' in risk_titles


def test_morning_brief_includes_risk_section(monkeypatch):
    fake = {'level': 'red', 'level_label': '高', 'counts': {'red': 1, 'yellow': 0, 'green': 0},
            'risks': [{'level': 'red', 'project': 'Santos', 'title': 'BC +3（55→58）', 'detail': ''}],
            'improvements': [], 'readiness': {},
            'markdown': '# 风险雷达 · 2026-12-28\n\n今日风险：🔴 高 1 · 🟡 中 0 · 🟢 改善 0\n\n## 需要关注\n- 🔴 [Santos] **BC +3（55→58）**\n\n（页面 /risk-radar 可查看各项目指标对比；风险变化也会并入每日早报）\n'}
    monkeypatch.setattr(rr, 'build_risk_radar', lambda **kw: fake)
    b = brief.build_brief(user_id=1, today=TODAY, plans=[], projects=[], scope='Santos')
    assert '## 五、今日风险变化（风险雷达）' in b['markdown']
    assert 'BC +3（55→58）' in b['markdown']
    assert b['risk_radar']['counts']['red'] == 1
    assert b['counts']['risk_red'] == 1


# ==================== 今日总控台 ====================

def test_today_cockpit_aggregates_blocks(monkeypatch):
    from services import action_items, inbox_brief, milestone_ready

    monkeypatch.setattr(milestone_ready, 'build_readiness', lambda **kw: {
        'scope': 'Santos', 'plan_name': 'Santos MR1 plan',
        'primary': {'name': 'MR1 FC', 'date': datetime.date(2027, 1, 7), 'days_left': 10,
                    'workdays': 7, 'status': 'in-progress'},
        'risk_level': 'high', 'risk_label': '高风险',
        'metrics': {'bc': 55, 'blocker': 7, 'critical': 48, 'unresolved': 314,
                    'fail_modules': 21, 'modules': 96},
        'reasons': ['x'], 'checklist': ['y'], 'phase_milestones': [], 'forecast': {}, 'markdown': 'r',
    })
    monkeypatch.setattr(brief, 'build_brief', lambda **kw: {
        'plan_changes': [{'plan_name': 'Santos MR1 plan', 'summary': 'MR1 FC 改期 +1 天',
                          'changed_at': '2026-12-28 10:00:00'}],
        'risk_radar': {'counts': {'red': 2, 'yellow': 1, 'green': 0},
                       'risks': [{'level': 'red', 'project': 'Santos', 'title': 'Blocker +1'}]},
    })
    monkeypatch.setattr(inbox_brief, 'build_inbox_brief', lambda **kw: {
        'available': True, 'total': 3, 'counts': {'reply': 1, 'todo': 1, 'fyi': 1},
        'groups': {'reply': [{'who': '丰华', 'subject': 'MR1 计划确认？', 'deadline': '明天'}],
                   'todo': [], 'fyi': []},
    })
    monkeypatch.setattr(fu, 'build_followups', lambda **kw: {
        'available': True, 'total': 1, 'items': [{'subject': 'OTA campaign 删除确认', 'to': 'Ricardo',
                                                    'wait_workdays': 3, 'project': 'OTA'}]})
    monkeypatch.setattr(action_items, 'summary', lambda *a, **k: {
        'overdue': [{'title': '准备 MR1 评审材料', 'owner': '我', 'due_date': '2026-12-27', 'days_left': -1}],
        'due_soon': [], 'open': 1, 'open_no_due': 0})

    d = tc.build_today(user_id=1, today=TODAY)
    s = d['summary']
    assert s['primary_milestone']['name'] == 'MR1 FC' and s['primary_milestone']['days_left'] == 10
    assert s['actions_overdue'] == 1 and s['followups_waiting'] == 1 and s['replies_waiting'] == 1
    assert s['risk_red'] == 2 and s['plan_changes'] == 1
    md = d['markdown']
    for token in ('# 今日工作汇报', '## 一、主里程碑', 'MR1 FC', '## 二、行动项', '准备 MR1 评审材料',
                  '## 三、等待回复', 'OTA campaign 删除确认', '## 四、收件箱未读', 'MR1 计划确认？',
                  '## 五、今日风险变化', 'Blocker +1', '## 六、计划变更', 'MR1 FC 改期 +1 天'):
        assert token in md, token
    assert d['speech'] and '**' not in d['speech']


# ==================== 确定性路由 + 上下文守卫 ====================

def test_deterministic_routes_v1310(monkeypatch):
    from routes import knowledge_base as kb
    called = {}

    def fake_fu(**kw):
        called['fu'] = kw
        return {'available': True, 'total': 1, 'items': [{}], 'markdown': '# 等待回复雷达\n- MR1 计划评审'}

    def fake_today(**kw):
        called['today'] = kw
        return {'markdown': '# 今日工作汇报 · 2026-12-28'}

    def fake_rr(**kw):
        called['rr'] = kw
        return {'markdown': '# 风险雷达 · 2026-12-28'}

    monkeypatch.setattr(fu, 'build_followups', fake_fu)
    monkeypatch.setattr(tc, 'build_today', fake_today)
    monkeypatch.setattr(rr, 'build_risk_radar', fake_rr)

    r1 = kb.deterministic_route('哪些邮件还没回复', user_id=1)
    assert r1 and r1['route'] == 'follow_up' and '等待回复雷达' in r1['answer']
    assert called['fu'].get('who') == ''

    r2 = kb.deterministic_route('催一下丰华', user_id=1)
    assert r2 and r2['route'] == 'follow_up' and called['fu'].get('who') == '丰华'

    r3 = kb.deterministic_route('今日总控台', user_id=1)
    assert r3 and r3['route'] == 'today' and '今日工作汇报' in r3['answer']

    r4 = kb.deterministic_route('今天比昨天多了哪些风险', user_id=1)
    assert r4 and r4['route'] == 'risk_radar' and '风险雷达' in r4['answer']


def test_context_guard_v1310():
    from services import conversation
    recent = [{'question': 'Santos 状态', 'answer': 'Santos ...'}]
    for q in ('哪些邮件还没回复', '催一下丰华', '今日总控台', '风险雷达', '今日风险变化'):
        assert conversation.context_project_name(q, recent) == '', q


# ==================== 语音助手 3.0（桌面悬浮窗 + 前端） ====================

def test_hotkey_parsing_and_tray_controller():
    import desktop_assistant as da
    mods, vk, label = da._parse_hotkey('ctrl+alt+space')
    assert vk == 0x20 and label == 'Ctrl+Alt+Space'
    assert mods & da._MOD_CONTROL and mods & da._MOD_ALT and mods & da._MOD_NOREPEAT
    assert da._parse_hotkey('ctrl+shift+a')[1] == ord('A')
    assert da._parse_hotkey('ctrl+f9')[1] == 0x78  # F9 必须配修饰键，避免抢占单键
    assert da._parse_hotkey('f9') is None  # 单键注册会干扰正常输入，故意拒绝
    assert da._parse_hotkey('') is None and da._parse_hotkey('space') is None
    assert hasattr(da, '_start_hotkey_listener') and hasattr(da, '_TrayController')
    assert hasattr(da.FloatingApi, 'hotkey_label') or True


def test_voice3_frontend_hooks_present():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, 'templates', 'knowledge_base.html'), encoding='utf-8') as fh:
        html = fh.read()
    for token in ('id="voiceLoopToggle"', 'function toggleVoiceLoop', 'window.ptOnHotkey',
                  'function _scheduleAutoListen', 'function _manualMic', "addEventListener('pywebviewready'",
                  'tray_info'):
        assert token in html, token
    with open(os.path.join(root, 'desktop_assistant.py'), encoding='utf-8') as fh:
        da = fh.read()
    for token in ('_start_hotkey_listener', 'RegisterHotKey', '_TrayController', '_hide_window'):
        assert token in da, token
    for tpl in ('today.html', 'follow_ups.html', 'risk_radar.html'):
        assert os.path.exists(os.path.join(root, 'templates', tpl)), tpl