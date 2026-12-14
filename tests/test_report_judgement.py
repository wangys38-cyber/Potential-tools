"""判断层（services/report_judgement.py）单测：规则命中、verdict、证据与降级。"""
import datetime

from services import report_judgement as rj


def _base(**kw):
    facts = {
        "project": "EKARCEAULT",
        "today": "2026-12-14",
        "snap_time": "2026-12-14 07:00",
        "snap_lag_hours": 2,
        "small_sample": False,
        "valid_total": 60,
        "unresolved": 40,
        "blocker": 2,
        "critical": 3,
        "bc_unresolved": 8,
        "prev_blocker": 2,
        "blocker_delta": 0,
        "blocker_items": [],
        "next_gate": None,
        "phase_risk": None,
        "fail_modules": [],
        "module_total": 30,
        "module_fail": 4,
        "fail_rate": 4 / 30,
        "stale_bc": 0,
        "net7": 0,
        "added7": 10,
        "resolved7": 10,
        "trend": "Stable",
        "spm": None,
        "due_soon": "2026-12-16",
        "due_mid": "2026-12-21",
        "due_gate": "2026-12-18",
    }
    facts.update(kw)
    return facts


def test_small_sample_is_gray_and_action_only():
    j = rj.assess(_base(small_sample=True, valid_total=2, blocker=0, unresolved=1))
    assert j["verdict"] == "Gray"
    assert j["risks"] == []
    assert j["actions"], "样本不足也必须给补数据的动作"
    assert "样本" in j["headline"]


def test_red_when_blocker_growth_and_mass():
    items = [
        {"key": "EKARCEAULT-31", "module": "BT", "created": "2026-12-10"},
        {"key": "EKARCEAULT-35", "module": "BT", "created": "2026-11-20"},
        {"key": "EKARCEAULT-40", "module": "BT", "created": "2026-12-12"},
    ]
    j = rj.assess(_base(blocker=6, prev_blocker=2, blocker_delta=4,
                        blocker_items=items,
                        next_gate={"name": "MR0", "date": "2026-12-20", "days_left": 6}))
    assert j["verdict"] == "Red"
    assert 1 <= len(j["risks"]) <= 3
    assert all(r["evidence"] for r in j["risks"]), "每条风险都必须可追溯"
    assert j["actions"] and len(j["actions"]) <= 3
    ids = {r["id"] for r in j["risks"]}
    assert "blocker_growth" in ids


def test_green_when_everything_calm():
    j = rj.assess(_base())
    assert j["verdict"] == "Green"
    assert j["risks"] == []


def test_phase_risk_outranks_generic_gate():
    j = rj.assess(_base(
        blocker=4, prev_blocker=4,
        next_gate={"name": "CP0 Gate", "date": "2026-12-16", "days_left": 2},
        phase_risk={"phase": "CP0", "gate": "2026-12-01", "late_days": 13,
                    "total": 23, "signed": 15, "pct": 65, "overdue": 4},
    ))
    ids = [r["id"] for r in j["risks"]]
    assert "phase_signoff" in ids
    assert "gate" not in ids, "同一现象不重复占位"


def test_stale_snapshot_adds_risk_and_lowers_confidence():
    j = rj.assess(_base(snap_lag_hours=96))
    ids = [r["id"] for r in j["risks"]]
    assert "stale_data" in ids
    assert j["confidence"] != "high"


def test_missing_fields_do_not_raise():
    j = rj.assess({})
    assert j["verdict"] in ("Gray", "Green", "Yellow", "Red")
    assert isinstance(j["risks"], list)


def test_render_lines_layout():
    j = rj.assess(_base(blocker=6, prev_blocker=2, blocker_delta=4,
                        blocker_items=[{"key": "EKARCEAULT-31", "created": "2026-11-20"}]))
    text = "\n".join(rj.render_lines(j))
    assert "判断：" in text
    assert "三个风险" in text
    assert "三个动作" in text
    assert "证据：" in text

def _fc(verdict, predicted=4, days_left=20, slope=-0.5, last=9):
    return {
        "verdict": verdict,
        "gate": {"name": "CP1", "date": "2027-01-02", "days_left": days_left},
        "blocker": {"last": last, "slope": slope, "predicted": predicted,
                    "points": 7, "required_per_day": 1.8, "current_per_day": 0.5,
                    "ratio": 3.6, "verdict": verdict},
    }


def test_forecast_reports_when_gate_rule_is_silent():
    # Gate 还有 20 天，_rule_gate 不报；但外推说按速度清不完，要单独占一条
    j = rj.assess(_base(blocker=9, next_gate={"name": "CP1", "date": "2027-01-02",
                                              "days_left": 20},
                        gate_forecast=_fc("slip")))
    ids = [r["id"] for r in j["risks"]]
    assert "gate_forecast" in ids
    risk = next(r for r in j["risks"] if r["id"] == "gate_forecast")
    assert "CP1" in risk["title"]
    assert risk["evidence"]


def test_forecast_does_not_duplicate_gate_rule():
    # Gate 内 3 天且还有 Blocker，_rule_gate 已经在讲，外推不重复占位
    j = rj.assess(_base(blocker=9, next_gate={"name": "CP1", "date": "2026-12-17",
                                              "days_left": 3},
                        gate_forecast=_fc("slip", days_left=3)))
    ids = [r["id"] for r in j["risks"]]
    assert "gate" in ids
    assert "gate_forecast" not in ids
    gate_risk = next(r for r in j["risks"] if r["id"] == "gate")
    assert "当天预计还剩" in gate_risk["detail"]


def test_forecast_impossible_is_high():
    j = rj.assess(_base(blocker=9, next_gate={"name": "CP1", "date": "2027-01-02",
                                              "days_left": 20},
                        gate_forecast=_fc("impossible", predicted=18, slope=1.2)))
    risk = next(r for r in j["risks"] if r["id"] == "gate_forecast")
    assert risk["severity"] == "high"
    assert j["verdict"] in ("Red", "Yellow")
