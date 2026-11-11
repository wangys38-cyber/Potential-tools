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


def test_daily_report_has_bug_trend_chart_and_overall_status():
    """日报第 1 节末尾要有 Bug 每日新增/解决折线图，并压一行 CR 总状态。"""
    md, err = pa.generate_daily_report('EKSANTOS', reporter='Wang Yongshuo')
    assert md and err is None, err
    html = _render(md)

    # 折线图：两条系列（新增 / 解决），且不能被渲染器吃掉
    assert '<svg' in md and '<polyline' in md, '日报缺少内联折线图'
    assert '<svg' in html, '折线图未被 python-markdown 保留'

    # 一行总状态：必须在 EXECUTIVE SUMMARY 内，且是最后一行的内容
    es = md.split('### 1. EXECUTIVE SUMMARY', 1)[1].split('### 2. KEY ISSUES', 1)[0]
    bullets = [l for l in es.splitlines() if l.startswith('- **')]
    assert bullets[-1].startswith('- **CR Overall Status (Bug-only):**'), bullets[-1][:80]
    for token in ('bugs tracked', 'open BC', 'module pass', 'health', 'non-Bug issue(s) excluded'):
        assert token in bullets[-1], f'CR 总状态缺少字段: {token}'
