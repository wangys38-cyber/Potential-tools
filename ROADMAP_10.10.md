# Potential-tools 10.10 迭代方案 — 计划可信，值班台能追

计划发布：2026-11-18
基线：v10.9.0 + 值班台三次提交（`3fd60d1`，全量 195 passed，`/health` 200，工作区干净）

## 一、为什么现在做 10.10

v10.9 解决的是报告口径：周报周环比、行动台账、项目上下文。v10.9 之后的三次提交把多项目值班台补成了可用的组合视图：趋势预判、软件计划达成、健康条红白绿、首屏计划摘要、移动端计划行压缩。

现在的主要风险不再是“少一个图表”，而是**计划数字会被读成它并不代表的含义**：

1. **83% 只覆盖 3/7 个项目**：`GET /api/project/insights` 当前返回 3 份计划、7 个项目；Andes、Harmony、Atlas 没有候选计划，Pasha Row 有“Pasha MR3”候选但按一一分配未拿到（属于“有计划候选、未分配”）。首屏 KPI 显示 `83% · 29/35 节点 · 5 逾期`，没有把 `3/7` 的覆盖范围写在数字旁边，容易被读成“全组合计划按期率”。
2. **计划关联只靠项目名模糊匹配**：`services/mm_insights.py::_match_plans` 按 `projectName` 归一化后匹配（exact / prefix / contains），没有显式 `projectKey`。项目改名、同名变体或新增项目时，关联关系不可审计，也无法在界面上修正。
3. **“未关联计划”混在一起**：当前页脚把“无计划项目”和“有候选但未分配的项目”写成一串，前者要新建计划，后者要改 Key 或拆计划，两种动作不能共用一个标签。
4. **计划行不可钻取**：计划区是静态展示，看到 0% 或 5 逾期后，不能直接跳到计划生成器或项目助手查看节点。
5. **“按期”口径仍是代理指标**：`plans.nodes` 没有实际完成日期，`_category_summary` 用 `Plan ≤ CWV` 判定按期，`done` 节点无法回答“实际是哪天完成、比 CWV 晚几天”。当前 footnote 已写明，但读者仍可能把它当成实际完成表现。
6. **版本未收口**：值班台三次提交在 `v10.9.0` 之后，`version.py` 仍是 `10.9.0`，CHANGELOG 没有这三项；下一版需要一个明确的版本边界。

10.10 不铺新工具页，只做“计划覆盖说得清、关联改得了、数字点得进去、实际完成日可选记录”。

## 二、现状证据（审计结论）

| 位置 | 现状 | 影响 |
|---|---|---|
| `GET /api/project/insights` | 登录 user 1：`trends 7 / plans 3 / project_count 7` | 计划覆盖率 3/7，首屏 KPI 未显示分母 |
| `services/mm_insights.py::_match_plans` | 仅按 `projectName` 归一化匹配，score 100/75/45，一一分配 | 改名或近似项目名会错配；无显式映射入口 |
| `routes/plans.py::save_plan` | `meta` 已可持久化任意字典，当前未写 `projectKey` | 有低成本落点，不需要新表 |
| `templates/multi_monitor.html` / `mm_dashboard.js` | 第 5 个 KPI 显示 `83%`，note 为 `29/35 节点 · 5 逾期` | 缺 `3/7 项目`，组合口径不完整 |
| `mm_dashboard.js::planRow` | 计划行是静态 `div`，只有下一节点 tooltip | 看到异常后无法跳到计划明细 |
| `routes/plans.py::_clean_node` | 字段只有 `date / planDate / cwvDate / status`，无实际完成日 | 只能做计划口径，不能做实际达成口径 |
| `services/mm_insights.py::_category_summary` | `done` 且 `plan <= cwv` 记 on_time，否则 late；非 done 过期记 overdue | 口径是代理指标，需在 UI 明示 |
| `ROADMAP_10.9.md` / `CHANGELOG.md` / `version.py` | 10.9 已收口；10.9 后三次提交未进版本 | 需要 10.10 版本边界 |

当前已交付、10.10 只需纳入版本说明的部分：

- 趋势预判：最近 4–7 次快照，健康分首尾差 `≥+2 / ≤-2` 判向好/向差，其余持平；未解决 CR 变化只进 tooltip。
- 软件计划达成：按项目名匹配计划，软件类分类过滤，`Plan ≤ CWV` 记按期，日期已过未完成记逾期。
- 健康条：`<60` 红、`60–79` 白、`≥80` 绿，健康分数同步上色，标题右侧图例。
- 首屏：第 5 个 KPI `软件计划达成`；移动端计划行 `189px → 153px`，计划区 `658px → 550px`。

## 三、范围与优先级

### P0-1 计划关联显式化与覆盖口径（1 天）

**数据与匹配**

- 在计划 `meta` 增加 `projectKey`（如 `EKSANTOS`）。`save_plan` 已支持 `meta`，不需要新表。
- `_match_plans` 优先级改为：
  1. `meta.projectKey` 精确命中项目 Key，score 1000；
  2. 现有 `projectName` 归一化匹配，score 100/75/45；
  3. 仍一一分配，一个计划最多一个主关联项目；Pasha Row 不自动共用 Pasha 计划。
- 计划生成器增加“关联项目”选择器（可空，列出当前项目 Key/显示名）；保存时写入 `meta.projectKey`。
- 显式 Key 失效时（项目不存在）不静默回退到模糊匹配，返回 `link_state=invalid`。

**覆盖状态**

`build_plan_insights` 返回值增加覆盖汇总，不改变现有 `plans` 结构：

```json
{
  "coverage": {
    "project_count": 7,
    "linked_count": 3,
    "unlinked_project_count": 1,
    "no_plan_count": 3,
    "unlinked_plan_count": 0,
    "linked_rate": 42.9
  }
}
```

口径：
- `linked_count`：项目已分配到计划；
- `unlinked_project_count`：项目存在候选计划，但没有分配上（含显式 Key 失效）；
- `no_plan_count`：计划库中没有该项目的候选计划；
- `unlinked_plan_count`：计划库中存在、但没有匹配到任何项目的计划数（不以项目为分母）；
- 恒等式：`linked_count + unlinked_project_count + no_plan_count = project_count`；
- 当前数据：`7 / 3 / 1 / 3 / 0`（Pasha Row 为 `unlinked_project`，Andes / Harmony / Atlas 为 `no_plan`），所以 KPI 只能写 `3/7 项目`，不能把 83% 当成全组合。

**界面**

- 首屏 KPI note 改为 `3/7 项目 · 29/35 节点 · 5 逾期`；`3/7` 永远在，避免 83% 被读成全组合；只有逾期数字保持告警色。
- 计划区 meta 保持 `3 / 7 个项目已关联计划`。
- 页脚拆分两类，空的一类不显示：
  - `无计划：Andes、Harmony、Atlas`（当前状态）
  - `计划未关联：Pasha Row`（当前状态，有候选计划但一一分配未拿到）
  - `未匹配计划：<计划名>`（只有 `unlinked_plan_count > 0` 时出现）
  - `显式关联失效：<计划> → <KEY>`（只有 `invalid_links` 非空时出现）
- 无计划项提供“去计划生成器新建”的文字链接，不新增页面。

**验收**

- 当前数据下 coverage = `project_count 7 / linked 3 / unlinked_project 1 / no_plan 3 / unlinked_plan 0`，首屏显示 `3/7 项目`。
- 把某计划的 `meta.projectKey` 设为 `EKPASHALOC` 后，Pasha Row 变为 linked，Pasha 不再被误占。
- 显式 Key 指向不存在项目时不回退模糊匹配，进入 `invalid_links`。
- 同名/近似项目不会一计划挂两个项目。
- 新增 `tests/test_mm_plan_links.py` 6 条：显式优先、一一分配、invalid、no_plan/unlinked_plan、coverage 恒等式、候选落选。

---

### P0-2 首屏计划摘要可解释、可跳转（0.5 天）

- 第 5 个 KPI 增加点击/键盘行为：跳到 `#mmpPlansTitle`，滚动到计划区；保留 `aria-label="查看软件计划达成明细"`。
- KPI note 的 `5 逾期` 保持语义色，但 `3/7` 用 `t3`，避免整行都读成告警。
- 计划区标题与 KPI 之间加一条锚点说明，不新增模块；首屏仍只放摘要，完整明细在下方。
- 计划区标题不再出现“只露半行”的孤立状态：1440×900 下至少完整显示标题与 meta，第一行露出顶部作为滚动提示。

**验收**

- 1440×900 点击 KPI 后页面滚动到计划区标题，计划区可见。
- 键盘 Tab 可触发；不改变现有行选中逻辑。
- 1440、1024、860、390 点击后无 pageerror、无横向溢出。
- 首屏 KPI 文案完整读取为 `软件计划达成 83% 3/7 项目 · 29/35 节点 · 5 逾期`。

---

### P0-3 版本与交付收口（0.5 天）

- `version.py` 改 `10.10.0`；`CHANGELOG.md` 新增 v10.10.0，补记 10.9 后三次值班台提交。
- `README.md` 版本与功能清单同步：值班台趋势、计划达成、健康条、首屏摘要、移动端密度。
- `ROADMAP_10.10.md` 保留，作为本版计划与实施结果回填位置。
- 统一验收：`/health` 200，页面版本 `10.10.0`，全量测试 201 passed，工作区干净。P1-2 实际完成日与 P2-2 脚注折叠不在本版范围，顺延 10.10.1。

**明确**：不改已有 10.9 报告口径，不改 `test_weekly_baseline.py` / `test_action_ledger.py` 的断言。

---

### P1-1 计划行钻取（0.5 天）

- 每个计划行增加两个文字动作：
  - `项目助手` → `/project-assistant?project=<KEY>`
  - `计划生成器` → `/plan-generator`
- 若计划 API 支持按 `plan_id` 打开，则计划生成器链接带 `?plan=<plan_id>`；不支持则先到列表，不伪造深链。
- 行本身仍不可点击，避免与选中项目行混淆；动作只放在行尾，保持静态阅读。
- 空计划/失败态不显示动作。

**验收**

- Santos 行的“项目助手”落到 `EKSANTOS` 项目页；“计划生成器”落到计划列表。
- 390 下两个动作不换行压字；1440 下不增加计划行高度超过 8px。
- 无 pageerror；链接不新开窗口。

---

### P1-2 节点实际完成日（本版 deferred，顺延 10.10.1）

**数据**

- `plans.nodes` 增加可选 `doneDate`，`_clean_node` 清洗为 `YYYY-MM-DD` 或空。
- 计划生成器节点编辑增加“实际完成”日期输入；只对 `done` 节点展示，未填保持空。
- 不做历史自动回填，不用 Jira 状态冒充计划完成日。

**口径**

- `done` 且有 `doneDate`：按 `doneDate <= cwvDate（无 CWV 用 planDate）` 判 on_time / late；
- `done` 且无 `doneDate`：继续按 `planDate <= cwvDate` 判，并标记 `basis=plan`；
- 计划摘要返回 `basis: actual | mixed | plan`，界面 footnote 明确当前 basis。
- `late` 的 tooltip 写明 `done 2026-10-02 vs CWV 2026-09-30（晚 2 天）`；无实际日期时写“按计划口径估算”。

**验收**

- 同一节点填/不填 `doneDate` 分别走 actual / plan 两条分支，不混算。
- `basis=mixed` 时 footnote 明确“部分节点按计划口径”。
- 计划生成器保存后刷新仍保留 `doneDate`；旧计划不报错。
- 新增 `tests/test_mm_plan_actual.py` 至少 6 条；不改变现有 8 条 insights 断言。

---

### P2-1 趋势与说明的可信度（0.5 天）

- 趋势 tooltip 补 `first_date → last_date` 与样本点数量；已有时保留。
- 少于 2 个点时显示“样本不足”，不显示方向；当前逻辑已覆盖，补一条前端可见性测试。
- 趋势颜色继续按用户决定保留，不在本轮改动。

---

### P2-2 移动端与细节（0.5 天）

- 计划区脚注在 390 下改为可折叠两行，默认显示第一行，点击展开方法说明；减少首屏下方长文。
- 健康图例从 11px 调到 12px，仍放在“项目健康”右侧；390 下允许换行到标题下一行，不挤压刻度。
- 计划行“下一节点”长名称已加 tooltip，本轮只复核 390 截断不出现半字。

## 四、统一验收口径

1. `pytest tests -q` 全绿，基线 195 → 201 passed；新增计划关联 6 条。
2. `/api/project/insights` 返回 `plans`、`trends`、`coverage`；`linked_count + unlinked_project_count + no_plan_count = project_count`；`unlinked_plan_count` 单独统计计划侧未匹配。
3. 当前数据：KPI 显示 `83%`、`3/7 项目`、`29/35 节点`、`5 逾期`；页脚区分无计划与未关联（Pasha Row 为 `unlinked_project`）。
4. 1440×900：首屏看到计划摘要；点击 KPI 到计划区；计划区标题与 meta 完整可见，第一行露出顶部；无横向溢出。
5. 390×844：计划行 ≤153px；KPI 摘要单行完整；脚注保持静态说明（折叠顺延 10.10.1）；无 pageerror。
6. 计划行 `项目助手` / `计划生成器` 链接落到正确 project key / 计划列表。
7. 版本：`/health` 200，`version.py=10.10.0`，CHANGELOG / README / ROADMAP 同号。
8. Git：一个版本提交，提交信息带 `v10.10.0`；工作区干净；远程推送与本地提交分开确认。

## 五、排期

| 时间 | 内容 | 产出 |
|---|---|---|
| 11-13 | P0-1 计划 `projectKey` + coverage API + 匹配优先级 | 数据字段、服务、测试 |
| 11-14 上午 | P0-1 界面口径 + 页脚拆分 | KPI `3/7`、无计划/未关联 |
| 11-14 下午 | P0-2 首屏跳转 + 计划区可见性 | 锚点、交互、截图 |
| 11-15 | P1-1 计划行钻取 + P2-1 趋势说明 | 链接、tooltip、测试 |
| 11-16 | P1-2 实际完成日（可裁剪） | `doneDate`、basis、测试 |
| 11-17 | P2-2 移动端细节 + 全量测试 + 截图 | 390/1440 验收 |
| 11-18 | P0-3 版本、CHANGELOG、README、提交 | `v10.10.0` |

预留 0.5 天缓冲。P1-2 若被裁剪，10.10 只发 P0 + P1-1，实际完成日顺延到 10.10.1；不把半成品口径混进 KPI。

## 六、风险

- **显式 Key 与旧计划并存**：已有 3 份计划没有 `meta.projectKey`，必须继续走名称匹配，不能因新字段缺失全部判 unlinked；先兼容旧数据，再逐步补 Key。
- **覆盖分母被误读**：`3/7` 的分母是“当前快照可见项目”，不是“有计划的项目”。任何文案都要写“项目”而不是“计划”。
- **一一关联仍可能错**：显式 Key 失效时不能静默回退模糊匹配，否则会把错误藏起来；返回 `invalid` 让用户修。
- **实际完成日污染历史**：没有真实 `doneDate` 的旧节点不能按报告日或当前日期补，只能标记 `basis=plan`；否则会制造假按期。
- **KPI 宽度**：`3/7 项目 · 29/35 节点 · 5 逾期` 在 1024 下接近 KPI 内容宽度上限；优先缩字号/换行，不缩到 10px 以下。
- **首屏挤压**：不为“看到第一行计划”压缩健康刻度梯到不可读；本轮用 KPI 摘要 + 点击跳转，不做大幅重排。
- **静态资源缓存**：改 CSS/JS 后必须重启 Flask，并核对 HTTP Content-Length 与磁盘一致，避免 `ERR_CONTENT_LENGTH_MISMATCH`。

## 七、明确不做

- 不改趋势颜色（用户已明确暂缓）。
- 不重做值班台布局，不把计划明细整体搬到首屏；首屏只做摘要与跳转。
- 不自动为无计划项目生成计划，不用假计划填满 7/7。
- 不改健康阈值（<60 / 60–79 / ≥80），不改红白绿语义。
- 不做计划节点手工完成/撤销，不在值班台编辑计划。
- 不改 10.9 报告口径、邮件主题、行动台账状态规则。
- 不做全站浅色主题。

## 八、待确认（不阻塞开工）

1. 计划关联是否坚持“一份计划最多一个主项目”？推荐是；Pasha Row 如需参考 Pasha 计划，另做“参考计划”字段，不共用主关联。
2. 实际完成日是否值得进 10.10？推荐先做可选字段，但不强制填写；没有数据时明确 `basis=plan`。
3. 首屏 KPI 是否直接显示 `3/7 项目`？推荐是；这是本轮最重要的口径修正。
4. 发布日是否按 11-18？若 P1-2 裁剪，发布日期不变，范围缩到 P0 + P1-1。

## 九、实施结果

实施日期：2026-11-12；`version.py` 已升 `10.10.0`。

| 项 | 状态 | 落地位置 |
|---|---|---|
| P0-1 计划关联与覆盖 | 已完成 | `services/mm_insights.py`（`_plan_project_key / _match_plans / build_plan_coverage / build_plan_dashboard`）、`routes/project_assistant.py`；实测 `3 linked / 1 unlinked_project / 3 no_plan / 0 unlinked_plan` |
| P0-2 首屏摘要可跳转 | 已完成 | `mm_dashboard.js`（`coverageNote / jumpToPlans`）、`multi_monitor.html`、`mm.css`；1440 计划区 top 855，标题 861–881，第一行 887 起可见；390 点击后标题 top 92 |
| P0-3 版本收口 | 已完成 | `version.py 10.10.0`、`CHANGELOG.md`、`README.md`、本文件；201 passed，`/health` 200 |
| P1-1 计划行钻取 | 已完成 | `planRow` 头部 `项目助手 / 计划生成器` 全称；1440 行高 63（+7），390 行高 153；6 个链接 href 正确 |
| P1-2 实际完成日 | 本版未做（deferred） | 仍无 `doneDate`；留 10.10.1，不把半成品口径混进 KPI |
| P2-1 趋势说明 | 已完成（复核） | 既有 `points / first / last / health / unresolved / outlook` 已满足，未重复改 |
| P2-2 移动端细节 | 部分完成 | 健康图例 12px、KPI note 换行、390 计划行 153/计划区 550 已做；脚注折叠未做，留 10.10.1 |
| 测试基线 | 201 passed | 原 195 + `tests/test_mm_plan_links.py` 6 条；原 8 条 insights 断言未破 |
