# -*- coding: utf-8 -*-
"""阶段门禁（Gate）：先定义「这一关要满足什么」，再判断「到底过没过」。

对应 SPM AI Transformation 的第一条原则 **Standardize Before Automate**：
先把每个 NPI 阶段的管理目标、验收标准、证据与签署定下来，自动化才有意义。

设计约束：
- 准入口径放在 `TEMPLATES`，改标准改这里，不改判定逻辑；
- 判定是纯函数（吃快照 + 依赖 + 签核），方便单测与回放；
- 能自动算的项（Blocker=0、FAIL 模块=0、外协交付）不给人工留后门；
  判断类项目（评审结论、认证材料、上架材料）必须有人签核，且签核要带依据；
- 所有证据都落到具体数字或单号，不写「基本满足」这种无法核对的话。
"""
from __future__ import annotations

import datetime
import logging

logger = logging.getLogger(__name__)

# (代码, 显示名)。顺序即 NPI 推进顺序。
PHASES = [
    ('CP0', 'CP0 · 设计验证'),
    ('CP1', 'CP1 · 工程验证'),
    ('MR0', 'MR0 · 量产准备'),
    ('SR6', 'SR6 · 软件发布'),
    ('Launch', 'Launch · 上市'),
]
PHASE_CODES = [p[0] for p in PHASES]
PHASE_NAMES = dict(PHASES)

# 每个阶段的准入项模板。metric 为空表示判断类，必须签核。
# threshold 只对 bc_limit 生效。
TEMPLATES = {
    'CP0': [
        {'item_key': 'blocker_zero', 'title': 'Blocker 清零', 'kind': 'metric',
         'metric': 'blocker_zero', 'owner_role': '模块负责人'},
        {'item_key': 'fail_modules_zero', 'title': 'FAIL 模块清零', 'kind': 'metric',
         'metric': 'fail_modules_zero', 'owner_role': '测试负责人'},
        {'item_key': 'bc_limit', 'title': '未解决 BC ≤ 20', 'kind': 'metric',
         'metric': 'bc_limit', 'threshold': 20, 'owner_role': '项目组'},
        {'item_key': 'deps_delivered', 'title': '外协依赖全部交付', 'kind': 'metric',
         'metric': 'dep_delivered', 'owner_role': '项目组'},
        {'item_key': 'design_review', 'title': '设计评审结论已归档', 'kind': 'manual',
         'owner_role': '系统工程师'},
    ],
    'CP1': [
        {'item_key': 'blocker_zero', 'title': 'Blocker 清零', 'kind': 'metric',
         'metric': 'blocker_zero', 'owner_role': '模块负责人'},
        {'item_key': 'fail_modules_zero', 'title': 'FAIL 模块清零', 'kind': 'metric',
         'metric': 'fail_modules_zero', 'owner_role': '测试负责人'},
        {'item_key': 'bc_limit', 'title': '未解决 BC ≤ 10', 'kind': 'metric',
         'metric': 'bc_limit', 'threshold': 10, 'owner_role': '项目组'},
        {'item_key': 'deps_delivered', 'title': '外协依赖全部交付', 'kind': 'metric',
         'metric': 'dep_delivered', 'owner_role': '项目组'},
        {'item_key': 'cert_plan', 'title': '认证测试计划已提交（TTIA / CE）', 'kind': 'manual',
         'owner_role': '认证负责人'},
    ],
    'MR0': [
        {'item_key': 'blocker_zero', 'title': 'Blocker 清零', 'kind': 'metric',
         'metric': 'blocker_zero', 'owner_role': '模块负责人'},
        {'item_key': 'fail_modules_zero', 'title': 'FAIL 模块清零', 'kind': 'metric',
         'metric': 'fail_modules_zero', 'owner_role': '测试负责人'},
        {'item_key': 'bc_limit', 'title': '未解决 BC ≤ 5', 'kind': 'metric',
         'metric': 'bc_limit', 'threshold': 5, 'owner_role': '项目组'},
        {'item_key': 'deps_delivered', 'title': '外协依赖全部交付', 'kind': 'metric',
         'metric': 'dep_delivered', 'owner_role': '项目组'},
        {'item_key': 'fw_release', 'title': '量产固件已签核', 'kind': 'manual',
         'owner_role': '软件负责人'},
    ],
    'SR6': [
        {'item_key': 'blocker_zero', 'title': 'Blocker 清零', 'kind': 'metric',
         'metric': 'blocker_zero', 'owner_role': '模块负责人'},
        {'item_key': 'fail_modules_zero', 'title': 'FAIL 模块清零', 'kind': 'metric',
         'metric': 'fail_modules_zero', 'owner_role': '测试负责人'},
        {'item_key': 'deps_delivered', 'title': '外协依赖全部交付', 'kind': 'metric',
         'metric': 'dep_delivered', 'owner_role': '项目组'},
        {'item_key': 'release_note', 'title': '发布说明与回滚方案已就绪', 'kind': 'manual',
         'owner_role': '软件负责人'},
    ],
    'Launch': [
        {'item_key': 'blocker_zero', 'title': 'Blocker 清零', 'kind': 'metric',
         'metric': 'blocker_zero', 'owner_role': '模块负责人'},
        {'item_key': 'bc_zero', 'title': '未解决 BC 清零', 'kind': 'metric',
         'metric': 'bc_limit', 'threshold': 0, 'owner_role': '项目组'},
        {'item_key': 'fail_modules_zero', 'title': 'FAIL 模块清零', 'kind': 'metric',
         'metric': 'fail_modules_zero', 'owner_role': '测试负责人'},
        {'item_key': 'deps_delivered', 'title': '外协依赖全部交付', 'kind': 'metric',
         'metric': 'dep_delivered', 'owner_role': '项目组'},
        {'item_key': 'store_ready', 'title': '上架材料齐备（Bundle ID / 隐私清单 / OSS 扫描）',
         'kind': 'manual', 'owner_role': '应用负责人'},
    ],
}

STATUS_CN = {
    'met': '已满足',
    'at_risk': '未达标',
    'pending': '待签署',
    'waived': '已豁免',
    'rejected': '已驳回',
    'unknown': '数据不足',
}
# waived 意味着「签字放行」，在就绪度里算通过，但单列出来便于审计
PASS_STATUS = ('met', 'waived')


def _d(value):
    if isinstance(value, datetime.date):
        return value
    if not value:
        return None
    try:
        return datetime.date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _num(v, default=0.0):
    try:
        if v is None or v == '':
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def match_phase(name):
    """把计划表里的里程碑名映射到模板阶段（'CP1 Gate' → 'CP1'）。"""
    n = str(name or '').upper().replace(' ', '')
    if not n:
        return None
    for code in PHASE_CODES:
        if code.upper() in n:
            return code
    if 'LAUNCH' in n or '上市' in n or 'MP' == n:
        return 'Launch'
    return None


def ensure_project(project_key):
    """按模板把该项目的准入项补齐（幂等）。返回补齐后的条目数。"""
    from db import gates as db_gates
    key = str(project_key or '').upper()
    if not key:
        return 0
    existing = {(i['phase'], i['item_key']) for i in db_gates.list_items(key)}
    added = 0
    for phase, items in TEMPLATES.items():
        for it in items:
            if (phase, it['item_key']) in existing:
                continue
            db_gates.upsert_item(key, phase, it)
            added += 1
    return added


def _snap_metrics(project_key):
    try:
        from services import pa_snapshot
        snap = pa_snapshot.load_snapshot(project_key) or {}
    except Exception:
        logger.warning('[gates] 读取快照失败 %s', project_key, exc_info=True)
        snap = {}
    detail = (snap.get('health') or {}).get('detail') or {}
    stats = snap.get('stats') or {}
    return {
        'snap': snap,
        'blocker': int(_num(detail.get('blocker_count') or
                            (snap.get('summary') or {}).get('blocker_unresolved'))),
        'bc': int(_num(detail.get('bc') or stats.get('bc_unresolved'))),
        'fail': int(_num(detail.get('fail') or stats.get('fail'))),
        'has_data': bool(snap),
        'snap_time': str(snap.get('generated_at') or '')[:19],
    }


def _dep_state(project_key, phase):
    try:
        from services import dependencies
        s = dependencies.summary(project_key)
    except Exception:
        return None
    rows = [r for r in (s.get('items') or [])
            if not phase or phase.upper() in str(r.get('blocks_gate') or '').upper()]
    open_rows = [r for r in rows if r.get('state') not in ('done',)]
    return {
        'total': len(rows),
        'open': len(open_rows),
        'worst': (open_rows[0].get('name') if open_rows else ''),
        'breach_days': max([r.get('breach_days') or 0 for r in open_rows] or [0]),
    }


def _judge(item, metrics, dep, signoff):
    """单项判定：返回 {status, value, evidence, auto}。"""
    metric = item.get('metric') or ''
    auto = False
    value = None
    evidence = ''

    if metric == 'blocker_zero':
        auto = True
        value = metrics['blocker']
        ok = value == 0
        evidence = f"未关闭 Blocker {value} 条"
        status = 'met' if ok else 'at_risk'
    elif metric == 'bc_limit':
        auto = True
        value = metrics['bc']
        limit = _num(item.get('threshold'))
        ok = value <= limit
        evidence = f"未解决 BC {value} 条（阈值 ≤ {int(limit)}）"
        status = 'met' if ok else 'at_risk'
    elif metric == 'fail_modules_zero':
        auto = True
        value = metrics['fail']
        ok = value == 0
        evidence = f"FAIL 模块 {value} 个"
        status = 'met' if ok else 'at_risk'
    elif metric == 'dep_delivered':
        auto = True
        if dep is None:
            status, evidence = 'unknown', '没有外部依赖台账'
        else:
            value = dep['open']
            if dep['total'] == 0:
                status, evidence = 'met', '这个阶段没有登记外部依赖'
            elif value == 0:
                status, evidence = 'met', f"{dep['total']} 条依赖均已交付"
            else:
                status = 'at_risk'
                evidence = f"{value} 条未交付"
                if dep.get('worst'):
                    evidence += f"（最紧：{dep['worst']}"
                    if dep.get('breach_days'):
                        evidence += f"，已越线 {dep['breach_days']} 天"
                    evidence += '）'
    else:
        # 判断类：只看签核。驳回也是一种结论，不能被当成「还没签」。
        value = None
        if signoff and signoff.get('status') in PASS_STATUS + ('rejected',):
            status = signoff['status']
            by = signoff.get('signed_by') or '—'
            at = ''
            try:
                at = datetime.datetime.fromtimestamp(
                    float(signoff.get('signed_at') or 0)).strftime('%Y-%m-%d %H:%M')
            except Exception:
                at = ''
            evidence = f"{by} 于 {at} 签核"
            if signoff.get('evidence_text'):
                evidence += f"：{signoff['evidence_text']}"
        else:
            status, evidence = 'pending', '待签核'

    return {'status': status, 'value': value, 'evidence': evidence, 'auto': auto}


def evaluate(project_key, phase=None, today=None):
    """返回一个阶段的全部准入项 + 就绪度。

    不传 phase 时按计划表的下一个里程碑推断；推断不出来就用第一个没全过的阶段。
    """
    from db import gates as db_gates

    key = str(project_key or '').upper()
    today = _d(today) or datetime.date.today()
    ensure_project(key)

    items = db_gates.list_items(key)
    if not items:
        return {'key': key, 'phase': None, 'phase_name': '', 'readiness': 0,
                'items': [], 'summary': '还没有准入项', 'verdict': 'unknown',
                'blocks': [], 'snap_time': ''}

    phases_present = []
    for it in items:
        if it['phase'] not in phases_present:
            phases_present.append(it['phase'])
    # 按 NPI 推进顺序输出，而不是字母序
    phases_present.sort(key=lambda p: PHASE_CODES.index(p) if p in PHASE_CODES else 99)

    # 当前阶段：优先跟计划表的里程碑走
    picked = None
    try:
        from services import portfolio
        g = portfolio.next_gate(key, today)
        if g:
            picked = match_phase(g.get('name'))
    except Exception:
        picked = None
    # 显式指定阶段时以传入为准（大小写不敏感，但要回填成规范写法，
    # 否则 'Launch' 会因大小写不一致掉进「未登记阶段」的回落分支）
    if phase:
        for p in phases_present:
            if p.upper() == str(phase).upper():
                picked = p
                break
    if not picked or picked not in phases_present:
        picked = phases_present[0]

    metrics = _snap_metrics(key)
    dep = _dep_state(key, picked)
    signs = db_gates.latest_signoffs(key, picked)

    rows = []
    for it in [i for i in items if i['phase'] == picked]:
        j = _judge(it, metrics, dep, signs.get(it['item_key']))
        rows.append({
            'item_key': it['item_key'],
            'title': it['title'],
            'kind': it['kind'],
            'metric': it['metric'],
            'threshold': it['threshold'],
            'owner_role': it['owner_role'],
            'required': bool(it['required']),
            'status': j['status'],
            'status_cn': STATUS_CN.get(j['status'], j['status']),
            'value': j['value'],
            'evidence': j['evidence'],
            'auto': j['auto'],
            'signoff': signs.get(it['item_key']),
        })

    required = [r for r in rows if r['required']]
    passed = [r for r in required if r['status'] in PASS_STATUS]
    readiness = round(len(passed) / len(required), 3) if required else 0
    blocks = [r for r in required if r['status'] in ('at_risk', 'rejected')]
    pending = [r for r in required if r['status'] == 'pending']
    unknown = [r for r in required if r['status'] == 'unknown']

    if blocks:
        verdict = 'blocked'
        summary = (f"{len(blocks)} 项未达标，卡在「{blocks[0]['title']}」"
                   f"（{blocks[0]['evidence']}）")
    elif pending:
        verdict = 'incomplete'
        summary = f"{len(pending)} 项待签核，其中「{pending[0]['title']}」还没有人确认"
    elif unknown:
        verdict = 'incomplete'
        summary = f"{len(unknown)} 项缺数据，无法判断"
    else:
        verdict = 'ready'
        summary = '准入项全部满足，可以进 Gate 评审'

    return {
        'key': key,
        'phase': picked,
        'phase_name': PHASE_NAMES.get(picked, picked),
        'readiness': readiness,
        'items': rows,
        'blocks': blocks,
        'verdict': verdict,
        'verdict_cn': {'blocked': '未达标', 'incomplete': '待补齐', 'ready': '可放行'}.get(verdict, verdict),
        'summary': summary,
        'phases': [{'code': p, 'name': PHASE_NAMES.get(p, p),
                    'count': len([i for i in items if i['phase'] == p])}
                   for p in phases_present],
        'snap_time': metrics.get('snap_time') or '',
        'dep': dep,
    }


def sign(project_key, phase, item_key, status='met', signed_by='',
         evidence_text='', evidence_ref='', note=''):
    """记录一次签核。判断类项目只有签了才算过；自动项签核用于留痕/豁免。"""
    from db import gates as db_gates
    key = str(project_key or '').upper()
    if not key or not phase or not item_key:
        raise ValueError('project_key / phase / item_key 必填')
    status = str(status or 'met').lower()
    if status not in ('met', 'waived', 'rejected'):
        raise ValueError('status 只能是 met / waived / rejected')
    if status == 'met' and not str(evidence_text or '').strip():
        raise ValueError('签核必须填写依据（evidence_text）')
    return db_gates.add_signoff(key, phase, item_key, status, signed_by,
                                evidence_text=evidence_text,
                                evidence_ref=evidence_ref, note=note)