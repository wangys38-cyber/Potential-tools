# -*- coding: utf-8 -*-
"""v10.9 项目上下文：显式项目 > 请求上下文 > 最近项目；绝不默认 EKSANTOS。"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from services import pa_snapshot


FAKE = [
    {"key": "EKSANTOS", "name": "Santos"},
    {"key": "EKPASHA", "name": "Pasha"},
    {"key": "EKRHODES", "name": "Rhodes"},
]


def _fake_list():
    return FAKE


def test_text_project_wins_over_request_context(monkeypatch):
    monkeypatch.setattr(pa_snapshot, "list_snapshot_summaries", _fake_list)
    result = pa_snapshot.resolve_project_context(
        "生成 Santos 周报", explicit_key="EKPASHA", recent_key="EKRHODES")
    assert result["key"] == "EKSANTOS"
    assert result["source"] == "text"


def test_request_context_used_when_text_has_no_project(monkeypatch):
    monkeypatch.setattr(pa_snapshot, "list_snapshot_summaries", _fake_list)
    result = pa_snapshot.resolve_project_context("生成日报", explicit_key="EKPASHA")
    assert result["key"] == "EKPASHA"
    assert result["source"] == "request"


def test_recent_project_used_when_no_explicit_project(monkeypatch):
    monkeypatch.setattr(pa_snapshot, "list_snapshot_summaries", _fake_list)
    result = pa_snapshot.resolve_project_context("生成日报", recent_key="EKRHODES")
    assert result["key"] == "EKRHODES"
    assert result["source"] == "recent"


def test_no_context_returns_empty_not_eksantos(monkeypatch):
    monkeypatch.setattr(pa_snapshot, "list_snapshot_summaries", _fake_list)
    result = pa_snapshot.resolve_project_context("生成日报")
    assert result["key"] == ""
    assert result["source"] == "none"
    assert [c["key"] for c in result["candidates"]] == ["EKSANTOS", "EKPASHA", "EKRHODES"]


def test_unknown_explicit_key_is_not_accepted(monkeypatch):
    monkeypatch.setattr(pa_snapshot, "list_snapshot_summaries", _fake_list)
    result = pa_snapshot.resolve_project_context("生成日报", explicit_key="EKUNKNOWN")
    assert result["key"] == ""
