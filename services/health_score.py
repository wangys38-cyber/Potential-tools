# -*- coding: utf-8 -*-
"""项目健康度算法（V10.0 单一实现）。

原先算法只写在 services/project_status_sync.py 的 `_health_score` 里，
快照历史归档、周对比、测试都需要同一套口径，因此抽到这里作为唯一来源：

    基础分 100
    - 未解决 BC：每个 5 分，最多 40 分
    - 未解决 CR 占比 > 30%：超出部分 × 50，最多 20 分
    - FAIL 模块占比 > 20%：超出部分 × 50，最多 25 分
    - 未解决 Blocker：每个 3 分，最多 15 分

与 static/js/project_assistant.js 的前端算法保持一致，改动必须同时核对前端。
"""

BC_UNIT = 5
BC_CAP = 40
RATE_THRESHOLD = 0.3
RATE_UNIT = 50
RATE_CAP = 20
FAIL_THRESHOLD = 0.2
FAIL_UNIT = 50
FAIL_CAP = 25
BLOCKER_UNIT = 3
BLOCKER_CAP = 15


def health_score(snap):
    """返回 (score, 明细)。snap 为项目快照 dict。"""
    stats = (snap or {}).get('stats', {}) or {}
    total = stats.get('total', 0) or 0
    unresolved = stats.get('unresolved', 0) or 0
    bc = stats.get('bc_unresolved', 0) or 0
    fail_n = stats.get('fail', 0) or 0
    pass_n = stats.get('pass', 0) or 0

    score = 100
    bc_penalty = min(bc * BC_UNIT, BC_CAP)
    score -= bc_penalty

    rate_penalty = 0
    if total > 0:
        unresolved_rate = unresolved / total
        if unresolved_rate > RATE_THRESHOLD:
            rate_penalty = min((unresolved_rate - RATE_THRESHOLD) * RATE_UNIT, RATE_CAP)
            score -= rate_penalty

    fail_penalty = 0
    total_modules = fail_n + pass_n
    if total_modules > 0:
        fail_rate = fail_n / total_modules
        if fail_rate > FAIL_THRESHOLD:
            fail_penalty = min((fail_rate - FAIL_THRESHOLD) * FAIL_UNIT, FAIL_CAP)
            score -= fail_penalty

    blocker_count = sum(
        1 for it in ((snap or {}).get('unresolved_bc') or [])
        if str(it.get('sev') or '').strip().lower() == 'blocker'
        and str(it.get('status') or '') not in ('Resolved', 'Closed')
    )
    blocker_penalty = min(blocker_count * BLOCKER_UNIT, BLOCKER_CAP)
    score -= blocker_penalty

    score = max(0, min(100, round(score)))
    return score, {
        'total': total, 'unresolved': unresolved, 'bc': bc,
        'fail': fail_n, 'pass': pass_n,
        'bc_penalty': bc_penalty,
        'rate_penalty': round(rate_penalty),
        'fail_penalty': round(fail_penalty),
        'blocker_count': blocker_count,
        'blocker_penalty': blocker_penalty,
    }


def health_label(score):
    if score >= 80:
        return '健康'
    if score >= 60:
        return '关注'
    return '风险'


def health_snapshot(snap):
    """给历史归档/对比用的精简指标：分数 + 关键计数 + 判定标签。"""
    score, detail = health_score(snap)
    stats = (snap or {}).get('stats', {}) or {}
    return {
        'score': score,
        'label': health_label(score),
        'total': detail['total'],
        'unresolved': detail['unresolved'],
        'unresolved_rate': round(detail['unresolved'] / detail['total'] * 100, 1) if detail['total'] else 0.0,
        'bc_unresolved': detail['bc'],
        'blocker_count': detail['blocker_count'],
        'fail': detail['fail'],
        'pass': detail['pass'],
        'modules': len((snap or {}).get('modules') or []),
    }
