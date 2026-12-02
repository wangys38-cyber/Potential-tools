# -*- coding: utf-8 -*-
"""v10.9 对外措辞：独立项目 Key 换成显示名，CR 号与内部标识保留。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from services import pa_common, pa_snapshot


def _fake_choices():
    return [{'key': 'EKSANTOS', 'name': 'Santos'},
            {'key': 'EKPASHA', 'name': 'Pasha'}]


def test_standalone_project_key_becomes_display_name(monkeypatch):
    monkeypatch.setattr(pa_snapshot, 'list_project_choices', _fake_choices)
    assert pa_common.localize_project_keys('EKSANTOS 本周有 12 个 Blocker。') == \
        'Santos 本周有 12 个 Blocker。'


def test_cr_id_keeps_project_key(monkeypatch):
    monkeypatch.setattr(pa_snapshot, 'list_project_choices', _fake_choices)
    text = 'EKSANTOS-9047 仍未关闭；EKSANTOS 项目整体正常。'
    out = pa_common.localize_project_keys(text)
    assert 'EKSANTOS-9047' in out
    assert out.startswith('EKSANTOS-9047')
    assert 'Santos 项目整体正常' in out


def test_backticked_jql_is_untouched(monkeypatch):
    monkeypatch.setattr(pa_snapshot, 'list_project_choices', _fake_choices)
    text = '查询 `project = EKSANTOS AND status != Closed` 的结果如下。'
    assert 'project = EKSANTOS' in pa_common.localize_project_keys(text)


def test_result_structure_keeps_internal_key_fields(monkeypatch):
    monkeypatch.setattr(pa_snapshot, 'list_project_choices', _fake_choices)
    result = {'project_key': 'EKSANTOS', 'message': 'EKSANTOS 完成',
              'steps': [{'tool_input': {'project_key': 'EKSANTOS'}, 'reasoning': '查 EKSANTOS'}]}
    out = pa_common.localize_result(result)
    assert out['project_key'] == 'EKSANTOS'
    assert out['steps'][0]['tool_input']['project_key'] == 'EKSANTOS'
    assert out['message'] == 'Santos 完成'
    assert out['steps'][0]['reasoning'] == '查 Santos'
