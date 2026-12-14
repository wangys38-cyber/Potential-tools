# -*- coding: utf-8 -*-
"""外部依赖的业务口径：把台账里的日期算成「是否已越线、Gate 滑了几天」。

db/dependencies.py 只负责存；判断都在这里，纯函数，方便单测与回放。
"""
import datetime

DUE_SOON_DAYS = 7
CLOSED_STATUS = ('delivered', 'accepted', 'cancelled')
STATE_CN = {
    'done': '已交付',
    'breached': '已越线',
    'late': '承诺日已过',
    'due_soon': '临近',
    'ok': '正常',
}
MAX_LINES = 4


def _d(value):
    if not value:
        return None
    if isinstance(value, datetime.date):
        return value
    try:
        return datetime.date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def assess(item, today=None):
    """给一条依赖补派生字段：state / late_days / breach_days / slip_days / days_left。"""
    today = today or datetime.date.today()
    out = dict(item or {})
    status = str(out.get('status') or 'pending')
    promised = _d(out.get('promised'))
    needed = _d(out.get('needed_by'))
    closed = status in CLOSED_STATUS

    late_days = (today - promised).days if promised else None
    breach_days = (today - needed).days if needed else None
    days_left = (needed - today).days if needed else None

    if closed:
        state = 'done'
    elif breach_days is not None and breach_days > 0:
        state = 'breached'           # 过了我最晚能等的日子还没拿到，Gate 已经在滑
    elif late_days is not None and late_days > 0:
        state = 'late'               # 对方承诺日已过，但还没吃掉缓冲
    elif ((promised and (promised - today).days <= DUE_SOON_DAYS)
          or (needed and days_left is not None and days_left <= DUE_SOON_DAYS)):
        state = 'due_soon'
    else:
        state = 'ok'

    out.update({
        'state': state,
        'state_cn': STATE_CN.get(state, state),
        'late_days': late_days,
        'breach_days': breach_days,
        'days_left': days_left,
        'slip_days': max(0, breach_days) if (breach_days is not None and not closed) else 0,
    })
    return out


def summary(project_key, today=None):
    """项目级汇总：越线几条、几条已在滑 Gate、最紧的是哪条。"""
    from db import dependencies as db_dep
    today = today or datetime.date.today()
    key = str(project_key or '').upper()
    rows = [assess(r, today) for r in db_dep.list_items(key)]
    breach = [r for r in rows if r['state'] == 'breached']
    late = [r for r in rows if r['state'] == 'late']
    soon = [r for r in rows if r['state'] == 'due_soon']
    breach.sort(key=lambda r: (-(r.get('slip_days') or 0),
                               -(r.get('late_days') or 0), r.get('needed_by') or ''))
    worst = breach[0] if breach else (late[0] if late else (soon[0] if soon else None))
    return {
        'project_key': key,
        'total': len(rows),
        'open': len(rows),
        'breached': len(breach),
        'late': len(late),
        'due_soon': len(soon),
        'max_slip_days': max([r.get('slip_days') or 0 for r in breach] or [0]),
        'items': rows,
        'worst': worst,
        'text': _text(len(rows), breach, late, soon),
    }


def _one_line(r):
    bits = []
    if r.get('provider'):
        bits.append(str(r['provider']))
    if r.get('promised'):
        bits.append(f"承诺 {r['promised']}")
    if r.get('needed_by'):
        bits.append(f"最晚 {r['needed_by']}")
    if r.get('late_days') and r['late_days'] > 0:
        bits.append(f"对方迟到 {r['late_days']} 天")
    if r.get('breach_days') and r['breach_days'] > 0:
        bits.append(f"已过最晚日 {r['breach_days']} 天")
    elif r.get('days_left') is not None and r['days_left'] >= 0:
        bits.append(f"还剩 {r['days_left']} 天")
    return '，'.join(bits)


def _text(total, breach, late, soon):
    if not total:
        return '台账里没有未交付的外部依赖'
    head = f"{total} 条未交付"
    if breach:
        w = breach[0]
        tail = (f"{len(breach)} 条已越线，最紧的是 {w.get('name')}"
                f"（{_one_line(w)}），{w.get('blocks_gate') or '相关 Gate'} 已滑 "
                f"{w.get('slip_days')} 天")
        return f"{head}，{tail}"
    if late:
        w = late[0]
        return (f"{head}，{len(late)} 条承诺日已过但还没吃掉缓冲，"
                f"最紧的是 {w.get('name')}（{_one_line(w)}）")
    if soon:
        return f"{head}，{len(soon)} 条 7 天内到期"
    return f"{head}，均在缓冲内"


def render_lines(s, limit=MAX_LINES):
    """日报用：一段结论 + 最多 3 条清单。没有未交付依赖时不占篇幅。"""
    if not s or not s.get('total'):
        return []
    lines = [f"**外部依赖：** {s['text']}。"]
    ranked = sorted(s.get('items') or [],
                    key=lambda r: ({'breached': 0, 'late': 1, 'due_soon': 2}.get(r.get('state'), 3),
                                   -(r.get('late_days') or 0)))
    shown = ranked[:limit]
    if shown:
        lines.append('')
        for r in shown:
            mark = {'breached': '已越线', 'late': '承诺日已过', 'due_soon': '临近',
                    'done': '已交付'}.get(r.get('state'), '正常')
            gate = f"，压 {r['blocks_gate']}" if r.get('blocks_gate') else ''
            lines.append(f"- **{r.get('name')}**（{mark}）：{_one_line(r)}{gate}")
    return lines


def short(s):
    """组合视图一列用的一句话。"""
    if not s or not s.get('total'):
        return ''
    if s.get('breached'):
        return f"{s['breached']} 条越线"
    if s.get('late'):
        return f"{s['late']} 条迟到"
    return f"{s['total']} 条待交付"