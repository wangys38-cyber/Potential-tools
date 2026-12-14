# -*- coding: utf-8 -*-
"""P3/P4 回归：证据链、工具留痕、快照历史、版本单一来源。

运行方式：
    D:\\Potential-tools\\.venv\\Scripts\\python.exe -m pytest tests -q
也可单独跑本文件。
"""
import json
import os
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


# ---------------------------------------------------------------- 健康度算法
def _snap(total=0, unresolved=0, bc_unresolved=0, fail=0, pass_n=0):
    base = {'project_key': 'TEST', 'project_name': 'Test',
            'generated_at': '2026-11-05 10:00', 'built_ts': time.time(),
            'stats': {}, 'modules': [], 'unresolved_bc': []}
    base['stats'] = {'total': total, 'unresolved': unresolved,
                     'bc_unresolved': bc_unresolved, 'fail': fail, 'pass': pass_n}
    return base


def test_health_clean_project_scores_100():
    from services.health_score import health_score
    score, detail = health_score(_snap(total=100, unresolved=10, bc_unresolved=0, fail=0, pass_n=10))
    assert score == 100
    assert detail['bc_penalty'] == 0


def test_health_bc_penalty_capped():
    from services.health_score import health_score
    score, detail = health_score(_snap(total=100, unresolved=10, bc_unresolved=50, fail=0, pass_n=10))
    assert detail['bc_penalty'] == 40
    assert score == 60


def test_health_unresolved_rate_penalty():
    from services.health_score import health_score
    _, detail = health_score(_snap(total=100, unresolved=50, bc_unresolved=0, fail=0, pass_n=10))
    assert detail['rate_penalty'] == 10


def test_health_fail_rate_penalty():
    from services.health_score import health_score
    _, detail = health_score(_snap(total=100, unresolved=10, bc_unresolved=0, fail=5, pass_n=5))
    assert detail['fail_penalty'] == 15


def test_health_blocker_penalty():
    from services.health_score import health_score
    snap = _snap(total=100, unresolved=10, bc_unresolved=0, fail=0, pass_n=10)
    snap['unresolved_bc'] = [{'sev': 'Blocker', 'status': 'Open'},
                             {'sev': 'blocker', 'status': 'Open'}]
    score, detail = health_score(snap)
    assert detail['blocker_count'] == 2
    assert score == 94


def test_health_ignores_resolved_blocker():
    from services.health_score import health_score
    snap = _snap(total=100, unresolved=10, bc_unresolved=0, fail=0, pass_n=10)
    snap['unresolved_bc'] = [{'sev': 'blocker', 'status': 'Resolved'}]
    _, detail = health_score(snap)
    assert detail['blocker_count'] == 0


def test_health_labels():
    from services.health_score import health_label
    assert health_label(95) == '健康'
    assert health_label(80) == '健康'
    assert health_label(70) == '关注'
    assert health_label(59) == '风险'


def test_health_floor_zero():
    from services.health_score import health_score
    snap = _snap(total=10, unresolved=10, bc_unresolved=60, fail=20, pass_n=0)
    score, _ = health_score(snap)
    assert 0 <= score <= 100


def test_status_sync_delegates_to_single_impl():
    """project_status_sync 的 _health_score 必须与 health_score 完全一致。"""
    from services.health_score import health_score
    from services.project_status_sync import _health_score
    snap = _snap(total=100, unresolved=40, bc_unresolved=5, fail=3, pass_n=7)
    assert _health_score(snap)[0] == health_score(snap)[0]


def test_health_snapshot_shape():
    from services.health_score import health_snapshot
    d = health_snapshot(_snap(total=100, unresolved=20, bc_unresolved=1, fail=2, pass_n=8))
    for k in ('score', 'label', 'total', 'unresolved', 'unresolved_rate',
              'bc_unresolved', 'blocker_count', 'fail', 'pass', 'modules'):
        assert k in d
    assert d['unresolved_rate'] == 20.0


# ---------------------------------------------------------------- 快照历史
def _hist_root(tmp_path):
    return str(tmp_path / 'history')


def _days_ago(n):
    """按真实今天生成日期，避免保留策略把固定日期当过期数据清理。"""
    from datetime import date, timedelta
    return (date.today() - timedelta(days=n)).strftime('%Y-%m-%d')


def _archive(monkeypatch, tmp_path, day, score_bc=0, hour='10:00'):
    from services import snapshot_history as sh
    monkeypatch.setattr(sh, 'history_root', lambda: _hist_root(tmp_path))
    snap = _snap(total=100, unresolved=20, bc_unresolved=score_bc, fail=1, pass_n=9)
    snap['generated_at'] = '%s %s' % (day, hour)
    return sh.archive_snapshot(snap)


def test_archive_creates_daily_file(monkeypatch, tmp_path):
    day = _days_ago(1)
    path = _archive(monkeypatch, tmp_path, day)
    assert os.path.exists(path)
    assert path.endswith(os.path.join('TEST', day + '.json'))


def test_archive_same_day_keeps_newer(monkeypatch, tmp_path):
    from services import snapshot_history as sh
    day = _days_ago(1)
    _archive(monkeypatch, tmp_path, day, score_bc=1, hour='09:00')
    _archive(monkeypatch, tmp_path, day, score_bc=2, hour='16:00')
    snap = sh.load_day('TEST', day)
    assert snap['stats']['bc_unresolved'] == 2


def test_archive_same_day_ignores_older(monkeypatch, tmp_path):
    from services import snapshot_history as sh
    day = _days_ago(1)
    _archive(monkeypatch, tmp_path, day, score_bc=8, hour='16:00')
    snap_old = _snap(total=100, unresolved=20, bc_unresolved=1, fail=1, pass_n=9)
    snap_old['generated_at'] = day + ' 08:00'
    sh.archive_snapshot(snap_old)
    assert sh.load_day('TEST', day)['stats']['bc_unresolved'] == 8


def test_archive_prunes_older_than_retention(monkeypatch, tmp_path):
    from services import snapshot_history as sh
    old_day = _days_ago(40)
    recent_day = _days_ago(1)
    _archive(monkeypatch, tmp_path, old_day)
    _archive(monkeypatch, tmp_path, recent_day)
    days = [i['day'] for i in sh.list_history('TEST')]
    assert recent_day in days
    assert old_day not in days


def test_history_lists_newest_first(monkeypatch, tmp_path):
    from services import snapshot_history as sh
    d0, d1, d2 = _days_ago(0), _days_ago(1), _days_ago(2)
    for d in (d2, d0, d1):
        _archive(monkeypatch, tmp_path, d)
    days = [i['day'] for i in sh.list_history('TEST')]
    assert days == [d0, d1, d2]


def test_compare_with_last_week_delta(monkeypatch, tmp_path):
    from datetime import date, timedelta
    from services import snapshot_history as sh
    # 用相对“今天”的日期，避免归档保留策略按真实日期把基线删掉
    cur = date.today()
    base = cur - timedelta(days=7)
    _archive(monkeypatch, tmp_path, base.isoformat(), score_bc=1)
    _archive(monkeypatch, tmp_path, cur.isoformat(), score_bc=3)
    result = sh.compare_with_last_week('TEST', today=cur.isoformat())
    assert result['available'] is True
    assert result['baseline_day'] == base.isoformat()
    assert result['delta']['bc_unresolved'] == 2
    assert result['delta']['score'] < 0


def test_compare_without_history(monkeypatch, tmp_path):
    from services import snapshot_history as sh
    result = sh.compare_with_last_week('NONE')
    assert result['available'] is False


def test_load_latest_before_falls_back(monkeypatch, tmp_path):
    from services import snapshot_history as sh
    # 使用相对日期，避免固定用例超过 30 天保留期后被清理（2026-11 的旧用例已踩过）。
    archive_day = time.strftime('%Y-%m-%d', time.localtime(time.time() - 5 * 86400))
    target_day = time.strftime('%Y-%m-%d', time.localtime(time.time() - 86400))
    _archive(monkeypatch, tmp_path, archive_day, score_bc=4)
    day, snap = sh.load_latest_before('TEST', target_day)
    assert day == archive_day
    assert snap['stats']['bc_unresolved'] == 4


# ---------------------------------------------------------------- 引用与拒答
def test_extract_data_time_from_metadata():
    from services.kb_citation import extract_data_time
    assert extract_data_time({'synced_at': '2026-11-05 16:46'}, '') == '2026-11-05 16:46'


def test_extract_data_time_from_content():
    from services.kb_citation import extract_data_time
    text = '【文档：EKSANTOS】\n数据更新时间：2026-11-05 16:46\n正文'
    assert extract_data_time({}, text) == '2026-11-05 16:46'


def test_extract_data_time_missing():
    from services.kb_citation import extract_data_time
    assert extract_data_time({}, '没有时间信息') == ''


def test_build_citations_dedup_and_limit():
    from services.kb_citation import build_citations
    ctx = [{'content': 'a', 'metadata': {'title': 'A', 'synced_at': '2026-11-05 10:00'}},
           {'content': 'b', 'metadata': {'title': 'A', 'synced_at': '2026-11-05 10:00'}},
           {'content': 'c', 'metadata': {'title': 'B'}},
           {'content': 'd', 'metadata': {'title': 'C'}},
           {'content': 'e', 'metadata': {'title': 'D'}},
           {'content': 'f', 'metadata': {'title': 'E'}},
           {'content': 'g', 'metadata': {'title': 'F'}}]
    cites = build_citations(ctx, limit=5)
    assert [c['title'] for c in cites] == ['A', 'B', 'C', 'D', 'E']
    assert cites[0]['data_time'] == '2026-11-05 10:00'
    assert cites[1]['data_time'] == ''


def test_citation_block_marks_unknown_time():
    from services.kb_citation import build_citations, format_citation_block
    block = format_citation_block(build_citations([{'content': 'x', 'metadata': {'title': 'A'}}]))
    assert '**引用来源**' in block
    assert '数据时间未标注' in block


def test_append_citations_not_duplicated():
    from services.kb_citation import append_citations, build_citations
    cites = build_citations([{'content': 'x', 'metadata': {'title': 'A'}}])
    once = append_citations('答案', cites)
    twice = append_citations(once, cites)
    assert once == twice
    assert once.count('**引用来源**') == 1


def test_insufficient_answer_skips_citations():
    from services.kb_citation import INSUFFICIENT_MESSAGE, append_citations, build_citations
    cites = build_citations([{'content': 'x', 'metadata': {'title': 'A'}}])
    ans = append_citations(INSUFFICIENT_MESSAGE, cites)
    assert '引用来源' not in ans


def test_is_insufficient_detects_rejection():
    from services.kb_citation import INSUFFICIENT_MESSAGE, is_insufficient
    assert is_insufficient(INSUFFICIENT_MESSAGE)
    assert is_insufficient('抱歉，知识库中没有找到相关资料。')
    assert not is_insufficient('EKSANTOS 当前有 425 个未解决 CR。[来源1]')


def test_is_insufficient_detects_soft_refusal():
    """模型用自己的话拒答时也要判为不足，否则会把引用挂在"无法提供"上。"""
    from services.kb_citation import is_insufficient
    assert is_insufficient('知识库中没有关于2027年上海地铁票价的直接信息，无法提供确切票价。')
    assert is_insufficient('我无法回答这个问题。')
    assert not is_insufficient('当前 Blockers 共 16 个，其中 5 个属于消息通知模块。')


def test_is_insufficient_ignores_caveat_in_body():
    """正文小节的"暂无数据/没有足够依据"是局部免责，不能判整体拒答。"""
    from services.kb_citation import is_insufficient
    answer = ('### 一、核心总结\nEKSANTOS 当前未解决 Blocker 共 16 个。\n'
              '### 四、趋势对比\n- 已解决问题：暂无具体数据。\n'
              '- 变化趋势：知识库中没有足够依据回答变化趋势。')
    assert not is_insufficient(answer)


def test_cache_hit_keeps_citations_and_flag():
    """缓存命中也必须带回 citations/insufficient，否则前端拿不到引用。"""
    import time

    from services.ai import knowledge_base as kbmod

    kb = kbmod.KnowledgeBase.__new__(kbmod.KnowledgeBase)
    kb.user_id = 987654
    q = '缓存引用回归问题'
    key = __import__('hashlib').md5(q.encode()).hexdigest()
    kbmod._answer_cache[key] = {'answer': '答\n---\n**引用来源**\n1. A · 数据时间未标注',
                                'contexts': [], 'citations': [{'title': 'A'}],
                                'insufficient': False, 'timestamp': time.time()}
    _, hit = kb._cache_lookup(q, None, True)
    assert hit and hit['citations'] == [{'title': 'A'}]
    assert hit['insufficient'] is False
    kbmod._answer_cache.pop(key, None)


def test_build_citations_accepts_flat_context():
    """在线检索返回扁平字段（title/doc_id 直接挂在上下文上）。"""
    from services.kb_citation import build_citations
    cites = build_citations([{'title': '项目状态 - Santos（EKSANTOS）', 'doc_id': 'd1',
                              'category': '项目状态', 'content': 'generated at 2026-11-05 18:23'}])
    assert len(cites) == 1
    assert cites[0]['title'] == '项目状态 - Santos（EKSANTOS）'
    assert cites[0]['doc_id'] == 'd1'
    assert cites[0]['category'] == '项目状态'
    assert cites[0]['data_time'] == '2026-11-05 18:23'


# ---------------------------------------------------------------- 工具留痕
def test_trace_records_success_and_duration():
    from services.agent_trace import build_trace
    t = build_trace(tool_name='query_cr', tool_input={'project_key': 'EKSANTOS'},
                    tool_output={'count': 3}, started_at=time.time() - 0.2)
    assert t['tool'] == 'query_cr'
    assert t['success'] is True
    assert t['duration_ms'] >= 150
    assert 'project_key=EKSANTOS' in t['input_summary']


def test_trace_records_failure():
    from services.agent_trace import build_trace
    t = build_trace(tool_name='x', tool_input={}, error='TimeoutError: slow')
    assert t['success'] is False
    assert 'TimeoutError' in t['error']


def test_trace_skipped_is_not_success():
    from services.agent_trace import build_trace
    t = build_trace(tool_name='x', tool_input={}, skipped=True)
    assert t['skipped'] is True
    assert t['success'] is False


def test_trace_masks_secret_values():
    from services.agent_trace import mask_secrets
    out = mask_secrets('token=abcd1234efgh password: hunter2')
    assert 'abcd1234efgh' not in out
    assert 'hunter2' not in out


def test_trace_summary_truncates():
    from services.agent_trace import summarize
    long_text = 'x' * 500
    assert summarize(long_text, 50).endswith('…')
    assert len(summarize(long_text, 50)) == 51


def test_trace_json_roundtrip_and_line():
    from services.agent_trace import parse_trace, trace_json, trace_line
    raw = trace_json(tool_name='a', tool_input={'k': 'v'}, tool_output='ok',
                     started_at=time.time(), duration_ms=12)
    parsed = parse_trace(raw)
    assert parsed['duration_ms'] == 12
    line = trace_line(parsed)
    assert '工具 `a`' in line and 'OK' in line and '12ms' in line


# ---------------------------------------------------------------- 日报/周报结构
def _daily_markdown(with_table=True):
    sections = ['### 1. 执行摘要', '### 2. 关键问题',
                '### 3. 行动项与待决策', '### 4. 里程碑就绪',
                '### 5. 项目进展', '### 6. 质量指标与趋势', '### 7. 附录']
    body = ['## AIW Daily Executive Report — Demo',
            '汇报人：Wang Yongshuo | 日期：2026-11-05',
            '数据快照：2026-11-05 16:46 | 报告生成：2026-11-05']
    for s in sections:
        body.append(s)
        body.append('')
        body.append('内容 ' * 30)
        body.append('')
    if with_table:
        body += ['| Module | Open BC |', '| --- | --- |', '| FW_A | 3 |']
    return '\n'.join(body)


def test_daily_report_structure_passes():
    from services.project_assistant import DAILY_REPORT_SECTIONS
    from services.snapshot_contract import assert_report_structure
    assert_report_structure(_daily_markdown(), DAILY_REPORT_SECTIONS, target='日报')


def test_daily_report_structure_rejects_broken_table():
    from services.project_assistant import DAILY_REPORT_SECTIONS
    from services.snapshot_contract import ContractError, assert_report_structure
    md = _daily_markdown(with_table=False) + '\n| Module | Open BC |\n| FW_A | 3 |\n'
    with pytest.raises(ContractError):
        assert_report_structure(md, DAILY_REPORT_SECTIONS)


def test_daily_report_structure_rejects_missing_section():
    from services.project_assistant import DAILY_REPORT_SECTIONS
    from services.snapshot_contract import ContractError, assert_report_structure
    md = _daily_markdown().replace('### 7. 附录', '')
    with pytest.raises(ContractError):
        assert_report_structure(md, DAILY_REPORT_SECTIONS)


def test_markdown_table_renders_to_html():
    """表格渲染：python-markdown 的 tables 扩展必须把表格转成 <table>。"""
    import markdown
    md = 'Text\n\n| Module | Open BC |\n| --- | --- |\n| FW_A | 3 |\n'
    html = markdown.markdown(md, extensions=['tables'])
    assert '<table>' in html
    assert '<td>FW_A</td>' in html


def test_markdown_table_without_blank_line_stays_raw():
    """反例：表前无空行时 python-markdown 不转表格，用于守住日报排版规则。"""
    import markdown
    md = 'Text\n| Module | Open BC |\n| --- | --- |\n| FW_A | 3 |\n'
    html = markdown.markdown(md, extensions=['tables'])
    assert '<table>' not in html


# ---------------------------------------------------------------- 版本单一来源
def test_app_version_single_source():
    import app
    import version
    assert app.APP_VERSION == version.APP_VERSION


def test_version_label_shape():
    from version import APP_VERSION, version_label
    assert APP_VERSION.count('.') >= 1
    assert version_label().startswith('v')
    assert version_label('') == '.'.join(APP_VERSION.split('.')[:2])


def test_templates_do_not_hardcode_version():
    """页面模板里不允许再出现写死的 vX.Y 版本号。"""
    import re
    for name in ('index.html', 'scheduler.html'):
        path = os.path.join(ROOT, 'templates', name)
        with open(path, 'r', encoding='utf-8') as f:
            text = f.read()
        hits = re.findall(r'(?<![A-Za-z0-9])v\d+\.\d+', text)
        assert not hits, '%s 仍有硬编码版本号: %s' % (name, hits[:5])


def test_email_footer_uses_version_label():
    path = os.path.join(ROOT, 'services', 'agent_tools.py')
    with open(path, 'r', encoding='utf-8') as f:
        text = f.read()
    assert 'Potential Tools {version_label()}' in text
    assert 'Potential Tools v9.0' not in text
