# ROADMAP 10.6 — 日报口径一致性与 Gate 可达成性

发布日期：2026-11-11
基线：v10.5.1（149 passed）

## 背景

v10.5.0 / v10.5.1 已让日报具备可执行动作、可追溯的决定和以计划库为准的主里程碑。通读 Santos 日报（2026-11-11）后仍有六处口径与一致性缺陷：截止日晚于它所保护的 gate、缺少 Gate Burn-down 视角、Mixed 解释只讲坏消息、resolve rate 被误读成当前关闭率、里程碑延期只给负数不给原因、决策表看不出在保护哪个 gate，以及若干排版瑕疵。

## P0 口径修正

1. **截止日与 gate 对齐**
   - 新增 `_business_day_before` / `_business_days_between`，用计划库 gate 反推 gate 前最后一个工作日（Santos 为 `2026-11-13`）。
   - P1 动作与全部决策的 Due 由 `_capped_due(days)` 封顶到该日期，不再出现「before the gate」但日期在 gate 之后。
   - P2 保持 `+10` 工作日（`2026-11-25`），用于模块级质量冲刺，不抢占当前 gate 的容量。
2. **Gate Burn-down**
   - 摘要新增一行：开放 Blocker 数（其中 functional 数）、到 gate 的工作日数、每日需关闭数、最近一版净变化与是否 on track。
3. **Mixed 趋势解释中性化**
   - 先列 worsening，再列 improving，末尾给 7 日未解决净变化；不再用单向的「improving」主导 Mixed 结论。
4. **关闭率口径拆分**
   - 质量表 `Resolve Rate %` → `Cumulative Closure %`（≥80，all-time）＋新增 `Open Rate %`（≤10，越低越好，`higher=False`）。
   - 摘要与 Quality Impact 同时给出 `open rate X% (target ≤10%)` 与 `cumulative closure Y% (all-time)`。
5. **里程碑延误差值**
   - in-progress 且 days<0 的行改为 `Start slipped Nd vs plan; no actual start recorded.`，给出原因而不只是负数。
   - Milestone Assessment 末尾补 Entrance criteria：`0 Blocker (currently N), 0 functional Blocker (currently M)`。
6. **里程碑归属与排版**
   - 新增 `_milestone_for_due(due)`：按 Due 落在哪个 gate 区间推导该行 Primary Milestone，P1/决策为 `MR0`，P2 跨到 `CF`。
   - 决策表新增 `Gate Protected` 列。
   - SLT Support Needed 三条各自成句、以空格连接。
   - 报告头改为 `Detail 48h | Trend 7d | Chart Nd`。
   - `Top Defect Owned For Closure` 追加 `(owner, due date)`。

## 测试

- 新增 `tests/test_plan_schedule.py` 2 条：P1/决策截止日 ≤ gate 前工作日、P2 跨到后续 gate；Gate Burn-down 与 `Gate Protected` 列存在。
- 更新 `tests/test_report_metrics.py`：质量表标签改为 `Cumulative Closure %` / `Open Rate %`。
- 全量：150 passed。

## 不做

- 不把 P2 也压到当前 gate 前：模块质量冲刺不属于 gate 准入条件，强行同日会制造假优先级。
- 不改计划库节点数据：节点 owner / meta 为空，仍由 issue 的 developer 兜底。
- 不改邮件日报链路：`report_builders.py` 的 HTML 邮件仍是旧口径，留待后续版本。

## 落地结果

- `services/pa_report.py`：上述六项全部落地，`py_compile` 通过。
- 版本 `10.6.0`；服务重启后 `/scheduler` 显示 `10.6.0`。
- Santos 笔记 `daily-report-EKSANTOS-20261111` 已按 v10.6 重生成。
