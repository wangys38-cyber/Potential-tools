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

    # 只补空日期、不覆盖已有；给了开始日期才顺推
    if start_date or any(n.get('date') for n in nodes):
        nodes = _fill_dates(nodes, start_date)

    now = _now()
    with engine.begin() as conn:
        existed = conn.execute(
            text("SELECT created_at FROM plans WHERE id = :pid AND user_id = :uid"),
            {'pid': pid, 'uid': user_id}
        ).fetchone()
        created = existed._mapping['created_at'] if existed else now
        if existed:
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
    return get_plan(user_id, pid)


def delete_plan(user_id, plan_id):
    with engine.begin() as conn:
        res = conn.execute(text("DELETE FROM plans WHERE id = :pid AND user_id = :uid"),
                           {'pid': plan_id, 'uid': user_id})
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
        'duration': duration,
        'date': str(node.get('date') or '')[:10],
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

    for n in nodes:
        raw = str(n.get('date') or '').strip()
        if not raw:
            n['date'] = ''
            continue
        parsed = _parse_any_date(raw, default_year=base)
        if not parsed:
            n['date'] = ''
            continue
        m = _EXPLICIT_YEAR_RE.search(raw)
        explicit_year = int(m.group(1)) if m else None
        y, mo, dd = (int(x) for x in parsed.split('-'))
        try:
            candidate = date(base, mo, dd)
        except ValueError:
            n['date'] = ''
            continue

        if explicit_year is not None and base <= explicit_year <= base + 1:
            n['date'] = candidate.replace(year=explicit_year).strftime('%Y-%m-%d')
            continue

        if candidate < today - timedelta(days=45):
            candidate = date(base + 1, mo, dd)
        n['date'] = candidate.strftime('%Y-%m-%d')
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
  "nodes": [
    {{"name": "节点名", "duration": 工期周数(数字, 可空), "date": "YYYY-MM-DD(可空)",
      "isMilestone": true/false, "owner": "负责人(可空)", "note": "该节点的说明(可空)"}}
  ]
}}

今天是 {today.isoformat()}，星期{weekday_cn}，本次计划的基准年份是 {base_year} 年。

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
        return None
    nodes = [_clean_node(n, i) for i, n in enumerate(nodes)]
    nodes = _normalize_dates(nodes, start_date)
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

    return bp
