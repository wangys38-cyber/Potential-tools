# Potential-tools 10.4 迭代方案（2026-11-11）

起点：v10.3.3 已交付，`pytest` 132 passed，七个项目快照按 Bug 单口径重建完毕
（EKHARMONY 566/181/113/19、EKANDES 599/192/105/19、EKATLAS 20986/1632/341/30、
EKSANTOS 9962/353/75/41、EKPASHA 5258/246/30/45、EKPASHALOC 1386/100/22/45、
EKARCEAULT 1/1/0/80）。

v10.4 不铺新工具页。目标只有一个：**让日报/周报里的每一个格子都有数、有来源、可对比**。
现在报告的问题不是缺功能，而是同一份报告里既有真实数，也有大量 `Not Available`，
读者无法判断哪一行可信。

---

## 现状证据（改造前）

| 位置 | 现状 |
|---|---|
| 日报 `### 5. QUALITY METRICS & TRENDS` | 7 行指标的 `Previous` 全为 `Not Available`，`Change` / `Trend` 多数为空 |
| 日报 `Reopen` 行 | 四项全 `Not Available` |
| 日报 `Stale Critical Issues` 行 | 四项全 `Not Available` |
| 日报 Appendix | 明确写着 `Reopen Traceability: Not Available` / `Stale Defect Traceability: Not Available` |
| 健康分 | `generate_daily_report` 与 `generate_weekly_report` 各自内联一套公式，未调用 `services/health_score.py` |
| 周报趋势图 | 仍用 `_generate_svg_line_chart` 的 HTML 柱状表，默认紫色 `#8B5CF6`，与日报的 SVG 折线不是一套 |
| 历史能力 | `services/snapshot_history.py` 已有 30 天按日归档、`load_latest_before`、`compare_with_last_week`，但报表完全没用 |

已具备、可直接用的数据：

- `snapshot_history`：每天一份快照，保留 30 天，能还原任意一天；
- `unresolved_bc[*].created`：每条未解决 BC 的创建时间，可算 stale；
- 快照 `daily_stats`：已按 Bug 单过滤的每日新增/解决；
- `health_score.py`：全站唯一健康分实现。

---

## P0 报表可审计（本迭代必须完成）

### 1. 健康分只剩一套实现

- 日报、周报删除内联评分公式，统一调用 `services.health_score.health_score(snap)`；
- 报告里的 `health` / `score` / `blocker_count` 全部取该函数返回的 detail，不再自己数
  `modules[].top_list`；
- 验收：七个项目的日报分数与 `/api/project/overview` 的 `health_score` 逐项相等，误差 0。

### 2. Previous / Change / Trend 用历史快照填充

- 通过 `snapshot_history` 取基线：默认取「昨日」；缺失时回退到 `<= 昨日` 最近一份，
  超过 7 天则不冒充「昨日」，而是在报告里写明 `Baseline: 2026-11-04 (fallback)`；
- 填以下行的 Previous / Change：
  - Blocker (open)、Critical (open)、Unresolved BC、Resolve Rate %、Module Pass %、
    Today Added / Resolved、7-Day Added / Resolved；
- `Trend` 列由 Change 的符号与阈值生成（Improving / Stable / Worsening），不再留空；
- 无历史时保持 `Not Available`，但必须给出原因（`No archived snapshot within 7 days`）。

### 3. Stale Critical 用 created 真算

- 口径：未解决且 Severity 为 Blocker/Critical，`created` 距快照时间 > 30 天；
- 报告输出数量 + 最老 5 条（ID / 模块 / 天数）；
- 阈值写进常量（`STALE_DAYS = 30`），不散落在文案里。

### 4. Reopen 用快照差分，不承诺 Jira changelog

- 口径：近 7 天历史里，某条 CR 在前一份快照为已解决、在当前快照为未解决 → 记一次 reopen；
- 报告标明 `Snapshot-diff based (approximate)`，避免被误读成 Jira 原生 reopen 计数；
- 历史不足 2 份时输出 `Not Available (insufficient snapshot history)`。

---

## P1 报表一致性

### 5. 周报趋势图与日报统一

- 第四节「每日趋势与BUG曲线」改用与日报相同的 SVG 折线（新增/解决），
  去掉 HTML 柱状表与紫色 `#8B5CF6`；
- 配色固定：新增 `#0071e3`、解决 `#16a34a`、网格 `#e5e7eb`；
- 验收：周报渲染后包含 `<svg>` 与两条 `<polyline>`，不再出现 `#8B5CF6`。

### 6. 报告首屏加一行数据可信度

- Executive Summary 增加 `Data Confidence`：快照生成时间、基线日期、历史覆盖天数、
  被排除的非 Bug 单数量；
- 让读者一眼看出「这份报告对比的是哪一天」，而不是只看到 Today。

### 7. Review Resolved 口径决策（需确认，不擅自改）

- 现状：`Review Invalid` / `Review Won't Fix` 已计终态，`Review Resolved` 仍算未解决；
- 本迭代只做**可配置开关**（默认保持现状），等 eDart 流程确认后一行切换；
- 不改默认值，避免又一次口径返工。

---

## P2 可选（P0/P1 完成后按余量做）

- 日报图表支持 30 天窗口（数据够时按 `daily_stats` 长度自动切换，标签间隔 5 天）；
- 报表口径 fixture：把七个项目当前关键指标冻结进 `tests/fixtures/pa_baseline.json`，
  新增回归用例比对，防止后续改动悄悄漂移（不依赖实时 Jira）；
- 周报「本周新增/解决」与日报 `daily_stats` 同源校验（现在两处各算一次）。

---

## 落地结果（2026-11-11，v10.4.0）

全部 P0/P1/P2 已完成，`pytest tests -q` **141 passed**，七个项目按新代码重建。

| 项 | 状态 | 证据 |
|---|---|---|
| P0-1 健康分统一 | 完成 | 日报/周报都调用 `health_score.py`；七项目分数 19/19/30/42/45/45/80 与 overview 一致 |
| P0-2 Previous/Change/Trend | 完成 | EKHARMONY：Blocker 20→18、Critical 114→95、BC 134→113、解决率 60.6→68.0、今日 1/1→4/19 |
| P0-3 Stale Critical | 完成 | 修复 `unresolved_bc.created` 为空；EKHARMONY stale 11 条，附录列最老 5 条 |
| P0-4 Reopen | 完成（口径调整） | EKHARMONY 1 条、EKSANTOS 30 条 |
| P1-5 周报图表统一 | 完成 | 周报含 `<svg>` + 两条 `<polyline>`，`#8B5CF6` 已消失 |
| P1-6 Data Confidence | 完成 | 日报首屏增加基线日期与历史覆盖天数 |
| P1-7 Review Resolved 开关 | 完成 | 默认未解决；`PA_REVIEW_RESOLVED_TERMINAL=1` 切终态 |
| P2-30 天窗口 | 完成 | `daily_stats` ≥30 天自动切 30 天，标签每 5 天 |
| P2 回归测试 | 完成 | 新增 `tests/test_report_metrics.py` 9 条 |

### 与原方案的两处偏差（已记录）

1. **Reopen 没有用快照差分**：快照只存模块 top-N 与未解决 BC，没有全量「已解决集合」，
   差分无法可靠判定；改为统计当前未解决中状态为 `Reopened` 的条目（时点口径），
   附录明确写「不是 reopen 事件计数」。数字真实、不伪造。
2. **回归基线用合成快照而非冻结七项目数值**：真实快照每天随 Jira 变化，冻结数值会立刻过期；
   `test_report_metrics.py` 用合成快照做确定性断言，真实快照只校验
   `total == bug_total`、`Bug + 非 Bug == total_all`、严重度合计等不变量。

---

## 明确不做

- 不新增工具页，不改导航结构；
- 不批量拉 Jira changelog（566 条/项目，成本高且 429 风险大），reopen 先用快照差分；
- 不做飞书小程序、不做移动端改版；
- 不动全站「内容铺满整屏」策略。

---

## 排期与验收

| 批次 | 内容 | 预估 | 验收 |
|---|---|---|---|
| 批次 1 | P0-1 健康分统一 + P0-2 Previous 填充 | 1.5 天 | 七项目分数与 overview 相等；日报 `Previous` 非空行 ≥7 |
| 批次 2 | P0-3 Stale + P0-4 Reopen + P1-6 数据可信度 | 1 天 | 两行不再是整行 `Not Available`；无历史时给出原因 |
| 批次 3 | P1-5 周报图表统一 + P1-7 开关 + P2 回归 fixture | 1 天 | 周报含 SVG；pytest ≥140 passed |

统一验收口径：

1. `pytest tests -q` 全绿，新增用例覆盖 Previous 回退、stale 计数、reopen 差分、周报 SVG；
2. 七个项目逐个生成日报/周报，人工核对：分数 = overview、未解决 = KPI、BC = KPI、
   非 Bug 数 = 快照 `non_bug_total`；
3. 日报渲染检查（python-markdown 与 marked 双渲染器）：SVG 保留、表格未退化；
4. 服务重启后 `/health` 200，版本落到 `10.4.0`，`CHANGELOG.md` 与本文同步。

## 风险

- **历史归档不完整**：新项目或刚重建的项目可能只有 1 天历史；所有对比必须显式降级，
  不能把「无基线」写成 0 或差值。
- **快照差分 reopen 有漏判**：同一天内解决又重开不会体现在按日归档里；文案必须写
  `approximate`，不当作审计口径。
- **分数统一后数值会变**：若日报旧内联公式与 `health_score.py` 有细微差异，
  上线前先跑七项目对照，变化逐项解释后再合并。
