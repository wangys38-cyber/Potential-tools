# -*- coding: utf-8 -*-
"""邮件版日报（高管 1 分钟决策简报）回归测试。"""
import datetime

from services import pa_report


def _ctx():
    gate = datetime.date(2026, 12, 19)
    node = {"name": "ARL-FR-PWR-001 Power Management", "planDate": "2026-12-19"}
    block = {
        "gate": gate,
        "total": 9,
        "signed": [{"name": f"S{i}"} for i in range(8)],
        "open": [node],
        "overdue": [node],
        "pct": 89,
    }
    return {
        "project_name": "Arceau_lite",
        "reporter": "王永硕",
        "today": "2026-12-29",
        "snap_data_time": "2026-12-28 18:00",
        "_judgement": {
            "headline": "按进度信号看，最紧的是 CP1 未签收完。",
            "risks": [
                {"id": "commitment", "severity": "high", "title": "3 条承诺逾期",
                 "detail": "逐条确认 CP0 未签收 5 个特性的集成日期与责任人。"},
                {"id": "phase_signoff", "severity": "high",
                 "title": "CP1 节点已过 10 天未签收完",
                 "detail": "9 个特性签收 8 个（89%），1 项逾期。"},
            ],
            "actions": [],
        },
        "_phase_risk": {"CP1": {"late": 10, "block": block}},
        "_phase_blocks": {"CP0": {"signed": [1] * 9, "open": [], "total": 9},
                          "CP1": block},
        "_today_day": datetime.date(2026, 12, 29),
        "_capped_due": lambda d: "2026-12-30",
        "_ms_rows": [
            {"name": "CP1", "category": "Device SW", "plan": "Device SW 计划",
             "date": gate, "status": "delayed"},
            {"name": "CP2", "category": "Device SW", "plan": "Device SW 计划",
             "date": datetime.date(2027, 1, 15), "status": "pending"},
        ],
        "small_sample": True,
        "_valid_total": 0,
        "total": 1,
        "_noise_count": 1,
        "_bringup_enabled": True,
        "_bringup_done": 17,
        "_bringup_nodes": [1] * 17,
    }


def test_email_digest_puts_decision_first_and_drops_stale_commitment():
    md = pa_report._render_daily_email(_ctx())
    assert "今天需要你做一个决定：<strong>CP1 是否带 1 项未签收过 Gate？</strong>" in md
    assert "ARL-FR-PWR-001 Power Management（计划 2026-12-19）" in md
    assert "选项 A（建议）" in md and "选项 B" in md
    assert "<strong>不回复：</strong>未回复默认按 A 执行" in md
    assert "不决影响" in md
    # CP0 已完成，旧承诺不应再出现在高管邮件里
    assert "逐条确认 CP0 未签收" not in md
    assert md.count("CP1 阶段节点 2026-12-19 已过 10 天") == 1


def test_email_digest_subject_and_no_decision_fallback():
    md = pa_report._render_daily_email(_ctx())
    assert pa_report.extract_daily_email_subject(md, "Arceau_lite", "2026-12-29") == (
        "【需你决定｜12/30 前】Arceau_lite｜CP1 是否带 1 项未签收过 Gate？")
    ctx = _ctx()
    ctx["_phase_risk"] = {}
    ctx["small_sample"] = True
    md2 = pa_report._render_daily_email(ctx)
    assert "今天不需要你做决策，以下内容仅供知会。" in md2
    assert pa_report.extract_daily_email_subject(md2, "Arceau_lite", "2026-12-29") == (
        "【项目日报】Arceau_lite - 2026-12-29")