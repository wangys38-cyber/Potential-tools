# -*- coding: utf-8 -*-
"""S2 无人值守可靠性回归：失败分类、重试退避、幂等、失败告警、新鲜度门禁、健康度。

自带 runner，不依赖 pytest（与 test_snapshot_contract.py 同风格）。
注意：本文件会把调度器的数据文件指向临时目录，不会碰真实的 tasks/logs。
"""
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from services import scheduler
from services import scheduler_reliability as reliability
from services import project_assistant as pa

_ORIG_LOAD_SNAPSHOT = pa.load_snapshot
_ORIG_SNAPSHOT_AGE = pa.snapshot_age_hours
_ORIG_BUILD_SNAPSHOT = pa.build_project_snapshot

_TMP = tempfile.mkdtemp(prefix='s2_sched_')


def _reset_env():
    """把调度器/幂等/日志文件指向临时目录，并关掉退避等待。"""
    scheduler.TASKS_FILE = os.path.join(_TMP, 'tasks.json')
    scheduler.LOGS_FILE = os.path.join(_TMP, 'logs.json')
    reliability.IDEMPOTENCY_FILE = os.path.join(_TMP, 'idempotency.json')
    reliability.RETRY_BASE_SECONDS = 0
    for p in (scheduler.TASKS_FILE, scheduler.LOGS_FILE, reliability.IDEMPOTENCY_FILE):
        if os.path.exists(p):
            os.remove(p)


def _task(**kw):
    t = {
        'id': 'task_test_1',
        'name': '测试日报',
        'type': scheduler.TASK_TYPE_DAILY_REPORT,
        'project_key': 'EKSANTOS',
        'freq': scheduler.FREQ_DAILY,
        'time': '07:00',
        'weekday': 0,
        'interval_minutes': 60,
        'email_recipients': [],
        'feishu_notify': False,
        'enabled': True,
        'last_run': None,
        'next_run': None,
        'run_count': 0,
        'success_count': 0,
        'fail_count': 0,
        'consecutive_fail_count': 0,
        'last_success_at': None,
    }
    t.update(kw)
    return t


def _write_tasks(task):
    with open(scheduler.TASKS_FILE, 'w', encoding='utf-8') as f:
        json.dump([task], f, ensure_ascii=False)


def _fake_result(status='success', error=None, message='ok'):
    return {
        'task_id': 'task_test_1',
        'task_name': '测试日报',
        'task_type': 'daily_report',
        'project_key': 'EKSANTOS',
        'started_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'status': status,
        'message': message,
        'finished_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
    }


# ---------------------------------------------------------------- 失败分类

def test_classify_timeout_retryable():
    assert reliability.classify_failure('Connection timed out after 10s') == 'retryable'


def test_classify_rate_limit_retryable():
    assert reliability.classify_failure('HTTP 429 Too Many Requests') == 'retryable'


def test_classify_5xx_retryable():
    assert reliability.classify_failure('503 Service Unavailable') == 'retryable'


def test_classify_missing_config_fatal():
    assert reliability.classify_failure('SMTP未配置，请先在设置中配置邮箱') == 'fatal'


def test_classify_auth_fatal():
    assert reliability.classify_failure('401 Unauthorized: invalid token') == 'fatal'


def test_retry_delay_is_exponential():
    reliability.RETRY_BASE_SECONDS = 5
    assert reliability.retry_delay(0) == 5
    assert reliability.retry_delay(1) == 10
    reliability.RETRY_BASE_SECONDS = 0


# ---------------------------------------------------------------- 重试与告警

def test_retry_twice_then_success():
    """网络类错误：失败 2 次后第 3 次成功，只落一条日志。"""
    _reset_env()
    task = _task()
    _write_tasks(task)

    calls = {'n': 0}

    def fake_once(t):
        calls['n'] += 1
        if calls['n'] <= 2:
            r = _fake_result('failed', 'Connection timed out')
            r['message'] = '执行失败: Connection timed out'
            return r
        return _fake_result('success')

    orig = scheduler._execute_task_once
    scheduler._execute_task_once = fake_once
    try:
        res = scheduler._execute_task(dict(task))
    finally:
        scheduler._execute_task_once = orig

    assert res['status'] == 'success', res
    assert res['attempts'] == 3, res['attempts']
    assert len(res['retry_history']) == 2, res['retry_history']
    assert all(r['category'] == 'retryable' for r in res['retry_history'])
    logs = scheduler._load_logs()
    assert len(logs) == 1, '重试不应写多条日志: %d' % len(logs)
    saved = scheduler.get_task('task_test_1')
    assert saved['success_count'] == 1 and saved['consecutive_fail_count'] == 0
    assert saved['last_success_at'], saved


def test_fatal_error_no_retry():
    """配置类错误：只尝试一次，直接失败。"""
    _reset_env()
    task = _task()
    _write_tasks(task)
    calls = {'n': 0}

    def fake_once(t):
        calls['n'] += 1
        r = _fake_result('failed', 'SMTP未配置，请先在设置中配置邮箱')
        r['message'] = '执行失败: SMTP未配置'
        return r

    orig = scheduler._execute_task_once
    orig_feishu = scheduler._send_feishu_notification
    scheduler._execute_task_once = fake_once
    scheduler._send_feishu_notification = lambda *a, **k: (True, 'ok')
    try:
        res = scheduler._execute_task(dict(task))
    finally:
        scheduler._execute_task_once = orig
        scheduler._send_feishu_notification = orig_feishu

    assert calls['n'] == 1, calls
    assert res['attempts'] == 1
    assert res['failure_category'] == 'fatal'
    saved = scheduler.get_task('task_test_1')
    assert saved['fail_count'] == 1 and saved['consecutive_fail_count'] == 1


def test_failure_alert_has_error_time_and_count():
    """最终失败必须推送告警：错误摘要 + 最近成功时间 + 连续失败次数。"""
    _reset_env()
    task = _task(last_success_at='2026-11-04 07:00:05', consecutive_fail_count=2)
    _write_tasks(task)

    sent = {}

    def fake_feishu(title, content, **kwargs):
        sent['title'] = title
        sent['content'] = content
        return True, 'ok'

    def fake_once(t):
        r = _fake_result('failed', 'ConnectionResetError: connection reset by peer')
        r['message'] = '执行失败: connection reset by peer'
        return r

    orig_exec = scheduler._execute_task_once
    orig_feishu = scheduler._send_feishu_notification
    scheduler._execute_task_once = fake_once
    scheduler._send_feishu_notification = fake_feishu
    try:
        res = scheduler._execute_task(dict(task))
    finally:
        scheduler._execute_task_once = orig_exec
        scheduler._send_feishu_notification = orig_feishu

    assert res['status'] == 'failed'
    assert 'content' in sent, '未推送告警'
    body = sent['content']
    assert 'connection reset by peer' in body
    assert '2026-11-04 07:00:05' in body
    assert '连续失败: 3 次' in body, body
    assert res.get('alert_channels'), res


def test_alert_not_sent_on_success():
    _reset_env()
    task = _task()
    _write_tasks(task)
    sent = {'n': 0}
    orig_exec = scheduler._execute_task_once
    orig_feishu = scheduler._send_feishu_notification
    scheduler._execute_task_once = lambda t: _fake_result('success')
    scheduler._send_feishu_notification = lambda *a, **k: (sent.__setitem__('n', sent['n'] + 1), (True, 'ok'))[1]
    try:
        scheduler._execute_task(dict(task))
    finally:
        scheduler._execute_task_once = orig_exec
        scheduler._send_feishu_notification = orig_feishu
    assert sent['n'] == 0, '成功时不应发失败告警'


# ---------------------------------------------------------------- 幂等

def test_idempotency_same_day_blocks_second_send():
    _reset_env()
    key = reliability.daily_key('daily_report', 'EKSANTOS', 'email')
    assert reliability.claim(key, 'task_test_1') is True
    assert reliability.is_claimed(key) is True
    assert reliability.claim(key, 'task_test_1') is False, '同一天不应重复占用'


def test_idempotency_other_channel_and_day_allowed():
    _reset_env()
    day1 = reliability.daily_key('daily_report', 'EKSANTOS', 'email')
    reliability.claim(day1)
    feishu = reliability.daily_key('daily_report', 'EKSANTOS', 'feishu')
    assert reliability.is_claimed(feishu) is False
    tomorrow = (datetime.now() + timedelta(days=1)).strftime('%Y-%m-%d')
    assert reliability.is_claimed(reliability.daily_key('daily_report', 'EKSANTOS', 'email', day=tomorrow)) is False


def test_idempotency_release_allows_retry():
    _reset_env()
    key = reliability.daily_key('weekly_report', 'EKSANTOS', 'email')
    reliability.claim(key)
    reliability.release(key)
    assert reliability.is_claimed(key) is False
    assert reliability.claim(key) is True


def test_idempotency_expires_after_ttl():
    _reset_env()
    key = reliability.daily_key('daily_report', 'EKSANTOS', 'email')
    reliability.claim(key)
    # 手工把记录时间改到 30 小时前
    data = reliability._load_idem()
    data[key]['at'] = (datetime.now() - timedelta(hours=30)).strftime('%Y-%m-%d %H:%M:%S')
    reliability._save_idem(data)
    assert reliability.is_claimed(key) is False


# ---------------------------------------------------------------- 新鲜度门禁

def _patch_snapshot(snap, age, build=None):
    """临时替换快照读取函数；用 contextlib 恢复，避免污染后续用例。"""
    pa.load_snapshot = lambda key: snap
    pa.snapshot_age_hours = lambda s: age
    if build is not None:
        pa.build_project_snapshot = build


class _snapshot_patch:
    """with _snapshot_patch(...) 结束后把三个函数还原成真实实现。"""

    def __init__(self, snap, age, build=None):
        self.args = (snap, age, build)

    def __enter__(self):
        _patch_snapshot(*self.args)
        return self

    def __exit__(self, *exc):
        pa.load_snapshot = _ORIG_LOAD_SNAPSHOT
        pa.snapshot_age_hours = _ORIG_SNAPSHOT_AGE
        pa.build_project_snapshot = _ORIG_BUILD_SNAPSHOT
        return False


def test_freshness_gate_reuses_fresh_snapshot():
    called = {'n': 0}

    def build(key, **kw):
        called['n'] += 1
        return {}

    with _snapshot_patch({'generated_at': '2026-11-05 06:00', 'built_ts': time.time()}, 1.0, build):
        snap, state, age, err = scheduler._ensure_fresh_snapshot('EKSANTOS')
    assert state == 'fresh' and age == 1.0 and err is None
    assert called['n'] == 0, '快照新鲜时不应重新拉取'


def test_freshness_gate_refreshes_stale_snapshot():
    def build(key, **kw):
        return {'generated_at': '2026-11-05 07:00', 'built_ts': time.time()}

    with _snapshot_patch({'generated_at': '2026-11-03 06:00', 'built_ts': time.time() - 48 * 3600}, 48.0, build):
        snap, state, age, err = scheduler._ensure_fresh_snapshot('EKSANTOS')
    assert state == 'refreshed', state
    assert snap['generated_at'] == '2026-11-05 07:00'
    assert err is None


def test_freshness_gate_degrades_when_refresh_fails():
    def build(key, **kw):
        raise RuntimeError('Connection timed out')

    old = {'generated_at': '2026-11-03 06:00', 'built_ts': time.time() - 48 * 3600}
    with _snapshot_patch(old, 48.0, build):
        snap, state, age, err = scheduler._ensure_fresh_snapshot('EKSANTOS')
    assert state == 'degraded', state
    assert snap == old and age == 48.0
    assert err and 'timed out' in err, '降级时必须带上刷新失败的真实原因'


def test_freshness_gate_raises_without_any_snapshot():
    def build(key, **kw):
        raise RuntimeError('no data')

    with _snapshot_patch(None, None, build):
        try:
            scheduler._ensure_fresh_snapshot('EKSANTOS')
            raised = False
        except Exception:
            raised = True
    assert raised, '没有快照且刷新失败时必须抛错'


# ---------------------------------------------------------------- 健康度

def test_health_summary_flags_consecutive_failures():
    tasks = [_task(consecutive_fail_count=4, snapshot_age_hours=30, run_count=10, success_count=6, fail_count=4)]
    logs = []
    s = reliability.health_summary(tasks, logs)
    assert s['unhealthy'] == 1, s
    item = s['tasks'][0]
    assert item['consecutive_failures'] == 4
    assert item['data_stale'] is True


def test_task_health_success_rate_from_logs():
    task = _task()
    logs = [
        {'task_id': 'task_test_1', 'status': 'success', 'started_at': '2026-11-05 07:00:01'},
        {'task_id': 'task_test_1', 'status': 'failed', 'started_at': '2026-11-04 07:00:01'},
        {'task_id': 'task_test_1', 'status': 'success', 'started_at': '2026-11-03 07:00:01'},
        {'task_id': 'other', 'status': 'failed', 'started_at': '2026-11-03 07:00:01'},
    ]
    h = reliability.task_health(task, logs)
    assert h['success_rate'] == 66.7, h
    assert h['recent_runs'] == 3
    assert h['last_success'] == '2026-11-05 07:00:01'


# ---------------------------------------------------------------- 现状保持

def test_catchup_grace_window_unchanged():
    """发布/重启后仍走 180 秒宽限窗口，不做自动补发（错过的由用户手动补发）。"""
    assert scheduler.CATCHUP_GRACE_SECONDS == 180


def test_scheduler_loop_skips_overdue_beyond_grace():
    """超过宽限窗口的任务不执行，只推进 next_run。"""
    import inspect
    src = inspect.getsource(scheduler._scheduler_loop)
    assert 'overdue_seconds > CATCHUP_GRACE_SECONDS' in src
    assert 'continue' in src


# ---------------------------------------------------------------- 报告数据时间

def test_daily_report_data_time_matches_snapshot():
    pa.load_snapshot = _ORIG_LOAD_SNAPSHOT
    md, err = pa.generate_daily_report('EKSANTOS', reporter='Wang Yongshuo')
    assert md and err is None, err
    snap = _ORIG_LOAD_SNAPSHOT('EKSANTOS')
    stamp = snap.get('generated_at')
    assert stamp, '快照缺 generated_at'
    assert '数据快照：%s' % stamp in md, '正文数据时间与快照不一致'
    assert '数据截至 %s（快照）' % stamp in md, '页脚数据时间与快照不一致'


# ---------------------------------------------------------------- runner

def _main():
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith('test_') and callable(f)]
    passed, failed = 0, []
    lines = []
    start = time.time()
    for name, fn in tests:
        try:
            fn()
            passed += 1
            lines.append('PASS  %s' % name)
        except Exception as e:
            failed.append((name, e))
            lines.append('FAIL  %s -> %s: %s' % (name, type(e).__name__, e))
    lines.append('')
    lines.append('TOTAL=%d PASSED=%d FAILED=%d COST=%.1fs' % (len(tests), passed, len(failed), time.time() - start))
    lines.append('RESULT=%s' % ('ALL_PASS' if not failed else 'FAILED'))
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), '_last_run_scheduler.txt')
    with open(out, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines) + '\n')
    print('\n'.join(lines))
    return 0 if not failed else 1


if __name__ == '__main__':
    sys.exit(_main())
