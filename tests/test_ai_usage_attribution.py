"""AI 用量归因与月度阈值（V13 P1-4）。

锁住三件事：标签能落到 jsonl、summary 能按项目/用途聚合、超阈值只在预警里
提醒一次（不阻断调用）。
"""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import ai_utils  # noqa: E402
from services.ai import usage as ai_usage  # noqa: E402


CFG = {'provider': 'deepseek', 'model': 'deepseek-chat', 'role': 'primary'}


@pytest.fixture
def usage_file(tmp_path, monkeypatch):
    path = tmp_path / 'ai_usage.jsonl'
    monkeypatch.setattr(ai_utils, '_USAGE_PATH', str(path))
    monkeypatch.setattr(ai_usage, 'USAGE_PATH', str(path))
    monkeypatch.setattr(ai_usage, 'BUDGET_PATH', str(tmp_path / 'budget.json'))
    return path


def _rows(path):
    with open(path, 'r', encoding='utf-8') as fh:
        return [json.loads(line) for line in fh if line.strip()]


def test_usage_tag_lands_in_jsonl(usage_file):
    with ai_utils.usage_tag(project_key='ekarcea', feature='chat'):
        ai_utils._record_usage(CFG, True, 120, usage={'total_tokens': 300})

    row = _rows(usage_file)[0]
    assert row['project_key'] == 'EKARCEA'
    assert row['feature'] == 'chat'
    assert row['tokens']['total'] == 300


def test_explicit_tag_overrides_context(usage_file):
    with ai_utils.usage_tag(project_key='EKSANTOS', feature='chat'):
        ai_utils._record_usage(CFG, True, 90, feature='vision')

    row = _rows(usage_file)[0]
    assert row['project_key'] == 'EKSANTOS'
    assert row['feature'] == 'vision'


def test_tag_does_not_leak_after_context(usage_file):
    with ai_utils.usage_tag(project_key='EKATLAS', feature='translate'):
        pass
    ai_utils._record_usage(CFG, True, 50)
    assert _rows(usage_file)[0]['project_key'] == ''


def test_summary_groups_by_project_and_feature(usage_file):
    with ai_utils.usage_tag(project_key='EKARCEAULT', feature='chat'):
        ai_utils._record_usage(CFG, True, 100, usage={'total_tokens': 200})
        ai_utils._record_usage(CFG, False, 200, error='429')
    with ai_utils.usage_tag(feature='translate'):
        ai_utils._record_usage(CFG, True, 80, usage={'total_tokens': 50})

    data = ai_usage.summary(7)

    assert data['totals']['calls'] == 3
    assert data['totals']['tokens'] == 250
    projects = {p['project_key']: p for p in data['projects']}
    assert projects['EKARCEAULT']['calls'] == 2
    assert projects['EKARCEAULT']['tokens'] == 200
    assert projects['EKARCEAULT']['failed'] == 1
    assert ai_usage.UNLABELED in projects
    features = {f['feature']: f for f in data['features']}
    assert features['chat']['calls'] == 2
    assert features['translate']['tokens'] == 50
    assert data['unlabeled_calls'] == 1  # 只有 translate 那条没带 project_key


def test_budget_status_detects_over_limit(usage_file):
    with ai_utils.usage_tag(project_key='EKARCEAULT', feature='chat'):
        ai_utils._record_usage(CFG, True, 100, usage={'total_tokens': 900})
        ai_utils._record_usage(CFG, True, 100, usage={'total_tokens': 200})

    ai_usage.save_budget(monthly_tokens=1000)
    status = ai_usage.budget_status()

    assert status['configured'] is True
    assert status['tokens'] == 1100
    assert status['limits']['monthly_tokens']['over'] is True
    assert status['over'] is True


def test_budget_zero_means_unlimited(usage_file):
    ai_utils._record_usage(CFG, True, 100, usage={'total_tokens': 10 ** 6})
    ai_usage.save_budget(monthly_tokens=0, monthly_calls=0)
    status = ai_usage.budget_status()
    assert status['configured'] is False
    assert status['over'] is False


def test_alert_rule_fires_once_per_month(usage_file, monkeypatch):
    from services import alerts_rules

    monkeypatch.setattr(ai_usage, 'budget_status', lambda now=None: {
        'month': '2026-12', 'tokens': 1200, 'calls': 40, 'failed': 1,
        'configured': True,
        'limits': {'monthly_tokens': {'limit': 1000, 'used': 1200, 'ratio': 1.2, 'over': True}},
        'over': True,
    })
    alerts = alerts_rules.CHECKS['ai_budget'](None)
    assert len(alerts) == 1
    assert alerts[0]['rule'] == 'ai_budget'
    assert alerts[0]['fingerprint'] == 'ai_budget:2026-12:monthly_tokens'
    assert '1,200' in alerts[0]['detail']


def test_alert_rule_silent_when_under_budget(usage_file):
    from services import alerts_rules
    assert alerts_rules.CHECKS['ai_budget'](None) == []