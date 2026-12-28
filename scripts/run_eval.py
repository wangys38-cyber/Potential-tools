# -*- coding: utf-8 -*-
"""多轮回归评测运行器（v13.5.0）。

对本地服务跑 ``evals/multiturn.yaml``（或 --file 指定的 YAML）：每个 case 是一段连续对话，
逐轮 POST /knowledge-base/api/ask-stream 读 SSE，统计首字 / 总耗时并断言回答内容；
遇确认卡片自动拒绝（评测不发真实邮件）。跑完清理本次新增的聊天记录与会话状态。

用法::

    .\\venv\\Scripts\\python.exe scripts\\run_eval.py                  # 全部快用例
    .\\venv\\Scripts\\python.exe scripts\\run_eval.py --include-slow   # 含 LLM 综述慢用例
    .\\venv\\Scripts\\python.exe scripts\\run_eval.py --case clarify_then_short_answer
    .\\venv\\Scripts\\python.exe scripts\\run_eval.py --report evals/reports/last.json

退出码：0 全部通过；1 有断言失败 / 超时 / 请求错误；2 服务不可用或配置错误。
"""
import argparse
import json
import os
import sqlite3
import sys
import threading
import time

import requests
import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _db_path() -> str:
    base = (os.environ.get('DB_DIR') or '').strip() or os.path.join(ROOT, 'data')
    return os.path.join(os.path.abspath(base), 'users.db')


def _db_snapshot():
    """记录开始前的聊天记录最大 id、当前时间，供结束时清理本次评测产生的新增行。"""
    path = _db_path()
    out = {'db': path, 'max_chat_id': 0, 'started_at': time.time(), 'has_history': False}
    if not os.path.exists(path):
        return out
    try:
        conn = sqlite3.connect(path, timeout=10)
        try:
            cols = {r[1] for r in conn.execute('PRAGMA table_info(kb_chat_history)').fetchall()}
            if 'id' in cols:
                out['max_chat_id'] = conn.execute(
                    'SELECT COALESCE(MAX(id), 0) FROM kb_chat_history').fetchone()[0] or 0
                out['has_history'] = True
        finally:
            conn.close()
    except Exception as exc:
        print('[warn] 读取数据库快照失败: %s' % exc)
    return out


def _db_cleanup(snap) -> int:
    """删除评测期间新增的聊天记录与会话状态，返回删除行数。"""
    path = snap.get('db')
    if not path or not os.path.exists(path):
        return 0
    deleted = 0
    try:
        conn = sqlite3.connect(path, timeout=10)
        try:
            if snap.get('has_history'):
                cur = conn.execute('DELETE FROM kb_chat_history WHERE id > ?', (snap['max_chat_id'],))
                deleted += cur.rowcount or 0
            tables = {r[0] for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if 'conversation_state' in tables:
                cur = conn.execute('DELETE FROM conversation_state WHERE user_id = 1 AND updated_at >= ?',
                                   (snap['started_at'],))
                deleted += cur.rowcount or 0
            conn.commit()
        finally:
            conn.close()
    except Exception as exc:
        print('[warn] 清理评测数据失败: %s' % exc)
    return deleted


def ask(base_url: str, question: str, timeout: float = 150.0) -> dict:
    """发一问并消费 SSE，返回首字耗时 / 总耗时 / 拼接后的回答 / 事件备注。"""
    t0 = time.time()
    first = None
    toks = []
    notes = []
    err = None
    done_answer = ''
    payload = {'question': question, 'doc_filter': [], 'agent': True}
    with requests.post(base_url.rstrip('/') + '/knowledge-base/api/ask-stream',
                       json=payload, stream=True, timeout=timeout) as r:
        if r.status_code != 200:
            return {'answer': '', 'first_s': None, 'total_s': time.time() - t0,
                    'error': 'HTTP %s' % r.status_code, 'notes': []}
        for line in r.iter_lines(chunk_size=1, decode_unicode=False):
            if not line or not line.startswith(b'data: '):
                continue
            try:
                ev = json.loads(line[6:].decode('utf-8'))
            except Exception:
                continue
            et = ev.get('type')
            if et == 'token':
                if first is None:
                    first = time.time() - t0
                toks.append(ev.get('token') or '')
            elif et == 'done':
                notes.append('done')
                # 与前端一致：done.answer 是最终显示口径（可校正流式草稿，如取消的发信被说成已发送）
                if ev.get('answer'):
                    done_answer = str(ev.get('answer'))
                break
            elif et == 'confirm':
                # 评测不发真实邮件 / 不写真实计划：确认卡片一律拒绝（记录卡片工具名供断言）
                notes.append('confirm:%s' % (ev.get('tool') or ev.get('name') or '?'))
                threading.Thread(
                    target=requests.post,
                    args=(base_url.rstrip('/') + '/knowledge-base/api/agent/confirm',),
                    kwargs={'json': {'confirm_id': ev.get('confirm_id'), 'approved': False},
                            'timeout': 10}, daemon=True).start()
            elif et == 'error':
                err = str(ev.get('error') or ev.get('message') or 'error')
            elif et == 'status':
                notes.append('status:%s' % (ev.get('text') or '')[:40])
    return {'answer': done_answer or ''.join(toks), 'first_s': first, 'total_s': time.time() - t0,
            'error': err, 'notes': notes}


def _norm(s: str) -> str:
    return ' '.join((s or '').split()).lower()


def check_turn(turn: dict, res: dict, defaults: dict):
    """单轮断言，返回 (passed, failures, metrics)。"""
    limit_first = float(turn.get('max_first_token_s', defaults.get('max_first_token_s', 3.0)))
    limit_total = float(turn.get('max_total_s', defaults.get('max_total_s', 45.0)))
    text = _norm(res.get('answer'))
    fails = []
    if res.get('error'):
        fails.append('error=%s' % res['error'])
    if not text:
        fails.append('空回答')
    for kw in turn.get('contains') or []:
        if _norm(kw) not in text:
            fails.append('缺少 %r' % kw)
    for kw in turn.get('not_contains') or []:
        if _norm(kw) in text:
            fails.append('不应出现 %r' % kw)
    # 确认卡片断言：expect_confirm: true（任意卡片）/ 'send_email'（指定工具）/ [..]；expect_no_confirm: true
    notes = res.get('notes') or []
    want_confirm = turn.get('expect_confirm')
    if want_confirm:
        if want_confirm is True:
            if not any(n.startswith('confirm:') for n in notes):
                fails.append('没有弹出确认卡片')
        else:
            tools = want_confirm if isinstance(want_confirm, list) else [str(want_confirm)]
            for t in tools:
                if ('confirm:%s' % t) not in notes:
                    fails.append('没有弹出确认卡片 %s' % t)
    if turn.get('expect_no_confirm') and any(n.startswith('confirm:') for n in notes):
        fails.append('不应弹出确认卡片')
    first = res.get('first_s')
    total = res.get('total_s') or 0.0
    if first is None or first > limit_first:
        fails.append('首字 %.2fs > %.2fs' % (first if first is not None else -1, limit_first))
    if total > limit_total:
        fails.append('总耗时 %.2fs > %.2fs' % (total, limit_total))
    metrics = {'first_s': first, 'total_s': total, 'chars': len(res.get('answer') or '')}
    return (not fails), fails, metrics


def _fmt_s(v):
    return '-' if v is None else '%.2f' % v


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description='多轮回归评测运行器')
    ap.add_argument('--file', default=os.path.join(ROOT, 'evals', 'multiturn.yaml'))
    ap.add_argument('--base-url', default='http://127.0.0.1:5000')
    ap.add_argument('--report', default=os.path.join(ROOT, 'evals', 'reports', 'last_run.json'))
    ap.add_argument('--case', action='append', default=[], help='只跑指定 case id（可多次）')
    ap.add_argument('--include-slow', action='store_true', help='包含走 LLM 的慢用例')
    ap.add_argument('--no-cleanup', action='store_true', help='保留本次产生的聊天记录')
    ap.add_argument('--timeout', type=float, default=150.0)
    args = ap.parse_args(argv)

    if not os.path.exists(args.file):
        print('[error] 评测文件不存在: %s' % args.file)
        return 2
    with open(args.file, 'r', encoding='utf-8') as f:
        spec = yaml.safe_load(f) or {}
    defaults = spec.get('defaults') or {}
    cases = spec.get('cases') or []
    if args.case:
        cases = [c for c in cases if c.get('id') in args.case]
    if not args.include_slow:
        cases = [c for c in cases if not c.get('slow')]
    if not cases:
        print('[error] 没有可执行的用例')
        return 2

    try:
        h = requests.get(args.base_url.rstrip('/') + '/health', timeout=5)
        h.raise_for_status()
        health = h.json()
    except Exception as exc:
        print('[error] 服务不可用（%s）: %s' % (args.base_url, exc))
        return 2

    snap = _db_snapshot()
    started = time.time()
    results = []
    passed = 0
    try:
        for case in cases:
            cid = case.get('id') or case.get('name') or '?'
            turns_out = []
            case_ok = True
            for idx, turn in enumerate(case.get('turns') or [], 1):
                q = turn.get('ask') or ''
                res = ask(args.base_url, q, timeout=args.timeout)
                ok, fails, metrics = check_turn(turn, res, defaults)
                case_ok = case_ok and ok
                turns_out.append({
                    'turn': idx, 'ask': q, 'passed': ok, 'failures': fails,
                    'metrics': metrics, 'notes': res.get('notes'),
                    'answer_excerpt': (res.get('answer') or '')[:160],
                })
                print('%s [%s] 第%d问 %s | 首字 %ss / 总 %ss / %d字%s' % (
                    'PASS' if ok else 'FAIL', cid, idx, q,
                    _fmt_s(metrics['first_s']), _fmt_s(metrics['total_s']), metrics['chars'],
                    '' if ok else ' | ' + '; '.join(fails)))
                if not ok:
                    print('        回答: %s' % (res.get('answer') or '')[:200].replace('\n', ' '))
            if case_ok:
                passed += 1
            results.append({'id': cid, 'name': case.get('name') or cid,
                            'passed': case_ok, 'turns': turns_out})
    finally:
        removed = 0
        if not args.no_cleanup:
            removed = _db_cleanup(snap)
        elapsed = time.time() - started

    total = len(results)
    print('\n===== 评测汇总：%d/%d 通过，耗时 %.1fs，清理 %d 行 =====' % (passed, total, elapsed, removed))
    for r in results:
        m = r['turns'] and r['turns'][-1]['metrics'] or {}
        print('  %s %-28s 末轮首字 %ss / 总 %ss' % ('PASS' if r['passed'] else 'FAIL', r['id'],
                                             _fmt_s(m.get('first_s')), _fmt_s(m.get('total_s'))))

    report = {
        'suite': spec.get('suite') or 'evals',
        'service': {'base_url': args.base_url, 'version': health.get('version')},
        'started_at': time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(started)),
        'elapsed_s': round(elapsed, 2), 'passed': passed, 'total': total,
        'cleaned_rows': removed, 'cases': results,
    }
    try:
        os.makedirs(os.path.dirname(os.path.abspath(args.report)), exist_ok=True)
        with open(args.report, 'w', encoding='utf-8') as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        print('报告: %s' % args.report)
    except Exception as exc:
        print('[warn] 写报告失败: %s' % exc)
    return 0 if passed == total else 1


if __name__ == '__main__':
    sys.exit(main())