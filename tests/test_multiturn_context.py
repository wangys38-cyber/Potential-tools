# -*- coding: utf-8 -*-
"""多轮上下文（v13.4.8）：历史顺序、指代补全、待澄清追问合并、提示词注入。

背景：用户反馈「上下文联系太差了」——追问「发给我」「Santos」「那 XX 呢」被当成全新问题；
历史记录还是 DB 倒序传进知识库，取到的「最近几轮」其实是最旧几轮。
"""
import pytest

from services import unified_agent as ua
from services.ai import knowledge_base as kb_mod
from services.ai.knowledge_base import _history_oldest_first, KnowledgeBase

_ROWS = [{'key': 'EKSANTOS', 'project': 'Santos', 'total': 10, 'unresolved': 3, 'health_score': 70},
         {'key': 'EKARCEAULT', 'project': 'Arceau_lite', 'total': 5, 'unresolved': 1, 'health_score': 90},
         {'key': 'EKATLAS', 'project': 'Atlas', 'total': 8, 'unresolved': 2, 'health_score': 80}]


@pytest.fixture(autouse=True)
def _rows(monkeypatch):
    monkeypatch.setattr('services.kb_sources.cr_projects', lambda: [dict(r) for r in _ROWS])
    for uid in (1, 7, 11, 12):
        ua.clear_clarify(uid)
    yield
    for uid in (1, 7, 11, 12):
        ua.clear_clarify(uid)


# ==================== 历史顺序 ====================
def test_history_oldest_first_flips_desc_list_with_timestamps():
    desc = [{'question': 'Q3', 'answer': 'A3', 'created_at': '2026-12-25 10:03:00'},
            {'question': 'Q2', 'answer': 'A2', 'created_at': '2026-12-25 10:02:00'},
            {'question': 'Q1', 'answer': 'A1', 'created_at': '2026-12-25 10:01:00'}]
    assert [h['question'] for h in _history_oldest_first(desc)] == ['Q1', 'Q2', 'Q3']


def test_history_oldest_first_keeps_chronological_order_when_no_timestamps():
    asc = [{'question': 'Q1', 'answer': 'A1'}, {'question': 'Q2', 'answer': 'A2'}]
    assert [h['question'] for h in _history_oldest_first(asc)] == ['Q1', 'Q2']
    assert _history_oldest_first(None) == []
    assert _history_oldest_first([{'question': 'Q1', 'answer': 'A1'}]) == [{'question': 'Q1', 'answer': 'A1'}]


def test_build_prompt_uses_latest_turns_oldest_to_newest():
    hist = [{'question': 'Q%d' % i, 'answer': 'A%d' % i} for i in range(1, 9)]
    dummy = type('D', (), {'user_id': 424242})()
    prompt = KnowledgeBase._build_prompt(dummy, '当前问题', [], None, hist)
    assert 'Q8' in prompt and 'Q4' in prompt
    assert 'Q3' not in prompt and 'Q1' not in prompt          # 只取最后 MAX_HISTORY_TURNS=5 轮
    assert prompt.index('Q4') < prompt.index('Q8')            # 时间正序：旧在前、新在后
    assert '对话历史' in prompt and '指代' in prompt


# ==================== 待澄清追问合并（unified_agent） ====================
@pytest.mark.parametrize('ans,expected', [
    ('请告诉我是哪个项目（例如 Santos / Arceau Lite），我查好数据就发到 a@b.com。', True),
    ('你问的是哪个项目？当前有实时数据的项目：Santos（EKSANTOS）、Atlas（EKATLAS）。', True),
    ('好的，请告诉我要发给谁（通讯录里的姓名，或直接说邮箱地址），我再把整理好的内容发过去。', True),
    ('请提供收件人的邮箱地址或姓名。', True),
    ('邮件通讯录里没找到收件人「丰华」。请先在「设置 → 邮件通讯录」里添加……', False),
    ('已通过本机 Outlook 发送，已自动抄送你本人。', False),
    ('Santos 当前未解决 3 个 CR：' + '、'.join('EKSANTOS-%d' % i for i in range(60)), False),
])
def test_is_clarify_answer(ans, expected):
    assert ua._is_clarify_answer(ans) is expected


def test_note_and_merge_pending_clarify():
    ua.note_clarify(7, '看一下sos的状态。', '你问的是哪个项目？当前有实时数据的项目：Santos、Atlas。')
    assert ua.merge_pending_clarify(7, 'Santos') == '看一下sos的状态。 Santos'
    assert ua.merge_pending_clarify(7, 'Santos') is None      # 合并一次就消费掉，不会粘住下一轮


def test_merge_pending_clarify_long_question_starts_new_topic():
    ua.note_clarify(7, '发个邮件给我，告诉我要完成ios的上架工作', '请提供收件人的邮箱地址或姓名。')
    assert ua.merge_pending_clarify(7, '帮我看一下 Santos 这周新增加了多少 CR') is None
    assert ua.merge_pending_clarify(7, '发给我') is None      # 旧反问已失效


def test_normal_answer_clears_pending():
    ua.note_clarify(7, '看一下状态', '你问的是哪个项目？')
    ua.note_clarify(7, 'Santos 状态怎么样', 'Santos 当前未解决 3 个 CR，健康分 70。口径与项目助手一致。')
    assert ua.merge_pending_clarify(7, 'Santos') is None


def test_pending_clarify_expires():
    ua.note_clarify(7, '看一下状态', '你问的是哪个项目？')
    ua._CLARIFY_STATE['7']['ts'] -= ua._CLARIFY_TTL + 5
    assert ua.merge_pending_clarify(7, 'Santos') is None


def test_format_dialogue_keeps_latest_turns():
    hist = [{'question': 'Q%d' % i, 'answer': 'A%d' % i} for i in range(5)]
    block = ua._format_dialogue(hist)
    assert 'Q4' in block and 'A4' in block and 'Q0' not in block
    assert ua._format_dialogue(None) == ''
    assert ua._format_dialogue([]) == ''


def test_run_stream_injects_dialogue_and_records_clarify(monkeypatch):
    replies = [
        '{"thought":"先看有哪些项目","action":"list_projects","input":{}}',
        '{"thought":"缺项目","action":"final","answer":"你问的是哪个项目？当前有实时数据的项目：Santos、Atlas。"}',
    ]
    calls = []

    def fake_llm(prompt, system=None, temperature=0.3, max_tokens=2000):
        calls.append(prompt)
        return replies[min(len(calls) - 1, len(replies) - 1)]

    def fake_stream(prompt, system=None, temperature=0.3, max_tokens=2000):
        yield fake_llm(prompt, system, temperature, max_tokens)

    monkeypatch.setattr('services.ai.knowledge_base.get_llm_response', fake_llm)
    monkeypatch.setattr('services.ai.knowledge_base.get_llm_stream', fake_stream)
    monkeypatch.setattr('services.kb_agent._all_rows', lambda: [dict(r) for r in _ROWS])
    hist = [{'question': 'Santos 的健康分是多少', 'answer': 'Santos 健康分 70。'}]
    evs = list(ua.run_stream('那它的未解决呢', user_id=11, history=hist))
    assert any(e.get('type') == 'final' for e in evs)
    assert calls and '最近对话' in calls[0] and 'Santos 的健康分是多少' in calls[0]
    assert '那它的未解决呢' in calls[0]
    # 反问被记下：下一句短答可以合并回原问题
    assert ua.merge_pending_clarify(11, 'Santos') == '那它的未解决呢 Santos'


# ==================== 路由：指代补全 & 正序历史 ====================
def test_context_project_name_resolves_pronoun_followup():
    import routes.knowledge_base as rk
    recent = [{'question': 'Santos 的稳定性怎么样', 'answer': 'Santos 当前未解决 3 个稳定性问题……'}]
    assert rk._context_project_name('那未解决的呢', recent) == 'Santos'
    assert rk._context_project_name('它这周新增了多少 CR', recent) == 'Santos'
    # 没有承接上文的信号（那/它/呢/极短）的短问句不乱补项目，交给反问或智能体上下文
    assert rk._context_project_name('看一下sos的状态。', recent) == ''


def test_context_project_name_skips_when_project_named_or_ambiguous():
    import routes.knowledge_base as rk
    recent = [{'question': 'Santos 的稳定性怎么样', 'answer': 'Santos 当前未解决 3 个……'}]
    assert rk._context_project_name('Arceau Lite 的稳定性呢', recent) == ''      # 本轮已点名项目
    assert rk._context_project_name('所有项目的状态', recent) == ''              # 全局问法
    assert rk._context_project_name('那未解决的呢', []) == ''
    many = [{'question': 'Santos 和 Atlas 对比', 'answer': 'Santos 未解决 3 个，Atlas 未解决 2 个'}]
    assert rk._context_project_name('那未解决的呢', many) == ''                 # 上一轮多个项目，不乱补


def test_context_project_name_previous_question_beats_answer():
    import routes.knowledge_base as rk
    recent = [{'question': 'Arceau Lite 的未解决 CR', 'answer': 'Arceau Lite 未解决 1 个（vs Santos 3 个）'}]
    assert rk._context_project_name('那它的健康分呢', recent) == 'Arceau_lite'


def test_resolve_followup_merges_short_answer_first(monkeypatch):
    import routes.knowledge_base as rk
    ua.note_clarify(12, '看一下sos的状态。', '你问的是哪个项目？')
    recent = [{'question': '看一下sos的状态。', 'answer': '你问的是哪个项目？'}]
    assert rk._resolve_followup('Santos', 12, recent) == '看一下sos的状态。 Santos'
    # 已消费：下一句不再重复拼原问题
    assert rk._resolve_followup('Santos', 12, recent) == 'Santos'


def test_resolve_followup_adds_context_project(monkeypatch):
    import routes.knowledge_base as rk
    recent = [{'question': 'Santos 的稳定性怎么样', 'answer': 'Santos 当前未解决 3 个稳定性问题。'}]
    assert rk._resolve_followup('那未解决的 bug 呢', 12, recent) == '那未解决的 bug 呢 Santos'
    assert rk._resolve_followup('你好', 12, []) == '你好'


def test_get_chat_context_turns_reverses_db_order(monkeypatch):
    import routes.knowledge_base as rk
    monkeypatch.setattr(rk, '_get_chat_history_from_db',
                        lambda uid, limit=20: [{'question': 'Q2'}, {'question': 'Q1'}])
    assert [h['question'] for h in rk._get_chat_context_turns(1, limit=5)] == ['Q1', 'Q2']