# -*- coding: utf-8 -*-
"""CR 新增 / 解决趋势（近 N 天）的确定性回答。

数据来自项目快照的 `daily_stats`（只统计 Bug 单：新增 = 创建日期落在当天，解决 = 解决日期落在当天）。
用户在问答里要的是「能直接看的表」：汇总 + 每日明细 + 几条观察，而不是一句"整体呈上升趋势"。

对外：
  is_trend_question(question) -> bool
  parse_days(question, default=14) -> int
  answer_for(project_key, days=14) -> Optional[str]
"""
from __future__ import annotations

import datetime
import re
from typing import Any, Dict, List, Optional

# 必须点名 CR / Bug 类对象
_TREND_OBJ = re.compile(r'(?<![a-z0-9])(?:cr|crs|bug|bugs)(?![a-z0-9])|缺陷|问题单', re.I)
# 量词：新增 / 解决 / 关闭 / 修复 / 趋势
_TREND_WORD = re.compile(r'新增|新报|解决|关闭|修复|趋势|trend', re.I)
# 明确是 CR 状态类指标时不被趋势接管（解决率 / 健康分 / 未解决数）
_STATUS_HINT = re.compile(r'解决率|健康分|未解决|blocker|critical|稳定性|死机|重启|冻屏|崩溃', re.I)
_DAYS_RE = re.compile(r'(?:近|最近|过去|前)\s*(\d{1,5})\s*(天|日|周)')
_CN_NUM = {'一': 1, '两': 2, '二': 2, '三': 3, '四': 4, '五': 5, '六': 6, '七': 7,
           '八': 8, '九': 9, '十': 10, '十四': 14, '二十': 20, '三十': 30}
_CN_DAYS_RE = re.compile(r'(?:近|最近|过去)\s*([一二两三四五六七八九十]{1,2})\s*(天|日|周)')

DEFAULT_DAYS = 14
MAX_DAYS = 120


def is_trend_question(question: str) -> bool:
    q = question or ''
    if not _TREND_OBJ.search(q) or not _TREND_WORD.search(q):
        return False
    if _STATUS_HINT.search(q):
        return False
    # 有明确时间窗（近20天 / 最近7天 / 近两周），或同时问了新增 + 解决，或明确说趋势
    if _DAYS_RE.search(q) or _CN_DAYS_RE.search(q):
        return True
    if '趋势' in q or 'trend' in q.lower():
        return True
    has_new = ('新增' in q) or ('新报' in q)
    has_done = any(w in q for w in ('解决', '关闭', '修复'))
    return has_new and has_done


def parse_days(question: str, default: int = DEFAULT_DAYS) -> int:
    q = question or ''
    m = _DAYS_RE.search(q)
    if m:
        n = int(m.group(1))
        if m.group(2) == '周':
            n *= 7
        return max(1, min(n, MAX_DAYS))
    m = _CN_DAYS_RE.search(q)
    if m and m.group(1) in _CN_NUM:
        n = _CN_NUM[m.group(1)]
        if m.group(2) == '周':
            n *= 7
        return max(1, min(n, MAX_DAYS))
    if ('最近' in q) or ('近期' in q):
        return 7
    return default


def _fmt_day(iso: str) -> str:
    return iso[5:] if len(iso) >= 10 else iso


def _peak(rows: List[Dict[str, Any]], field: str):
    best_d = ''
    best_v = 0
    for d in rows:
        v = int(d.get(field) or 0)
        if v > best_v:
            best_v, best_d = v, d.get('date') or ''
    return best_d, best_v


def answer_for(project_key: str, days: int = DEFAULT_DAYS) -> Optional[str]:
    """生成近 N 天 CR 新增/解决的 Markdown 回答；没有快照返回 None。"""
    try:
        from services.pa_snapshot import load_snapshot
    except Exception:
        return None
    snap = load_snapshot(project_key) or {}
    if not snap:
        return None
    name = snap.get('project_name') or project_key
    ds = [d for d in (snap.get('daily_stats') or [])
          if isinstance(d, dict) and d.get('date')]
    if not ds:
        return ('**%s 的 CR 新增 / 解决**：快照里没有每日趋势数据，请先在项目助手重新拉取一次 CR。'
                % name)
    ds.sort(key=lambda x: str(x.get('date')))
    days = max(1, min(int(days or DEFAULT_DAYS), MAX_DAYS))

    gen = str(snap.get('generated_at') or '')[:10]
    try:
        end = datetime.date.fromisoformat(gen) if gen else None
    except ValueError:
        end = None
    if end is None:
        try:
            end = datetime.date.fromisoformat(str(ds[-1].get('date')))
        except ValueError:
            end = datetime.date.today()
    start = end - datetime.timedelta(days=days - 1)
    s_iso, e_iso = start.isoformat(), end.isoformat()
    rows = [d for d in ds if s_iso <= str(d.get('date')) <= e_iso]
    last_data = str(ds[-1].get('date'))[:10]

    new_sum = sum(int(d.get('new_count') or 0) for d in rows)
    res_sum = sum(int(d.get('resolved_count') or 0) for d in rows)
    net = res_sum - new_sum
    active_days = sum(1 for d in rows if (int(d.get('new_count') or 0) + int(d.get('resolved_count') or 0)) > 0)

    health = snap.get('health') or {}
    stats = snap.get('stats') or {}
    unresolved = stats.get('unresolved')
    if unresolved is None:
        unresolved = (snap.get('summary') or {}).get('total_unresolved')

    head = ('**%s（%s）近 %d 天 CR 新增 / 解决**（%s ~ %s；数据截至 %s）'
            % (name, project_key, days, s_iso, e_iso, last_data))
    lines = [head, '']

    if net > 0:
        net_txt = '解决比新增多 **%d** 条，未解决净减少 %d 条' % (net, net)
    elif net < 0:
        net_txt = '新增比解决多 **%d** 条，未解决净增加 %d 条' % (-net, -net)
    else:
        net_txt = '新增与解决持平，未解决数量不变'

    lines.append('| 指标 | 数值 |')
    lines.append('|---|---|')
    lines.append('| 新增 CR（Bug 单） | **%d** 条（日均 %.1f 条/天） |' % (new_sum, new_sum / float(days)))
    lines.append('| 已解决 CR | **%d** 条（日均 %.1f 条/天） |' % (res_sum, res_sum / float(days)))
    lines.append('| 净变化 | %s |' % net_txt)

    if unresolved is not None:
        un_txt = '| 当前未解决 | %d 条' % int(unresolved)
        if health.get('score') is not None:
            un_txt += '（健康分 %s%s）' % (
                health.get('score'), (' · ' + health['label']) if health.get('label') else '')
        lines.append(un_txt + ' |')
    lines.append('| 有数据的天数 | %d / %d 天 |' % (len(rows), days))
    lines.append('')

    if rows:
        lines.append('**每日明细**（%s）' % ('含新增或解决记录的天' if active_days else '无记录'))
        lines.append('')
        lines.append('| 日期 | 新增 | 解决 |')
        lines.append('|---|---:|---:|')
        for d in rows:
            lines.append('| %s | %d | %d |' % (
                _fmt_day(str(d.get('date'))), int(d.get('new_count') or 0),
                int(d.get('resolved_count') or 0)))
        lines.append('')
    else:
        lines.append('该时间窗内 **没有** 新增或解决记录。')
        lines.append('')

    # 观察：峰值 + 最近 7 天
    bullets = []
    pd_new, pv_new = _peak(rows, 'new_count')
    pd_res, pv_res = _peak(rows, 'resolved_count')
    if pv_new:
        bullets.append('新增峰值在 **%s（%d 条）**' % (_fmt_day(pd_new), pv_new))
    if pv_res:
        bullets.append('解决高峰在 **%s（%d 条）**' % (_fmt_day(pd_res), pv_res))
    last7_start = (end - datetime.timedelta(days=6)).isoformat()
    l7 = [d for d in rows if str(d.get('date')) >= last7_start]
    if l7:
        l7_new = sum(int(d.get('new_count') or 0) for d in l7)
        l7_res = sum(int(d.get('resolved_count') or 0) for d in l7)
        bullets.append('最近 7 天（%s ~ %s）：新增 %d 条、解决 %d 条'
                       % (_fmt_day(last7_start), _fmt_day(e_iso), l7_new, l7_res))
    if bullets:
        lines.append('**观察**')
        for b in bullets:
            lines.append('- ' + b)
        lines.append('')

    lines.append('口径：只统计 Bug 单；新增按创建日期、解决按解决日期落在当天计数。')
    return '\n'.join(lines)