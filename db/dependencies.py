# -*- coding: utf-8 -*-
"""外部依赖台账：把「谁的交付在压着我们的 Gate」记下来并算出滑动。

日报原来只知道「CP0 逾期 5 天」，不知道是因为 Cloud IDP 没给环境、Fidesmo SDK
没交付，还是 ODM 固件包没到。这张表补的就是因果：

    promised     对方承诺交付日
    needed_by    我最晚必须拿到它的日期（late start）
    blocks_gate  它压着哪个 Gate

一旦 today > needed_by 仍未交付，Gate 就已经在滑，滑期 = today - needed_by。
"""
import time

from sqlalchemy import text

from .base import engine


_CREATE = """
CREATE TABLE IF NOT EXISTS project_dependency (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_key TEXT NOT NULL,
    name TEXT NOT NULL,
    provider TEXT DEFAULT '',
    kind TEXT DEFAULT 'external',
    promised TEXT DEFAULT '',
    needed_by TEXT DEFAULT '',
    status TEXT DEFAULT 'pending',
    blocks_gate TEXT DEFAULT '',
    owner TEXT DEFAULT '',
    note TEXT DEFAULT '',
    created_at REAL DEFAULT 0,
    updated_at REAL DEFAULT 0,
    UNIQUE(project_key, name)
)
"""

_INDEX = ("CREATE INDEX IF NOT EXISTS idx_dependency_project "
          "ON project_dependency(project_key, status, needed_by)")

OPEN_STATUS = ('pending', 'blocked', 'in_progress')


def _ensure_tables():
    with engine.begin() as conn:
        conn.execute(text(_CREATE))
        conn.execute(text(_INDEX))


def _row_to_dict(row):
    return {k: row._mapping[k] for k in row._mapping.keys()}


def list_items(project_key, include_closed=False):
    _ensure_tables()
    sql = "SELECT * FROM project_dependency WHERE project_key = :k"
    if not include_closed:
        sql += " AND status NOT IN ('delivered', 'accepted', 'cancelled')"
    sql += " ORDER BY CASE WHEN needed_by = '' THEN 1 ELSE 0 END, needed_by, id"
    with engine.begin() as conn:
        rows = conn.execute(text(sql), {'k': str(project_key or '').upper()}).fetchall()
    return [_row_to_dict(r) for r in rows]


def upsert(project_key, payload):
    """按 (project_key, name) 唯一。返回落库后的行。"""
    _ensure_tables()
    key = str(project_key or '').upper()
    name = str(payload.get('name') or '').strip()
    if not key or not name:
        raise ValueError('project_key 与 name 必填')
    now = time.time()
    data = {
        'k': key, 'name': name,
        'provider': str(payload.get('provider') or '').strip(),
        'kind': str(payload.get('kind') or 'external').strip() or 'external',
        'promised': str(payload.get('promised') or '')[:10],
        'needed_by': str(payload.get('needed_by') or '')[:10],
        'status': str(payload.get('status') or 'pending').strip() or 'pending',
        'blocks_gate': str(payload.get('blocks_gate') or '').strip(),
        'owner': str(payload.get('owner') or '').strip(),
        'note': str(payload.get('note') or '').strip(),
        'now': now,
    }
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO project_dependency "
            "(project_key, name, provider, kind, promised, needed_by, status, "
            " blocks_gate, owner, note, created_at, updated_at) "
            "VALUES (:k, :name, :provider, :kind, :promised, :needed_by, :status, "
            " :blocks_gate, :owner, :note, :now, :now) "
            "ON CONFLICT(project_key, name) DO UPDATE SET "
            " provider=excluded.provider, kind=excluded.kind, promised=excluded.promised, "
            " needed_by=excluded.needed_by, status=excluded.status, "
            " blocks_gate=excluded.blocks_gate, owner=excluded.owner, "
            " note=excluded.note, updated_at=excluded.updated_at"
        ), data)
        row = conn.execute(text(
            "SELECT * FROM project_dependency WHERE project_key = :k AND name = :n"
        ), {'k': key, 'n': name}).fetchone()
    return _row_to_dict(row) if row else None


def delete_item(item_id, project_key=None):
    _ensure_tables()
    sql = "DELETE FROM project_dependency WHERE id = :i"
    params = {'i': int(item_id)}
    if project_key:
        sql += " AND project_key = :k"
        params['k'] = str(project_key).upper()
    with engine.begin() as conn:
        res = conn.execute(text(sql), params)
    return res.rowcount or 0