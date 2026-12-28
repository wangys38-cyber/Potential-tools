# -*- coding: utf-8 -*-
"""计划变更 Diff（v13.8.0）。

计划库（plans）每次保存时把节点快照写入 ``plan_history``（与 users.db 同库，
``DB_DIR`` 环境变量优先），支持：
- 计划详情对比上一版：节点日期改动 / 新增 / 删除 / 状态变化 / 里程碑是否移动；
- 影响判断：CF / FC / Launch / RRR 等关键里程碑改期，或下游节点日期未同步；
- 供早报、会前简报、确定性路由与页面读取最近 N 天的计划变更。

公开 API::

    record_save(user_id, plan_id, old_nodes, old_updated_at, new_nodes, new_updated_at)
    list_history(plan_id, user_id, limit=30)
    latest_diff(plan_id, user_id, plan_name='')
    recent_changes(user_id=1, days=7, scope='', today=None, plan_names=None)
    diff_nodes(old_nodes, new_nodes)
    format_changes_markdown(changes)
"""
from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_LOCK = threading.RLock()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS plan_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id TEXT NOT NULL,
    user_id INTEGER NOT NULL,
    saved_at REAL NOT NULL,
    saved_date TEXT DEFAULT '',
    nodes TEXT NOT NULL
)
"""

_MILESTONE_KEYS = (
    ('cf', ('cf', 'code freeze', 'fc', 'freeze')),
    ('launch', ('launch', 'rrr', 'release', 'ga', 'mp', '上线', '发布')),
)


def _resolve_db_path() -> str:
    base = (os.environ.get('DB_DIR') or '').strip()
    if not base:
        base = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data')
    return os.path.join(os.path.abspath(base), 'users.db')


def _connect() -> sqlite3.Connection:
    path = _resolve_db_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute(_SCHEMA)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_plan_history ON plan_history(plan_id, saved_at)")
    return conn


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


def _parse_date(value: Any) -> Optional[date]:
    s = str(value or '').strip()[:10]
    if not s:
        return None
    try:
        return datetime.strptime(s, '%Y-%m-%d').date()
    except ValueError:
        return None


def _ts_str(ts: Any) -> str:
    try:
        return datetime.fromtimestamp(float(ts)).strftime('%Y-%m-%d %H:%M')
    except (TypeError, ValueError, OSError):
        return ''


# ==================== 节点规范化 ====================

def normalize_nodes(nodes: Any) -> List[Dict[str, Any]]:
    """把计划库 nodes 压成比对用的最小字段集，保持原顺序。"""
    out: List[Dict[str, Any]] = []
    seen: Dict[str, int] = {}
    for idx, n in enumerate(nodes or []):
        if not isinstance(n, dict):
            continue
        name = str(n.get('name') or '').strip() or f'节点 {idx + 1}'
        # 同名节点用序号区分，避免 dict 覆盖
        key = name
        if name in seen:
            seen[name] += 1
            key = f'{name}#{seen[name]}'
        else:
            seen[name] = 0
        d = str(n.get('date') or n.get('planDate') or n.get('cwvDate') or '')[:10]
        out.append({
            'key': key,
            'index': idx + 1,
            'name': name,
            'date': d,
            'planDate': str(n.get('planDate') or '')[:10],
            'cwvDate': str(n.get('cwvDate') or '')[:10],
            'doneDate': str(n.get('doneDate') or '')[:10],
            'status': str(n.get('status') or '').strip().lower(),
            'owner': str(n.get('owner') or '').strip(),
            'isMilestone': bool(n.get('isMilestone')),
        })
    return out


def _milestone_flags(name: str) -> List[str]:
    low = str(name or '').lower()
    flags = []
    for flag, kws in _MILESTONE_KEYS:
        if any(re.search(r'(?<![a-z])' + re.escape(k) + r'(?![a-z])', low) or k in low
               for k in kws):
            flags.append(flag)
    return flags


def _signature(nodes: Any) -> str:
    """用于判断「与上一版是否真的不同」的稳定签名。"""
    norm = normalize_nodes(nodes)
    slim = [(x['name'], x['date'], x['planDate'], x['cwvDate'], x['doneDate'], x['status'])
            for x in norm]
    return json.dumps(slim, ensure_ascii=False, sort_keys=True)


# ==================== 写入历史 ====================

def record_save(user_id: int, plan_id: str, old_nodes: Any, old_updated_at: Any,
                new_nodes: Any, new_updated_at: Any) -> bool:
    """计划保存后调用：首次保存时补一条旧版快照，再把有变化的新版记入历史。"""
    uid = int(user_id)
    pid = str(plan_id)
    with _LOCK:
        conn = _connect()
        try:
            has_rows = conn.execute(
                "SELECT 1 FROM plan_history WHERE plan_id=? AND user_id=? LIMIT 1", (pid, uid)
            ).fetchone()
            last = conn.execute(
                "SELECT nodes FROM plan_history WHERE plan_id=? AND user_id=? ORDER BY saved_at DESC, id DESC LIMIT 1",
                (pid, uid),
            ).fetchone()
            now = float(new_updated_at or time.time())
            # 首次跟踪：先把修改前的旧版补进历史，保证能对比出本次改动
            if not has_rows and old_nodes is not None:
                conn.execute(
                    "INSERT INTO plan_history (plan_id, user_id, saved_at, saved_date, nodes) VALUES (?,?,?,?,?)",
                    (pid, uid, float(old_updated_at or (now - 1)),
                     _ts_str(old_updated_at or (now - 1)), json.dumps(old_nodes, ensure_ascii=False)),
                )
                conn.commit()
                last = conn.execute(
                    "SELECT nodes FROM plan_history WHERE plan_id=? AND user_id=? ORDER BY saved_at DESC, id DESC LIMIT 1",
                    (pid, uid),
                ).fetchone()
            if last is not None:
                try:
                    last_nodes = json.loads(last['nodes'] or '[]')
                except (json.JSONDecodeError, TypeError):
                    last_nodes = []
                if _signature(last_nodes) == _signature(new_nodes):
                    return False
            conn.execute(
                "INSERT INTO plan_history (plan_id, user_id, saved_at, saved_date, nodes) VALUES (?,?,?,?,?)",
                (pid, uid, now, _ts_str(now), json.dumps(new_nodes or [], ensure_ascii=False)),
            )
            conn.commit()
            return True
        finally:
            conn.close()


def list_history(plan_id: str, user_id: int, limit: int = 30) -> List[Dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, plan_id, saved_at, saved_date, nodes FROM plan_history "
            "WHERE plan_id=? AND user_id=? ORDER BY saved_at DESC, id DESC LIMIT ?",
            (str(plan_id), int(user_id), int(limit)),
        ).fetchall()
    out = []
    for r in rows:
        try:
            nodes = json.loads(r['nodes'] or '[]')
        except (json.JSONDecodeError, TypeError):
            nodes = []
        out.append({
            'id': r['id'],
            'plan_id': r['plan_id'],
            'saved_at': r['saved_at'],
            'saved_at_str': _ts_str(r['saved_at']),
            'node_count': len(nodes),
            'nodes': nodes,
        })
    return out


# ==================== Diff 计算 ====================

def diff_nodes(old_nodes: Any, new_nodes: Any) -> Dict[str, Any]:
    old = {x['key']: x for x in normalize_nodes(old_nodes)}
    new = {x['key']: x for x in normalize_nodes(new_nodes)}
    added = [new[k] for k in new if k not in old]
    removed = [old[k] for k in old if k not in new]
    changed: List[Dict[str, Any]] = []
    affected_flags: List[str] = []
    for k in new:
        if k not in old:
            continue
        a, b = old[k], new[k]
        fields = []
        if a['date'] != b['date']:
            fields.append('date')
        if a['cwvDate'] != b['cwvDate']:
            fields.append('cwvDate')
        if a['doneDate'] != b['doneDate']:
            fields.append('doneDate')
        if a['status'] != b['status']:
            fields.append('status')
        if not fields:
            continue
        delta = None
        if a['date'] != b['date']:
            da, db = _parse_date(a['date']), _parse_date(b['date'])
            if da and db:
                delta = (db - da).days
        item = {
            'name': b['name'],
            'old_date': a['date'], 'new_date': b['date'],
            'old_status': a['status'], 'new_status': b['status'],
            'old_done': a['doneDate'], 'new_done': b['doneDate'],
            'delta_days': delta,
            'fields': fields,
            'is_milestone': bool(b['isMilestone'] or a['isMilestone']),
            'index': b['index'],
        }
        changed.append(item)
        if item['is_milestone'] and 'date' in fields:
            affected_flags.extend(_milestone_flags(b['name']))

    # 下游影响：改期节点之后、尚未完成、日期没跟着动的节点（提示核对）
    shifted_names = {c['name'] for c in changed if 'date' in c['fields']}
    downstream = []
    for c in changed:
        if 'date' not in c['fields']:
            continue
        for n in normalize_nodes(new_nodes):
            if n['index'] <= c['index']:
                continue
            if n['name'] in shifted_names or n['status'] in ('done', '已完成', 'completed'):
                continue
            if n['date']:
                downstream.append({'after': c['name'], 'node': n['name'], 'date': n['date']})
    # 去重
    seen = set()
    downstream = [x for x in downstream if not (x['node'] in seen or seen.add(x['node']))][:8]

    impact_parts = []
    if 'cf' in affected_flags:
        impact_parts.append('影响 Code Freeze')
    if 'launch' in affected_flags:
        impact_parts.append('影响 Launch/发布')
    if downstream:
        impact_parts.append(f'{len(downstream)} 个下游节点日期未同步')

    summary = _build_summary(added, removed, changed)
    return {
        'has_changes': bool(added or removed or changed),
        'added': [{'name': x['name'], 'date': x['date'], 'is_milestone': x['isMilestone']} for x in added],
        'removed': [{'name': x['name'], 'date': x['date'], 'is_milestone': x['isMilestone']} for x in removed],
        'changed': changed,
        'downstream': downstream,
        'affected_flags': sorted(set(affected_flags)),
        'impact': '；'.join(impact_parts),
        'counts': {'added': len(added), 'removed': len(removed), 'changed': len(changed)},
        'summary': summary,
    }


def _fmt_delta(delta: Any) -> str:
    if delta is None:
        return ''
    if delta == 0:
        return '（不变）'
    return f'（{delta:+d} 天）'


def _build_summary(added, removed, changed) -> str:
    parts = []
    if changed:
        seg = []
        for c in changed[:6]:
            if 'date' in c['fields']:
                seg.append(f"{c['name']} {c['old_date'] or '未排期'} → {c['new_date'] or '未排期'}{_fmt_delta(c['delta_days'])}")
            elif 'status' in c['fields']:
                seg.append(f"{c['name']} 状态 {c['old_status'] or '—'} → {c['new_status'] or '—'}")
            else:
                seg.append(f"{c['name']}（{','.join(c['fields'])}）")
        more = f' 等 {len(changed)} 项' if len(changed) > 6 else ''
        parts.append('改动：' + '；'.join(seg) + more)
    if added:
        parts.append('新增：' + '、'.join(f"{x['name']}({x['date'] or '无日期'})" for x in added[:5]))
    if removed:
        parts.append('删除：' + '、'.join(x['name'] for x in removed[:5]))
    return '；'.join(parts)


def latest_diff(plan_id: str, user_id: int, plan_name: str = '') -> Dict[str, Any]:
    hist = list_history(plan_id, user_id, limit=2)
    base = {
        'plan_id': plan_id, 'plan_name': plan_name,
        'has_changes': False, 'added': [], 'removed': [], 'changed': [],
        'downstream': [], 'affected_flags': [], 'impact': '',
        'counts': {'added': 0, 'removed': 0, 'changed': 0}, 'summary': '',
    }
    if len(hist) < 2:
        base['message'] = '尚无历史版本可比对（修改并保存计划后即可查看变更）'
        return base
    cur, prev = hist[0], hist[1]
    d = diff_nodes(prev['nodes'], cur['nodes'])
    d.update({
        'plan_id': plan_id, 'plan_name': plan_name,
        'prev_saved_at': prev['saved_at_str'], 'cur_saved_at': cur['saved_at_str'],
        'prev_saved_ts': prev['saved_at'], 'cur_saved_ts': cur['saved_at'],
    })
    if not d['has_changes']:
        d['message'] = '最近两次保存内容一致，没有节点变化'
    return d


def _load_plan_names(user_id: int) -> Dict[str, str]:
    try:
        from routes import plans as plans_routes
        rows = plans_routes.list_plans(user_id) or []
        return {str(p.get('id')): str(p.get('projectName') or p.get('name') or '') for p in rows}
    except Exception as exc:
        logger.debug('plan_diff 读取计划名称失败: %s', exc)
        return {}


def recent_changes(user_id: int = 1, days: int = 7, scope: str = '', today: Any = None,
                   plan_names: Optional[Dict[str, str]] = None) -> List[Dict[str, Any]]:
    """返回最近 days 天内计划保存产生的变更（每条对应一次有差异的保存）。"""
    t = _today(today)
    cutoff = time.mktime(datetime(t.year, t.month, t.day, 0, 0).timetuple()) - max(0, int(days) - 1) * 86400
    uid = int(user_id)
    with _connect() as conn:
        rows = conn.execute(
            "SELECT id, plan_id, saved_at, saved_date, nodes FROM plan_history "
            "WHERE user_id=? ORDER BY plan_id, saved_at ASC, id ASC",
            (uid,),
        ).fetchall()
    names = plan_names if plan_names is not None else _load_plan_names(uid)
    by_plan: Dict[str, List[sqlite3.Row]] = {}
    for r in rows:
        by_plan.setdefault(r['plan_id'], []).append(r)
    out: List[Dict[str, Any]] = []
    low_scope = str(scope or '').strip().lower()
    for pid, snaps in by_plan.items():
        pname = names.get(str(pid), str(pid))
        if low_scope and low_scope not in pname.lower() and low_scope not in str(pid).lower():
            continue
        for i in range(1, len(snaps)):
            prev, cur = snaps[i - 1], snaps[i]
            if float(cur['saved_at'] or 0) < cutoff:
                continue
            try:
                prev_nodes = json.loads(prev['nodes'] or '[]')
                cur_nodes = json.loads(cur['nodes'] or '[]')
            except (json.JSONDecodeError, TypeError):
                continue
            d = diff_nodes(prev_nodes, cur_nodes)
            if not d['has_changes']:
                continue
            d.update({
                'plan_id': pid, 'plan_name': pname,
                'saved_at': cur['saved_at'], 'saved_at_str': _ts_str(cur['saved_at']),
                'prev_saved_at': prev['saved_at'], 'prev_saved_at_str': _ts_str(prev['saved_at']),
            })
            out.append(d)
    out.sort(key=lambda x: x.get('saved_at') or 0, reverse=True)
    return out


def format_changes_markdown(changes: List[Dict[str, Any]], limit: int = 8) -> str:
    lines = []
    for c in (changes or [])[:limit]:
        head = f"- **{c.get('plan_name') or c.get('plan_id')}**（{c.get('saved_at_str') or ''}）：{c.get('summary') or ''}"
        if c.get('impact'):
            head += f" ⚠️ {c['impact']}"
        lines.append(head)
    return '\n'.join(lines)


def _notice_row(c: Dict[str, Any]) -> str:
    """节点变更 → 通知邮件表格的一行。"""
    name = str(c.get('name') or '').replace('|', '/')
    flags = set(c.get('fields') or [])
    old_date = c.get('old_date') or '—'
    new_date = c.get('new_date') or '—'
    if 'date' in flags:
        delta = c.get('delta_days')
        adj = '（不变）' if delta == 0 else (f'（{delta:+d} 天）' if isinstance(delta, int) else '（改期）')
        date_txt = f"{old_date} → {new_date}{adj}"
    else:
        date_txt = new_date
    if 'status' in flags:
        st = f"{_status_cn(c.get('old_status'))} → {_status_cn(c.get('new_status'))}"
    else:
        st = _status_cn(c.get('new_status'))
    if 'cwvDate' in flags and 'date' not in flags:
        date_txt = f"CWV {c.get('old_date') or '—'} → {c.get('new_date') or '—'}"
    return f"| {name} | {date_txt} | {st} |"


def _status_cn(s: Any) -> str:
    v = str(s or '').strip()
    low = v.lower()
    return {'pending': '未开始', 'in-progress': '进行中', 'done': '已完成',
            'completed': '已完成', 'todo': '未开始', 'not-started': '未开始'}.get(low, v or '—')


def build_change_notice(plan_id: str, user_id: int = 1, diff: Optional[Dict[str, Any]] = None,
                        plan_name: str = '', recipient: str = '', sender: str = '') -> Dict[str, Any]:
    """把最新一版计划变更生成可直接发送的「计划变更通知」邮件草稿（不发送）。"""
    uid = int(user_id)
    d = diff if isinstance(diff, dict) else latest_diff(plan_id, uid, plan_name=plan_name)
    name = plan_name or d.get('plan_name') or plan_id
    subject = f"[计划变更通知] {name} 计划调整"
    if d.get('cur_saved_at'):
        subject += f"（{str(d['cur_saved_at'])[:16]}）"
    base = {
        'plan_id': plan_id, 'plan_name': name, 'has_changes': bool(d.get('has_changes')),
        'subject': subject, 'recipient': recipient, 'sender': sender,
        'diff': d, 'markdown': '',
    }
    if not d.get('has_changes'):
        msg = d.get('message') or '最近两次保存内容一致，没有节点变化'
        base['message'] = msg
        base['markdown'] = f"{msg}，暂不需要发送变更通知。"
        return base

    changed = d.get('changed') or []
    added = d.get('added') or []
    removed = d.get('removed') or []
    downstream = d.get('downstream') or []
    lines: List[str] = []
    lines.append('各位好，')
    lines.append('')
    when = str(d.get('cur_saved_at') or '')[:16]
    prev = str(d.get('prev_saved_at') or '')[:16]
    lines.append(f"「{name}」计划已于 {when} 更新（上一版 {prev}），请按最新计划核对本模块排期与资源。")
    lines.append('')
    lines.append('## 变更摘要')
    lines.append(d.get('summary') or '（见下方明细）')
    lines.append('')
    if changed:
        lines.append('## 节点变更明细')
        lines.append('| 节点 | 日期 / 调整 | 状态 |')
        lines.append('|---|---|---|')
        lines += [_notice_row(c) for c in changed]
        lines.append('')
    if added:
        lines.append('## 新增节点')
        lines += [f"- {x.get('name')}（{x.get('date') or '未排期'}）" for x in added]
        lines.append('')
    if removed:
        lines.append('## 删除节点')
        lines += [f"- {x.get('name')}（原 {x.get('date') or '未排期'}）" for x in removed]
        lines.append('')
    if downstream:
        lines.append('## 下游未同步节点（请核对）')
        lines += [f"- {x.get('node')}（{x.get('date')}）排在 {x.get('after')} 之后，日期尚未同步调整" for x in downstream]
        lines.append('')
    if d.get('impact'):
        lines.append('## 影响提示')
        lines.append(f"- {d['impact']}")
        lines.append('')
    lines.append('请各模块负责人按新日期确认影响并反馈；如排期或资源有冲突，请尽快回复本邮件。')
    lines.append('')
    lines.append('谢谢。')
    body = '\n'.join(lines).strip() + '\n'
    base['markdown'] = body
    return base