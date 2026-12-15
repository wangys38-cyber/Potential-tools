# -*- coding: utf-8 -*-
"""v10.9 行动台账：让日报/周报的 Action 跨期可追踪。

设计约束：
- `report_action_ledger` 存项目级行动状态与首次提出日期；
- `report_action_runs` 存每次报告的 action 集合，用于精确计算“上期 N 条”；
- 只有证据充分才关闭：CR 消失、模块回到 PASS、功能性 Blocker 归零；
- 同一天重复生成不累加 seen_count，也不重复计“新增”。
"""
import json
import time

from sqlalchemy import text

from .base import engine


_CREATE_LEDGER = """
CREATE TABLE IF NOT EXISTS report_action_ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_key TEXT NOT NULL,
    action_key TEXT NOT NULL,
    priority TEXT DEFAULT '',
    title TEXT DEFAULT '',
    owner TEXT DEFAULT '',
    due TEXT DEFAULT '',
    gate TEXT DEFAULT '',
    first_seen TEXT DEFAULT '',
    last_seen TEXT DEFAULT '',
    seen_count INTEGER DEFAULT 0,
    status TEXT DEFAULT 'open',
    closed_at REAL DEFAULT 0,
    closed_reason TEXT DEFAULT '',
    created_at REAL DEFAULT 0,
    updated_at REAL DEFAULT 0,
    UNIQUE(project_key, action_key)
)
"""

_CREATE_RUNS = """
CREATE TABLE IF NOT EXISTS report_action_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_key TEXT NOT NULL,
    report_date TEXT NOT NULL,
    action_key TEXT NOT NULL,
    priority TEXT DEFAULT '',
    title TEXT DEFAULT '',
    owner TEXT DEFAULT '',
    due TEXT DEFAULT '',
    gate TEXT DEFAULT '',
    created_at REAL DEFAULT 0,
    UNIQUE(project_key, report_date, action_key)
)
"""


def _ensure_tables():
    with engine.begin() as conn:
        conn.execute(text(_CREATE_LEDGER))
        conn.execute(text(_CREATE_RUNS))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS idx_action_ledger_project "
            "ON report_action_ledger(project_key, status, due)"
        ))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS idx_action_runs_project_date "
            "ON report_action_runs(project_key, report_date)"
        ))


def _row_dict(row):
    return dict(row._mapping) if row is not None else None


def _action_payload(action):
    return {
        'key': str(action.get('key') or '').strip(),
        'priority': str(action.get('prio') or action.get('priority') or ''),
        'title': str(action.get('act') or action.get('title') or ''),
        'owner': str(action.get('owner') or ''),
        'due': str(action.get('due') or ''),
        'gate': str(action.get('ms') or action.get('gate') or ''),
    }


def _clear_if_evidence(conn, row, open_issue_ids, pass_modules, functional_count, now):
    """按证据关闭台账行；返回是否本次关闭。"""
    if row['status'] != 'open':
        return False
    key = row['action_key']
    reason = ''
    if key.startswith('issue:'):
        issue_id = key.split(':', 1)[1]
        if open_issue_ids is not None and issue_id not in open_issue_ids:
            reason = f'{issue_id} is no longer unresolved'
    elif key == 'functional_blockers':
        if functional_count is not None and int(functional_count) == 0:
            reason = 'functional blocker count reached zero'
    elif key.startswith('module:'):
        module = key.split(':', 1)[1]
        if pass_modules is not None and module in pass_modules:
            reason = f'{module} returned to PASS'
    if not reason:
        return False
    conn.execute(text("""
        UPDATE report_action_ledger
        SET status = 'cleared', closed_at = :closed_at, closed_reason = :reason,
            updated_at = :now
        WHERE id = :id
    """), {'closed_at': now, 'reason': reason, 'now': now, 'id': row['id']})
    return True


def record_report_actions(project_key, actions, report_date,
                          open_issue_ids=None, pass_modules=None,
                          functional_count=None):
    """记录本次报告的 actions，返回连续性统计。

    actions 中每一项必须有稳定 `key`；没有 key 的兜底动作不落台账。
    """
    _ensure_tables()
    project_key = str(project_key or '').strip().upper()
    report_date = str(report_date or '').strip()
    current = [_action_payload(a) for a in (actions or [])]
    current = [a for a in current if a['key']]
    current_keys = {a['key'] for a in current}
    now = time.time()

    with engine.begin() as conn:
        prev_row = conn.execute(text("""
            SELECT MAX(report_date) AS day FROM report_action_runs
            WHERE project_key = :project_key AND report_date < :report_date
        """), {'project_key': project_key, 'report_date': report_date}).fetchone()
        prev_day = prev_row._mapping['day'] if prev_row else None
        prev_keys = set()
        if prev_day:
            rows = conn.execute(text("""
                SELECT action_key FROM report_action_runs
                WHERE project_key = :project_key AND report_date = :prev_day
            """), {'project_key': project_key, 'prev_day': prev_day}).fetchall()
            prev_keys = {r._mapping['action_key'] for r in rows}

        ledger_rows = conn.execute(text("""
            SELECT * FROM report_action_ledger WHERE project_key = :project_key
        """), {'project_key': project_key}).fetchall()
        by_key = {r._mapping['action_key']: dict(r._mapping) for r in ledger_rows}

        cleared_now = 0
        for row in ledger_rows:
            if _clear_if_evidence(conn, row._mapping, open_issue_ids, pass_modules,
                                  functional_count, now):
                cleared_now += 1

        # 同一天重跑：先清掉当天的 run 集合，保证“上期”不被同天重复生成污染。
        conn.execute(text("""
            DELETE FROM report_action_runs
            WHERE project_key = :project_key AND report_date = :report_date
        """), {'project_key': project_key, 'report_date': report_date})

        for action in current:
            key = action['key']
            existing = by_key.get(key)
            if existing:
                # due 以首次提出为准，不能每次报告往后滚，否则永远不会逾期。
                due = existing.get('due') or action['due']
                same_day = str(existing.get('last_seen') or '') == report_date
                seen_count = int(existing.get('seen_count') or 0)
                if not same_day:
                    seen_count += 1
                first_seen = existing.get('first_seen') or report_date
                conn.execute(text("""
                    UPDATE report_action_ledger
                    SET priority = :priority, title = :title, owner = :owner, due = :due,
                        gate = :gate, last_seen = :last_seen, seen_count = :seen_count,
                        status = 'open', closed_at = 0, closed_reason = '', updated_at = :now
                    WHERE project_key = :project_key AND action_key = :action_key
                """), {
                    'priority': action['priority'], 'title': action['title'],
                    'owner': action['owner'], 'due': due, 'gate': action['gate'],
                    'last_seen': report_date, 'seen_count': seen_count,
                    'project_key': project_key, 'action_key': key, 'now': now,
                })
            else:
                first_seen = report_date
                conn.execute(text("""
                    INSERT INTO report_action_ledger
                        (project_key, action_key, priority, title, owner, due, gate,
                         first_seen, last_seen, seen_count, status, closed_at,
                         closed_reason, created_at, updated_at)
                    VALUES
                        (:project_key, :action_key, :priority, :title, :owner, :due, :gate,
                         :first_seen, :last_seen, 1, 'open', 0, '', :now, :now)
                """), {
                    'project_key': project_key, 'action_key': key,
                    'priority': action['priority'], 'title': action['title'],
                    'owner': action['owner'], 'due': action['due'], 'gate': action['gate'],
                    'first_seen': first_seen, 'last_seen': report_date, 'now': now,
                })
            conn.execute(text("""
                INSERT INTO report_action_runs
                    (project_key, report_date, action_key, priority, title, owner, due,
                     gate, created_at)
                VALUES
                    (:project_key, :report_date, :action_key, :priority, :title, :owner,
                     :due, :gate, :now)
            """), {
                'project_key': project_key, 'report_date': report_date, 'action_key': key,
                'priority': action['priority'], 'title': action['title'],
                'owner': action['owner'], 'due': action['due'], 'gate': action['gate'],
                'now': now,
            })

        # 统计以“上期报告集合”为准，而不是所有历史 open 行。
        carried = len(prev_keys & current_keys)
        new_count = len(current_keys - prev_keys)
        not_re_raised = max(0, len(prev_keys) - carried)
        cleared = 0
        if prev_keys:
            closed_rows = conn.execute(text("""
                SELECT action_key, status, closed_at FROM report_action_ledger
                WHERE project_key = :project_key
            """), {'project_key': project_key}).fetchall()
            prev_ts = _day_start_ts(prev_day)
            for r in closed_rows:
                m = r._mapping
                if m['action_key'] in prev_keys and m['status'] == 'cleared' \
                        and float(m.get('closed_at') or 0) >= prev_ts:
                    cleared += 1
        open_total = conn.execute(text("""
            SELECT COUNT(*) AS n FROM report_action_ledger
            WHERE project_key = :project_key AND status = 'open'
        """), {'project_key': project_key}).fetchone()._mapping['n']
        overdue = conn.execute(text("""
            SELECT COUNT(*) AS n FROM report_action_ledger
            WHERE project_key = :project_key AND status = 'open'
              AND due != '' AND due < :report_date
        """), {'project_key': project_key, 'report_date': report_date}).fetchone()._mapping['n']

    return {
        'available': bool(prev_day),
        'prior_count': len(prev_keys),
        'carried': carried,
        'new': new_count,
        'cleared': cleared,
        'not_re_raised': not_re_raised,
        'overdue': int(overdue or 0),
        'open_total': int(open_total or 0),
        'current_count': len(current),
        'prior_date': prev_day or '',
    }


def _day_start_ts(day):
    try:
        return time.mktime(time.strptime(str(day), '%Y-%m-%d'))
    except Exception:
        return 0


def list_actions(project_key, status=None, as_of=None):
    """列出项目行动台账；默认 open 在前，按 due 升序。"""
    _ensure_tables()
    project_key = str(project_key or '').strip().upper()
    ref_day = str(as_of or time.strftime('%Y-%m-%d'))
    with engine.connect() as conn:
        sql = """
            SELECT * FROM report_action_ledger WHERE project_key = :project_key
        """
        params = {'project_key': project_key}
        if status:
            sql += " AND status = :status"
            params['status'] = status
        sql += " ORDER BY CASE status WHEN 'open' THEN 0 ELSE 1 END, due ASC, id ASC"
        rows = conn.execute(text(sql), params).fetchall()
    out = []
    for r in rows:
        row = dict(r._mapping)
        row['overdue'] = bool(row.get('status') == 'open' and row.get('due')
                              and row['due'] < ref_day)
        out.append(row)
    return out


def ledger_summary(project_key):
    rows = list_actions(project_key)
    return {
        'open': sum(1 for r in rows if r.get('status') == 'open'),
        'overdue': sum(1 for r in rows if r.get('overdue')),
        'cleared': sum(1 for r in rows if r.get('status') == 'cleared'),
        'rows': rows,
    }


def list_cleared(project_key, since_date):
    """列出 since_date（含）之后关闭的行动，用于报告“本期关闭”。"""
    _ensure_tables()
    project_key = str(project_key or '').strip().upper()
    since_ts = _day_start_ts(since_date) if since_date else 0
    with engine.connect() as conn:
        rows = conn.execute(text("""
            SELECT * FROM report_action_ledger
            WHERE project_key = :project_key AND status = 'cleared'
              AND closed_at >= :since_ts
            ORDER BY closed_at DESC
        """), {'project_key': project_key, 'since_ts': since_ts}).fetchall()
    return [dict(r._mapping) for r in rows]


def list_ledger(project_key=None):
    """按项目（或全部）取台账全量，只读，供成效统计使用。"""
    _ensure_tables()
    sql = "SELECT * FROM report_action_ledger"
    params = {}
    key = str(project_key or '').strip().upper()
    if key:
        sql += " WHERE project_key = :k"
        params['k'] = key
    sql += " ORDER BY id ASC"
    with engine.connect() as conn:
        rows = conn.execute(text(sql), params).fetchall()
    return [dict(r._mapping) for r in rows]


def list_runs(project_key=None, since_date=None):
    """按项目（或全部）取报告运行记录；一次 (project_key, report_date) 视为一次整编。"""
    _ensure_tables()
    sql = ("SELECT project_key, report_date, COUNT(*) AS actions "
           "FROM report_action_runs")
    where = []
    params = {}
    key = str(project_key or '').strip().upper()
    if key:
        where.append("project_key = :k")
        params['k'] = key
    if since_date:
        where.append("report_date >= :since")
        params['since'] = str(since_date)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " GROUP BY project_key, report_date ORDER BY report_date ASC"
    with engine.connect() as conn:
        rows = conn.execute(text(sql), params).fetchall()
    return [dict(r._mapping) for r in rows]
