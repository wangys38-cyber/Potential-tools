# V10.5 迭代方案 — 日报可执行性

## 背景

v10.4 让日报的每个格子都有数、有来源。实际审读 Santos 日报后，剩下三类问题：

1. Action Items 的 Owner / Due Date 大量 `Not Available`，决策项没有决策人和截止日；
2. Executive Summary 的 `Risk Trend` 与质量段的 `Overall Quality Trend` 会互相矛盾；
3. 证据标注有歧义：48 小时窗口配 30 天图、FAIL 模块只列 12/25、top-N 抽样像可能漏数。

V10.5 不加新页面、不拉 Jira 全量 changelog，只修这三类。

## P0 动作与决策可执行

- P1 动作 Due Date = 生成日 +3 个工作日，P2 = +10 个工作日，跳过周末；
- Owner 取 issue developer；缺失时写角色（`Issue Owner` / `FW Lead` / `Module Owner`）；
- 删除「逐条 Close XXX」与「Resolve user-facing functional blocker(s)」的重复双写，
  剩余 functional blocker 汇总为一条；
- 模块攻坚 Owner 从该模块 top defect 的 developer 推导；
- Decision Owner 改为角色，Required By = +5 个工作日。

验收：EKHARMONY / EKSANTOS 的第三节无 `Not Available`，日期均为 ISO 且 ≥ 当日。

## P1 总判定统一

- 旧逻辑：`risk_trend` 只看 7 天未解决数，`Overall Quality Trend` 直接复读；
- 新逻辑：同时看 Blocker / Critical / BC / Stale / Reopen / 解决率 / 模块通过率；
  改善与恶化并存 → `Mixed`，并列出各方向前两项；
- Critical 的 Readiness Expectation 改为 `0 at gate`；
- `Most Important Quality Gap` 更名 `Top Defect Owned For Closure`。

验收：`Risk Trend` 与 `Overall Quality Trend` 同值；Santos 实测为 `Mixed`。

## P2 证据标注

- 报告头加 `Chart Window: 14/30 Days`；
- 附录注明 `daily stats run through <date>`；
- FAIL 模块表头 `Top 12 of N` 或 `all N`；
- Blocker 对账 `all N reconciled` 或明确 `coverage gap X`；
- 旧归档缺 `created` 时，Data Confidence 标注 Stale 从当天起可比；
- 里程碑历史行说明 `Historical gate; closure record not in this snapshot`。

## 不做

- 不新增日报页面或配置项；
- 不伪造历史里程碑延期原因；
- 不改周报结构，周报沿用 v10.4 的 SVG 与口径。

## 测试

新增 `tests/test_report_actions.py` 5 条：Owner/Due、判定一致、附录覆盖、旧归档识别、工作日顺延。
全量 **146 passed**。

## 落地结果（2026-11-11）

- `services/pa_report.py`：新增 `_business_day_after` / `_archive_has_no_created`；
  第三节动作/决策重写；总判定改多信号；附录标注补齐。
- 实测 Santos：6 条动作全部有 Owner/Due；4 条决策有角色与 Required By；
  `Risk Trend: Mixed — unresolved -41; worse Blocker +1, Stale +19; better Critical -4, BC -3`；
  FAIL 表头 `Top 12 of 25`；Blocker 对账 `all 11 reconciled`。

## v10.5.1 补丁（2026-11-11）：主里程碑以计划库为准

- 背景：日报的 Primary Milestone 仍取 `data/dev_stage_config.json` 的 `CF`，
  第四节仍是旧的 `SR4/FC → SR5 → SR6 → CF → RRR` 配置，与 `/plan-generator`
  里 Santos 计划的 `MR0 start(10-26, in-progress) → MR0 FC(11-16)` 不一致。
- 新增 `services/plan_schedule.py`：按项目名匹配计划，取当前阶段之后的节点序列；
  第一个不早于今天的 pending gate 作为 Primary Milestone，显示其分类名。
- 第四节改为计划库表：`Milestone | Planned Date | Status | Days to Gate | Risk Reason`。
- 无计划的项目保留原配置表回退。
- 实测 Santos：所有 Key Issue / Action / Decision 的 Primary Milestone = `MR0`；
  第四节从 `MR0 start` 到 `Launch 2026-12-10`；`pytest` **149 passed**。

