# Potential Tools

> 面向智能硬件研发团队的一站式研发效率工作台，本地运行，数据不出内网。

覆盖 CR 缺陷分析、项目状态日报、智能知识库、研发智能体、计划与测试报告、邮件与会议纪要等 20+ 工具页。

[![Version](https://img.shields.io/badge/version-v13.8.0-blue.svg)](https://github.com/wangys38-cyber/Potential-tools)
[![Python](https://img.shields.io/badge/python-3.13-green.svg)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/Flask-3.x-lightgrey.svg)](https://flask.palletsprojects.com/)
[![License](https://img.shields.io/badge/license-MIT-orange.svg)](LICENSE)

---

## v11.0.0 重点：一个项目，一个工作台

项目不再只是值班台里的一行；每个项目有可独立打开的 `/project/<KEY>`：健康、计划、下一步与证据在同一页，项目上下文跟着链接走。

- **项目工作台**：`/project/<KEY>` + `/api/project/<KEY>/workspace`；只编排既有健康分、计划与行动台账，不复制算法；未知 Key 明确报错并给候选项目；
- **四块一页**：Now（健康/趋势/统计/优先 BC）、Plan（模块到期/延期/逾期/下一节点）、Next（3 条动作）、Evidence（来源与时间）；
- **上下文 SSOT**：项目助手与计划库优先读 `?project`，值班台计划行链到项目工作台与带 Key 的计划库，运行路径不再默认 EKSANTOS；
- **区块新鲜度**：快照/计划 24h、行动 7d；`as_of / source / state` 逐块返回，stale 与 missing 分开；
- **实际完成日**：计划节点支持 `doneDate`，可区分 `actual / plan / mixed` 完成口径；
- **只读 Copilot**：项目问答注入 workspace 摘要，只引用数字与时间，不执行写操作；
- **测试**：新增 7 条 workspace 用例，全量 208 passed；1440/1024/390 无横向溢出、无 pageerror。

本版不做：重做组合值班台、第二套设计系统、为无计划项目造计划、权限/SSO。

## v10.10.0 重点：计划可信，值班台能追

这一版只修多项目值班台的计划口径与可追性，不重做布局。

- **计划关联有显式入口**：计划 `meta.projectKey` 优先于名称匹配；显式 Key 失效时明确报错，不静默回退；计划库新增“关联项目”下拉，旧计划继续兼容名称匹配；
- **覆盖口径写进首屏**：`/api/project/insights` 返回 `coverage`，KPI 固定显示 `3/7 项目 · 29/35 节点 · 5 逾期`；当前 Pasha Row 为“有计划候选但未分配”，Andes / Harmony / Atlas 为“无计划”，页脚分开说明；
- **计划摘要可跳转**：第 5 个 KPI 支持点击与键盘跳到计划区；1440×900 首屏完整露出计划标题与覆盖 meta；
- **计划行可钻取**：每行可进 `项目助手` 或 `计划库`，行本身保持静态；
- **移动端密度**：390 计划行 153px、计划区 550px；健康图例 12px；1024 以下 KPI note 自动换行，不撑高五卡；
- **测试**：新增计划关联 6 条，全量 201 passed；`/health` 200。

节点实际完成日 `doneDate / basis` 已在 v11.0.0 落地。

## v10.9.0 重点：报告读得对、动作接得住、项目不认错

这一版只修三个真实问题，不扩展新工具页。

- **周报真正周环比**：日报仍对昨日，周报改对上周同一天；拿不到就写 `无基线`，不再拿昨日数据冒充“近 7 天”；质量指标表头明确 `上周基线 / 当前 / 周环比`；
- **行动台账**：日报/周报的每条动作有稳定 `action_key`，跨期显示 `新增 / 结转 / 逾期 / 已关闭` 与 `首次提出`；关闭只认证据（CR 消失、模块回 PASS、功能性 Blocker 归零），不再因为“本期没进前 3 条”就自动消失；`due` 固定在首次提出，不会每次生成往后滚；
- **项目上下文不默认**：显式项目 > 请求上下文 > 最近项目 > 返回候选；没有项目就要求选择，不再生成错项目报告，也不会把 CR 建到错项目；
- **项目助手台账面板**：深色只读卡片，显示 open / overdue / cleared 与每条动作的 Owner / Due / Gate；空态明确；
- **对外措辞分离**：AI 结果把独立项目 Key 换成 `Santos` 这类显示名，`EKSANTOS-9047` 这类 CR 号原样保留。

## v10.8.0 重点：周报变成和日报同一套高管报告

这一版不加新功能，只把对外表达和报告结构拉齐。

- **周报同构**：周报从旧中文六段（基础信息 / 本周进展 / 模块 / 趋势 / 下周计划 / 风险）改为与日报一致的六段：执行摘要、关键问题、行动项与决策、里程碑就绪、质量指标、附录；每行动项带 Owner / Due / Gate / 完成标准，每条决策带决策人 / 截止 / 保护的 Gate；
- **对外身份统一**：邮件主题与头部、飞书推送、任务结果统一显示项目名 `Santos`；内部 JQL、幂等键、缓存继续用 `EKSANTOS`；
- **正文可继续编辑**：项目助手「发送邮件」改跳 `/email-assistant` 并预填正文，不再 404；
- **项目助手去紫**：`--pa-accent` 与图表系列从紫色改为 `#0071e3`，全站 accent 只保留一个含义；
- **标题按词截断**：英文动作标题不再从单词中间切断，改在词边界收尾。

## v10.7.1 重点：日报的排版改成可读的报告

这一版只改渲染层，不动日报口径与正文逻辑。

- **字阶有断崖**：报告首枚 `h2` 30px、`h3` 19px、正文 15px，不再是「大一点的正文」；
- **段落有节奏**：正文 1.75 行高、段落 12px 下边距、`hr` 24px，去掉原来 `0.8em` 的松散间距；
- **表格不再横着溢**：恢复 `display:table` + 100% 宽，13px / 1.55、`tabular-nums`，表头不换行、长内容在格内折行；
- **邮件同一套**：紫色渐变头换成 `#1d1d1f` 中性深色头，正文卡使用与笔记一致的字阶和表格密度。

## v10.7 重点：周报与日报同一套口径

v10.7 把 v10.6 的修正推到周报，避免两份报告对同一项目给出不同读法。

- **累计关闭率不再冒充当期速度**：`未解决率（当期）`（≤10%）与 `累计关闭率`（all-time）分开写；
- **周报带 Gate**：基础信息给出当前阶段与下一 Gate，下周计划直接写「保护 MR0 FC：3 个工作日关闭 11 个 Blocker」；
- **修复 100% 误判**：风险段的布尔优先级让 FAIL 占比与未解决占比恒等于 100%，改为显式比例判断；
- **目标措辞按现状**：未解决率已达标时写「保持」，未达标才写「压到」。

## v10.6 重点：截止日、gate 与口径不再互相打架

v10.6 只修 v10.5 日报里自己跟自己矛盾的地方。

- **动作截止日压在 gate 之前**：P1 与决策的 Due 由 gate 反推，Santos 统一为 `2026-11-13`
  （`MR0 FC` 前最后一个工作日）；P2 保持 +10 个工作日并归属后续 `CF`；
- **Gate Burn-down**：摘要直接给出「11 Blocker vs 3 个工作日、每天需关 3.7 条、最近净变化 +1、not on track」；
- **Mixed 讲清两个方向**：worsening 在前、improving 在后，末尾给 7 日未解决净变化；
- **关闭率拆成两个口径**：`Cumulative Closure %`（≥80，all-time）与 `Open Rate %`（≤10，越低越好），
  避免把 96.5% 的历史关闭率读成当前关闭能力；
- **里程碑延期给原因**：`MR0 start` 显示 `Start slipped 16d vs plan; no actual start recorded.`，
  并补 Entrance criteria（0 Blocker / 0 functional Blocker 及当前值）；
- **决策表多一列 `Gate Protected`**，每条决策都能看出在保护哪个 gate。

## v10.5 重点：日报能直接拿去开会

v10.5 只改日报本身，让每条结论都能落到人、落到日期。

- **Action Items 有主有期**：P1 默认 +3 个工作日、P2 +10 个工作日，自动跳过周末；
  重复动作合并，模块攻坚 Owner 从该模块 top defect 推导；
- **DECISIONS NEEDED 可拍板**：Decision Owner 用角色（Program Manager / FW Lead / Quality Lead），
  Required By 给日期；
- **总判定允许 Mixed**：同时看 Blocker / Critical / BC / Stale / Reopen / 解决率 / 模块通过率，
  改善与恶化并存时明确写 `Mixed` 并列出两个方向，不再「Risk 恶化、Quality 改善」；
- **主里程碑以计划库为准**：日报的 `Primary Milestone` 与第四节直接读 `/plan-generator`，
  Santos 当前为 `MR0`，下一个 gate `MR0 FC 2026-11-16`，不再沿用旧的 CF 序列；
- **证据标注补齐**：报告头标 `Chart Window`，FAIL 表写 `Top 12 of N`，Blocker 对账写
  `all N reconciled` 或明确 coverage gap，旧归档缺 `created` 时直接注明 Stale 从今天起可比。

## v10.4 重点：报表可审计

v10.4 不新增工具页，只把日报/周报里「有数字但不可核对」的格子补齐。

- **健康分只剩一套**：日报、周报删除各自的内联公式，统一调用 `health_score.py`，
  七个项目分数与概览页完全一致；
- **Previous / Change / Trend 全部填充**：用 `snapshot_history` 取前一日快照（最多回退 7 天），
  九行质量指标都有基线与变化；无基线时输出原因，不冒充昨日；
- **Stale Critical 真算**：修复快照 `created` 字段为空，按未解决 BC 创建超过 30 天统计，
  附录给出最老 5 条；
- **Reopen 不再整行 Not Available**：统计当前未解决中状态为 `Reopened` 的条目（时点口径）；
- **周报图表统一**：改用与日报相同的内联 SVG，紫色 `#8B5CF6` 柱状图下线；
- **Data Confidence**：Executive Summary 增加快照时间、对比基线、历史覆盖、排除的非 Bug 数。

## v10.3 重点：口径先对齐，再谈功能

v10.3 的三轮迭代没有铺新功能，先解决「同一个指标在不同页面算出不同数」的问题，
再把这些口径固化进快照契约与回归测试。

### 评分只统计 Bug 单

eDart 一个项目里混着 Bug、Story（需求）、Task、Engineering Work、Check List、Epic 等单据。
旧口径把全部单据当 CR 计算，未解决率分母被需求单撑大，需求单上挂的
Blocker/Critical 又会把模块判成 FAIL。

v10.3.2 起：

- Jira 快照 CSV 从 11 列扩到 13 列，新增 `Issue Type`、`Priority`；
- `cr_status_summary.is_bug_issue()` 统一判定（类型为空按 Bug 处理，兼容历史 CSV）；
- 健康分、模块 FAIL、未解决数、未解决 BC、严重度分布、老化分析、模块明细抽屉、
  AI 上下文全部只吃 Bug 单；
- 非 Bug 单保留在快照与明细里，前端与日报显式标注「另有 N 条需求/任务/checklist 不计入」。

七个项目按新口径重建后的实测（Bug 单 / 非 Bug → 未解决 / 未解决 BC / 健康分）：

| 项目 | Bug / 非 Bug | 未解决 | 未解决 BC | 健康分 |
|---|--:|--:|--:|--:|
| EKHARMONY | 568 / 100 | 177 | 109 | 19 |
| EKANDES | 599 / 51 | 191 | 105 | 19 |
| EKATLAS | 20987 / 2839 | 1628 | 341 | 30 |
| EKSANTOS | 9962 / 236 | 352 | 77 | 42 |
| EKPASHA | 5258 / 159 | 246 | 30 | 45 |
| EKPASHALOC | 1386 / 21 | 100 | 22 | 45 |
| EKARCEAULT | 1 / 9 | 1 | 0 | 80 |

### 一套健康分、一套已解决口径

- 健康分收敛到 `services/health_score.py`：概览列表、多项目监控、AI 问答、
  详情页环形图读同一个分数（此前同一份快照能差 15 分）；
- 已解决判定统一走 `cr_status_summary._is_resolved`：`Verified` 不再回流到未解决，
  老化分析不再把 `deferred / 取消 / 延期` 当已解决；
- `Review Invalid` / `Review Won't Fix` 计为终态，不再长期虚高 FAIL 模块；
- Severity 为空时用 `Priority` 兜底（只补缺失、不覆盖），EKHARMONY 的 99 条
  `unknown` 归零。

### 日报带上图表与一行总状态

项目日报（Markdown，落牛马笔记）第 1 节末尾新增：

- 近 14 天 Bug 每日新增 / 每日解决的内联 SVG 折线图（数据 ≥30 天时自动切 30 天窗口），
  数据取快照里已按 Bug 单过滤的 `daily_stats`，与 KPI 同源；
- Executive Summary 最后一条固定为一行 CR 总状态：
  `568 bugs tracked · 177 open (31.2%) · 109 open BC (18 Blocker / 91 Critical) ·
  module pass 16.0% (4/25) · health Red 19/100 · 100 non-Bug issues excluded`。

### 快照性能与磁盘

- 快照生成 106.7s → 31.4s：知识库同步改后台线程（原来阻塞 58.2s），
  Jira 分页 100 → 500；
- 快照 CSV 按项目只保留最近 3 份，只回收表头一致的本系统文件，用户上传的导出不动；
- `_AGING_CACHE` / `_MODULE_CR_CACHE` 加上限，长期运行不再越跑越重。

### 回归基线

`pytest tests -q` — **151 passed**。口径、CSV 回收、日报结构与渲染、历史对比与
Stale/Reopen、动作可执行性与判定一致性、计划库里程碑均有对应用例。

---

## 核心能力

### 项目状态助手（`/project-assistant`）

- 输入项目名，eDart/Jira 直连拉最新 CR 数据，快照落盘可追溯；
- 健康度 0–100 分环形评分，正常 / 有风险 / 阻塞三档与后端阈值一致；
- KPI：Bug 单数、未解决、未解决 BC、FAIL/PASS 模块，附昨日增减；
- 模块列表 FAIL 优先，可按状态 / BC 数 / 名称排序，展开看 Top BC；
- 「完整明细」打开全项目未解决抽屉，点未解决 BC 整行定位到具体 CR；
- 7 / 14 / 30 天老化分桶，未解决数与 KPI 同源；
- 智能对话：状态分布、严重度分布、经办人、标签筛选、blocker 归因；
- 自动刷新：每天 00:00 / 12:00 / 18:00；
- 日报 / 周报一键生成并写入牛马笔记：日报带 Bug 趋势折线图、一行 CR 总状态，
  质量指标附 Previous / Change / Trend、Stale Critical 与 Reopen，并标注对比基线；

### CR 智能分析（`/cr-analysis`）

- eDart/Jira 直连或 Excel 上传，两种入口共用一套分析器；
- 标签筛选、严重度/状态分布、模块热力；
- 根因分析（RCA）：拉取 CR 单 log，AI 给出根因与修复建议；
- 趋势：每日新增 / 解决 / 累计未解决，周对比；
- 未解决问题汇总、周报邮件、AI 根因分类与趋势预测；
- 严重 / 性能 / MTTF 剩余问题统计（`/mttf-dashboard`）。

### 智能知识库（`/knowledge-base`）

- 混合检索：向量语义 + BM25 关键词 + 语义触发三路召回，Rerank 精排；
- 中文优化：bge-small-zh-v1.5 embedding + CrossEncoder 重排；
- 多模态解析：图片识别（GLM-4V）、Excel/CSV/Word/PDF；
- 甘特图解析：识别项目排期，提取 Plan/CWV 日期；
- 学习闭环：点赞/点踩反馈驱动权重；
- Multi-hop 推理、知识洞察、知识图谱（人-模块-项目实体关系）；
- 每日简报与 CR 周报摘要；
- 云盘备份：Microsoft OneDrive，把原始文档备份到 `Potential-tools-KB`。
  默认使用本机已登录的 OneDrive 桌面同步目录，无需 Azure 应用注册；
  如要走 Graph OAuth，可设置 `ONEDRIVE_CLIENT_ID`、`ONEDRIVE_CLIENT_SECRET`，
  回调地址默认 `http://localhost:5000/knowledge-base/onedrive/callback`。

### 研发智能体（`/agent`、`/ai-agent`、`/workflow-editor`）

- 自然语言指令 → 任务规划 → 多工具调用 → 结果输出；
- 内置工具：查询项目状态、生成报告、发邮件、建笔记、知识库检索；
- 敏感操作（发邮件）需用户确认；
- 多 Agent 协作、工作流编排与模板库、执行历史与记忆检索；
- 项目专属 Agent 配置、@提及、对话导出与分享。

### 决策与效率助手（v13.7–v13.11）

- 每日早报 / 会前简报（`/api/brief`、`/api/meeting-brief`）：计划库里程碑 + 行动项 + 项目快照，带主里程碑倒计时与今日风险变化；
- 行动项看板（`/action-items`）、邮件即指令（给自己发 `#指令 问题` 自动回信）；
- 计划变更 Diff（`/api/plans/<id>/diff`）与计划变更通知邮件（`/plan-notice`）；
- CR 审批助手（`/cr-approval`）、一页纸高管汇报（`/one-pager`）、中英双语邮件（`/bilingual-mail`）；
- 里程碑就绪度（`/milestone-ready`）：主里程碑倒计时（自然日 / 工作日）、BC 缺口与每日需关闭量、速率外推、必须清零的 BC 清单、就绪度邮件；
- 收件箱简报（`/inbox-brief`）：读取本机 Outlook 未读邮件，按需回复 / 待办 / 知会分类，逐封转行动项或标记已读；
- 等待回复雷达（`/follow-ups`）：已发送 ≥2 个工作日未回复清单（排除自动抄送自己的副本），逐封生成中英文催办草稿并经本机 Outlook 发送；
- 今日总控台（`/today`）：主里程碑 + 行动项 + 等待回复 + 未读需回复 + 风险变化 + 计划变更 一屏并行聚合，可一键发送今日汇报；
- 风险雷达（`/risk-radar`）：今日 vs 昨日快照 Δ（BC / Blocker / Critical / FAIL 模块 / 健康分 / 里程碑节点），红黄绿分级并并入每日早报；
- 语音助手 3.0：桌面悬浮窗常驻托盘、全局快捷键 `Ctrl+Alt+Space` 唤起并支持播报打断、连续对话自动续听；
- v13.11.0 提速与洞察：Outlook 索引 5 分钟缓存（重启可复用、发信后自动失效并预热）、今日总控台 60s 缓存 + 启动预热；今日汇报定时推送每天 08:45；沟通画像「按人看回复」（`/follow-ups` 切换按人，问「谁经常不回邮件」「丰华平均多久回我」）；风险雷达 14 天趋势图 + 周度复盘（`/risk-radar` 或问「这周风险走势」）。

### 其他工具页

- 计划库：截图/表格识别项目排期，生成可编辑计划；
- Excel 周报 / 测试报告 / Release Checklist / Bug 趋势；
- 邮件助手、会议纪要、翻译、Markdown 转 PDF；
- 数据可视化（ECharts / Three.js 3D 散点、关系网络）；
- 多项目监控大屏、团队与协作空间、插件市场、定时任务、系统设置。

---

## 技术栈

| 层 | 技术 |
|---|---|
| 后端 | Flask 3.x + SQLite + SQLAlchemy |
| 前端 | Vanilla JS + ECharts + Three.js + Jinja2 |
| AI | 智谱 GLM-4-Plus / GLM-4V-Plus（多模态） |
| 向量 | ChromaDB + bge-small-zh-v1.5 + CrossEncoder |
| 部署 | Python venv + pythonw 后台运行（Windows） |

---

## 快速开始

```bash
git clone https://github.com/wangys38-cyber/Potential-tools.git
cd Potential-tools

python -m venv .venv
.venv\Scripts\activate

pip install -r requirements.txt

# 在系统设置里配置智谱 GLM API Key（或写入 ai_configs 表）
python app.py
# 访问 http://127.0.0.1:5000
```

后台运行（Windows）：

```powershell
.\.venv\Scripts\pythonw.exe app.py
```

健康检查：`GET /health`；版本唯一来源：`version.py`。

### 本地模型（不入库，首次部署需下载到 `models/`）

```powershell
# 语音识别 SenseVoice（239MB，语音提问用，0.1~0.2 秒/句）
# 下载并解压 sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2 到 models/
#   https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2

# 向量检索 bge-large-zh-v1.5 ONNX int8（311MB，知识库 embedding 用，常驻 ~420MB）
# 下载到 models/bge-large-zh-v1.5-onnx/：
#   model_int8.onnx      <- https://hf-mirror.com/Xenova/bge-large-zh-v1.5/resolve/main/onnx/model_int8.onnx
#   tokenizer.json / tokenizer_config.json / vocab.txt / special_tokens_map.json（同仓库 main 分支）
```

模型缺失时：语音自动回退 faster-whisper，embedding 自动回退 sentence-transformers（torch），功能不受影响。

---

## 项目结构

```
Potential-tools/
├── app.py                  # 入口、蓝图注册、定时任务启动
├── version.py              # 版本唯一来源
├── routes/                 # 路由层
│   ├── project_assistant.py # 项目状态 / 日报 / 多项目监控
│   ├── analysis_cr.py      # CR 分析、根因、趋势
│   ├── knowledge_base.py   # 智能知识库
│   ├── plans.py            # 计划生成
│   ├── notes.py            # 牛马笔记
│   └── ...
├── services/               # 领域逻辑
│   ├── pa_snapshot.py      # 快照构建、Bug 过滤、缓存与 CSV 回收
│   ├── pa_report.py        # 日报 / 周报、SVG 趋势图
│   ├── cr_status_summary.py# 严重度、已解决、Bug 判定
│   ├── health_score.py     # 唯一健康分实现
│   ├── project_assistant.py# AI 上下文与本地问答
│   ├── conversation.py     # 多轮会话状态层（待澄清追问落库 / 指代补全）
│   └── ai/                 # 知识库与模型服务
├── templates/              # Jinja2 页面
├── static/                 # 前端资源（CSS / JS / vendor）
├── db/                     # 数据模型与访问层
├── data/                   # 快照、缓存、笔记资源
├── evals/                  # 多轮回归评测集（multiturn.yaml）
├── tests/                  # pytest 回归
└── scripts/                # 站点审计、评测运行（run_eval.py）等运维脚本
```

### 多轮回归评测（v13.5.0）

服务启动后运行 `scripts/run_eval.py`，对 `evals/multiturn.yaml` 的对话用例逐轮打 SSE，
断言回答关键词、不应出现的内容、首字与总耗时上限，输出汇总表与 JSON 报告（`evals/reports/`）：

```powershell
.\venv\Scripts\python.exe scripts\run_eval.py                   # 5 个快用例（全确定性路由，约 1s）
.\venv\Scripts\python.exe scripts\run_eval.py --include-slow    # 追加 3 个慢用例：综述两段式、发邮件/计划邮件确认取消（约 70s）
.\venv\Scripts\python.exe scripts\run_eval.py --case clarify_then_short_answer
```

---

## 数据口径（读报表前先看）

| 指标 | 口径 |
|---|---|
| Bug 总数 / 未解决 | 只统计 Issue Type 为 Bug/Defect 的单据；类型为空按 Bug 处理 |
| 未解决 BC | 未解决且 Severity 为 Blocker 或 Critical；Severity 空时用 Priority 兜底 |
| 已解决 | 统一 `_is_resolved`：Resolved / Closed / Done / Verified / Review Invalid / Review Won't Fix 等 |
| FAIL 模块 | 模块内存在未解决 BC 或未解决率超阈值，按 Bug 单计算 |
| 健康分 | `health_score.py`：BC 扣分 + 未解决率扣分 + FAIL 占比扣分 + Blocker 扣分 |
| 日报趋势 | 快照 `daily_stats`，已按 Bug 单过滤，与 KPI 同源 |

---

## 主要 API

| API | 方法 | 说明 |
|---|---|---|
| `/health` | GET | 健康检查 |
| `/api/project/overview` | GET | 七项目概览 |
| `/api/project/load` | POST | 拉取并重建项目快照 |
| `/api/project/aging-analysis` | POST | 老化分析 |
| `/api/project/daily-report` | POST | 生成日报并写入牛马笔记 |
| `/knowledge-base/api/ask` | POST | 知识库问答 |
| `/knowledge-base/api/search` | GET | 全文检索 |
| `/api/v1/health`、`/api/v1/projects`、`/api/v1/search`、`/api/v1/agent/run` | GET/POST | 开放 API v1 |

---

## 更新日志（摘要）

- **v10.7.1** — 日报排版：字阶、行高、段落节奏、表格密度，笔记与邮件同一套
- **v10.7.0** — 周报口径与日报对齐：累计/当期关闭率拆分、周报带 Gate 与关闭节奏、修复 100% 占比误判
- **v10.6.0** — 日报口径一致性：截止日压在 gate 前、Gate Burn-down、关闭率拆成累计/当期、里程碑延误差值与 `Gate Protected`
- **v10.5.1** — 日报主里程碑改由计划库驱动：Santos 从 CF 改为 MR0，下一 gate MR0 FC 2026-11-16
- **v10.5.0** — 日报可执行性：Action 有 Owner/Due、Decision 有角色与日期、总判定支持 Mixed、证据覆盖标注
- **v10.4.0** — 报表可审计：健康分统一、Previous/Change/Trend 用历史快照填充、Stale/Reopen 真算、周报图表统一、Data Confidence
- **v10.3.3** — 日报加 Bug 每日新增/解决折线图；Executive Summary 末尾压一行 CR 总状态；日报 Blocker 数改读快照真实值
- **v10.3.2** — 评分只统计 Bug 单：CSV 加 Issue Type/Priority，快照、老化、明细、AI 全链路过滤；七个项目重建
- **v10.3.1** — Severity 用 Priority 兜底；Review Invalid / Won't Fix 计为终态；快照 CSV 每项目保留 3 份
- **v10.3.0** — 健康分三套算法收敛为一套；已解决口径统一；快照生成 106.7s → 31.4s；缓存与 CSV 加上限
- **v10.2.x** — 全站 45 页 UI 审计（tiny / overflow 基线）、假按钮清零、拖放归属、计划库收口
- **v10.1.x** — 交互一致性与性能批次
- **v10.0.0** — 研发工作台重构：统一导航、暗色系统、页面骨架与站点审计
- **v9.x** — CR 分析、项目状态助手、智能知识库 v4.0、Agent 平台、暗黑 UI

完整记录见 [CHANGELOG.md](CHANGELOG.md)，路线图见 [ROADMAP_10.1.md](ROADMAP_10.1.md)，下一迭代方案见 [ROADMAP_10.4.md](ROADMAP_10.4.md)。

---

## License

MIT


