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

## 明确不做

- 不动 `templates/_navbar.html` 里「内容铺满整屏」的全站策略（改面太大，继续逐页覆盖）
- 不重做计划生成器的识别链路（v10.2.0 刚收口）
- 不引入前端构建链
