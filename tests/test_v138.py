# -*- coding: utf-8 -*-
"""v13.8.0：计划变更 Diff + CR 审批助手 + 一页纸高管汇报 + 中英双语邮件。"""
import datetime

import pytest

from services import cr_approval as ca
from services import mail_bilingual as mb
from services import morning_brief as brief
from services import one_pager as op
from services import plan_diff as pd

TODAY = datetime.date(2026, 12, 28)


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv('DB_DIR', str(tmp_path))
    yield


# ==================== 计划变更 Diff ====================

def _nodes_v1():
    return [
        {'name': 'MR1 Dev', 'date': '2027-01-10', 'status': 'in-progress', 'isMilestone': False},
        {'name': 'MR1 CF', 'date': '2027-01-22', 'status': 'pending', 'isMilestone': True},
        {'name': 'MR1 RRR', 'date': '2027-02-02', 'status': 'pending', 'isMilestone': True},
    ]


def _nodes_v2():
    return [
        {'name': 'MR1 Dev', 'date': '2027-01-10', 'status': 'in-progress', 'isMilestone': False},
        {'name': 'MR1 CF', 'date': '2027-01-29', 'status': 'pending', 'isMilestone': True},
        {'name': 'MR1 RRR', 'date': '2027-02-02', 'status': 'pending', 'isMilestone': True},
        {'name': 'L10n SQR3A', 'date': '2027-01-20', 'status': 'pending', 'isMilestone': False},
    ]


def test_diff_nodes_detects_date_change_milestone_and_added():
    d = pd.diff_nodes(_nodes_v1(), _nodes_v2())
    assert d['has_changes'] is True
    assert d['counts'] == {'added': 1, 'removed': 0, 'changed': 1}
    ch = d['changed'][0]
    assert ch['name'] == 'MR1 CF'
    assert ch['old_date'] == '2027-01-22' and ch['new_date'] == '2027-01-29'
    assert ch['delta_days'] == 7
    assert ch['is_milestone'] is True
    assert d['added'][0]['name'] == 'L10n SQR3A'
    assert 'cf' in d['affected_flags']
    assert 'Code Freeze' in d['impact']
    assert 'MR1 CF' in d['summary'] and '+7 天' in d['summary']


def test_diff_nodes_no_change_and_removed():
    assert pd.diff_nodes(_nodes_v1(), _nodes_v1())['has_changes'] is False
    d = pd.diff_nodes(_nodes_v1(), _nodes_v1()[:2])
    assert d['counts']['removed'] == 1 and d['removed'][0]['name'] == 'MR1 RRR'


def test_record_save_backfills_old_and_dedupes():
    assert pd.record_save(1, 'pl_a', _nodes_v1(), 1000.0, _nodes_v1(), 1000.0) is False
    hist = pd.list_history('pl_a', 1)
    # 首次保存（旧版与新版一致）：补一条旧版快照即止，不重复记
    assert len(hist) == 1
    # 修改保存：版本 v1 已在历史里，只记新版 v2
    assert pd.record_save(1, 'pl_a', _nodes_v1(), hist[0]['saved_at'], _nodes_v2(), 2000.0) is True
    hist = pd.list_history('pl_a', 1)
    assert len(hist) == 2
    assert hist[0]['node_count'] == 4 and hist[1]['node_count'] == 3
    # 相同内容再保存不重复记
    assert pd.record_save(1, 'pl_a', _nodes_v2(), 2000.0, _nodes_v2(), 3000.0) is False
    assert len(pd.list_history('pl_a', 1)) == 2

    d = pd.latest_diff('pl_a', 1, plan_name='Santos MR1')
    assert d['has_changes'] is True and d['plan_name'] == 'Santos MR1'
    assert d['changed'][0]['name'] == 'MR1 CF'


def test_recent_changes_scope_and_brief_section():
    ts = datetime.datetime(2026, 12, 26, 10, 0).timestamp()
    prev_ts = ts - 3600
    pd.record_save(1, 'pl_santos', None, None, _nodes_v1(), prev_ts)
    pd.record_save(1, 'pl_santos', _nodes_v1(), prev_ts, _nodes_v2(), ts)
    pd.record_save(1, 'pl_arceau', None, None, _nodes_v1(), prev_ts)
    pd.record_save(1, 'pl_arceau', _nodes_v1(), prev_ts, _nodes_v1()[:2], ts)
    names = {'pl_santos': 'Santos MR1 plan', 'pl_arceau': 'Arceau Lite 计划'}
    all_ch = pd.recent_changes(1, days=7, today=TODAY, plan_names=names)
    assert len(all_ch) == 2
    only_s = pd.recent_changes(1, days=7, scope='santos', today=TODAY, plan_names=names)
    assert len(only_s) == 1 and only_s[0]['plan_name'] == 'Santos MR1 plan'
    md = pd.format_changes_markdown(all_ch)
    assert 'Santos MR1 plan' in md and 'Impact' not in md

    # 早报接入：计划变更小节出现，且标题序号正确
    b = brief.build_brief(user_id=1, today=TODAY, plans=[], projects=[], scope='santos')
    assert '## 三、计划变更' in b['markdown']
    assert '## 四、项目快照' in b['markdown']
    assert 'MR1 CF' in b['markdown']
    assert b['counts']['plan_changes'] == 1


# ==================== CR 审批助手 ====================

def test_extract_ids_order_and_dedupe():
    ids = ca.extract_ids('请审批 eksantos-10291、EKSANTOS-10425 和 EKSANTOS-10291')
    assert ids == ['EKSANTOS-10291', 'EKSANTOS-10425']
    assert ca.extract_ids('没有单号') == []


def _fake_issue(**kw):
    base = {'id': 'EKSANTOS-10291', 'title': 'Watch reboots during workout',
            'module': 'Stability', 'severity_raw': 'Critical', 'status': 'Open',
            'assignee': 'dev', 'created': '2026-12-26 10:00:00', 'resolved': '',
            'project_key': 'EKSANTOS', 'project_name': 'Santos', 'url': ''}
    base.update(kw)
    return base


def test_analyze_rules_new_blocker_vs_resolved_vs_major():
    it = ca._analyze(_fake_issue(), TODAY)
    assert it['is_new'] is True and it['kind'] == '新增'
    assert it['mr_block'] == '阻塞'
    assert '暂缓合入' in it['recommendation']
    assert '稳定性' in it['impacts']
    assert it['comment_zh'] and it['comment_en'].startswith('[CR Approval]')

    old = ca._analyze(_fake_issue(created='2026-10-01', status='Resolved', resolved='2026-11-01'), TODAY)
    assert old['is_new'] is False and old['resolved'] is True
    assert '同意合入' in old['recommendation']

    major = ca._analyze(_fake_issue(severity_raw='Major', title='L10n string truncated', created='2026-12-27'), TODAY)
    assert '有条件同意' in major['recommendation']
    assert '本地化' in major['impacts']
    assert major['mr_block'].startswith('可能阻塞')

    minor = ca._analyze(_fake_issue(severity_raw='Minor', created='2026-12-01'), TODAY)
    assert '同意合入' in minor['recommendation'] and minor['kind'] == '既有'


def test_build_approval_with_missing_and_markdown(monkeypatch):
    def fake_find(ids):
        return {i: _fake_issue(id=i) for i in ids if i == 'EKSANTOS-10291'}
    monkeypatch.setattr(ca, 'find_issues', fake_find)
    monkeypatch.setattr(ca, '_fail_modules_for', lambda key: set())
    res = ca.build_approval(['EKSANTOS-10291', 'EKSANTOS-99999'], today=TODAY)
    assert res['counts'] == {'total': 2, 'found': 1, 'new': 1, 'existing': 0, 'blocking': 1}
    assert res['items'][1]['found'] is False
    md = res['markdown']
    assert 'EKSANTOS-10291' in md and '中文审批意见' in md and 'English comment' in md
    assert '未找到' in md


def test_cr_approval_no_ids_returns_usage():
    res = ca.build_approval([])
    assert '请提供 CR 单号' in res['markdown']


# ==================== 一页纸高管汇报 ====================

def test_one_pager_build_markdown_and_pptx(monkeypatch, tmp_path):
    snap = {'key': 'EKSANTOS', 'name': 'Santos', 'total': 100, 'unresolved': 20,
            'bc_unresolved': 3, 'fail_modules': 2, 'pass_modules': 8, 'modules': 10,
            'resolve_rate': 80.0, 'pass_rate': 80.0, 'generated_at': '2026-12-28 08:00',
            'age_hours': 2.0, 'health_score': 30, 'health_status': 'danger'}
    monkeypatch.setattr('services.project_assistant.list_snapshot_summaries', lambda: [snap])
    monkeypatch.setattr('routes.plans.list_plans', lambda uid: [])
    monkeypatch.setattr('services.plan_diff.recent_changes', lambda *a, **k: [])
    monkeypatch.setattr('services.action_items.summary', lambda *a, **k: {
        'overdue': [{'title': '补 CR 审批结论', 'owner': '丰华', 'due_date': '2026-12-27', 'days_left': -1}],
        'due_soon': [], 'open_no_due': 0, 'open': 1, 'counts': {}})
    data = op.build_one_pager(project='Santos', user_id=1, today=TODAY)
    assert data['project']['key'] == 'EKSANTOS'
    assert any('健康分偏低' in r for r in data['risks'])
    assert any('催办' in d for d in data['decisions'])
    md = data['markdown']
    assert '一页纸高管汇报 · Santos' in md and 'TOP 风险' not in md or 'Top 风险' in md
    path = op.generate_pptx(data, out_dir=str(tmp_path))
    assert path.endswith('.pptx') and (tmp_path / path.split('\\')[-1]).exists() or __import__('os').path.exists(path)
    from pptx import Presentation
    prs = Presentation(path)
    assert len(prs.slides) == 1


# ==================== 中英双语邮件 ====================

def test_detect_tone_and_glossary():
    assert mb.detect_tone('给客户说明 PASHA 质量问题') == 'customer'
    assert mb.detect_tone('给舟海 ODM 提要求') == 'odm'
    assert mb.detect_tone('跟老板汇报 MR1 进展') == 'internal'
    used = mb.glossary_used('请 ODM 在 CF 前提交 Quality Recovery Plan，并同步 OTA 与 L10n 进展')
    terms = {g['term'] for g in used}
    assert {'ODM', 'CF', 'Quality Recovery Plan', 'OTA', 'L10n'} <= terms
    assert mb.glossary_used('今天天气不错') == []


def test_bilingual_mail_fallback_and_format():
    r = mb.generate_bilingual_mail('请 ODM 在 1 月 15 日前提交 Quality Recovery Plan，确保 CF 不受影响',
                                   tone='odm', recipient='舟海', subject='', use_llm=False)
    assert r['tone'] == 'odm' and r['source'] == 'fallback'
    assert r['subject_en'] and 'Dear ODM Management Team,' in r['body_en']
    assert {'ODM', 'Quality Recovery Plan', 'CF'} <= {g['term'] for g in r['glossary']}
    md = mb.format_markdown(r)
    assert '英文邮件草稿' in md and '命中术语表' in md and r['subject_en'] in md


def test_bilingual_mail_llm_parse(monkeypatch):
    raw = 'Subject: Santos MR1 Schedule Update\n\nDear ODM Management Team,\n\nPlease note the CF moved.\n\nBest regards,\nAllen'
    monkeypatch.setattr('services.ai.knowledge_base.get_llm_response', lambda *a, **k: raw)
    r = mb.generate_bilingual_mail('MR1 CF 推迟到 1 月 29 日', tone='odm', sender='Allen', use_llm=True)
    assert r['source'] == 'llm'
    assert r['subject_en'] == 'Santos MR1 Schedule Update'
    assert 'Dear ODM Management Team,' in r['body_en'] and 'Allen' in r['body_en']


# ==================== 确定性路由与上下文守卫 ====================

def test_deterministic_routes_one_pager_cr_and_diff(monkeypatch):
    from routes import knowledge_base as kb
    monkeypatch.setattr('services.one_pager.build_one_pager',
                        lambda project='', user_id=1, today=None: {
                            'markdown': f'# 一页纸高管汇报 · {project or "全部"}', 'date': '2026-12-28'})
    hit = kb.deterministic_route('生成 Santos 一页纸汇报')
    assert hit and hit['route'] == 'one_pager' and '一页纸' in hit['answer']

    monkeypatch.setattr('services.cr_approval.build_approval',
                        lambda ids, today=None: {'markdown': f'审批：{ids}', 'items': [], 'counts': {}})
    monkeypatch.setattr('services.cr_approval.extract_ids', lambda q: ['EKSANTOS-10291'] if 'EKSANTOS-10291' in q else [])
    hit = kb.deterministic_route('EKSANTOS-10291 的审批意见')
    assert hit and hit['route'] == 'cr_approval' and 'EKSANTOS-10291' in hit['answer']
    # 只问状态不抢 CR 审批路由
    assert kb._route_cr_approval({'question': 'EKSANTOS-10291 状态', 'user_id': 1, 'doc_filter': []}) is None

    monkeypatch.setattr('services.plan_diff.recent_changes',
                        lambda *a, **k: [{'plan_name': 'Santos MR1', 'saved_at_str': '2026-12-27 10:00',
                                          'summary': 'MR1 CF 2027-01-22 → 2027-01-29（+7 天）',
                                          'impact': '影响 Code Freeze'}])
    monkeypatch.setattr('services.plan_diff.format_changes_markdown',
                        lambda ch, limit=8: '- **Santos MR1**：MR1 CF 改期')
    hit = kb.deterministic_route('Santos 计划变更有哪些')
    assert hit and hit['route'] == 'plan_diff' and 'MR1 CF' in hit['answer']


def test_context_guard_for_new_intents():
    from services.conversation import context_project_name
    recent = [{'q': 'Santos 状态怎么样', 'a': '...'}]
    assert context_project_name('今天一页纸汇报', recent) == ''
    assert context_project_name('计划变更有哪些', recent) == ''
    assert context_project_name('CR 审批意见', recent) == ''