# -*- coding: utf-8 -*-
"""风险雷达（v13.10.0）：每日 Δ 变化预警。

对比「当前项目快照」与「昨日归档快照」，再结合计划库临期节点与昨日雷达记录，
回答“今天比昨天更糟在哪里”，按红 / 黄 / 绿分级输出可直接阅读的 Markdown。

规则（纯规则，毫秒~百毫秒级）：
- 红：Blocker 增加、BC 增加 ≥3、健康分下降 ≥5、新增 FAIL 模块 ≥2、计划节点已逾期未完成、
       主里程碑风险等级相比昨天恶化（如 中→高）、快照超过 48 小时未更新；
- 黄：BC 增加 1~2、Critical 增加 ≥3、FAIL 模块增加 1、健康分下降 1~4、快照超 24 小时、
       3 天内到期且未完成的计划节点；
- 绿：BC / 健康分改善（作为「改善」项展示）。

公开 API::

    build_risk_radar(user_id=1, today=None, persist=True) -> dict
    to_markdown(data) -> str
"""
from __future__ import annotations

import datetime
import json
import logging
import os
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_LEVEL_RANK = {'green': 0, 'yellow': 1, 'red': 2}
_LEVEL_ICON = {'red': '🔴', 'yellow': '🟡', 'green': '🟢'}
_LEVEL_CN = {'red': '高', 'yellow': '中', 'green': '低'}


def _root_dir() -> str:
    base = (os.environ.get('DB_DIR') or '').strip()
    if not base:
        base = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data')
    return os.path.join(os.path.abspath(base), 'risk_radar')


def _as_date(value: Any) -> datetime.date:
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return datetime.datetime.strptime(value.strip()[:10], '%Y-%m-%d').date()
        except ValueError:
            pass
    return datetime.date.today()


def _snapshot_metrics(snap: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """从一份快照里提取可比指标；空快照返回 None。"""
    if not isinstance(snap, dict) or not snap:
        return None
    health = snap.get('health') if isinstance(snap.get('health'), dict) else {}
    detail = health.get('detail') if isinstance(health.get('detail'), dict) else {}
    summary = snap.get('summary') if isinstance(snap.get('summary'), dict) else {}
    sev = snap.get('unresolved_severity_counts') if isinstance(snap.get('unresolved_severity_counts'), dict) else {}
    modules = snap.get('modules') if isinstance(snap.get('modules'), list) else []
    fail_mods = sorted(str(m.get('module') or '') for m in modules
                       if isinstance(m, dict) and m.get('fail') and m.get('module'))
    unresolved = detail.get('unresolved')
    if unresolved is None:
        unresolved = summary.get('total_unresolved', 0)
    bc = detail.get('bc')
    if bc is None:
        bc = sum(int(m.get('bc') or 0) for m in modules if isinstance(m, dict))
    fail = detail.get('fail')
    if fail is None:
        fail = len(fail_mods)
    pass_n = detail.get('pass')
    if pass_n is None:
        pass_n = len([m for m in modules if isinstance(m, dict) and not m.get('fail')])
    blocker = health.get('blocker_count')
    if blocker is None:
        blocker = summary.get('blocker_unresolved', sev.get('blocker', 0))
    return {
        'unresolved': int(unresolved or 0),
        'bc': int(bc or 0),
        'blocker': int(blocker or 0),
        'critical': int(sev.get('critical') or 0),
        'major': int(sev.get('major') or 0),
        'fail': int(fail or 0),
        'pass': int(pass_n or 0),
        'modules': int(fail or 0) + int(pass_n or 0),
        'score': health.get('score'),
        'fail_modules': fail_mods,
        'generated_at': str(snap.get('generated_at') or ''),
    }


def _delta(cur: Any, base: Any) -> Optional[int]:
    if cur is None or base is None:
        return None
    try:
        return int(cur) - int(base)
    except (TypeError, ValueError):
        return None


def _fmt_delta(n: Optional[int]) -> str:
    if n is None:
        return '—'
    return f'+{n}' if n > 0 else str(n)


def _load_prev_radar(today: datetime.date) -> Optional[Dict[str, Any]]:
    """读取 < today 的最近一份雷达记录（用于识别里程碑风险等级恶化）。"""
    root = _root_dir()
    try:
        names = sorted((n for n in os.listdir(root) if n.endswith('.json')), reverse=True)
    except Exception:
        return None
    for name in names:
        day = name[:-5]
        if day >= today.strftime('%Y-%m-%d'):
            continue
        try:
            with open(os.path.join(root, name), encoding='utf-8') as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                return data
        except Exception as exc:
            logger.debug('风险雷达历史记录读取失败 %s: %s', name, exc)
            continue
    return None


def _save_radar(today: datetime.date, data: Dict[str, Any]) -> None:
    try:
        root = _root_dir()
        os.makedirs(root, exist_ok=True)
        path = os.path.join(root, today.strftime('%Y-%m-%d') + '.json')
        tmp = path + '.tmp'
        record = {
            'day': today.strftime('%Y-%m-%d'),
            'generated_at': data.get('generated_at'),
            'level': data.get('level'),
            'projects': data.get('projects'),
            'readiness': data.get('readiness'),
        }
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(record, fh, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception as exc:
        logger.debug('保存风险雷达记录失败: %s', exc)


def _eval_project(p: Dict[str, Any], cur: Optional[Dict[str, Any]],
                  base: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """单个项目：当前 vs 昨日 → 指标变化与风险项。"""
    name = str(p.get('name') or p.get('key') or '')
    key = str(p.get('key') or '')
    age = p.get('age_hours')
    items: List[Dict[str, Any]] = []
    out = {'key': key, 'name': name, 'level': 'green', 'age_hours': age,
           'metrics': cur or {}, 'baseline': base or {}, 'base_day': '', 'deltas': {}, 'items': []}
    if not cur:
        return out
    if not base:
        # 无昨日基线：只做单点规则（快照陈旧）
        if isinstance(age, (int, float)) and age > 24:
            lvl = 'red' if age > 48 else 'yellow'
            items.append({'level': lvl, 'project': name, 'key': key, 'category': 'snapshot',
                          'title': f"快照已 {age:.1f} 小时未更新",
                          'detail': f"数据生成于 {cur.get('generated_at') or '—'}，建议刷新快照后再判断趋势"})
        out['items'] = items
        out['level'] = max((i['level'] for i in items), key=lambda x: _LEVEL_RANK[x], default='green')
        return out

    d = {k: _delta(cur.get(k), base.get(k)) for k in
         ('unresolved', 'bc', 'blocker', 'critical', 'fail', 'score')}
    d['fail_modules_added'] = sorted(set(cur.get('fail_modules') or []) - set(base.get('fail_modules') or []))
    d['fail_modules_fixed'] = sorted(set(base.get('fail_modules') or []) - set(cur.get('fail_modules') or []))
    out['deltas'] = d

    if d['blocker'] and d['blocker'] > 0:
        items.append({'level': 'red', 'project': name, 'key': key, 'category': 'blocker',
                      'title': f"Blocker +{d['blocker']}（{base.get('blocker')}→{cur.get('blocker')}）",
                      'detail': 'Blocker 是发布阻断项，需立刻拉 owner 定位'})
    if d['bc'] is not None and d['bc'] >= 3:
        items.append({'level': 'red', 'project': name, 'key': key, 'category': 'bc',
                      'title': f"BC +{d['bc']}（{base.get('bc')}→{cur.get('bc')}）",
                      'detail': '阻塞/严重问题净增，需检查新增 CR 与验证回归'})
    elif d['bc'] is not None and d['bc'] > 0:
        items.append({'level': 'yellow', 'project': name, 'key': key, 'category': 'bc',
                      'title': f"BC +{d['bc']}（{base.get('bc')}→{cur.get('bc')}）",
                      'detail': '存在新增 BC，需关注是否集中在新模块'})
    if d['score'] is not None and d['score'] <= -5:
        items.append({'level': 'red', 'project': name, 'key': key, 'category': 'score',
                      'title': f"健康分 {d['score']}（{base.get('score')}→{cur.get('score')}）",
                      'detail': '整体质量健康度显著下降'})
    elif d['score'] is not None and d['score'] < 0:
        items.append({'level': 'yellow', 'project': name, 'key': key, 'category': 'score',
                      'title': f"健康分 {d['score']}（{base.get('score')}→{cur.get('score')}）",
                      'detail': '整体质量健康度下降'})
    if len(d['fail_modules_added']) >= 2:
        items.append({'level': 'red', 'project': name, 'key': key, 'category': 'fail_module',
                      'title': f"新增 FAIL 模块 {len(d['fail_modules_added'])} 个：" + '、'.join(d['fail_modules_added'][:4]),
                      'detail': '新模块进入 FAIL（测试通过率不达标）'})
    elif d['fail_modules_added']:
        items.append({'level': 'yellow', 'project': name, 'key': key, 'category': 'fail_module',
                      'title': f"新增 FAIL 模块：" + '、'.join(d['fail_modules_added'][:4]),
                      'detail': '模块进入 FAIL（测试通过率不达标）'})
    if d['critical'] is not None and d['critical'] >= 3 and (not d['blocker'] or d['blocker'] <= 0):
        items.append({'level': 'yellow', 'project': name, 'key': key, 'category': 'critical',
                      'title': f"Critical +{d['critical']}（{base.get('critical')}→{cur.get('critical')}）",
                      'detail': '严重问题增加，注意是否影响 MR 节点'})
    if isinstance(age, (int, float)) and age > 24:
        items.append({'level': 'red' if age > 48 else 'yellow', 'project': name, 'key': key,
                      'category': 'snapshot', 'title': f"快照已 {age:.1f} 小时未更新",
                      'detail': f"数据生成于 {cur.get('generated_at') or '—'}，建议刷新快照"})
    # 改善项
    if d['bc'] is not None and d['bc'] < 0:
        items.append({'level': 'green', 'project': name, 'key': key, 'category': 'bc',
                      'title': f"BC {d['bc']}（{base.get('bc')}→{cur.get('bc')}）",
                      'detail': '阻塞/严重问题净减少'})
    if d['fail_modules_fixed']:
        items.append({'level': 'green', 'project': name, 'key': key, 'category': 'fail_module',
                      'title': f"退出 FAIL 模块 {len(d['fail_modules_fixed'])} 个：" + '、'.join(d['fail_modules_fixed'][:4]),
                      'detail': '模块测试通过率恢复达标'})
    if d['score'] is not None and d['score'] > 0 and (d['bc'] is None or d['bc'] >= 0):
        items.append({'level': 'green', 'project': name, 'key': key, 'category': 'score',
                      'title': f"健康分 +{d['score']}（{base.get('score')}→{cur.get('score')}）",
                      'detail': '整体质量健康度改善'})

    out['items'] = items
    out['level'] = max((i['level'] for i in items), key=lambda x: _LEVEL_RANK[x], default='green')
    return out


def _plan_risks(plans: List[Dict[str, Any]], today: datetime.date) -> List[Dict[str, Any]]:
    """计划库：逾期未完成（红）/ 3 天内到期（黄）的节点。"""
    from services import morning_brief
    out: List[Dict[str, Any]] = []
    try:
        nodes = morning_brief.collect_milestones(plans or [], today, past_days=7, ahead_days=3)
    except Exception as exc:
        logger.debug('风险雷达读取计划节点失败: %s', exc)
        return out
    for n in nodes:
        dl = n.get('days_left')
        if dl is None:
            continue
        if dl < 0:
            if not n.get('is_milestone'):
                continue  # 逾期只报里程碑级节点，功能点级逾期避免刷屏
            out.append({'level': 'red', 'project': n.get('plan') or '', 'key': '',
                        'category': 'plan', 'title': f"计划节点已逾期 {abs(dl)} 天未完成：{n.get('node')}（{n.get('date')}）",
                        'detail': f"计划：{n.get('plan')}；负责人 {n.get('owner') or '未指定'}"})
        elif dl == 0:
            out.append({'level': 'yellow', 'project': n.get('plan') or '', 'key': '',
                        'category': 'plan', 'title': f"计划节点今天到期：{n.get('node')}（{n.get('date')}）",
                        'detail': f"计划：{n.get('plan')}；负责人 {n.get('owner') or '未指定'}"})
        elif dl <= 3:
            out.append({'level': 'yellow', 'project': n.get('plan') or '', 'key': '',
                        'category': 'plan', 'title': f"计划节点 {dl} 天后到期：{n.get('node')}（{n.get('date')}）",
                        'detail': f"计划：{n.get('plan')}；负责人 {n.get('owner') or '未指定'}"})
    return out


def _readiness_now(user_id: int, today: datetime.date) -> Dict[str, Any]:
    """主里程碑风险等级（只看最近的一个主里程碑，轻量）。"""
    try:
        from services import milestone_ready
        r = milestone_ready.build_readiness(project='', user_id=user_id, today=today)
        pr = r.get('primary') or {}
        return {'scope': r.get('scope') or '', 'milestone': pr.get('name') or '',
                'level': r.get('risk_level') or 'unknown', 'risk_label': r.get('risk_label') or '',
                'days_left': pr.get('days_left'), 'verdict': (r.get('forecast') or {}).get('verdict') or ''}
    except Exception as exc:
        logger.debug('风险雷达读取里程碑就绪度失败: %s', exc)
        return {}


def build_risk_radar(user_id: int = 1, today: Any = None, persist: bool = True,
                     projects: Optional[List[Dict[str, Any]]] = None,
                     plans: Optional[List[Dict[str, Any]]] = None,
                     snapshots: Optional[Dict[str, Dict[str, Any]]] = None,
                     baselines: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    """生成今日风险雷达。projects/plans/snapshots/baselines 可注入（测试用）。"""
    from services import project_assistant as pa
    from services import snapshot_history

    t = _as_date(today)
    now_txt = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
    if projects is None:
        try:
            projects = pa.list_snapshot_summaries() or []
        except Exception as exc:
            logger.debug('风险雷达读取快照摘要失败: %s', exc)
            projects = []
    if plans is None:
        try:
            from routes import plans as plans_routes
            plans = plans_routes.list_plans(user_id) or []
        except Exception as exc:
            logger.debug('风险雷达读取计划库失败: %s', exc)
            plans = []

    yesterday = (t - datetime.timedelta(days=1)).strftime('%Y-%m-%d')
    prev_radar = _load_prev_radar(t)
    prev_readiness = (prev_radar or {}).get('readiness') or {}

    items: List[Dict[str, Any]] = []
    proj_out: List[Dict[str, Any]] = []
    for p in projects or []:
        key = str(p.get('key') or '')
        cur_raw = snapshots.get(key) if snapshots is not None else None
        base_raw = baselines.get(key) if baselines is not None else None
        if snapshots is None and key:
            try:
                cur_raw = pa.load_snapshot(key)
            except Exception as exc:
                logger.debug('风险雷达读取当前快照失败 %s: %s', key, exc)
            try:
                base_day, base_snap = snapshot_history.load_latest_before(key, yesterday)
                base_raw = base_snap
            except Exception as exc:
                logger.debug('风险雷达读取基线快照失败 %s: %s', key, exc)
                base_raw = None
        cur = _snapshot_metrics(cur_raw)
        base = _snapshot_metrics(base_raw)
        if cur and not cur.get('score') and isinstance(p.get('health_score'), (int, float)):
            cur['score'] = p.get('health_score')
        entry = _eval_project(p, cur, base)
        if base_raw and isinstance(base_raw, dict):
            entry['base_day'] = str(base_raw.get('generated_at') or '')[:10]
        proj_out.append(entry)
        items.extend(entry['items'])

    items.extend(_plan_risks(plans, t))

    readiness = _readiness_now(user_id, t)
    r_level = readiness.get('level')
    p_level = (prev_readiness or {}).get('level')
    if r_level in _LEVEL_RANK and p_level in _LEVEL_RANK:
        if _LEVEL_RANK[r_level] > _LEVEL_RANK[p_level]:
            lvl = 'red' if r_level == 'high' else 'yellow'
            items.append({'level': lvl, 'project': readiness.get('scope') or '', 'key': '',
                          'category': 'readiness',
                          'title': (f"主里程碑风险等级恶化：{prev_readiness.get('risk_label') or p_level}"
                                    f" → {readiness.get('risk_label') or r_level}"
                                    f"（{readiness.get('scope', '')} · {readiness.get('milestone', '')}）"),
                          'detail': f"剩余 {readiness.get('days_left', '—')} 天"})
        elif readiness.get('verdict') in ('slip', 'impossible') and prev_readiness.get('verdict') not in ('slip', 'impossible'):
            items.append({'level': 'yellow', 'project': readiness.get('scope') or '', 'key': '',
                          'category': 'readiness',
                          'title': (f"里程碑速率外推转差：{prev_readiness.get('verdict') or '正常'} → {readiness.get('verdict')}"
                                    f"（{readiness.get('scope', '')} · {readiness.get('milestone', '')}）"),
                          'detail': '按近 7 天收敛速度外推，当前速度不足以按期清零 BC'})

    red = [x for x in items if x['level'] == 'red']
    yellow = [x for x in items if x['level'] == 'yellow']
    green = [x for x in items if x['level'] == 'green']
    level = 'red' if red else ('yellow' if yellow else 'green')
    data = {
        'date': t.strftime('%Y-%m-%d'),
        'generated_at': now_txt,
        'level': level,
        'level_label': _LEVEL_CN[level],
        'counts': {'red': len(red), 'yellow': len(yellow), 'green': len(green)},
        'items': red + yellow + green,
        'risks': red + yellow,
        'improvements': green,
        'projects': proj_out,
        'readiness': readiness,
        'baseline_available': any(p.get('base_day') for p in proj_out),
    }
    data['markdown'] = to_markdown(data)
    if persist:
        _save_radar(t, data)
    return data


def to_markdown(data: Dict[str, Any]) -> str:
    d = data or {}
    lines = [f"# 风险雷达 · {d.get('date') or ''}", '']
    counts = d.get('counts') or {}
    risks = d.get('risks') or []
    imps = d.get('improvements') or []
    if not risks and not imps:
        lines.append(f"- 🟢 今日暂无新增或恶化风险（对比昨日快照基线{'可用' if d.get('baseline_available') else '不可用'}）")
    else:
        lines.append(f"今日风险：🔴 高 {counts.get('red', 0)} · 🟡 中 {counts.get('yellow', 0)} · 🟢 改善 {counts.get('green', 0)}")
        lines.append('')
        if risks:
            lines.append('## 需要关注')
            for it in risks:
                tag = f"[{it['project']}] " if it.get('project') else ''
                lines.append(f"- {_LEVEL_ICON.get(it['level'], '•')} {tag}**{it['title']}**")
                if it.get('detail'):
                    lines.append(f"  - {it['detail']}")
        if imps:
            lines.append('')
            lines.append('## 改善项')
            for it in imps:
                tag = f"[{it['project']}] " if it.get('project') else ''
                lines.append(f"- 🟢 {tag}{it['title']}")
        if not d.get('baseline_available'):
            lines.append('')
            lines.append('- 说明：昨日基线不可用，趋势对比仅基于快照陈旧度；待积累一天快照后自动生效')
    rd = d.get('readiness') or {}
    if rd.get('scope'):
        lines.append('')
        lines.append(f"主里程碑：**{rd.get('scope')} · {rd.get('milestone')}**（剩余 {rd.get('days_left', '—')} 天，"
                     f"风险{rd.get('risk_label') or rd.get('level') or '—'}）")
    lines.append('')
    lines.append('（页面 /risk-radar 可查看各项目指标对比；风险变化也会并入每日早报）')
    return '\n'.join(lines).strip() + '\n'