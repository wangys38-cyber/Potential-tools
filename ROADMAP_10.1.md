# Potential-tools 10.1 路线图（2026-11-10）

起点：CHANGELOG 已写到 v10.2.0，`version.py` 仍是 `10.0.0`；全站 UI 审计 45 页 `tiny=0` /
`overflowX=0`；`pytest tests` 全绿。v10.1 不再铺新功能，先把「看起来能用、其实没反应」的
地方收干净，再把验证手段搬进仓库。

方案原文：`docs/v10.1-迭代方案-2026-11-10.md`。

## P0 该响的地方要响

- [x] `/project-assistant`「完整明细」从「重查同一项目」改为打开整项目未解决抽屉
  - 落地：`module_cr_rows` 支持 `module='*'`（项目口径 totals + 全模块 items + 无 component 的 JQL）；
    `openCrDrawer('*', {scope:'all'})`，标题「全部模块」
- [x] 版本单一来源收口
  - 落地：`APP_VERSION = '10.2.1'`，与 CHANGELOG 顶部同号；`version.py` 注释指向本文件

## P1 交互一致性

- [x] 拖放归属：有落点的页面独占，其余保留全站「选择要打开的工具」
  - 落地：`v5-ux.js` 对 `[data-v5-drop-local]` 放行；标记 plan-generator 三处、workflow 画布；
    excel-analysis / md2pdf 补 drop→input→change
- [x] 未解决 BC 表整行点击打开该条 CR 的抽屉
  - 落地：行带 `data-module` / `data-id`，点击或 Enter/空格打开，目标行 `is-focus` 高亮

## P2 审计进仓库

- [x] `scripts/site_audit.py`：45 页审计，参数化输出，退化退出码 1
- [x] 退化基线：`tiny(<12px)` 与 `overflowX` 任一非零即失败
- [x] 补测试：`tests/test_plans_and_pa_contract.py`（日期补齐 / 表格解析 / `*` 口径）

## P3 文档收尾

- [x] 本文件 + `CHANGELOG.md` v10.2.1 条目
- [x] `tests/_last_run*.txt` 是测试脚本运行时产物，不应进仓库

## v10.3.0 追加（2026-11-11）：性能与分析口径

- [x] 健康分三套算法收敛到 `services/health_score.py`（概览 / 多项目监控 / AI 问答），
  实测 EKHARMONY 15（旧 30）、EKANDES 15（旧 33），blocker 由恒 0 修正为 20/64
- [x] 已解决口径统一：`Verified` 不再回流到未解决；老化分析不再把 `deferred/取消/延期` 当已解决
- [x] 快照新增 `unresolved_status_counts` / `unresolved_severity_counts`，AI 回答与多项目监控读全量分布
- [x] 快照生成 106.7s → 31.4s：知识库同步（58.2s）改后台线程，Jira 分页 100 → 500
- [x] `_AGING_CACHE` / `_MODULE_CR_CACHE` 加上限（32 / 8），按写入时间淘汰
- [x] 新快照落盘时回收上一份快照独占的 CSV（`uploads` 文件数不再只增不减）
- [x] `pa_ops.js` 健康分档位 75/45 → 80/60，与后端 `health_label` 一致
- [x] `tests/test_pa_consistency.py`：10 条口径/回收/上限/保留策略回归；全量 130 passed
- [x] 待口径确认已拍板并落地（见 v10.3.1）：Severity 用 Priority 兜底；
  `Review Invalid` / `Review Won't Fix` 计为终态

## v10.3.1 追加（2026-11-11）：口径补齐与磁盘收敛

- [x] Severity 为空时用 `priority.name` 兜底（只补缺失、不覆盖），`unknown` 50 → 0，
  快照记录 `severity_fallback_count`；EKHARMONY 补 99 条
- [x] `Review Invalid` / `Review Won't Fix` 计为已解决：未解决 260 → 234，BC 130 → 115，
  FAIL 模块 22 → 21，健康分 15 → 17
- [x] 快照 CSV 按项目保留最近 3 份（台账 `data/pa_csv_manifest.json`），
  只回收表头一致的本系统生成文件；一次性清理 488 份 / 945.8 MB
- [ ] 后续：`Review Resolved`（待验证）是否也视为终态，等 eDart 流程确认

## v10.3.2 追加（2026-11-11）：评分只统计 Bug 单

- [x] Jira CSV 11 → 13 列，新增 `Issue Type` / `Priority`；两条分析链路把
  `issue_type` 带进 `all_issues`
- [x] `cr_status_summary.is_bug_issue()` 统一判定；快照、老化分析、模块明细抽屉、
  AI 上下文全部改为只吃 Bug 单
- [x] 快照新增 `bug_total` / `non_bug_total` / `non_bug_types` / `severity_totals` /
  `csv_rows`；`stats` 新增 `total_all` / `bug_total` / `non_bug_total` / `type_unknown`
- [x] 七个项目按新口径重建：EKHARMONY 未解决 234 → 181、BC 115 → 113、分 17 → 19；
  EKANDES 229 → 192、BC 141 → 105、分 18 → 19；EKATLAS 1730 → 1632、BC 353 → 341
- [x] 值班台 KPI「CR 总数」改为「Bug 单」，并展示「另有 N 条非 Bug 单不计入评分」
- [x] pytest 131 passed（新增 Story / Check List 剔除用例）
- [x] 后续：趋势图（近 30 天新增/解决）仍按全量单据统计，若要与评分同源需再改分析器
  - v10.3.2 已完成：`daily_stats` 改为按 Bug 单 `create_date`/`resolved_date` 重算
  - v10.4 完成后：日报图表支持 14/30 天窗口，周报图表同步为同一套 SVG

## 明确不做

- 不动 `templates/_navbar.html` 里「内容铺满整屏」的全站策略（改面太大，继续逐页覆盖）
- 不重做计划生成器的识别链路（v10.2.0 刚收口）
- 不引入前端构建链
