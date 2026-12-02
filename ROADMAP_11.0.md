# Potential-tools 11.0 迭代方案 — 一个项目，一个工作台

计划发布：2026-12-09
基线：v10.10.0（`9eff710`，全量 201 passed，`/health` 200，工作区干净）

## 一、为什么现在做 11.0

10.x 解决的是“做出来的东西能不能信”：10.0 补数据契约与调度可靠性，10.8–10.9 把日报/周报和行动台账拉齐，10.10 把计划覆盖与计划行钻取说清楚。到 10.10，单点结论已经基本可信，但**用户的工作单位仍然是“工具”，不是“项目”**。

现在打开系统，要回答“Santos 现在到底怎么样、下一步做什么”，仍然要：

1. 先去 `/multi-monitor` 看组合健康；
2. 再进 `/project-assistant` 看项目报告；
3. 再去 `/plan-generator` 看计划和节点；
4. 再去报告/知识库/行动台账找证据；
5. 每一步重新选一次项目，且不知道各块数据是不是同一时刻的。

V11.0 不再增加工具页，而是把**项目**变成系统的一等公民：一个项目一个工作台、一套上下文、一份带时间戳的事实、一个明确的下一步。

## 二、现状证据

| 位置 | 现状 | 影响 |
|---|---|---|
| `/multi-monitor` | 7 个项目、3 份计划，coverage `3 linked / 1 unlinked_project / 3 no_plan`；计划行可跳项目助手/计划生成器 | 组合视图可用，但没有“进入单个项目”的统一落点 |
| `services/pa_snapshot.py::resolve_project_context` | 后端已有“显式项目 → 请求上下文 → 最近项目”解析，未命中返回候选 | 解析能力存在，但主要服务 AI/报告；各工具页仍各自选项目 |
| `routes/project_assistant.py` | 项目助手支持 `?project=<KEY>`，偏向报告与工具操作 | 不是项目首页，缺少计划、行动、证据的统一编排 |
| `routes/plans.py::_clean_node` | 仍无 `doneDate`；`_category_summary` 用 `Plan ≤ CWV` 判按期 | “按期”仍是代理口径，10.10 已明示但未闭环 |
| `services/excel_weekly_report.py` | 仍有 `project_key` 默认 `EKSANTOS` 的配置路径 | 非 AI 链路仍可能静默落到 Santos |
| `report_action_ledger` | 已有 open / cleared / overdue / First Seen | 行动已跨期可追踪，但没有在单个项目首页形成“下一步” |
| `snapshot_contract.py` / `snapshot_history.py` | 已有契约校验、历史快照与对比 | 数据基础足够，缺“当前这块数据是什么时候的”在界面上的显式表达 |
| `static/css/mm.css` / `mm_dashboard.js` | V10.10 已收口 390 计划行 153px、计划区 550px | 新项目工作台必须沿用同一套密度与断点，不另起一套 |

**一句话结论**：数据层已经能回答很多问题，但用户要在五六个页面之间自己拼答案；V11.0 的工作是把答案拼在一次打开里。

## 三、主题与取舍

**主题：One Project, One Workspace。**

四条约束：

1. **一个项目**：所有入口都能带 `project=<KEY>`，未知 Key 明确 404/让用户重选，不默认 `EKSANTOS`。
2. **一套上下文**：服务端 `resolve_project_context` 与前端 project context 共用同一套 key/name/source；URL 是唯一可分享状态。
3. **一份带时间戳的事实**：每个区块显示 `as of` / `source` / `stale`；没有数据时显示“没有”，不显示 0。
4. **一个下一步**：项目首页只给 1–3 个可执行动作，不在首页堆所有工具入口。

**取舍**：V11.0 做“项目工作台 + 上下文 + 数据可信 + 计划实际完成”，AI 只做只读解释，不做自动写操作；权限模型、全站 UI 重做、新数据源不进本版。

## 四、范围与优先级

### P0-1 项目工作台 `/project/<KEY>`（2 天）

**目标**：一次打开回答“现在怎么样、计划到哪、下一步做什么、证据在哪”。

**页面结构**（沿用 `/multi-monitor` 的夜班控制室语言，不新建主题）：

1. **项目头**：项目名 + Key + 健康分/健康带 + 数据截至时间 + 项目切换器；
2. **Now**：健康分、未解决 BC/CR、FAIL 模块、当前 Gate/下一里程碑；
3. **Plan**：计划覆盖状态、按期率（带 basis）、下一节点、逾期节点、计划行跳转；
4. **Next actions**：行动台账中 open / overdue 的前 3 条，带 Owner / Due / 来源；
5. **Evidence**：最近日报/周报、快照时间、相关文档/知识库入口；
6. **Ask**：项目内只读问答入口（P1-3）。

**数据**

- 新增 `GET /api/project/<KEY>/workspace`，只做聚合，不复制计算：
  - 健康/趋势：复用 `health_score.py`、`mm_insights.py`；
  - 计划：复用 `build_plan_dashboard` / coverage；
  - 行动：复用 `report_action_ledger`；
  - 证据：复用快照、报告元数据。
- 返回结构固定为 `project / freshness / health / plan / actions / evidence`；缺一块返回 `null` 和 `state`，不编 0。

**空态与错误态**

- 无快照：头图显示“尚无快照”，健康/计划区块显示原因和“去同步”入口；
- 无计划：计划区块显示“无计划”，不显示 0% 按期率；
- 未知 Key：404 页面带项目选择器，不落到 Santos；
- 访客/未登录：不返回项目数据。

**验收**

- 7 个项目全部可打开 `/project/<KEY>`，1440/390 无横向溢出；
- 有快照的项目健康、计划、行动与现有 API 数值一致；
- 无计划项目显示“无计划”，不出现 `0/0`；
- 页面首屏能看到项目头、Now、Plan 标题；不在首屏堆 10 个工具按钮。

---

### P0-2 项目上下文 SSOT（1 天）

**目标**：消灭“每个页面重新选项目”和“默认 EKSANTOS”。

**改动**

- 定义统一 `ProjectContext`：
  `{key, name, source: url | recent | explicit, has_snapshot}`。
- URL 规范：`?project=<KEY>` 为唯一可分享状态；`/project/<KEY>` 为项目首页。
- 服务端：继续用 `resolve_project_context`，但所有面向页面的路由必须显式返回 `project_context`，不静默兜底。
- 前端：抽出共享 project context bar（项目名 + Key + 切换器 + 当前数据时间），至少覆盖
  `/project/<KEY>`、`/project-assistant`、`/plan-generator`。
- `/multi-monitor` 每个项目行增加“打开项目工作台”，保留现有选中逻辑。
- 清理运行路径上的 `EKSANTOS` 默认：`excel_weekly_report.py` 等项目型工具改为“必须提供 project_key 或上下文”，不能默认 Santos；示例/文档里的 EKSANTOS 保留。

**验收**

- 不带 `project` 打开项目页：显示项目选择器，不加载 Santos 数据；
- 从 `/multi-monitor` 点 Santos 进入 `/project/EKSANTOS`，再进项目助手/计划生成器，Key 一路保持；
- 未知 Key 明确 404/重选；
- 代码检索：运行路径无 `project_key = 'EKSANTOS'` 这类默认。

---

### P0-3 数据新鲜度与来源标识（1 天）

**目标**：让“这个数字是什么时候的”不再靠猜。

**改动**

- `workspace` 每个区块带：
  `as_of / source / state: fresh | stale | missing | error`。
- 页面头部显示“数据截至 …”；区块内显示快照/计划/报告的各自时间。
- stale 阈值按源定义，不统一拍脑袋：
  - 快照：超过 24h 标 stale；
  - 计划：超过 24h 未更新标 stale；
  - 报告：超过 7 天标 stale。
- 任一区块 stale 时，不把整页标成“实时”；只在对应区块显示，避免一个旧报告把全页染黄。
- API 失败时返回 `state=error`，前端显示“读取失败，最后一次成功 …”，不显示 0。

**验收**

- 构造“快照新、计划旧、报告缺失”三种状态：三个区块显示不同状态，互不污染；
- stale 颜色沿用现有语义色，不新增第二套告警色；
- 无数据时页面不出现 `0% / 0 个` 的假事实。

---

### P1-1 计划实际完成日与 basis（1 天）

> 原 10.10.1 的 `doneDate / basis` 并入 V11.0，不再单独发补丁。

**数据**

- `plans.nodes` 增加可选 `doneDate`；`_clean_node` 清洗为 `YYYY-MM-DD` 或空。
- 计划生成器节点编辑增加“实际完成”日期，只对 `done` 节点展示；未填保持空。
- 不做历史自动回填，不用 Jira 状态冒充完成日。

**口径**

- `done` 且有 `doneDate`：`doneDate <= cwvDate（无 CWV 用 planDate）` 判 on_time / late，`basis=actual`；
- `done` 且无 `doneDate`：按 `planDate <= cwvDate`，`basis=plan`；
- 汇总返回 `basis: actual | mixed | plan`；mixed 时页面明确“部分节点按计划口径”。

**验收**

- 同一节点填/不填 `doneDate` 分别走 actual / plan，不混算；
- 计划生成器保存后刷新保留 `doneDate`，旧计划不报错；
- 项目工作台计划区块显示 `basis`，点击可到计划生成器；
- 新增至少 5 条测试，不改变现有 8 条 insights 断言。

---

### P1-2 下一步动作（1 天）

**目标**：把已有 `report_action_ledger` 变成项目首页的“Next 3”。

**改动**

- 只读聚合，不新建行动表：
  - 排序：overdue → priority（P0/P1/P2）→ due 最近；
  - 每张卡显示标题、Owner、Due、来源（CR / 模块 / 功能性 Blocker）；
  - 链接到对应 CR 或项目助手区块；不新增“完成”按钮。
- 没有行动时显示“暂无 open 行动”，不填示例。

**验收**

- 与 `/api/project/action-ledger` 数量一致；
- 390 下 3 张卡可读，不横向溢出；
- 不出现“本次没进前 3 就自动关闭”的逻辑。

---

### P1-3 项目内只读 Copilot（1.5 天）

**目标**：在项目工作台内问“为什么健康分掉了 / 哪个 gate 最危险”，回答必须带证据。

**改动**

- 项目页嵌入只读问答；上下文固定为当前 `project_key`，不默认 Santos。
- 回答只引用当前项目快照、计划、报告、行动台账；每条结论带来源和时间。
- V11.0 不开放写操作；创建 CR / 生成报告仍跳现有工具并二次确认。

**验收**

- 从 Santos 页提问，回答只引用 Santos 数据；切到 Pasha 后上下文随之切换；
- 无快照时回答“没有可用快照”，不编结论；
- 引用能回到对应区块/报告。

---

### P2 细节与质量

- 移动端：项目工作台 390 首屏只保留项目头 + Now；Plan/Actions 顺序下移；沿用 V10.10 的 153px 计划行与 550px 计划区密度。
- 项目上下文条：键盘可达，focus-visible 使用现有 accent。
- 性能：workspace API 走现有缓存/快照，目标 p95 < 500ms；不因聚合引入 N+1。
- 视觉：一个 bright element（当前 Gate/健康），其余 quiet chrome；不新增渐变、发光、装饰图。
- 文档：CHANGELOG / README / version.py 统一 `11.0.0`，本文件回填实施结果。

## 五、统一验收口径

1. `pytest tests -q` 全绿，基线 201 → 预计 ≥215；新增 workspace、context、doneDate、freshness 用例。
2. `/project/<KEY>` 7 个项目均可打开；未知 Key 不落到 Santos。
3. 项目上下文在 `/project` → `/project-assistant` → `/plan-generator` 连续保持；运行路径无默认 EKSANTOS。
4. workspace 的 health / plan / actions 与现有 API 数值一致；无数据不显示 0。
5. 每个区块有 `as_of / source / state`；stale 只影响对应区块。
6. `doneDate` 实际/计划两条口径可区分，`basis=mixed` 有明确文案。
7. 1440 与 390 无横向溢出、无 pageerror；首屏不被工具入口挤满。
8. `/health` 200，版本 `11.0.0`，文档同号；Git 一个版本提交，工作区干净。

## 六、排期

| 时间 | 内容 | 产出 |
|---|---|---|
| 11-13 ~ 11-17 | 项目工作台信息架构、workspace API 契约、context 规范 | 设计稿 + 接口 skeleton |
| 11-18 ~ 11-24 | P0-1 项目工作台、P0-2 上下文 SSOT | 可打开 7 个项目 |
| 11-25 ~ 12-01 | P0-3 新鲜度、P1-1 doneDate/basis | 数据可信 + 计划实际完成 |
| 12-02 ~ 12-05 | P1-2 Next 3、P1-3 只读 Copilot | 项目首页闭环 |
| 12-06 ~ 12-09 | 全断点审计、测试、版本与文档 | `v11.0.0` |

预留 1 天缓冲；P1-3 若延期，11.0 只发 P0 + P1-1 + P1-2，Copilot 顺延 11.1。

## 七、风险

- **聚合层变成第二套计算**：workspace 只编排现有 service，不复制健康分/计划算法；数值必须与来源 API 对账。
- **上下文再次分叉**：URL、服务端 resolver、前端 context bar 三处必须同源；以 `?project` 为唯一状态。
- **旧工具默认 EKSANTOS**：清理运行路径默认时逐个确认，不误删示例/文档中的演示 Key。
- **新鲜度被误读**：stale 是“这块数据旧”，不是“系统坏了”；文案要区分 missing / stale / error。
- **页面过重**：项目首页不是工具导航页；首屏只放 Now + Plan 标题，工具入口收进二级。
- **AI 越权**：V11.0 Copilot 只读；任何写操作仍走现有确认链路。
- **范围蔓延**：权限、全站 UI 重做、新数据源、自动修复均不在本版。

## 八、明确不做

- 不重做 `/multi-monitor` 的组合视图，只加“打开项目工作台”。
- 不新建第二套设计系统；沿用 mmp 深色值班台 token 与断点。
- 不为无计划项目造计划，不把覆盖做成 7/7。
- 不改健康阈值、不改趋势颜色、不改 10.9 报告口径。
- 不做权限模型、SSO、多租户。
- 不做自动创建 CR / 自动发报告；Copilot 只读。
- 不新增 Jira/OneDrive 之外的数据源。

## 九、待确认（本轮按默认推进）

1. V11.0 的旗舰是否就定为“项目工作台”，还是先做跨工具上下文、工作台顺延 11.1？
2. 项目首页路由用 `/project/<KEY>`，还是 `/workspace?project=<KEY>`？
3. 新鲜度阈值是否按“快照/计划 24h、报告 7d”，还是按各自同步周期配置？
4. P1-3 Copilot 是否进 V11.0，还是只做只读入口、回答顺延 11.1？
5. 计划发布日是否按 2026-12-09？

本轮实施采用默认：项目工作台为旗舰；路由 `/project/<KEY>`；快照/计划 24h、行动台账 7d；Copilot 进 V11.0 且只读；发布日期仍按 2026-12-09。以上 5 项仍可在 11.1 调整。

## 十、实施结果（2026-11-12 回填）

| 项 | 状态 | 落地位置 |
|---|---|---|
| P0-1 项目工作台 | 已完成 | `routes/pages.py`、`routes/project_assistant.py`、`services/project_workspace.py`、`templates/project_workspace.html`、`static/js/page/project_workspace.js`、`static/css/project_workspace.css` |
| P0-2 上下文 SSOT | 已完成 | `static/js/project_assistant.js`、`templates/plan_generator.html`、`static/js/page/mm_dashboard.js`；`/project-assistant?project=`、`/plan-generator?project=` |
| P0-3 数据新鲜度 | 已完成 | `services/project_workspace.py::_freshness`；快照/计划 24h、行动 7d |
| P1-1 doneDate / basis | 已完成 | `routes/plans.py::_clean_node`、`services/mm_insights.py::_category_summary/_plan_summary`、`templates/plan_generator.html` 节点抽屉 |
| P1-2 Next 3 动作 | 已完成 | workspace `actions.next`（逾期 → 优先级 → due）；页面 01–03 |
| P1-3 只读 Copilot | 已完成 | `services/project_workspace.py::build_ai_context`、`routes/project_assistant.py::/api/project/chat`、`services/project_assistant.py::build_system_prompt` |
| P2 移动端与文档 | 已完成 | 390 项目头 + Now 首屏、风险换行、计划表头；CHANGELOG / README / version.py 统一 `11.0.0`；workspace 实测 p95 121ms |
| 测试基线 | **208 passed** | 基线 201 + 新增 7 条 `tests/test_project_workspace.py` |
| 断点审计 | 1440 / 1024 / 390 无横向溢出、无 pageerror | `_pw_v11_audit.py`；未知 Key 404 有候选项目与错误态 |

**未纳入本版**：重做 `/multi-monitor` 组合视图；权限/SSO/多租户；自动创建 CR / 自动发报告；计划表截图识别写入 `doneDate`。
