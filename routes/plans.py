# -*- coding: utf-8 -*-
"""计划生成与存储 Blueprint — /api/plans/*

服务端计划库（替代原先只写 localStorage 的做法），并提供三种输入解析：
- 截图：前端调 /api/ocr 取文字后走 /api/plans/parse
- 表格：/api/plans/import 直接上传 xlsx / csv
- 文本：/api/plans/parse
"""
import csv
import io
import json
import logging
import re
import time
import uuid
from datetime import date, datetime, timedelta

from flask import Blueprint, request, jsonify
from sqlalchemy import text

import auth
from db.base import engine

logger = logging.getLogger(__name__)

NODE_FIELDS = ('name', 'duration', 'date', 'isMilestone', 'owner', 'note', 'status', 'deps', 'subtasks')


# ==================== 表结构 ====================

def _ensure_table():
    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS plans (
                id TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                name TEXT,
                project_type TEXT,
                start_date TEXT,
                source TEXT,
                nodes TEXT,
                meta TEXT,
                created_at REAL DEFAULT 0,
                updated_at REAL DEFAULT 0
            )
        """))
        conn.execute(text("CREATE INDEX IF NOT EXISTS idx_plans_user ON plans(user_id, updated_at)"))


try:
    _ensure_table()
except Exception as _e:  # 表建失败不能拖垮整个应用启动
    logger.error(f"plans 表初始化失败: {_e}")


# ==================== 读写 ====================

def _now():
    return time.time()


def _new_id():
    return 'pl_' + uuid.uuid4().hex[:10]


def _row_to_plan(row):
    m = row._mapping
    try:
        nodes = json.loads(m['nodes'] or '[]')
    except (json.JSONDecodeError, TypeError):
        nodes = []
    try:
        meta = json.loads(m['meta'] or '{}')
    except (json.JSONDecodeError, TypeError):
        meta = {}
    return {
        'id': m['id'],
        'projectName': m['name'] or '未命名项目',
        'projectType': m['project_type'] or '',
        'startDate': m['start_date'] or '',
        'source': m['source'] or '',
        'nodes': nodes,
        'meta': meta,
        'createdAt': m['created_at'] or 0,
        'updatedAt': m['updated_at'] or 0,
    }


def list_plans(user_id, limit=200):
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT * FROM plans WHERE user_id = :uid ORDER BY updated_at DESC LIMIT :lim"),
            {'uid': user_id, 'lim': int(limit)}
        ).fetchall()
    return [_row_to_plan(r) for r in rows]


def get_plan(user_id, plan_id):
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT * FROM plans WHERE id = :pid AND user_id = :uid"),
            {'pid': plan_id, 'uid': user_id}
        ).fetchone()
    return _row_to_plan(row) if row else None


def save_plan(user_id, payload, plan_id=None):
    """新建或整体更新计划，返回落库后的计划"""
    nodes = payload.get('nodes') or []
    if not isinstance(nodes, list):
        nodes = []
    nodes = [_clean_node(n, i) for i, n in enumerate(nodes)]

    pid = plan_id or payload.get('id') or _new_id()
    name = (payload.get('projectName') or payload.get('name') or '未命名项目').strip()
    project_type = (payload.get('projectType') or payload.get('project_type') or '').strip()
    start_date = _parse_any_date(payload.get('startDate') or payload.get('start_date') or '') or ''
    source = (payload.get('source') or '').strip()
    meta = payload.get('meta') or {}
    if not isinstance(meta, dict):
        meta = {}

    # 只补空日期、不覆盖已有；矩阵板（带 Plan/CWV 两列日期）本身就是离散里程碑，
    # 顺推只会编出一串假日期，所以不补
    board = any(n.get('planDate') or n.get('cwvDate') for n in nodes)
    if not board and (start_date or any(n.get('date') for n in nodes)):
        nodes = _fill_dates(nodes, start_date)

    now = _now()
    old_nodes = None
    old_updated_at = None
    with engine.begin() as conn:
        existed = conn.execute(
            text("SELECT created_at, nodes, updated_at FROM plans WHERE id = :pid AND user_id = :uid"),
            {'pid': pid, 'uid': user_id}
        ).fetchone()
        created = existed._mapping['created_at'] if existed else now
        if existed:
            old_updated_at = existed._mapping['updated_at']
            try:
                old_nodes = json.loads(existed._mapping['nodes'] or '[]')
            except (json.JSONDecodeError, TypeError):
                old_nodes = []
            conn.execute(
                text("""UPDATE plans SET name=:name, project_type=:pt, start_date=:sd, source=:src,
                        nodes=:nodes, meta=:meta, updated_at=:up WHERE id=:pid AND user_id=:uid"""),
                {'name': name, 'pt': project_type, 'sd': start_date, 'src': source,
                 'nodes': json.dumps(nodes, ensure_ascii=False),
                 'meta': json.dumps(meta, ensure_ascii=False),
                 'up': now, 'pid': pid, 'uid': user_id}
            )
        else:
            conn.execute(
                text("""INSERT INTO plans (id, user_id, name, project_type, start_date, source, nodes, meta, created_at, updated_at)
                        VALUES (:pid, :uid, :name, :pt, :sd, :src, :nodes, :meta, :ca, :up)"""),
                {'pid': pid, 'uid': user_id, 'name': name, 'pt': project_type, 'sd': start_date,
                 'src': source, 'nodes': json.dumps(nodes, ensure_ascii=False),
                 'meta': json.dumps(meta, ensure_ascii=False), 'ca': created, 'up': now}
            )
    try:
        from services.plan_schedule import invalidate_plan_cache
        invalidate_plan_cache(user_id)
    except Exception as e:
        logger.debug('忽略异常: %s', e)
    # v13.8.0 计划变更 Diff：首次跟踪时补旧版快照，有变化再记新版
    try:
        from services import plan_diff
        plan_diff.record_save(user_id, pid, old_nodes, old_updated_at, nodes, now)
    except Exception as e:
        logger.debug('记录计划历史失败: %s', e)
    return get_plan(user_id, pid)


def delete_plan(user_id, plan_id):
    with engine.begin() as conn:
        res = conn.execute(text("DELETE FROM plans WHERE id = :pid AND user_id = :uid"),
                           {'pid': plan_id, 'uid': user_id})
    try:
        from services.plan_schedule import invalidate_plan_cache
        invalidate_plan_cache(user_id)
    except Exception as e:
        logger.debug('忽略异常: %s', e)
    return res.rowcount


def _clean_node(node, idx):
    if isinstance(node, str):
        node = {'name': node}
    if not isinstance(node, dict):
        node = {}
    name = str(node.get('name') or '').strip() or f'节点 {idx + 1}'
    try:
        duration = float(node.get('duration') or 0)
    except (TypeError, ValueError):
        duration = 0
    subtasks = node.get('subtasks') if isinstance(node.get('subtasks'), list) else []
    subtasks = [{'title': str(s.get('title') if isinstance(s, dict) else s)[:200],
                 'done': bool(s.get('done')) if isinstance(s, dict) else False}
                for s in subtasks][:50]
    deps = node.get('deps') if isinstance(node.get('deps'), list) else []
    deps = [str(d)[:80] for d in deps][:20]
    return {
        'index': idx + 1,
        'name': name[:120],
        'category': str(node.get('category') or '')[:60],
        'duration': duration,
        'date': str(node.get('date') or '')[:10],
        'planDate': str(node.get('planDate') or '')[:10],
        'cwvDate': str(node.get('cwvDate') or '')[:10],
        'doneDate': _parse_any_date(node.get('doneDate')),
        'isMilestone': bool(node.get('isMilestone')),
        'owner': str(node.get('owner') or '')[:60],
        'note': str(node.get('note') or '')[:2000],
        'status': str(node.get('status') or 'pending')[:20],
        'deps': deps,
        'subtasks': subtasks,
    }


# ==================== 日期与排期 ====================

def _parse_any_date(raw, default_year=None):
    """把 2026-11-09 / 2026/11/09 / 11月9日 / 11-09 统一成 YYYY-MM-DD"""
    if not raw:
        return ''
    if isinstance(raw, (datetime, date)):
        return raw.strftime('%Y-%m-%d')
    s = str(raw).strip()
    m = re.search(r'(\d{4})[-/年.](\d{1,2})[-/月.](\d{1,2})', s)
    if m:
        return f'{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}'
    m = re.search(r'(\d{1,2})[-/.月](\d{1,2})日?', s)
    if m:
        y = default_year or datetime.now().year
        return f'{y:04d}-{int(m.group(1)):02d}-{int(m.group(2)):02d}'
    return ''


def _next_workday(d):
    while d.weekday() >= 5:
        d += timedelta(days=1)
    return d


_EXPLICIT_YEAR_RE = re.compile(r'(\d{4})\s*[-/年.]\s*\d{1,2}')


def _normalize_dates(nodes, start_date=''):
    """统一整理节点日期：年份兜底、丢弃解析不了的日期，再交给 _fill_dates 补齐空档。

    截图 OCR 出来的日期常常只有「10/30」，模型容易顺手编一个 2021。
    规则：
    - 原文写了年份：只接受 [基准年, 基准年+1]，越界按基准年重算；
      重算后若该月日已比今天早 45 天以上，算跨年计划，落到基准年+1。
    - 原文没写年份：先按基准年补；若该月日已比今天早 45 天以上，补基准年+1。
    """
    today = datetime.now().date()
    base = today.year
    if start_date:
        try:
            base = int(str(start_date)[:4])
        except ValueError:
            base = today.year

    def _norm_one(raw):
        raw = str(raw or '').strip()
        if not raw:
            return ''
        parsed = _parse_any_date(raw, default_year=base)
        if not parsed:
            return ''
        m = _EXPLICIT_YEAR_RE.search(raw)
        explicit_year = int(m.group(1)) if m else None
        y, mo, dd = (int(x) for x in parsed.split('-'))
        try:
            candidate = date(base, mo, dd)
        except ValueError:
            return ''
        if explicit_year is not None and base <= explicit_year <= base + 1:
            return candidate.replace(year=explicit_year).strftime('%Y-%m-%d')
        if candidate < today - timedelta(days=45):
            candidate = date(base + 1, mo, dd)
        return candidate.strftime('%Y-%m-%d')

    for n in nodes:
        n['date'] = _norm_one(n.get('date'))
        if 'planDate' in n or 'cwvDate' in n:
            n['planDate'] = _norm_one(n.get('planDate'))
            n['cwvDate'] = _norm_one(n.get('cwvDate'))
            # 矩阵板的节点以 Plan 为准，没有 Plan 才用 CWV
            if not n['date']:
                n['date'] = n['planDate'] or n['cwvDate']
    return nodes


def _fill_dates(nodes, start_date):
    """缺日期的节点按「上一节点 + 工期（自然周 × 7，跳周末）」补齐，只补空、不覆盖已有日期"""
    try:
        cur = datetime.strptime(start_date, '%Y-%m-%d').date() if start_date else datetime.now().date()
    except ValueError:
        cur = datetime.now().date()
    cur = _next_workday(cur)
    for i, n in enumerate(nodes):
        if n.get('date'):
            try:
                cur = datetime.strptime(n['date'], '%Y-%m-%d').date()
            except ValueError:
                pass
        else:
            n['date'] = cur.strftime('%Y-%m-%d')
        weeks = float(n.get('duration') or 0)
        if i < len(nodes) - 1:
            cur = _next_workday(cur + timedelta(days=int(round(weeks * 7)) if weeks else 0))
    return nodes


# ==================== 表格解析 ====================

_COLUMN_ALIASES = {
    'name': ('节点', '节点名称', '任务', '任务名称', '名称', '事项', '工作项', 'name', 'task', 'subject', 'milestone name'),
    'duration': ('工期', '周期', '周数', '时长', 'duration', 'weeks', '周'),
    'date': ('日期', '计划日期', '开始日期', '开始', '截止日期', 'date', 'start', 'start date'),
    'owner': ('负责人', '责任人', 'owner', 'assignee', '责任'),
    'status': ('状态', 'status', '进度'),
    'note': ('备注', '说明', '详情', 'note', 'detail', 'comment', '描述'),
    'deps': ('依赖', '前置', 'deps', 'dependency', 'predecessor'),
    'milestone': ('里程碑', 'milestone', '是否里程碑'),
}


def _match_column(header):
    h = str(header or '').strip().lower()
    if not h:
        return None
    for key, aliases in _COLUMN_ALIASES.items():
        for a in aliases:
            if a.lower() in h:
                return key
    return None


def _rows_to_nodes(rows, headers=None):
    """把二维表转成节点；首行识别为表头，识别不到就把第一列当节点名"""
    if not rows:
        return [], {}
    first = [str(c or '').strip() for c in rows[0]]
    mapping = {}
    for i, cell in enumerate(first):
        key = _match_column(cell)
        if key and key not in mapping:
            mapping[key] = i
    has_header = len(mapping) >= 2 and ('name' in mapping)
    body = rows[1:] if has_header else rows
    if 'name' not in mapping:
        mapping = {'name': 0}
        if len(first) > 1 and re.search(r'\d', first[1]):
            mapping['duration'] = 1
        if len(first) > 2:
            mapping['date'] = 2

    nodes = []
    for r in body:
        cells = [str(c).strip() if c is not None else '' for c in r]
        if not any(cells):
            continue
        name = cells[mapping['name']] if mapping['name'] < len(cells) else ''
        if not name:
            continue
        node = {'name': name}
        if 'duration' in mapping and mapping['duration'] < len(cells):
            v = cells[mapping['duration']]
            num = re.search(r'[\d.]+', v)
            node['duration'] = float(num.group()) if num else 0
        if 'date' in mapping and mapping['date'] < len(cells):
            node['date'] = _parse_any_date(cells[mapping['date']])
        if 'owner' in mapping and mapping['owner'] < len(cells):
            node['owner'] = cells[mapping['owner']]
        if 'status' in mapping and mapping['status'] < len(cells):
            node['status'] = _status_norm(cells[mapping['status']])
        if 'note' in mapping and mapping['note'] < len(cells):
            node['note'] = cells[mapping['note']]
        if 'deps' in mapping and mapping['deps'] < len(cells):
            node['deps'] = [d.strip() for d in re.split(r'[,，;；、]', cells[mapping['deps']]) if d.strip()]
        if 'milestone' in mapping and mapping['milestone'] < len(cells):
            node['isMilestone'] = cells[mapping['milestone']].lower() in ('1', 'y', 'yes', 'true', '是', '里程碑')
        else:
            node['isMilestone'] = bool(re.search(r'milestone|里程碑|CP\d|Exit|RRR|CF$', name, re.I))
        nodes.append(node)
    header_info = {'detected': has_header, 'columns': {k: str(first[v]) for k, v in mapping.items() if v < len(first)}}
    return nodes, header_info


def _status_norm(v):
    s = str(v or '').strip().lower()
    if s in ('已完成', '完成', 'done', 'closed', 'done ✓'):
        return 'done'
    if s in ('进行中', '开始', 'in progress', 'in-progress', 'doing'):
        return 'in-progress'
    if s in ('延期', '已延期', 'delayed', 'overdue'):
        return 'delayed'
    return 'pending'


def parse_excel(file_bytes, filename, start_date=''):
    """xlsx / xlsm / csv → 节点列表"""
    ext = (filename or '').rsplit('.', 1)[-1].lower()
    rows = []
    sheet_name = ''
    if ext in ('csv', 'txt'):
        text_data = None
        for enc in ('utf-8-sig', 'utf-8', 'gb18030'):
            try:
                text_data = file_bytes.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text_data is None:
            raise ValueError('无法识别 CSV 编码，请另存为 UTF-8')
        rows = [r for r in csv.reader(io.StringIO(text_data)) if r]
    else:
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(file_bytes), data_only=True, read_only=True)
        ws = wb[wb.sheetnames[0]]
        sheet_name = ws.title
        for r in ws.iter_rows(values_only=True):
            rows.append(list(r))
        wb.close()

    # 去掉整行/整列空白
    rows = [r for r in rows if any(str(c).strip() for c in r if c is not None)]
    nodes, info = _rows_to_nodes(rows)
    nodes = [_clean_node(n, i) for i, n in enumerate(nodes)]
    nodes = _normalize_dates(nodes, start_date)
    nodes = _fill_dates(nodes, start_date)
    return nodes, info, {'sheet': sheet_name, 'rawRows': len(rows), 'fileName': filename}


# ==================== 文本解析 ====================

def _strip_date_from_name(name):
    """节点名里混着的日期去掉，避免「Bring up - 2026-11-09」「Kickoff - 10/30」这种脏名字"""
    out = re.sub(r'\d{4}[-/年.]\d{1,2}[-/月.]\d{1,2}日?', '', name)
    out = re.sub(r'\s*[-—–:：|]\s*\d{1,2}[-/.月]\d{1,2}日?', '', out)
    out = re.sub(r'\s*[-—–:：|]\s*$', '', out)
    return out.strip(' -—–')


_DATE_TOKEN_RE = re.compile(r'(\d{4}[-/年.]\d{1,2}[-/月.]\d{1,2}日?|\d{1,2}[-/.月]\d{1,2}日?)')


def _deterministic_text_nodes(text, start_date=''):
    """不依赖大模型的兜底：markdown 表格 / 分隔符行 / 纯行文本"""
    lines = [l.rstrip() for l in (text or '').splitlines()]
    lines = [l for l in lines if l.strip()]
    if not lines:
        return []

    # 1) markdown 表格
    table_rows = []
    for l in lines:
        if l.strip().startswith('|') and l.count('|') >= 2:
            cells = [c.strip() for c in l.strip().strip('|').split('|')]
            if all(re.fullmatch(r':?-{2,}:?', c) for c in cells if c):
                continue
            table_rows.append(cells)
    if len(table_rows) >= 2:
        nodes, _ = _rows_to_nodes(table_rows)
        return nodes

    # 2) 逐行：可带 "|"、制表符、"1. " 序号、日期、工期
    nodes = []
    for l in lines:
        raw = l.strip()
        if raw.startswith('#'):
            continue
        raw = re.sub(r'^[\s>*•·\-–—]+', '', raw)
        raw = re.sub(r'^\d+[.、)]\s*', '', raw)
        if len(raw) < 2:
            continue
        cells = re.split(r'\s*[|\t]\s*', raw)
        if len(cells) == 1:
            # "节点名 - 2026-11-09" / "节点名 - 10/30" 这类行
            m = re.match(r'^(.+?)\s*[-—–:：]\s*(\d{4}[-/年.]\d{1,2}[-/月.]\d{1,2}日?|\d{1,2}[-/.月]\d{1,2}日?)', raw)
            if m:
                cells = [m.group(1).strip(), m.group(2).strip()]
        name = cells[0].strip()
        # 标题行（"项目：xxx 计划"）不是节点
        if re.match(r'^\s*(项目|计划|名称|排期|Project|Plan)\s*[:：]', name, re.I):
            continue
        if len(name) < 30 and re.search(r'(项目|计划|排期|安排)\s*$', name) and len(cells) == 1:
            continue
        name = _strip_date_from_name(name)
        if not name or len(name) > 120:
            continue
        node = {'name': name}
        # 行内日期 / 周数（"节点名 2周 2026-11-09"、"Kickoff - 10/30"）
        # 保留原文，年份统一交给 _normalize_dates 兜底
        m_inline = _DATE_TOKEN_RE.search(l.strip())
        if m_inline:
            node['date'] = m_inline.group(1)
        w_inline = re.search(r'(\d+(?:\.\d+)?)\s*(?:周|weeks?|w)\b', name, re.I)
        if w_inline:
            node['duration'] = float(w_inline.group(1))
        # 其余单元格按内容认领：日期 → 工期 → 负责人
        leftovers = []
        for c in cells[1:]:
            c = (c or '').strip()
            if not c:
                continue
            cd = _parse_any_date(c)
            if cd:
                if not node.get('date'):
                    node['date'] = c
                continue
            m_dur = re.match(r'^(\d+(?:\.\d+)?)\s*(?:周|周数|weeks?|w)$', c, re.I)
            if m_dur and 'duration' not in node:
                node['duration'] = float(m_dur.group(1))
                continue
            if re.fullmatch(r'\d+(?:\.\d+)?', c) and 'duration' not in node:
                node['duration'] = float(c)
                continue
            leftovers.append(c)
        if leftovers:
            node['owner'] = leftovers[0][:60]
        node['isMilestone'] = bool(re.search(r'milestone|里程碑|CP\d|Exit|RRR|CF$', name, re.I))
        nodes.append(node)
    return nodes


def _llm_text_nodes(text, start_date=''):
    """让模型把自由文本抽成结构化节点；失败返回 None 由调用方回退"""
    from services.ai.knowledge_base import get_llm_response
    today = datetime.now().date()
    try:
        base_year = int(str(start_date)[:4]) if start_date else today.year
    except ValueError:
        base_year = today.year
    weekday_cn = '一二三四五六日'[today.weekday()]
    prompt = f"""把下面这段项目计划文本抽成结构化节点，只输出 JSON，不要任何解释。

{{
  "projectName": "计划名称（没有就留空）",
  "groups": [
    {{"name": "分类/分组名（原文没有分组就留空）", "items": [
      {{"name": "里程碑或节点名", "plan": "YYYY-MM-DD(可空)", "cwv": "YYYY-MM-DD(可空)"}}
    ]}}
  ]
}}

今天是 {today.isoformat()}，星期{weekday_cn}，本次计划的基准年份是 {base_year} 年。

结构规则（务必遵守）：
0. 如果原文带分组（例如 Device HW / Device SW / Companion APP / IOS APP 这类分类行，或「分类：xxx」），必须按分组输出，
   禁止把所有行拍平成一串；原文没有分组时才用一个空名分组。每个节点保留它所属的分组名。
   若原文同一节点既有 Plan 又有 CWV 两个日期，分别填 plan 与 cwv（对应同一个节点的两行日期）；只有一个日期就填 plan。

日期规则（务必遵守）：
1. 原文日期没有写年份时，不要自己编年份，一律补 {base_year} 年；如果补出来的月日比今天早 45 天以上，说明是跨年计划，补 {base_year + 1} 年。
2. 原文写成 10/30、10.30、10月30日 这类，也按第 1 条补年份，输出统一为 YYYY-MM-DD。
3. 原文完全没写日期就留空，交给后续按工期顺推；绝对不要用 2021、2022 这种与今天无关的年份，也不要重复用同一个日期凑数。
4. 按原文顺序；不要编造原文没有的节点；里程碑只判断 CP/Exit/CF/RRR 这类评审节点。

文本：
{text[:4000]}"""
    result = get_llm_response(prompt, system=f'你是项目计划结构化助手，只输出 JSON。当前日期是 {today.isoformat()}。', temperature=0.1)
    if not result or '未配置' in result or '失败' in result[:20]:
        return None
    m = re.search(r'\{[\s\S]*\}', result)
    if not m:
        return None
    try:
        obj = json.loads(m.group())
    except json.JSONDecodeError:
        return None
    nodes = obj.get('nodes') or []
    if not isinstance(nodes, list) or not nodes:
        groups = obj.get('groups') if isinstance(obj.get('groups'), list) else None
        if groups:
            board_nodes = _groups_to_nodes(groups, start_date)
            if board_nodes:
                return obj.get('projectName') or '', board_nodes
        return None
    nodes = [_clean_node(n, i) for i, n in enumerate(nodes)]
    nodes = _normalize_dates(nodes, start_date)
    board = any(n.get('planDate') or n.get('cwvDate') for n in nodes)
    if not board:
        nodes = _fill_dates(nodes, start_date)
    return obj.get('projectName') or '', nodes


def parse_text(text, start_date='', use_llm=True):
    nodes = None
    name = ''
    if use_llm:
        try:
            res = _llm_text_nodes(text, start_date)
            if res:
                name, nodes = res
        except Exception as e:
            logger.warning(f'文本解析走模型失败，回退规则解析: {e}')
    if not nodes:
        body, title = _split_title_line(text)
        nodes = _deterministic_text_nodes(body, start_date)
        nodes = [_clean_node(n, i) for i, n in enumerate(nodes)]
        nodes = _normalize_dates(nodes, start_date)
        nodes = _fill_dates(nodes, start_date)
        name = name or title
    return name, nodes


def _split_title_line(text):
    """首行若只是标题（无日期、无工期、无分隔符），当作计划名而不是节点"""
    lines = [l for l in str(text or '').splitlines() if l.strip()]
    if not lines:
        return text, ''
    first = lines[0].strip()
    looks_title = (
        len(first) <= 40
        and not re.search(r'\d{1,4}[-/.月]\d{1,2}', first)
        and not re.search(r'\d+(?:\.\d+)?\s*(?:周|weeks?|w)\b', first, re.I)
        and not re.search(r'[|\t]', first)
        and not re.search(r'\s[-—–:：]\s', first)
    )
    if looks_title and len(lines) > 1:
        return '\n'.join(lines[1:]), first
    return text, ''


# ==================== 截图：矩阵板识别 ====================

_GATE_RE = re.compile(
    r'^(?:tr|evb|evt|dvt\d?|dvt\s*start|pvt|ok2p|ok2r|ok2s|cp\d|fc\d?|fc2|sr\d|cf|rrr|'
    r'launch|mp\d?|df|mr\d|lc|lc2|ui-cp\d?|jl-cp\d?|jl-lock|bring\s*up|bring\s*up\s*finish|'
    r'ca\s*ready|test|of\s*start|of\s*start\s*row|df\s*start|df\s*start\s*row)',
    re.I)


def _looks_gate(name):
    return bool(_GATE_RE.match(str(name or '').strip()))


def _plan_board_prompt(today, base_year):
    return f"""你收到一张硬件研发项目节点表截图。它是「分类 × 里程碑」矩阵板：
- 最左一列是分类（例如 Device HW / Device SW / Companion APP / Moto Fit / IOS APP / Strap Wearing Guide / MR0），一个分类常常向下合并跨好几行；
- 分类右侧最上面一行是这个分类下的里程碑名（例如 TR / EVB / EVT / DVT1 / DVT2 / PVT / OK2P / CP1 / SR4/FC / Launch…）；
- 里程碑名下面通常有「Plan」一行日期和「CWV」一行日期（CWV 常是蓝色字），与上面的里程碑名上下对齐；也有的分类只有 Plan 或只有 CWV。

请严格按原表结构输出 JSON（用紧凑数组，不要多加字段名，省 token），不要输出任何解释或多余文字：
{{"projectName": "", "groups": [{{"name": "分类名", "items": [["里程碑名", "M/D 或 YYYY-MM-DD 或空", "M/D 或 YYYY-MM-DD 或空"]]}}]}}
每个 items 元素固定三个值：里程碑名、Plan 日期、CWV 日期。

规则：
1. 必须保留分类：每个里程碑归到它所在的分类，禁止把所有里程碑拍平成一个不含分类的长列表。
2. 同一列的 Plan 日期与 CWV 日期分别填 plan 和 cwv；只有一个日期就填 plan，cwv 留空；两行都没有就都留空，不要猜。
   每个里程碑格子里通常上下两行日期都要读（CWV 常是蓝色小字），不要只读 Plan 就跳过 CWV。
2b. 一个里程碑只属于它正上方那一行的分类，不要因为列对不齐就把下一分类的里程碑挂到上一个分类下。里程碑名和日期都要取同一列。
2c. 有的里程碑表头横跨两列（例如 Device HW 的 EVT / DVT1 / DVT2 / PVT / OK2P / OK2R / OK2S），这两列都填了日期：同一个里程碑只输出一条，取这两列里更早的那个日期。
2c-1. Plan 与 CWV 必须成对取自同一列（上下相邻两格）：不要用左边一列的 Plan 配右边一列的 CWV。这一列只有上格有日期、下格空着时，就把这个日期填在 plan、cwv 留空，不要从旁边一列借日期凑对；也不要因为下格空着就把整条丢掉。
2d. 表头里换行的小字（例如 DF START 下面的 drc）是说明文字，不是里程碑名，也不要拆成第二条。
3. 日期照原样抄：图上写 2/12 就写 "2/12"，图上写了年份才写完整年份。不要自己补年份，不要写 2021、2022 这类与今天无关的年份，也不要把同一个日期复制给多个里程碑凑数。今天参考：{today}，本次计划基准年：{base_year}。
4. 里程碑名照抄原文，不翻译、不改写、不缩写；空单元格不输出条目；不要新增图上不存在的分类或里程碑。
   最左侧的 Plan / CWV（以及「计划」「CWV 日期」这类行名）是行标签，绝对不能当成里程碑名输出。
5. 顺序按原表：分类从左列从上到下，里程碑在分类内从左到右。
6. 数量自检：输出的 items 总数应与图中日期单元格数量相当，不要只挑几个。
7. 响应里只放这一个 JSON，前面不要写推理过程、不要写「先看第一行」这类思考文字，也不要重复输出多份 JSON。"""


def _month_day(raw):
    """取出 (年, 月, 日)，原文没写年时年为 None"""
    s = str(raw or '').strip()
    if not s:
        return None
    m = re.search(r'(\d{4})[-/年.](\d{1,2})[-/月.](\d{1,2})', s)
    if m:
        return int(m.group(1)), int(m.group(2)), int(m.group(3))
    m = re.search(r'(\d{1,2})[-/.月](\d{1,2})日?', s)
    if m:
        return None, int(m.group(1)), int(m.group(2))
    return None


def _groups_to_nodes(groups, start_date=''):
    """把「分类 → 里程碑(plan/cwv)」结构转成节点数组。

    矩阵板上的年份由服务端按「同一分类内从左到右的时间线」推断：
    原文写了年份就用原文；没写年份就从基准年顺数，遇到月份比上一个小 6 个月以上
    才算跨年 —— 这样 2/12…12/10 这种同年计划不会被推成 2027。
    """
    nodes = []
    if not isinstance(groups, list):
        return nodes
    today = datetime.now().date()
    try:
        anchor = int(str(start_date)[:4]) if start_date else today.year
    except ValueError:
        anchor = today.year

    for g in groups:
        if not isinstance(g, dict):
            continue
        gname = str(g.get('name') or '').strip()
        items = g.get('items') if isinstance(g.get('items'), list) else []
        year = anchor
        prev_mo = None

        def resolve(raw):
            nonlocal year, prev_mo
            md = _month_day(raw)
            if not md:
                return ''
            y, mo, dd = md
            if not (1 <= mo <= 12 and 1 <= dd <= 31):
                return ''
            if y is None:
                if prev_mo is not None and mo < prev_mo - 6:
                    year += 1
                prev_mo = mo
                y = year
            else:
                prev_mo = mo
                year = y
            try:
                return date(y, mo, dd).strftime('%Y-%m-%d')
            except ValueError:
                return ''

        for it in items:
            if isinstance(it, str):
                it = {'name': it}
            elif isinstance(it, (list, tuple)):
                # 紧凑格式：["里程碑", "plan", "cwv"]
                vals = list(it) + ['', '']
                it = {'name': vals[0], 'plan': vals[1], 'cwv': vals[2]}
            if not isinstance(it, dict):
                continue
            name = _fix_ocr_name(str(it.get('name') or it.get('milestone') or '').strip())
            if not name:
                continue
            plan = resolve(it.get('plan') or it.get('planDate') or it.get('date') or '')
            cwv = resolve(it.get('cwv') or it.get('cwvDate') or '')
            nodes.append({
                'name': name[:120],
                'category': gname[:60],
                'planDate': plan,
                'cwvDate': cwv,
                'date': plan or cwv,
                'duration': 0,
                'isMilestone': _looks_gate(name),
                'owner': '',
                'note': '',
                'status': 'pending',
            })
    nodes = [_clean_node(n, i) for i, n in enumerate(nodes)]
    nodes = _normalize_dates(nodes, start_date)
    return nodes


def _board_preview(nodes):
    """把分组结果排成给人看的预览文本（前端贴在识别结果里）"""
    lines, last = [], None
    for n in nodes:
        cat = n.get('category') or '未分类'
        if cat != last:
            lines.append(f'【{cat}】')
            last = cat
        bits = [n.get('name', '')]
        if n.get('planDate'):
            bits.append(f'计划 {n["planDate"]}')
        if n.get('cwvDate'):
            bits.append(f'CWV {n["cwvDate"]}')
        lines.append(' · '.join(bits))
    return '\n'.join(lines)


def _crop_content(image_bytes):
    """把截图裁到真正有内容的区域：Excel 截图右侧常带一大片空网格，
    不裁掉的话模型会把大半个画面当成空白，读出来的列会错位、还会瞎编。"""
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(image_bytes)).convert('RGB')
    except Exception:
        return image_bytes
    w, h = im.size
    gray = im.convert('L')
    px = gray.load()
    step = 2
    min_x, max_x, min_y, max_y = w, -1, h, -1
    for y in range(0, h, step):
        for x in range(0, w, step):
            if px[x, y] < 150:
                if x < min_x:
                    min_x = x
                if x > max_x:
                    max_x = x
                if y < min_y:
                    min_y = y
                if y > max_y:
                    max_y = y
    if max_x < 0:
        return image_bytes
    pad = 14
    box = (max(0, min_x - pad), max(0, min_y - pad), min(w, max_x + pad), min(h, max_y + pad))
    if box[2] - box[0] < 40 or box[3] - box[1] < 40:
        return image_bytes
    crop = im.crop(box)
    buf = io.BytesIO()
    crop.save(buf, format='PNG')
    return buf.getvalue()


def _item_dict(it):
    """统一成 {'name','plan','cwv'}；兼容对象和紧凑数组两种模型输出"""
    if isinstance(it, str):
        return {'name': it, 'plan': '', 'cwv': ''}
    if isinstance(it, (list, tuple)):
        vals = list(it) + ['', '']
        return {'name': vals[0], 'plan': vals[1], 'cwv': vals[2]}
    if isinstance(it, dict):
        return {
            'name': it.get('name') or it.get('milestone') or '',
            'plan': it.get('plan') or it.get('planDate') or it.get('date') or '',
            'cwv': it.get('cwv') or it.get('cwvDate') or '',
        }
    return None


def _item_key(name):
    return re.sub(r'[^a-z0-9\u4e00-\u9fa5]', '', str(name or '').lower())


def _fix_ocr_name(name):
    """纠正常见的形近字误读（0/O、l/1、row/rov、UI-/JL- 这类），不改语义"""
    s = str(name or '').strip()
    s = re.sub(r'\bMRO\b', 'MR0', s, flags=re.I)
    s = re.sub(r'\bJI-', 'JL-', s)
    s = re.sub(r'^UI-lock', 'JL-lock', s, flags=re.I)
    s = re.sub(r'^UI-FC', 'JL-CP', s, flags=re.I)
    s = re.sub(r'^O[FV]\s*START', 'DF START', s, flags=re.I)
    s = re.sub(r'\brov$', 'row', s, flags=re.I)
    # 表头小字（drc / 注释）被模型拼进里程碑名时剥掉，它不是节点名的一部分
    s = re.sub(r'[\s·\-–—]*(?:drc|\(drc\)|（drc）)$', '', s, flags=re.I)
    s = re.sub(r'\s{2,}', ' ', s)
    return s.strip()


def _merge_groups(acc, groups):
    """把多段截图的结果并进同一个分类结构：同名分类合并，同名里程碑去重（保留信息更全的一份）"""
    for g in groups or []:
        if not isinstance(g, dict):
            continue
        gname = str(g.get('name') or '').strip()
        target = next((x for x in acc if x['name'] == gname), None)
        if target is None:
            target = {'name': gname, 'items': []}
            acc.append(target)
        for raw in g.get('items') or []:
            item = _item_dict(raw)
            if not item or not str(item['name'] or '').strip():
                continue
            item['name'] = _fix_ocr_name(item['name'])
            if re.fullmatch(r'(?:plan|cwv|计划|cwv\s*日期|里程碑)', item['name'], re.I):
                continue
            key = _item_key(item['name'])
            existing = next((x for x in target['items'] if _item_key(x['name']) == key), None)
            if existing is None:
                target['items'].append(item)
            else:
                if not existing.get('plan') and item.get('plan'):
                    existing['plan'] = item['plan']
                if not existing.get('cwv') and item.get('cwv'):
                    existing['cwv'] = item['cwv']
    return acc


def extract_plan_board(image_bytes, image_format='png', start_date=''):
    """截图 → 视觉模型 → 分组节点。失败抛 ValueError，调用方回退到 OCR+文本路径。

    宽表（2200px 以上）按横向切成 3 段分别识别再合并：整张图直接喂模型时
    里程碑列会被压缩到几像素，分类和里程碑会串行、CWV 整行丢失。
    """
    import base64
    import requests
    from services.ai.knowledge_base import get_ai_config
    from ai_utils import (resolve_vision_models, is_model_missing, is_quota_limited,
                          resolve_temperature_override)

    config = get_ai_config()
    if not config or not config.get('api_key'):
        raise ValueError('AI 服务未配置，无法结构识别截图')
    today = datetime.now().date()
    try:
        base_year = int(str(start_date)[:4]) if start_date else today.year
    except ValueError:
        base_year = today.year

    fmt = (image_format or 'png').lower().replace('jpg', 'jpeg')

    def _tiles():
        try:
            from PIL import Image
            im = Image.open(io.BytesIO(_crop_content(image_bytes))).convert('RGB')
        except Exception:
            return [(image_bytes, fmt, '')]
        w, h = im.size
        # 表格字号很小，直接按原尺寸喂模型几乎读不准 CWV 那行小字，先放大再识别
        scale = 2.0 if w < 1600 else 1.0
        if scale > 1:
            im = im.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
            w, h = im.size
        out = []
        if w <= 2600:
            buf = io.BytesIO()
            im.save(buf, format='PNG')
            return [(buf.getvalue(), 'png', '')]
        n = 2
        step = w // n
        for i in range(n):
            x0 = max(0, i * step - (30 if i else 0))
            x1 = min(w, (i + 1) * step + (30 if i < n - 1 else 0))
            tile = im.crop((x0, 0, x1, h))
            buf = io.BytesIO()
            tile.save(buf, format='PNG')
            tip = (f'这是整张宽表的第 {i + 1}/{n} 段（从左到右）。只输出在这一段里能完整看到的里程碑列，'
                   f'被切断的半个列忽略；分类行在这一段里仍然都有。')
            out.append((buf.getvalue(), 'png', tip))
        return out

    url = config['base_url'].rstrip('/') + '/chat/completions'
    headers = {'Authorization': f'Bearer {config["api_key"]}', 'Content-Type': 'application/json'}

    def _vision_chain(cfg):
        """视觉模型候选统一从能力注册表取，不在代码里写死某家厂商的模型 ID。"""
        return [(m, 2048) for m in resolve_vision_models(cfg)]

    def _ask(tile_bytes, tile_fmt, tile_tip):
        b64 = base64.b64encode(tile_bytes).decode('utf-8')
        prompt = _plan_board_prompt(today.isoformat(), base_year) + ('\n' + tile_tip if tile_tip else '')
        payload = {
            'messages': [
                {'role': 'system', 'content': '你是硬件研发项目排期表的结构化解析器，只输出 JSON，不编造数据。'},
                {'role': 'user', 'content': [
                    {'type': 'image_url', 'image_url': {'url': f'data:image/{tile_fmt};base64,{b64}'}},
                    {'type': 'text', 'text': prompt},
                ]},
            ],
            'temperature': 0.1,
            'max_tokens': 1024,
        }
        last_err = None
        for model, max_tokens in _vision_chain(config):
            payload['model'] = model
            payload['max_tokens'] = max_tokens
            for attempt in range(5):
                try:
                    resp = requests.post(url, headers=headers, json=payload, timeout=90)
                    resp.raise_for_status()
                    content = resp.json()['choices'][0]['message']['content']
                    if content:
                        return content
                except requests.exceptions.HTTPError as e:
                    last_err = e
                    status = e.response.status_code if e.response is not None else 0
                    body = e.response.text[:300] if e.response is not None else ''
                    logger.warning(f'视觉模型 {model} 失败({status}): {body}')
                    if is_model_missing(status, body):
                        break
                    allowed_temp = resolve_temperature_override(status, body, payload.get('temperature'))
                    if allowed_temp is not None and attempt < 4:
                        payload['temperature'] = allowed_temp
                        continue
                    if (is_quota_limited(status, body) or '1113' in body
                            or '余额不足' in body or status >= 500) and attempt < 4:
                        time.sleep(8 + 8 * attempt)
                        continue
                    raise ValueError(f'视觉模型调用失败：{body or status}')
                except (KeyError, IndexError, ValueError) as e:
                    last_err = e
                    time.sleep(2)
                    continue
        raise ValueError(f'视觉模型没有返回内容：{last_err}')

    def _parse_objs(content):
        """思维链模型会把推理过程写进正文，可能一次吐出好几个 JSON 片段：全部解出来交给合并逻辑去重"""
        raw = re.sub(r'```(?:json)?', '', content).strip()
        dec = json.JSONDecoder()
        objs, i = [], 0
        while True:
            i = raw.find('{', i)
            if i < 0:
                break
            try:
                cand, end = dec.raw_decode(raw[i:])
            except json.JSONDecodeError:
                i += 1
                continue
            if isinstance(cand, dict) and (cand.get('groups') or cand.get('nodes')):
                objs.append(cand)
            i += max(end, 1)
        if objs:
            return objs
        # 被 max_tokens 截断：从最后一个 { 起按括号栈补齐再解
        start = raw.rfind('{')
        if start < 0:
            raise ValueError('模型没有按 JSON 返回')
        s = raw[start:]
        stack, in_str, esc = [], False, False
        for ch in s:
            if in_str:
                if esc:
                    esc = False
                elif ch == '\\':
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch in '{[':
                stack.append('}' if ch == '{' else ']')
            elif ch in '}]':
                if stack:
                    stack.pop()
        repaired = s.rstrip()
        if in_str:
            repaired += '"'
        repaired = re.sub(r'[,:]\s*$', '', repaired)
        repaired += ''.join(reversed(stack))
        try:
            obj = json.loads(repaired)
            logger.warning('截图 JSON 被截断，已按括号补齐解析')
            return [obj]
        except json.JSONDecodeError as e:
            raise ValueError(f'返回的 JSON 解析失败：{e}')

    def _read_once():
        merged = []
        project_name = ''
        errors = []
        for tile_bytes, tile_fmt, tile_tip in _tiles():
            try:
                objs = _parse_objs(_ask(tile_bytes, tile_fmt, tile_tip))
            except ValueError as e:
                errors.append(str(e))
                continue
            for obj in objs:
                if not isinstance(obj, dict):
                    continue
                project_name = project_name or (obj.get('projectName') or '')
                groups = obj.get('groups') if isinstance(obj.get('groups'), list) else None
                if not groups and obj.get('nodes'):
                    # 模型偶尔退回扁平结构：按 category 字段重新分组
                    flat = []
                    for n in obj['nodes']:
                        if not isinstance(n, dict):
                            continue
                        cat = str(n.get('category') or '').strip()
                        item = _item_dict(n)
                        target = next((x for x in flat if x['name'] == cat), None)
                        if target is None:
                            flat.append({'name': cat, 'items': [item]})
                        else:
                            target['items'].append(item)
                    groups = flat
                if groups:
                    _merge_groups(merged, groups)
        return project_name, merged, errors

    project_name, merged, errors = '', [], []
    nodes = []
    best = (0, None, '', [])

    def _score_board(cand):
        """挑「读得最完整又最不像瞎编」的一次：重复节点、多出来的分类、编出来的下一年都要扣分。"""
        cats = {}
        for n in cand:
            cats[n.get('category') or ''] = cats.get(n.get('category') or '', 0) + 1
        uniq = len({(n.get('category') or '', n.get('name') or '') for n in cand})
        dupes = len(cand) - uniq
        cwv = sum(1 for n in cand if n.get('cwvDate'))
        sizes = sorted(cats.values()) or [1]
        median = sizes[len(sizes) // 2] or 1
        over = max(sizes) / median
        spill = 0
        for n in cand:
            d = str(n.get('date') or '')
            if d[:4].isdigit() and int(d[:4]) > base_year:
                spill += 1
        # 排期表在一个分类里是从左往右推进的：日期倒退、或连续多行凑成同一个日期，都说明读串了列
        disorder, repeated = 0, 0
        for cat in cats:
            seq = [n.get('planDate') or n.get('cwvDate') or '' for n in cand
                   if (n.get('category') or '') == cat]
            seq = [s for s in seq if s]
            for a, b in zip(seq, seq[1:]):
                if b < a:
                    disorder += 1
            run = 1
            for a, b in zip(seq, seq[1:]):
                run = run + 1 if a == b else 1
                if run == 3:
                    repeated += 1
        return (uniq + cwv * 0.5 + (10 if cwv else 0)
                - dupes * 4 - max(0, spill - 3) * 3 - max(0, over - 1.6) * 6
                - disorder * 2 - repeated * 2)

    for attempt in range(3):
        project_name, merged, errors = _read_once()
        nodes = _groups_to_nodes(merged, start_date)
        if not nodes:
            continue
        score = _score_board(nodes)
        if score > best[0]:
            best = (score, nodes, project_name, merged)
        # 思维链模型偶尔只吐前几个分类、偶尔把同一块读两遍：够完整且没有重复就收工
        uniq = len({(n.get('category') or '', n.get('name') or '') for n in nodes})
        if uniq >= 40 and len(nodes) - uniq == 0 and any(n.get('cwvDate') for n in nodes):
            break
        logger.warning('截图识别不完整（%s 个节点，%s 个唯一），第 %s 次重读',
                       len(nodes), uniq, attempt + 2)
    if best[1]:
        nodes, project_name = best[1], best[2]
    if not nodes:
        raise ValueError(errors[0] if errors else '没有从截图里读出节点')
    return (project_name or '').strip(), nodes


# ==================== 接口 ====================

def create_plans_blueprint():
    bp = Blueprint('plans', __name__)

    def _user():
        return auth.get_current_user()

    @bp.route('/api/plans', methods=['GET'])
    def api_list_plans():
        user = _user()
        if not user:
            return jsonify({'status': 'error', 'error': '请先登录'}), 401
        try:
            return jsonify({'status': 'success', 'plans': list_plans(user['id'])})
        except Exception as e:
            logger.error(f'计划列表失败: {e}')
            return jsonify({'status': 'error', 'error': str(e)}), 500

    @bp.route('/api/plans', methods=['POST'])
    def api_create_plan():
        user = _user()
        if not user:
            return jsonify({'status': 'error', 'error': '请先登录'}), 401
        data = request.get_json(silent=True) or {}
        try:
            plan = save_plan(user['id'], data)
            return jsonify({'status': 'success', 'plan': plan})
        except Exception as e:
            logger.error(f'计划创建失败: {e}')
            return jsonify({'status': 'error', 'error': str(e)}), 500

    @bp.route('/api/plans/<plan_id>', methods=['PUT'])
    def api_update_plan(plan_id):
        user = _user()
        if not user:
            return jsonify({'status': 'error', 'error': '请先登录'}), 401
        if not get_plan(user['id'], plan_id):
            return jsonify({'status': 'error', 'error': '计划不存在'}), 404
        data = request.get_json(silent=True) or {}
        try:
            plan = save_plan(user['id'], data, plan_id=plan_id)
            return jsonify({'status': 'success', 'plan': plan})
        except Exception as e:
            logger.error(f'计划更新失败: {e}')
            return jsonify({'status': 'error', 'error': str(e)}), 500

    @bp.route('/api/plans/<plan_id>', methods=['GET'])
    def api_get_plan(plan_id):
        user = _user()
        if not user:
            return jsonify({'status': 'error', 'error': '请先登录'}), 401
        plan = get_plan(user['id'], plan_id)
        if not plan:
            return jsonify({'status': 'error', 'error': '计划不存在'}), 404
        return jsonify({'status': 'success', 'plan': plan})

    @bp.route('/api/plans/<plan_id>', methods=['DELETE'])
    def api_delete_plan(plan_id):
        user = _user()
        if not user:
            return jsonify({'status': 'error', 'error': '请先登录'}), 401
        deleted = delete_plan(user['id'], plan_id)
        if not deleted:
            return jsonify({'status': 'error', 'error': '计划不存在'}), 404
        return jsonify({'status': 'success'})

    @bp.route('/api/plans/parse-image', methods=['POST'])
    def api_parse_plan_image():
        """截图 → 视觉模型直接出「分类 + 里程碑(Plan/CWV)」结构，不再走 OCR 拍平"""
        user = _user()
        if not user:
            return jsonify({'status': 'error', 'error': '请先登录'}), 401
        f = request.files.get('file')
        if not f or not f.filename:
            return jsonify({'status': 'error', 'error': '请上传计划截图'}), 400
        raw = f.read()
        if not raw:
            return jsonify({'status': 'error', 'error': '图片是空的'}), 400
        if len(raw) > 10 * 1024 * 1024:
            return jsonify({'status': 'error', 'error': '图片不能超过 10MB'}), 400
        ext = (f.filename.rsplit('.', 1)[-1] if '.' in f.filename else 'png').lower()
        # 超大截图先压缩：视觉模型耗时随像素增长，原图直传是 parse-image 慢的主因之一
        try:
            import io
            from PIL import Image
            im = Image.open(io.BytesIO(raw))
            if len(raw) > 2_000_000 or max(im.size) > 2400:
                im = im.convert('RGB')
                im.thumbnail((2000, 2000))
                buf = io.BytesIO()
                im.save(buf, format='JPEG', quality=88, optimize=True)
                raw = buf.getvalue()
                ext = 'jpg'
        except Exception as e:
            logger.debug('计划截图压缩失败，按原图送模型: %s', e)
        start_date = _parse_any_date(request.form.get('startDate') or '')
        _t0 = time.time()
        try:
            name, nodes = extract_plan_board(raw, ext, start_date)
            logger.info('parse-image 耗时 %.2fs | %s', time.time() - _t0, f.filename)
        except ValueError as e:
            return jsonify({'status': 'error', 'error': str(e), 'fallback': 'ocr'}), 422
        except Exception as e:
            logger.error(f'截图结构化失败: {e}')
            return jsonify({'status': 'error', 'error': f'截图结构化失败：{e}', 'fallback': 'ocr'}), 500
        groups = []
        for n in nodes:
            cat = n.get('category') or '未分类'
            if not groups or groups[-1]['name'] != cat:
                groups.append({'name': cat, 'count': 0})
            groups[-1]['count'] += 1
        return jsonify({
            'status': 'success',
            'draft': {
                'projectName': name or f'截图导入 {datetime.now().strftime("%m-%d")}',
                'projectType': request.form.get('projectType') or '',
                'startDate': start_date,
                'source': 'image',
                'groups': groups,
                'nodes': nodes,
            },
            'text': _board_preview(nodes),
        })

    @bp.route('/api/plans/parse', methods=['POST'])
    def api_parse_plan():
        """文本（截图 OCR 结果也走这里）→ 结构化草稿"""
        user = _user()
        if not user:
            return jsonify({'status': 'error', 'error': '请先登录'}), 401
        data = request.get_json(silent=True) or {}
        text_in = (data.get('text') or '').strip()
        if not text_in:
            return jsonify({'status': 'error', 'error': '请提供计划文本'}), 400
        start_date = _parse_any_date(data.get('startDate') or '')
        try:
            name, nodes = parse_text(text_in, start_date, use_llm=data.get('useLlm', True))
        except Exception as e:
            logger.error(f'文本解析失败: {e}')
            return jsonify({'status': 'error', 'error': f'解析失败：{e}'}), 500
        if not nodes:
            return jsonify({'status': 'error', 'error': '没有从文本里识别出节点，可以补上「节点名 | 工期 | 日期」再试'}), 400
        return jsonify({
            'status': 'success',
            'draft': {
                'projectName': name or '',
                'projectType': data.get('projectType') or '',
                'startDate': start_date,
                'source': data.get('source') or 'text',
                'nodes': nodes,
            }
        })

    @bp.route('/api/plans/import', methods=['POST'])
    def api_import_sheet():
        """xlsx / csv 上传 → 结构化草稿"""
        user = _user()
        if not user:
            return jsonify({'status': 'error', 'error': '请先登录'}), 401
        f = request.files.get('file')
        if not f or not f.filename:
            return jsonify({'status': 'error', 'error': '请上传表格文件'}), 400
        raw = f.read()
        if len(raw) > 20 * 1024 * 1024:
            return jsonify({'status': 'error', 'error': '文件不能超过 20MB'}), 400
        start_date = _parse_any_date(request.form.get('startDate') or '')
        try:
            nodes, info, meta = parse_excel(raw, f.filename, start_date)
        except ValueError as e:
            return jsonify({'status': 'error', 'error': str(e)}), 400
        except Exception as e:
            logger.error(f'表格解析失败: {e}')
            return jsonify({'status': 'error', 'error': f'表格解析失败：{e}'}), 500
        if not nodes:
            return jsonify({'status': 'error', 'error': '表格里没找到节点行，请确认第一行是表头且含「节点名称」列'}), 400
        base = f.filename.rsplit('.', 1)[0]
        return jsonify({
            'status': 'success',
            'draft': {
                'projectName': base,
                'projectType': request.form.get('projectType') or '',
                'startDate': start_date,
                'source': 'sheet',
                'nodes': nodes,
            },
            'sheet': info,
            'meta': meta,
        })

    @bp.route('/api/plans/<plan_id>/history', methods=['GET'])
    def api_plan_history(plan_id):
        user = _user()
        if not user:
            return jsonify({'status': 'error', 'error': '请先登录'}), 401
        if not get_plan(user['id'], plan_id):
            return jsonify({'status': 'error', 'error': '计划不存在'}), 404
        from services import plan_diff
        hist = plan_diff.list_history(plan_id, user['id'], limit=30)
        return jsonify({'status': 'success', 'history': [
            {'id': h['id'], 'saved_at': h['saved_at'], 'saved_at_str': h['saved_at_str'],
             'node_count': h['node_count']} for h in hist]})

    @bp.route('/api/plans/<plan_id>/diff', methods=['GET'])
    def api_plan_diff(plan_id):
        """v13.8.0 计划变更 Diff：最新一版 vs 上一版。"""
        user = _user()
        if not user:
            return jsonify({'status': 'error', 'error': '请先登录'}), 401
        plan = get_plan(user['id'], plan_id)
        if not plan:
            return jsonify({'status': 'error', 'error': '计划不存在'}), 404
        from services import plan_diff
        d = plan_diff.latest_diff(plan_id, user['id'], plan_name=plan.get('projectName') or '')
        return jsonify({'status': 'success', 'diff': d})

    @bp.route('/api/plans/<plan_id>/change-notice', methods=['GET'])
    def api_plan_change_notice(plan_id):
        """v13.9.0 计划变更通知草稿：最新一版 vs 上一版 → 可直接发送的邮件主题与正文。"""
        user = _user()
        if not user:
            return jsonify({'status': 'error', 'error': '请先登录'}), 401
        plan = get_plan(user['id'], plan_id)
        if not plan:
            return jsonify({'status': 'error', 'error': '计划不存在'}), 404
        from services import plan_diff
        notice = plan_diff.build_change_notice(
            plan_id, user['id'], plan_name=plan.get('projectName') or plan.get('name') or '',
            recipient=(request.args.get('recipient') or '').strip())
        return jsonify({'status': 'success', **notice})

    @bp.route('/api/plan-changes', methods=['GET'])
    def api_plan_changes():
        """最近 N 天计划库变更汇总（早报 / 页面共用）。"""
        user = _user()
        uid = user['id'] if user else 1
        try:
            days = int(request.args.get('days') or 7)
        except ValueError:
            days = 7
        scope = (request.args.get('scope') or '').strip()
        from services import plan_diff
        changes = plan_diff.recent_changes(uid, days=days, scope=scope)
        return jsonify({'status': 'success', 'days': days, 'count': len(changes),
                        'changes': changes,
                        'markdown': plan_diff.format_changes_markdown(changes)})

    return bp
