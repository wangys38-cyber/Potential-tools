# -*- coding: utf-8 -*-
"""Gate 速率外推：按当前收敛速度预测 Gate 当天还剩多少条 Blocker。

日报现在报的是存量（9 个 Blocker、92 条 BC），回答不了「按这个速度 CP1 那天
能不能清零」。这里用本地日快照做最小二乘拟合，外推到 Gate 日期，并把结论压缩成
一个能直接做决定的比值：

    需要净减速率 = 当前存量 / 距 Gate 剩余天数
    当前净减速率 = -d(存量)/dt
    ratio = 需要 / 当前

主口径用 Blocker：Gate 准入是「Blocker 清零」，这才是卡门的那道线。BC（Blocker +
Critical）作为辅口径，只用来判断缺陷整体在收敛还是在恶化。全部本地计算，不触网。
"""
import datetime
import logging

logger = logging.getLogger(__name__)

WINDOW_DAYS = 7          # 拟合窗口：最近 7 个快照日
MIN_POINTS = 3           # 少于 3 个点不给结论
CLEAR_THRESHOLD = 0.5    # 预测剩余 <0.5 条视为能清零
SLIP_BC_DAYS = 3         # BC 辅助口径：预测余 ≥3 条才提一句


def _num(v, default=0.0):
    try:
        return float(v)
    except Exception:
        return default


def _blocker_of(snap):
    """Blocker 未解决数：优先 unresolved_severity_counts，其次用总量减已解决。"""
    cnt = snap.get('unresolved_severity_counts') or {}
    if cnt.get('blocker') is not None:
        return _num(cnt.get('blocker'))
    tot = (snap.get('severity_totals') or {}).get('blocker') or {}
    if tot:
        return _num(tot.get('total')) - _num(tot.get('resolved'))
    return None


def series(project_key, days=30, root=None):
    """从本地日快照取每日存量，返回 [{day, bc, blocker}]，按日期从旧到新。"""
    try:
        from services import snapshot_history
        hist = snapshot_history.list_history(project_key, root=root)
    except Exception:
        return []
    out = []
    for item in hist[:max(days, 1)]:
        try:
            snap = snapshot_history.load_day(project_key, item['day'], root=root) or {}
        except Exception:
            logger.debug("[silent] series 忽略异常", exc_info=True)
            continue
        stats = snap.get('stats') or {}
        bc = stats.get('bc_unresolved')
        if bc is None:
            bc = snap.get('unresolved_bc')
        blocker = _blocker_of(snap)
        if bc is None and blocker is None:
            continue
        out.append({
            'day': item['day'],
            'bc': _num(bc) if bc is not None else None,
            'blocker': _num(blocker) if blocker is not None else None,
        })
    out.sort(key=lambda x: x['day'])
    return out


def _slope(points, field):
    """最小二乘：返回 (斜率 条/天, 最新值, 样本天数)。x 用真实日差，缺日不失真。"""
    pts = [(p['day'], p[field]) for p in points if p.get(field) is not None]
    if not pts:
        return None, None, 0
    if len(pts) < 2:
        return 0.0, pts[-1][1], len(pts)
    try:
        base = datetime.date.fromisoformat(pts[0][0])
    except Exception:
        return 0.0, pts[-1][1], len(pts)
    xs, ys = [], []
    for day, val in pts:
        try:
            xs.append((datetime.date.fromisoformat(day) - base).days)
            ys.append(float(val))
        except Exception:
            logger.debug("[silent] _slope 忽略异常", exc_info=True)
            continue
    n = len(xs)
    if n < 2:
        return 0.0, pts[-1][1], n
    sx, sy = sum(xs), sum(ys)
    sxx = sum(x * x for x in xs)
    sxy = sum(x * y for x, y in zip(xs, ys))
    den = n * sxx - sx * sx
    if not den:
        return 0.0, ys[-1], n
    return (n * sxy - sx * sy) / den, ys[-1], n


def _gate_of(project_key, today):
    try:
        from services import portfolio
        return portfolio.next_gate(project_key, today)
    except Exception:
        return None


def _verdict(ratio, predicted, slope, last):
    if last <= 0:
        return 'clear'
    if predicted <= CLEAR_THRESHOLD:
        return 'on_track'
    if slope >= 0:
        return 'impossible'
    # 还有存量、速度也在降，但按这个速度到 Gate 前清不完
    return 'slip'


def _leg(last, slope, predicted, days_left, n, label):
    current = max(0.0, -(slope or 0.0))
    required = (last / days_left) if days_left > 0 else None
    ratio = (required / current) if (current > 0 and required is not None) else None
    return {
        'last': round(last, 1),
        'slope': round(slope or 0.0, 2),
        'predicted': round(predicted, 1),
        'required_per_day': round(required, 1) if required is not None else None,
        'current_per_day': round(current, 1),
        'ratio': round(ratio, 1) if ratio is not None else None,
        'points': n,
        'verdict': _verdict(ratio, predicted, slope or 0.0, last),
        'label': label,
    }


def _blocker_text(b, gate, days_left):
    name = gate.get('name') or 'Gate'
    last = int(round(b['last']))
    pts = b['points']
    sl = b['slope']
    pred = b['predicted']
    if b['verdict'] == 'clear':
        return f"Blocker 已清零，{name} 的准入条件没有缺口"
    if b['verdict'] == 'on_track':
        if abs(sl) < 0.05:
            head = f"Blocker 近 {pts} 天持平在 {last} 条"
        else:
            head = f"按近 {pts} 天日均净减 {abs(sl):.1f} 条"
        return f"{head}，{name}（还剩 {days_left} 天）当天能清零（现 {last} 条）"
    if b['verdict'] == 'impossible':
        return (f"近 {pts} 天 Blocker 净增 {sl:.1f} 条/天，按此速度 {name} 当天会到 "
                f"{pred:.0f} 条（现 {last} 条），不会自己变好，必须先止血")
    need = f"{b['required_per_day']:.1f} 条/天" if b['required_per_day'] is not None else "更快"
    have = f"当前 {b['current_per_day']:.1f} 条/天"
    rate = f"，需提速 {b['ratio']:.1f} 倍" if b.get('ratio') else ""
    return (f"按近 {pts} 天速度，{name} 当天预计还剩 {pred:.0f} 条（现 {last} 条）；"
            f"要清零需 {need}（{have}）{rate}")


def _norm_gate(gate, today):
    """兼容两种 Gate 形状：组合视图的 {name,date,days_left} 与计划表的 {name,date(datetime.date)}。"""
    if not gate:
        return None
    g = dict(gate)
    d = g.get('date')
    if isinstance(d, str):
        try:
            d = datetime.date.fromisoformat(d[:10])
        except Exception:
            d = None
    if g.get('days_left') is None:
        g['days_left'] = (d - today).days if isinstance(d, datetime.date) else 0
    if not g.get('name'):
        g['name'] = g.get('id') or 'Gate'
    if isinstance(d, datetime.date):
        g['date'] = d.isoformat()
    return g


def _short(r):
    """组合视图一列用的一句话，不超过 8 个字。"""
    v = r.get('verdict')
    b = r.get('blocker') or {}
    if v == 'clear':
        return '无缺口'
    if v == 'on_track':
        return '可清零'
    if v == 'slip':
        return f"预测 {b.get('predicted', 0):.0f} 条"
    if v == 'impossible':
        return '在恶化'
    if v == 'overdue':
        return f"逾期 {abs(int((r.get('gate') or {}).get('days_left') or 0))} 天"
    return '样本不足'


def build(project_key, gate=None, today=None, window=WINDOW_DAYS, root=None):
    r = _build(project_key, gate=gate, today=today, window=window, root=root)
    r['short'] = _short(r)
    return r


def _build(project_key, gate=None, today=None, window=WINDOW_DAYS, root=None):
    """算一个项目的 Gate 预测。没有 Gate 或样本不足时降级，不让调用方崩。"""
    key = str(project_key or '').strip().upper()
    today = today or datetime.date.today()
    gate = _norm_gate(gate if gate is not None else _gate_of(key, today), today)
    out = {
        'key': key,
        'gate': gate or None,
        'points': 0,
        'last_day': '',
        'blocker': None,
        'bc': None,
        'verdict': 'no_data',
        'text': '',
    }
    if not gate:
        out['gate'] = None
        out['text'] = '没有未完成的里程碑，无法外推'
        return out

    pts = series(key, days=max(window * 3, 20), root=root)
    window_pts = pts[-window:] if len(pts) > window else pts
    out['points'] = len(window_pts)
    if window_pts:
        out['last_day'] = window_pts[-1]['day']
    days_left = int(gate.get('days_left') or 0)

    sl_b, last_b, n_b = _slope(window_pts, 'blocker')
    sl_bc, last_bc, n_bc = _slope(window_pts, 'bc')

    if days_left <= 0:
        out['verdict'] = 'overdue'
        if last_b is not None:
            out['blocker'] = _leg(last_b, sl_b or 0.0, last_b, 0, n_b, 'Blocker')
            out['text'] = (f"{gate.get('name')} 已逾期 {abs(days_left)} 天，"
                           f"当前仍剩 {int(round(last_b))} 个 Blocker")
        else:
            out['text'] = f"{gate.get('name')} 已逾期 {abs(days_left)} 天"
        return out

    if n_bc and last_bc is not None:
        out['bc'] = _leg(last_bc, sl_bc or 0.0, last_bc + (sl_bc or 0.0) * days_left,
                         days_left, n_bc, 'BC')

    if last_b is None or n_b < MIN_POINTS:
        out['verdict'] = 'no_data'
        got = n_b or 0
        out['text'] = (f"Blocker 历史只有 {got} 天，样本不足 {MIN_POINTS} 天不给外推结论"
                       if last_b is not None else "快照里没有 Blocker 分严重级数据，无法外推")
        if out['bc']:
            out['bc']['verdict'] = 'no_data'
        return out

    b = _leg(last_b, sl_b or 0.0, last_b + (sl_b or 0.0) * days_left,
             days_left, n_b, 'Blocker')
    out['blocker'] = b
    out['verdict'] = b['verdict']
    out['text'] = _blocker_text(b, gate, days_left)

    # BC 辅助：Blocker 清了但 BC 还在涨，也要说一句，否则会误判「已经没事了」
    bc = out.get('bc') or {}
    if out['verdict'] == 'clear' and bc.get('predicted') and bc['predicted'] >= SLIP_BC_DAYS:
        out['text'] += (f"；但 BC 仍剩 {int(round(bc['last']))} 条，"
                        f"{gate.get('name')} 当天预计 {bc['predicted']:.0f} 条，缺陷收敛没跟上")
    return out


def render_line(f):
    """日报/周报用的一行；无 Gate 时不占篇幅。"""
    if not f or not f.get('gate'):
        return ''
    tag = {'on_track': '可清零', 'slip': '时间不够',
           'impossible': '在恶化', 'overdue': '已逾期', 'clear': '无缺口',
           'no_data': '样本不足'}.get(f.get('verdict'), '')
    return f"**{f['gate'].get('name')} 速率外推**（{tag}）：{f.get('text', '')}"


def for_projects(projects, today=None):
    """给组合视图批量补 forecast；单个项目失败留 None，不影响其它项目。"""
    today = today or datetime.date.today()
    for p in projects or []:
        try:
            p['forecast'] = build(p.get('key'), gate=p.get('next_gate'), today=today)
        except Exception:
            p['forecast'] = None
    return projects