# 知识库检索评测基线（P1-3）

生成日期：2026-12-14　脚本：`scripts/kb_eval.py`　样本：`tests/fixtures/kb_eval.jsonl`

## 1. 口径

- **只走 `KnowledgeBase.query()`**：向量（3 个变体 × top15）+ BM25（top20）+ RRF + 文档类型先验 + 标题加权 + 语义触发 + 时效加成。不调用 LLM、不改写问题、不用 HyDE，同一批问题可重复。
- **默认 `--no-rerank`**：评测的是召回层，且实测 bge-reranker-base 在本机 CPU 上单条约 4 秒、还拉低排序质量（见第 4 节）。要做端到端回归时用 `--rerank`。
- **命中判定**：按 `doc_id` 优先，标题包含兜底；`expected` 是**可接受文档集合**（同一主题多份文档都能回答时都算命中），不是唯一答案。
- 50 条样本，5 个主题 × 10 条：NFC、EBL/功耗数据、排期、CP1/CP0 签收、认证合规。期望文档全部经正文核对（grep 关键词 + 读片段），不是凭标题猜的。

## 2. 基线数字

```
.\\venv\\Scripts\\python.exe scripts\\kb_eval.py --no-rerank
```

| 主题 | 样本 | recall@5 | MRR | 平均耗时 |
|---|---|---|---|---|
| NFC | 10 | 0.700 | 0.570 | 165ms |
| EBL | 10 | 0.900 | 0.900 | 246ms |
| 排期 | 10 | 0.800 | 0.467 | 385ms |
| CP1/CP0 签收 | 10 | 0.800 | 0.458 | 338ms |
| 认证/合规 | 10 | 0.900 | 0.440 | 139ms |
| **合计** | **50** | **0.820** | **0.567** | **254ms** |

- top1 命中率 0.420，全量 50 条 **29.9 秒**（含预热），满足「5 分钟内跑完、不依赖 LLM」的验收线。
- 回归门槛：recall@5 下降 > 3pt 判 GATE FAIL（`--compare docs/kb_eval_baseline.json`）。

## 3. 这一轮改了什么（评测集直接暴露的两个 bug）

评测第一次跑出来 recall@5 只有 0.560，排期主题 0.200，且返回结果清一色是「Watch ODM project schedule / Juste_Status Tracking book」这类文档——与问题内容无关。查下去是两个「无节制追加」的写法：

**bug 1：排期语义触发把全库命中 chunk 全部塞进 boosted**

```python
# 修改前：95 条命中 chunk 全量 append，22 份文档全部拿到 score=2.0
for idx, doc in enumerate(all_data['documents']):
    if '甘特图' in doc or '- Plan】' in doc ...:
        candidates.append({... "score": 2.0 ...})
```

`_boosted_docs` 按文档计数 = 22 > top_k，于是 `normal` 名额算出 `max(0, 5-22) = 0`——向量/BM25 召回的候选一条都进不来，最终结果就是「按文档库顺序的前 N 份排期文档」。另外 `Watch ODM project schedule` 只有 1 个 chunk 且正文只剩表头（`文件包含 1 个工作表: Sheet1`），却因为命中「甘特图」字样拿到 2.0 分顶在第一位。

**bug 2：指标类触发同理**——全库 1963 条「功耗/续航/电流」chunk、14 份文档全量入池，功耗类提问同样把 normal 通道清零。所以问「NFC 在低电量下的功耗策略」，永远返回 Thermal_summary / 数据报表，真正的 PWR HLD（里面写明了 NFC 短窗 ~36mA、低电阶梯、`Charge > 欠压关机 > Sport > Voice > NFC > Sleep > Idle` 的仲裁顺序）进不了前五。

**修复**（`services/ai/knowledge_base.py`）：

1. 两处 boost 都按文档收敛，同一份文档只送 1 条命中 chunk；
2. 新增 `_boost_text()` 剥掉 `【文档：…】【分类：…】` 与 Excel 工作表头，去头后正文 < `BOOST_MIN_TEXT`（120 字符）的 chunk 不参与 boost——空表不再顶榜；
3. boosted 名额治理：最多占 `min(3, top_k-1)` 个名额，落选文档降级回 normal 参与精排；排序按「项目匹配 → 标题 token → 问题 token 命中数 → 正文长度」，不再让最长文档垄断名额。

**效果（三阶段，同一批 50 条）**：

| 阶段 | recall@5 | MRR | top1 | 全量耗时 |
|---|---|---|---|---|
| 修前（原始代码 + 原始 fixture） | 0.560 | 0.383 | 0.280 | 46.0s |
| 只修代码 | 0.660 | 0.436 | 0.300 | 27.7s |
| 再修 fixture 期望（9 条） | 0.800 | 0.541 | 0.380 | 29.4s |
| 再加名额治理 | **0.820** | **0.567** | **0.420** | **29.9s** |

耗时下降 35%：候选池从「几千条」收敛到几十条。

fixture 修正的 9 条都属于「期望写窄了」，例如 Santos 的 EBL/待机数据其实在 `Santos 数据报表`（3107 chunk，含待机功耗缺陷条目）而不是 Workbook；AIW 电池容量在 `AIW功耗数据统计`（含 `电池容量mAh 280 / 每天耗电量 / 续航天数`）；`nfc-02` 原本问「NFC 和 BLE 会不会互相干扰」，库里没有讲射频干扰的文档，改成问 NFC 与手机侧 BLE 通道的配合（答案在 PAY-001 的 BLE GATT 隧道章节）。

## 4. rerank 的实测表现（负面）

`--limit 10`（NFC 主题）开 rerank：

| 模式 | recall@5 | MRR | top1 | 平均耗时 |
|---|---|---|---|---|
| `--no-rerank`（取基线 NFC 主题） | 0.700 | 0.570 | 0.300 | 165ms |
| `--rerank` | 0.800 | 0.362 | 0.100 | 4084ms |

recall 略升但 **MRR/top1 明显下降**（正确文档被从第 1 位挤到后面），单条耗时从 0.19s 涨到 4.1s（约 21 倍）。bge-reranker-base 对「中文长表格 chunk 截 600 字」的判别力不如 RRF 融合结果。

**结论**：回归基线只认 `--no-rerank`。rerank 是否继续做生产默认，需要单独一轮 A/B（列为后续项），当前不建议作为信任链的一环。

## 5. 剩余 9 条未命中（已知弱项，未粉饰）

| 样本 | 问题 | 实际返回 | 定性 |
|---|---|---|---|
| nfc-03 | NFC 支付低电量功耗策略 | Atlas SW Dev / AIW功耗统计 | 检索缺陷：PWR HLD 仍进不了前五，metric boost 的 14 条把 `_short` 的 12 个名额吃满 |
| nfc-10 | NFC 待机/刷卡电流 | andes 眼镜测试报告 / Harmony DVT | 同上 |
| nfc-09 | 跨模块冲突报告里 NFC 的依赖 | 5 份「项目状态 - XXX」快照 | 检索缺陷：当日快照 2.2 分顶格，把问题字面点名的文档挤掉；tech_intent 词表未覆盖「依赖关系 / 怎么描述」 |
| plan-03 | 排期模拟里 DVT1→PVT 留多少周 | Santos 执行摘要 W37/W38 | 检索缺陷：`Schedule Simulation` 没被 schedule boost 命中（该表用 EVT/DVT/PVT 术语，无「甘特图」字样） |
| plan-08 | 几个项目 Gate 时间点横向对比 | AIW功耗 Prompt / PASHA Status | 问题过泛，缺「跨项目对比」这一能力的直接载体 |
| ebl-08 | EBL 数据多久更新、谁维护 | AIW功耗统计 等 | 知识库无「数据维护责任」这类元信息，属不可答 |
| gate-04 | Atlas 26 CP0 签收清单 | AIW SW General / 成员表 / 模板 | 疑似知识库无该清单内容，待确认后改写或移除 |
| gate-05 | Santos 26 Gate 评审结论 | 项目状态 - Santos | 结论应在 SW Dev Living，快照抢答 |
| cert-07 | 出口欧洲的合规认证 | Workbook / PASHA Status | 疑似知识库无 CE/GDPR 出口合规内容，待确认 |

后续优先级：nfc-03 / nfc-10（metric boost 名额）> nfc-09 / gate-05（快照 2.2 抢答）> plan-03（schedule 触发词表）> 三条待确认是否可答（ebl-08 / gate-04 / cert-07）。

## 6. 复跑方式

```powershell
# 全量（约 30 秒）
.\\venv\\Scripts\\python.exe scripts\\kb_eval.py --no-rerank

# 与基线对比，recall@5 掉超过 3pt 会打 GATE FAIL
.\\venv\\Scripts\\python.exe scripts\\kb_eval.py --no-rerank --compare docs/kb_eval_baseline.json

# 单主题 / 冒烟
.\\venv\\Scripts\\python.exe scripts\\kb_eval.py --no-rerank --topic NFC
.\\venv\\Scripts\\python.exe scripts\\kb_eval.py --no-rerank --limit 5

# 端到端（含 rerank，慢）
.\\venv\\Scripts\\python.exe scripts\\kb_eval.py --limit 10
```