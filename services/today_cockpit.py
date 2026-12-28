# -*- coding: utf-8 -*-
"""今日总控台（v13.10.0）。

把每天上班要看的 6 块信息聚合成一屏（并行拉取，目标 < 1s）：
1. 主里程碑就绪度（计划库主里程碑倒计时 + 风险等级 + 关键缺口）
2. 行动项（逾期 / 3 天内到期）
3. 等待回复的已发送邮件（等待回复雷达）
4. 收件箱未读简报（需回复 / 待办）
5. 今日风险变化（风险雷达 Δ）
6. 计划变更（近 7 天）

并拼装一份可直接发送的「今日汇报」纯文本 / 语音稿。

公开 API::

    build_today(user_id=1, today=None) -> dict
"""
from __future__ import annotations

import copy
import datetime
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

_WEEKDAYS = ('周一', '周二', '周三', '周四', '周五', '周六', '周日')

# v13.11.0：总控台结果缓存（60 秒），避免重复请求反复拉 6 块聚合；
# Outlook 不可用时只缓存 15 秒，打开 Outlook 后很快能看到数据。
_TODAY_TTL = 60
_TODAY_TTL_PARTIAL = 15
_TODAY_CACHE: Dict[Any, Dict[str, Any]] = {}
_TODAY_CACHE_LOCK = threading.Lock()


def invalidate_today_cache() -> None:
    with _TODAY_CACHE_LOCK:
        _TODAY_CACHE.clear()


def warm_today_cache(user_id: int = 1) -> bool:
    """后台预热（启动后 / 发信后调用）：把总控台与 Outlook 邮件索引提前拉进缓存。

    返回是否成功完成一次构建；失败只记日志不抛异常。
    """
    try:
        build_today(user_id=user_id, refresh=True, use_cache=False)
        return True
    except Exception as exc:
        logger.debug('今日总控台预热失败: %s', exc)
        return False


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


def _safe(fn: Callable[[], Any], default: Any = None) -> Any:
    try:
        return fn()
    except Exception as exc:
        logger.debug('今日总控台子任务失败: %s', exc)
        return default


def _action_line(it: Dict[str, Any]) -> str:
    dl = it.get('days_left')
    if dl is not None and dl < 0:
        head = f"逾期 {abs(dl)} 天"
    elif dl == 0:
        head = '今天到期'
    elif dl is not None:
        head = f"还有 {dl} 天"
    else:
        head = '无截止日期'
    proj = f"[{it['project']}] " if it.get('project') else ''
    return f"- {head}：{proj}{it.get('title')}（{it.get('owner') or '未指定'}，{it.get('due_date') or '无日期'}）"


def _compose_markdown(t: datetime.date, readiness: Dict[str, Any], actions: Dict[str, Any],
                      follow: Dict[str, Any], inbox: Dict[str, Any], brief: Dict[str, Any]) -> str:
    lines: List[str] = [f"# 今日工作汇报 · {t.strftime('%Y-%m-%d')}（{_WEEKDAYS[t.weekday()]}）", '']

    lines.append('## 一、主里程碑')
    pr = (readiness or {}).get('primary') or {}
    if pr:
        m = (readiness or {}).get('metrics') or {}
        lines.append(f"- {(readiness.get('scope') or '项目')} · **{pr.get('name')}**（{pr.get('date') or '未排期'}）："
                     f"还有 {pr.get('days_left', '—')} 天 / {pr.get('workdays', '—')} 个工作日，"
                     f"风险等级 **{readiness.get('risk_label') or '—'}**")
        bits = []
        if m.get('bc') is not None:
            bits.append(f"BC {m.get('bc')}（B {m.get('blocker', 0)} / C {m.get('critical', 0)}）")
        if m.get('unresolved') is not None:
            bits.append(f"未解决 CR {m.get('unresolved')}")
        if m.get('fail_modules') is not None:
            bits.append(f"FAIL {m.get('fail_modules')}/{m.get('modules', '—')}")
        if bits:
            lines.append('- 缺口：' + ' · '.join(bits))
    else:
        lines.append('- 计划库里暂无可计算的里程碑')
    lines.append('')

    lines.append('## 二、行动项（逾期 / 3 天内到期）')
    overdue = (actions or {}).get('overdue') or []
    due_soon = (actions or {}).get('due_soon') or []
    if overdue or due_soon:
        lines += [_action_line(x) for x in overdue[:8]]
        lines += [_action_line(x) for x in due_soon[:8]]
    else:
        lines.append('- 没有逾期或 3 天内到期的行动项')
    lines.append('')

    lines.append('## 三、等待回复（已发送 ≥2 个工作日未回复）')
    f_items = (follow or {}).get('items') or []
    if not (follow or {}).get('available'):
        lines.append(f"- {((follow or {}).get('reason') or 'Outlook 不可用')}")
    elif not f_items:
        lines.append('- 没有等待回复的邮件')
    else:
        for it in f_items[:6]:
            tag = f"[{it['project']}] " if it.get('project') else ''
            lines.append(f"- {tag}**{it['subject']}** → {it.get('to') or '未知'}（等待 {it['wait_workdays']} 个工作日）")
    lines.append('')

    lines.append('## 四、收件箱未读（需回复 / 待办）')
    if not (inbox or {}).get('available'):
        lines.append(f"- {((inbox or {}).get('reason') or 'Outlook 不可用')}")
    else:
        c = (inbox or {}).get('counts') or {}
        lines.append(f"- 未读 {inbox.get('total', 0)} 封：需回复 {c.get('reply', 0)} · 待办 {c.get('todo', 0)} · 知会 {c.get('fyi', 0)}")
        for it in ((inbox or {}).get('groups') or {}).get('reply', [])[:6]:
            lines.append(f"- 需回复 **{it.get('who')}**：{it.get('subject')}"
                         + (f"（截止提示 {it['deadline']}）" if it.get('deadline') else ''))
    lines.append('')

    lines.append('## 五、今日风险变化（风险雷达）')
    rr = (brief or {}).get('risk_radar') or {}
    risks = rr.get('risks') or []
    if risks:
        for it in risks[:8]:
            icon = '🔴' if it.get('level') == 'red' else '🟡'
            tag = f"[{it['project']}] " if it.get('project') else ''
            lines.append(f"- {icon} {tag}{it.get('title')}")
    else:
        lines.append('- 今日暂无新增或恶化风险')
    lines.append('')

    lines.append('## 六、计划变更（近 7 天）')
    changes = (brief or {}).get('plan_changes') or []
    if changes:
        for ch in changes[:6]:
            when = str(ch.get('changed_at') or '')[:16]
            lines.append(f"- {when} **{ch.get('plan_name') or ch.get('plan_id') or '计划'}**：{ch.get('summary') or '节点有调整'}")
    else:
        lines.append('- 近 7 天计划库没有记录到变更')
    lines.append('')
    return '\n'.join(lines).strip() + '\n'


def build_today(user_id: int = 1, today: Any = None, refresh: bool = False,
                use_cache: bool = True) -> Dict[str, Any]:
    """并行聚合今日总控台数据；任一子任务失败只影响对应区块，不整体报错。

    默认结果缓存 60 秒（Outlook 不可用时 15 秒）；refresh=True 或 use_cache=False 强制重算。
    """
    t = _as_date(today)
    cache_key = (int(user_id or 0), t.strftime('%Y-%m-%d'))
    now = time.time()
    if use_cache and not refresh:
        with _TODAY_CACHE_LOCK:
            hit = _TODAY_CACHE.get(cache_key)
            if hit and (now - hit['ts']) < hit['ttl']:
                data = copy.deepcopy(hit['data'])
                data['cached'] = True
                return data
    from services import (action_items, follow_up, inbox_brief, milestone_ready,
                          morning_brief)

    jobs = {
        'brief': lambda: morning_brief.build_brief(user_id=user_id, today=t),
        'readiness': lambda: milestone_ready.build_readiness(project='', user_id=user_id, today=t),
        'inbox': lambda: inbox_brief.build_inbox_brief(user_id=user_id, limit=15),
        'followups': lambda: follow_up.build_followups(user_id=user_id, refresh=refresh),
        'actions': lambda: action_items.summary(user_id, days=3, today=t),
    }
    results: Dict[str, Any] = {}
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = {k: pool.submit(_safe, fn) for k, fn in jobs.items()}
        for k, fut in futures.items():
            try:
                results[k] = fut.result(timeout=25)
            except Exception as exc:
                logger.debug('今日总控台等待子任务 %s 失败: %s', k, exc)
                results[k] = None

    brief = results.get('brief') or {}
    readiness = results.get('readiness') or {}
    inbox = results.get('inbox') or {}
    follow = results.get('followups') or {}
    actions = results.get('actions') or {}
    pr = readiness.get('primary') or {}

    overdue = actions.get('overdue') or []
    due_soon = actions.get('due_soon') or []
    inbox_counts = inbox.get('counts') or {}
    rr = brief.get('risk_radar') or {}

    summary = {
        'date': t.strftime('%Y-%m-%d'),
        'weekday': _WEEKDAYS[t.weekday()],
        'generated_at': datetime.datetime.now().strftime('%Y-%m-%d %H:%M'),
        'primary_milestone': ({
            'scope': readiness.get('scope') or '', 'name': pr.get('name') or '',
            'date': pr.get('date') or '', 'days_left': pr.get('days_left'),
            'workdays': pr.get('workdays'), 'risk_level': readiness.get('risk_level') or 'unknown',
            'risk_label': readiness.get('risk_label') or '—',
        } if pr else None),
        'actions_overdue': len(overdue),
        'actions_due_soon': len(due_soon),
        'replies_waiting': (inbox_counts.get('reply') or 0) if inbox.get('available') else None,
        'followups_waiting': follow.get('total') if follow.get('available') else None,
        'risk_red': (rr.get('counts') or {}).get('red', 0),
        'risk_yellow': (rr.get('counts') or {}).get('yellow', 0),
        'plan_changes': len(brief.get('plan_changes') or []),
    }
    markdown = _compose_markdown(t, readiness, actions, follow, inbox, brief)
    try:
        from services.morning_brief import to_speech_text
        speech = to_speech_text(markdown)
    except Exception:
        speech = markdown

    result = {
        'date': t.strftime('%Y-%m-%d'),
        'weekday': _WEEKDAYS[t.weekday()],
        'generated_at': summary['generated_at'],
        'cached': False,
        'summary': summary,
        'primary_milestone': summary['primary_milestone'],
        'readiness': {k: readiness.get(k) for k in
                      ('scope', 'plan_name', 'primary', 'risk_level', 'risk_label', 'reasons',
                       'metrics', 'checklist', 'phase_milestones', 'forecast', 'markdown')
                      if k in readiness},
        'actions': {
            'overdue': overdue[:10], 'due_soon': due_soon[:10],
            'open': actions.get('open', 0), 'open_no_due': actions.get('open_no_due', 0),
        },
        'followups': {
            'available': bool(follow.get('available')), 'reason': follow.get('reason') or '',
            'total': follow.get('total', 0), 'items': (follow.get('items') or [])[:8],
        },
        'inbox': {
            'available': bool(inbox.get('available')), 'reason': inbox.get('reason') or '',
            'total': inbox.get('total', 0), 'counts': inbox_counts,
            'reply': ((inbox.get('groups') or {}).get('reply') or [])[:8],
            'todo': ((inbox.get('groups') or {}).get('todo') or [])[:5],
        },
        'risk_radar': rr,
        'plan_changes': (brief.get('plan_changes') or [])[:8],
        'markdown': markdown,
        'speech': speech,
    }
    if use_cache:
        ttl = _TODAY_TTL if (follow.get('available') and inbox.get('available')) else _TODAY_TTL_PARTIAL
        with _TODAY_CACHE_LOCK:
            _TODAY_CACHE[cache_key] = {'ts': time.time(), 'ttl': ttl, 'data': copy.deepcopy(result)}
    return result