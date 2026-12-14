# -*- coding: utf-8 -*-
"""数据质量门（V12 P1-3）：报告生成前的非阻断检查。

与 snapshot_contract 的分工：
    契约层在快照落盘/文档入库时抛错，属于「结构不合格，不许发」；
    质量门在报告生成前做业务口径体检，属于「可能有错，标出来给人看」，不阻断。
"""
from datetime import datetime

STALE_HOURS = 30
MISSING_RATE_WARN = 0.10


def _to_dt(value):
    if isinstance(value, datetime):
        return value
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value)
        except (ValueError, OSError):
            return None
    if isinstance(value, str):
        for fmt in ('%Y-%m-%d %H:%M', '%Y-%m-%d %H:%M:%S', '%Y-%m-%d'):
            try:
                return datetime.strptime(value.strip(), fmt)
            except ValueError:
                continue
    return None


def _issue(code, message, level='warn'):
    return {'code': code, 'level': level, 'message': message}


def check_snapshot(snap, now=None):
    """返回 {ok, issues, checked_at, metrics}；任何异常只记录不抛出。"""
    now = now or datetime.now()
    issues = []
    metrics = {
        'age_hours': None,
        'total': None,
        'unresolved_bc': None,
        'module_missing_rate': None,
        'bc_missing_rate': None,
    }
    if not isinstance(snap, dict) or not snap:
        return {
            'ok': False,
            'issues': [_issue('snapshot.empty', '快照为空或不是 dict', 'error')],
            'checked_at': now.strftime('%Y-%m-%d %H:%M'),
            'metrics': metrics,
        }

    stats = snap.get('stats') if isinstance(snap.get('stats'), dict) else {}
    modules = snap.get('modules') if isinstance(snap.get('modules'), list) else []
    bcs = snap.get('unresolved_bc') if isinstance(snap.get('unresolved_bc'), list) else []

    # 1) 新鲜度
    generated = _to_dt(snap.get('generated_at'))
    if generated is None:
        issues.append(_issue('freshness.unknown', '快照缺少可解析的 generated_at', 'error'))
    else:
        age = (now - generated).total_seconds() / 3600.0
        metrics['age_hours'] = round(age, 1)
        if age > STALE_HOURS:
            issues.append(_issue(
                'freshness.stale',
                '快照已 %.1f 小时未更新（阈值 %d 小时）' % (age, STALE_HOURS)))

    # 2) 总数勾稽
    total = snap.get('total')
    metrics['total'] = total
    if isinstance(total, int) and stats.get('total') != total:
        issues.append(_issue(
            'total.mismatch',
            'stats.total=%r 与快照 total=%r 不一致' % (stats.get('total'), total)))

    # 3) BC 数量与清单长度
    bc_declared = stats.get('bc_unresolved')
    metrics['unresolved_bc'] = bc_declared
    if isinstance(bc_declared, int) and bc_declared != len(bcs):
        level = 'error' if (bc_declared > 0 and not bcs) else 'warn'
        issues.append(_issue(
            'bc.mismatch',
            'stats.bc_unresolved=%r 但清单有 %d 条' % (bc_declared, len(bcs)), level))

    # 4) 模块 fail/pass 合计
    fail_n = stats.get('fail')
    pass_n = stats.get('pass')
    declared_modules = stats.get('modules')
    if isinstance(fail_n, int) and isinstance(pass_n, int) and isinstance(declared_modules, int):
        if fail_n + pass_n != declared_modules:
            issues.append(_issue(
                'modules.sum',
                'fail(%d)+pass(%d) != modules(%d)' % (fail_n, pass_n, declared_modules)))

    # 5) 关键字段缺失率
    if modules:
        missing = sum(1 for m in modules if not str((m or {}).get('module') or '').strip())
        rate = missing / float(len(modules))
        metrics['module_missing_rate'] = round(rate, 3)
        if rate > MISSING_RATE_WARN:
            issues.append(_issue(
                'modules.fields',
                '模块关键字段缺失率 %.0f%%（%d/%d）' % (rate * 100, missing, len(modules)),
                'error' if rate >= 0.5 else 'warn'))
    if bcs:
        missing = sum(1 for b in bcs
                      if not str((b or {}).get('id') or '').strip()
                      or ('sev' not in (b or {}) and 'sev_raw' not in (b or {})))
        rate = missing / float(len(bcs))
        metrics['bc_missing_rate'] = round(rate, 3)
        if rate > MISSING_RATE_WARN:
            issues.append(_issue(
                'bc.fields',
                'BC 关键字段缺失率 %.0f%%（%d/%d）' % (rate * 100, missing, len(bcs)),
                'error' if rate >= 0.5 else 'warn'))

    return {
        'ok': not issues,
        'issues': issues,
        'checked_at': now.strftime('%Y-%m-%d %H:%M'),
        'metrics': metrics,
    }


def insert_notice(markdown, quality):
    """把「数据待核验」提示插到报告标题之后，不改变原有段落顺序。"""
    md = markdown if isinstance(markdown, str) else ''
    if not quality or quality.get('ok') or not quality.get('issues'):
        return md
    issues = quality['issues']
    detail = '；'.join(i.get('message', '') for i in issues[:4])
    notice = '> ⚠️ **数据待核验（%d 项）**：%s\n' % (len(issues), detail)
    lines = md.splitlines()
    if lines and lines[0].startswith('# '):
        return '\n'.join([lines[0], '', notice] + lines[1:]) + ('\n' if md.endswith('\n') else '')
    return notice + '\n' + md
