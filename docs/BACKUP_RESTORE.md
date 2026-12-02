# 备份与恢复（v11.1.0）

## 备份内容

`backup_scheduler.py` 每日 02:00 备份 11 张核心表。v11.1.0 起附加：

- `data/scheduler/tasks.json`、`logs.json` 原文，恢复后任务列表与执行历史可直接使用；
- `uploads` 文件清单（相对路径 / 大小 / mtime，不内嵌文件内容）；
- 备份使用 Fernet 加密（`crypto_utils`），密钥来自 `ENCRYPTION_KEY`。

## 恢复命令

```powershell
.\scripts\restore_backup.ps1 -Backup backups\backup_20261203_014524.json -Target D:\_pt_restore
```

流程：解密 → 从生产库复制表结构到目标库（`sqlite3.backup`）→ 覆盖备份中的表数据 → 写回调度 JSON → `PRAGMA integrity_check`。目标目录不能是生产目录，生产库只读。

## 演练记录

- 日期：2026-12-03 01:45
- 备份文件：`backup_20261203_014524.json`（30 条记录 / 11 张表）
- 目标目录：`D:\_pt_restore`
- 恢复结果：30 条记录、`tasks.json` + `logs.json`、用户 1 个、`integrity_check=ok`
- 应用验证：以 `DB_DIR=D:\_pt_restore\data` 加载应用，`/health` 200（`version=11.1.0`、`database=ok`）、`/login` 200、`/scheduler` 200
- 生产库未被修改
- 说明：本次未启动独立端口实例（使用 Flask test client），避免与生产实例的单实例锁冲突；如需完整端到端演练，可复制项目到临时目录并以 `PORT=5005` 启动
