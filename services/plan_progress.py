# -*- coding: utf-8 -*-
"""计划进度（bring up / SW / HW 里程碑）的确定性回答。

背景：知识库问答里点名项目 + 「多少 / 状态」这类措辞会被 CR 快照接管，
"Arceau Lite 的 bringup 完成度是多少" 于是被答成 bug 解决率。
这里把进度类问题单独接出来，直接读「计划」模块的节点状态算百分比，
不经过 LLM，避免口径漂移。
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# 进度类关键词：命中即说明用户要的是里程碑进度，而不是 bug 统计
PROGRESS_WORDS = (
    'bringup', 'bring up', 'bring-up', 'bring  up',
    '完成度', '进度', '百分比', '百分之', '完成了多少', '完成情况',
    '里程碑', 'milestone', '计划完成', '排期', 'schedule',
)

# 明确问 bug/CR 的措辞：即使带了进度词也交给 CR 快照
_CR_HINT = re.compile(r'\bcrs?\b|\bbugs?\b|blocker|critical|未解决|解决率|健康分', re.I)

# 项目别名 → 计划的 meta.projectKey
_PROJECT_ALIASES = (
    ('arceau', 'EKARCEAULT'),
    ('ekarceault', 'EKARCEAULT'),
    ('santos', 'EKSANTOS'),
    ('eksantos', 'EKSANTOS'),
    ('moto', None),      # 未配置计划时按全部计划兜底
)

# 计划名范围词 → 计划名包含的关键字
_SCOPE_RULES = (
    (('bringup', 'bring up', 'bring-up', 'bring  up'), 'bring up'),
    (('sw', 'software', '软件'), 'Device SW'),
    (('hw', 'hardware', '硬件'), 'Device HW'),
    (('app', 'companion', '应用'), 'Companion APP'),
    (('mr0',), 'MR0'),
)


def is_progress_question(question: str) -> bool:
    q = (question or '').lower()
    if not q:
        return False
    if not any(w in q for w in PROGRESS_WORDS):
        return False
    # 明确在问 bug/CR 指标时不接管（例如「bug 解决进度」）
    return not _CR_HINT.search(q)


def _project_key(question: str) -> Optional[str]:
    q = (question or '').lower()
    for alias, key in _PROJECT_ALIASES:
        if alias in q:
            return key
    return None


def _scope_of(question: str) -> Optional[str]:
    q = (question or '').lower()
    for words, scope in _SCOPE_RULES:
        for w in words:
            if w.isascii() and w.isalpha() and len(w) <= 4:
                # 短英文缩写按词边界匹配，避免 'sw' 命中 switching、'app' 命中 happy
                if re.search(r'(?<![a-z])%s(?![a-z])' % re.escape(w), q):
                    return scope
            elif w in q:
                return scope
    return None


def _load_plans(user_id: int) -> List[Dict[str, Any]]:
    try:
        from routes.plans import list_plans
        return list_plans(user_id, limit=200) or []
    except Exception as e:  # 计划模块异常不应影响问答
        logger.debug('读取计划失败: %s', e)
        return []


def _norm_status(node: Dict[str, Any]) -> str:
    s = str(node.get('status') or '').strip().lower()
    if s in ('done', '已完成', '完成', 'closed'):
        return 'done'
    if s in ('in-progress', 'in progress', 'doing', '进行中'):
        return 'in-progress'
    if s in ('delayed', '延期', '已延期', 'overdue'):
        return 'delayed'
    return 'pending'


def _bucket(nodes: List[Dict[str, Any]]) -> Dict[str, Any]:
    counts = {'done': 0, 'in-progress': 0, 'delayed': 0, 'pending': 0}
    for n in nodes:
        counts[_norm_status(n)] = counts.get(_norm_status(n), 0) + 1
    total = len(nodes)
    return {
        'total': total,
        'done': counts['done'],
        'in_progress': counts['in-progress'],
        'delayed': counts['delayed'],
        'pending': counts['pending'],
        'pct': (counts['done'] / total * 100.0) if total else 0.0,
    }


def _fmt_date(ts: Any) -> str:
    try:
        import datetime as _dt
        return _dt.datetime.fromtimestamp(float(ts)).strftime('%Y-%m-%d %H:%M')
    except Exception:
        return ''


def _names(nodes: List[Dict[str, Any]], limit: int = 12) -> str:
    names = [str(n.get('name') or '').strip() for n in nodes]
    names = [n for n in names if n]
    if len(names) > limit:
        return '、'.join(names[:limit]) + f' 等 {len(names)} 项'
    return '、'.join(names)


def answer_for_question(question: str, user_id: int = 1) -> Optional[str]:
    """命中进度问题时返回确定性答案，否则 None。"""
    if not is_progress_question(question):
        return None
    return answer_for(project_key=_project_key(question), scope=_scope_of(question), user_id=user_id)


def answer_for(project_key: Optional[str] = None, scope: Optional[str] = None,
               user_id: int = 1) -> Optional[str]:
    """按项目 key / 计划范围直接出进度答案（知识库智能体的工具入口）。

    智能体里已经知道项目 key 与范围，不需要再从自然语言里猜。
    """
    plans = _load_plans(user_id)
    if not plans:
        return None

    project_key = (project_key or '').strip().upper() or None
    if project_key in ('ARCEAU', 'ARCEAU_LITE', 'ARCEAU LITE'):
        project_key = 'EKARCEAULT'
    scoped = []
    for p in plans:
        meta = p.get('meta') or {}
        key = str(meta.get('projectKey') or '').upper()
        if project_key and key and key != project_key:
            continue
        scoped.append(p)
    if not scoped:
        return None

    if scope:
        picked = [p for p in scoped if scope.lower() in str(p.get('projectName') or '').lower()]
        if picked:
            scoped = picked

    # 逐个计划统计，再汇总
    parts = []
    total_all = done_all = 0
    for p in scoped:
        nodes = p.get('nodes') or []
        b = _bucket(nodes)
        if not b['total']:
            continue
        total_all += b['total']
        done_all += b['done']
        detail = []
        if b['in_progress']:
            detail.append('进行中 %d' % b['in_progress'])
        if b['delayed']:
            detail.append('延期 %d' % b['delayed'])
        if b['pending']:
            detail.append('未开始 %d' % b['pending'])
        if len(scoped) > 1:
            parts.append(
                '- %s：**%.1f%%**（%d/%d 已完成%s）' % (
                    p.get('projectName') or '未命名计划', b['pct'], b['done'], b['total'],
                    '，' + '、'.join(detail) if detail else '')
            )
        # 单计划：head 已给出计划名与百分比，这里只补状态与节点清单，避免重复
        if len(scoped) == 1:
            if detail:
                parts.append('  节点状态：' + '、'.join(detail))
            open_nodes = [n for n in nodes if _norm_status(n) != 'done']
            if open_nodes:
                parts.append('  待完成节点：' + _names(open_nodes))
            done_nodes = [n for n in nodes if _norm_status(n) == 'done']
            if done_nodes:
                parts.append('  已完成节点：' + _names(done_nodes))

    # 只答了某一个计划时，把同项目其它计划的完成度一并列出，避免「100%」被误读成整体完成
    if scope:
        primary_ids = {id(p) for p in scoped}
        others = [p for p in plans
                  if id(p) not in primary_ids
                  and (not project_key or str((p.get('meta') or {}).get('projectKey') or '').upper() == project_key)]
        extra = []
        for p in others:
            b = _bucket(p.get('nodes') or [])
            if b['total']:
                extra.append('%s %.1f%%（%d/%d）' % (
                    p.get('projectName') or '未命名计划', b['pct'], b['done'], b['total']))
        if extra:
            parts.append('')
            parts.append('同项目其它计划：' + '；'.join(extra) + '。')

    if not parts:
        return None

    overall = (done_all / total_all * 100.0) if total_all else 0.0
    project_label = {
        'EKARCEAULT': 'Arceau Lite',
        'EKSANTOS': 'Santos',
    }.get(project_key or '', '')
    scope_label = ''
    if len(scoped) == 1:
        scope_label = ' · ' + str(scoped[0].get('projectName') or '').strip()
    head = '**%s%s 完成度 %.1f%%**（%d/%d 个节点已完成，按「计划」模块的节点状态统计）。' % (
        project_label, scope_label, overall, done_all, total_all)
    head = head.replace('） 完成度', '）完成度')

    updated = max((float(p.get('updatedAt') or 0) for p in scoped), default=0)
    tail = ''
    if updated:
        tail = '\n\n数据时间：%s（计划模块，改节点状态后这里会跟着变）。' % _fmt_date(updated)

    body = '\n'.join(parts)
    return head + '\n\n' + body + tail