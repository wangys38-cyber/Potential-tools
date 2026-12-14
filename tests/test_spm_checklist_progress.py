# -*- coding: utf-8 -*-
"""SPM Checklist 进度统计：状态归桶与阶段排序。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services import pa_report  # noqa: E402


class _FakeClient:
    def __init__(self, issues):
        self.issues = issues

    def _get(self, path, params=None):
        return {"issues": self.issues}


def _issue(key, summary, status):
    return {"key": key, "fields": {"summary": summary, "status": {"name": status}}}


def test_counts_and_phase_order(monkeypatch):
    import services.project_assistant as pa

    issues = [
        _issue("A-1", "[SQR2] 固件升级校验", "New"),
        _issue("A-2", "[Concept] 需求冻结", "Closed"),
        _issue("A-3", "[Concept] 竞品分析", "In Progress"),
        _issue("A-4", "没有阶段前缀的一条", "Done"),
        _issue("A-5", "[SQR2] 压力测试", "Resolved"),
    ]
    monkeypatch.setattr(pa, "_client", lambda: (_FakeClient(issues), {}))
    pa_report._SPM_CACHE.clear()

    r = pa_report._spm_checklist_progress("EKARCEAULT")
    assert r["total"] == 5
    assert r["closed"] == 3          # Closed + Resolved + Done
    assert r["in_progress"] == 1
    assert r["open"] == 1
    assert r["other"] == 0
    # Concept 在 SQR2 之前，未带前缀的落「其它」并排最后
    assert [p["phase"] for p in r["by_phase"]] == ["Concept", "SQR2", "其它"]
    assert r["by_phase"][0]["total"] == 2 and r["by_phase"][0]["closed"] == 1


def test_empty_returns_none(monkeypatch):
    import services.project_assistant as pa

    monkeypatch.setattr(pa, "_client", lambda: (_FakeClient([]), {}))
    pa_report._SPM_CACHE.clear()
    assert pa_report._spm_checklist_progress("EKARCEAULT") is None


def test_query_failure_returns_error_skeleton(monkeypatch):
    """eDart 查询失败要返回带 error 的骨架，日报里写明数据缺失，而不是整节静默消失。"""
    import services.project_assistant as pa

    def _boom():
        raise RuntimeError("eDart 不可达")

    monkeypatch.setattr(pa, "_client", _boom)
    pa_report._SPM_CACHE.clear()
    r = pa_report._spm_checklist_progress("EKARCEAULT")
    assert r is not None
    assert r["total"] == 0
    assert r["by_phase"] == []
    assert "eDart 不可达" in r["error"]