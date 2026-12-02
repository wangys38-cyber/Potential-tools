# -*- coding: utf-8 -*-
"""报告渲染回归：日报/周报的 markdown 必须能被 python-markdown（邮件）与 marked（笔记）渲染成表格。

历史坑：表格紧贴上一行（缺空行）或缩进在列表项里，渲染器会把整张表退化成原始管道符文本。
"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import markdown

from services import project_assistant as pa


def _render(md):
    return markdown.markdown(md, extensions=['tables', 'fenced_code'])


def _check_table_spacing(md, label):
    """表格前一行必须是空行，且表头行不能缩进。"""
    lines = md.split('\n')
    problems = []
    for i, line in enumerate(lines):
        if re.match(r'^\s*\|', line) and re.search(r'\|', lines[i + 1] if i + 1 < len(lines) else ''):
            if line != line.lstrip():
                problems.append(f'{label}: 第{i + 1}行表格被缩进 -> {line[:60]}')
            prev = lines[i - 1] if i > 0 else ''
            if prev.strip() and not prev.strip().startswith('|'):
                problems.append(f'{label}: 第{i + 1}行表格前缺空行 -> {prev[:60]}')
    return problems


def test_daily_report_renders_tables():
    md, err = pa.generate_daily_report('EKSANTOS', reporter='Wang Yongshuo')
    assert md and err is None, err
    html = _render(md)
    assert '<table>' in html, '日报表格未被渲染成 HTML 表格'
    assert not _check_table_spacing(md, '日报'), _check_table_spacing(md, '日报')


def test_weekly_report_renders_tables():
    md, err = pa.generate_weekly_report('EKSANTOS', reporter='Wang Yongshuo')
    assert md and err is None, err
    html = _render(md)
    assert '<table>' in html, '周报表格未被渲染成 HTML 表格'
    assert not _check_table_spacing(md, '周报'), _check_table_spacing(md, '周报')


def test_daily_report_has_no_chart():
    """日报正文不包含折线图（PNG 与 SVG 两种模式都不应出现）。"""
    for fmt in ('png', 'svg'):
        md, err = pa.generate_daily_report('EKSANTOS', reporter='Wang Yongshuo', chart_format=fmt)
        assert md and err is None, err
        assert '<img src="data:image/png;base64,' not in md, f'{fmt} 模式不应再有 PNG 图表'
        assert '<svg' not in md and '<polyline' not in md, f'{fmt} 模式不应再有内联折线图'
        assert 'Bug 每日新增 vs 已解决' not in md, '日报仍残留折线图标题'


def test_daily_report_has_overall_status_without_chart():
    """日报第 1 节保留 CR 总状态，但不再放 Bug 每日新增/解决折线图。"""
    md, err = pa.generate_daily_report('EKSANTOS', reporter='Wang Yongshuo')
    assert md and err is None, err
    html = _render(md)

    assert '<svg' not in md and '<polyline' not in md, '日报不应再有内联折线图'
    assert '<svg' not in html, '日报 HTML 中不应再出现折线图'

    # 总体状态行：AIW 模板用引用块承载，必须在执行摘要内且包含完整口径字段
    es = md.split('### 1. 执行摘要', 1)[1].split('### 2. 关键问题', 1)[0]
    status = [l for l in es.splitlines() if l.startswith('> **')]
    assert status, '执行摘要缺少总体状态行'
    head = status[0]
    for token in ('条未解决', '个 Blocker', '个 Critical', '条未解决 BC'):
        assert token in head, f'总体状态行缺少字段: {token} -> {head[:120]}'
    for token in ('健康', '条非 Bug 单不计入评分'):
        assert token in es, f'执行摘要缺少数据口径: {token}'
