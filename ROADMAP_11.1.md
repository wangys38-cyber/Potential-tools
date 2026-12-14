# Potential-tools 11.1 迭代方案 — 跑得住、送得到、换得掉

计划发布：2026-12-18（v11.1.0 已于 2026-12-03 完成）
基线：v11.0.2（`APP_VERSION=11.0.2`，全量 208 passed，`/health` 200）

## 一、为什么现在做 11.1

11.0 解决了“一个项目一个工作台”，数据层已经能回答“现在怎么样”。但 12 月 2–3 日的两次真实故障说明：**系统能算对，不等于能持续交付**。

1. **守护进程会消失**：12-03 00:59 计划任务 `PotentialToolsServer` 处于 `Ready`，watchdog 进程已不存在，端口 5000 无监听；`LastTaskResult=0xC000013A`（被强制终止）。任务只有“登录时触发”一个触发器，进程一旦被杀就再无第二次拉起，只能人工 `Start-ScheduledTask`。
2. **冷启动接近 100 秒**：00:59:51 拉起 `app.py`，01:01:00 才开始“知识库模型预加载(embedding+reranker)”，01:01:30 才 `/health` 200。这段时间端口不监听，watchdog 会误判“没起来”。
3. **报告生成了，但没送出去**：`task_1796210585472`（Santos 每日日报）执行 `success`，消息里却是 `SMTP未配置，请先在设置中配置邮箱`；`smtp_mail_config`、`feishu_bot_config` 均为空。现在只能看到“部分成功”，没有“配置补齐后补发这一期”的入口，重跑任务会重新生成报告和笔记。
4. **AI 供应商靠静态清单维护**：Kimi 这次同时踩了 `temperature` 硬编码和模型 ID 404 两个坑；`kimi-k2.6` 在当前 Key 下不存在，而清单里还列着它。换一个 Key、换一家供应商，同样的问题会再出现一次。
5. **两套部署在漂移**：本地 `D:\Potential-tools` 是主用，云主机 `9.103.250.244` 仍有一份旧部署（supervisor `potential-tools`），数据与版本都不同步。

**一句话结论**：11.0 把“答案”拼好了，11.1 要让这份答案**按时跑起来、稳定送出去、换供应商不返工**。

## 二、主题与取舍

**主题：Reliable Delivery。**

四条约束：

1. **进程死了能自己回来**：不依赖人工点计划任务，5 分钟内自愈。
2. **端口先可用，重活后加载**：`/health` 先 200，知识库模型后台预热。
3. **发不出去要能补**：通知失败可按通道补发，不重跑任务、不重复写笔记。
4. **供应商是可替换的**：模型清单与温度约束来自服务商真实能力，不靠写死。

**取舍**：本版只做可靠性、通知闭环、部署收敛；不做 UI 改版、权限模型、新数据源、计划截图识别（顺延 11.2）。

## 三、范围与优先级

### P0-1 守护常驻化：进程被杀后 5 分钟内自愈（2 天）

**现状**：计划任务只有 `MSFT_TaskLogonTrigger`，`MultipleInstances=IgnoreNew`，`ExecutionTimeLimit=P3650D`；watchdog 是 `while($true)` 长驻，被杀后无人再拉起。

**改动**：

- 给现有触发器加“重复间隔 5 分钟、持续 10 年”，让计划任务本身成为第二层守护：

```powershell
$t = Get-ScheduledTask -TaskName 'PotentialToolsServer'
$t.Triggers[0].Repetition.Interval  = 'PT5M'
$t.Triggers[0].Repetition.Duration  = 'P3650D'
$t.Triggers[0].Repetition.StopAtDurationEnd = $false
Set-ScheduledTask -TaskName 'PotentialToolsServer' -Trigger $t.Triggers
```

- watchdog 保留现有“30 秒巡检 + 启动窗口内不重复拉起”，增加：
  - 连续 3 次 `GET /health` 失败（约 90 秒）才判定异常，避免冷启动误杀；
  - 重启动作写 `watchdog.log`（时间、旧 PID、原因）；
  - 若已配置飞书机器人，重启成功/失败各推一条（失败不阻断）。
- 依赖已有的单实例锁与端口占用判断，确保重复触发不会起第二个 `app.py`。

**验收**：

- `Stop-Process -Id <pythonw>` 后 ≤5 分钟自动恢复，`/health` 200；
- `Stop-Process` 掉 watchdog 自身后 ≤5 分钟任务重新拉起；
- 连续触发 3 次，进程数始终为 1；
- `watchdog.log` 能看出“谁在什么时候因为什么被重启”。

---

### P0-2 冷启动 ≤20 秒：先绑端口，再预热模型（2 天）

**现状**：启动路径里同步加载 embedding + reranker，占掉约 60–90 秒；端口在模型加载完成后才监听。

**改动**：

- 知识库模型加载改为后台线程（`threading.Thread(daemon=True)`）或首次使用时懒加载：
  - 进程启动 → 注册蓝图 → 绑定端口 → `/health` 立即 200（`knowledge.ready=false`）；
  - 后台预热完成后置 `knowledge.ready=true`。
- `/health` 增加 `components.knowledge = loading | ready | error`，不因 `loading` 返回非 200。
- 知识库相关接口在 `loading` 时返回 503 + `Retry-After: 10`，前端提示“模型加载中，约 30 秒”，不显示“检索失败”。
- 复用现有单实例锁：只有主进程预热，避免重复占内存。

**验收**：

- 从进程启动到 `/health` 200 ≤20 秒（当前 90–100 秒）；
- 预热期间打开 `/dashboard`、`/scheduler` 不报错；
- 首次 KB 查询在 `ready` 后 ≤5 秒返回；
- 冷启动期间 watchdog 不再误判（与 P0-1 的 3 次失败阈值配合）。

---

### P0-3 通知补发与分通道状态（3 天）

**现状**：任务结果只有一句拼接消息和 `partial=True`，看不出“邮件失败还是飞书失败”；配置补齐后无法只补发这一期。

**改动**：

- 执行结果增加结构化字段：

```json
"deliveries": {
  "email":  {"state": "skipped", "reason": "smtp_not_configured"},
  "feishu": {"state": "ok", "message_id": "..."}
}
```

- 新增 `POST /api/scheduler/tasks/<task_id>/resend`：
  - 入参 `{"channels": ["email", "feishu"]}`；
  - 读取该任务**最近一次成功执行**的产物（报告 HTML 或 `notes` 中对应 note），只重发通知；
  - 不重新拉 Jira、不重新生成报告、不新增 note；
  - 复用 `reliability` 的幂等键，但补发使用独立 `resend:<run_id>:<channel>` 键，允许人工重试，不误伤自动去重。
- 前端任务列表与日志抽屉：邮件/飞书各一个小状态点（成功/跳过/失败），失败时出现“补发”按钮；未配置时按钮禁用并跳 `/settings#sec-smtp` / `#sec-feishu`。
- 补发结果写回日志（`resend_history`），保留最近 5 次。

**验收**：

- 在 SMTP 未配置时执行一次日报 → 配好 SMTP → 点“补发邮件”，能收到与当期一致的邮件；
- 补发不产生第二条笔记、不改变 `run_count`；
- 同一期重复点补发有幂等提示，不刷屏；
- 飞书/邮件任意一个失败，不影响另一个的成功记录。

---

### P1-1 AI 能力注册表与动态模型发现（2 天）

**现状**：`ai_utils.get_ai_config` 里有 `kimi-k2.6 → kimi-k3` 的硬编码别名；`bp_ai.py`、`settings.js` 各自维护一份模型清单；`VISION_MODELS_BY_PROVIDER` 没有 moonshot 条目。

**改动**：

- 新增 `services/ai/capabilities.py`：
  - `PROVIDERS = {moonshot: {aliases, temperature, vision, models_fallback}, ...}`；
  - `discover_models(base_url, api_key)`：`GET /models`，6 秒超时，1 小时缓存，失败回退静态清单；
  - `temperature_for(provider, model, requested)`：命中固定温度约束时直接返回允许值，不再靠 400 试错。
- `bp_ai.py::api_ai_models` 改为调用 `capabilities.list_models()`；设置页增加“刷新模型”按钮，强制 `?refresh=1`。
- `get_ai_config` 的别名迁移保留一个版本，改为读注册表，不再散落在函数体里。
- 视觉模型候选补 moonshot，未知供应商才回退当前文本模型。

**验收**：

- 换任意 Key，下拉只显示该 Key 真实可用的模型；
- 设置 `kimi-k3` 时 `temperature=0.1` 不再产生 400；
- 断网/服务商 `/models` 不支持时，5 秒内回退静态清单，页面不卡死；
- 现有 `test_ai_*` 全绿。

---

### P1-2 部署收敛与可回滚升级（2 天）

**现状**：本地与云主机两套在跑；升级靠手工解压，无版本目录与回滚。

**改动**：

- 明确本地 `D:\Potential-tools` 为唯一生产；云主机 `9.103.250.244` 停止 supervisor `potential-tools`（或只保留只读快照），在 `docs/DEPLOYMENT.md` 记一笔“旧环境已下线，不再接收任务”。
- 新增 `scripts/deploy_local.ps1`：
  1. 备份 `data/users.db`、`data/scheduler/*.json` 到 `backups/deploy-<时间戳>/`；
  2. 解压新版本到 `releases/<版本>/`，`venv` 复用；
  3. 切换 `current` 软链/目录指针，重启进程；
  4. 轮询 `/health` 60 秒；
  5. 失败自动切回上一版并重启，输出回滚原因。
- `version.py` 与 `CHANGELOG.md` 由脚本校验一致，不一致直接中止。

**验收**：

- 一条命令完成一次升级，`/health` 200，版本号正确；
- 故意放入一个启动即报错的版本，60 秒内自动回滚，旧版 `/health` 200；
- 备份文件存在且 `sqlite3 integrity_check` 通过。

---

### P1-3 备份可恢复（1 天）

**现状**：`backup_scheduler.py` 每日 02:00 备份核心表，但没有恢复脚本与演练记录。

**改动**：

- 新增 `scripts/restore_backup.ps1 -Backup <file> -Target <dir>`：恢复到指定目录，不覆盖生产库；
- 备份范围补 `data/scheduler/tasks.json`、`logs.json` 与 `uploads` 清单；
- 每月一次恢复演练：恢复到 `D:\_pt_restore`，启动一个临时端口，`/health` 200 后删除；
- 备份文件同步到 OneDrive `Potential-tools-backups`（复用已配置的本地 OneDrive 目录）。

**验收**：

- 从最近备份恢复出的库能登录、能打开任务列表、`/health` 200；
- 演练记录写入 `docs/BACKUP_RESTORE.md`（日期、备份文件、结果）。

---

### P2 顺延项（不进 11.1）

- 计划生成器截图识别写入 `doneDate`（11.0 已明确未纳入）；
- AI 供应商自动降级（主供应商 5xx 时切备用 Key）；
- 通知订阅者管理（多收件人分组、按项目路由）。

## 四、统一验收口径

1. `pytest tests -q` 全绿，基线 208 → ≥218；新增 `test_scheduler_resend`、`test_ai_capabilities`、`test_startup_health`。
2. `/health` 冷启动 ≤20 秒返回 200，`components.knowledge` 有 `loading/ready`。
3. 杀进程演练：`pythonw` 与 watchdog 各杀一次，均 ≤5 分钟自愈。
4. 通知演练：SMTP 未配置 → 执行 → 补配置 → 补发成功，且不产生重复笔记。
5. 供应商演练：换一个无效模型 ID，页面只显示可用模型，`temperature` 不再 400。
6. 升级演练：正常升级 1 次、故障版本回滚 1 次，均 ≤90 秒恢复。
7. 恢复演练：最近备份可启动、可登录、`/health` 200。
8. 版本 `11.1.0`，CHANGELOG / README / ROADMAP 同号。

## 五、排期

| 时间 | 内容 | 产出 |
|---|---|---|
| 12-04 ~ 12-05 | P0-1 守护触发器 + watchdog 阈值调整；P0-2 启动路径拆分设计 | 自愈脚本、启动时序图 |
| 12-06 ~ 12-08 | P0-2 模型后台预热、`/health` 组件状态 | 冷启动 ≤20s |
| 12-09 ~ 12-11 | P0-3 `deliveries` 结构、补发接口与前端 | 通知闭环 |
| 12-12 ~ 12-14 | P1-1 能力注册表、动态模型；P1-2 升级脚本 | 换供应商不返工 |
| 12-15 ~ 12-16 | P1-3 恢复脚本与演练 | 备份可恢复 |
| 12-17 ~ 12-18 | 全量测试、杀进程/断网演练、文档与发版 | `v11.1.0` |

预留 1 天缓冲；P1-1 若延期，先发 P0-1/P0-2/P0-3，AI 能力注册表顺延 11.1.1。

## 六、风险

- **重复触发起多进程**：依赖单实例锁与端口判断，先用 3 次连续触发验证再上线。
- **懒加载影响首查体验**：必须给 `loading` 明确文案与 `Retry-After`，不能让用户看到“检索失败”。
- **补发内容与当期不一致**：补发只读最近一次成功产物，找不到产物时明确报“无可用报告”，不重新生成。
- **云主机下线影响外部入口**：先确认没有其他设备/脚本指向 `9.103.250.244`，再停 supervisor。
- **升级脚本动生产数据**：只备份不迁移；失败回滚不碰 `data/`。
- **能力发现拖慢设置页**：`/models` 超时 6 秒 + 1 小时缓存，页面先用静态清单渲染，刷新按钮才强制请求。

## 七、明确不做

- 不重做设置页/项目工作台视觉；
- 不做权限模型、SSO、多租户；
- 不新增 Jira/OneDrive 之外的数据源；
- 不做计划截图识别与自动写 `doneDate`；
- 不做自动修改 CR、自动关闭行动项。
