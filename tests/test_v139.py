# -*- coding: utf-8 -*-
"""v13.9.0：里程碑就绪度 + 收件箱简报 + 计划变更通知。"""
import datetime

import pytest

from services import inbox_brief as ib
from services import milestone_ready as mr
from services import morning_brief as brief
from services import plan_diff as pd

TODAY = datetime.date(2026, 12, 28)


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv('DB_DIR', str(tmp_path))
    yield


# ==================== 里程碑就绪度 ====================

def test_working_days_skips_weekend_and_new_year():
    # 2026-12-28（周一）→ 2027-01-07（周四）：12/29,30,31 + 1/4,5,6,7 = 7；1/1 元旦与周末不计
    assert mr.working_days_between(datetime.date(2026, 12, 28), datetime.date(2027, 1, 7)) == 7
    assert mr.working_days_between(datetime.date(2027, 1, 7), datetime.date(2027, 1, 7)) == 0
    assert mr.working_days_between(datetime.date(2027, 1, 9), datetime.date(2027, 1, 7)) == 0


def _fake_env(monkeypatch, bc=0, blocker=0, critical=0, unresolved=0, fail=0):
    summaries = [{'key': 'EKSANTOS', 'name': 'Santos', 'unresolved': unresolved,
                  'bc_unresolved': bc, 'fail_modules': fail, 'modules': 96,
                  'health_score': 44, 'age_hours': 3.6}]
    schedule = {
        'plan_id': 'pl_demo', 'plan_name': 'Santos MR1 plan', 'primary_label': 'MR1',
        'gate_date': datetime.date(2027, 1, 7),
        'primary': {'name': 'MR1 FC', 'category': 'MR1', 'date': datetime.date(2027, 1, 7),
                    'status': 'in-progress', 'index': 2},
        'phase_start': datetime.date(2026, 12, 15),
        'milestones': [
            {'name': 'MR1 start', 'category': 'MR1', 'date': datetime.date(2026, 12, 15), 'status': 'done', 'index': 1},
            {'name': 'MR1 FC', 'category': 'MR1', 'date': datetime.date(2027, 1, 7), 'status': 'in-progress', 'index': 2},
            {'name': 'DF', 'category': 'MR1', 'date': datetime.date(2027, 1, 8), 'status': 'pending', 'index': 3},
        ],
    }
    snap = {
        'generated_at': '2026-12-28 13:45',
        'stats': {'unresolved': unresolved, 'bc_unresolved': bc, 'fail': fail, 'modules': 96},
        'unresolved_severity_counts': {'blocker': blocker, 'critical': critical,
                                       'major': max(0, unresolved - bc), 'minor': 0},
        'unresolved_bc': (
            [{'id': 'EKSANTOS-1', 'title': 'crash on sleep', 'module': 'FW_MTTF', 'sev': 'blocker',
              'status': 'New', 'developer': 'dev', 'created': '2026-12-23 00:00:00'},
             {'id': 'EKSANTOS-2', 'title': 'iOS sync issue', 'module': 'Apps - iOS', 'sev': 'critical',
              'status': 'In Progress', 'developer': 'dev', 'created': '2026-12-24 00:00:00'}][:bc]
        ),
        'modules': [{'module': 'Apps - iOS', 'bc': 10, 'unresolved': 27, 'fail': True},
                    {'module': 'FW_MTTF', 'bc': 2, 'unresolved': 5, 'fail': False}],
    }
    from services import project_assistant as pa
    from services import plan_schedule, forecast
    monkeypatch.setattr(pa, 'list_snapshot_summaries', lambda: summaries)
    monkeypatch.setattr(pa, 'load_snapshot', lambda key: snap)
    monkeypatch.setattr(plan_schedule, 'get_plan_schedule', lambda *a, **k: schedule)
    monkeypatch.setattr(forecast, 'build', lambda key, **k: {
        'verdict': 'slip', 'text': '按近 7 天速度，MR1 FC 当天预计还剩 6 条（现 7 条）',
        'blocker': {'last': 7, 'predicted': 6, 'required_per_day': 0.7, 'current_per_day': 0.1},
        'bc': {'last': 55, 'predicted': 40.6, 'required_per_day': 5.5, 'current_per_day': 1.4},
    })
    return summaries, schedule, snap


def test_readiness_high_risk_with_blockers(monkeypatch):
    _fake_env(monkeypatch, bc=55, blocker=7, critical=48, unresolved=314, fail=21)
    d = mr.build_readiness('Santos', user_id=1, today=TODAY)
    assert d['primary']['name'] == 'MR1 FC'
    assert d['primary']['days_left'] == 10 and d['primary']['workdays'] == 7
    assert d['risk_level'] == 'high' and d['risk_label'] == '高风险'
    assert d['metrics']['bc'] == 55 and d['metrics']['blocker'] == 7
    assert d['metrics']['needed_per_workday'] == 44.9
    assert d['blockers'][0]['id'] == 'EKSANTOS-1' and d['blockers'][0]['severity'] == 'blocker'
    assert d['blockers'][1]['severity'] == 'critical'
    assert d['bc_by_module'][0]['module'] == 'Apps - iOS'
    md = d['markdown']
    assert '# 里程碑就绪度 · Santos · MR1 FC（2027-01-07）' in md
    assert '高风险' in md and '7 个工作日' in md and '需提速' not in md
    assert 'MR1 start' in md and '逾期 13 天' not in md  # 已完成节点不显示逾期
    assert '🎯' not in md
    assert '发送就绪度邮件' in md or '/milestone-ready' in md
    # 相邻节点 DF 紧随 FC：提示并行准备
    assert any('DF' in x and '并行准备' in x for x in d['checklist'])


def test_readiness_low_risk_and_no_plan(monkeypatch):
    _fake_env(monkeypatch, bc=0, blocker=0, critical=0, unresolved=0, fail=0)
    # 快照无 CR 时即使 forecast 返回 slip，也应为低风险
    d = mr.build_readiness('Santos', user_id=1, today=TODAY)
    assert d['risk_level'] == 'low' and d['risk_label'] == '低风险'
    assert d['checklist']

    from services import plan_schedule, project_assistant as pa
    monkeypatch.setattr(plan_schedule, 'get_plan_schedule', lambda *a, **k: None)
    monkeypatch.setattr(pa, 'list_snapshot_summaries', lambda: [])
    d2 = mr.build_readiness('不存在项目', user_id=1, today=TODAY)
    assert d2['primary'] is None and d2['risk_level'] == 'unknown'
    assert '没有匹配到' in d2['markdown']


def test_milestone_without_project_picks_matching_plan(monkeypatch):
    from services import project_assistant as pa
    from services import plan_schedule, forecast
    summaries = [
        {'key': 'EKARCEAULT', 'name': 'Arceau_lite', 'unresolved': 1, 'bc_unresolved': 0,
         'fail_modules': 0, 'modules': 1, 'health_score': 80, 'age_hours': 1},
        {'key': 'EKSANTOS', 'name': 'Santos', 'unresolved': 314, 'bc_unresolved': 55,
         'fail_modules': 21, 'modules': 96, 'health_score': 44, 'age_hours': 1},
    ]
    arl = {'plan_name': 'Feature Dev Plan', 'primary': {'name': 'CP2', 'category': 'CP2',
           'date': datetime.date(2027, 1, 2), 'status': 'pending', 'index': 3},
           'gate_date': datetime.date(2027, 1, 2),
           'milestones': [{'name': 'CP2', 'category': 'CP2', 'date': datetime.date(2027, 1, 2),
                           'status': 'pending', 'index': 3}]}
    sat = {'plan_name': 'Santos MR1 plan', 'primary': {'name': 'MR1 FC', 'category': 'MR1',
           'date': datetime.date(2027, 1, 7), 'status': 'in-progress', 'index': 2},
           'gate_date': datetime.date(2027, 1, 7),
           'milestones': [{'name': 'MR1 FC', 'category': 'MR1', 'date': datetime.date(2027, 1, 7),
                           'status': 'in-progress', 'index': 2}]}

    def fake_sched(*a, **k):
        return sat if str(k.get('project_key') or '').upper() == 'EKSANTOS' else arl

    monkeypatch.setattr(pa, 'list_snapshot_summaries', lambda: summaries)
    monkeypatch.setattr(pa, 'load_snapshot', lambda key: {'stats': {'unresolved': 314, 'bc_unresolved': 55,
                                                                    'fail': 21, 'modules': 96}})
    monkeypatch.setattr(plan_schedule, 'get_plan_schedule', fake_sched)
    monkeypatch.setattr(forecast, 'build', lambda key, **k: {'verdict': 'slip', 'text': 'x'})
    d = mr.build_readiness('', user_id=1, today=TODAY, milestone='MR1 FC')
    assert d['scope'] == 'Santos' and d['primary']['name'] == 'MR1 FC'
    assert d['primary']['date'] == '2027-01-07'


def test_primary_milestone_uses_workday_and_skips_done():
    plans = [{'projectName': 'Santos MR1 plan', 'nodes': [
        {'name': 'MR1 start', 'date': '2026-12-15', 'status': 'done', 'isMilestone': True},
        {'name': 'MR1 FC', 'date': '2027-01-07', 'status': 'in-progress', 'isMilestone': True},
        {'name': 'DF', 'date': '2027-01-08', 'status': 'pending', 'isMilestone': True},
    ]}]
    pms = brief.collect_primary_milestones(plans, TODAY, existing=[])
    assert len(pms) == 1 and pms[0]['node'] == 'MR1 FC' and pms[0]['workdays'] == 7
    b = brief.build_brief(user_id=1, today=TODAY, plans=plans,
                          projects=[], scope='santos', ahead_days=7)
    assert '🎯 主里程碑：**Santos MR1 plan** · MR1 FC（2027-01-07，还有 10 天 / 7 个工作日）' in b['markdown']
    assert b['primary_milestones'][0]['node'] == 'MR1 FC'


# ==================== 收件箱简报 ====================

def _mail(**kw):
    base = {'entry_id': 'E1', 'subject': 'Hello', 'body': 'Body text',
            'sender': 'zhang.san@example.com', 'sender_name': '张三',
            'received_time': '2026-12-28 09:12:00'}
    base.update(kw)
    return base


def test_explain_item_categories_and_tags():
    r = ib.explain_item(_mail(subject='Re: Santos MR1 FC 评审请确认', body='请确认 MR1 FC 是否按期，明天前反馈？'))
    assert r['category'] == 'reply' and r['category_label'] == '需回复'
    assert 'Santos' in r['tags'] and r['project'] == 'Santos'
    assert '明天' in r['deadline']
    assert '回复' in r['outlook_hint']

    t = ib.explain_item(_mail(subject='Arceau Lite 测试报告', body='请提交本周测试报告，截止 12月30日'))
    assert t['category'] == 'todo' and 'Arceau Lite' in t['tags'] and '12月30日' in t['deadline']

    f = ib.explain_item(_mail(sender='noreply@example.com', sender_name='Notification',
                             subject='Weekly digest', body='Unsubscribe here'))
    assert f['category'] == 'fyi' and f['is_auto'] is True

    plain = ib.explain_item(_mail(subject='FYI 团队周会纪要', body='纪要见附件'))
    assert plain['category'] == 'fyi'


def test_build_inbox_brief_injected_items_and_markdown():
    items = [
        _mail(entry_id='E1', subject='Santos 上线确认？', body='请确认 TestFlight 版本'),
        _mail(entry_id='E2', subject='请提交 MR1 计划', body='请今天提交'),
        _mail(entry_id='E3', sender='noreply@x.com', sender_name='Notification',
              subject='系统通知', body='自动发送'),
    ]
    d = ib.build_inbox_brief(user_id=1, today=TODAY, items=items)
    assert d['available'] is True and d['total'] == 3
    assert d['counts'] == {'reply': 1, 'todo': 1, 'fyi': 1}
    md = d['markdown']
    assert '未读邮件 **3 封**' in md
    assert '## 一、需要你回复（1 封）' in md
    assert '## 二、待办 / 需要行动（1 封）' in md
    assert '## 三、知会 / 可稍后处理（1 封）' in md
    assert 'Santos' in md
    assert ib.to_action_title({'subject': 'Re: FW: Santos 计划'}) == 'Santos 计划'
    assert len(ib.to_action_title({'subject': 'x' * 200})) <= 91


def test_inbox_brief_unavailable_and_empty(monkeypatch):
    monkeypatch.setattr(ib, '_fetch_unread', lambda limit: ([], False, 'Outlook 未运行：打开桌面版 Outlook 后刷新即可读取未读邮件'))
    d = ib.build_inbox_brief(user_id=1, today=TODAY)
    assert d['available'] is False and 'Outlook 未运行' in d['markdown']
    assert d['total'] == 0 and d['items'] == []

    d2 = ib.build_inbox_brief(user_id=1, today=TODAY, items=[])
    assert d2['available'] is True and '没有未读邮件' in d2['markdown']


# ==================== 计划变更通知 ====================

def _nodes_v1():
    return [
        {'name': 'MR1 Dev', 'date': '2027-01-10', 'status': 'in-progress', 'isMilestone': False},
        {'name': 'MR1 CF', 'date': '2027-01-22', 'status': 'pending', 'isMilestone': True},
        {'name': 'MR1 RRR', 'date': '2027-02-02', 'status': 'pending', 'isMilestone': True},
    ]


def _nodes_v2():
    return [
        {'name': 'MR1 Dev', 'date': '2027-01-10', 'status': 'done', 'isMilestone': False},
        {'name': 'MR1 CF', 'date': '2027-01-29', 'status': 'pending', 'isMilestone': True},
        {'name': 'MR1 RRR', 'date': '2027-02-02', 'status': 'pending', 'isMilestone': True},
        {'name': 'L10n SQR3A', 'date': '2027-01-20', 'status': 'pending', 'isMilestone': False},
    ]


def test_change_notice_with_and_without_changes(tmp_path):
    ts = datetime.datetime(2026, 12, 28, 10, 0).timestamp()
    pd.record_save(1, 'pl_santos', None, None, _nodes_v1(), ts - 60)
    pd.record_save(1, 'pl_santos', _nodes_v1(), ts - 60, _nodes_v2(), ts)
    n = pd.build_change_notice('pl_santos', 1, plan_name='Santos MR1 plan')
    assert n['has_changes'] is True
    assert n['subject'].startswith('[计划变更通知] Santos MR1 plan')
    md = n['markdown']
    assert '| MR1 CF | 2027-01-22 → 2027-01-29（+7 天） | 未开始 |' in md
    assert '| MR1 Dev |' in md and '进行中 → 已完成' in md
    assert '## 新增节点' in md and 'L10n SQR3A' in md
    assert 'Code Freeze' in md
    assert '各位好' in md and '谢谢' in md

    # 只有一个版本 / 无变化 → 明确提示不需要发送
    pd.record_save(1, 'pl_single', None, None, _nodes_v1(), ts)
    n2 = pd.build_change_notice('pl_single', 1, plan_name='Single')
    assert n2['has_changes'] is False and '不需要发送' in n2['markdown']


# ==================== 确定性路由 + 上下文守卫 ====================

def test_deterministic_routes(monkeypatch):
    from routes import knowledge_base as kb
    called = {}

    def fake_ready(**kw):
        called['ready'] = kw
        return {'primary': {'name': 'MR1 FC'}, 'markdown': '# 里程碑就绪度 · Santos · MR1 FC\n风险高'}

    def fake_inbox(**kw):
        called['inbox'] = kw
        return {'markdown': '# 收件箱简报\n- 未读 1 封'}

    monkeypatch.setattr(mr, 'build_readiness', fake_ready)
    monkeypatch.setattr(ib, 'build_inbox_brief', fake_inbox)
    r1 = kb.deterministic_route('MR1 FC 能按期吗', user_id=1)
    assert r1 and r1['route'] == 'milestone_ready' and 'MR1 FC' in r1['answer']
    assert called['ready']['project'] == '' and called['ready']['milestone'] == 'MR1 FC'

    r2 = kb.deterministic_route('Santos 里程碑就绪度', user_id=1)
    assert r2 and r2['route'] == 'milestone_ready' and called['ready']['project'] == 'santos'

    r3 = kb.deterministic_route('收件箱简报', user_id=1)
    assert r3 and r3['route'] == 'inbox_brief' and '未读 1 封' in r3['answer']

    r4 = kb.deterministic_route('把收件箱里的邮件发给丰华', user_id=1)
    assert not r4 or r4['route'] != 'inbox_brief'


def test_context_guard_does_not_inject_previous_project():
    from services import conversation
    recent = [{'question': 'Santos 状态', 'answer': 'Santos ...'}]
    assert conversation.context_project_name('收件箱简报', recent) == ''
    assert conversation.context_project_name('MR1 FC 能按期吗', recent) == ''
    assert conversation.context_project_name('Santos 里程碑就绪度', recent) == ''