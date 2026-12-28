# -*- coding: utf-8 -*-
"""一页纸高管汇报（v13.8.0）。

把项目快照、计划库里程碑、行动项、计划变更合成 1 页 16:9 汇报（紫色主调），
纯规则拼装、不调大模型，既输出 Markdown 也给页面预览，并可导出 PPTX。

公开 API::

    build_one_pager(project='', user_id=1, today=None) -> dict
    to_markdown(data) -> str
    generate_pptx(data, out_dir=None) -> str（ppt 文件绝对路径）
"""
from __future__ import annotations

import datetime
import logging
import os
import time
from typing import Any, Dict, List, Optional

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt

logger = logging.getLogger(__name__)

# 紫色主调
BG = RGBColor(0x15, 0x0F, 0x2B)
CARD = RGBColor(0x22, 0x1A, 0x3E)
CARD2 = RGBColor(0x2C, 0x22, 0x50)
LINE = RGBColor(0x3D, 0x31, 0x68)
TEXT = RGBColor(0xF4, 0xF1, 0xFC)
TEXT2 = RGBColor(0xBC, 0xB5, 0xD6)
MUTED = RGBColor(0x8E, 0x86, 0xAC)
ACCENT = RGBColor(0x8B, 0x6C, 0xFF)
ACCENT_L = RGBColor(0xC2, 0xB0, 0xFF)
GOOD = RGBColor(0x5B, 0xD6, 0xA0)
WARN = RGBColor(0xF2, 0xB5, 0x5E)
BAD = RGBColor(0xFF, 0x6B, 0x81)

UI_FONT = 'Microsoft YaHei'
NUM_FONT = 'Consolas'
W, H = 13.333, 7.5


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


def _pick_project(summaries: List[Dict[str, Any]], scope: str) -> Optional[Dict[str, Any]]:
    if not summaries:
        return None
    s = str(scope or '').strip().lower()
    if not s:
        # 没指定项目：取当前 Blocker/Critical 最多的项目，优先展示最需要关注的那个
        return max(summaries, key=lambda x: (int(x.get('bc_unresolved') or 0),
                                              int(x.get('unresolved') or 0)))
    for p in summaries:
        if s in str(p.get('key') or '').lower() or s in str(p.get('name') or '').lower():
            return p
    return None


def build_one_pager(project: str = '', user_id: int = 1, today: Any = None) -> Dict[str, Any]:
    t = _as_date(today)
    scope = str(project or '').strip()
    summaries: List[Dict[str, Any]] = []
    try:
        from services import project_assistant as pa
        summaries = pa.list_snapshot_summaries() or []
    except Exception as e:
        logger.debug('一页纸读取项目快照失败: %s', e)
    snap = _pick_project(summaries, scope)
    if snap and not scope:
        scope = str(snap.get('name') or snap.get('key') or '')

    plans: List[Dict[str, Any]] = []
    try:
        from routes import plans as plans_routes
        plans = plans_routes.list_plans(user_id) or []
    except Exception as e:
        logger.debug('一页纸读取计划库失败: %s', e)
    milestones: List[Dict[str, Any]] = []
    try:
        from services import morning_brief as mb
        scoped_plans = [p for p in plans if mb._plan_matches_scope(p, scope)] if scope else plans
        milestones = mb.collect_milestones(scoped_plans, t, past_days=7, ahead_days=7)
    except Exception as e:
        logger.debug('一页纸读取里程碑失败: %s', e)

    changes: List[Dict[str, Any]] = []
    try:
        from services import plan_diff
        changes = plan_diff.recent_changes(user_id, days=7, scope=scope, today=t)
    except Exception as e:
        logger.debug('一页纸读取计划变更失败: %s', e)

    actions = {'overdue': [], 'due_soon': [], 'open_no_due': 0, 'open': 0, 'counts': {}}
    try:
        from services import action_items as ai_svc
        actions = ai_svc.summary(user_id, days=3, today=t)
    except Exception as e:
        logger.debug('一页纸读取行动项失败: %s', e)

    overdue_ms = [m for m in milestones if m.get('state') == 'overdue']
    upcoming_ms = [m for m in milestones if m.get('state') in ('today', 'upcoming')]

    progress: List[str] = []
    risks: List[str] = []
    decisions: List[str] = []
    if snap:
        health = snap.get('health_score')
        hs = snap.get('health_status') or ''
        progress.append(
            f"CR 解决率 {snap.get('resolve_rate', '—')}%，模块通过率 {snap.get('pass_rate', '—')}%"
            f"（{snap.get('pass_modules', 0)}/{snap.get('modules', 0)}）")
        progress.append(f"计划节点：未来 7 天到期 {len(upcoming_ms)} 个，已逾期 {len(overdue_ms)} 个")
        if changes:
            progress.append(f"计划库近 7 天有 {len(changes)} 次变更")
        if upcoming_ms:
            first = upcoming_ms[0]
            progress.append(f"最近节点：{first['node']}（{first['date']}，{first['plan']}）")
        age = snap.get('age_hours')
        if isinstance(age, (int, float)) and age > 24:
            risks.append(f"⚠️ 项目快照距现在 {age:.1f} 小时，数据可能陈旧")
        if isinstance(health, (int, float)) and (health < 50 or str(hs).lower() in ('danger', 'critical')):
            risks.append(f"项目健康分偏低：{health}（{hs or '风险'}）")
        if int(snap.get('bc_unresolved') or 0) > 0:
            risks.append(f"Blocker/Critical 未解决 {snap.get('bc_unresolved')} 条")
        if int(snap.get('fail_modules') or 0) > 0:
            risks.append(f"FAIL 模块 {snap.get('fail_modules')}/{snap.get('modules', 0)} 个")
    else:
        progress.append('暂无项目快照数据（先到项目助手生成一次项目状态）')
    for m in overdue_ms[:2]:
        risks.append(f"逾期里程碑：{m['node']}（{m['date']}，逾期 {abs(m['days_left'])} 天）")
    for c in changes[:2]:
        if c.get('impact'):
            risks.append(f"计划变更 {c.get('plan_name') or ''}：{c.get('impact')}")
    if not risks:
        risks.append('暂无高优先级风险')

    for it in (actions.get('overdue') or [])[:3]:
        decisions.append(f"催办：{it.get('title')}（{it.get('owner') or '未指定'}，逾期 {abs(it.get('days_left') or 0)} 天）")
    for it in (actions.get('due_soon') or [])[:2]:
        decisions.append(f"跟进：{it.get('title')}（{it.get('owner') or '未指定'}，{it.get('due_date')} 到期）")
    for m in overdue_ms[:2]:
        who = f"，{m['owner']}" if m.get('owner') else ''
        decisions.append(f"确认节点：{m['node']}（{m['date']}{who}）")
    if not decisions:
        decisions.append('暂无逾期行动项；保持当前节奏')

    data = {
        'date': t.strftime('%Y-%m-%d'),
        'weekday': '周' + '一二三四五六日'[t.weekday()],
        'scope': scope,
        'project': snap or {},
        'projects': summaries,
        'milestones': milestones,
        'milestones_overdue': overdue_ms,
        'milestones_upcoming': upcoming_ms,
        'plan_changes': changes,
        'actions': actions,
        'progress': progress,
        'risks': risks,
        'decisions': decisions,
        'generated_at': datetime.datetime.now().strftime('%Y-%m-%d %H:%M'),
    }
    data['markdown'] = to_markdown(data)
    return data


def to_markdown(data: Dict[str, Any]) -> str:
    p = data.get('project') or {}
    name = p.get('name') or data.get('scope') or '项目'
    lines = [f"# 一页纸高管汇报 · {name} · {data['date']}（{data['weekday']}）", '']
    if p:
        lines += [
            '| 健康分 | 未解决 CR | Blocker/Critical | FAIL 模块 | CR 解决率 | 数据距现在 |',
            '|---|---|---|---|---|---|',
            f"| {p.get('health_score', '—')} | {p.get('unresolved', 0)} | {p.get('bc_unresolved', 0)} | "
            f"{p.get('fail_modules', 0)}/{p.get('modules', 0)} | {p.get('resolve_rate', '—')}% | "
            f"{p.get('age_hours', '—')}h |",
            '',
        ]
    lines.append('## 本周进展')
    lines += [f'- {x}' for x in data.get('progress') or []]
    lines.append('')
    lines.append('## Top 风险')
    lines += [f'- {x}' for x in data.get('risks') or []]
    lines.append('')
    lines.append('## 需决策 / 待跟进')
    lines += [f'- {x}' for x in data.get('decisions') or []]
    lines.append('')
    lines.append('## 计划变更（近 7 天）')
    if data.get('plan_changes'):
        try:
            from services import plan_diff
            lines += plan_diff.format_changes_markdown(data['plan_changes'], limit=5).splitlines()
        except Exception:
            lines += [f"- {c.get('summary')}" for c in data['plan_changes'][:5]]
    else:
        lines.append('- 近 7 天无计划变更')
    return '\n'.join(lines).strip() + '\n'


# ==================== PPTX 生成 ====================

def _rect(slide, x, y, w, h, color, radius=True):
    shape = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE if radius else MSO_SHAPE.RECTANGLE,
        Inches(x), Inches(y), Inches(w), Inches(h))
    shape.fill.solid()
    shape.fill.fore_color.rgb = color
    shape.line.fill.background()
    if radius:
        try:
            shape.adjustments[0] = 0.08
        except Exception as e:
            logger.debug('PPT 圆角调整失败: %s', e)
    return shape


def _text(slide, x, y, w, h, text, size=14, color=TEXT, bold=False, font=UI_FONT,
          align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP):
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = box.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = anchor
    parts = str(text).split('\n')
    for i, part in enumerate(parts):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        run = p.add_run()
        run.text = part
        run.font.size = Pt(size)
        run.font.bold = bold
        run.font.color.rgb = color
        run.font.name = font
    return box


def _bullets(slide, x, y, w, h, items: List[str], size=12, color=TEXT,
             bullet_color=ACCENT_L, gap=5):
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = box.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    items = items or ['—']
    for i, item in enumerate(items):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.space_after = Pt(gap)
        r1 = p.add_run()
        r1.text = '• '
        r1.font.size = Pt(size)
        r1.font.color.rgb = bullet_color
        r1.font.name = UI_FONT
        r2 = p.add_run()
        r2.text = str(item)
        r2.font.size = Pt(size)
        r2.font.color.rgb = color
        r2.font.name = UI_FONT
    return box


def _kpi_card(slide, x, y, w, h, label: str, value: str, hint: str, value_color=TEXT):
    _rect(slide, x, y, w, h, CARD)
    _rect(slide, x, y + 0.14, 0.055, h - 0.28, ACCENT, radius=False)
    _text(slide, x + 0.24, y + 0.14, w - 0.36, 0.26, label, 10.5, TEXT2, font=UI_FONT)
    _text(slide, x + 0.24, y + 0.4, w - 0.36, 0.42, value, 24, value_color, bold=True, font=NUM_FONT)
    _text(slide, x + 0.24, y + 0.84, w - 0.36, 0.22, hint, 9.5, MUTED, font=UI_FONT)


def _panel(slide, x, y, w, h, title: str, items: List[str], accent=ACCENT_L, max_items=6,
           size=11.5, item_color=TEXT):
    _rect(slide, x, y, w, h, CARD)
    _text(slide, x + 0.22, y + 0.16, w - 0.44, 0.3, title, 13, accent, bold=True, font=UI_FONT)
    _bullets(slide, x + 0.22, y + 0.58, w - 0.44, h - 0.72, (items or [])[:max_items],
             size=size, color=item_color, bullet_color=accent, gap=4)


def generate_pptx(data: Dict[str, Any], out_dir: Optional[str] = None) -> str:
    prs = Presentation()
    prs.slide_width = Inches(W)
    prs.slide_height = Inches(H)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = BG

    # 顶部紫色装饰条
    _rect(slide, 0, 0, W, 0.09, ACCENT, radius=False)

    p = data.get('project') or {}
    pname = p.get('name') or data.get('scope') or '项目'
    _text(slide, 0.6, 0.34, 8.2, 0.5, f'{pname} · 一页纸高管汇报', 24, TEXT, bold=True, font=UI_FONT)
    _text(slide, 0.6, 0.84, 8.2, 0.26,
          f"{data.get('date')}（{data.get('weekday')}） · 自动汇总自项目快照 / 计划库 / 行动项",
          10.5, TEXT2, font=UI_FONT)
    _text(slide, 8.8, 0.42, 3.95, 0.5, 'EXECUTIVE ONE-PAGER', 11, ACCENT_L,
          bold=True, font=NUM_FONT, align=PP_ALIGN.RIGHT)

    # KPI 卡片
    health = p.get('health_score') if p else None
    health_color = GOOD if isinstance(health, (int, float)) and health >= 70 else (
        WARN if isinstance(health, (int, float)) and health >= 40 else (BAD if isinstance(health, (int, float)) else TEXT))
    kpis = [
        ('健康分', str(health if health is not None else '—'), f"状态 {p.get('health_status') or '—'}", health_color),
        ('未解决 CR', str(p.get('unresolved', '—')) if p else '—',
         f"解决率 {p.get('resolve_rate', '—')}%" if p else '暂无快照', TEXT),
        ('Blocker / Critical', str(p.get('bc_unresolved', '—')) if p else '—',
         '需优先清零' if p and int(p.get('bc_unresolved') or 0) else '当前可控',
         BAD if p and int(p.get('bc_unresolved') or 0) > 0 else GOOD),
        ('FAIL 模块', f"{p.get('fail_modules', '—')}/{p.get('modules', '—')}" if p else '—',
         f"通过率 {p.get('pass_rate', '—')}%" if p else '暂无快照',
         WARN if p and int(p.get('fail_modules') or 0) > 0 else GOOD),
    ]
    x0, y0, cw, ch, gap = 0.6, 1.28, 2.9, 1.2, 0.18
    for i, (label, value, hint, color) in enumerate(kpis):
        _kpi_card(slide, x0 + i * (cw + gap), y0, cw, ch, label, value, hint, value_color=color)

    # 三栏内容
    col_y, col_h, col_w, col_gap = 2.72, 3.42, 3.92, 0.23
    _panel(slide, 0.6, col_y, col_w, col_h, '本周进展 / 关键指标', data.get('progress') or [],
           accent=GOOD, max_items=6, size=11.5)
    _panel(slide, 0.6 + col_w + col_gap, col_y, col_w, col_h, 'TOP 风险', data.get('risks') or [],
           accent=BAD, max_items=6, size=11.5)
    _panel(slide, 0.6 + 2 * (col_w + col_gap), col_y, col_w, col_h, '需决策 / 待跟进',
           data.get('decisions') or [], accent=WARN, max_items=6, size=11.5)

    # 底部计划变更条
    by, bh = 6.28, 0.72
    _rect(slide, 0.6, by, 12.13, bh, CARD2)
    changes = data.get('plan_changes') or []
    if changes:
        ch_txt = ' ｜ '.join(f"{c.get('plan_name') or '计划'}：{c.get('summary') or ''}" for c in changes[:2])
    else:
        ch_txt = '近 7 天计划库无变更'
    _text(slide, 0.82, by + 0.1, 1.5, 0.24, '计划变更', 10.5, ACCENT_L, bold=True, font=UI_FONT)
    _text(slide, 2.22, by + 0.1, 10.3, 0.52, ch_txt, 10.5, TEXT, font=UI_FONT)

    _text(slide, 0.6, 7.12, 8, 0.22,
          f"Potential Tools · 一页纸高管汇报 · 生成时间 {data.get('generated_at')}",
          9, MUTED, font=UI_FONT)
    if p.get('generated_at'):
        _text(slide, 8.6, 7.12, 4.13, 0.22, f"数据快照：{p.get('generated_at')}", 9,
              MUTED, font=UI_FONT, align=PP_ALIGN.RIGHT)

    if not out_dir:
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        out_dir = os.path.join(root, 'static', 'generated')
    os.makedirs(out_dir, exist_ok=True)
    fname = f"one_pager_{time.strftime('%Y%m%d_%H%M%S')}.pptx"
    path = os.path.join(out_dir, fname)
    prs.save(path)
    return path