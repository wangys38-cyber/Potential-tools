# -*- coding: utf-8 -*-
"""v10.9 周报基线：日报看昨日，周报必须看上周同日。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from services import pa_report as pa


SNAP = {"generated_at": "2026-11-11 10:00", "project_key": "EKSANTOS"}


def _patch_history(monkeypatch, days):
    """days 是可用归档日期列表（字符串）。返回 (调用记录, 按日期取快照的函数)。"""
    calls = []

    def fake_list_history(project_key):
        return list(days)

    def fake_load_latest_before(project_key, target):
        calls.append(str(target))
        rows = sorted([d for d in days if d <= str(target)])
        if not rows:
            return None, None
        day = rows[-1]
        return day, {"generated_at": f"{day} 10:00", "project_key": project_key}

    monkeypatch.setattr(pa.snapshot_history, "list_history", fake_list_history)
    monkeypatch.setattr(pa.snapshot_history, "load_latest_before", fake_load_latest_before)
    return calls


def test_daily_baseline_uses_yesterday(monkeypatch):
    calls = _patch_history(monkeypatch, ["2026-11-10", "2026-11-08", "2026-11-04"])
    base = pa._load_baseline("EKSANTOS", SNAP, lookback_days=1)
    assert calls == ["2026-11-10"]
    assert base["available"] is True
    assert base["day"] == "2026-11-10"
    assert base["target_day"] == "2026-11-10"
    assert base["lookback_days"] == 1


def test_weekly_baseline_uses_last_week_not_yesterday(monkeypatch):
    calls = _patch_history(monkeypatch, ["2026-11-10", "2026-11-08", "2026-11-04"])
    base = pa._load_baseline("EKSANTOS", SNAP, lookback_days=7)
    assert calls == ["2026-11-04"]
    assert base["available"] is True
    assert base["day"] == "2026-11-04"
    assert base["target_day"] == "2026-11-04"


def test_weekly_baseline_does_not_fall_back_to_yesterday(monkeypatch):
    calls = _patch_history(monkeypatch, ["2026-11-10", "2026-11-09"])
    base = pa._load_baseline("EKSANTOS", SNAP, lookback_days=7)
    assert calls == ["2026-11-04"]
    assert base["available"] is False
    assert "No archived snapshot" in base["reason"]


def test_weekly_baseline_gap_is_measured_from_target(monkeypatch):
    """目标日 11-04，最新基线 11-03：只差 1 天，可用；不是按报告日算成 8 天。"""
    calls = _patch_history(monkeypatch, ["2026-11-10", "2026-11-03"])
    base = pa._load_baseline("EKSANTOS", SNAP, lookback_days=7)
    assert calls == ["2026-11-04"]
    assert base["available"] is True
    assert base["day"] == "2026-11-03"
    assert base["gap_days"] == 1
