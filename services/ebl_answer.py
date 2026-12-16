# -*- coding: utf-8 -*-
"""EBL / DOU（Days of Use）问题的确定性回答。

背景：EBL 曲线是结构化数据（data/ebl_*.json，由 EBL 页从 Looker Studio 同步），
但问答里只有「ebl / 续航 / 电池」这些词才会被注入实时数据。「DOU」不在词表里，
问题就退化成文档检索，捞到几个月前的旧异常记录，答成「仅持续 2 天、截止 10-14」。

这里把 EBL / DOU 类问题直接接到快照上，给出最新值 + 最近几个固件的趋势，
口径写清楚（DOU = 单次充电可用天数，报表指标为 EBL 75th 分位），不经过模型。
"""
from __future__ import annotations

import logging
import re
from typing import Optional

logger = logging.getLogger(__name__)

# DOU / EBL / 续航类提问。
# 用 [a-z0-9] 前后断言而不是 \b：中文紧贴英文时（"的DOU数据"）\b 不成立，会漏识别。
_EBL_Q = re.compile(
    r'(?<![a-z0-9])dou(?![a-z0-9])'
    r'|(?<![a-z0-9])days?\s*of\s*use(?![a-z0-9])'
    r'|使用天数'
    r'|(?<![a-z0-9])ebl(?![a-z0-9])'
    r'|电池寿命|续航|待机|电池|battery|耗电',
    re.I,
)


# 明确问 bug/CR 时不接管（例如「电池相关的 Critical 有几个」）
_CR_HINT = re.compile(r'(?<![a-z0-9])(?:cr|bug|crs|bugs)(?![a-z0-9])|blocker|critical|未解决|解决率|健康分|工单', re.I)


def is_ebl_question(question: str) -> bool:
    q = question or ''
    if not _EBL_Q.search(q):
        return False
    return not _CR_HINT.search(q)


def _match_project(question: str) -> Optional[str]:
    """按项目名 / key 匹配 EBL 项目，返回 project_key。"""
    try:
        from services import ebl_data
    except Exception:
        return None
    q = (question or '').lower()
    projects = ebl_data.project_options() or []
    for p in projects:
        name = str(p.get('name') or '').lower()
        key = str(p.get('key') or '').lower()
        if name and (name in q or name.replace('_', ' ') in q):
            return p.get('key')
        if key and key in q:
            return p.get('key')
    # EKSANTOS -> santos 这类去前缀兜底
    for p in projects:
        key = str(p.get('key') or '').lower()
        if key.startswith('ek') and len(key) > 2 and key[2:] in q:
            return p.get('key')
    return None


def _signed(v) -> str:
    if v is None:
        return '—'
    try:
        f = float(v)
    except (TypeError, ValueError):
        return '—'
    return ('%+.2f' % f).rstrip('0').rstrip('.') if f != 0 else '0'


def _no_data_note(key: str) -> str:
    """项目匹配到了但还没有同步数据时的说明（比退回旧文档更诚实）。"""
    try:
        from services import ebl_data
        project = ebl_data.get_project(key) or {}
    except Exception:
        project = {}
    pname = project.get('name') or key
    return ('**%s 的 EBL / DOU 数据还没有同步**：需要到「EBL 数据」页给该项目配置 '
            'Looker Studio 报表链接并执行一次同步，之后这里会直接给最新固件的使用天数。' % pname)


def answer_for_question(question: str) -> Optional[str]:
    """命中 EBL/DOU 问题且该项目有数据时返回确定性答案，否则 None。"""
    if not is_ebl_question(question):
        return None
    key = _match_project(question)
    if not key:
        return None
    return answer_for_project(key)


def answer_for_project(key: str) -> Optional[str]:
    """按 project_key 直接出 EBL / DOU 答案（知识库智能体的工具入口）。"""
    if not key:
        return None
    try:
        from services import ebl_data
        payload = ebl_data.build_payload(key)
    except Exception as e:
        logger.debug('EBL 问答取数失败: %s', e)
        return None
    if not payload or not payload.get('ok') or not (payload.get('latest') or []):
        return _no_data_note(key)

    try:
        project = ebl_data.get_project(key) or {}
    except Exception:
        project = {}

    summary = payload.get('summary') or {}
    rows = payload.get('latest') or []

    name = project.get('name') or payload.get('name') or key
    unit = summary.get('unit') or '天'
    label = summary.get('metric_label') or 'EBL 75th'
    latest_value = summary.get('latest_value')
    latest_fw = summary.get('latest_firmware') or '—'
    delta = summary.get('latest_delta')
    as_of = (payload.get('source') or {}).get('as_of') or payload.get('captured_at') or '—'

    head = ('**%s · %s（DOU）最新 %s %s**（固件 %s，较上一版 %s %s）。'
            % (name, label, latest_value, unit, latest_fw, _signed(delta), unit))

    lines = [head, '']
    lines.append('| 固件 | %s（%s） | 环比 |' % (label, unit))
    lines.append('|---|---|---|')
    for row in rows:
        d = row.get('delta')
        flag = ''
        if d is not None and abs(float(d)) > 0:
            flag = '改善' if float(d) > 0 else '回退'
        lines.append('| %s | %s | %s%s |' % (
            row.get('firmware') or '—', row.get('value'),
            _signed(d), ('（%s）' % flag) if flag else ''))
    lines.append('')

    if summary.get('avg_latest_3') is not None:
        lines.append('最近 3 个固件均值 %s %s；区间最好 %s %s（%s），最差 %s %s（%s）。' % (
            summary.get('avg_latest_3'), unit, summary.get('best'), unit,
            summary.get('best_firmware') or '—', summary.get('worst'), unit,
            summary.get('worst_firmware') or '—'))
        lines.append('')

    lines.append('口径：DOU（Days of Use）指单次充电可用天数，报表取 75 分位（EBL 75th），'
                 '数值越高越好；数据来自 EBL 页同步的 Looker Studio 曲线，数据时间 %s。' % as_of)

    sync = payload.get('sync') or {}
    freshness = payload.get('freshness') or {}
    if sync.get('status') == 'auth_required':
        lines.append('注意：Looker Studio 登录已失效，以上是上次成功同步的数据，'
                     '需要到 EBL 数据页重新登录同步。')
    elif sync.get('status') == 'error':
        lines.append('注意：最近一次同步失败（%s），以上为 %s 的数据。' % (
            sync.get('message') or '原因未知', payload.get('captured_at') or '上次成功'))
    elif freshness.get('state') == 'stale':
        lines.append('注意：数据已 %s 小时未更新，建议检查 EBL 定时同步任务。'
                     % freshness.get('age_hours'))

    return '\n'.join(lines)