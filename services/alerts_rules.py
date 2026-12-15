# -*- coding: utf-8 -*-
"""系统级主动预警：日报漏发、快照过期、BC 突增、Gate 逾期、投递连续失败。

与 services/project_assistant.check_project_alerts（项目内 CR 预警）不同，
这里管的是「工具本身有没有在正常工作」和「有什么必须今天就动」：

- 只在「需要动作」时发，不做日报式汇总；
- 同规则同项目 6 小时内只发一次（静默窗口），避免刷屏；
- 每条规则可单独关，开关落在 data/scheduler/alert_rules.json；
- 发送失败不吞掉：写 logs/alerts.jsonl，并在 /api/system/alerts 里可查。

刻意的边界：只提醒，不自动补发日报——错过该怎么补由人决定。
"""
import datetime
import json
import logging
import os
import threading
import time

logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCHEDULER_DIR = os.path.join(BASE_DIR, 'data', 'scheduler')
STATE_FILE = os.path.join(SCHEDULER_DIR, 'alerts_state.json')
RULES_FILE = os.path.join(SCHEDULER_DIR, 'alert_rules.json')
JSONL_FILE = os.path.join(BASE_DIR, 'logs', 'alerts.jsonl')

SILENCE_HOURS = 6          # 同规则同项目静默窗口
SNAPSHOT_STALE_HOURS = 30  # 快照多久算过期
BC_SPIKE_DELTA = 3         # 24h 净增多少条算突增
# BC 突增只盯这些项目（留空 = 全部项目）。目前只看 Arceau Lite；
# 以后要扩到别的项目，把 EK 号加进来即可。
BC_SPIKE_PROJECTS = ('EKARCEAULT',)
GATE_OVERDUE_DAYS = 1      # Gate 逾期几天以上才报
REPORT_MISSED_GRACE_H = 2  # 计划时间后多久仍未成功算漏发
LOOP_INTERVAL = 600        # 后台巡检间隔（秒）
FIRST_DELAY = 150          # 启动后首次巡检延迟，避开冷启动高峰
RUNS_WINDOW_DAYS = 7

RULES = {
    'report_missed': {
        'name': '日报未生成',
        'desc': '计划时间 2 小时后仍无当天成功记录（只提醒，不自动补发）',
        'severity': 'high',
    },
    'snapshot_stale': {
        'name': '快照过期',
        'desc': f'项目快照超过 {SNAPSHOT_STALE_HOURS} 小时未更新',
        'severity': 'high',
    },
    'bc_spike': {
        'name': 'BC 突增',
        'desc': f'未解决 BC 较上一次快照净增 ≥{BC_SPIKE_DELTA} 条（当前仅 Arceau Lite）',
        'severity': 'medium',
    },
    'gate_overdue': {
        'name': 'Gate 逾期且行动未关',
        'desc': 'Gate 过计划日 1 天以上，行动台账里仍有未关闭项',
        'severity': 'high',
    },
    'delivery_flapping': {
        'name': '投递连续失败',
        'desc': '同一任务连续 2 次投递失败',
        'severity': 'high',
    },
    'ai_budget': {
        'name': 'AI 用量超月度阈值',
        'desc': '本月 token 或调用数达到阈值（只提醒，不阻断）',
        'severity': 'medium',
    },
}
DEFAULT_ENABLED = {rid: True for rid in RULES}

_FILE_LOCK = threading.RLock()


# ---------------- 开关 / 状态 / 日志 ----------------

def _read_json(path, default):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except Exception as e:
        logger.warning('读取 %s 失败: %s', path, e)
        return default


def _write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def rule_settings():
    """{rule_id: {'enabled': bool, ...元信息}}，默认全开。"""
    saved = _read_json(RULES_FILE, {}) or {}
    out = {}
    for rid, meta in RULES.items():
        enabled = saved.get(rid)
        if enabled is None:
            enabled = DEFAULT_ENABLED.get(rid, True)
        out[rid] = dict(meta, id=rid, enabled=bool(enabled))
    return out


def set_rule_enabled(rule_id, enabled):
    if rule_id not in RULES:
        raise ValueError(f'未知规则: {rule_id}')
    saved = _read_json(RULES_FILE, {}) or {}
    saved[rule_id] = bool(enabled)
    _write_json(RULES_FILE, saved)
    return rule_settings()


def _load_state():
    return _read_json(STATE_FILE, {}) or {}


def _save_state(state):
    # 只留最近 30 天的指纹，避免文件无限增长
    cutoff = time.time() - 30 * 86400
    state = {k: v for k, v in state.items()
             if isinstance(v, dict) and (v.get('last_sent') or 0) >= cutoff}
    _write_json(STATE_FILE, state)


def _log_events(events):
    if not events:
        return
    try:
        os.makedirs(os.path.dirname(JSONL_FILE), exist_ok=True)
        with open(JSONL_FILE, 'a', encoding='utf-8') as f:
            for e in events:
                f.write(json.dumps(e, ensure_ascii=False) + '\n')
    except Exception as e:
        logger.error('预警日志写入失败（本次 %s 条未留痕）: %s', len(events), e)


def recent_events(days=RUNS_WINDOW_DAYS):
    """读最近 N 天的告警日志，新→旧。"""
    cutoff = time.time() - days * 86400
    out = []
    try:
        with open(JSONL_FILE, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    e = json.loads(line)
                except Exception:
                    logger.debug("[silent] recent_events 忽略异常", exc_info=True)
                    continue
                if (e.get('ts') or 0) >= cutoff:
                    out.append(e)
    except FileNotFoundError:
        return []
    except Exception as e:
        logger.warning('预警日志读取失败: %s', e)
        return []
    out.sort(key=lambda x: x.get('ts') or 0, reverse=True)
    return out


# ---------------- 规则求值 ----------------

def _plan_dt(day, hhmm):
    try:
        h, m = str(hhmm).split(':')[:2]
        return datetime.datetime.combine(day, datetime.time(int(h), int(m)))
    except Exception:
        return None


def _check_report_missed(now):
    from services import scheduler
    out = []
    today = now.date()
    for t in scheduler.list_tasks() or []:
        if not t.get('enabled') or (t.get('freq') or '') != 'daily':
            continue
        planned = _plan_dt(today, t.get('time'))
        if not planned:
            continue
        if now < planned + datetime.timedelta(hours=REPORT_MISSED_GRACE_H):
            continue
        # 任务本身是今天之后才建的，不算漏
        created = str(t.get('created_at') or '')[:10]
        if created and created >= today.isoformat():
            continue
        last_ok = str(t.get('last_success_at') or '')[:10]
        if last_ok == today.isoformat():
            continue
        out.append({
            'rule': 'report_missed',
            'severity': 'high',
            'project_key': str(t.get('project_key') or '').upper(),
            'fingerprint': f"report_missed:{t.get('id')}:{today.isoformat()}",
            'title': f"{t.get('name') or t.get('id')} 今天的日报没生成",
            'detail': (f"计划 {t.get('time')}，现在已过 {REPORT_MISSED_GRACE_H} 小时仍无今天的成功记录；"
                       f"最近一次成功是 {t.get('last_success_at') or '从未'}。"),
            'link': '/scheduler',
            'action': '到任务页手动补发（本工具不会自动补）',
        })
    return out


def _check_snapshot_stale(now):
    from services import pa_snapshot as pa
    out = []
    for p in pa.list_snapshot_summaries() or []:
        age = p.get('age_hours')
        if age is None or age <= SNAPSHOT_STALE_HOURS:
            continue
        out.append({
            'rule': 'snapshot_stale',
            'severity': 'high',
            'project_key': str(p.get('key') or '').upper(),
            'fingerprint': f"snapshot_stale:{p.get('key')}",
            'title': f"{p.get('name') or p.get('key')} 快照已 {round(age)} 小时没更新",
            'detail': (f"最近一次快照 {p.get('generated_at') or '未知'}，"
                       f"超过 {SNAPSHOT_STALE_HOURS} 小时；这时所有健康分与判断都不可信。"),
            'link': '/multi-monitor',
            'action': '刷新快照，或检查 eDart 同步任务',
        })
    return out


def _check_bc_spike(now):
    from services import forecast
    from services import pa_snapshot as pa
    out = []
    for p in pa.list_snapshot_summaries() or []:
        key = p.get('key')
        # 只对指定项目做 BC 突增判断，避免其它项目的波动天天喊人
        if BC_SPIKE_PROJECTS and str(key or '').upper() not in BC_SPIKE_PROJECTS:
            continue
        try:
            pts = [x for x in forecast.series(key, days=5) if x.get('bc') is not None]
        except Exception:
            logger.debug("[silent] _check_bc_spike 忽略异常", exc_info=True)
            continue
        if len(pts) < 2:
            continue
        cur, prev = pts[-1], pts[-2]
        delta = cur['bc'] - prev['bc']
        if delta < BC_SPIKE_DELTA:
            continue
        out.append({
            'rule': 'bc_spike',
            'severity': 'medium',
            'project_key': str(key or '').upper(),
            'fingerprint': f"bc_spike:{key}:{cur['day']}",
            'title': f"{p.get('name') or key} 未解决 BC 净增 {int(delta)} 条",
            'detail': (f"{prev['day']} {int(prev['bc'])} 条 → {cur['day']} {int(cur['bc'])} 条，"
                       f"一天涨 {int(delta)} 条，先确认是新增缺陷还是回流。"),
            'link': '/multi-monitor',
            'action': '看新增单的来源与模块，必要时当天定级',
        })
    return out


def _check_gate_overdue(now):
    from services import portfolio
    from db import report_actions
    out = []
    for p in _overview_rows():
        key = p.get('key')
        try:
            gate = portfolio.next_gate(key, now.date())
        except Exception:
            gate = None
        if not gate:
            continue
        days_left = int(gate.get('days_left') or 0)
        if days_left > -GATE_OVERDUE_DAYS:
            continue
        try:
            open_actions = report_actions.ledger_summary(key).get('open') or 0
        except Exception:
            open_actions = 0
        if not open_actions:
            continue
        out.append({
            'rule': 'gate_overdue',
            'severity': 'high',
            'project_key': str(key or '').upper(),
            'fingerprint': f"gate_overdue:{key}:{gate.get('name')}:{gate.get('date')}",
            'title': f"{p.get('name') or key} 的 {gate.get('name')} 已过 {-days_left} 天",
            'detail': (f"计划日 {gate.get('date')}，行动台账里还有 {open_actions} 条未关闭；"
                       f"要么重排 Gate，要么把带项过 Gate 的结论写下来。"),
            'link': '/project-assistant',
            'action': '给出带项过 Gate 或顺延的结论',
        })
    return out


def _overview_rows():
    try:
        from services import pa_snapshot as pa
        return pa.list_snapshot_summaries() or []
    except Exception:
        return []


def _check_delivery_flapping(now):
    from services import scheduler
    out = []
    for t in scheduler.list_tasks() or []:
        n = int(t.get('consecutive_fail_count') or 0)
        if n < 2:
            continue
        out.append({
            'rule': 'delivery_flapping',
            'severity': 'high',
            'project_key': str(t.get('project_key') or '').upper(),
            'fingerprint': f"delivery_flapping:{t.get('id')}:{n}",
            'title': f"{t.get('name') or t.get('id')} 连续 {n} 次投递失败",
            'detail': (f"最近一次运行 {t.get('last_run') or '未知'}；"
                       f"连续失败通常是 webhook/邮箱配置或网络问题，不是报告内容问题。"),
            'link': '/scheduler',
            'action': '检查收件人、webhook 与网络后手动补发一次',
        })
    return out


def _check_ai_budget(now):
    """本月 AI 用量达到阈值时提醒一次（同指纹 6 小时内不重复）。"""
    from services.ai import usage as ai_usage
    try:
        status = ai_usage.budget_status(now)
    except Exception as e:
        logger.warning('AI 用量预算检查失败: %s', e)
        return []
    if not status.get('over'):
        return []
    hits = [(k, v) for k, v in (status.get('limits') or {}).items() if v.get('over')]
    if not hits:
        return []
    parts = []
    for key, info in hits:
        label = 'token' if key == 'monthly_tokens' else '调用次数'
        parts.append(f"{label} {info['used']:,} / 阈值 {info['limit']:,}")
    return [{
        'rule': 'ai_budget',
        'severity': 'medium',
        'project_key': '',
        'fingerprint': f"ai_budget:{status.get('month')}:{','.join(k for k, _ in hits)}",
        'title': f"本月 AI 用量已到阈值（{status.get('month')}）",
        'detail': '；'.join(parts) + '。超阈值只提醒，不影响调用；可在 AI 用量页调整阈值或换更省的模型。',
        'link': '/settings',
        'action': '确认是否继续用，必要时调高阈值或换低价模型',
    }]


CHECKS = {
    'report_missed': _check_report_missed,
    'snapshot_stale': _check_snapshot_stale,
    'bc_spike': _check_bc_spike,
    'gate_overdue': _check_gate_overdue,
    'delivery_flapping': _check_delivery_flapping,
    'ai_budget': _check_ai_budget,
}


def evaluate(now=None):
    """跑一遍所有已开启的规则，返回原始告警列表（还没去重）。"""
    now = now or datetime.datetime.now()
    settings = rule_settings()
    alerts = []
    for rid, fn in CHECKS.items():
        if not settings.get(rid, {}).get('enabled'):
            continue
        try:
            alerts.extend(fn(now) or [])
        except Exception as e:
            logger.warning('预警规则 %s 执行失败: %s', rid, e, exc_info=True)
    order = {'high': 0, 'medium': 1, 'low': 2}
    alerts.sort(key=lambda a: (order.get(a.get('severity'), 9), a.get('rule') or ''))
    return alerts


# ---------------- 静默与发送 ----------------

def _is_muted(state, alert, now_ts):
    fp = alert.get('fingerprint') or ''
    rec = state.get(fp)
    if rec and now_ts - (rec.get('last_sent') or 0) < SILENCE_HOURS * 3600:
        return True
    # 同规则同项目共享一个静默窗口，避免同一件事因指纹变化反复推
    for other in state.values():
        if other.get('rule') != alert.get('rule'):
            continue
        if other.get('project_key') != alert.get('project_key'):
            continue
        if now_ts - (other.get('last_sent') or 0) < SILENCE_HOURS * 3600:
            return True
    return False


def _target_channel(project_key):
    """优先用同项目的任务 webhook，其次任意一个；都没有则返回 (None, None)。"""
    from services import scheduler
    tasks = [t for t in (scheduler.list_tasks() or [])
             if t.get('feishu_notify') and (t.get('feishu_webhook') or '').strip()]
    if not tasks:
        return None, None
    same = [t for t in tasks if str(t.get('project_key') or '').upper() == project_key]
    t = (same or tasks)[0]
    return t.get('feishu_webhook'), t.get('feishu_secret')


def _message_text(alert, base_url):
    sev_cn = {'high': '高', 'medium': '中', 'low': '低'}.get(alert.get('severity'), '')
    meta = RULES.get(alert.get('rule'), {})
    lines = [
        f"**系统预警 · {meta.get('name') or alert.get('rule')}（{sev_cn}）**",
        '',
        f"**{alert.get('title')}**",
        '',
        alert.get('detail') or '',
        '',
    ]
    if alert.get('action'):
        lines.append(f"处理：{alert['action']}")
    if alert.get('link'):
        lines.append(f"入口：{base_url.rstrip('/')}{alert['link']}")
    lines.append('')
    lines.append(f"规则：{alert.get('rule')} · 同一条 6 小时内不重复提醒")
    return '\n'.join(lines)


def scan_and_push(now=None, base_url='http://127.0.0.1:5000', dry_run=False):
    """巡检 + 去重 + 推送。返回 {'alerts': [...], 'sent': n, 'muted': n, 'failed': n}。"""
    now = now or datetime.datetime.now()
    now_ts = now.timestamp()
    alerts = evaluate(now)

    with _FILE_LOCK:
        state = _load_state()

    events, to_send, muted = [], [], 0
    for a in alerts:
        a = dict(a)
        if _is_muted(state, a, now_ts):
            muted += 1
            continue
        to_send.append(a)

    sent = failed = 0
    for a in to_send:
        fp = a.get('fingerprint') or ''
        webhook, secret = _target_channel(a.get('project_key') or '')
        ev = {
            'ts': now_ts,
            'time': now.strftime('%Y-%m-%d %H:%M:%S'),
            'rule': a.get('rule'),
            'severity': a.get('severity'),
            'project_key': a.get('project_key'),
            'fingerprint': fp,
            'title': a.get('title'),
        }
        if dry_run:
            ev['state'] = 'dry_run'
            events.append(ev)
            continue
        if not webhook:
            # 没有可用 webhook 也算「已处理本指纹」，否则每轮巡检都会重复留痕
            ev['state'] = 'skipped_no_webhook'
        else:
            try:
                from services import scheduler
                ok = scheduler._send_feishu_notification(
                    f"系统预警 · {RULES.get(a.get('rule'), {}).get('name') or a.get('rule')}",
                    _message_text(a, base_url), webhook_url=webhook, secret=secret or None)
                if ok:
                    sent += 1
                    ev['state'] = 'sent'
                else:
                    failed += 1
                    ev['state'] = 'failed'
                    ev['error'] = 'send returned false'
            except Exception as e:
                failed += 1
                ev['state'] = 'failed'
                ev['error'] = f'{type(e).__name__}: {e}'
        events.append(ev)
        with _FILE_LOCK:
            rec = state.get(fp) or {'first_sent': now_ts, 'count': 0}
            rec.update({'rule': a.get('rule'), 'project_key': a.get('project_key'),
                        'severity': a.get('severity'), 'title': a.get('title'),
                        'last_sent': now_ts, 'count': (rec.get('count') or 0) + 1})
            state[fp] = rec

    if not dry_run:
        with _FILE_LOCK:
            _save_state(state)
    _log_events(events)

    return {
        'alerts': alerts,
        'sent': sent,
        'failed': failed,
        'muted': muted,
        'skipped_no_webhook': sum(1 for e in events if e.get('state') == 'skipped_no_webhook'),
        'checked_at': now.strftime('%Y-%m-%d %H:%M:%S'),
    }


# ---------------- 后台巡检 ----------------

_THREAD = None
_STOP = threading.Event()


def _loop(base_url):
    if _STOP.wait(FIRST_DELAY):
        return
    while not _STOP.is_set():
        try:
            res = scan_and_push(base_url=base_url)
            if res.get('sent') or res.get('failed'):
                logger.info('系统预警巡检：发送 %s 条、失败 %s 条、静默 %s 条',
                            res.get('sent'), res.get('failed'), res.get('muted'))
        except Exception as e:
            logger.warning('系统预警巡检异常: %s', e, exc_info=True)
        _STOP.wait(LOOP_INTERVAL)


def start_loop(base_url='http://127.0.0.1:5000'):
    global _THREAD
    if _THREAD and _THREAD.is_alive():
        return _THREAD
    _STOP.clear()
    _THREAD = threading.Thread(target=_loop, args=(base_url,),
                               name='alert-loop', daemon=True)
    _THREAD.start()
    logger.info('系统预警巡检已启动，间隔 %s 秒', LOOP_INTERVAL)
    return _THREAD


def stop_loop():
    _STOP.set()