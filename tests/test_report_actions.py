# -*- coding: utf-8 -*-
"""v10.5 可执行性与证据标注回归：动作有主有期、判定不打架、附录标注覆盖范围。"""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from services import pa_report as pa


def _section(md, start, end):
    return md.split(start, 1)[1].split(end, 1)[0]


def test_action_and_decision_rows_have_owner_and_due_date():
    md, err = pa.generate_daily_report("EKHARMONY")
    assert err is None
    sec = _section(md, "### 3. 行动项与待决策", "### 4. 里程碑就绪")
    assert "暂不可用" not in sec, "动作/决策里仍有占位"
    rows = [l for l in sec.splitlines() if l.startswith("| P1 |") or l.startswith("| P2 |")]
    assert rows, "没有解析到动作行"
    for r in rows:
        cells = [c.strip() for c in r.strip("|").split("|")]
        assert cells[2] and cells[2] != "-", r
        assert re.match(r"\d{4}-\d{2}-\d{2}", cells[3]), r


def test_risk_and_quality_verdict_are_consistent():
    md, err = pa.generate_daily_report("EKSANTOS")
    assert err is None
    risk = re.search(r"\*\*风险趋势：\*\* ([^（—\n]+)", md).group(1).strip()
    quality = re.search(r"\*\*整体质量趋势：\*\* ([^\n]+)", md).group(1).strip()
    quality = quality.split("（", 1)[0].strip()
    assert risk == quality, f"两个总判定不一致: {risk} vs {quality}"
    assert risk in ("改善", "恶化", "持平", "喜忧参半")


def test_appendix_states_coverage_scope():
    md, err = pa.generate_daily_report("EKSANTOS")
    assert err is None
    assert re.search(r"FAIL 模块（按未解决 BC 取前 \d+ 个，共 \d+ 个）", md) or re.search(r"FAIL 模块（共 \d+ 个", md)
    assert "已在模块明细中对上" in md or "覆盖缺口" in md


def test_legacy_archive_detection():
    assert pa._archive_has_no_created({"unresolved_bc": [{"id": "A", "created": ""}]}) is True
    assert pa._archive_has_no_created({"unresolved_bc": [{"id": "A", "created": "2026-11-10"}]}) is False
    assert pa._archive_has_no_created({}) is False


def test_business_day_due_date_skips_weekend():
    # 2026-11-13 是周五，+3 个工作日应落到 2026-11-18（跳过 14/15 周末）
    assert pa._business_day_after("2026-11-13", 3) == "2026-11-18"
