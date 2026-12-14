# -*- coding: utf-8 -*-
"""项目组合视图的增值字段与跨项目撞车识别。

组合页面本身已存在（/multi-monitor，数据来自 /api/project/overview）。
这里只补三样它原来没有、但对「这周资源往哪压」最关键的东西：

- 下一个 Gate 与剩余天数：单项目日报里有，组合视图里没有，就没法排优先级；
- 承诺未结清/逾期：跨项目看才知道谁被压住了；
- 撞车：同一周两个 Gate、同一负责人跨项目背多条逾期。

两条约束：只读本地快照与计划库，不触网；派生字段计算失败一律降级为空，不能把
已经能用的组合页弄挂。
"""
import datetime

STALE_HOURS = 36
SEV_ORDER = {'red': 0, 'yellow': 1, 'green': 2, 'stale': 9}
SEV_CN = {'red': '红', 'yellow': '黄', 'green': '绿', 'stale': '数据过期'}


def _today():
    return datetime.date.today()


def next_gate(project_key, today=None):
    """下一个未完成的里程碑；全过期时给最近一个过期项，用来提示 Gate 已滑。"""
    today = today or _today()
    try:
        from services.pa_report import _plan_milestone_rows
        rows = _plan_milestone_rows(project_key) or []
    except Exception:
        return None
    upcoming = [r for r in rows if r.get('date') and r['date'] >= today
                and r.get('status') not in ('done', 'completed', 'closed')]
    if upcoming:
        r = min(upcoming, key=lambda x: x['date'])
    else:
        late = [r for r in rows if r.get('date') and r['date'] < today
                and r.get('status') not in ('done', 'completed', 'closed')]
        if not late:
            return None
        r = max(late, key=lambda x: x['date'])
    return {
        'name': r.get('name') or '',
        'date': r['date'].isoformat() if hasattr(r['date'], 'isoformat') else str(r['date']),
        'days_left': (r['date'] - today).days,
    }


def checklist(project_key):
    """只读日报进程里已有的 Checklist 缓存，绝不在这里发起 eDart 查询。"""
    try:
        from services.pa_report import _SPM_CACHE, _spm_cache_load
        if not _SPM_CACHE:
            _spm_cache_load()
        hit = _SPM_CACHE.get(str(project_key or '').upper())
        data = hit[1] if hit else None
        if not data or data.get('error'):
            return None
        total = int(data.get('total') or 0)
        if not total:
            return None
        closed = int(data.get('closed') or 0)
        return {'total': total, 'closed': closed, 'pct': round(closed / total * 100)}
    except Exception:
        return None


def commitment_row(project_key):
    try:
        from services import commitment
        s = commitment.summary(project_key)
        esc = [e for e in (s.get('escalations') or []) if not e.get('noise')]
        return {
            'open': s.get('open_total') or 0,
            'overdue': s.get('overdue_all') or 0,
            'kept_rate': s.get('kept_rate'),
            'escalations': len(esc),
            'worst_overdue_days': max([e.get('days_overdue') or 0 for e in esc] or [0]),
            'items': [{'owner': e.get('owner') or '未指派',
                       'title': e.get('short') or e.get('key'),
                       'days_overdue': e.get('days_overdue') or 0} for e in esc[:10]],
        }
    except Exception:
        return None


def dependency_short(project_key):
    """组合视图只需要一句话：几条未交付、几条已越线。"""
    try:
        from services import dependencies
        s = dependencies.summary(project_key)
        if not s.get('total'):
            return None
        return {'total': s['total'], 'breached': s['breached'], 'late': s['late'],
                'slip_days': s.get('max_slip_days') or 0,
                'short': dependencies.short(s)}
    except Exception:
        return None


def extras(project_key):
    """给 /api/project/overview 的每个项目补字段；任何一个算不出来就留 None。"""
    key = str(project_key or '').upper()
    try:
        gate = next_gate(key)
    except Exception:
        gate = None
    forecast_row = None
    try:
        from services import forecast
        forecast_row = forecast.build(key, gate=gate)
    except Exception:
        forecast_row = None
    return {
        'next_gate': gate,
        'forecast': forecast_row,
        'dependencies': dependency_short(key),
        'checklist': checklist(key),
        'commitment': commitment_row(key),
    }


def _iso_week(date_str):
    try:
        d = datetime.date.fromisoformat(str(date_str)[:10])
        y, w, _ = d.isocalendar()
        return f'{y}-W{w:02d}'
    except Exception:
        return ''


def collisions(rows):
    """跨项目撞车。rows 里每项至少要有 key/name/next_gate/commitment。"""
    out = []
    by_week = {}
    for r in rows or []:
        g = r.get('next_gate')
        if not g:
            continue
        week = _iso_week(g.get('date'))
        if not week:
            continue
        by_week.setdefault(week, []).append(r)

    for week, items in sorted(by_week.items()):
        if len(items) < 2:
            continue
        out.append({
            'type': 'gate_week',
            'title': f'{week} 有 {len(items)} 个 Gate 撞在同一周',
            'detail': '；'.join(f"{i.get('name') or i.get('key')} "
                               f"{(i.get('next_gate') or {}).get('name', '')}"
                               f"（{(i.get('next_gate') or {}).get('date', '')}）"
                               for i in items),
            'projects': [i.get('key') for i in items],
        })

    by_owner = {}
    for r in rows or []:
        c = r.get('commitment') or {}
        for it in c.get('items') or []:
            owner = (it.get('owner') or '').strip() or '未指派'
            by_owner.setdefault(owner, []).append(
                (r.get('name') or r.get('key'), it.get('title') or '',
                 it.get('days_overdue') or 0))
    for owner, items in by_owner.items():
        if len(items) < 2:
            continue
        projects = {i[0] for i in items}
        if len(projects) < 2 and len(items) < 3:
            continue
        grouped = {}
        for p, t, d in items:
            grouped.setdefault(p, []).append((t, d))
        seg = '；'.join(
            f"{p} {len(v)} 条（{'、'.join(t + (f' 逾期{d}天' if d else '') for t, d in v[:3])}"
            + ('…）' if len(v) > 3 else '）')
            for p, v in grouped.items())
        where = '跨 ' + str(len(grouped)) + ' 个项目' if len(grouped) > 1 else '同一项目'
        out.append({
            'type': 'owner_overdue',
            'title': f'{owner} 同时背着 {len(items)} 条逾期承诺（{where}）',
            'detail': seg,
            'projects': sorted(projects),
        })
    return out


def _severity(score, age_hours):
    if age_hours is not None and age_hours > STALE_HOURS:
        return 'stale'
    if score < 60:
        return 'red'
    if score < 80:
        return 'yellow'
    return 'green'


def build(projects):
    """把 overview 的项目行整理成组合周报需要的结构（按严重度排序）。"""
    rows = []
    for p in projects or []:
        score = float(p.get('health_score') or 0)
        age = p.get('age_hours')
        sev = _severity(score, age)
        rows.append({
            'key': p.get('key') or '',
            'name': p.get('name') or p.get('key') or '',
            'health_score': round(score, 1),
            'severity': sev,
            'severity_cn': SEV_CN[sev],
            'stale': sev == 'stale',
            'snapshot_age_hours': (round(age, 1) if age is not None else None),
            'unresolved': p.get('unresolved') or 0,
            'total': p.get('total') or 0,
            'bc_unresolved': p.get('bc_unresolved') or 0,
            'next_gate': p.get('next_gate'),
            'forecast': p.get('forecast'),
            'dependencies': p.get('dependencies'),
            'checklist': p.get('checklist'),
            'commitment': p.get('commitment'),
        })
    rows.sort(key=lambda r: (SEV_ORDER.get(r['severity'], 9), r['health_score']))
    return rows


def _verdict_line(r):
    parts = []
    c = r.get('commitment') or {}
    if r.get('stale'):
        parts.append(f"快照 {r.get('snapshot_age_hours')} 小时前，先同步再判断")
    if r.get('bc_unresolved'):
        parts.append(f"{r['bc_unresolved']} 条未解决 BC")
    g = r.get('next_gate')
    if g:
        d = g.get('days_left')
        parts.append(f"距 {g.get('name')} " + (f"已过 {abs(d)} 天" if d < 0 else f"还有 {d} 天"))
    if c.get('overdue'):
        parts.append(f"{c['overdue']} 条承诺逾期"
                     + (f"（最久 {c['worst_overdue_days']} 天）" if c.get('worst_overdue_days') else ""))
    return ' · '.join(parts) if parts else '无异常'


def weekly_markdown(projects, as_of=None):
    """组合周报：每项目一块（判断/Gate/Checklist/承诺），末尾跨项目提示。"""
    rows = build(projects)
    col = collisions(rows)
    day = str(as_of or datetime.date.today().isoformat())[:10]
    counts = {k: 0 for k in SEV_ORDER}
    for r in rows:
        counts[r['severity']] = counts.get(r['severity'], 0) + 1

    lines = [f"# 组合周报 · {day}", '']
    lines.append(f"**总览：** {len(rows)} 个项目 · 红 {counts.get('red', 0)} / "
                 f"黄 {counts.get('yellow', 0)} / 绿 {counts.get('green', 0)} / "
                 f"数据过期 {counts.get('stale', 0)}。")
    lines.append('')
    if not rows:
        lines.append('本地没有已同步的项目快照。')
        return '\n'.join(lines)

    for r in rows:
        lines.append(f"## {r['name']}（{r['key']}）· {r['severity_cn']} {r['health_score']}/100")
        lines.append('')
        lines.append(f"- **判断：** {_verdict_line(r)}")
        fc = r.get('forecast') or {}
        if fc.get('text'):
            lines.append(f"- **外推：** {fc['text']}")
        dp = r.get('dependencies') or {}
        if dp.get('short'):
            lines.append(f"- **外部依赖：** {dp['short']}")
        g = r.get('next_gate')
        if g:
            d = g.get('days_left') or 0
            lines.append(f"- **下一个 Gate：** {g.get('name')} {g.get('date')}"
                         f"（{'已逾期 %d 天' % abs(d) if d < 0 else '剩余 %d 天' % d}）")
        cl = r.get('checklist')
        if cl:
            lines.append(f"- **Checklist：** {cl['closed']}/{cl['total']}（{cl['pct']}%）")
        c = r.get('commitment') or {}
        if c.get('open') or c.get('escalations'):
            seg = f"{c.get('open', 0)} 条未结清"
            if c.get('overdue'):
                seg += f"、{c['overdue']} 条逾期"
            if c.get('worst_overdue_days'):
                seg += f"（最久 {c['worst_overdue_days']} 天）"
            lines.append(f"- **承诺：** {seg}")
        lines.append('')

    lines.append('## 跨项目提示')
    lines.append('')
    if not col:
        lines.append('- 本周没有识别到撞车。')
    else:
        for c in col:
            lines.append(f"- **{c['title']}** — {c['detail']}")
    lines.append('')
    return '\n'.join(lines)