"""守护：禁止新增宽泛静默异常（ROADMAP 13.0 / P1-1）。

规则
----
1. 宽泛捕获（``except:`` / ``except Exception`` / ``BaseException``）且函数体只有
   ``pass`` / ``continue``，视为静默失败，数量不得超过 ``silent_except_baseline.json``；
2. critical 路径（日报、投递、EBL 抓取、快照、调度）必须为 0；
3. 基线只减不增：清掉一处就下调基线，防止反弹。

修复方式：``logger.debug("...", exc_info=True)`` 留痕，或收窄到 ``ValueError`` 这类
预期异常；确实需要兜底的，用 ``services.safe.swallow`` / ``log_swallowed``。
"""

from __future__ import annotations

import json
import pathlib
import sys

BASE = pathlib.Path(__file__).resolve().parents[1]
if str(BASE / "scripts") not in sys.path:
    sys.path.insert(0, str(BASE / "scripts"))

from silent_except_audit import collect  # noqa: E402

BASELINE_PATH = pathlib.Path(__file__).with_name("silent_except_baseline.json")

# 数据生成 / 投递 / 抓取 / 快照 / 调度：不允许任何静默分支
CRITICAL_FILES = {
    "services/ebl_scraper.py",
    "services/scheduler.py",
    "services/pa_snapshot.py",
    "services/pa_report.py",
    "services/snapshot_history.py",
    "services/cr_reminder.py",
    "routes/ai.py",
}


def _current() -> dict[str, int]:
    return {name: len(lines) for name, lines in collect(BASE).items()}


def _baseline() -> dict[str, int]:
    payload = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    return {str(k).replace("\\", "/"): int(v) for k, v in payload.get("files", {}).items()}


def test_no_regression_against_baseline():
    baseline = _baseline()
    current = _current()
    regressions = {
        name: {"baseline": baseline.get(name, 0), "now": count}
        for name, count in current.items()
        if count > baseline.get(name, 0)
    }
    assert not regressions, f"新增了宽泛静默异常：{regressions}"
    assert sum(current.values()) <= sum(baseline.values()), "静默异常总数不得高于基线"


def test_critical_paths_are_clean():
    current = _current()
    left = {name: current[name] for name in CRITICAL_FILES if current.get(name)}
    assert not left, f"critical 路径仍有静默异常：{left}"


def test_baseline_does_not_drift_upward():
    baseline = _baseline()
    assert sum(baseline.values()) <= 65, "基线总量只允许下调"