# -*- coding: utf-8 -*-
"""行动项 / 承诺追踪（v13.7.0）。

把散在会议纪要、邮件、口语里的「谁 · 什么时候前 · 交什么」收成一张表：
- ``action_items``（与 users.db 同库，``DB_DIR`` 环境变量优先，与 conversation 同口径）；
- 到期/逾期自动判定（overdue / due_soon ≤3 天 / upcoming / no_due）；
- **不自动发邮件**：逾期催办只生成草稿（``reminder_draft``），由用户确认后自己发；
- 早报（``services.morning_brief``）直接引用 ``summary()``。

公开 API::

    add_item / list_items / get_item / update_item / delete_item
    summary(user_id, days=3) -> {'overdue','due_soon','open_no_due','counts'}
    parse_due_date(text, today=None) -> 'YYYY-MM-DD' | ''
    quick_add(user_id, text, today=None) -> dict
    extract_candidates(text, today=None) -> list[dict]
    reminder_draft(items) -> {'subject','body'}
"""
from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import threading
import time
import uuid
from datetime import date, datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional

logger = logging.getLogger(__name__)

_LOCK = threading.RLock()

_SCHED_DAYS = {
    '一': 0, '二': 1, '三': 2, '四': 3, '五': 4, '六': 5, '日': 6, '天': 6,
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS action_items (
    id TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    owner TEXT DEFAULT '',
    project TEXT DEFAULT '',
    due_date TEXT DEFAULT '',
    status TEXT DEFAULT 'open',
    source TEXT DEFAULT 'manual',
    notes TEXT DEFAULT '',
    created_at TEXT,
    updated_at TEXT,
    done_at TEXT
)
"""

STATUS_OPEN = 'open'
STATUS_DONE = 'done'
URGENCY_ORDER = {'overdue': 0, 'due_soon': 1, 'upcoming': 2, 'no_due': 3, 'done': 9}


# ==================== 存储 ====================
def _resolve_db_path() -> str:
    base = (os.environ.get('DB_DIR') or '').strip()
    if not base:
        base = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data')
    return os.path.join(os.path.abspath(base), 'users.db')


def _now_str() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _today(today: Any = None) -> date:
    if isinstance(today, datetime):
        return today.date()
    if isinstance(today, date):
        return today
    if isinstance(today, str) and today.strip():
        try:
            return datetime.strptime(today.strip()[:10], '%Y-%m-%d').date()
        except ValueError:
            pass
    return date.today()


def _connect() -> sqlite3.Connection:
    path = _resolve_db_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute(_SCHEMA)
    return conn


def _parse_iso(s: str) -> Optional[date]:
    try:
        return datetime.strptime((s or '').strip()[:10], '%Y-%m-%d').date()
    except (ValueError, TypeError):
        return None


def _row_to_item(row: Any, today: Optional[date] = None) -> Dict[str, Any]:
    d = dict(row)
    t = _today(today)
    due = _parse_iso(d.get('due_date') or '')
    d['days_left'] = (due - t).days if due else None
    if d.get('status') == STATUS_DONE:
        d['urgency'] = 'done'
    elif due is None:
        d['urgency'] = 'no_due'
    elif d['days_left'] < 0:
        d['urgency'] = 'overdue'
    elif d['days_left'] <= 3:
        d['urgency'] = 'due_soon'
    else:
        d['urgency'] = 'upcoming'
    return d


def _clean_due(value: Any) -> str:
    """校验/规整 due_date：空返回 ''，无法解析返回 ''（不写入垃圾日期）。"""
    raw = str(value or '').strip()
    if not raw:
        return ''
    parsed = _parse_iso(raw)
    if parsed:
        return parsed.strftime('%Y-%m-%d')
    return parse_due_date(raw) or ''


# ==================== CRUD ====================
def add_item(user_id: Any, title: str, owner: str = '', project: str = '',
             due_date: str = '', notes: str = '', source: str = 'manual') -> Optional[Dict[str, Any]]:
    title = str(title or '').strip()
    if not title:
        return None
    now = _now_str()
    item_id = 'ai_' + uuid.uuid4().hex[:10]
    with _LOCK:
        conn = _connect()
        try:
            conn.execute(
                'INSERT INTO action_items (id,user_id,title,owner,project,due_date,status,source,notes,'
                'created_at,updated_at,done_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                (item_id, int(user_id or 1), title[:300], str(owner or '').strip()[:80],
                 str(project or '').strip()[:60], _clean_due(due_date), STATUS_OPEN,
                 str(source or 'manual')[:20], str(notes or '')[:1000], now, now, ''))
            conn.commit()
            row = conn.execute('SELECT * FROM action_items WHERE id=?', (item_id,)).fetchone()
        finally:
            conn.close()
    return _row_to_item(row) if row else None


def get_item(user_id: Any, item_id: str) -> Optional[Dict[str, Any]]:
    conn = _connect()
    try:
        row = conn.execute('SELECT * FROM action_items WHERE id=? AND user_id=?',
                           (item_id, int(user_id or 1))).fetchone()
    finally:
        conn.close()
    return _row_to_item(row) if row else None


def list_items(user_id: Any, status: Optional[str] = None, project: Optional[str] = None,
               owner: Optional[str] = None, include_done: bool = False,
               today: Any = None) -> List[Dict[str, Any]]:
    sql = 'SELECT * FROM action_items WHERE user_id=?'
    args: List[Any] = [int(user_id or 1)]
    if status:
        sql += ' AND status=?'
        args.append(status)
    elif not include_done:
        sql += " AND status!='done'"
    if project:
        sql += ' AND project=?'
        args.append(project)
    if owner:
        sql += ' AND owner=?'
        args.append(owner)
    conn = _connect()
    try:
        rows = conn.execute(sql, args).fetchall()
    finally:
        conn.close()
    items = [_row_to_item(r, today) for r in rows]
    items.sort(key=lambda x: (URGENCY_ORDER.get(x['urgency'], 5),
                              x.get('days_left') if x.get('days_left') is not None else 9999,
                              x.get('due_date') or '9999', x.get('created_at') or ''))
    return items


def update_item(user_id: Any, item_id: str, **fields: Any) -> Optional[Dict[str, Any]]:
    allowed = ('title', 'owner', 'project', 'due_date', 'status', 'notes')
    updates: List[str] = []
    args: List[Any] = []
    for k in allowed:
        if k not in fields:
            continue
        v = fields[k]
        if k == 'title':
            v = str(v or '').strip()[:300]
            if not v:
                continue
        elif k == 'due_date':
            v = _clean_due(v)
        elif k == 'status':
            v = STATUS_DONE if str(v).strip() in ('done', '已完成', '完成', 'closed') else STATUS_OPEN
        else:
            v = str(v or '').strip()[:1000]
        updates.append(f'{k}=?')
        args.append(v)
    if not updates:
        return get_item(user_id, item_id)
    now = _now_str()
    updates.append('updated_at=?')
    args.append(now)
    if 'status' in fields:
        updates.append('done_at=?')
        args.append(now if _clean_status(fields.get('status')) == STATUS_DONE else '')
    args.extend([item_id, int(user_id or 1)])
    with _LOCK:
        conn = _connect()
        try:
            cur = conn.execute(f"UPDATE action_items SET {', '.join(updates)} WHERE id=? AND user_id=?", args)
            conn.commit()
            if not cur.rowcount:
                return None
            row = conn.execute('SELECT * FROM action_items WHERE id=?', (item_id,)).fetchone()
        finally:
            conn.close()
    return _row_to_item(row) if row else None


def _clean_status(value: Any) -> str:
    return STATUS_DONE if str(value or '').strip() in ('done', '已完成', '完成', 'closed') else STATUS_OPEN


def delete_item(user_id: Any, item_id: str) -> bool:
    with _LOCK:
        conn = _connect()
        try:
            cur = conn.execute('DELETE FROM action_items WHERE id=? AND user_id=?',
                               (item_id, int(user_id or 1)))
            conn.commit()
            return bool(cur.rowcount)
        finally:
            conn.close()


def summary(user_id: Any, days: int = 3, today: Any = None) -> Dict[str, Any]:
    """早报/看板用：逾期、即将到期（days 天内）、未闭环总数、无截止日期数、已办数。"""
    t = _today(today)
    items = list_items(user_id, include_done=True, today=t)
    open_items = [x for x in items if x['status'] != STATUS_DONE]
    overdue = [x for x in open_items if x['urgency'] == 'overdue']
    due_soon = [x for x in open_items if x['urgency'] == 'due_soon'
                and (x.get('days_left') is None or x['days_left'] <= days)]
    no_due = [x for x in open_items if not x.get('due_date')]
    done = [x for x in items if x['status'] == STATUS_DONE]
    return {
        'overdue': overdue,
        'due_soon': due_soon,
        'open': len(open_items),
        'open_no_due': len(no_due),
        'done': len(done),
        'counts': {
            'overdue': len(overdue), 'due_soon': len(due_soon),
            'open': len(open_items), 'done': len(done),
        },
    }


# ==================== 自然日期解析 ====================
_FULL_DATE = re.compile(r'(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*[日号]?')
_MONTH_DAY = re.compile(r'(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]?')
_SLASH_MD = re.compile(r'(?<![\d/])(\d{1,2})/(\d{1,2})(?![\d/])')
_WEEKDAY = re.compile(r'(下|本|这)?(?:周|星期)([一二三四五六日天])')
_REL = (('后天', 2), ('明天', 1), ('明日', 1), ('今天', 0), ('今日', 0))


def parse_due_date(text: str, today: Any = None) -> str:
    """从一句话里解析截止日期，返回 YYYY-MM-DD；解析不到返回 ''。"""
    s = str(text or '')
    if not s.strip():
        return ''
    t = _today(today)
    m = _FULL_DATE.search(s)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).strftime('%Y-%m-%d')
        except ValueError:
            return ''
    m = _MONTH_DAY.search(s)
    if m:
        return _resolve_md(int(m.group(1)), int(m.group(2)), t)
    m = _SLASH_MD.search(s)
    if m:
        return _resolve_md(int(m.group(1)), int(m.group(2)), t)
    for word, delta in _REL:
        if word in s:
            return (t + timedelta(days=delta)).strftime('%Y-%m-%d')
    m = _WEEKDAY.search(s)
    if m:
        prefix, wd = m.group(1) or '', m.group(2)
        target = _SCHED_DAYS.get(wd)
        if target is not None:
            if prefix == '下':
                # 「下周五」= 下一周（周一为起点）里的周五
                next_monday = t + timedelta(days=7 - t.weekday())
                return (next_monday + timedelta(days=target)).strftime('%Y-%m-%d')
            ahead = (target - t.weekday()) % 7
            return (t + timedelta(days=ahead)).strftime('%Y-%m-%d')
    return ''


def _resolve_md(month: int, day: int, t: date) -> str:
    try:
        cand = date(t.year, month, day)
    except ValueError:
        return ''
    # 没写年份且已经过去半年以上 → 视为明年（如 12 月写「1月22日」）
    if (t - cand).days > 180:
        cand = date(t.year + 1, month, day)
    return cand.strftime('%Y-%m-%d')


_OWNER_AT = re.compile(r'@([A-Za-z0-9_\u4e00-\u9fa5]{1,12})')
_OWNER_PREFIX = re.compile(r'^\s*(?:[-*•\d.、]+\s*)?(?:负责人|owner|Owner)\s*[:：]\s*([^\s,，;；]{1,12})')


def _clean_title(line: str) -> str:
    s = re.sub(r'^\s*(?:[-*•]+|\d+[.、)])\s*', '', str(line or '').strip())
    s = _FULL_DATE.sub('', s)
    s = _MONTH_DAY.sub('', s)
    s = _SLASH_MD.sub('', s)
    s = _WEEKDAY.sub('', s)
    for w, _ in _REL:
        s = s.replace(w, '')
    s = re.sub(r'@[A-Za-z0-9_\u4e00-\u9fa5]{1,12}', '', s)
    s = re.sub(r'(负责人|owner|Owner)\s*[:：]\s*[^\s,，;；]{1,12}', '', s)
    s = re.sub(r'(截止|之前|以前|前|by|By|due|Due)\s*$', '', s.strip())
    s = re.sub(r'^[：:，,、\s]+|[：:，,、\s]+$', '', s)
    s = re.sub(r'\s{2,}', ' ', s)
    return s.strip()[:200]


def quick_add(user_id: Any, text: str, today: Any = None) -> Optional[Dict[str, Any]]:
    """一句话快速添加：``事项 @负责人 截止日期``，例如 "ODM 提交 Quality Recovery Plan @舟海 2027-01-20"。"""
    raw = str(text or '').strip()
    if not raw:
        return None
    due = parse_due_date(raw, today)
    owner = ''
    m = _OWNER_PREFIX.search(raw) or _OWNER_AT.search(raw)
    if m:
        owner = m.group(1)
    title = _clean_title(raw) or raw[:200]
    return add_item(user_id, title, owner=owner, due_date=due, source='quick')


def extract_candidates(text: str, today: Any = None, limit: int = 20) -> List[Dict[str, Any]]:
    """从会议纪要 / 邮件 / 对话粘贴文本里按规则抽取行动项候选（只含带明确日期的行）。"""
    out: List[Dict[str, Any]] = []
    seen = set()
    for line in str(text or '').splitlines():
        line = line.strip()
        if len(line) < 4:
            continue
        due = parse_due_date(line, today)
        if not due:
            continue
        owner = ''
        m = _OWNER_PREFIX.search(line) or _OWNER_AT.search(line)
        if m:
            owner = m.group(1)
        else:
            m2 = re.match(r'^\s*(?:[-*•]+\s*)?([A-Za-z\u4e00-\u9fa5]{2,6})\s*[：:]\s*\S', line)
            if m2:
                owner = m2.group(1)
        title = _clean_title(line)
        if not title or title in seen:
            continue
        seen.add(title)
        out.append({'title': title, 'owner': owner, 'due_date': due})
        if len(out) >= limit:
            break
    return out


# ==================== 催办草稿（只生成文本，不发送） ====================
def reminder_draft(items: Iterable[Dict[str, Any]], owner: str = '') -> Dict[str, str]:
    items = list(items or [])
    who = owner or next((x.get('owner') for x in items if x.get('owner')), '') or '相关同事'
    subj = f'【进度催办】{who} - 待闭环事项 {len(items)} 项'
    lines = [f'{who}，你好：', '', '以下事项已到截止日期或即将到期，请确认最新进展与预计完成时间：', '']
    for i, it in enumerate(items, 1):
        due = it.get('due_date') or '未设定截止日期'
        status = ''
        dl = it.get('days_left')
        if dl is not None and dl < 0:
            status = f'（已逾期 {abs(dl)} 天）'
        elif dl == 0:
            status = '（今天到期）'
        elif dl is not None and dl > 0:
            status = f'（还有 {dl} 天）'
        proj = f"[{it.get('project')}] " if it.get('project') else ''
        lines.append(f"{i}. {proj}{it.get('title') or ''} —— 截止：{due}{status}")
    lines += ['', '如有阻塞或需要支持的地方，请直接回复本邮件说明。', '', '谢谢！']
    return {'subject': subj, 'body': '\n'.join(lines)}


def stats_for_prompt(user_id: Any = 1) -> str:
    """给统一智能体/早报用的纯文本摘要（无则返回空串）。"""
    try:
        s = summary(user_id, days=3)
    except Exception as exc:
        logger.debug('行动项统计失败: %s', exc)
        return ''
    if not s.get('open'):
        return '当前没有未闭环行动项。'
    parts = [f"未闭环 {s['open']} 项（逾期 {s['counts']['overdue']}，3 天内到期 {s['counts']['due_soon']}）"]
    for it in (s['overdue'] + s['due_soon'])[:5]:
        parts.append(f"- {it['title']}（{it.get('owner') or '未指定'}，{it.get('due_date') or '无日期'}）")
    return '\n'.join(parts)


def dump_json(user_id: Any = 1) -> str:
    return json.dumps(list_items(user_id, include_done=False), ensure_ascii=False)