# -*- coding: utf-8 -*-
"""里程碑就绪度（v13.9.0）。

以计划库的「当前主里程碑」为靶心（如 Santos 的 MR1 FC），把项目快照与
Gate 速率外推合成一张就绪度卡片：倒计时（自然日 / 工作日）、风险等级、
缺口与每日需关闭量、必须清零的 Blocker / BC、按模块集中度、阶段节点与建议动作。

纯规则拼装、不调大模型（毫秒级）。公开 API::

    build_readiness(project='', user_id=1, today=None, milestone=None) -> dict
"""
from __future__ import annotations

import datetime
import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# 已知法定节假日（仅放确定日期；调休上班日不单独补回，按保守口径少算工作日）
HOLIDAYS = {
    '2027-01-01',  # 元旦
}

_SEV_ORDER = {'blocker': 0, 'critical': 1, 'major': 2, 'minor': 3, 'trivial': 4}
_SEV_CN = {'blocker': 'Blocker', 'critical': 'Critical', 'major': 'Major',
           'minor': 'Minor', 'trivial': 'Trivial'}
_STATUS_CN = {
    'pending': '未开始', 'in-progress': '进行中', 'todo': '未开始',
    'not-started': '未开始', 'done': '已完成', 'completed': '已完成',
}


def _as_date(value: Any) -> datetime.date:
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return datetime.datetime.strptime(value.strip()[:10], '%Y-%m-%d').date()
        except ValueError:
            pass
    return datetime.date.today()


def working_days_between(start: datetime.date, end: datetime.date,
                         holidays: Optional[set] = None) -> int:
    """start 之后到 end（含 end）之间的工作日数：扣周末 + 已知节假日。"""
    holi = HOLIDAYS if holidays is None else holidays
    if end is None or start is None or end <= start:
        return 0
    n = 0
    d = start + datetime.timedelta(days=1)
    while d <= end:
        if d.weekday() < 5 and d.isoformat() not in holi:
            n += 1
        d += datetime.timedelta(days=1)
    return n


def _sev(raw: Any) -> str:
    s = str(raw or '').strip().lower()
    for k in ('blocker', 'critical', 'major', 'minor', 'trivial'):
        if k in s:
            return k
    return s or 'unknown'


def _find_summary(summaries: List[Dict[str, Any]], scope: str) -> Optional[Dict[str, Any]]:
    s = str(scope or '').strip().lower()
    if not s:
        return None
    for p in summaries or []:
        key = str(p.get('key') or '').lower()
        name = str(p.get('name') or '').lower()
        bare = key[2:] if key.startswith('ek') else key
        if s in name or s in key or (bare and bare in s):
            return p
    return None


def _nearest_schedule(summaries: List[Dict[str, Any]], user_id: int,
                      today: datetime.date, milestone: str = ''):
    """没点名项目时：优先匹配包含指定里程碑的计划（如「MR1 FC」→ Santos MR1），
    否则选主里程碑最近到期的项目（同一天取 BC 更多的）。返回 (summary, schedule, matched_ms)。"""
    from services import plan_schedule
    wanted = str(milestone or '').strip().lower()
    candidates = []
    for p in summaries or []:
        key = str(p.get('key') or '').upper()
        name = str(p.get('name') or '').strip()
        sched = None
        try:
            sched = plan_schedule.get_plan_schedule(name, user_id=user_id, today=today, project_key=key)
        except Exception as e:
            logger.debug('读取 %s 计划排期失败: %s', key, e)
        if not sched:
            continue
        matched = None
        if wanted:
            for m in sched.get('milestones') or []:
                nm = str(m.get('name') or '').lower()
                cat = str(m.get('category') or '').lower()
                if wanted == nm or wanted in nm or wanted == cat:
                    if m.get('date'):
                        matched = m
                        break
            if matched is None:
                continue
        candidates.append((p, sched, matched))
    if wanted and candidates:
        def _rank(c):
            m = c[2]
            return (m.get('date') or today, -int(c[0].get('bc_unresolved') or 0))
        best = min(candidates, key=_rank)
        return best[0], best[1], best[2]
    future = []
    for p, sched, matched in candidates:
        gate = sched['gate_date']
        if gate < today:
            continue
        has = None
        if wanted:
            for m in sched.get('milestones') or []:
                nm = str(m.get('name') or '').lower()
                if wanted == nm or wanted in nm:
                    has = m
                    break
        future.append(((gate, -int(p.get('bc_unresolved') or 0)), p, sched, has))
    if future:
        future.sort(key=lambda x: x[0])
        _, p, sched, matched = future[0]
        return p, sched, matched
    # 兜底：没有任何排得上的计划 → BC 最多的项目（无排期）
    if not summaries:
        return None, None, None
    p = max(summaries, key=lambda x: (int(x.get('bc_unresolved') or 0), int(x.get('unresolved') or 0)))
    return p, None, None


def _pick_milestone(schedule: Dict[str, Any], milestone: str) -> Optional[Dict[str, Any]]:
    wanted = str(milestone or '').strip().lower()
    if not wanted:
        return schedule.get('primary')
    for m in schedule.get('milestones') or []:
        nm = str(m.get('name') or '').strip().lower()
        if wanted == nm or wanted in nm:
            return m
    return schedule.get('primary')


def _risk_of(workdays: int, bc: int, blocker: int, unresolved: int, fail_modules: int,
             verdict: str) -> tuple:
    if unresolved <= 0 and bc <= 0:
        return 'low', '低风险', ['当前没有未解决 CR，里程碑无 CR 缺口']
    reasons: List[str] = []
    level = 'low'
    if workdays <= 0:
        level = 'high'
        reasons.append('已到 / 已过里程碑日期，仍有未解决项')
    elif workdays <= 10 and bc > 0:
        level = 'high'
        reasons.append(f'距里程碑仅剩 {workdays} 个工作日，Blocker/Critical 还有 {bc} 条未解决')
    elif workdays <= 3 and unresolved > 0:
        level = 'high'
        reasons.append(f'距里程碑仅剩 {workdays} 个工作日，仍有 {unresolved} 条 CR 未解决')
    if blocker > 0 and level != 'high' and workdays <= 15:
        level = 'medium'
        reasons.append(f'Blocker 尚未清零（{blocker} 条）')
    if fail_modules > 0 and level == 'low':
        level = 'medium'
        reasons.append(f'仍有 {fail_modules} 个模块处于 FAIL')
    if verdict in ('slip', 'impossible') and level != 'high':
        level = 'high' if verdict == 'impossible' else 'medium'
        reasons.append('按近 7 天收敛速度外推，里程碑前无法清零 BC')
    elif verdict == 'slip' and level == 'high':
        reasons.append('按近 7 天收敛速度外推，当前速度不足以在里程碑前清零 BC')
    if level == 'low':
        reasons.append('当前 BC 已清零且没有 FAIL 模块阻塞')
    elif level == 'medium' and not reasons:
        reasons.append('存在未解决风险项，但尚有缓冲时间')
    label = {'high': '高风险', 'medium': '中风险', 'low': '低风险'}[level]
    return level, label, reasons


def build_readiness(project: str = '', user_id: int = 1, today: Any = None,
                    milestone: str = '') -> Dict[str, Any]:
    """生成项目当前主里程碑的就绪度卡片；无计划 / 无快照时给出明确缺口说明。"""
    from services import project_assistant as pa
    from services import plan_schedule, forecast

    t = _as_date(today)
    scope = str(project or '').strip()
    summaries: List[Dict[str, Any]] = []
    try:
        summaries = pa.list_snapshot_summaries() or []
    except Exception as e:
        logger.debug('就绪度读取项目快照摘要失败: %s', e)

    summary = _find_summary(summaries, scope)
    schedule = None
    matched = None
    if summary:
        try:
            schedule = plan_schedule.get_plan_schedule(
                str(summary.get('name') or ''), user_id=user_id, today=t,
                project_key=str(summary.get('key') or ''))
        except Exception as e:
            logger.debug('就绪度读取排期失败: %s', e)
    if not schedule and not scope:
        summary, schedule, matched = _nearest_schedule(summaries, user_id, t, milestone=milestone)
    elif not summary and scope:
        try:
            schedule = plan_schedule.get_plan_schedule(scope, user_id=user_id, today=t)
        except Exception as e:
            logger.debug('就绪度按名称读取排期失败: %s', e)

    key = str((summary or {}).get('key') or '').upper()
    name = str((summary or {}).get('name') or scope or key or '项目')

    if not schedule:
        return {
            'date': t.strftime('%Y-%m-%d'),
            'scope': name,
            'project': summary or {},
            'plan_name': '', 'primary': None, 'phase_milestones': [],
            'risk_level': 'unknown', 'risk_label': '暂无排期',
            'reasons': ['计划库里没有匹配到该项目的里程碑计划，无法计算倒计时'],
            'metrics': {}, 'blockers': [], 'bc_by_module': [], 'fail_modules': [],
            'forecast': {}, 'markdown': (f"# 里程碑就绪度 · {name}\n\n"
                                         "- 计划库里没有匹配到该项目的里程碑计划（先到 /plan-generator 添加计划）。"),
            'generated_at': datetime.datetime.now().strftime('%Y-%m-%d %H:%M'),
        }

    primary = matched or _pick_milestone(schedule, milestone) or schedule.get('primary')
    gate_date = primary.get('date')
    if isinstance(gate_date, datetime.datetime):
        gate_date = gate_date.date()
    days_left = (gate_date - t).days if gate_date else None
    workdays = working_days_between(t, gate_date) if gate_date else 0

    snap = None
    if key:
        try:
            snap = pa.load_snapshot(key)
        except Exception as e:
            logger.debug('就绪度加载快照失败 %s: %s', key, e)
    snap = snap or {}
    stats = snap.get('stats') or {}
    sev_cnt = snap.get('unresolved_severity_counts') or {}
    unresolved = int(stats.get('unresolved') or sum(int(v or 0) for v in sev_cnt.values()) or 0)
    blocker = int(sev_cnt.get('blocker') or 0)
    critical = int(sev_cnt.get('critical') or 0)
    bc = int(stats.get('bc_unresolved') or (blocker + critical) or 0)
    major = int(sev_cnt.get('major') or max(0, unresolved - bc))
    minor = int(sev_cnt.get('minor') or 0)
    fail_modules_n = int(stats.get('fail') or stats.get('fail_modules') or 0)
    modules_n = int(stats.get('modules') or 0)
    health = (snap.get('health') or {}).get('score', stats.get('health_score'))
    age_hours = summary.get('age_hours') if summary else None

    # 速率外推（复用 forecast：Blocker/BC 当前速度 vs 需要速度）
    fc: Dict[str, Any] = {}
    if key:
        try:
            fc = forecast.build(key, today=t) or {}
        except Exception as e:
            logger.debug('就绪度速率外推失败: %s', e)
    verdict = str(fc.get('verdict') or '')

    risk_level, risk_label, reasons = _risk_of(workdays, bc, blocker, unresolved,
                                               fail_modules_n, verdict)
    needed_per_workday = round(unresolved / workdays, 1) if workdays > 0 else None
    bc_needed_per_workday = round(bc / workdays, 1) if workdays > 0 else None

    # 未解决 BC 列表（Blockers 全列；BC 按严重度 + 模块排序）
    raw_bc = snap.get('unresolved_bc') or []
    blockers: List[Dict[str, Any]] = []
    for it in raw_bc:
        if not isinstance(it, dict):
            continue
        sev = _sev(it.get('sev') or it.get('sev_raw'))
        blockers.append({
            'id': str(it.get('id') or ''),
            'title': str(it.get('title') or '').strip(),
            'module': str(it.get('module') or '未分类'),
            'severity': sev,
            'severity_cn': _SEV_CN.get(sev, sev or '未知'),
            'status': str(it.get('status') or ''),
            'developer': str(it.get('developer') or ''),
            'created': str(it.get('created') or '')[:10],
        })
    blockers.sort(key=lambda x: (_SEV_ORDER.get(x['severity'], 9), x['module'], x['id']))

    # BC / FAIL 模块集中度
    mods = snap.get('modules') or []
    bc_by_module: List[Dict[str, Any]] = []
    fail_modules: List[Dict[str, Any]] = []
    for m in mods:
        if not isinstance(m, dict):
            continue
        item = {
            'module': str(m.get('module') or '未分类'),
            'bc': int(m.get('bc') or m.get('open_bc_count') or 0),
            'unresolved': int(m.get('unresolved') or 0),
            'fail': bool(m.get('fail')),
        }
        if item['bc'] > 0:
            bc_by_module.append(item)
        if item['fail']:
            fail_modules.append(item)
    bc_by_module.sort(key=lambda x: (-x['bc'], -x['unresolved'], x['module']))
    fail_modules.sort(key=lambda x: (-x['bc'], -x['unresolved'], x['module']))

    # 阶段节点（当前计划）
    phase: List[Dict[str, Any]] = []
    for m in schedule.get('milestones') or []:
        d = m.get('date')
        dl = (d - t).days if d else None
        phase.append({
            'name': str(m.get('name') or ''),
            'date': d.strftime('%Y-%m-%d') if d else '',
            'status': str(m.get('status') or ''),
            'status_cn': _STATUS_CN.get(str(m.get('status') or '').lower(), str(m.get('status') or '未开始')),
            'days_left': dl,
            'is_primary': bool(primary and m.get('name') == primary.get('name') and m.get('date') == primary.get('date')),
        })

    # 建议动作（纯规则）
    checklist: List[str] = []
    if days_left is not None and days_left < 0:
        checklist.append(f"{primary['name']} 已逾期 {abs(days_left)} 天：今天先更新计划库状态或重排节点，再同步干系人")
    elif workdays > 0:
        checklist.append(
            f"距 {primary['name']}（{gate_date:%Y-%m-%d}）剩 {days_left} 天 / {workdays} 个工作日："
            f"未解决 {unresolved} 条，需净关闭约 {needed_per_workday} 条/工作日"
            + (f"（BC 约 {bc_needed_per_workday} 条/工作日）" if bc else '')
        )
    if blocker > 0:
        ids = '、'.join(x['id'] for x in blockers if x['severity'] == 'blocker')[:120]
        checklist.append(f"Blocker 未解决 {blocker} 条（{ids}）：今天逐条确认 owner 与修复 ETA")
    if bc_by_module:
        tops = '、'.join(f"{m['module']} {m['bc']} 条" for m in bc_by_module[:3])
        checklist.append(f"BC 集中在 {tops}：按模块拉齐 ODM/模块 owner 排每日关闭目标")
    if fail_modules:
        tops = '、'.join(m['module'] for m in fail_modules[:4])
        checklist.append(f"FAIL 模块 {fail_modules_n} 个（{tops}）：逐模块过准入标准，优先处理含 BC 的模块")
    if fc.get('text'):
        checklist.append(f"速率外推：{fc['text']}")
    if isinstance(age_hours, (int, float)) and age_hours > 24:
        checklist.append(f"⚠️ 项目快照距现在 {age_hours:.1f} 小时，建议先刷新快照再看结论")
    # 相邻节点很紧时提示并行准备
    later = [m for m in phase if m['date'] and m['days_left'] is not None and m['days_left'] > (days_left or 0)]
    if later and days_left is not None and later[0]['days_left'] - days_left <= 2:
        gap = later[0]['days_left'] - days_left
        checklist.append(f"{later[0]['name']}（{later[0]['date']}）紧随 {primary['name']} 之后仅 {gap} 天：材料与验证需并行准备")

    metrics = {
        'unresolved': unresolved, 'blocker': blocker, 'critical': critical,
        'bc': bc, 'major': major, 'minor': minor,
        'fail_modules': fail_modules_n, 'modules': modules_n,
        'health_score': health, 'age_hours': age_hours,
        'needed_per_workday': needed_per_workday,
        'bc_needed_per_workday': bc_needed_per_workday,
        'snapshot_generated_at': str(snap.get('generated_at') or ''),
    }

    data: Dict[str, Any] = {
        'date': t.strftime('%Y-%m-%d'),
        'generated_at': datetime.datetime.now().strftime('%Y-%m-%d %H:%M'),
        'scope': name,
        'project': {'key': key, 'name': name, 'health_score': health,
                    'unresolved': unresolved, 'bc_unresolved': bc,
                    'fail_modules': fail_modules_n, 'modules': modules_n,
                    'age_hours': age_hours, 'generated_at': metrics['snapshot_generated_at']},
        'plan_name': schedule.get('plan_name') or '',
        'plan_id': schedule.get('plan_id') or '',
        'primary': {
            'name': str(primary.get('name') or ''),
            'date': gate_date.strftime('%Y-%m-%d') if gate_date else '',
            'category': str(primary.get('category') or ''),
            'status': str(primary.get('status') or ''),
            'status_cn': _STATUS_CN.get(str(primary.get('status') or '').lower(), str(primary.get('status') or '')),
            'days_left': days_left,
            'workdays': workdays,
        },
        'phase_milestones': phase,
        'risk_level': risk_level,
        'risk_label': risk_label,
        'reasons': reasons,
        'metrics': metrics,
        'blockers': blockers[:60],
        'blockers_total': len(blockers),
        'bc_by_module': bc_by_module[:12],
        'fail_modules': fail_modules[:20],
        'forecast': {'verdict': verdict, 'text': fc.get('text') or '',
                     'blocker': fc.get('blocker') or {}, 'bc': fc.get('bc') or {}},
        'checklist': checklist,
    }
    data['markdown'] = to_markdown(data)
    return data


def to_markdown(data: Dict[str, Any]) -> str:
    pr = data.get('primary') or {}
    m = data.get('metrics') or {}
    icon = {'high': '🔴', 'medium': '🟡', 'low': '🟢'}.get(data.get('risk_level'), '⚪')
    head = f"# 里程碑就绪度 · {data.get('scope')} · {pr.get('name') or '—'}（{pr.get('date') or '未排期'}）"
    lines = [head, '']
    lines.append(f"**{icon} 风险等级：{data.get('risk_label')}** · 倒计时 "
                 f"{pr.get('days_left') if pr.get('days_left') is not None else '—'} 天 / "
                 f"{pr.get('workdays', 0)} 个工作日 · 计划：{data.get('plan_name') or '—'}")
    snap_at = m.get('snapshot_generated_at') or '—'
    age = m.get('age_hours')
    age_txt = f"（{age:.1f}h 前）" if isinstance(age, (int, float)) else ''
    lines.append(f"数据快照：{snap_at}{age_txt}")
    lines.append('')

    lines.append('## 一、判定依据')
    lines += [f"- {r}" for r in data.get('reasons') or ['—']]
    lines.append('')

    lines.append('## 二、指标缺口')
    lines.append('| 指标 | 当前 | 里程碑目标 | 缺口 / 需关闭速度 |')
    lines.append('|---|---|---|---|')
    need = m.get('needed_per_workday')
    bc_need = m.get('bc_needed_per_workday')
    lines.append(f"| 未解决 CR | {m.get('unresolved', 0)} | 0 | {m.get('unresolved', 0)}"
                 + (f"（约 {need} 条/工作日）" if need is not None else '') + ' |')
    lines.append(f"| Blocker/Critical | {m.get('bc', 0)}（B {m.get('blocker', 0)} / C {m.get('critical', 0)}） | 0 | "
                 f"{m.get('bc', 0)}" + (f"（约 {bc_need} 条/工作日）" if bc_need is not None else '') + ' |')
    lines.append(f"| Major | {m.get('major', 0)} | 收敛 | {m.get('major', 0)} |")
    lines.append(f"| FAIL 模块 | {m.get('fail_modules', 0)}/{m.get('modules', 0)} | 0 | {m.get('fail_modules', 0)} |")
    lines.append(f"| 健康分 | {m.get('health_score', '—')} | ≥70 | — |")
    lines.append('')

    fc = data.get('forecast') or {}
    if fc.get('text'):
        lines.append('## 三、按近 7 天速度外推')
        lines.append(f"- {fc['text']}")
        bc_leg = fc.get('bc') or {}
        if bc_leg and bc_leg.get('predicted') is not None:
            gate_name = pr.get('name') or '里程碑'
            lines.append(f"- BC 外推：{gate_name} 当天预计还剩 {bc_leg.get('predicted')} 条（现 {bc_leg.get('last')} 条），"
                         f"需 {bc_leg.get('required_per_day')} 条/天，当前 {bc_leg.get('current_per_day')} 条/天")
        lines.append('')

    blockers = data.get('blockers') or []
    if blockers:
        lines.append(f"## 四、未解决 Blocker / Critical（共 {data.get('blockers_total', len(blockers))} 条，按严重度列出前 10）")
        lines.append('| CR 单号 | 严重度 | 状态 | 模块 | 标题 |')
        lines.append('|---|---|---|---|---|')
        for b in blockers[:10]:
            title = b['title'].replace('|', '/')
            if len(title) > 48:
                title = title[:48] + '…'
            lines.append(f"| {b['id']} | {b['severity_cn']} | {b['status'] or '—'} | {b['module']} | {title} |")
        if len(blockers) > 10:
            lines.append(f"- 其余 {len(blockers) - 10} 条见 /cr-approval 或项目助手")
        lines.append('')

    bcm = data.get('bc_by_module') or []
    if bcm:
        lines.append('## 五、BC 集中模块（Top 5）')
        lines.append('| 模块 | BC | 未解决 CR | 是否 FAIL |')
        lines.append('|---|---|---|---|')
        for x in bcm[:5]:
            lines.append(f"| {x['module']} | {x['bc']} | {x['unresolved']} | {'FAIL' if x['fail'] else '—'} |")
        lines.append('')

    phase = data.get('phase_milestones') or []
    if phase:
        lines.append('## 六、阶段节点')
        lines.append('| 节点 | 日期 | 状态 | 倒计时 |')
        lines.append('|---|---|---|---|')
        for x in phase:
            mark = ' **（当前靶心）**' if x.get('is_primary') else ''
            dl = x.get('days_left')
            done = str(x.get('status') or '').lower() in ('done', 'completed')
            dl_txt = '—' if (dl is None or done) else ('今天' if dl == 0 else (f'逾期 {abs(dl)} 天' if dl < 0 else f'{dl} 天后'))
            lines.append(f"| {x['name']}{mark} | {x['date'] or '—'} | {x['status_cn']} | {dl_txt} |")
        lines.append('')

    ck = data.get('checklist') or []
    if ck:
        lines.append('## 七、建议动作')
        lines += [f'- {x}' for x in ck]
        lines.append('')

    lines.append(f"（页面 /milestone-ready 可一键生成并发送就绪度邮件；数据来源：计划库 + 项目快照）")
    return '\n'.join(lines).strip() + '\n'