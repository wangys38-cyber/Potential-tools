# -*- coding: utf-8 -*-
"""计划库里程碑回归：Primary Milestone 必须随 /plan-generator 的当前阶段走。"""
import datetime
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from services.plan_schedule import build_schedule


def _n(i, name, date, status, category="", milestone=True):
    return {"index": i, "name": name, "category": category, "date": date,
            "isMilestone": milestone, "status": status}


def test_mr0_gate_wins_over_other_in_progress_nodes():
    nodes = [
        _n(10, "RRR", "2026-08-20", "in-progress"),
        _n(48, "LC (FC1)", "2026-10-30", "in-progress"),
        _n(47, "launch", "2026-10-31", "done"),
        _n(49, "MR0 start", "2026-10-26", "in-progress", category="MR0"),
        _n(50, "MR0 FC", "2026-11-16", "pending", category="MR0"),
        _n(51, "DF", "2026-11-17", "pending"),
        _n(52, "CF", "2026-11-24", "pending"),
        _n(53, "RRR", "2026-12-02", "pending"),
        _n(54, "Launch", "2026-12-10", "pending"),
    ]
    s = build_schedule(nodes, today=datetime.date(2026, 11, 11))
    assert s["primary_label"] == "MR0"
    assert s["primary"]["name"] == "MR0 FC"
    assert s["gate_date"] == datetime.date(2026, 11, 16)
    names = [m["name"] for m in s["milestones"]]
    assert names == ["MR0 start", "MR0 FC", "DF", "CF", "RRR", "Launch"]
    assert "LC (FC1)" not in names


def test_santos_report_uses_mr0_everywhere():
    from services.pa_report import generate_daily_report
    from services.plan_schedule import get_plan_schedule
    md, err = generate_daily_report("EKSANTOS")
    assert err is None
    # 行动项的保护 Gate 按截止日落在哪个里程碑来选（_milestone_for_due），
    # 随着日期推移会从当前阶段推进到后续节点，因此不能写死 "| MR0 |"；
    # 真正要守的是「Gate 名必须来自计划库当前主计划」，不能用通用 Device SW 计划的节点。
    # 阶段起点返回阶段名（category），其它档返回里程碑名（MR1 FC / DF / CF / RRR），两者都合法。
    sched = get_plan_schedule("Santos", project_key="EKSANTOS")
    assert sched
    plan_gates = {m["name"] for m in sched["milestones"]}
    plan_phases = {m.get("category") for m in sched["milestones"] if m.get("category")}
    allowed = plan_gates | plan_phases
    primary_name = sched["primary"]["name"]
    assert primary_name in plan_gates
    sec3 = md.split("### 3. 行动项与待决策", 1)[1].split("### 4. 里程碑就绪", 1)[0]
    rows = [l for l in sec3.splitlines() if l.startswith("| P1 |") or l.startswith("| P2 |")]
    assert rows, sec3[:400]
    for row in rows:
        cells = [c.strip() for c in row.strip().strip("|").split("|")]
        assert cells[4] in allowed, row
    assert "SR4/FC" not in sec3
    sec4 = md.split("### 4. 里程碑就绪", 1)[1].split("### 5.", 1)[0]
    # 当前主里程碑由计划库决定（MR1 plan 入库后自动切到 MR1 FC，不再写死 MR0）
    assert primary_name in sec4 and "计划库" in sec4
    assert "SR4/FC" not in sec4


def test_project_without_plan_falls_back_to_config_table():
    from services.pa_report import generate_daily_report
    md, err = generate_daily_report("EKHARMONY")
    assert err is None
    sec4 = md.split("### 4. 里程碑就绪", 1)[1].split("### 5.", 1)[0]
    assert "| 里程碑 | 计划日期 | 实际日期 | 排期偏差 | 偏差 / 风险说明 |" in sec4
