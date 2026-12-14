# Potential-tools 12.0 迭代方案 — 可观测、可问责、可追溯

计划发布：2027-01-15
实施状态：**已完成**（2026-12-03，v12.0.0；316 tests / 0 failed / 1 skipped）
基线：v11.1.0（267 tests / 0 failed / 1 skipped，`/health` 200，冷启动 `boot_seconds≈2s`）

## 一、为什么现在做 V12

11.1 把“跑得住、送得到”补齐了：应用与 watchdog 互保（杀进程 22 秒恢复）、通知补发、AI 能力注册表、本地升级/恢复脚本。但上线后的真实状态暴露了另一类问题：**系统能跑，但出事时说不清、拦不住、追不回**。

1. **没有版本控制**：`D:\Potential-tools` 目录里有 `.gitignore`、`.github/workflows/ci.yml`，却没有 `.git`。当前 267 个用例、几十个改动只能靠目录快照，任何一次误删/误改都无法 diff、无法回滚、无法定位“哪一版开始坏的”。
2. **任务没有归属**：`data/scheduler/tasks.json` 的字段里没有 `owner_id`；`routes/scheduler.py` 的 run/edit/delete/resend 全部不校验用户。第二个账号登录后可以看见、修改、删除、补发别人的日报任务。
3. **通知链路仍未闭环**：SMTP 至今未配置，日报执行成功但邮件发不出；11.1 的“补发”按钮只在有 `failed` 记录时出现，而新建任务时并不拦“没配邮箱”。
4. **没有运行指标**：任务成功率、连续失败、慢请求、重启次数分散在 `logs/*`，只能靠人翻日志；失败 Top 任务、P95 响应时间都没有入口。
5. **AI 只有单点**：`call_ai` 遇 5xx/超时只重试同一个供应商；没有备用 Key 切换，也没有 token/延迟统计，换 Key 或供应商抖动时只能人工改配置。

一句话：11.1 让系统**不倒**，12.0 要让问题**看得见、找得到人、退得回**。

## 二、主题与取舍

**主题：Observable & Accountable。**

四条约束：

1. **每次改动都有版本**：代码进 Git、发布打 tag、升级可校验。
2. **每个任务都有主人**：任务归属、操作审计、跨用户不可见。
3. **每个失败都有入口**：配置缺失提前拦、运行指标可查、失败可补发。
4. **每个供应商都可替换**：主供应商故障自动切备用，用量可核对。

**取舍**：本版做工程基座、归属与审计、通知闭环、可观测性、AI 降级、数据质量门；不做 UI 改版、SSO、多租户、新数据源。

## 三、范围与优先级

### P0-1 Git 基线、CI 与发布流水线（2 天）

**现状**：`.github/workflows/ci.yml` 已写好（py_compile、版本单源、密钥扫描、pytest），但仓库未初始化；发版靠 `deploy_local.ps1` 手工指向目录/zip，没有 tag 校验。

**改动**：

- `git init`，首次提交前执行 `python scripts/scan_secrets.py --all`，确认 `.gitignore` 覆盖 `data/`、`logs/`、`backups/`、`releases/`、`uploads/`、`pdfs/`、`venv/`、`.env`。
- 首次提交并打 `v11.1.0` 标签，作为 12.0 的对照基线。
- 新增 `scripts/release.ps1`：
  1. 校验 `version.py` 的 `APP_VERSION` 与 `CHANGELOG.md` 顶部版本一致；
  2. 跑 `pytest tests -q` 与 `python -m compileall`；
  3. 生成 `releases/Potential-tools-<version>.zip`（排除运行数据）；
  4. `git tag v<version>`，输出校验和。
- `deploy_local.ps1` 增加 `-ExpectedTag`：源包缺少 `version.py` 或版本不符直接中止。
- CI 增加 `ruff check`（`requirements-dev.txt` 已含 ruff），失败不阻断发布但记录。

**验收**：

- 在新目录 `git clone` 后 `pytest tests -q` 全绿（依赖 `tests/fixtures` 补种）；
- `git tag --list` 含 `v11.1.0`，`release.ps1` 生成的 zip 能被 `deploy_local.ps1 -DryRun` 通过；
- CI 在 push 后 5 分钟内完成 lint + test。

**风险**：首提交误带数据或密钥 → 先跑密钥扫描，`.gitignore` 逐项人工确认；历史 zip 不进 Git。

---

### P0-2 任务归属、隔离与操作审计（3 天）

**现状**：任务字段无 `owner_id`；`get_task`/`update_task`/`delete_task` 不校验用户；`audit_logs` 表存在，但定时任务的增删改没有写审计。

**改动**：

- `services/scheduler.py`：
  - `create_task` 写入 `owner_id`（当前登录用户，缺省 1）；
  - 新增 `_task_owner(task)` 与 `_can_manage(task, user)`，`role=admin` 可管理全部；
  - `list_tasks(user_id=None)` 按 owner 过滤，管理页传当前用户；
  - `run_task_once` / `update_task` / `delete_task` / `resend_notifications` 增加 owner 校验，越权返回 403。
- 迁移：模块加载时执行 `_migrate_task_owners()`，给缺字段的任务补 `owner_id=1`，只写一次并记录日志。
- `routes/scheduler.py`：所有写操作从 `auth.get_current_user()` 取用户；越权返回 `{'status':'error','error':'无权操作该任务'}`。
- 审计：任务创建/修改/删除/手动执行/补发写 `db.add_audit_log`，action 形如 `scheduler.task.resend`，details 记通道与结果。

**验收**：

- 建两个账号 A/B：A 的任务在 B 的任务列表不可见；B 对 A 的 run/edit/delete/resend 均 403；
- 现有 `task_1796210585472` 迁移后仍可见、可执行；
- `audit_logs` 能查到每次补发/执行的用户、时间、结果。

**风险**：单人使用时不能因归属改造出现“任务消失” → 迁移默认 owner=1，先跑一次 dry-run 统计；`ALLOW_GUEST` 场景只读。

---

### P0-3 通知配置前置校验与补发入口（2 天）

**现状**：SMTP 与飞书都未配置；任务仍可保存，执行后落到“部分成功”；补发按钮只在 `deliveries.email.state=failed` 时出现，配置缺失没有引导。

**改动**：

- 新增 `services/notify_config.py`：
  - `email_status()`：读 `smtp_mail_config`，返回 `configured/missing/reason`；
  - `feishu_status(task)`：任务级 webhook 或全局 `feishu_bot_config`；
  - `check_task_delivery(task)`：返回 `{'email': ..., 'feishu': ...}`。
- `POST /api/scheduler/tasks` 保存前校验：
  - 配了收件人但 SMTP 未配置 → 409，`data.missing=['smtp']`，提示“先配置邮箱或选择暂不发送”；
  - 开了飞书但无 webhook → 409，`missing=['feishu']`；
  - 请求带 `allow_unconfigured=true` 时允许保存，任务标记 `delivery_blocked`。
- 前端新建/编辑表单：409 时弹出“去配置”按钮，跳 `/settings#sec-smtp`、`/settings#sec-feishu`。
- 任务列表：`delivery_blocked` 的任务显示“未配置通知”标签，点击直达设置；补发按钮在无产物/未配置时给明确文案。
- 复用现有 `/api/settings/smtp` 的“测试连接”，补一条“发送测试邮件到当前收件人”。

**验收**：

- SMTP 未配置时保存带收件人的任务 → 被拦并跳转；配置后保存成功；
- 配置后执行一次日报 → 补发邮件成功收到，且笔记不新增；
- 飞书未配置时任务明确提示，不产生“部分成功”歧义。

**风险**：不要阻断“先建任务、后配邮箱” → `allow_unconfigured` 保留；测试邮件只发给任务收件人，不群发。

---

### P1-1 运行可观测性：任务与接口健康页（3 天）

**现状**：`/health`、`/api/system-info`、`logs/app.log`（JSON 行含 `duration_ms`）、`logs/watchdog.log`、任务 `logs.json` 各自独立，没有聚合。

**改动**：

- 新增 `services/observability.py`（只读聚合，1 分钟缓存）：
  - 任务：近 N 天成功率、平均耗时、连续失败 Top3、下次执行；
  - 接口：`app.log` 解析 `duration_ms`，给出 P50/P95 与慢接口 Top5；
  - 进程：uptime、内存、重启次数（watchdog.log 计数）；
  - 通知：近 7 天邮件/飞书成功/失败数。
- 新增 `GET /api/system/metrics?days=7`，返回上述结构；`/dashboard` 增“运行健康”卡片（成功率、失败 Top、P95、最近重启）。
- 可选：每日 09:00 把摘要推到飞书（复用 `feishu_status`，开关默认关）。

**验收**：

- 指标与 `logs.json` 手工抽样一致（取最近 10 条比对成功率）；
- 页面加载 <200ms，接口不扫全量日志（按天分片/缓存）；
- 连续失败任务在卡片中标红。

**风险**：`app.log` 可能很大 → 只读最近 N 天并按行流式解析；聚合失败不影响主服务。

---

### P1-2 AI 多供应商降级与用量观测（3 天）

**现状**：`services/ai/capabilities.py` 只有单供应商；`call_ai`/`call_ai_stream` 对 5xx/超时只重试；没有 token/延迟统计。

**改动**：

- `capabilities.py` 增加 `resolve_chain(config)`：主供应商 + 备用（来源优先级：设置页 `ai_fallback` > 环境变量 `AI_FALLBACK_BASE_URL/KEY/MODEL` > 无）。
- `ai_utils` 抽出 `_post_chat(base_url, key, model, ...)`，在以下错误时切换备用一次：连接超时、5xx、429、额度不足；400 仍走温度修正，不切供应商。
- 流式：仅在未收到首字节前允许切换；已开始输出则报错，不重放。
- 用量：`data/ai_usage.jsonl` 每行记 `ts/provider/model/prompt_tokens/completion_tokens/latency_ms/ok/fallback`；设置页“AI 用量（近 7 天）”。
- 设置页新增备用配置区（base_url/key/model），保存走 `db` 配置并加密 key。

**验收**：

- 主 Key 置空 → 自动切备用，`/api/ai-test` 200 且回复正常；
- 无备用时行为与 12.0 前一致；
- 用量行数与实际调用一致，`fallback=true` 可统计。

**风险**：备用供应商模型能力不同 → 只在明确可重试错误切换；切换后记录并在页面提示“本次由备用供应商响应”。

---

### P1-3 数据质量门与报告可信度（2 天）

**现状**：`tests/test_snapshot_contract.py` 覆盖快照契约，但日报/周报生成前没有运行时校验；缺字段时静默降级。

**改动**：

- 新增 `services/data_quality.py::check_snapshot(snap)`，检查：
  - `generated_at` 新鲜度（超过 `snapshot_age_hours` 标 stale）；
  - `stats.total` 与 `modules` 未解决合计是否一致；
  - `bc_unresolved` 与 `blockers` 列表长度是否一致；
  - 模块 `fail/pass` 合计与 `stats.fail/pass`；
  - 关键字段缺失率（`key/title/status/module/assignee`）。
- 日报/周报生成前调用，结果写入报告元数据 `quality`；不通过时报告顶部加一行“数据待核验（N 项）”，附缺口清单，不阻断生成。
- 新增 `GET /api/report/quality?project_key=` 返回最近一次检查结果；项目状态页展示“数据质量”小标签。

**验收**：

- 构造缺 `assignee`/总数不一致的快照 → 报告顶部标注，页面可查；
- 正常快照零误报；
- 质量检查耗时 <100ms，不影响日报 5–10 分钟主流程。

**风险**：只标注不阻断，避免把“可出报告”变成“不能出报告”。

---

### P2 顺延项（不进 12.0）

- 移动端 PWA 离线缓存与系统推送；
- 知识库 RAG 评估集（召回命中率、引用准确率）；
- 计划生成器截图识别写入 `doneDate`；
- SSO / 多租户 / 细粒度角色；
- AI 成本预算与配额（按项目/按用户）。

## 四、统一验收口径

1. `pytest tests -q` 全绿，基线 267 → ≥300；新增 `test_task_ownership`、`test_notify_config`、`test_observability`、`test_ai_fallback`、`test_data_quality`。
2. `git tag v11.1.0` 存在，`release.ps1` 产出的 zip 可被 `deploy_local.ps1 -DryRun` 校验。
3. 双用户演练：A 的任务对 B 不可见，B 的四类写操作全部 403。
4. 通知演练：未配置保存被拦 → 配置 SMTP → 执行 → 补发成功，笔记数不变。
5. 指标页：成功率/失败 Top/P95 与日志抽样一致。
6. AI 降级：主 Key 失效自动切备用，`/api/ai-test` 200；用量记录可查。
7. 质量门：缺字段快照生成报告带“数据待核验”，正常快照无误报。
8. 升级与回滚各 1 次（补 11.1 未演练项），均 ≤90 秒恢复，`/health` 200。
9. 版本 `12.0.0`，CHANGELOG / README / ROADMAP 同号。

## 五、排期

| 时间 | 内容 | 产出 |
|---|---|---|
| 12-19 ~ 12-22 | Git 基线、CI 真实运行、`release.ps1` | 可追溯的版本基线 |
| 12-23 ~ 12-29 | 任务归属、隔离、审计；通知配置前置校验 | 多用户可用、通知闭环 |
| 12-30 ~ 01-05 | 运行指标页；AI 备用供应商与用量 | 可观测、可切换 |
| 01-06 ~ 01-12 | 数据质量门；全量回归与用例补齐 | 报告可信度 |
| 01-13 ~ 01-15 | 双用户/断网/回滚演练，发版 `12.0.0` | 发布包与演练记录 |

预留 2 天缓冲；P1-2 若延期，先发 P0 三项 + 可观测性，AI 降级顺延 12.0.1。

## 六、风险

- **Git 首提交带数据**：先跑 `scripts/scan_secrets.py --all`，`.gitignore` 逐项确认；data/logs/backups 永不入库。
- **归属改造让现有任务“消失”**：迁移默认 `owner_id=1`，上线前 dry-run 统计任务数。
- **通知前置校验挡住正常保存**：保留 `allow_unconfigured`，只拦“明确要发但没配置”的组合。
- **指标聚合拖慢页面**：只读最近 N 天、1 分钟缓存、失败降级为空数据。
- **AI 降级引入不可预期输出**：只在超时/5xx/额度错误切换，最多 1 次，页面明示。
- **质量门误报**：先用最近 7 天真实快照回归，阈值可配置，只标注不阻断。

## 七、明确不做

- 不重做仪表盘/项目工作台视觉；
- 不做 SSO、多租户、细粒度权限；
- 不新增 Jira/OneDrive 之外的数据源；
- 不做计划截图识别与自动写 `doneDate`；
- 不做自动修改 CR、自动关闭行动项；
- 不引入 Prometheus/Grafana 等外部监控栈。
