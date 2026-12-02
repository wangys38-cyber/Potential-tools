# 可靠性演练记录（v11.1.0）

## 2026-12-03 01:37 杀应用进程

- 操作：`Stop-Process -Id 36240`（`pythonw app.py`）
- 守护：watchdog PID 4280（由计划任务 `PotentialToolsServer` 登录触发启动）
- 结果：≤90 秒恢复，`/health` 200，`version=11.1.0`，`boot_seconds=2`，`knowledge=ready`
- 实际：01:37:10 杀进程，观测到新实例时 `uptime=52`，约 38 秒完成重启

## 2026-12-03 01:39 杀守护进程

- 操作：`Stop-Process -Id 4280`（`powershell watchdog.ps1`）
- 结果：01:40:34 新 watchdog PID 36468 被应用侧反向守护拉起，间隔约 100 秒
- 应用全程可用：`version=11.1.0`

## 2026-12-03 01:41 冷启动测量

- 操作：01:40:55.795 杀 `pythonw`
- 结果：01:41:18.1 `/health` 200，总耗时 22.3 秒（含 watchdog 巡检与健康阈值）
- 进程自记 `boot_seconds=2.1`，`components.knowledge=loading` → 端口先监听、模型后台预热
- 预热完成后（约 60 秒）`knowledge=ready`

## 结论

- 应用被杀：≤90 秒恢复（目标 ≤5 分钟）
- 守护被杀：≤100 秒恢复（目标 ≤5 分钟）
- 冷启动：≤23 秒（目标 ≤20 秒端口就绪；进程自记 2.1 秒）

## V12 发版演练（2026-12-03）

- 发布流水线：`release.ps1` 校验 `version.py` / `CHANGELOG.md` 均为 12.0.0，全量 316 用例通过，产出 `releases/Potential-tools-12.0.0.zip`（3.62 MB，SHA256 `87f4b9e3…bfff9`），tag `v12.0.0` 指向 `6b3f5ba`。
- 回滚演练：12.0.0 → 11.1.0（`-ExpectedTag v11.1.0`），数据自动备份 + 代码快照，健康校验 `version=11.1.0`，耗时 **40.9 秒**。
- 升级演练：11.1.0 → 12.0.0（`-ExpectedTag v12.0.0`），健康校验 `version=12.0.0 boot_seconds=2.9`，耗时 **42.9 秒**。
- 部署干跑：`deploy_local.ps1 -DryRun -ExpectedTag v12.0.0` 输出 `version check passed, no files changed`。
- 跨用户隔离：`test_task_ownership.py` 13 例覆盖列表过滤、四类写操作 403、字段剔除与审计；`test_notify_config.py` 9 例覆盖 409 与放行标记。

## 已知限制

计划任务“每 5 分钟重复触发”因当前会话未提权无法写入（`Set-ScheduledTask` 返回“拒绝访问”），现采用“登录触发 + 应用/守护互保”等效方案。如需系统级 5 分钟兜底，需以管理员身份执行一次：

```powershell
$t = Get-ScheduledTask -TaskName 'PotentialToolsServer'
$t.Triggers[0].Repetition.Interval = 'PT5M'
$t.Triggers[0].Repetition.Duration = 'P3650D'
Set-ScheduledTask -TaskName 'PotentialToolsServer' -Trigger $t.Triggers
```
