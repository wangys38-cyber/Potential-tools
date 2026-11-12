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
    md, err = generate_daily_report("EKSANTOS")
    assert err is None
    sec3 = md.split("### 3. ACTION ITEMS", 1)[1].split("### 4. MILESTONE", 1)[0]
    rows = [l for l in sec3.splitlines() if l.startswith("| P1 |") or l.startswith("| P2 |")]
    assert rows
    p1 = [r for r in rows if r.startswith("| P1 |")]
    assert all("| MR0 |" in r for r in p1), p1
    # P1 必须压在 MR0 FC 之前（11-13）；台账会保留首次 due，所以断言上界而不是固定值
    p1_due = [r.strip("|").split("|")[3].strip() for r in p1]
    assert all(d <= "2026-11-13" for d in p1_due), p1_due
    p2 = [r for r in rows if r.startswith("| P2 |")]
    p2_due = [r.strip("|").split("|")[3].strip() for r in p2]
    assert p2 and all(d >= "2026-11-25" for d in p2_due), p2_due
    assert all("| CF |" in r for r in p2), p2
    sec4 = md.split("### 4. MILESTONE READINESS", 1)[1].split("### 5.", 1)[0]
    assert "MR0 FC" in sec4 and "Plan library" in sec4
    assert "SR4/FC" not in sec4


def test_gate_burndown_and_decision_gate_are_present():
    from services.pa_report import generate_daily_report
    md, err = generate_daily_report("EKSANTOS")
    assert err is None
    assert "**Gate Burn-down:**" in md and "working day(s) to MR0 FC" in md
    dec = md.split("**DECISIONS NEEDED**", 1)[1].split("### 4.", 1)[0]
    assert "| Gate Protected |" in dec
    assert dec.count("| MR0 |") == 4


def test_project_without_plan_falls_back_to_config_table():
    from services.pa_report import generate_daily_report
    md, err = generate_daily_report("EKHARMONY")
    assert err is None
    sec4 = md.split("### 4. MILESTONE READINESS", 1)[1].split("### 5.", 1)[0]
    assert "| Milestone | Planned Date | Actual Date | Schedule Gap |" in sec4
