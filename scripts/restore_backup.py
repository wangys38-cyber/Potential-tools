# -*- coding: utf-8 -*-
"""从加密备份恢复到指定目录（绝不覆盖生产库）。

用法：
    python scripts/restore_backup.py --backup backups/backup_20261203_020000.json --target D:\\_pt_restore
可选：
    --db data/users.db   指定用于复制表结构的生产库（默认自动查找）
"""
import argparse
import json
import os
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def _load_backup(path):
    with open(path, 'r', encoding='utf-8') as f:
        text = f.read()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    import crypto_utils
    return json.loads(crypto_utils.decrypt(text))


def _copy_schema(source_db, target_db):
    os.makedirs(os.path.dirname(target_db), exist_ok=True)
    src = sqlite3.connect(source_db)
    dst = sqlite3.connect(target_db)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def _restore_tables(target_db, tables):
    conn = sqlite3.connect(target_db)
    restored = {}
    try:
        for table, rows in tables.items():
            if not rows:
                restored[table] = 0
                continue
            existing = {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}
            if not existing:
                restored[table] = 0
                continue
            columns = [c for c in rows[0].keys() if c in existing]
            if not columns:
                restored[table] = 0
                continue
            sql = 'INSERT INTO "{}" ({}) VALUES ({})'.format(
                table,
                ','.join('"' + c + '"' for c in columns),
                ','.join('?' for _ in columns),
            )
            conn.execute(f'DELETE FROM "{table}"')
            conn.executemany(sql, [tuple(row.get(c) for c in columns) for row in rows])
            restored[table] = len(rows)
        conn.commit()
    finally:
        conn.close()
    return restored


def _restore_files(payload, target_dir):
    files = payload.get('files') or {}
    folder = os.path.join(target_dir, 'data', 'scheduler')
    os.makedirs(folder, exist_ok=True)
    written = []
    for name, content in files.items():
        path = os.path.join(folder, name)
        with open(path, 'w', encoding='utf-8') as f:
            f.write(content)
        written.append(name)
    return written


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--backup', required=True)
    parser.add_argument('--target', required=True)
    parser.add_argument('--db', default=os.path.join(ROOT, 'data', 'users.db'))
    args = parser.parse_args()

    if not os.path.isfile(args.backup):
        print(f'备份文件不存在: {args.backup}')
        return 2
    if not os.path.isfile(args.db):
        print(f'生产库不存在，无法复制表结构: {args.db}')
        return 2

    target = os.path.abspath(args.target)
    if os.path.abspath(target) == os.path.abspath(ROOT):
        print('拒绝恢复：目标不能是生产目录')
        return 2
    if os.path.isdir(target) and os.listdir(target):
        # 允许重复演练：只清理本脚本生成的文件，不做递归删除
        print(f'目标目录非空，将复用: {target}')

    payload = _load_backup(args.backup)
    target_db = os.path.join(target, 'data', 'users.db')
    _copy_schema(args.db, target_db)

    restored = _restore_tables(target_db, payload.get('tables') or {})
    written = _restore_files(payload, target)

    conn = sqlite3.connect(target_db)
    try:
        integrity = conn.execute('PRAGMA integrity_check').fetchone()[0]
        users = conn.execute('SELECT COUNT(*) FROM users').fetchone()[0]
    finally:
        conn.close()

    print('恢复完成:', target)
    print('  表记录:', sum(restored.values()), '条 /', len(restored), '张表')
    print('  调度文件:', ', '.join(written) if written else '（备份中无）')
    print('  用户数:', users)
    print('  integrity_check:', integrity)
    return 0 if integrity == 'ok' else 1


if __name__ == '__main__':
    raise SystemExit(main())
