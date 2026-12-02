# Potential-tools 10.0 路线图

> **版本**：10.0.0-dev
> **规划日期**：2026-11-05
> **起点版本**：9.0.0（`app.py` `APP_VERSION`）
> **主题**：**可信交付（Trust）** —— 9.0 解决"能不能做"，10.0 解决"做出来的东西能不能信"

---

## 一、现状盘点（10.0 的起点）

先承认一件事：9.0 路线图的六个 Phase **全部没有勾选**，但代码里大部分已经实现。问题不在"功能不够"，而在"没人能证明它是对的"。

| 维度 | 现状 | 依据 |
|---|---|---|
| 版本与文档 | `APP_VERSION = 9.0.0`；9.1 用户后台、9.2 活动追踪已落地；`CHANGELOG.md` 最后一条停在 **v7.0.0（2026-08-25）**；`ROADMAP_9.0.md` 零勾选 | 代码 / 文档比对 |
| 代码规模 | 跟踪文件 360 个；services 24 个模块；routes 22 个蓝图；templates 51 个页面 | `git ls-files` / 目录统计 |
| 巨石文件 | `services/project_assistant.py` 2765 行、`routes/analysis.py` 2361 行、`static/js/project_assistant.js` 1848 行、`routes/ai.py` 1582 行、`routes/knowledge_base.py` 1452 行、`report_builders.py` 1431 行、`templates/project_assistant.html` 3361 行 | 逐文件行数 |
| 调度可靠性 | `data_refresh`：71 次跑 / 63 成功 / **8 失败（11.3%）**；`daily_report`：53 / 50 / 3；`weekly_report`：16 / 13 / 3（当前停用）。**无重试、无失败告警、无补偿** | `data/scheduler/tasks.json` + `services/scheduler.py` |
| 知识库 | user_1 共 28 篇文档；7 篇「项目状态」在本次修复前**全是空表内容**（FAIL/PASS 恒 0、Blocker 恒 0、严重度空），但写入一直返回成功 | `_kb_sync_check.txt` / `_kb_docs.txt` |
| 数据留存 | 快照只保留最新一份 `data/project_cache/*.json`，**无历史版本**，无法回答"上周是什么状态" | 目录清单 |
| 测试与 CI | **无测试目录、无 pytest**，验证靠仓库根目录的手工 `_*.py` 脚本（已移出版本跟踪）；`.github/workflows` 只有 `deploy-railway.yml`（部署，无 test/lint 门禁） | 目录扫描 |
| 已知基础设施 | `/health`、`async_tasks.py`、`ttl_cache.py`、`performance_middleware.py`、`system_metrics.py` 已存在（9.0 Phase 5 基本完成） | 代码检索 |
| 安全 | 曾为 Public 仓库（`github.com/wangys38-cyber/Potential-tools`），历史中可翻到团队花名册、Harmony HLD、Andes 分工表、含内部邮箱的 `tasks.json`；**2026-11-05 已转为 Private**，匿名访问 404，仅 owner 可读 | API 复核 + 匿名访问验证 |

**一句话结论**：这个系统已经"能跑"，但没有"能信"的机制。一次字段读错、一次网络抖动，都会静默产出错误内容，而所有人看到的是"成功"。

---

## 二、10.0 主题与取舍

**主题：可信交付** —— 任何自动产出的东西（日报、周报、知识库文档、告警、Agent 结论）必须同时满足四条：

1. **可校验**：产物有结构契约，缺字段/空数据直接失败，而不是算出 0；
2. **可自愈**：失败会重试、会告警、下次会补偿，不需要人盯着；
3. **可追溯**：每个数字能回到来源快照与时间，每个结论能回到证据片段；
4. **可回归**：改一行代码，5 分钟内能知道有没有碰坏别的链路。

取舍原则：**10.0 不新增业务功能**。9.0 欠的功能债要么并入上面四条主线，要么明确顺延到 11.0，不在这版里夹带。

---

## 三、四条主线

### P1 数据契约与产物校验

**目标**：消灭"成功但内容错"。

- [x] 定义项目状态快照的契约（`services/snapshot_contract.py`：结构检查 + 勾稽检查 + 三个断言入口），必填字段 `project_key / generated_at / stats{total,unresolved,bc_unresolved,modules,fail,pass} / modules[].{module,fail,top_list} / unresolved_bc[].{id,title,sev,status}` —— 2026-11-05 落地，规则已用 7 个真实快照验证零误杀
- [x] 快照生成后立即校验：字段缺失、类型不符、`fail + pass != modules 数量`、`stats.fail` 与 FAIL 标记数不符、`bc_unresolved > 0` 但清单为空，一律抛 `ContractError` 并拒绝落盘 —— 挂在 `_save_snapshot` 唯一落盘入口。**修订**：`total == 0` 不再一律抛错，新建项目本就可能是空数据；改为要求"空数据必须整体自洽"（total/unresolved/modules/fail/pass 全 0 且 modules 为空）
- [x] 所有格式化产物（KB 文档、日报、周报）生成后跑断言：必需小节存在、表格表头后必须有分隔行、关键计数与快照一致、无 `None` 单元格 —— KB 文档断言 + 日报/周报六段断言均已接入
- [x] 知识库写入改为**写后回读校验**：`add_document` → 按 `doc_id` 回读 → 断言 9 个关键标记与快照一致；不一致则回滚到覆盖前内容并 ERROR 告警 —— 实测写入后 12 chunks、标记全中；坏快照/坏文档均被拒且原文档未被破坏
- [x] 日报/周报结构校验：六段式齐全、顺序正确、表格不断行、页脚含数据时间 —— `generate_daily_report`/`generate_weekly_report` 返回前断言，真实日报与周报均已通过

**验收**：构造 3 类坏快照（缺 `stats` 键 / `modules` 为空 / `unresolved_bc` 为空但 `bc_unresolved > 0`），必须全部被拦截且不写入知识库；正常快照写入回读一致率 100%。

**验收结果（2026-11-05 S1 完成）**：`tests/test_snapshot_contract.py` 22 条用例全部通过（含上述 3 类坏快照、FAIL 标记翻转、文档被写成 0、回读截断、日报缺段/乱序、周报真实生成）；真实链路 EKSANTOS 写入后回读 12 chunks、9 个标记全中、无 `None` 单元格；坏快照与坏文档均返回 False 且知识库 chunk 数不变，证明失败路径不会破坏既有数据。

---

### P2 无人值守可靠性

**目标**：把 11% 的失败率降下来，且失败要有人知道。

- [x] 任务重试：指数退避，最多 2 次；区分可重试（网络/限流/超时）与不可重试（配置/鉴权）
  - 落地：`services/scheduler_reliability.py` 的 `classify_failure()` 先匹配 fatal（未配置/401/403/认证失败/404/契约校验失败/路径不存在），再匹配 retryable（timeout/connection/network/429/5xx/ssl），都不命中默认 retryable；`retry_delay()` 5s→10s，上限 60s；`_execute_task_once` 拆为执行体，外层 `_execute_task` 最多 3 次尝试，结果写 `attempts`、`retry_history`，日志每次运行只落 1 条。
- [x] 幂等键：同一天同一任务类型不重复发送（日报、周报、飞书通知）
  - 落地：`data/scheduler/idempotency.json`，键 `daily_key(task_type, project_key, channel, day)`，`IDEMPOTENCY_TTL_HOURS=20`、`IDEMPOTENCY_KEEP_DAYS=7`；日报/周报的邮件与飞书各自独立通道键，重复时写 `email_deduped` / `feishu_deduped` 并跳过。
- [x] 失败即告警：飞书/邮件推送错误摘要 + 最近一次成功时间 + 连续失败次数
  - 落地：`_alert_failure()` 在**重试全部用尽后**只发一次；正文含任务名/类型/项目/连续失败次数/最近成功时间/本次尝试次数/失败分类/错误摘要（600 字内）；飞书必发，邮件仅在配置了 `email_recipients` 时发；发送结果写 `alert_channels`、`alerted_at`。
- [x] 任务健康看板（扩展 `templates/scheduler.html`）：成功率、连续失败、最近产物时间、数据新鲜度（快照 age）
  - 落地：新增 `GET /api/scheduler/health`（`scheduler.get_task_health()` + `reliability.health_summary()`），页面顶部新增"任务健康看板"卡片，逐任务展示成功率（含成功/执行次数）、连续失败、最近成功产物时间、下次执行（逾期高亮）、快照年龄（超 26h 标黄）。
- [x] 数据新鲜度门禁：日报/周报生成前校验快照年龄，超阈值则先拉一次或降级并在正文标注"数据时间"
  - 落地：`_ensure_fresh_snapshot()` 三态 `fresh / refreshed / degraded`；`SNAPSHOT_MAX_AGE_HOURS=26`；刷新失败但有旧快照时降级复用，并在任务消息前缀标注；正文 `Data Source Traceability` 与页脚统一取快照 `generated_at`。
- [x] 发布/重启后的补发继续使用现有 `CATCHUP_GRACE_SECONDS` 宽限窗口，不引入"一开机全量补发"
  - 落地：该常量为 180 秒未改动，`_scheduler_loop` 仍是"先推进 next_run、再判断 overdue 是否超出宽限"；回归中固定断言 `CATCHUP_GRACE_SECONDS == 180` 且源码保留该判断。

**验收**：人为断开 Jira 网络跑一次 `data_refresh`，必须自动重试 2 次并推送告警；恢复后任务自愈；日报正文的数据时间与快照 `generated_at` 严格一致。

**验收结果（2026-11-05 S2 完成）**：
- 真实链路演练（`_s2_drill.py`，只替换 `build_project_snapshot` 与消息通道，其余走 `_execute_task` / `_execute_task_once` 真实分支）：断网 2 次后恢复 → `status=success`、`attempts=3`、`retry_history` 记录 2 次 `retryable` 失败、日志仅 1 条、连续失败清零；持续断网 → `status=failed`、`attempts=3`、`alert_channels=['feishu:ok','email:ok']`，告警正文同时含错误摘要、最近成功时间与"连续失败: 3 次"。
- 回归集：`tests/test_scheduler_reliability.py` 23/23 通过（分类 6、重试/告警 4、幂等 4、新鲜度 4、健康度 2、宽限窗口 2、报告数据时间 1），`tests/test_snapshot_contract.py` 22/22 通过；三个改动文件 `py_compile` 全部 EXIT=0。
- 页面实测：服务重启后 `GET /api/scheduler/health` 返回 5 个任务（4 启用、0 异常），页面"任务健康看板"正常渲染成功率/连续失败/最近产物/新鲜度。
- 已知偏差：断网演练用异常注入而非真的拔网线（公司 Jira 无法在不影响他人的前提下物理断网），因此网络层仍由 `requests` 真实抛出；上线后建议再做一次真实网络中断观察。

---

### P3 证据链与可追溯

**目标**：让"知识库问答 / Agent 结论"能被人复核。

- [x] 知识库问答强制引用：回答附命中的文档标题 + 数据时间，无足够依据时明确拒答而不是编
  - 落地：`services/kb_citation.py`（`build_citations` / `format_citation_block` / `is_insufficient`），`knowledge_base.ask` 与 `ask_stream` 在生成后统一追加"**引用来源**"块并返回结构化 `citations`（`title / category / data_time / doc_id / snippet`）；数据时间优先取 chunk metadata（`synced_at` 等），其次解析正文"数据更新时间："。实测：项目类问题返回 3 条引用且带 `2026-11-05 18:23`，越界问题（2027 上海地铁票价）判 `insufficient=True` 且不挂引用。旁修：`is_insufficient` 原先只认 4 个固定短语，模型用自己的话拒答（"无法提供"）会被误判成"有依据"，已扩到 11 个标记并加回归。
- [x] Agent 工具调用留痕：工具名、入参摘要、出参摘要、耗时、成败，写入执行记录并在会话内可回看
  - 落地：`services/agent_trace.py`（`build_trace` / `trace_json` / `parse_trace` / `trace_line`，入参 160 字、出参 220 字截断，`token/secret/password` 类值脱敏），`agent_execution_steps.trace` 新列随迁移建好；`routes/ai.py` 每个步骤（成功/失败/未确认跳过）都写一条 trace，导出 Markdown 时用 `trace_line` 拼"调用留痕"行。实测：落库后 `get_steps` 回读为 dict，`trace_line` 输出 `工具 query_cr · OK · 123ms · 入参: project_key=EKSANTOS · 出参: total=10134; unresolved=418`。旁修：`db.agent_v2.update_step` 只对 `tool_output` 做 JSON 编码，传 dict 形式的 trace 会抛 `sqlite3.ProgrammingError`，已对 `trace` 一并编码。
- [x] 快照历史归档：每日一份归档到 `data/project_cache/history/<KEY>/<YYYY-MM-DD>.json`，保留 30 天，支持"与上周对比"
  - 落地：`services/snapshot_history.py`（`archive_snapshot` 挂在 `_save_snapshot` 唯一落盘入口旁路，同日只留更新的一份；`prune` 按 `RETENTION_DAYS=30` 删旧；`list_history` / `load_day` / `load_latest_before` / `compare_with_last_week`）；三个 API：`GET /api/project/history`（`project_key`）、`/history/day`（`project_key`+`day`）、`/history/compare`。实测：7 个项目各归档 1 天，`load_day('EKSANTOS','2026-11-05')` 还原出 `score 42 / blocker 16 / bc 83 / total 10134`，三接口 HTTP 200；只有 1 天历史时 `compare` 返回 `available=false` 但 `current` 指标完整。
- [x] 项目状态文档头部固定携带数据时间、判定口径、健康度算法说明（已完成，纳入回归）
- [x] 周报/日报引用上游数据时带快照时间戳
  - 落地：日报第 3 行 `Data snapshot: <generated_at> | Report generated: <today>`；周报抬头 `> 数据来源：项目状态快照 · 快照时间 ... · 报告生成于 ...`。实测两份报告抬头均取到 `2026-11-05 18:23`。

**验收**：随机抽 10 个知识库问答，每个都能点回原文片段；任取历史某天，可还原当天的指标与健康度。

**验收结果（2026-11-05 S3 完成）**：
- 引用链：真实 HTTP 抽样（`POST /knowledge-base/api/ask`），项目类问题返回 `citations` 5 条、每条带 `doc_id` 与 `data_time`，答案尾部追加引用块；越界问题返回拒答且 `insufficient=True`、无引用块。缓存命中路径同样返回完整 `citations`/`insufficient`（首次与二次调用一致，3 条，逐条带数据时间）。已知现象：模型可能同时引用新旧两份文档（"Santos的状态"与"项目状态 - Santos"），回答数值未必等于最新快照（抽样里答 8 个 Blocker、快照实为 16 个）——引用块让冲突可见，但检索排序仍偏向旧文档，属后续待优化项，不在本轮验收口径内。
- 历史还原：7 个项目归档 `2026-11-05.json`，`load_day` 还原字段与 `/api/project/history/day` 返回值一致（EKSANTOS `score 42 / unresolved 418 / bc 83 / blocker 16 / fail 26 / pass 72 / modules 98`）；`prune` 30 天保留有单测覆盖。
- 留痕：`agent_execution_steps.trace` 落库后回读为结构化 dict，`trace_line` 可复现"工具名 + 成败 + 耗时 + 入参/出参摘要"。

---

### P4 工程基线与治理

**目标**：让 10.0 之后的每次改动都敢发。

- [x] 引入 `pytest`，建立固定回归集（首批 ≥ 20 条）：快照格式化、健康度算法、日报模板结构、知识库同步、调度时间判定、下载文件名、Markdown 表格渲染
  - 落地：`pytest.ini` + `tests/test_snapshot_contract.py`（22）+ `tests/test_scheduler_reliability.py`（23）+ `tests/test_evidence_and_version.py`（45，含健康度算法、历史归档/对比、引用块、拒答判定、缓存字段完整性、留痕、报告结构、版本单一来源、模板不硬编码版本），合计 **90 条**，全绿。
- [x] CI 增加 `lint + test` 门禁，红灯不可合并；部署 workflow 依赖测试通过
  - 落地：`.github/workflows/ci.yml`（lint + pytest）、`.github/workflows/deploy-railway.yml`（`needs: test`）。**首跑待下一次推送到 GitHub 后确认**，本地尚无 Actions 运行记录。
- [x] 版本单一来源：`APP_VERSION` 注入页面/邮件/日志，禁止多处硬编码；发布时同步更新 `CHANGELOG.md` 与 `ROADMAP_10.0.md` 勾选
  - 落地：`version.py`（`APP_VERSION='10.0.0'`、`version_label()`），模板只读 `version_label`，有测试断言模板不含硬编码版本号；`CHANGELOG.md` 本轮补齐 v8/v9/v10。
- [x] 巨石文件按域拆分（只做"抽模块 + 行为不变"，不重构业务逻辑）：`services/project_assistant.py`（2765 行）拆为 snapshot / report / alert 三个子模块；`routes/analysis.py`（2361 行）按分析类型拆分
  - `services/project_assistant.py` **已完成**：拆为 `pa_snapshot`(399) / `pa_report`(~882) / `pa_alert`(~285) / `pa_common`(37) / `pa_config`(100)，主模块 3044 → ~1503 行，路由层 `pa.xxx` 调用方式不变；新旧模块对 EKSANTOS/EKANDES/EKHARMONY 的 daily+weekly 共 6 份报告逐字节一致（时间戳归一化后），pytest 全绿。
  - `routes/analysis.py` **已完成**（2361 → 54 行）：按 4 个 URL 域拆为 `analysis_test_report`(7 路由) / `analysis_excel`(18) / `analysis_cr`(8) / `analysis_edart`(4)，共享头与 11 个模块级辅助函数进 `analysis_common.py`；3 个只被单一域引用的辅助函数（含嵌套定义的 `_edart_data_dir`）随域迁出。endpoint 名保持原函数名，`create_analysis_blueprint()` 建 bp 后各域 `register(bp)` 以 `add_url_rule` 注册。拆分前后路由表 `IDENTICAL=True`（38 条 rule+endpoint+methods 逐字节一致）。
- [x] 提交前钩子：密钥与内部域名扫描（公司邮箱域名、token、私钥、webhook），命中即阻断
  - 落地：`scripts/scan_secrets.py`（8 条规则 + 占位豁免 + 目录/后缀跳过 + 暂存/全仓两模式 + git 可执行探测）与 `.githooks/pre-commit`（扫描 + 暂存 `.py` 语法检查），`git config core.hooksPath .githooks`（仓库级）。全仓 `--all` 扫描：**361 个文件通过**（首扫曾命中 `ROADMAP_10.0.md` 自身规则描述里的真实域名，已改为"公司邮箱域名"措辞，未降低规则强度）。
- [x] 内部资料治理落地：仓库已于 2026-11-05 转为 Private（`visibility=private`，匿名访问 404，协作者仅 owner、fork 数 0）；后续新增文件仍走提交前扫描

**验收**：CI 红灯时 PR 不可合并；版本号只在一处改；核心回归集跑完 < 5 分钟；巨石文件拆分后回归集全绿、行为零变化。

**验收结果（2026-11-05 S4 完成）**：
- 回归集 **90 条**全绿，本地耗时 < 5 分钟；拆分前后各跑一次，均 EXIT=0。
- 版本单一来源已验证：应用启动日志 `Blueprint 注册完成，应用版本 v10.0.0`，页面徽标读同一来源。
- 拆分行为不变：`_verify_split2.py` 把拆分前 3044 行原文作为独立模块加载（并把 `CACHE_DIR / DATA_DIR / _dev_stage_config_path / _milestone_config_path` 指到真实 `data/`，否则旧模块按自身 `__file__` 推导会读不到快照、开发阶段退化成"Active Milestone"造成假差异），3 个项目 × daily/weekly 共 6 份报告 `identical=True`。
- `routes/analysis.py` 拆分验证：6 个文件 `py_compile` EXIT=0；Flask 注册蓝图后枚举路由，拆分前后 **38 条 rule+endpoint+methods 逐字节一致**；真实 `import app` + `test_client` 抽样（`/api/edart/config` 200、`/api/edart/test` 200、`/api/test-report-analyze` 400 校验、`/api/excel-analyze` 400 校验、`/api/cr/root-cause-classify` 503 未配 AI），状态码均为预期。
- 密钥扫描：全仓 361 文件零命中；钩子已在 `5f6b51f` 首次真实触发通过（43 文件扫描 + 暂存 `.py` 语法检查）。
- CI 工作流已在 `5f6b51f` 推送后真实触发；四条门禁（compileall / 版本单一来源 / 密钥扫描 / pytest 90 条）已本地逐条复刻并全绿。版本门禁原口径会把模板注释里的历史 `v8.0/v2.1` 和文档中的"10.0 路线图"判成硬编码，已改为"版本常量只在 `version.py` 定义 + 模板非注释行不得硬编码当前版本号"，本地复刻全绿。
- 收尾补做（同日第二轮）：知识库检索按时效优先（48h 内数据进 boosted 池、>168h 降权、项目过滤前置），"EKSANTOS 未解决 Blocker"答案从 8 收敛到快照的 16，首条引用即当日快照；`analyze_issue_aging` 由缺失改为真实实现并跑通 `POST /api/project/aging-analysis`（10134 总 CR / 418 未解决 / >30d 176）；周报任务 `task_1790671263487` 恢复启用。

---

## 四、9.0 未完成项的处置

| 9.0 Phase | 内容 | 处置 | 理由 |
|---|---|---|---|
| Phase 5 架构升级 | health / 缓存 / 异步 / 监控 | **已完成**，10.0 只补 CI 与文件拆分 | 代码已具备 |
| Phase 1 Agent 2.0 | 规划、工具调用、确认、模板、管理页 | **已完成**（`agent_chat` / `agent_tools` / `workflow_engine`） | 已上线 |
| Phase 2 团队协作 | 实时协同编辑、评论、审计 | **降级**：保留现有 `collab_v2` 分享/评论，实时协同不进 10.0 | 单机部署、实际用户是个别 PM，收益低于可靠性 |
| Phase 3 第三方集成 | Jira / Git / CI / 增量同步 | **部分并入 P3**（调用留痕）；Webhook 实时推送**顺延 11.0** | 定时拉取已够用，实时推送需服务常驻外网 |
| Phase 4 智能预警 | 趋势预测、异常检测 | **顺延 11.0**，但 P3 的历史快照归档先打底 | 没有历史数据就没有预测 |
| Phase 6 体验与生态 | 全局搜索 2.0、快捷键、主题、开放 API | **顺延 11.0** | 纯体验项，不解决"能不能信" |

---

## 五、迭代排期（4 个迭代，每个 2 周）

| 迭代 | 周期 | 主线 | 出口标准（必须全部满足才进入下一迭代） |
|---|---|---|---|
| **S1** | 11/10 – 11/21 | P1 数据契约 + 产物校验 + 知识库回读 | 3 类坏快照全部被拦截；7 篇项目状态文档内容完整且回读一致 |
| **S2** | 11/24 – 12/05 | P2 重试 / 告警 / 健康看板 / 新鲜度门禁 | 断网演练自愈 + 告警到达；任务成功率 ≥ 98% |
| **S3** | 12/08 – 12/19 | P3 引用 / 留痕 / 历史快照归档 | 10 个问答可溯源；30 天历史可还原 |
| **S4** | 12/22 – 01/02 | P4 测试 / CI / 拆分 / 治理 + 发布 | CI 门禁生效；回归集 ≥ 20 条全绿；10.0.0 tag 与 CHANGELOG 对齐 |

> 排期假设：单人投入，每周可支配 8–10 小时；若中途插入线上问题，整体顺延，不压缩验收标准。

---

## 六、成功指标

| 指标 | 目标 | 当前基线 |
|---|---|---|
| 静默错误（成功但内容错） | **0**，且连续 4 周不复发 | 项目状态文档曾 7/7 全错 |
| 调度任务成功率 | ≥ 98% | `data_refresh` 88.7% |
| 知识库项目状态文档完整率 | 7/7 | 7/7（本次已修复） |
| 自动化回归覆盖 | ≥ 20 条用例，单次 < 5 分钟 | 0 条 |
| 日报：快照就绪 → 邮件送达 | ≤ 90 秒（不含拉数据） | 未测 |
| 版本信息一致性 | 页面/邮件/日志同源 | 多处硬编码 |

---

## 七、风险与前置决策

1. **【已决策 · 2026-11-05 执行】仓库已转 Private**：`github.com/wangys38-cyber/Potential-tools` 原为 Public，历史中存在团队花名册、Harmony HLD、Andes 分工表、含内部邮箱的配置文件。现已将可见性改为 `private`（复核：`private=True` / `visibility=private`、匿名访问 404、协作者仅 owner 本人、fork 数 0）。历史提交仍保留在私有仓库内，仅本人可读；若后续要求彻底清除，再单独评估 `git filter-repo` 重写历史。
2. **巨石文件拆分风险**：2765 行的 `project_assistant.py` 是日报/快照/告警的共同入口，拆分必须"只搬家不改逻辑"，且以回归集兜底；若 S4 前回归集未达标，拆分**顺延**而不硬做。
3. **Jira 侧限流与网络**：`data_refresh` 的 8 次失败大概率来自外网抖动或限流。重试是缓解不是根治，长期需评估增量拉取（只拉 `updated > last_sync`）降低数据量。
4. **单机部署的边界**：当前是本地单机 + 本地 chromadb。10.0 不解决多用户高并发；若后续要多人协作，需先做存储层迁移（SQLite/chromadb → 服务化）。
5. **AI 成本**：P3 的引用与留痕不增加模型调用次数；但 P1 的产物校验若引入 LLM 复核，会显著增加成本——**10.0 的校验一律用确定性断言，不用模型自检**。

---

## 八、明确不做（10.0 边界）

- 实时协同编辑、多人同时编辑同一文档
- 移动端重构（现有 `mobile.css` 维持）
- CR 趋势预测模型、异常检测算法
- 多租户、计费、对外开放 SaaS
- 全新业务页面（本版只允许在既有页面内补充状态与证据）
- 大规模 UI 改版（视觉规范沿用现有黑色系）

---

## 附：技术债清单（10.0 期间持续消化）

| 文件 | 行数 | 处置 |
|---|---|---|
| `services/project_assistant.py` | 2765 | S4 拆为 snapshot / report / alert |
| `templates/project_assistant.html` | 3361 | 拆出内联脚本到 `static/js/`，页面只留结构 |
| `routes/analysis.py` | 2361 | 按分析类型（Excel / CR / 日志）拆蓝图 |
| `static/js/project_assistant.js` | 1848 | 与健康度算法共享一份口径定义，避免前后端各算一遍 |
| `routes/ai.py` | 1582 | 评估拆分，非必须 |
| `routes/knowledge_base.py` | 1452 | 与 `services/ai/knowledge_base.py` 合并职责边界 |

> **一致性提醒**：健康度算法目前在 `static/js/project_assistant.js` 与 `services/project_status_sync.py` 各实现一次，两边必须由同一份口径文档约束，并纳入回归集对比（同一快照 → 前端分数 == 后端分数）。
