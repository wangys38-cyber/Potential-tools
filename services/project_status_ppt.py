# -*- coding: utf-8 -*-
"""所有项目状态 PPT：从项目助手快照生成一份可直接交付的总览演示文稿。

版式与产品一致：ink 深色底、冷蓝 accent、Segoe UI + Consolas 数字。
只依赖 python-pptx，不调用大模型，数字全部来自快照。
"""
import datetime
import os

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt
import logging

logger = logging.getLogger(__name__)

BG = RGBColor(0x0B, 0x0D, 0x14)
CARD = RGBColor(0x11, 0x14, 0x1C)
TEXT = RGBColor(0xEE, 0xF0, 0xF5)
TEXT2 = RGBColor(0xA3, 0xA9, 0xB8)
MUTED = RGBColor(0x7A, 0x82, 0x96)
LINE = RGBColor(0x25, 0x29, 0x34)
ACCENT = RGBColor(0x6E, 0xA8, 0xFE)
GOOD = RGBColor(0x4C, 0xC3, 0x8A)
BAD = RGBColor(0xE5, 0x48, 0x4D)
WARN = RGBColor(0xD9, 0xA4, 0x4E)

UI_FONT = 'Segoe UI'
NUM_FONT = 'Consolas'
W, H = 13.333, 7.5


def _slides_dir():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    path = os.path.join(root, 'static', 'generated')
    os.makedirs(path, exist_ok=True)
    return path


def _bg(slide):
    slide.background.fill.solid()
    slide.background.fill.fore_color.rgb = BG


def _text(slide, x, y, w, h, text, size=14, color=TEXT, bold=False,
          font=UI_FONT, align=PP_ALIGN.LEFT, anchor=MSO_ANCHOR.TOP, spacing=None):
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = box.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = anchor
    p = tf.paragraphs[0]
    p.alignment = align
    if spacing:
        p.space_after = Pt(spacing)
    run = p.add_run()
    run.text = str(text)
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = color
    run.font.name = font
    return box


def _line(slide, x, y, w, color=LINE, weight=0.75):
    ln = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x), Inches(y),
                                    Inches(x + w), Inches(y))
    ln.line.color.rgb = color
    ln.line.width = Pt(weight)
    return ln


def _rect(slide, x, y, w, h, color, radius=False):
    shape = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGLE if radius else MSO_SHAPE.RECTANGLE,
        Inches(x), Inches(y), Inches(w), Inches(h))
    shape.fill.solid()
    shape.fill.fore_color.rgb = color
    shape.line.fill.background()
    if radius:
        try:
            shape.adjustments[0] = 0.08
        except Exception:
            logger.debug("[silent] _rect 忽略异常", exc_info=True)
    return shape


def _footer(slide, page, generated_at):
    _line(slide, 0.7, 6.85, 11.95)
    _text(slide, 0.7, 6.95, 6, 0.3, 'Potential Tools · 项目状态总览', 10, MUTED)
    _text(slide, 8.6, 6.95, 4.05, 0.3, f'{generated_at}  ·  {page}', 10,
          MUTED, font=NUM_FONT, align=PP_ALIGN.RIGHT)


def _rate_color(rate):
    if rate is None:
        return MUTED
    return GOOD if rate >= 90 else (WARN if rate >= 70 else BAD)


def _health(score):
    try:
        score = int(round(float(score)))
    except (TypeError, ValueError):
        return '—', '—', MUTED
    label = '健康' if score >= 80 else ('关注' if score >= 60 else '风险')
    color = GOOD if score >= 80 else (WARN if score >= 60 else BAD)
    return str(score), label, color


def _project_rows():
    from services.pa_snapshot import list_snapshot_summaries, load_snapshot
    summaries = list_snapshot_summaries() or []
    rows = []
    for s in summaries:
        rate = s.get('resolve_rate')
        rows.append({
            **s,
            'rate': rate if rate is not None else 0,
            'snap': load_snapshot(s.get('key') or '') or {},
        })
    rows.sort(key=lambda r: (-(r.get('unresolved') or 0), str(r.get('name') or '')))
    return rows


def _title_slide(prs, rows, stamp):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _bg(slide)
    _text(slide, 0.7, 0.62, 8, 0.4, 'AIW & IOT  ·  项目状态', 12, ACCENT, font=NUM_FONT)
    _text(slide, 0.7, 1.05, 10.5, 0.9, '所有项目状态总览', 34, TEXT, bold=False)
    total = sum(int(r.get('total') or 0) for r in rows)
    unresolved = sum(int(r.get('unresolved') or 0) for r in rows)
    overall = round((total - unresolved) / total * 100, 1) if total else 0
    _text(slide, 0.7, 2.05, 11.9, 0.4,
          f'{len(rows)} 个项目 · {total:,} 个 Bug · {unresolved:,} 个未解决 · 整体解决率 {overall}%',
          13, TEXT2)
    _text(slide, 0.7, 2.42, 11.9, 0.35,
          f'数据来自项目助手最新快照 · 生成于 {stamp}', 11, MUTED)

    # 表头
    y = 2.85
    xs = [0.7, 4.5, 5.9, 7.2, 9.1, 10.7]
    for (x, w, label, align) in (
            (xs[0], 2.0, '项目', PP_ALIGN.LEFT),
            (xs[1] - 1.4, 1.4, '总 Bug', PP_ALIGN.RIGHT),
            (xs[2] - 1.4, 1.4, '未解决', PP_ALIGN.RIGHT),
            (xs[3], 1.2, '解决率', PP_ALIGN.LEFT),
            (xs[4], 1.2, '健康分', PP_ALIGN.LEFT),
            (xs[5] - 1.6, 1.6, '更新时间', PP_ALIGN.RIGHT)):
        _text(slide, x, y, w, 0.3, label, 10, MUTED, font=NUM_FONT, align=align)
    _line(slide, 0.7, y + 0.35, 11.95)

    row_y = y + 0.42
    for r in rows:
        name = str(r.get('name') or r.get('key') or '')
        key = str(r.get('key') or '')
        _text(slide, xs[0], row_y, 3.6, 0.28, name, 13, TEXT)
        _text(slide, xs[0], row_y + 0.22, 3.6, 0.22, key, 9, MUTED, font=NUM_FONT)
        _text(slide, xs[1] - 0.4, row_y + 0.02, 1.0, 0.28, f"{int(r.get('total') or 0):,}",
              13, TEXT2, font=NUM_FONT, align=PP_ALIGN.RIGHT)
        _text(slide, xs[2] - 0.4, row_y + 0.02, 1.0, 0.28, f"{int(r.get('unresolved') or 0):,}",
              13, TEXT2, font=NUM_FONT, align=PP_ALIGN.RIGHT)
        # 解决率：细条 + 数字
        _rect(slide, xs[3], row_y + 0.12, 0.75, 0.06, RGBColor(0x22, 0x26, 0x2F))
        rate = float(r.get('rate') or 0)
        _rect(slide, xs[3], row_y + 0.12, 0.75 * max(0, min(100, rate)) / 100, 0.06,
              _rate_color(rate))
        _text(slide, xs[3] + 0.85, row_y + 0.02, 0.9, 0.28, f'{rate:.0f}%', 12, TEXT2,
              font=NUM_FONT)
        score, label, color = _health(r.get('health_score'))
        _text(slide, xs[4], row_y + 0.02, 0.5, 0.28, score, 12, color, font=NUM_FONT)
        _text(slide, xs[4] + 0.5, row_y + 0.05, 0.8, 0.25, label, 9, MUTED)
        _text(slide, xs[5] - 0.9, row_y + 0.02, 1.8, 0.28,
              str(r.get('generated_at') or '')[:16], 10, MUTED, font=NUM_FONT,
              align=PP_ALIGN.RIGHT)
        _line(slide, 0.7, row_y + 0.46, 11.95, RGBColor(0x1A, 0x1E, 0x28))
        row_y += 0.5
    _footer(slide, '01', stamp)


def _risk_slide(prs, rows, stamp):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _bg(slide)
    _text(slide, 0.7, 0.6, 8, 0.35, '组合风险', 11, ACCENT, font=NUM_FONT)
    _text(slide, 0.7, 0.95, 10, 0.5, '未解决 Bug 分布', 24, TEXT)
    _text(slide, 0.7, 1.48, 11, 0.3, '按未解决数量等比缩放 · 右侧为未解决数与解决率', 11, MUTED)

    top = max([int(r.get('unresolved') or 0) for r in rows] + [1])
    y = 2.05
    for r in rows:
        total = int(r.get('total') or 0)
        unresolved = int(r.get('unresolved') or 0)
        name = str(r.get('name') or r.get('key') or '')
        _text(slide, 0.7, y, 2.6, 0.3, name, 12, TEXT2)
        _rect(slide, 3.35, y + 0.08, 7.2, 0.12, RGBColor(0x1A, 0x1E, 0x28))
        _rect(slide, 3.35, y + 0.08, 7.2 * unresolved / top, 0.12, ACCENT)
        _text(slide, 10.75, y - 0.01, 0.8, 0.3, f'{unresolved:,}', 12, TEXT, font=NUM_FONT,
              align=PP_ALIGN.RIGHT)
        _text(slide, 11.6, y + 0.02, 1.1, 0.3,
              f'{round((total - unresolved) / total * 100, 1) if total else 0}%',
              10, MUTED, font=NUM_FONT, align=PP_ALIGN.RIGHT)
        y += 0.58
    _text(slide, 10.75, 1.55, 0.8, 0.25, '未解决', 9, MUTED, font=NUM_FONT,
          align=PP_ALIGN.RIGHT)
    _text(slide, 11.6, 1.55, 1.1, 0.25, '解决率', 9, MUTED, font=NUM_FONT,
          align=PP_ALIGN.RIGHT)
    _footer(slide, '02', stamp)


def _project_slide(prs, row, page, stamp):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _bg(slide)
    name = str(row.get('name') or row.get('key') or '')
    key = str(row.get('key') or '')
    snap = row.get('snap') or {}
    total = int(row.get('total') or 0)
    unresolved = int(row.get('unresolved') or 0)
    rate = float(row.get('rate') or 0)
    score, label, color = _health(row.get('health_score'))

    _text(slide, 0.7, 0.55, 7, 0.35, f'{key}  ·  项目状态', 11, ACCENT, font=NUM_FONT)
    _text(slide, 0.7, 0.9, 9, 0.6, name, 28, TEXT)
    _text(slide, 9.8, 0.95, 2.85, 0.3, f'数据 {str(row.get("generated_at") or "")[:16]}',
          10, MUTED, font=NUM_FONT, align=PP_ALIGN.RIGHT)
    _line(slide, 0.7, 1.62, 11.95)

    # KPI 四个数字
    stats = [
        ('总 Bug', f'{total:,}', TEXT),
        ('未解决', f'{unresolved:,}', TEXT),
        ('解决率', f'{rate:.1f}%', _rate_color(rate)),
        ('健康分', score, color),
    ]
    x = 0.7
    for i, (label_i, value, color_i) in enumerate(stats):
        _text(slide, x, 1.95, 2.0, 0.25, label_i, 10, MUTED)
        _text(slide, x, 2.25, 2.4, 0.6, value, 30, color_i, font=NUM_FONT)
        x += 3.0

    modules = snap.get('modules') or []
    fail_mods = [m for m in modules if m.get('fail')]
    bc = snap.get('unresolved_bc') or []
    # 左侧：模块与严重度
    _text(slide, 0.7, 3.25, 4.2, 0.3, '模块状态', 11, MUTED, font=NUM_FONT)
    _text(slide, 0.7, 3.55, 4.2, 0.35,
          f'FAIL {len(fail_mods)} 个  ·  PASS {max(len(modules) - len(fail_mods), 0)} 个',
          13, TEXT2)
    sev = (snap.get('unresolved_severity_counts') or {})
    _text(slide, 0.7, 4.05, 4.2, 0.3, '未解决严重度', 11, MUTED, font=NUM_FONT)
    sev_line = '   '.join(f'{k} {v}' for k, v in (
        ('Blocker', sev.get('blocker', 0)), ('Critical', sev.get('critical', 0)),
        ('Major', sev.get('major', 0))) if v)
    _text(slide, 0.7, 4.35, 4.4, 0.35, sev_line or '没有未解决 BC', 12, TEXT2, font=NUM_FONT)
    _text(slide, 0.7, 4.9, 4.2, 0.3, '健康度', 11, MUTED, font=NUM_FONT)
    _text(slide, 0.7, 5.2, 4.2, 0.35, f'{score}  ·  {label}', 14, color)

    # 右侧：未解决 BC 清单
    _text(slide, 5.55, 3.25, 6.8, 0.3, '未解决 Blocker / Critical', 11, MUTED, font=NUM_FONT)
    y = 3.55
    if bc:
        for it in bc[:5]:
            sev_raw = str(it.get('sev') or '').lower()
            dot_color = BAD if sev_raw == 'blocker' else WARN
            dot = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(5.58), Inches(y + 0.08),
                                         Inches(0.07), Inches(0.07))
            dot.fill.solid()
            dot.fill.fore_color.rgb = dot_color
            dot.line.fill.background()
            title = str(it.get('title') or '').strip()
            if len(title) > 46:
                title = title[:46] + '…'
            _text(slide, 5.78, y, 6.4, 0.3, title, 11, TEXT2)
            _text(slide, 5.78, y + 0.24, 6.4, 0.25,
                  f"{it.get('id') or ''}  ·  {it.get('module') or ''}  ·  {it.get('status') or ''}",
                  9, MUTED, font=NUM_FONT)
            y += 0.54
            if y > 6.5:
                break
    else:
        _text(slide, 5.55, 3.6, 6.5, 0.35, '没有未解决的 Blocker / Critical', 12, MUTED)
    _footer(slide, f'{page:02d}', stamp)


def _closing_slide(prs, rows, stamp):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    _bg(slide)
    _text(slide, 0.7, 0.7, 8, 0.35, '口径与来源', 11, ACCENT, font=NUM_FONT)
    _text(slide, 0.7, 1.05, 10, 0.55, '这份 PPT 的数字从哪里来', 24, TEXT)
    lines = [
        '数据来自「项目助手」的快照，不经过大模型改写，数字与页面一致',
        '总 Bug 只统计 Bug 类型工单，Story / Task 等不计入',
        '未解决口径与 CR 分析页一致：状态未关闭，包含 Verified',
        '健康分：100 分基准，按未解决 BC、未解决率、FAIL 模块与 Blocker 扣分',
        f'本次共 {len(rows)} 个项目，生成时间 {stamp}',
    ]
    y = 1.9
    for item in lines:
        _rect(slide, 0.72, y + 0.12, 0.05, 0.05, ACCENT)
        _text(slide, 0.95, y, 11.2, 0.4, item, 14, TEXT2)
        y += 0.62
    _footer(slide, f'{len(rows) + 3:02d}', stamp)


def build_all_projects_pptx(out_dir=None):
    """生成所有项目状态总览。返回 (绝对路径, 文件名, 项目数)。"""
    rows = _project_rows()
    stamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
    prs = Presentation()
    prs.slide_width = Inches(W)
    prs.slide_height = Inches(H)

    _title_slide(prs, rows, stamp)
    _risk_slide(prs, rows, stamp)
    page = 3
    for row in rows:
        _project_slide(prs, row, page, stamp)
        page += 1
    _closing_slide(prs, rows, stamp)

    folder = out_dir or _slides_dir()
    os.makedirs(folder, exist_ok=True)
    # 只保留最近 12 份，避免 static 目录越积越多
    try:
        olds = sorted((os.path.join(folder, n) for n in os.listdir(folder)
                       if n.startswith('project_status_') and n.endswith('.pptx')),
                      key=os.path.getmtime, reverse=True)
        for old in olds[11:]:
            os.remove(old)
    except OSError:
        pass
    filename = 'project_status_%s.pptx' % datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    path = os.path.join(folder, filename)
    prs.save(path)
    return path, filename, len(rows)
