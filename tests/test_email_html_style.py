# -*- coding: utf-8 -*-
"""邮件排版（v13.3.44）：智能体发出的邮件改成黑白极简 + Outlook 桌面端可渲染。

旧模板的三个丑点：
1. 页头用 linear-gradient 紫底白字 → Outlook（Word 引擎）不支持渐变，页头变成一大块空白；
2. 表头 th 用渐变底 + 白字 → 渐变不渲染后白字白底，表头一行看不见字；
3. 紫色渐变 / 蓝色左边框等彩色装饰，与整体黑白极简风格不一致。

这里锁定修复后的效果：纯色深色页头 + 浅灰表头深色字 + 全内联样式 + 保留 <thead> 结构。
"""
import re

from services import agent_tools
from version import version_label

SAMPLE_MD = """# Feature Dev Plan（ARL CP0-CP2）

> 四轨：Protocol Define / Companion App / Device / Integration Ready

- 项目：Arceau_lite（EKARCEAULT）
- 计划周期：2026-12-03 ~ 2027-01-02
- 共 26 个节点（里程碑 3 个）

## 关键里程碑

| 里程碑 | 计划日期 | 状态 |
| --- | --- | --- |
| CP0 节点 | 2026-12-07 | 已完成 |
| CP1 节点 | 2026-12-19 | 进行中 |
| CP2 节点 | 2027-01-02 | 未开始 |
"""


def _html(subject='Arceau_lite 项目计划：Feature Dev Plan（ARL CP0-CP2） - 2026-12-22', ctx=None):
    return agent_tools._render_agent_email_html(
        SAMPLE_MD, subject=subject,
        ctx_data=ctx if ctx is not None else {'project_key': 'EKARCEAULT'})


def test_no_gradient_or_purple_slop():
    html = _html()
    for slop in ('linear-gradient', '#667eea', '#764ba2', '#667eea', 'box-shadow', 'opacity'):
        assert slop not in html, slop
    assert '#1d1d1f' in html and '#f5f5f7' in html


def test_header_is_solid_dark_with_visible_white_title():
    html = _html(ctx={'project_snapshot': {'project_name': 'Arceau_lite'}})
    assert 'background-color:#1d1d1f' in html
    assert 'POTENTIAL TOOLS · 项目计划' in html
    assert 'color:#ffffff' in html and '>Arceau_lite<' in html


def test_table_header_has_dark_text_on_light_gray():
    html = _html()
    assert '<thead' in html
    assert '<th style="background-color:#f5f5f7; color:#1d1d1f;' in html
    assert 'color:#ffffff' not in html.split('<table')[1].split('</table>')[0]
    assert html.count('<th style=') == 3


def test_thead_tag_is_not_mangled_by_th_rule():
    html = _html()
    assert '<thead>' in html
    assert '<thead style' not in html
    assert not re.search(r'<th style="[^"]*">ead>', html)
    assert '</th style' not in html


def test_pre_block_is_not_mangled_by_p_rule():
    html = agent_tools._render_agent_email_html('```\ncode x\n```', subject='通知', ctx_data={})
    assert '<pre style=' in html and '<pre>' not in html
    assert '>re' not in html


def test_tables_keep_rows_without_br():
    html = _html()
    for table in re.findall(r'<table.*?</table>', html, flags=re.S):
        assert '<br' not in table
    assert 'CP1 节点' in html and '进行中' in html


def test_footer_uses_version_label():
    html = _html()
    assert ('Potential Tools %s' % version_label()) in html


def test_title_falls_back_to_markdown_project_line_without_ctx():
    html = _html(ctx={})
    assert '>Arceau_lite<' in html


def test_kind_label_follows_subject():
    assert '· 项目日报' in _html(subject='【项目日报】Arceau_lite - 2026-12-22')
    assert '· 项目周报' in _html(subject='【项目周报】Santos - 2026-12-21')
    assert '· 项目通知' in _html(subject='关于下周评审')


def test_title_is_html_escaped():
    html = _html(ctx={'project_snapshot': {'project_name': '<b>X</b>'}})
    assert '<b>X</b>' not in html
    assert '&lt;b&gt;X&lt;/b&gt;' in html