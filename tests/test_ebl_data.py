# -*- coding: utf-8 -*-
"""EBL 看板数据契约：解析器、payload、日报模块。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from services import ebl_data
from services import ebl_scraper
from services import pa_report


SAMPLE_TEXT = """EBL
The improvement comparison of each firmware of EBL75th compared to the previous firmware
6
8
10
12
14
75th_day
v1.71
v1.75
v1.82
v1.84
v1.87
v1.97
v1.101.3
v1.101.7
v1.101.16
v1.101.17.3
v1.101.17.5
v1.101.17.7
13.18
10.06
6.00
10.50
10.00
9.98
11.76
10.83
10.42
7.94
8.46
8.59
Data Last Updated: 11/12/2026 7:06:00 PM
"""


def test_parse_report_text_reads_firmware_series():
    result = ebl_scraper.parse_report_text(SAMPLE_TEXT)
    assert result, '应当解析出固件序列'
    assert len(result['series']) == 12
    assert result['series'][0]['firmware'] == 'v1.71'
    assert result['series'][-1] == {'firmware': 'v1.101.17.7', 'ebl75_days': 8.59, 'record_count': None}
    assert result['data_updated'] == '2026-11-12 19:06'


def test_parse_report_text_rejects_unknown_layout():
    assert ebl_scraper.parse_report_text('no chart here') is None
    broken = SAMPLE_TEXT.replace('8.59\n', '', 1)
    assert ebl_scraper.parse_report_text(broken) is None


class _FakeLocator:
    def __init__(self, text):
        self._text = text

    def inner_text(self, timeout=0):
        return self._text


class _FakeFrame:
    def __init__(self, text):
        self._text = text

    def locator(self, selector):
        return _FakeLocator(self._text)


class _FakePage:
    def __init__(self, body_text, frame_texts):
        self._body_text = body_text
        self.frames = [_FakeFrame(body_text)] + [_FakeFrame(text) for text in frame_texts]

    def locator(self, selector):
        return _FakeLocator(self._body_text)


def test_chart_in_page_combines_title_and_child_frame():
    frame_text = """0
6
8
10
12
14
16
75th_day
v1.71
v1.75
v1.82
v1.84
v1.87
v1.97
v1.101.3
v1.101.7
v1.101.16
v1.101.17.3
v1.101.17.5
v1.101.17.7
14.03
10.05
6
13.44
13.86
9.43
10.27
10.83
10.37
8.21
7.94
8.39"""
    page = _FakePage(
        'IoT SW Dev\n' + ebl_scraper.CHART_TITLE + '\nEBL/CBL 75 persent\n9.61',
        [frame_text],
    )
    parsed, text = ebl_scraper._chart_in_page(page)
    assert parsed, '跨 iframe 的标题与固件数据应当能被解析'
    assert len(parsed['series']) == 12
    assert parsed['series'][0]['firmware'] == 'v1.71'
    assert parsed['series'][-1]['ebl75_days'] == 8.39
    assert '75th_day' in text


def test_payload_marks_latest_three_newest_first():
    payload = ebl_data.build_payload('EKSANTOS')
    assert payload['ok'] is True
    # 固件版本数随 EBL 数据同步变化，只约束"有足够历史可比"，不锁死具体条数
    assert payload['summary']['series_count'] >= 3
    series = payload['series']
    newest = series[-1]['firmware']
    assert payload['summary']['latest_firmware'] == newest
    assert [row['firmware'] for row in payload['latest']] == [
        row['firmware'] for row in series[-3:]
    ][::-1]
    values = {row['firmware']: row['ebl75_days'] for row in series}
    assert payload['latest'][0]['delta'] == round(values[newest] - series[-2]['ebl75_days'], 2)


def test_report_lines_are_self_contained_and_never_raise():
    lines = ebl_data.build_report_lines('EKSANTOS', 5)
    text = '\n'.join(lines)
    assert text.startswith('### 5. EBL 电池寿命')
    assert 'v1.101.17.7' in text
    assert '| 指标 | 当前 | 说明 |' in text
    assert '| 固件 | EBL 75th（天） | 环比 |' in text
    assert '尚未同步 EBL 数据' not in text
    # 未配置数据源的项目不报错，仅提示暂无数据
    other = '\n'.join(ebl_data.build_report_lines('EKHARMONY', 5))
    assert '尚无' in other or '暂无' in other or '未配置' in other


def test_daily_report_contract_has_seven_sections_for_ebl_project():
    # EBL 作为第 5 节下的 5.x 子节，不再单独占用章节号，便于跨项目横向对比
    assert pa_report.DAILY_REPORT_SECTIONS_WITH_EBL[4] == '### 5. 项目进展'
    assert pa_report.DAILY_REPORT_SECTIONS_WITH_EBL[5] == '### 6. 质量指标与趋势'
    assert pa_report.DAILY_REPORT_SECTIONS_WITH_EBL[6] == '### 7. 附录'
    assert pa_report.DAILY_REPORT_SECTIONS[4] == '### 5. 项目进展'
    assert pa_report.DAILY_REPORT_SECTIONS[5] == '### 6. 质量指标与趋势'
