# -*- coding: utf-8 -*-
"""阶段门禁：模板初始化、自动项判定、签核留痕、就绪度口径。

全部使用 tmp_path 内的独立 SQLite，不碰真实 data/users.db。
"""
import datetime
import os
import sys

import pytest
from sqlalchemy import create_engine

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from db import gates as db_gates  # noqa: E402
from services import gates as svc  # noqa: E402

PROJECT = 'EKGATE'
TODAY = datetime.date(2026, 12, 15)


@pytest.fixture()
def env(monkeypatch, tmp_path):
    engine = create_engine('sqlite:///%s' % (tmp_path / 'gates.db'))
    monkeypatch.setattr(db_gates, 'engine', engine)
    db_gates._ensure_tables()
    return engine


def _patch_snapshot(monkeypatch, blocker=0, bc=0, fail=0, has_data=True):
    metrics = {'snap': {'generated_at': '2026-12-15 12:00:00'} if has_data else {},
               'blocker': blocker, 'bc': bc, 'fail': fail,
               'has_data': has_data,
               'snap_time': '2026-12-15 12:00:00' if has_data else ''}
    monkeypatch.setattr(svc, '_snap_metrics', lambda key: metrics)


def _patch_deps(monkeypatch, total=0, open_=0, worst=''):
    monkeypatch.setattr(svc, '_dep_state', lambda key, phase: {
        'total': total, 'open': open_, 'worst': worst, 'breach_days': 0})


def _patch_gate(monkeypatch, name=None):
    monkeypatch.setattr(svc, 'portfolio', None, raising=False)
    import services.portfolio as pf
    monkeypatch.setattr(pf, 'next_gate',
                        lambda key, today=None: ({'name': name, 'date': '2027-01-10',
                                                  'days_left': 26} if name else None))


def test_match_phase():
    assert svc.match_phase('CP1 Gate') == 'CP1'
    assert svc.match_phase('MR0') == 'MR0'
    assert svc.match_phase('Global Launch') == 'Launch'
    assert svc.match_phase('') is None
    assert svc.match_phase('Sprint 12') is None


def test_ensure_project_idempotent(env):
    n1 = svc.ensure_project(PROJECT)
    n2 = svc.ensure_project(PROJECT)
    assert n1 > 0
    assert n2 == 0, '重复初始化不应新增条目'
    items = db_gates.list_items(PROJECT)
    assert len(items) == sum(len(v) for v in svc.TEMPLATES.values())


def test_auto_items_block_gate(env, monkeypatch):
    _patch_snapshot(monkeypatch, blocker=3, bc=12, fail=4)
    _patch_deps(monkeypatch)
    _patch_gate(monkeypatch, 'CP1')
    g = svc.evaluate(PROJECT, today=TODAY)
    assert g['phase'] == 'CP1'
    assert g['verdict'] == 'blocked'
    by_key = {i['item_key']: i for i in g['items']}
    assert by_key['blocker_zero']['status'] == 'at_risk'
    assert 'Blocker 3 条' in by_key['blocker_zero']['evidence']
    assert by_key['fail_modules_zero']['status'] == 'at_risk'
    # 阈值 10，12 条未达标
    assert by_key['bc_limit']['status'] == 'at_risk'
    # 判断类项目没人签，必然是 pending
    assert by_key['cert_plan']['status'] == 'pending'
    assert g['readiness'] < 1


def test_all_metric_pass_still_needs_signoff(env, monkeypatch):
    _patch_snapshot(monkeypatch, blocker=0, bc=0, fail=0)
    _patch_deps(monkeypatch)
    _patch_gate(monkeypatch, 'CP1')
    g = svc.evaluate(PROJECT, today=TODAY)
    assert g['verdict'] == 'incomplete'
    assert any(i['status'] == 'pending' for i in g['items'])


def test_signoff_makes_phase_ready(env, monkeypatch):
    _patch_snapshot(monkeypatch, blocker=0, bc=0, fail=0)
    _patch_deps(monkeypatch)
    _patch_gate(monkeypatch, 'CP1')
    svc.sign(PROJECT, 'CP1', 'cert_plan', status='met',
             signed_by='wangys38', evidence_text='TTIA 测试计划 v1.2 已提交')
    g = svc.evaluate(PROJECT, today=TODAY)
    by_key = {i['item_key']: i for i in g['items']}
    assert by_key['cert_plan']['status'] == 'met'
    assert 'wangys38' in by_key['cert_plan']['evidence']
    assert g['verdict'] == 'ready'
    assert g['readiness'] == 1


def test_signoff_requires_evidence(env):
    with pytest.raises(ValueError):
        svc.sign(PROJECT, 'CP1', 'cert_plan', status='met', signed_by='x',
                 evidence_text='   ')


def test_signoff_rejects_unknown_status(env):
    with pytest.raises(ValueError):
        svc.sign(PROJECT, 'CP1', 'cert_plan', status='done', signed_by='x',
                 evidence_text='whatever')


def test_latest_signoff_wins(env, monkeypatch):
    _patch_snapshot(monkeypatch, blocker=0, bc=0, fail=0)
    _patch_deps(monkeypatch)
    _patch_gate(monkeypatch, 'CP1')
    svc.sign(PROJECT, 'CP1', 'cert_plan', status='met', signed_by='a',
             evidence_text='第一版计划')
    svc.sign(PROJECT, 'CP1', 'cert_plan', status='waived', signed_by='b',
             evidence_text='客户同意先放行')
    signs = db_gates.latest_signoffs(PROJECT, 'CP1')
    assert signs['cert_plan']['status'] == 'waived'
    assert signs['cert_plan']['signed_by'] == 'b'
    g = svc.evaluate(PROJECT, today=TODAY)
    assert {i['item_key']: i for i in g['items']}['cert_plan']['status'] == 'waived'


def test_dependency_item_reflects_ledger(env, monkeypatch):
    _patch_snapshot(monkeypatch, blocker=0, bc=0, fail=0)
    _patch_deps(monkeypatch, total=2, open_=1, worst='Cloud IDP 环境')
    _patch_gate(monkeypatch, 'CP1')
    g = svc.evaluate(PROJECT, today=TODAY)
    dep = {i['item_key']: i for i in g['items']}['deps_delivered']
    assert dep['status'] == 'at_risk'
    assert 'Cloud IDP 环境' in dep['evidence']


def test_waived_counts_as_pass(env, monkeypatch):
    _patch_snapshot(monkeypatch, blocker=0, bc=0, fail=0)
    _patch_deps(monkeypatch)
    _patch_gate(monkeypatch, 'CP1')
    svc.sign(PROJECT, 'CP1', 'cert_plan', status='waived', signed_by='wangys38',
             evidence_text='客户同意先放行，下周补交')
    g = svc.evaluate(PROJECT, today=TODAY)
    assert {i['item_key']: i for i in g['items']}['cert_plan']['status'] == 'waived'
    assert g['verdict'] == 'ready'


def test_rejected_is_a_conclusion_not_pending(env, monkeypatch):
    _patch_snapshot(monkeypatch, blocker=0, bc=0, fail=0)
    _patch_deps(monkeypatch)
    _patch_gate(monkeypatch, 'CP1')
    svc.sign(PROJECT, 'CP1', 'cert_plan', status='rejected', signed_by='qa',
             evidence_text='缺 TTIA 报告，退回')
    g = svc.evaluate(PROJECT, today=TODAY)
    item = {i['item_key']: i for i in g['items']}['cert_plan']
    assert item['status'] == 'rejected'
    assert item['status_cn'] == '已驳回'
    assert g['verdict'] == 'blocked'
    assert [b['item_key'] for b in g['blocks']] == ['cert_plan']


def test_no_gate_in_plan_falls_back_to_first_phase(env, monkeypatch):
    _patch_snapshot(monkeypatch)
    _patch_deps(monkeypatch)
    _patch_gate(monkeypatch, None)
    g = svc.evaluate(PROJECT, today=TODAY)
    assert g['phase'] == 'CP0'


def test_phase_order_is_npi_not_alphabetical(env, monkeypatch):
    _patch_snapshot(monkeypatch)
    _patch_deps(monkeypatch)
    _patch_gate(monkeypatch, None)
    g = svc.evaluate(PROJECT, today=TODAY)
    codes = [p['code'] for p in g['phases']]
    assert codes == ['CP0', 'CP1', 'MR0', 'SR6', 'Launch']


def test_explicit_phase_survives_case_normalisation(env, monkeypatch):
    """传 phase='Launch' 不能被大小写规范化掉回落到 CP0。"""
    _patch_snapshot(monkeypatch, blocker=1)
    _patch_deps(monkeypatch)
    _patch_gate(monkeypatch, 'CP0')
    g = svc.evaluate(PROJECT, phase='Launch', today=TODAY)
    assert g['phase'] == 'Launch'
    assert g['phase_name'].startswith('Launch')
    g2 = svc.evaluate(PROJECT, phase='launch', today=TODAY)
    assert g2['phase'] == 'Launch'