# -*- coding: utf-8 -*-
"""承诺闭环：把行动台账从「记录」升级成「兑现率 + 升级清单」。

台账（db.report_actions）回答的是「这条行动还在不在」；这里回答两个新问题：
1. 我们答应的东西，到底兑现了多少？—— kept_rate 只以「已该有结果」的承诺为分母
   （已关闭 + 已逾期），未到期的不算失败，避免把正常在途的项算成欠账。
2. 哪些承诺已经不能再放着？—— escalations 给出逾期 ≥2 天、或反复出现 ≥3 期仍无
   结论的条目，供日报第 1 节判断与第 3 节置顶使用。

口径说明：窗口按「提出日期」（report_action_runs.report_date）算，而不是按最后一次
出现算。否则一条老承诺只要每天被重复列出，就永远落在窗口内，兑现率失去意义。
"""
import time

from sqlalchemy import text

from db.base import engine

# 与 pa_report 的 _NOISE_TITLE_MARKERS 保持同一套标记；直接 import 会形成循环依赖
_NOISE_MARKERS = ("[test]", "自动建单验证", "可删除", "测试用单", "占位单")


def _is_noise_title(title):
    low = str(title or "").strip().lower()
    return bool(low) and any(m in low for m in _NOISE_MARKERS)


def _short_title(title, limit=40):
    """行动标题常带长括号说明，先截掉括号再限长，避免出现半句。"""
    t = str(title or "").split("（")[0].split("(")[0].strip()
    if len(t) <= limit:
        return t
    return t[:limit].rstrip("，、；:： ") + "…"

# 逾期多少天才进升级清单（当天到期的先留在台账里，不算失约）
ESCALATE_AFTER_DAYS = 2
# 没写截止日、但已经连续出现多少期仍无结论 → 也算升级
ESCALATE_AFTER_SEEN = 5
DEFAULT_WINDOW_DAYS = 30


def _ensure_tables():
    # 复用台账建表逻辑，避免两处 schema 漂移
    from db import report_actions
    report_actions._ensure_tables()


def _day_start_ts(day):
    try:
        return time.mktime(time.strptime(str(day)[:10], '%Y-%m-%d'))
    except Exception:
        return 0


def _days_between(a, b):
    """a - b 的天数（都按日期算），解析失败返回 None。"""
    ta, tb = _day_start_ts(a), _day_start_ts(b)
    if not ta or not tb:
        return None
    return int(round((ta - tb) / 86400.0))


def summary(project_key, as_of=None, window_days=DEFAULT_WINDOW_DAYS):
    """返回兑现率与升级清单；任何异常都退回空结构，不阻塞日报。"""
    key = str(project_key or '').strip().upper()
    today = str(as_of or time.strftime('%Y-%m-%d'))[:10]
    out = {
        'available': False,
        'as_of': today,
        'window_days': int(window_days),
        'promised': 0, 'kept': 0, 'overdue': 0, 'pending': 0,
        'decided': 0, 'kept_rate': None, 'avg_days_to_close': None,
        'open_total': 0, 'overdue_all': 0,
        'escalations': [], 'escalation_count': 0,
    }
    if not key:
        return out
    try:
        _ensure_tables()
        since = time.strftime('%Y-%m-%d', time.localtime(
            _day_start_ts(today) - int(window_days) * 86400))
        with engine.connect() as conn:
            promised_rows = conn.execute(text("""
                SELECT DISTINCT action_key FROM report_action_runs
                WHERE project_key = :key AND report_date > :since AND report_date <= :today
            """), {'key': key, 'since': since, 'today': today}).fetchall()
            promised = {r._mapping['action_key'] for r in promised_rows}
            ledger_rows = conn.execute(text("""
                SELECT * FROM report_action_ledger WHERE project_key = :key
            """), {'key': key}).fetchall()
        by_key = {r._mapping['action_key']: dict(r._mapping) for r in ledger_rows}
        if not promised and not by_key:
            return out

        kept = 0
        window_overdue = 0
        pending = 0
        close_days = []
        for action_key in promised:
            row = by_key.get(action_key)
            if not row:
                continue
            status = (row.get('status') or '').lower()
            due = str(row.get('due') or '')[:10]
            if status == 'cleared':
                kept += 1
                d = _days_between(
                    time.strftime('%Y-%m-%d', time.localtime(float(row.get('closed_at') or 0))),
                    str(row.get('first_seen') or '')[:10]) if row.get('closed_at') else None
                if d is not None and d >= 0:
                    close_days.append(d)
            elif due and due < today:
                window_overdue += 1
            else:
                pending += 1

        # 未结清与升级清单看全量台账：runs 只覆盖报告期，漏掉的恰恰是最老的欠账
        open_rows = [r for r in by_key.values()
                     if str(r.get('status') or '').lower() == 'open']
        overdue_rows = [r for r in open_rows
                        if str(r.get('due') or '')[:10] and str(r.get('due'))[:10] < today]
        escalations = []
        for row in overdue_rows:
            due = str(row.get('due') or '')[:10]
            late = _days_between(today, due) or 0
            if late >= ESCALATE_AFTER_DAYS:
                escalations.append({
                    'key': row['action_key'],
                    'title': row.get('title') or '',
                    'owner': row.get('owner') or '',
                    'due': due,
                    'days_overdue': late,
                    'seen_count': int(row.get('seen_count') or 0),
                    'first_seen': row.get('first_seen') or '',
                    'reason': 'overdue',
                    'short': _short_title(row.get('title') or row.get('action_key') or ''),
                    'noise': bool(_is_noise_title(row.get('title'))),
                })
        for row in open_rows:
            if str(row.get('due') or '').strip():
                continue
            seen = int(row.get('seen_count') or 0)
            if seen >= ESCALATE_AFTER_SEEN:
                escalations.append({
                    'key': row['action_key'],
                    'title': row.get('title') or '',
                    'owner': row.get('owner') or '',
                    'due': '',
                    'days_overdue': 0,
                    'seen_count': seen,
                    'first_seen': row.get('first_seen') or '',
                    'reason': 'no_due',
                    'short': _short_title(row.get('title') or row.get('action_key') or ''),
                    'noise': bool(_is_noise_title(row.get('title'))),
                })

        decided = kept + window_overdue
        # 测试/占位单的清理动作排在最后：它们是真的欠账，但不该占第一屏
        escalations.sort(key=lambda x: (x.get('noise', False),
                                        -x['days_overdue'], -x['seen_count'], x['key']))
        out.update({
            'available': bool(promised or open_rows),
            'promised': len(promised),
            'kept': kept,
            'overdue': window_overdue,
            'pending': pending,
            'open_total': len(open_rows),
            'overdue_all': len(overdue_rows),
            'decided': decided,
            'kept_rate': (round(kept / decided, 3) if decided else None),
            'avg_days_to_close': (round(sum(close_days) / len(close_days), 1)
                                  if close_days else None),
            'escalations': escalations,
            'escalation_count': len(escalations),
        })
    except Exception:
        return out
    return out


def render_note(commitment):
    """一行中文口径说明，给日报第 3 节用；没有数据时返回空串。"""
    c = commitment or {}
    if not c.get('available'):
        return ''
    parts = []
    if c.get('decided'):
        rate = int(round((c.get('kept_rate') or 0) * 100))
        seg = (f"近 {c.get('window_days')} 天提出 {c.get('promised')} 条，"
               f"已到期/已关闭 {c.get('decided')} 条，按期关闭 {c.get('kept')} 条"
               f"（兑现率 {rate}%）")
        if c.get('avg_days_to_close') is not None:
            seg += f"，平均 {c.get('avg_days_to_close')} 天关闭"
        parts.append(seg)
    if c.get('open_total'):
        seg = f"当前未结清 {c.get('open_total')} 条"
        if c.get('overdue_all'):
            seg += f"、其中逾期 {c.get('overdue_all')} 条"
        parts.append(seg)
    if not parts:
        return ''
    return "**承诺兑现：** " + "；".join(parts) + "。"
