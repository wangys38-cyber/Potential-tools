# -*- coding: utf-8 -*-
"""日报可读性回归：测试单过滤、阶段 Gate 升级、里程碑合并、截止日不写成逾期。

这四类问题都会让日报「自己打自己」：把测试单当关键问题、阶段节点过期却说
按计划推进、里程碑表只有 bring up 起止、把 Gate 已过当成所有截止日都逾期。
"""
import datetime
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from services import pa_report as pa


def _issue(id_, title, sev="major", status="New", module="M1", created="2026-12-01"):
    return {"id": id_, "title": title, "module": module, "sev": sev, "sev_raw": sev.title(),
            "status": status, "developer": "", "labels": "", "num": 1,
            "created": created, "updated": created}


def _snap(key, name, issues, total=None, unresolved=None):
    total = len(issues) if total is None else total
    unresolved = len(issues) if unresolved is None else unresolved
    stats = {"total": total, "unresolved": unresolved,
             "bc_unresolved": sum(1 for it in issues if it["sev"] in ("blocker", "critical")),
             "fail": 0, "pass": 1, "modules": 1, "non_bug_total": 0}
    sev = {"blocker": {"total": 0, "resolved": 0}, "critical": {"total": 0, "resolved": 0},
           "major": {"total": total, "resolved": max(0, total - unresolved)}}
    return {
        "project_key": key, "project_name": name,
        "generated_at": (datetime.date.today() - datetime.timedelta(days=1)).isoformat() + " 18:00",
        "stats": stats, "summary": {}, "severity_totals": sev,
        "unresolved_bc": [it for it in issues if it["sev"] in ("blocker", "critical")],
        "unresolved_status_counts": {"New": unresolved, "Reopened": 0},
        "daily_stats": [{"date": (datetime.date.today() - datetime.timedelta(days=d)).isoformat(),
                         "new_count": 0, "resolved_count": 0} for d in range(6, 0, -1)],
        "modules": [{"module": "M1", "fail": False, "bc": 0, "b": 0, "c": 0,
                     "unresolved": unresolved, "total": total, "top_list": issues[:3]}],
    }


def _section(md, start, end):
    return md.split(start, 1)[1].split(end, 1)[0]


def _no_baseline(monkeypatch):
    monkeypatch.setattr(pa, "_load_baseline", lambda key, snap, **kwargs: {
        "available": False, "day": "", "snap": {}, "reason": "无历史快照",
        "gap_days": None, "coverage_days": 0,
    })


def test_test_issue_is_filtered_not_headline(monkeypatch):
    """一条 [TEST] 自动建单不能变成「关键问题 / 第一优先关闭缺陷」。"""
    issues = [_issue("EKARCEAULT-1", "[TEST] 自动建单验证 20261102_172926（可删除）")]
    snap = _snap("EKARCEAULT", "Arceau_lite", issues)
    monkeypatch.setattr(pa, "load_snapshot", lambda key: snap)
    # 计划库 / 阶段进度是实时数据，隔离掉，否则测试会随真实项目计划变动而飘
    monkeypatch.setattr(pa, "get_plan_detail", lambda *a, **k: None)
    monkeypatch.setattr(pa, "_phase_progress", lambda *a, **k: {})
    _no_baseline(monkeypatch)

    md, err = pa.generate_daily_report("EKARCEAULT")
    assert err is None, err

    assert "已过滤 1 条测试/占位单" in md
    assert "第一期无需" not in md
    # 关键问题表里不能出现测试单标题
    key_section = _section(md, "### 2. 关键问题", "### 3. 行动项与待决策")
    assert "自动建单验证" not in key_section
    # 质量结论不能把测试单当第一优先缺陷
    quality_section = _section(md, "### 6. 质量指标与趋势", "### 7. 附录")
    assert "自动建单验证" not in quality_section
    assert "本期不计算质量比率" in quality_section
    # 无有效样本时质量节不再摆「暂不可用」指标表
    assert "| 指标 |" not in quality_section
    # 第 2 节同样压成一句话，不再摆「共 1 项」的空表
    assert "| 优先级 |" not in key_section
    # 样本不足时不再输出健康分
    assert "报告健康分" not in md
    assert "80/100" not in md
    assert "健康分与比率本期不输出" in md


def test_phase_gate_overdue_escalates(monkeypatch):
    """CP0 节点已过、特性没签收完，摘要与决策必须升级，不能写「按计划推进」。"""
    issues = [_issue(f"ARL-{i}", f"issue {i}") for i in range(6)]
    snap = _snap("EKARCEAULT", "Arceau_lite", issues)
    monkeypatch.setattr(pa, "load_snapshot", lambda key: snap)
    _no_baseline(monkeypatch)
    yesterday = datetime.date.today() - datetime.timedelta(days=1)
    monkeypatch.setattr(pa, "_phase_progress", lambda *a, **kw: {
        "CP0": {"phase": "CP0", "plan_name": "Feature Dev Plan", "gate": yesterday,
                "gate_days": -1, "total": 9,
                "signed": [{"name": f"ARL-FR-DONE-{i}", "planDate": yesterday.isoformat(),
                            "cwvDate": yesterday.isoformat()} for i in range(4)],
                "open": [{"name": f"F{i}", "planDate": yesterday.isoformat()} for i in range(5)],
                "overdue": [{"name": "F0"}], "next": {"name": "F0", "planDate": yesterday.isoformat()},
                "pct": 44},
    })

    md, err = pa.generate_daily_report("EKARCEAULT")
    assert err is None, err

    # 已完成的特性必须逐条贴出来，只写 4/9 看不出交付内容
    assert "**已签收特性（4）。**" in md
    assert "| ARL-FR-DONE-0 |" in md
    assert "**未签收特性（5）。**" in md
    # 状态列只给三种取值
    assert "| 已完成 |" in md
    assert "| 未开始 |" in md
    assert "未签收 |" not in md
    # 结论、阶段总览要能让老板一眼看懂成没成
    assert "**结论。** CP0 进行中：已签收 4/9（44%），未签收 5 个" in md
    assert "**阶段总览。**" in md
    assert "| CP0 | 9 | 4 |" in md
    assert "CP0 阶段节点" in md and "只签收 4 个" in md
    assert "带项过 Gate" in md
    assert "按当前节奏推进" not in md.split("### 2. 关键问题", 1)[0]


def test_milestone_section_includes_sw_gates(monkeypatch):
    """第 4 节要覆盖 Device SW 的后续 Gate，下一个 Gate 不能算成已过的 bring up 收尾。"""
    issues = [_issue(f"ARL-{i}", f"issue {i}") for i in range(6)]
    snap = _snap("EKARCEAULT", "Arceau_lite", issues)
    monkeypatch.setattr(pa, "load_snapshot", lambda key: snap)
    _no_baseline(monkeypatch)
    today = datetime.date.today()
    monkeypatch.setattr(pa, "_plan_milestone_rows", lambda key: [
        {"plan": "Bring up 计划（器件级）", "name": "Bring up 收尾", "category": "",
         "date": today - datetime.timedelta(days=1), "status": "done", "index": 1},
        {"plan": "Device SW 计划（ARL 里程碑）", "name": "CP1", "category": "",
         "date": today + datetime.timedelta(days=11), "status": "pending", "index": 2},
    ])

    md, err = pa.generate_daily_report("EKARCEAULT")
    assert err is None, err

    section = _section(md, "### 4. 里程碑就绪", "### 5. 项目进展")
    assert "Device SW 计划（ARL 里程碑）" in section
    assert "| CP1 |" in section
    assert "下一个 Gate 是 **CP1**" in md
    # 已关闭的历史里程碑折叠成一行，不再逐行占表格
    assert "**已完成 1 个：**" in section
    assert "| Bring up 收尾 |" not in section


def test_small_sample_summary_is_five_blocks(monkeypatch):
    """样本不足时摘要只留结论 / 计划进展 / 排期影响 / 高管支持 + 数据可信度小字。"""
    issues = [_issue("EKARCEAULT-1", "[TEST] 自动建单验证（可删除）")]
    snap = _snap("EKARCEAULT", "Arceau_lite", issues)
    monkeypatch.setattr(pa, "load_snapshot", lambda key: snap)
    _no_baseline(monkeypatch)

    md, err = pa.generate_daily_report("EKARCEAULT")
    assert err is None, err
    summary = _section(md, "### 1. 执行摘要", "### 2. 关键问题")
    for noise in ("**本期变化。**", "**风险趋势", "**优先关注", "**质量影响。**", "**Gate 燃尽。"):
        assert noise not in summary, noise
    assert "**结论。**" in summary
    assert "**计划进展。**" in summary
    assert "**需要高管支持。**" in summary
    assert "<sub>数据可信度" in summary
    # 小字放在摘要最末，不夹在结论和进展之间
    assert summary.rstrip().rstrip("-").rstrip().endswith("</sub>")


def test_action_due_never_in_the_past(monkeypatch):
    """Gate 已过时，行动项截止日不能全被压成昨天（否则整表都是「逾期」）。"""
    issues = [_issue(f"ARL-{i}", f"issue {i}") for i in range(6)]
    snap = _snap("EKARCEAULT", "Arceau_lite", issues)
    monkeypatch.setattr(pa, "load_snapshot", lambda key: snap)
    _no_baseline(monkeypatch)
    today = datetime.date.today()
    monkeypatch.setattr(pa, "get_plan_schedule", lambda *a, **kw: {
        "primary": {"name": "CP0/UI lock", "date": today - datetime.timedelta(days=1), "index": 1},
        "primary_label": "CP0",
        "gate_date": today - datetime.timedelta(days=1),
        "phase_start": today - datetime.timedelta(days=10),
        "milestones": [{"name": "CP0/UI lock", "category": "CP0",
                        "date": today - datetime.timedelta(days=1),
                        "status": "in-progress", "index": 1}],
        "plan_name": "Device SW 计划（ARL 里程碑）",
    })

    md, err = pa.generate_daily_report("EKARCEAULT")
    assert err is None, err

    section = _section(md, "### 3. 行动项与待决策", "**待决策**")
    dues = []
    for line in section.splitlines():
        if line.startswith("| P"):
            cells = [c.strip() for c in line.strip("|").split("|")]
            dues.append(datetime.date.fromisoformat(cells[3]))
        elif line.startswith("- **P"):
            # 行动项只有一两条时压缩成列表：- **P1｜负责人，YYYY-MM-DD 前** — ...
            _m = re.search(r"，(\d{4}-\d{2}-\d{2}) 前\*\*", line)
            if _m:
                dues.append(datetime.date.fromisoformat(_m.group(1)))
    assert dues, "行动项为空"
    assert all(d >= today for d in dues), dues