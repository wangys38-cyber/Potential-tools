# -*- coding: utf-8 -*-
"""阶段门禁台账：把「这个 NPI 阶段到底过没过」落成可追溯的记录。

两张表分工：
- project_gate_item    这一关有哪些准入项（从模板初始化，可按项目改）
- project_gate_signoff 谁在什么时候、基于什么证据确认了这一项（只追加，不改历史）

自动项（Blocker=0、FAIL 模块=0、外协交付）由代码按快照算；算不出来的、
以及"评审结论""认证材料"这类判断项，必须有人签核才算 met。
"""
import time

from sqlalchemy import text

from .base import engine

_CREATE_ITEM = """
CREATE TABLE IF NOT EXISTS project_gate_item (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_key TEXT NOT NULL,
    phase TEXT NOT NULL,
    item_key TEXT NOT NULL,
    title TEXT NOT NULL,
    kind TEXT DEFAULT 'metric',
    metric TEXT DEFAULT '',
    threshold REAL DEFAULT 0,
    owner_role TEXT DEFAULT '',
    required INTEGER DEFAULT 1,
    active INTEGER DEFAULT 1,
    note TEXT DEFAULT '',
    created_at REAL DEFAULT 0,
    updated_at REAL DEFAULT 0,
    UNIQUE(project_key, phase, item_key)
)
"""

_CREATE_SIGNOFF = """
CREATE TABLE IF NOT EXISTS project_gate_signoff (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_key TEXT NOT NULL,
    phase TEXT NOT NULL,
    item_key TEXT NOT NULL,
    status TEXT DEFAULT 'met',
    signed_by TEXT DEFAULT '',
    signed_at REAL DEFAULT 0,
    evidence_text TEXT DEFAULT '',
    evidence_ref TEXT DEFAULT '',
    note TEXT DEFAULT ''
)
"""

_INDEX_ITEM = ("CREATE INDEX IF NOT EXISTS idx_gate_item_project "
               "ON project_gate_item(project_key, phase, active)")
_INDEX_SIGN = ("CREATE INDEX IF NOT EXISTS idx_gate_sign_project "
               "ON project_gate_signoff(project_key, phase, item_key, signed_at)")


def _ensure_tables():
    with engine.begin() as conn:
        conn.execute(text(_CREATE_ITEM))
        conn.execute(text(_CREATE_SIGNOFF))
        conn.execute(text(_INDEX_ITEM))
        conn.execute(text(_INDEX_SIGN))


def _row(row):
    return {k: row._mapping[k] for k in row._mapping.keys()}


def list_items(project_key, phase=None):
    _ensure_tables()
    sql = "SELECT * FROM project_gate_item WHERE project_key = :k AND active = 1"
    params = {'k': str(project_key or '').upper()}
    if phase:
        sql += " AND phase = :p"
        params['p'] = str(phase)
    sql += " ORDER BY phase, id"
    with engine.begin() as conn:
        rows = conn.execute(text(sql), params).fetchall()
    return [_row(r) for r in rows]


def upsert_item(project_key, phase, payload):
    """按 (project_key, phase, item_key) 唯一；用于模板初始化与人工调整。"""
    _ensure_tables()
    key = str(project_key or '').upper()
    phase = str(phase or '').strip()
    item_key = str(payload.get('item_key') or '').strip()
    if not key or not phase or not item_key:
        raise ValueError('project_key / phase / item_key 必填')
    now = time.time()
    data = {
        'k': key, 'p': phase, 'ik': item_key,
        'title': str(payload.get('title') or item_key),
        'kind': str(payload.get('kind') or 'metric'),
        'metric': str(payload.get('metric') or ''),
        'threshold': float(payload.get('threshold') or 0),
        'owner_role': str(payload.get('owner_role') or ''),
        'required': 1 if payload.get('required', True) else 0,
        'note': str(payload.get('note') or ''),
        'now': now,
    }
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO project_gate_item "
            "(project_key, phase, item_key, title, kind, metric, threshold, "
            " owner_role, required, active, note, created_at, updated_at) "
            "VALUES (:k, :p, :ik, :title, :kind, :metric, :threshold, "
            " :owner_role, :required, 1, :note, :now, :now) "
            "ON CONFLICT(project_key, phase, item_key) DO UPDATE SET "
            " title=excluded.title, kind=excluded.kind, metric=excluded.metric, "
            " threshold=excluded.threshold, owner_role=excluded.owner_role, "
            " required=excluded.required, active=1, note=excluded.note, "
            " updated_at=excluded.updated_at"
        ), data)
        row = conn.execute(text(
            "SELECT * FROM project_gate_item WHERE project_key = :k AND phase = :p "
            "AND item_key = :ik"), {'k': key, 'p': phase, 'ik': item_key}).fetchone()
    return _row(row) if row else None


def add_signoff(project_key, phase, item_key, status, signed_by,
                evidence_text='', evidence_ref='', note=''):
    _ensure_tables()
    data = {
        'k': str(project_key or '').upper(), 'p': str(phase or ''), 'ik': str(item_key or ''),
        'status': str(status or 'met'), 'by': str(signed_by or ''),
        'at': time.time(), 'et': str(evidence_text or '')[:500],
        'er': str(evidence_ref or '')[:300], 'note': str(note or '')[:500],
    }
    with engine.begin() as conn:
        conn.execute(text(
            "INSERT INTO project_gate_signoff "
            "(project_key, phase, item_key, status, signed_by, signed_at, "
            " evidence_text, evidence_ref, note) "
            "VALUES (:k, :p, :ik, :status, :by, :at, :et, :er, :note)"
        ), data)
        row = conn.execute(text(
            "SELECT * FROM project_gate_signoff WHERE project_key = :k AND phase = :p "
            "AND item_key = :ik ORDER BY signed_at DESC, id DESC LIMIT 1"
        ), {'k': data['k'], 'p': data['p'], 'ik': data['ik']}).fetchone()
    return _row(row) if row else None


def latest_signoffs(project_key, phase=None):
    """每个准入项取最新一条签核，返回 {item_key: row}。"""
    _ensure_tables()
    sql = ("SELECT s.* FROM project_gate_signoff s "
           "JOIN (SELECT phase, item_key, MAX(id) AS mid FROM project_gate_signoff "
           "      WHERE project_key = :k GROUP BY phase, item_key) t "
           "  ON s.id = t.mid WHERE s.project_key = :k")
    params = {'k': str(project_key or '').upper()}
    if phase:
        sql += " AND s.phase = :p"
        params['p'] = str(phase)
    with engine.begin() as conn:
        rows = conn.execute(text(sql), params).fetchall()
    return {r._mapping['item_key']: _row(r) for r in rows}


def signoff_history(project_key, phase, item_key, limit=20):
    _ensure_tables()
    with engine.begin() as conn:
        rows = conn.execute(text(
            "SELECT * FROM project_gate_signoff WHERE project_key = :k AND phase = :p "
            "AND item_key = :ik ORDER BY signed_at DESC, id DESC LIMIT :n"
        ), {'k': str(project_key or '').upper(), 'p': phase, 'ik': item_key,
            'n': int(limit)}).fetchall()
    return [_row(r) for r in rows]


def list_signoffs(project_key=None, since_ts=0):
    """按项目（或全部）取签核记录，供成效统计使用。"""
    _ensure_tables()
    sql = "SELECT * FROM project_gate_signoff WHERE signed_at >= :ts"
    params = {'ts': float(since_ts or 0)}
    key = str(project_key or '').strip().upper()
    if key:
        sql += " AND project_key = :k"
        params['k'] = key
    sql += " ORDER BY signed_at ASC"
    with engine.begin() as conn:
        rows = conn.execute(text(sql), params).fetchall()
    return [_row(r) for r in rows]