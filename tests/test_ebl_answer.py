# -*- coding: utf-8 -*-
"""EBL / DOU 问答的回归测试。

用户实际踩到的问题：问「Santos的DOU数据」，被文档检索接管，答成几个月前的
「EBL 数据异常、仅持续 2 天、截止 10-14」。这里锁定：
1. DOU（含中文紧贴英文的写法）必须识别为 EBL 问题；
2. 有快照时直接给最新固件数值，不走检索；
3. 明确问 CR/Bug 时不接管。
"""
import pytest

from services import ebl_answer, ebl_data


@pytest.mark.parametrize('question', [
    'Santos的DOU数据',
    'Santos 的 DOU 数据',
    'santos dou',
    'Santos Days of Use',
    'Santos 续航怎么样',
    'Santos 的 EBL 75th',
    'Santos 待机能用几天',
])
def test_ebl_questions_detected(question):
    assert ebl_answer.is_ebl_question(question) is True


@pytest.mark.parametrize('question', [
    'Santos 电池相关的 Critical 有几个',
    'Santos 有哪些未解决 Blocker',
    'Santos 当前项目状态如何',
    'Arceau Lite 的 bringup 完成度',
])
def test_non_ebl_questions_ignored(question):
    assert ebl_answer.answer_for_question(question) is None


def _payload():
    return {
        'ok': True,
        'name': 'Santos',
        'summary': {
            'latest_value': 8.19,
            'latest_firmware': 'v1.101.17.11',
            'latest_delta': -0.24,
            'avg_latest_3': 8.77,
            'best': 23.81, 'best_firmware': 'v1.97',
            'worst': 6.0, 'worst_firmware': 'v1.82',
            'metric_label': 'EBL 75th', 'unit': '天',
        },
        'latest': [
            {'firmware': 'v1.101.17.11', 'value': 8.19, 'delta': -0.24},
            {'firmware': 'v1.101.17.7', 'value': 8.43, 'delta': -1.25},
            {'firmware': 'v1.101.17.5', 'value': 9.68, 'delta': 0.89},
        ],
        'source': {'as_of': '2026-12-15 14:24'},
        'captured_at': '2026-12-15 14:25:02',
        'sync': {'status': 'ok'},
        'freshness': {'state': 'fresh'},
    }


def test_answer_uses_snapshot(monkeypatch):
    monkeypatch.setattr(ebl_data, 'build_payload', lambda key: _payload())
    monkeypatch.setattr(ebl_data, 'get_project', lambda key: {'key': key, 'name': 'Santos'})

    ans = ebl_answer.answer_for_question('Santos的DOU数据')
    assert ans
    assert '8.19' in ans
    assert 'v1.101.17.11' in ans
    assert 'DOU' in ans
    assert '2026-12-15 14:24' in ans


def test_answer_without_snapshot_explains(monkeypatch):
    monkeypatch.setattr(ebl_data, 'build_payload', lambda key: {'ok': True, 'latest': []})
    monkeypatch.setattr(ebl_data, 'get_project', lambda key: {'key': key, 'name': 'Arceau_lite'})

    ans = ebl_answer.answer_for_question('Arceau Lite 的 DOU 数据')
    assert '还没有同步' in ans
    assert 'Arceau_lite' in ans


def test_stale_note(monkeypatch):
    payload = _payload()
    payload['freshness'] = {'state': 'stale', 'age_hours': 52}
    monkeypatch.setattr(ebl_data, 'build_payload', lambda key: payload)
    monkeypatch.setattr(ebl_data, 'get_project', lambda key: {'key': key, 'name': 'Santos'})

    ans = ebl_answer.answer_for_question('Santos 的 EBL')
    assert '52 小时未更新' in ans