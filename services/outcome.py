# -*- coding: utf-8 -*-
"""转型成效台账：度量「AI 到底帮交付做了什么」，不是「生成了多少报告」。

对应 SPM AI Transformation 的第三条原则 **Outcome Before Activity**：
报告数量、问答次数属于 activity，只能证明在用；真正要盯的是
  - 事情有没有被提前摆上桌（提前量）
  - 摆上桌的事情有没有被关掉（闭环率）
  - 有没有真的省下人的整编时间（替代工时）
  - 治理动作有没有发生（Gate 签核）

数据全部来自本地已有记录：
  report_action_ledger  行动台账（first_seen / due / status / closed_at）
  report_action_runs    每次日报整编的记录
  project_gate_signoff  门禁签核
不触网、不调 LLM，口径在 BASIS 里写清楚，可被质疑。
"""
import datetime
import time

from db import report_actions as db_actions
from db import gates as db_gates

# 一次日报整编，人工从拉数到排版大约 25 分钟；口径对外必须写出来
MINUTES_PER_DAILY = 25
WEEK_DAYS = 7

BASIS = [
    '周口径：ISO 周，周一 00:00 到周日 24:00。',
    '提前量：本周首次出现的行动项，从首次出现到截止日的天数（只统计非负）。',
    '闭环率：本周关闭条数 ÷ 周初在册未关闭条数。',
    '替代工时：日报整编次数 × %d 分钟估算，不含周报与临时汇报。' % MINUTES_PER_DAILY,
    '签核：本周 Gate 准入项的签核次数（通过 / 放宽 / 驳回都算）。',
]


def _d(value):
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    s = str(value or '').strip()[:10]
    try:
        return datetime.datetime.strptime(s, '%Y-%m-%d').date()
    except Exception:
        return None


def _monday(day):
    return day - datetime.timedelta(days=day.weekday())


def _week_label(day):
    iso = day.isocalendar()
    return '%d-W%02d' % (iso[0], iso[1])


def _ts(day):
    return time.mktime(datetime.datetime(day.year, day.month, day.day).timetuple())


def _num(value):
    try:
        return float(value or 0)
    except Exception:
        return 0.0


def _empty_week(monday):
    return {
        'week': _week_label(monday),
        'start': monday.isoformat(),
        'end': (monday + datetime.timedelta(days=WEEK_DAYS - 1)).isoformat(),
        'new_actions': 0,
        'lead_days': None,
        'closed': 0,
        'open_at_start': 0,
        'closure_rate': None,
        'reports': 0,
        'hours': 0.0,
        'signoffs': 0,
    }


def weekly(project_key=None, weeks=8, today=None):
    """最近 N 周的成效指标，最新一周在前。"""
    today = _d(today) or datetime.date.today()
    weeks = max(1, min(int(weeks or 8), 26))
    key = str(project_key or '').strip().upper()

    this_monday = _monday(today)
    buckets = []
    for i in range(weeks - 1, -1, -1):
        monday = this_monday - datetime.timedelta(days=WEEK_DAYS * i)
        buckets.append(_empty_week(monday))
    index = {b['start']: b for b in buckets}

    rows = db_actions.list_ledger(key or None)

    # 每周一条一条归位：新增（first_seen）、关闭（closed_at）、周初在册
    leads = {b['start']: [] for b in buckets}
    for row in rows:
        first = _d(row.get('first_seen'))
        due = _d(row.get('due'))
        closed = _num(row.get('closed_at'))
        status = str(row.get('status') or '')

        if first:
            monday = _monday(first)
            b = index.get(monday.isoformat())
            if b is not None:
                b['new_actions'] += 1
                if due:
                    gap = (due - first).days
                    if gap >= 0:
                        leads[b['start']].append(gap)

        # 周初在册：本周一之前就存在，且本周一还没关
        for b in buckets:
            start = _d(b['start'])
            if first and first > start:
                continue
            still_open = (status == 'open') or (closed >= _ts(start))
            if still_open:
                b['open_at_start'] += 1

        if closed:
            cday = datetime.date.fromtimestamp(closed)
            b = index.get(_monday(cday).isoformat())
            if b is not None:
                b['closed'] += 1

    for b in buckets:
        gaps = leads[b['start']]
        b['lead_days'] = round(sum(gaps) / float(len(gaps)), 1) if gaps else None
        b['closure_rate'] = (round(b['closed'] / float(b['open_at_start']), 3)
                             if b['open_at_start'] else None)

    # 整编次数：一次 (project_key, report_date) 算一次
    since = (this_monday - datetime.timedelta(days=WEEK_DAYS * (weeks - 1))).isoformat()
    for run in db_actions.list_runs(key or None, since_date=since):
        day = _d(run.get('report_date'))
        if not day:
            continue
        b = index.get(_monday(day).isoformat())
        if b is not None:
            b['reports'] += 1
    for b in buckets:
        b['hours'] = round(b['reports'] * MINUTES_PER_DAILY / 60.0, 1)

    # 签核次数
    since_ts = _ts(_d(since))
    for s in db_gates.list_signoffs(key or None, since_ts=since_ts):
        at = _num(s.get('signed_at'))
        if not at:
            continue
        day = datetime.date.fromtimestamp(at)
        b = index.get(_monday(day).isoformat())
        if b is not None:
            b['signoffs'] += 1

    current = buckets[-1]
    prev = buckets[-2] if len(buckets) > 1 else _empty_week(
        this_monday - datetime.timedelta(days=WEEK_DAYS))

    def _delta(field):
        a, b = current.get(field), prev.get(field)
        if a is None or b is None:
            return None
        return round(float(a) - float(b), 1)

    delta = {f: _delta(f) for f in
             ('new_actions', 'lead_days', 'closed', 'closure_rate', 'reports', 'hours', 'signoffs')}

    totals = {
        'new_actions': sum(b['new_actions'] for b in buckets),
        'closed': sum(b['closed'] for b in buckets),
        'reports': sum(b['reports'] for b in buckets),
        'hours': round(sum(b['hours'] for b in buckets), 1),
        'signoffs': sum(b['signoffs'] for b in buckets),
    }

    return {
        'project_key': key,
        'weeks': weeks,
        'as_of': today.isoformat(),
        'week': current['week'],
        # 本周还没过完，环比天然偏低，前端要标出来，避免被读成「衰退」
        'in_progress': today.weekday() < WEEK_DAYS - 1,
        'current': current,
        'prev': prev,
        'delta': delta,
        'series': buckets,
        'totals': totals,
        'basis': BASIS,
        'text': _text(current),
    }


def _text(cur):
    """一句话结论，给日报和口头汇报直接用。"""
    parts = []
    if cur['new_actions']:
        lead = '，平均提前 %.1f 天' % cur['lead_days'] if cur['lead_days'] is not None else ''
        parts.append('本周提前摆出 %d 项行动%s' % (cur['new_actions'], lead))
    if cur['closed']:
        rate = '，闭环率 %d%%' % round(cur['closure_rate'] * 100) if cur['closure_rate'] else ''
        parts.append('关闭 %d 项%s' % (cur['closed'], rate))
    if cur['reports']:
        parts.append('替代人工整编 %d 次（约 %.1f 小时）' % (cur['reports'], cur['hours']))
    if cur['signoffs']:
        parts.append('门禁签核 %d 次' % cur['signoffs'])
    if not parts:
        return '本周还没有可度量的产出，先跑一次日报把行动台账建起来。'
    return '；'.join(parts) + '。'