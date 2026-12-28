# -*- coding: utf-8 -*-
"""v13.12.0：邮箱项目情报（Outlook 收件箱 + 已发送 → 按项目/专题抽取原文结论 + AI 归纳缓存）。"""
import datetime
import os

import pytest

from services import mail_intel as mi
from services import outlook_mail as om


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv('DB_DIR', str(tmp_path))
    mi._CORPUS.update({'ts': 0.0, 'days': 0, 'mails': [], 'available': False,
                       'reason': '', 'scanned_at': '', 'ttl': mi._CORPUS_TTL})
    mi._LLM_KICK.clear()
    yield


def _corpus():
    mails = [
        {'id': 'in:1', 'direction': 'in', 'subject': 'Santos iOS 上架进展同步',
         'body': '目前 App Store 版本已提交审核，TestFlight 已可用。\n预计 1月5日通过审核后正式上架。',
         'time': '2026-12-29 09:12:00', 'date': '2026-12-29', 'party': '丰华'},
        {'id': 'in:2', 'direction': 'in', 'subject': 'Santos MR1 排期确认',
         'body': 'MR1 FC 定在 2027-01-07，CF 为 2027-01-22。\n目前有 7 个 Blocker 未关闭，计划本周内收敛。',
         'time': '2026-12-27 18:30:00', 'date': '2026-12-27', 'party': '张伟'},
        {'id': 'out:3', 'direction': 'out', 'subject': 'Santos OTA campaign 阻塞进展',
         'body': 'OTA campaign 删除流程还在等确认，目前无法发布 Soak campaign。',
         'time': '2026-12-28 11:00:00', 'date': '2026-12-28', 'party': '丰华'},
        {'id': 'in:4', 'direction': 'in', 'subject': 'Arceau Lite 本地化进展',
         'body': '9 国语言本地化文件已交付，预计 12月31日完成合入。',
         'time': '2026-12-28 10:00:00', 'date': '2026-12-28', 'party': 'Alice'},
    ]
    return {'ts': 1.0, 'days': 30, 'mails': mails, 'available': True, 'reason': '',
            'scanned_at': '2026-12-29 10:00', 'stale': False, 'ttl': mi._CORPUS_TTL}


def test_clean_body_strips_quote_signature_and_keeps_bullets():
    raw = ('状态：已提交审核。\n- 预计 1月5日通过\n--\n王永硕\nFrom: foo@example.com\n> old line\nSent: 2026-12-01')
    out = mi._clean_body(raw)
    assert '已提交审核' in out and '- 预计 1月5日通过' in out
    assert 'From: foo' not in out and 'old line' not in out and '王永硕' not in out


def test_project_and_topic_detection():
    assert mi.detect_project('Santos 的 iOS 上架情况怎么样') == 'Santos'
    assert mi.detect_project('arceau lite 本地化进展') == 'Arceau Lite'
    assert mi.detect_project('今天天气怎么样') == ''
    assert mi.detect_question_topics('Santos iOS 上架情况') == ['ios_launch']
    assert 'ota' in mi.detect_question_topics('Santos OTA 进展')
    assert mi._parse_days('近 14 天 Santos 邮件') == 14
    assert mi._parse_days('这周 Santos 邮件') == 7


def test_scan_filters_auto_mail_and_normalizes(monkeypatch):
    monkeypatch.setattr(om, 'fetch_inbox_messages', lambda days=30, limit=200, body_limit=2600: [
        {'entry_id': 'I1', 'subject': 'Santos iOS 上架', 'body': '已提交审核\nFrom: x\n> old',
         'sender': 'fenghua@example.com', 'sender_name': '丰华', 'received_time': '2026-12-29 09:00:00',
         'to': 'me', 'conversation_id': 'C1', 'unread': False},
        {'entry_id': 'I2', 'subject': 'Weekly newsletter', 'body': 'unsubscribe now',
         'sender': 'noreply@news.com', 'sender_name': 'News', 'received_time': '2026-12-28 09:00:00',
         'to': 'me', 'conversation_id': 'C2', 'unread': True},
    ])
    monkeypatch.setattr(om, 'fetch_sent_items', lambda days=30, limit=140: [
        {'entry_id': 'S1', 'subject': 'Re: Santos iOS 上架', 'body': '收到，我周三前确认。',
         'sent_time': '2026-12-29 10:00:00', 'conversation_id': 'C1',
         'recipients': [{'name': '丰华', 'email': 'fenghua@example.com'}], 'to': '丰华'},
    ])
    res = mi._scan_outlook(30)
    assert res['available'] and len(res['mails']) == 2
    subj = [m['subject'] for m in res['mails']]
    assert 'Weekly newsletter' not in subj
    in_mail = next(m for m in res['mails'] if m['id'] == 'in:I1')
    assert in_mail['body'] == '已提交审核' and in_mail['party'] == '丰华'
    out_mail = next(m for m in res['mails'] if m['id'] == 'out:S1')
    assert out_mail['party'] == '丰华' and out_mail['direction'] == 'out'


def test_answer_for_ios_launch_uses_mail_evidence(monkeypatch):
    monkeypatch.setattr(mi, '_load_corpus', lambda days=30, refresh=False: _corpus())
    ans = mi.answer_question('Santos iOS 上架情况怎么样')
    assert ans and '邮箱情报' in ans
    assert 'iOS 上架 / TestFlight / 审核' in ans
    assert '已提交审核' in ans and 'TestFlight 已可用' in ans
    assert '丰华 · 12-29 ·《Santos iOS 上架进展同步》' in ans
    # 重点专题排在其他相关动态之前
    assert ans.index('iOS 上架 / TestFlight / 审核') < ans.index('其他相关邮件动态')
    # 其他项目的邮件不混进来
    assert '9 国语言' not in ans
    # 不命中专题/邮件词时不抢其他路由
    assert mi.answer_question('Santos 的稳定性怎么样') is None
    assert mi.answer_question('丰华最近回复快吗') is None


def test_all_topics_when_only_mail_words(monkeypatch):
    monkeypatch.setattr(mi, '_load_corpus', lambda days=30, refresh=False: _corpus())
    ans = mi.answer_question('邮箱里 Santos 有什么进展')
    assert '计划与里程碑' in ans and 'MR1 FC 定在 2027-01-07' in ans
    assert 'OTA 与升级' in ans and 'Soak campaign' in ans


def test_llm_summary_cached_and_reused(monkeypatch):
    monkeypatch.setattr(mi, '_load_corpus', lambda days=30, refresh=False: _corpus())
    calls = []

    def fake_llm(project, mails, days):
        calls.append((project, len(mails), days))
        return '**核心结论**\n- iOS 版已提交 App Store 审核（丰华 12-29《Santos iOS 上架进展同步》）'

    monkeypatch.setattr(mi, '_llm_summarize', fake_llm)
    d1 = mi.build_project_digest('Santos', days=30, use_llm=True)
    assert d1['llm'] and 'AI 归纳' in d1['markdown'] and calls == [('Santos', 3, 30)]
    # 二次命中缓存，不再调用 LLM
    d2 = mi.build_project_digest('Santos', days=30, use_llm=True)
    assert d2['llm'] and len(calls) == 1
    assert os.path.exists(mi._llm_cache_file())


def test_outlook_unavailable_returns_clear_message(monkeypatch):
    monkeypatch.setattr(mi, '_outlook_ready', lambda: (False, 'Outlook 未运行（请先打开 Outlook）'))
    monkeypatch.setattr(mi, '_load_disk_corpus', lambda max_age_days=7: None)
    mi._CORPUS.update({'ts': 0.0, 'days': 0, 'mails': [], 'available': False,
                       'reason': '', 'scanned_at': '', 'ttl': mi._CORPUS_TTL})
    ans = mi.answer_question('Santos iOS 上架情况')
    assert ans and '无法读取邮箱' in ans and 'Outlook 未运行' in ans


def test_stale_disk_corpus_used_when_outlook_closed(monkeypatch):
    monkeypatch.setattr(mi, '_outlook_ready', lambda: (False, 'Outlook 未运行（请先打开 Outlook）'))
    c = _corpus()
    c['stale'] = True
    monkeypatch.setattr(mi, '_load_disk_corpus', lambda max_age_days=7: dict(c))
    mi._CORPUS.update({'ts': 0.0, 'days': 0, 'mails': [], 'available': False,
                       'reason': '', 'scanned_at': '', 'ttl': mi._CORPUS_TTL})
    ans = mi.answer_question('Santos iOS 上架情况')
    assert '已提交审核' in ans and '最近一次扫描缓存' in ans


def test_deterministic_route_prefers_mail_intel_for_launch_question(monkeypatch):
    from routes import knowledge_base as kb
    monkeypatch.setattr(mi, 'answer_question', lambda q, user_id=1: 'MAIL-INTEL-ANSWER')
    hit = kb.deterministic_route('Santos iOS 上架情况', user_id=1)
    assert hit and hit['route'] == 'mail_intel' and 'MAIL-INTEL-ANSWER' in hit['answer']


# ---------------- v13.12.1：日报自动并入「邮件同步的项目进展」 ----------------

def test_daily_brief_llm_output_is_sandboxed_for_daily_report(monkeypatch):
    c = _corpus()
    c['mails'].append({
        'id': 'in:5', 'direction': 'in', 'subject': 'Santos SW Weekly Report',
        'body': ('开头是其他项目。\n' * 40) + '[High Risk] Issue: iOS Watch App delayed. '
                'LaunchCal approval and localization not finished yet. Owner: Pini ETA: 12/28\n',
        'time': '2026-12-27 09:00:00', 'date': '2026-12-27', 'party': 'Fenghua Yang'})
    mi._CORPUS.update(c)

    def fake_report(project, mails, days):
        return ('**整体结论**\n- iOS 上架延迟\n  - **关键进展**\n- 测试通过率 95%\n'
                '**当前风险**\n- 邮件未提及明确风险\n- P0：审批未批\n'
                '**下一步行动**\n| 行动 | Owner | 时间 |\n|---|---|---|\n| 提交 Apple | Rita | 12/30 |')

    monkeypatch.setattr(mi, '_llm_report_summary', fake_report)
    out = mi.build_daily_brief('Santos', days=30, allow_refresh=False, use_llm=True)
    assert 'AI 归纳' in out and 'Santos 相关 4 封' in out
    assert '\n### ' not in out and '\n## ' not in out
    assert '**关键进展**' in out and '邮件未提及明确风险' not in out
    # 长周报中后段的 LaunchCal 原句被补回提示词，且 LLM 漏掉时由原文线索兜底
    prompt = mi._report_prompt('Santos', mi._project_mails(c, 'Santos'), 30)
    assert 'LaunchCal approval' in prompt and 'Owner: Pini' in prompt
    assert '补充：上架/审批原文线索' in out and 'LaunchCal' in out


def test_daily_brief_falls_back_to_rule_extract_and_is_empty_for_unknown_project(monkeypatch):
    mi._CORPUS.update(_corpus())
    monkeypatch.setattr(mi, '_llm_report_summary', lambda *a, **k: '')
    out = mi.build_daily_brief('Santos', days=30, allow_refresh=False, use_llm=True)
    assert '提取方式' in out and '###' not in out and 'iOS 上架' in out
    assert mi.build_daily_brief('Atlas', days=30, allow_refresh=False, use_llm=False) == ''


def test_generate_daily_report_accepts_mail_intel_switch():
    import inspect
    from services import pa_report
    sig = inspect.signature(pa_report.generate_daily_report)
    assert 'include_mail_intel' in sig.parameters
    assert sig.parameters['include_mail_intel'].default is False