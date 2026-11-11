# Potential-tools 10.9 迭代方案 — 报告读得对，动作接得住

计划发布：2026-11-14
基线：v10.8.0（`ae0cf14`，全量 165 passed，工作区干净，`/health` 200）

## 一、为什么现在做 10.9

v10.8 已经把周报结构、对外身份和三个 P1 修完。下一版的边际收益不在“再加一段报告”，而在三个仍然会让读者读错的点：

1. **周报的对比基线是“昨天”，不是“上周”**：`_load_baseline` 固定 `target = day - 1`，周报也直接调用它。周报头部写“数据窗口：近 7 天”，质量指标的 Change 却是日环比，读者会把一天波动当成一周趋势。
2. **行动项每期重新生成，没人知道上期动作有没有做**：日报/周报的 actions 都是本次调用时从快照推导的临时 dict，没有稳定 ID、没有落库、没有 cross-report 状态。报告能说“这周该做什么”，不能说“上次说的 5 条现在关了 2 条、逾期 1 条、结转 2 条”。
3. **“生成日报”会在没有项目上下文时静默落到 EKSANTOS**：`routes/ai.py::_extract_project_key` 和 `_generate_simple_plan` 都 `return 'EKSANTOS'`，`services/agent_tools.py::_ensure_snapshot`、`services/ai_planner.py` 也把 EKSANTOS 当默认。多项目工作台里，这会直接生成错项目的报告，且用户看不出来。

10.9 不铺新工具页，只做“时间口径正确 + 行动跨期可追踪 + 项目不认错”，并把行动台账接到现有项目助手里。

## 二、现状证据（审计结论）

| 位置 | 现状 | 影响 |
|---|---|---|
| `services/pa_report.py:203-233` | `_load_baseline` 固定取快照日前一天，最远回退 7 天 | 日报正确；周报沿用后变成日环比 |
| `services/pa_report.py:1217` | `generate_weekly_report` 直接调用同一个 `_load_baseline` | 周报 `Change/Trend` 与“近 7 天”标题矛盾 |
| `services/pa_report.py:819-887` | 日报 actions 是临时 dict，按 `act[:80]` 去重 | 跨期无身份、无状态、无逾期判断 |
| `services/pa_report.py:1543-1559` | 周报 actions 同样临时生成，按 `act[:80]` 去重 | 周报与日报各自推导，无法合并台账 |
| `routes/ai.py:1319-1336` | `_extract_project_key` 未命中直接返回 `EKSANTOS` | “生成日报”默认落到 Santos |
| `routes/ai.py:1482-1486` | `_generate_simple_plan` 同样默认 `EKSANTOS` | 简化计划链路同样认错项目 |
| `services/agent_tools.py:170` | `_ensure_snapshot` 缺省取 `ctx.data` 或 `EKSANTOS` | 工具调用可能读错快照 |
| `services/ai_planner.py:69` | 规划提示词写“没有项目名默认 EKSANTOS” | 模型被明确诱导到 Santos |
| `db/report.py` | 只有模板 / 计划 / 推送日志三组表，无行动台账 | 没有可复用的跨期行动数据层 |
| `services/snapshot_history.py` | 已有 30 天归档、`load_latest_before`、`compare_with_last_week` | 具备做周环比的数据基础，只差调用方式 |

## 三、范围与优先级

### P0-1 周报改为真正的周环比（0.5 天）

**改动**

- 把 `_load_baseline` 扩展为可指定回溯窗口：
  `_load_baseline(project_key, snap, lookback_days=1, max_gap_days=BASELINE_MAX_GAP)`。
  日报保持 `lookback_days=1`；周报改为 `lookback_days=7`。
- 周报基线取“快照日 - 7 天”及之前最近一份；该份与目标日差距 `<= 7 天` 才算可用，超过则明确显示不可用，不降级成昨日基线。
- `Data Confidence` 写明基线日期、窗口类型与回退距离：
  `baseline 2026-11-04 (WoW, target 2026-11-04, gap 0d)`；
  不可用时写 `baseline unavailable (no snapshot within 7 days of 2026-11-04)`。
- 周报质量指标列头由含糊的 `Previous` 改为 `Prev Week` / `WoW Change`，与日报的 `Previous` / `Change` 区分。
- 周报执行摘要的 `Risk Trend` 保留“近 7 天”算法，但明确它来自 `daily_stats`，不是基线差分；两套口径都写清。

**验收**

- 构造 D-1、D-3、D-7 三份历史：日报基线 = D-1，周报基线 = D-7。
- 只有 D-1、D-2 两份历史：周报显示 `baseline unavailable`，不拿 D-1 冒充上周。
- 周报正文包含 `WoW` 或 `Prev Week`，不再出现把日环比写成“本周变化”的文案。
- 新增 `tests/test_weekly_baseline.py` 至少 4 条：日/周窗口分离、回退、不可用、文案。

---

### P0-2 行动台账：从“本期动作”到“跨期闭环”（1 天）

**数据层**

- 新增 `db/report_actions.py`，在 `db/base.py::init_db` 建表 `report_action_ledger`：
  `id / project_key / action_key / priority / title / owner / due / gate / first_seen / last_seen / seen_count / status / closed_at / closed_reason`；
  唯一键 `(project_key, action_key)`。
- 状态只允许 `open / cleared`，不做“没再出现就自动关闭”：
  - `issue:<CR-ID>`：该 CR 已不在当前 `unresolved_bc` 中，才标 `cleared`；
  - `functional_blockers`：功能性 Blocker 计数归零，才标 `cleared`；
  - `module:<module>`：该模块回到 PASS，才标 `cleared`；
  - `cadence`（维持节奏的兜底动作）不落台账，避免制造假行动。
- 报告生成时 `upsert` 当前动作；同一天重复生成不增加 `seen_count`，保证幂等。

**报告展示**

- 日报/周报的 Action 区上方增加一行：
  `Action Continuity: 5 open (3 carried, 2 new) · 1 overdue · 1 cleared since last report.`
- Action 表增加两列：
  `Status`（`new / carried / overdue / cleared`）与 `First Seen`；
  周报保留中文列名：`状态` / `首次提出`。
- 周报执行摘要直接写审计要求的那句：
  `上期 5 条：关闭 2、逾期 1、结转 2。`
- 无台账历史时写 `First report for this project — no prior action baseline.`，不伪造“上期”。

**验收**

- 同一快照连续生成两次：第二次 `carried` 计数正确，`new` 不重复累加，`seen_count` 不因重复生成增加。
- 把某条 Blocker 从快照移除后重生成：对应 `issue:` action 变 `cleared`，并计入 `closed`。
- 把 FAIL 模块拉回 PASS：`module:` action 变 `cleared`。
- 行动 `due < report date` 且仍 `open`：显示 `overdue`。
- 首次生成不出现“上期”数字；台账为空也能正常出报告。
- 新增 `tests/test_action_ledger.py` 至少 6 条；日报/周报各 1 条集成断言。

---

### P0-3 项目上下文不再静默默认 EKSANTOS（0.5 天）

**解析顺序**

1. 用户显式写了项目名 / Key（Santos、Pasha、EKSANTOS…）→ 用显式项目；
2. 请求带当前项目上下文（前端从项目助手当前选择传入 `project_key`）→ 用上下文；
3. 会话里最近一次成功选择/生成的项目 → 用最近项目；
4. 仍无法确定 → 返回候选列表并要求用户选择，**不默认 EKSANTOS**。

**改动**

- `routes/ai.py::_extract_project_key` 未命中返回 `None`，不再 `return 'EKSANTOS'`；映射表改为从本地快照摘要/`_projects.json` 动态构建，避免新增项目还要改硬编码。
- `_generate_simple_plan` 使用同一解析器；未解析时不生成“查 EKSANTOS”的计划。
- `services/agent_tools.py::_ensure_snapshot` 去掉 `or 'EKSANTOS'`；无项目时返回 `未指定项目，请先选择项目` 的可读错误。
- `services/ai_planner.py` 删除“默认 EKSANTOS”指令，改为“项目不明确时不要猜测，先问用户”。
- 前端 AI 对话/项目助手请求体带当前 `project_key`；统一从项目页当前选择读取，不再各自写死。
- 定时任务必须显式保存 `project_key`；创建时校验，缺失直接拒绝。

**验收**

- 当前项目为 Pasha，输入“生成日报” → 生成 EKPASHA 日报，不生成 Santos。
- 无任何上下文，输入“生成日报” → 不执行，返回候选项目列表。
- 输入“Santos 日报” → 仍解析为 EKSANTOS。
- `grep -R "return 'EKSANTOS'" routes services` 无命中；`agent_tools` 无 `or 'EKSANTOS'` 兜底。
- 新增 `tests/test_project_context.py` 至少 5 条：显式名、上下文、最近项目、无上下文、定时任务校验。

---

### P1-1 项目助手加只读“行动台账”面板（0.5 天）

- 新增 `GET /api/project/action-ledger?project_key=...`，返回计数与行：
  `open / carried / overdue / cleared`、`action_key / title / owner / due / gate / first_seen / status`。
- 项目助手右侧或底部加一块轻量面板，复用现有深色卡片与 4px 栅格；只读，不新增页面、不改导航。
- 空态写 `暂无行动台账；生成一次日报后开始记录`，不显示假数据。
- 验收：Santos 生成两次日报后，面板计数与报告 `Action Continuity` 完全一致；1440×900 与 390px 不溢出。

---

### P1-2 AI 对外措辞：项目名与 CR 号分离（0.5 天）

- 只在最终用户可见文本上做替换：独立出现的项目 Key（`EKSANTOS`）→ 项目显示名（`Santos`）；
  `EKSANTOS-9047` 这类 CR 号保持原样，绝不替换。
- 不动内部日志、JQL、幂等键、提示词缓存。
- 验收：问“EKSANTOS 现在怎么样”回答标题为 Santos；问“EKSANTOS-9047 是什么问题”回答保留单号；新增 2 条测试覆盖独立 Key 与 CR 号。

---

### P2 收尾（按余量做）

- **主题契约收口**：文档明确站点 dark-only；删除“浅色截图验收”这类不可达承诺，不再为截图临时覆盖全局主题守卫。项目助手 light 死 token 只做标注，不在本轮大改样式。
- **邮件客户端实测**：Outlook Web + 390px 各一张，确认深色头、表格、折行；不改暗色邮件主题。
- **历史笔记重生成**：Santos 日报/周报、Harmony 日报按 10.9 重新生成，旧版保留。
- **`Review Resolved` 口径**：继续保持默认“未解决”，只在文档记录等待 eDart 确认，不擅自改默认值。
- **计划库节点 owner/meta 为空**：继续由 issue developer 兜底，不在本轮改计划库数据。

## 四、统一验收口径

1. `pytest tests -q` 全绿，基线 165 → 预计 ≥180；新增周报基线、行动台账、项目上下文、台账 API、措辞分离用例。
2. Santos 同一天生成日报 + 周报：
   - 日报基线为昨日，周报基线为上周同日；
   - 两份报告的 KPI、健康分、Gate、模块通过率逐项相等；
   - 周报出现 `WoW` 口径，正文无 `Not Available`（除确实无历史）。
3. 连续两次生成同一项目报告：行动 `carried / new / overdue / cleared` 计数稳定；同一天重复生成不增加 `seen_count`。
4. 多项目：Pasha 上下文下“生成日报”落到 EKPASHA；无上下文时要求选择项目，不生成 Santos。
5. 项目助手行动台账面板的计数与报告正文一致；深色 1440×900 与 390px 截图正常。
6. 版本：`/health` 200，页面版本 `10.9.0`，CHANGELOG / README / ROADMAP_10.9 同号。
7. Git：一个版本提交，提交信息带 `v10.9.0`；工作区干净。

## 五、排期

| 时间 | 内容 | 产出 |
|---|---|---|
| 11-12 上午 | P0-1 周报周环比 + P0-3 项目上下文 | 基线窗口、解析器、测试 |
| 11-12 下午 | P0-2 行动台账数据层 + 日报接入 | 表、服务、日报连续性 |
| 11-13 上午 | P0-2 周报接入 + P1-1 台账面板 | 周报“上期 5 条”、只读面板 |
| 11-13 下午 | P1-2 措辞分离 + 全量测试 | 测试、截图 |
| 11-14 上午 | 文档、版本号、发布、推送 | CHANGELOG / README / commit / push |

预留 0.5 天缓冲。P0 冲突时先保“周报周环比”和“项目上下文”，行动台账可只接日报，周报顺延到 10.9.1。

## 六、风险

- **周报基线改动会碰现有契约测试**：`test_report_metrics.py` 里有周报基线/文案断言，先改 `_load_baseline` 签名与文案，再补测试，避免先红后绿掩盖问题。
- **行动台账误关闭**：只允许证据驱动的 `cleared`（CR 消失、模块 PASS、计数归零），不因“本次没进前 3 条”自动关闭；否则会把仍然存在的动作标成完成。
- **重复生成污染计数**：`seen_count` 按“每个报告日一次”去重，不能按调用次数累加；调度器重试也必须幂等。
- **项目上下文仍可能被模型猜**：提示词只能降低概率，最终以服务端解析器为准；解析失败必须拒绝执行，不允许工具层兜底到 EKSANTOS。
- **行动台账表是新增持久化**：需要 `init_db` 建表与空表兼容；不上迁移脚本，旧库启动时自动建表，首份报告全部记 `new`。
- **主题仍不可浅色**：本轮只做文档收口，不尝试绕过 `templates/_navbar.html` 的主题守卫，避免再次产出“名义浅色、实际深色”的假验收。

## 七、明确不做

- 不新增工具页、不改导航结构。
- 不做暗色邮件主题，不做全站浅色主题。
- 不统一日报英文 / 周报中文；语言策略不在本轮拍板。
- 不批量拉 Jira changelog，不改 Reopen 统计口径。
- 不重算指标定义，只复用现有 `_snap_metrics` 与 `snapshot_history`。
- 不改计划库节点数据与 `Review Resolved` 默认值。
- 不做行动项手工关闭/编辑；本轮只做证据驱动的自动状态与只读面板。

## 八、待确认（不阻塞开工）

1. 周报是否接受“基线缺失时不降级到昨日”，宁可显示 `baseline unavailable`。
2. 行动台账首版是否只读；若需要手工关闭，放到 10.9.1。
3. `Review Resolved` 的 eDart 流程结论仍未到，本轮不改默认值。

## 九、实施结果（2026-11-11 收口）

| 项 | 状态 | 落地位置 |
|---|---|---|
| P0-1 周报周环比 | 已完成 | `services/pa_report.py::_load_baseline` / 周报基线文案与质量表头；`tests/test_weekly_baseline.py` 4 条 |
| P0-3 项目上下文 | 已完成 | `services/pa_snapshot.py::resolve_project_context`；`routes/ai.py`、`services/agent_tools.py`、`services/ai_planner.py`、`templates/agent_chat.html`；`tests/test_project_context.py` 5 条 |
| P0-2 行动台账 | 已完成 | `db/report_actions.py`、`db/base.py` 两表；日报/周报 actions 接入；`tests/test_action_ledger.py` 8 条 |
| P1-1 台账面板 | 已完成 | `GET /api/project/action-ledger`、`templates/project_assistant.html`、`static/js/project_assistant.js` |
| P1-2 对外措辞 | 已完成 | `services/pa_common.py::localize_project_keys / localize_result`；`tests/test_project_wording.py` 4 条 |
| P2 主题契约 | 已完成 | `docs/THEME_CONTRACT.md`，深色唯一交付主题，浅色不伪造截图 |
| P2 邮件验收 | 已完成 | 真实周报邮件 HTML：1200px 与 390px 均无横向溢出；390 行动表收为 5 列（优先级/行动/Owner/截止日/状态），截图 `_v109_email_desktop.png` / `_v109_email_mobile.png` |
| P2 历史笔记 | 已完成 | Santos 日报/周报、Harmony 日报按 v10.9 重生成，旧版保留；新 note_uid 带 `-v109` |
| P2 冻结项 | 已复核 | `Review Resolved` 仍默认未解决；计划库 owner/meta 未改 |
| 测试基线 | 187 passed | 165 + 新增 / 改动 22 条 |

未做项与“明确不做”一致：暗色邮件、全站浅色、语言统一、Jira changelog、指标定义、计划库数据、手工关闭/编辑。

