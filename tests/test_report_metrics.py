# -*- coding: utf-8 -*-
"""v10.4 报表口径回归：Previous/Stale/Reopen 来自历史与快照，不再整行 Not Available。

用合成快照做确定性断言，不依赖实时 Jira；另有真实快照的不变量校验。
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from services import pa_report as pa
from services import cr_status_summary as crs


def _issue(id_, sev, status, created, module="M1"):
    return {"id": id_, "title": f"{id_} issue", "module": module, "sev": sev,
            "sev_raw": sev.title(), "status": status, "developer": "dev",
            "labels": "", "num": int(id_.split("-")[-1]), "created": created, "updated": created}


def _snap(open_blockers, open_criticals, stale_created="2025-01-01", reopen=0):
    issues = []
    for i in range(open_blockers):
        issues.append(_issue(f"T-{i+1}", "blocker", "In Progress" if i else "Reopened", stale_created))
    for i in range(open_criticals):
        issues.append(_issue(f"T-{100+i}", "critical", "New", stale_created))
    total = 100
    unresolved = open_blockers + open_criticals + 5
    stats = {"total": total, "unresolved": unresolved, "bc_unresolved": open_blockers + open_criticals,
             "fail": 2, "pass": 8, "modules": 10, "non_bug_total": 7}
    sev_totals = {
        "blocker": {"total": open_blockers + 1, "resolved": 1},
        "critical": {"total": open_criticals + 2, "resolved": 2},
        "major": {"total": 3, "resolved": 3},
    }
    daily = [{"date": f"2026-11-{d:02d}", "new_count": 1, "resolved_count": 2} for d in range(1, 12)]
    return {
        "project_key": "EKHARMONY", "project_name": "Harmony", "generated_at": "2026-11-11 10:00",
        "stats": stats, "summary": {}, "severity_totals": sev_totals,
        "unresolved_bc": issues, "unresolved_status_counts": {"New": 5, "Reopened": reopen},
        "daily_stats": daily, "modules": [
            {"module": "M1", "fail": True, "bc": open_blockers + open_criticals, "b": open_blockers,
             "c": open_criticals, "unresolved": unresolved, "total": total, "top_list": issues[:2]},
            {"module": "M2", "fail": False, "bc": 0, "b": 0, "c": 0, "unresolved": 0, "total": 10, "top_list": []},
        ],
    }


def _rows(md):
    section = md.split("### 6. 质量指标与趋势", 1)[1].split("### 7. 附录", 1)[0]
    out = {}
    for line in section.splitlines():
        if line.startswith("| ") and not line.startswith("| 指标") and not line.startswith("|---"):
            cells = [c.strip() for c in line.strip("|").split("|")]
            out[cells[0]] = cells
    return out


def test_previous_stale_reopen_are_populated(monkeypatch):
    cur = _snap(open_blockers=3, open_criticals=2, stale_created="2025-01-01", reopen=2)
    base = _snap(open_blockers=5, open_criticals=4, stale_created="2025-01-01", reopen=1)
    monkeypatch.setattr(pa, "load_snapshot", lambda key: cur)
    monkeypatch.setattr(pa, "_load_baseline", lambda key, snap, **kwargs: {
        "available": True, "day": "2026-11-10", "snap": base, "reason": "",
        "gap_days": 1, "coverage_days": 5,
    })

    md, err = pa.generate_daily_report("EKHARMONY")
    assert err is None
    rows = _rows(md)

    # 每行都有上期值，不再是整列暂不可用
    for label in ("Blocker（未解决）", "Critical（未解决）", "未解决 BC", "累计关闭率 %",
                  "未解决率 %", "模块通过率 %", "重开", "超期 BC（>30 天）"):
        assert rows[label][1] != "暂不可用", label
        assert rows[label][3] != "暂不可用", label

    assert rows["Blocker（未解决）"][1:4] == ["5", "3", "-2"]
    assert rows["超期 BC（>30 天）"][1:4] == ["9", "5", "-4"]
    assert rows["重开"][1:4] == ["1", "2", "+1"]
    assert "基线 2026-11-10" in md
    assert "历史覆盖 5 天" in md


def test_no_baseline_degrades_with_reason(monkeypatch):
    cur = _snap(open_blockers=3, open_criticals=2)
    monkeypatch.setattr(pa, "load_snapshot", lambda key: cur)
    monkeypatch.setattr(pa, "_load_baseline", lambda key, snap, **kwargs: {
        "available": False, "day": None, "snap": None,
        "reason": "Fewer than 2 archived snapshots", "coverage_days": 1,
    })
    md, err = pa.generate_daily_report("EKHARMONY")
    assert err is None
    assert "基线不可用（Fewer than 2 archived snapshots）" in md
    assert "暂不可用（Fewer than 2 archived snapshots）" in md


def test_review_resolved_switch_default_off(monkeypatch):
    monkeypatch.delenv("PA_REVIEW_RESOLVED_TERMINAL", raising=False)
    assert crs._is_resolved("Review Resolved") is False
    monkeypatch.setenv("PA_REVIEW_RESOLVED_TERMINAL", "1")
    assert crs._is_resolved("Review Resolved") is True


def test_weekly_report_uses_neutral_svg():
    md, err = pa.generate_weekly_report("EKSANTOS")
    assert md and err is None, err
    assert "<svg" in md and "<polyline" in md, "周报缺少 SVG 折线"
    assert "#8B5CF6" not in md, "周报仍在使用紫色柱状图配色"


def test_weekly_report_aligns_metrics_and_gate():
    md, err = pa.generate_weekly_report("EKSANTOS")
    assert md and err is None, err
    # 累计关闭率和当期未解决率必须分开写，不再用一个「解决率」冒充两者
    assert "累计关闭率" in md and "未解决率（当期）" in md
    assert "| 解决率 |" not in md
    # 计划库 gate 进入周报，且给出保护该 gate 的关闭节奏（Gate 名取自计划库当前主里程碑）
    from services.plan_schedule import get_plan_schedule
    sched = get_plan_schedule("Santos", project_key="EKSANTOS")
    assert sched
    assert "下一 Gate" in md and sched["primary"]["name"] in md
    assert "Gate Burn-down" in md
    # 占比低于 30% 时不能报成 100%（布尔误判回归）
    assert "100.0%" not in md, "FAIL/未解决占比被算成 100%"


def test_snap_metrics_legacy_snapshot_fallback():
    """v10.3.2 之前的历史归档没有 severity_totals，要从 summary 的计数回退。"""
    snap = {
        "generated_at": "2026-11-11 10:00",
        "stats": {"total": 100, "unresolved": 40, "bc_unresolved": 10, "fail": 1, "pass": 9},
        "summary": {"critical_total": 30, "critical_resolved": 25},
        "unresolved_bc": [_issue("T-1", "blocker", "New", "2026-10-01")],
    }
    m = pa._snap_metrics(snap)
    assert m["critical"] == 5
    assert m["reopen"] == 0
    assert m["stale"] == 1  # 2026-10-01 距快照日 41 天，超过 30 天


def test_stale_items_ignore_missing_dates():
    snap = {"generated_at": "2026-11-11 10:00", "unresolved_bc": [
        {"id": "T-1", "sev": "critical", "created": ""},
        {"id": "T-2", "sev": "blocker", "created": "not-a-date"},
    ]}
    assert pa._stale_items(snap) == []


def test_report_health_matches_health_score():
    snap = pa.load_snapshot("EKHARMONY")
    if not snap:
        return
    md, err = pa.generate_daily_report("EKHARMONY")
    assert err is None
    score, _ = pa.health_score(snap)
    assert f"报告健康分 {score}/100" in md


def test_chart_30_day_window(monkeypatch):
    daily = [{"date": f"2026-10-{d:02d}", "new_count": d % 3, "resolved_count": d % 2}
             for d in range(1, 31)]
    svg = pa._generate_daily_bug_svg(daily, days=30)
    assert "<svg" in svg and "<polyline" in svg
    # 30 天窗口只画最后 30 个点，首尾日期都在
    assert "10-01" in svg and "10-30" in svg
    assert svg.count("<circle") >= 4  # 两个系列末值点 + 图例点


def test_chart_png_for_email_uses_same_daily_data():
    import io
    from PIL import Image
    daily = [{"date": f"2026-10-{d:02d}", "new_count": d % 3,
              "resolved_count": d % 2} for d in range(1, 31)]
    png = pa._generate_daily_bug_png(daily, days=30, title="Bug Daily New vs Resolved")
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    image = Image.open(io.BytesIO(png))
    assert image.size == (720, 240)


def test_daily_report_has_no_chart_and_keeps_risk_trend():
    md, err = pa.generate_daily_report("EKSANTOS", reporter="Wang Yongshuo")
    assert err is None
    assert "<svg" not in md and "<polyline" not in md
    assert "Bug 每日新增 vs 已解决" not in md
    assert "**风险趋势：**" in md


def test_cached_snapshot_invariants():
    path = os.path.join(ROOT, "data", "project_cache", "EKHARMONY.json")
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        snap = json.load(f)
    stats = snap.get("stats", {})
    assert stats.get("total") == snap.get("bug_total") == stats.get("bug_total")
    assert stats.get("total", 0) + stats.get("non_bug_total", 0) == stats.get("total_all", 0)
    sev = snap.get("severity_totals") or {}
    if sev:
        assert sum(v.get("total", 0) for v in sev.values()) == stats.get("total")
