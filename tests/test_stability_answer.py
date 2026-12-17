# -*- coding: utf-8 -*-
"""稳定性问题确定性问答（v13.3.9）的回归测试。

用户实际踩到的问题：问「Santos 有哪些稳定性问题」，被 CR 快照 / 小模型泛泛概括成
「主要是未解决的 Bug，包括 Blocker 和 Critical 级别…」——没有列出快照里 stability
专项已经算好的未解决死机/重启/冻屏/崩溃清单。

锁定：
1. 稳定性类措辞（稳定性 / 死机 / 重启 / 冻屏 / 黑屏 / 崩溃 / 闪退）能识别；
2. 有数据时直接给统计 + 未解决清单（CR 号、标题、模块、状态、严重度）；
3. 无命中 / 无快照时的行为；
4. 普通 CR / 进度 / EBL 问题不被误接管。
"""
import pytest

from services import stability


@pytest.mark.parametrize('question', [
    'Santos 有哪些稳定性问题',
    'Santos 稳定性怎么样',
    'Santos 最近死机问题有哪些',
    'Santos 有没有重启的问题',
    'Santos 冻屏问题',
    'Arceau Lite 黑屏/白屏问题',
    'Pasha 崩溃闪退几条',
    'Santos hang 问题',
])
def test_stability_questions_detected(question):
    assert stability.is_stability_question(question) is True


@pytest.mark.parametrize('question', [
    'Santos 当前项目状态如何',
    'Santos 有哪些未解决 Blocker',
    'Arceau Lite 的 bringup 完成度',
    'Santos的DOU数据',
    'SPS checklist 是什么',
])
def test_non_stability_questions_ignored(question):
    assert stability.is_stability_question(question) is False


def _snap(empty=False):
    if empty:
        return {'project_key': 'EKARCEAULT', 'project_name': 'Arceau_lite',
                'generated_at': '2026-12-17 12:06:00',
                'stability': {'total': 0, 'unresolved': 0,
                              'by_category': {'hang': 0, 'reboot': 0, 'screen': 0, 'crash': 0},
                              'items': [], 'truncated': False}}
    return {
        'project_key': 'EKSANTOS', 'project_name': 'Santos',
        'generated_at': '2026-12-17 12:06:00',
        'stability': {
            'total': 1075, 'unresolved': 2,
            'by_category': {'hang': 451, 'reboot': 659, 'screen': 102, 'crash': 45},
            'items': [
                {'issue_id': 'EKSANTOS-10365', 'title': '开机完成时延 21s 无反馈',
                 'module': 'FW_性能_Performance', 'status': 'New', 'severity': 'blocker',
                 'categories': ['screen'], 'unresolved': True, 'created': '2026-12-08 04:16:31'},
                {'issue_id': 'EKSANTOS-10352', 'title': '充电提示界面触摸无响应',
                 'module': 'FW_按键_Button', 'status': 'New', 'severity': 'critical',
                 'categories': ['hang'], 'unresolved': True, 'created': '2026-12-04 04:39:07'},
                {'issue_id': 'EKSANTOS-10345', 'title': '闹钟响起时死机（已关闭）',
                 'module': 'Triage', 'status': 'Closed', 'severity': 'blocker',
                 'categories': ['hang'], 'unresolved': False, 'created': '2026-12-04 02:24:14'},
            ],
            'truncated': False,
        },
    }


def test_answer_lists_stats_and_unresolved(monkeypatch):
    monkeypatch.setattr('services.pa_snapshot.load_snapshot', lambda key: _snap())
    ans = stability.answer_for_project('EKSANTOS')
    assert ans
    assert '1075' in ans
    assert '未解决 **2** 条' in ans
    assert '死机/卡死 451' in ans and '重启 659' in ans
    assert 'EKSANTOS-10365' in ans and 'EKSANTOS-10352' in ans
    assert 'EKSANTOS-10345' not in ans          # 已关闭的不列
    assert 'FW_性能_Performance' in ans
    assert 'Blocker' in ans and 'Critical' in ans
    assert '2026-12-17 12:06' in ans


def test_answer_no_hits(monkeypatch):
    monkeypatch.setattr('services.pa_snapshot.load_snapshot', lambda key: _snap(empty=True))
    ans = stability.answer_for_project('EKARCEAULT')
    assert ans and '没有检索到死机、重启' in ans
    assert 'Arceau_lite' in ans


def test_answer_missing_snapshot(monkeypatch):
    monkeypatch.setattr('services.pa_snapshot.load_snapshot', lambda key: None)
    assert stability.answer_for_project('EKNOPE') is None


def test_answer_without_stability_block_scans_fallback(monkeypatch):
    snap = _snap()
    snap.pop('stability')
    snap['unresolved_bc'] = []
    snap['modules'] = []
    monkeypatch.setattr('services.pa_snapshot.load_snapshot', lambda key: snap)
    ans = stability.answer_for_project('EKSANTOS')
    assert ans and '没有检索到死机、重启' in ans


def test_agent_hint_points_to_stability_tool(monkeypatch):
    from services import kb_agent
    monkeypatch.setattr(kb_agent, '_all_rows', lambda: [
        {'key': 'EKSANTOS', 'project': 'Santos'}, {'key': 'EKARCEAULT', 'project': 'Arceau_lite'}])
    hint = kb_agent._intent_hint('Santos 有哪些稳定性问题')
    assert hint['tools'] == ['query_stability']
    assert hint['key'] == 'EKSANTOS'


def test_fast_deterministic_hits_stability(monkeypatch):
    """智能体模式也先走确定性直达（v13.3.10）：稳定性问题不该让模型白跑。"""
    from routes import knowledge_base as kb_routes
    monkeypatch.setattr(kb_routes, '_stability_answer',
                        lambda q: '**Santos 的稳定性问题**：未解决 22 条。')
    res = kb_routes._fast_deterministic_answer('Santos 有哪些稳定性问题', 1, None)
    assert res and '未解决 22 条' in res[0]
    # @ 指定了文档时不走确定性直达
    assert kb_routes._fast_deterministic_answer('Santos 有哪些稳定性问题', 1, ['doc1']) is None