# Potential-tools 13.0 迭代方案 — 从看数据到做决定

计划发布：2027-03-05
实施状态：**P0/P1 全部完成**（P0-1 / P0-2 / P0-3 / P1-1 / P1-2 / P1-3 / P1-4 已完成，待发版 13.0.0，详见第八节）
基线：v12.0.0（349 tests / 0 failed / 1 skipped；51 个服务模块 / 31 个路由模块 / 48 个测试文件）
数据基线：知识库 20015 chunks（1024 维）、eDart 单轮日报约 2 次 429、常驻内存峰值 3.8GB → 空闲释放后 447MB

## 一、为什么现在做 V13

12.0 把"出事说得清、找得到人、退得回"补齐了：Git 基线、任务归属、可观测性、AI 降级、数据质量门。但过去两周的真实使用暴露了另一类问题：**系统能算，但不给判断；能查，但不会喊**。

1. **报告仍是数据汇编，不是判断。** 日报有 7 节、8 页，读者要自己在里程碑表、BC 清单、行动项之间做推断"这周到底要不要升级"。12-13 加的 SPM Checklist 那节就是典型：30 条里 25 条没动、Closed 全集中在 Concept/PEL/SW POR 三个阶段，数字都在，但没人替你说"这意味着 SQR2 之后大概率要压测延期"。
2. **异常仍要人盯。** 12-12、12-13、12-14 三天日报没发，系统一句话都没有，是用户自己发现"怎么没收到"；跳过只在控制台 print 一行。12.0 做的是"出事了能查"，不是"出事了会喊"。
3. **工程债开始收利息。** 53 处 `except: pass`（`ebl_scraper` 9 处、`ai` 5 处、`scheduler` 4 处）；一次日报生成触发 2 次 eDart 429；两个模型常驻 2.3GB，但检索质量从未量化——想换小模型，没有任何依据说"换了会不会变差"。

一句话：12.0 让系统**说得清**，13.0 要让它**先开口**。

## 二、主题与取舍

**主题：Decision-ready。**

四条约束：

1. **报告要能支撑一个决定**：前 3 节读完，能回答"这周升不升级、要不要加人、哪一条先动"。
2. **该发生而没发生的事要主动说**：日报没按计划生成、快照过期、BC 突增，都主动通知，不依赖人回忆。
3. **每个改动都要有基线**：性能与检索质量的调整必须先量化，不凭感觉换模型。
4. **每个静默失败都要留痕，或明确标注允许静默**：没有"反正 catch 住了"。

**取舍**：本版做判断层、组合视图、主动预警、异常治理、请求收敛、检索评测、AI 成本；不做 UI 改版、多租户、PWA、截图识别。

## 三、范围与优先级

### P0-1 日报判断层（3 天）

**现状**：`_render_daily` 输出「1 摘要 / 2 关键问题 / 3 行动项 / 4 里程碑 / 5 进展 / 6 质量 / 7 附录」；第 1 节是一行硬指标（CR 总数、未解决、健康分），没有结论，没有建议。

**改动**：

- 新增 `services/report_judgement.py`：
  - `assess(project_key, snap)` 产出结构化判断：`verdict`（Green / Yellow / Red）、`top_risks`（≤3，带影响链）、`next_actions`（≤5，带 owner / due）、`confidence`（样本量、快照新鲜度）。
  - **规则先行**：BC 24h 净增、Gate 逾期天数、模块 FAIL 数、覆盖率环比、Check List 停滞（同一阶段 ≤1 条关闭且已过计划日）。LLM 只用于把规则结论写成一句话，不做判断本身。
- 日报第 1 节改为「结论 / 三个风险 / 三个动作」，原硬指标移到第 1 节末的紧凑表格；第 2、3 节保留明细，作为证据。
- 每条风险必须带证据行（CR key、Gate 名、模块名），点得进原始表。
- 周报增加「本周判断 vs 上周判断」对比，避免连续几周都是 Yellow 却没人注意。

**验收**：

- 用 12-11、12-13 两份历史快照回放，与人工标注的 10 个结论比对，≥8 条一致；
- 第 1 节（结论 + 3 风险 + 3 动作）≤400 字；
- 随机抽 3 条风险，都能在正文找到对应证据行；
- 快照 stale 时 `confidence` 降级并在结论里注明。

**风险**：判断层写成"AI 空话" → 规则先行、结论必须挂证据、用历史快照回放验收。

---

### P0-2 组合视图与组合周报（3 天）

**现状**：Arceau Lite、Santos 各发各的日报，两个项目之间没有横向比较；用户管多品牌，实际要回答的是"这周资源该往哪压"。

**改动**：

- 新增 `GET /api/portfolio/overview?projects=EKARCEAULT,EKSANTOS`：健康分、未解决 BC、下一个 Gate 及剩余天数、快照新鲜度、Check List 完成率，按红黄绿排序。
- `/dashboard` 增加「项目组合」卡片：一行一个项目，红色排最上；点进去跳单项目页。
- 周报支持 `portfolio` 模式，产出「组合周报」：每个项目 5 行（判断 / 关键风险 / 动作 / 资源冲突），末尾一页跨项目提示（同一 ODM、同一测试窗口、同一人负责多条逾期项）。
- 数据只读快照，不实时拉 eDart。

**验收**：

- 组合视图数字与两份单项目日报逐项一致（抽 5 个指标核对）；
- stale 项目标灰、不参与排序，并注明"快照 X 小时前"；
- 组合周报 1 分钟内读完，跨项目提示至少能识别"同一负责人逾期 ≥3 条"。

**风险**：首页变慢 → 只读快照 + 60 秒缓存；stale 项目不参与排名避免误导。

---

### P0-3 主动预警（2 天）

**现状**：只在任务**最终失败**时告警。日报漏跑、快照过期、BC 突增、连续投递失败都没有通知。12-12 到 12-14 的漏发就是这么静默掉的。

**改动**：

- 新增 `services/alerts_rules.py`：规则表 + 静默窗口（同规则 6 小时内只发一次）。
  - `report_missed`：计划时间 + 2 小时仍无当天 success 记录 → "今日日报未生成，可到任务页手动补发"（**只提醒，不自动补发**）；
  - `snapshot_stale`：快照 age > 30h；
  - `bc_spike`：未解决 BC 24h 净增 ≥3；
  - `gate_overdue`：某 Gate 逾期 > 1 天且有关联未关闭行动项；
  - `delivery_flapping`：同一任务连续 2 次投递失败。
- 告警走飞书（复用任务 webhook），正文含"去哪点"（任务页 / 项目页链接）。
- 告警自身失败写 `logs/alerts.jsonl`，不静默；`/api/system/alerts` 可查近 7 天。
- 设置页给每条规则一个开关，默认全开（`report_missed` 默认开）。

**验收**：

- 手工构造 5 类条件各 1 次，均收到且 6 小时内不重复；
- 关闭某条规则后，同类条件不再触发；
- `alerts.jsonl` 条数与实际发送一致（含失败）。

**风险**：告警扰民 → 静默窗口 + 只发"需要动作"的事 + 每条可单独关。

---

### P1-1 静默异常治理（3 天）

**现状**：53 处 `except Exception: pass/continue`，集中在 `ebl_scraper.py`（9）、`ai.py`（5）、`scheduler.py`（4）、`pa_snapshot.py`（3）。

**改动**：

- 分两级：`critical`（数据生成、投递、EBL 抓取路径）必须 `logger.warning` 带上下文；`best-effort`（收尾、清理）允许静默但写 `logger.debug`。
- 新增 `services/safe.py::swallow(fn, *, tag, level="warning")` 统一包装，替代裸写。
- 先改 4 个高风险文件，其余按"改到即改"逐步收敛。
- 加守护测试：扫描 `services/`、`routes/`，新增裸 `except: pass` 直接失败；存量 53 处进白名单，**只减不增**。

**验收**：

- 白名单条目从 53 降到 ≤10；
- 日报生成、邮件/飞书投递、EBL 抓取三条路径无静默分支；
- 全量测试仍全绿；故意制造 EBL 抓取异常，日志能看到原因而不是"什么都没发生"。

**风险**：加日志引入行为变化 → 按文件小步提交，每步跑全量；只加日志不动控制流。

---

### P1-2 eDart 请求层收敛（3 天）

**现状**：一轮日报生成会打多次 JQL（快照、CR 明细、SPM 统计、Check List），12-13 实测触发 2 次 429 重试；每次重试都在关键路径上。

**改动**：

- 新增 `services/edart_cache.py`：按归一化 JQL + fields 做内存缓存，TTL 60–300 秒；命中/未命中计数打到日志。
- 同一轮报告生成内复用 search 结果（快照 → 明细 → 统计共用一个 client 上下文）。
- 写操作后主动失效相关 key（建单完成后清该项目 CR 列表缓存）。
- 429 退避基数 1s → 3s，限流次数累计到 `/health` 的 `edart_throttle_total`。

**验收**：

- 同一轮日报的 JQL 实际请求次数下降 ≥40%；
- 429 重试 ≤1 次（正常网络下 0 次）；
- 缓存命中与未命中的日报内容完全一致（diff 为空）。

**风险**：缓存导致数据陈旧 → TTL 上限 300 秒；写操作强制失效；日报开头仍展示快照时间。

---

### P1-3 知识库检索评测集（3 天）

**现状**：20015 chunks、1024 维；检索靠向量 + BM25 + RRF + 标题加权，效果好不好没有任何量化。想换 `bge-base`（省 850MB）或 ONNX 量化，无法判断代价。

**改动**：

- 新增 `tests/fixtures/kb_eval.jsonl`：50 条真实问题 + 期望文档标题，覆盖 5 个主题（NFC、EBL、排期/里程碑、CP1/CP0 签收、认证/合规）。
- 新增 `scripts/kb_eval.py`：输出 recall@5、MRR、引用准确率，支持 `--compare` 两个模型配置。
- 基线写入 `docs/kb_eval_baseline.md`，作为任何模型变更的准入依据（recall@5 下降 >3 个百分点即拒绝）。

**验收**：

- 评测 5 分钟内跑完，不依赖 LLM；
- 当前基线 recall@5 / MRR 落盘；
- 用同一批问题对比 `bge-large` 与 `bge-base`，给出可引用的数字，而不是"感觉差不多"。

**落地结果（2026-12-14）**：

- 50 条样本 + `scripts/kb_eval.py`（`--limit/--topic/--json/--compare/--no-rerank/--rerank`），全量 **29.9 秒**、不调 LLM。
- 基线：**recall@5 = 0.820、MRR = 0.567、top1 = 0.420**（`docs/kb_eval_baseline.json` / `docs/kb_eval_baseline.md`）；分主题 NFC 0.70 / EBL 0.90 / 排期 0.80 / 签收 0.80 / 合规 0.90。
- 评测第一次跑就抓到两个真 bug：排期与指标语义触发把全库命中 chunk 全量塞进 boosted（95 条 / 1963 条），把普通名额压成 0，精排被旁路。修复后 recall@5 **0.560 → 0.820**，单次全量耗时 **46.0s → 29.9s**；加 8 条守护测试（`tests/test_kb_boost_guard.py`）。
- rerank 实测为负收益：单条 165ms → 4084ms、MRR 0.570 → 0.362、top1 0.300 → 0.100，因此回归口径定为 `--no-rerank`，生产是否保留 reranker 另行 A/B。
- 仍未命中 9 条，已在基线文档逐条定性（metric boost 名额、项目快照 2.2 抢答、schedule 触发词表、3 条疑似库内无答案）。

**第二轮（13.0.1，2026-12-14 晚）**：把上面 5 条"检索缺陷"全部修掉，召回 **0.820 → 0.920**，未命中从 9 条收敛到 4 条（3 条疑似库内无答案 + 1 条问题过泛）。

- 指标触发不再把命中文档分数**覆盖**成 1.5/1.9（量纲高于真实 RRF 分），已有名次的 chunk 只 +0.15，仅关键词命中的给 0.5 基础分。
- 指标白名单补 `pwr/power/battery/电池/电源`（`Power_Management_HLD` 原来命不中），同一文档按「问题英文词命中数 → 正文长度」挑 best chunk，HLD/FR/SPEC 给 1.20 保底分。
- 问题含「模拟/仿真/simulation」时允许 `Schedule Simulation` 入池并给 2.1 分；`_cap_boosted` 排序新增 `sim` 优先级。
- 落选者降级分 1.98 → 1.90（1.98 高于绝大多数 RRF 分，属"假降级"）。
- `tech_intent` 补「依赖关系 / 跨模块 / 冲突报告 / 评审结论 / 评审记录 / 规格书 / 需求文档」。

**风险**：样本偏差 → 50 条覆盖 5 主题，每月补 10 条；期望文档由人工确认，不用模型自评。

---

### P1-4 AI 用量与成本（2 天）

**现状**：`data/ai_usage.jsonl` 有记录，但没有按项目、按用途聚合，也没有预算概念。

**改动**：

- 调用点补 `project_key` / `feature` 标签（日报解读、问答、翻译、图片分析）。
- `GET /api/ai/usage?days=30`：按项目 / 用途 / 供应商汇总 token 与延迟。
- 月度阈值（可配置）超限时走 P0-3 的告警通道，只提醒不阻断。

**验收**：

- 一次日报生成、一次知识库问答的 token 能分别归因；
- 超阈值告警能收到；关闭开关后不发。

**落地结果（2026-12-14）**：

- 归因标签走 `contextvars`（`ai_utils.usage_tag()`），重试/降级/流式都能带上同一组标签；`call_ai` / `call_ai_stream` 增加 `project_key` / `feature` 参数（流式尤其要在生成器内 set，否则路由返回时标签已复位）。
- 已打标入口：问答 `chat`、翻译 `translate`、识图 `vision`（直连供应商，补记 `_record_usage`）、表格分析 `excel_analysis`、CR 分析 `cr_analysis`、测试报告 `test_report`、知识图谱 `knowledge_graph`、工具集 `tools`、连接测试 `settings_test`。
- **口径修正**：日报本身是规则生成的，不调 LLM，"日报解读的 token"这一项在当前架构下不存在；归因按上面的真实入口统计，未标注的调用计入 `未标注` 计数（`summary.unlabeled_calls`），不假装全覆盖。
- `GET /api/ai/usage?days=N`（保留旧路径 `/api/ai-usage`）：按供应商 / 项目 / 用途三维汇总，附 `budget`；`GET|POST /api/ai/usage/budget` 读写月度阈值（0 = 不限制）。
- 新增预警规则 `ai_budget`（medium）：本月 token 或调用数达阈值时走 P0-3 通道，指纹 `ai_budget:<月份>:<维度>` 做 6 小时静默；只提醒不阻断。
- 设置页「近 7 天 AI 用量」下增加按用途分布与阈值输入；8 条测试（`tests/test_ai_usage_attribution.py`）。
- 实测：`feature='translate'` 与 `project_key='EKARCEAULT', feature='chat'` 均已落盘（当次上游 429，`ok=false` 同样记录，便于统计失败率）。

---

### P2 顺延项（不进 13.0）

- PWA 离线缓存与系统推送；
- 计划截图识别写入 `doneDate`；
- 日报/周报英文版（跨团队分享用）；
- SSO / 多租户 / 细粒度角色。

## 四、统一验收口径

1. `pytest tests -q` 全绿，基线 349 → ≥380；新增 `test_report_judgement`、`test_portfolio`、`test_alerts_rules`、`test_silent_except_guard`、`test_edart_cache`、`test_kb_eval`。
2. 判断层回放 10 个历史样本，≥8 条与人工结论一致。
3. 5 类预警各触发 1 次，6 小时内不重复；关开关后不发。
4. 静默异常白名单 53 → ≤10，且有守护测试防反弹。
5. 单轮日报 JQL 次数下降 ≥40%，429 重试 ≤1。
6. 检索评测基线落盘，模型变更附前后对比。
7. 升级 / 回滚各演练 1 次，≤90 秒恢复，`/health` 200。
8. 版本 `13.0.0`，CHANGELOG / README / ROADMAP 同号。

## 五、排期

| 时间 | 内容 | 产出 |
|---|---|---|
| 01-19 ~ 01-23 | P0-1 日报判断层 | 结论 / 3 风险 / 3 动作 |
| 01-26 ~ 01-30 | P0-2 组合视图与组合周报 | 跨项目一页看清 |
| 02-02 ~ 02-04 | P0-3 主动预警 | 漏跑、过期、突增会主动喊 |
| 02-05 ~ 02-14 | 春节，不排功能开发（只修线上问题） | — |
| 02-15 ~ 02-19 | P1-1 静默异常治理 | 白名单 ≤10 |
| 02-22 ~ 02-25 | P1-2 eDart 请求收敛 | JQL -40% |
| 02-26 ~ 03-02 | P1-3 知识库检索评测 | 可引用的基线 |
| 03-03 ~ 03-04 | P1-4 AI 成本 + 全量回归 | 发版 `13.0.0` |

P0 三项是硬承诺；P1 若延期，先发 P0 + 静默异常治理，其余顺延 13.0.1。

## 六、风险

- **判断层变"AI 空话"**：规则先行，结论必须挂证据行；历史快照回放验收，不通过不上线。
- **组合视图拖慢首页**：只读快照、60 秒缓存、stale 项目标灰不参与排序。
- **预警扰民**：静默窗口 6 小时、每条可关、只发需要动作的事；周复盘一次误报率，>20% 就收紧规则。
- **静默异常治理引入回归**：只加日志不改控制流，按文件小步提交，每步全量测试。
- **请求缓存读到旧数据**：TTL ≤300 秒，写操作强制失效，日报仍以快照时间自证。
- **检索评测样本偏差**：50 条覆盖 5 主题，人工确认期望文档，每月补充。

## 七、明确不做

- 不重做仪表盘 / 项目工作台视觉；
- 不做 SSO、多租户、细粒度权限；
- 不做 PWA / 移动端；
- 不做计划截图识别、自动写 `doneDate`；
- 不自动修改 CR、不自动关闭行动项；
- **不做日报自动补发**——错过由用户手动补发，13.0 只负责"提醒你错过了"；
- 不引入 Prometheus / Grafana 等外部监控栈。

## 八、实施进度

| 项 | 状态 | 落点 | 实际验收 |
|---|---|---|---|
| P0-1 日报判断层 | 已完成 | `services/report_judgement.py`、`services/commitment.py` | 日报首节输出结论 / 3 风险 / 3 动作；SPM Checklist 节并入 |
| P0-2 组合视图 | 已完成 | `services/portfolio.py`、`/multi-monitor`、`/api/portfolio/weekly` | 6 项目按健康分排序，stale 标灰；Gate 速率外推（`services/forecast.py`）与外部依赖台账（`services/dependencies.py`）一并上线 |
| P0-3 主动预警 | 已完成 | `services/alerts_rules.py`、`/scheduler` 第 4 个 tab | 5 条规则 + 6 小时静默 + 飞书直推；真发 5 条全部成功，重跑 `muted=5` |
| P1-1 静默异常治理 | 已完成 | `services/safe.py`、`scripts/silent_except_audit.py`、`tests/test_silent_except_guard.py` | 宽泛静默异常 **65 → 0**，基线清零并加守护；critical 路径（EBL / 调度 / 快照 / 日报 / 投递）零容忍 |
| P1-2 eDart 请求收敛 | 已完成 | `services/edart_cache.py`、`services/jira_client.py`、`scripts/edart_jql_profile.py` | 单轮日报 `/search` 页数 **6 → 2（-67%）**，429 **3 → 0**，耗时 26.9s → 12.4s；`/health` 暴露 `edart` 计数 |
| P1-3 检索评测集 | 已完成 | `tests/fixtures/kb_eval.jsonl`、`scripts/kb_eval.py`、`docs/kb_eval_baseline.md`、`tests/test_kb_boost_guard.py` | 50 条 × 5 主题，全量 31.3s 不调 LLM；**recall@5 0.920 / MRR 0.570 / top1 0.380**（13.0.1 第二轮后，初版为 0.820）；未命中 9 → 4 条；rerank 实测负收益，回归口径 `--no-rerank` |
| P1-4 AI 用量与成本 | 已完成 | `ai_utils.usage_tag`、`services/ai/usage.py`、`/api/ai/usage`、`alerts_rules.ai_budget` | 8 类入口打标（chat/translate/vision/excel/cr/test_report/kg/tools），`summary` 按供应商/项目/用途三维聚合；月度阈值可配、超限走预警通道只提醒不阻断；设置页可见用途分布 |

> P1-1 的实施口径与本文第三节略有调整：roadmap 原写"53 处"，按 AST 宽口径（`except:` / `except Exception` 且函数体仅 `pass`/`continue`）实测 65 处；采取"critical 逐处人工改 + 其余补 debug 留痕"的方式一次清零，而非长期挂白名单。收窄到 `ValueError` 的写法不计入违规。
>
> P1-2 实测发现真正的请求大头不是"同一 JQL 重复查"，而是 `discover_fields()` 逐个候选字段发 `jql=cf[xxx] is not EMPTY` 探测（单项目 5 次、最易触发 429）。因此收敛手段调整为三层：① 字段映射落盘 7 天（`data/edart_field_map.json`），热启动探测请求归零；② 多候选合并成一条 `or` JQL 一次探测；③ 按归一化 JQL + fields + page_size 做 120 秒内存缓存（`EDART_CACHE_TTL` 可调，上限 300 秒），写操作与 `force=True` 强制刷新时主动失效。另将 429 退避基数 2s 改为 3s、全部 429 计入 `/health` 的 `edart.throttle_total`。
>
> 实测（`scripts/edart_jql_profile.py`）：EKARCEAULT 单轮"快照 + SPM" `/search` 6 页 → 2 页、429 3 次 → 0 次；EKSANTOS（10142 条）21 页零 429，同批次调用命中缓存后 0 请求。