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

## 已知限制

计划任务“每 5 分钟重复触发”因当前会话未提权无法写入（`Set-ScheduledTask` 返回“拒绝访问”），现采用“登录触发 + 应用/守护互保”等效方案。如需系统级 5 分钟兜底，需以管理员身份执行一次：

```powershell
$t = Get-ScheduledTask -TaskName 'PotentialToolsServer'
$t.Triggers[0].Repetition.Interval = 'PT5M'
$t.Triggers[0].Repetition.Duration = 'P3650D'
Set-ScheduledTask -TaskName 'PotentialToolsServer' -Trigger $t.Triggers
```
