# -*- coding: utf-8 -*-
"""智能知识库 → 统一数据源。

数据源是知识库唯一的信息入口，目前支持四类：
- dir  本地/OneDrive 目录（复用 kb_workspace 的扫描与版本归并）
- url  网页链接（每天定时抓取，正文变化才重建索引）
- cr   项目 CR 快照（每次同步覆盖该项目最新一份）
- note 手动输入的信息（标题 + 正文）

所有入库内容都带 source_id / source_type 元数据，便于按源统计、删除。
"""
import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import time
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

DAILY_HOUR = int(os.environ.get('KB_SOURCE_PULL_HOUR', '7') or 7)
DIR_TYPE = 'dir'
URL_TYPE = 'url'
CR_TYPE = 'cr'
NOTE_TYPE = 'note'
LEGACY_TYPE = 'legacy'

_LOCK = threading.Lock()
_THREAD = None
_STOP = threading.Event()


# ---------------------------------------------------------------- 存储

def _data_dir():
    base = os.path.abspath(os.environ.get('DB_DIR', r'D:\app\data'))
    path = os.path.join(base, 'knowledge_base')
    os.makedirs(path, exist_ok=True)
    return path


def _db_file():
    return os.path.join(_data_dir(), 'sources.db')


def _cr_dir():
    path = os.path.join(_data_dir(), 'cr_snapshots')
    os.makedirs(path, exist_ok=True)
    return path


def docs_dir():
    """所有来源文档的本地归档根目录（默认 D 盘）。"""
    base = (os.environ.get('KB_DOCS_DIR') or '').strip()
    if not base:
        base = os.path.join(_data_dir(), 'documents')
    os.makedirs(base, exist_ok=True)
    return os.path.abspath(base)


def source_docs_dir(source_id):
    path = os.path.join(docs_dir(), 'source_%s' % source_id)
    os.makedirs(path, exist_ok=True)
    return path


def is_archived(path):
    try:
        root = os.path.normcase(docs_dir())
        return os.path.normcase(os.path.abspath(path or '')).startswith(root)
    except Exception:
        return False


def archive_copy(source_id, src_path, rel_path=''):
    """把目录源里的原文件复制一份到 D 盘归档；路径已归档则原样返回。"""
    if not source_id or not src_path or not os.path.isfile(src_path):
        return src_path
    if is_archived(src_path):
        return src_path
    rel = (rel_path or os.path.basename(src_path)).replace('/', os.sep)
    rel = os.path.normpath(rel).lstrip('\\/')
    if rel.startswith('..'):
        rel = os.path.basename(src_path)
    dest = os.path.join(source_docs_dir(source_id), rel)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    # 归档已是最新（大小 + 修改时间一致）就不再重复从 OneDrive 拷一遍：
    # 每次导入都会给已索引文件兜一遍归档，白拷上百个文件会让导入开头卡很久
    try:
        st_src, st_dst = os.stat(src_path), os.stat(dest)
        if st_src.st_size == st_dst.st_size and int(st_src.st_mtime) == int(st_dst.st_mtime):
            return dest
    except OSError:
        pass
    import shutil
    shutil.copy2(src_path, dest)
    return dest


def archive_text(source_id, filename, text):
    """把链接 / CR / 手动输入的正文落成文件，统一存到 D 盘归档。"""
    import re as _re
    safe = _re.sub(r'[^\w\u4e00-\u9fa5.-]+', '_', filename or 'doc.txt')[:120] or 'doc.txt'
    dest = os.path.join(source_docs_dir(source_id), safe)
    with open(dest, 'w', encoding='utf-8') as f:
        f.write(text or '')
    return dest


def _conn():
    conn = sqlite3.connect(_db_file(), timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with _conn() as conn:
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS kb_sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER DEFAULT 1,
            type TEXT NOT NULL,
            name TEXT NOT NULL,
            config TEXT DEFAULT '{}',
            enabled INTEGER DEFAULT 1,
            last_sync_at TEXT,
            last_status TEXT,
            last_error TEXT,
            content_hash TEXT,
            item_count INTEGER DEFAULT 0,
            created_at TEXT,
            updated_at TEXT
        );
        CREATE TABLE IF NOT EXISTS kb_source_notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER DEFAULT 1,
            source_id INTEGER,
            title TEXT,
            content TEXT,
            doc_id TEXT,
            created_at TEXT,
            updated_at TEXT
        );
        CREATE TABLE IF NOT EXISTS kb_source_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_id INTEGER,
            name TEXT,
            type TEXT,
            at TEXT,
            status TEXT,
            detail TEXT,
            added INTEGER DEFAULT 0,
            updated INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS kb_source_meta (
            key TEXT PRIMARY KEY,
            value TEXT
        );
        """)


def _now():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _meta_get(key, default=None):
    """读取 kb_source_meta 中的键值（失败一律返回默认值）。"""
    try:
        init_db()
        with _conn() as conn:
            row = conn.execute('SELECT value FROM kb_source_meta WHERE key=?', (key,)).fetchone()
        return row['value'] if row else default
    except Exception:
        return default


def _meta_set(key, value):
    try:
        init_db()
        with _conn() as conn:
            conn.execute('INSERT OR REPLACE INTO kb_source_meta (key,value) VALUES (?,?)',
                         (key, str(value)))
        return True
    except Exception as exc:
        logger.warning('写 kb_source_meta 失败: %s', exc)
        return False


def _slug(text, fallback='item'):
    text = (text or '').strip()
    text = re.sub(r'[^\w\u4e00-\u9fa5.-]+', '_', text)
    text = re.sub(r'_+', '_', text).strip('_.-').lower()
    return (text or fallback)[:60]


def _row_to_source(row):
    try:
        config = json.loads(row['config'] or '{}')
    except ValueError:
        config = {}
    return {
        'id': row['id'], 'type': row['type'], 'name': row['name'],
        'config': config, 'enabled': bool(row['enabled']),
        'last_sync_at': row['last_sync_at'], 'last_status': row['last_status'],
        'last_error': row['last_error'], 'item_count': row['item_count'],
        'content_hash': row['content_hash'],
        'created_at': row['created_at'],
    }


def list_sources(user_id=1):
    init_db()
    with _conn() as conn:
        rows = conn.execute('SELECT * FROM kb_sources WHERE user_id=? ORDER BY '
                            "CASE type WHEN 'dir' THEN 0 WHEN 'cr' THEN 1 "
                            "WHEN 'url' THEN 2 ELSE 3 END, id", (user_id,)).fetchall()
    return [_row_to_source(r) for r in rows]


def get_source(source_id, user_id=1):
    init_db()
    with _conn() as conn:
        row = conn.execute('SELECT * FROM kb_sources WHERE id=? AND user_id=?',
                           (source_id, user_id)).fetchone()
    return _row_to_source(row) if row else None


def _clean_dir(path):
    """目录路径归一化：去掉首尾空白与粘贴带上的引号，再转绝对路径。"""
    path = (path or '').strip().strip('"').strip("'").strip()
    return os.path.abspath(os.path.expanduser(path)) if path else ''


def create_source(stype, name, config=None, user_id=1):
    init_db()
    stype = (stype or '').strip().lower()
    if stype not in (DIR_TYPE, URL_TYPE, CR_TYPE, NOTE_TYPE, LEGACY_TYPE):
        return {'status': 'error', 'error': '不支持的数据源类型'}
    name = (name or '').strip() or '未命名数据源'
    config = config or {}
    if stype == DIR_TYPE:
        path = _clean_dir(config.get('path'))
        if not path or not os.path.isdir(path):
            return {'status': 'error', 'error': '目录不存在：%s' % (config.get('path') or '')}
        config['path'] = path
        if name in ('', '本地目录', '未命名数据源'):
            name = os.path.basename(path.rstrip('\\/')) or '本地目录'
        with _conn() as conn:
            for row in conn.execute("SELECT * FROM kb_sources WHERE user_id=? AND type='dir'",
                                    (user_id,)).fetchall():
                try:
                    existing = (json.loads(row['config'] or '{}').get('path') or '')
                except ValueError:
                    existing = ''
                if existing and os.path.normcase(os.path.abspath(existing)) == os.path.normcase(path):
                    return {'status': 'error', 'error': '该目录已经是数据源：%s' % row['name']}
    if stype == URL_TYPE and not (config.get('url') or '').startswith(('http://', 'https://')):
        return {'status': 'error', 'error': '请填写 http(s) 开头的链接'}
    with _conn() as conn:
        cur = conn.execute(
            'INSERT INTO kb_sources (user_id,type,name,config,created_at,updated_at) '
            'VALUES (?,?,?,?,?,?)',
            (user_id, stype, name, json.dumps(config, ensure_ascii=False), _now(), _now()))
        sid = cur.lastrowid
    return {'status': 'success', 'source': get_source(sid, user_id)}


def update_source(source_id, user_id=1, **fields):
    init_db()
    allowed = {'name', 'config', 'enabled'}
    sets, params = [], []
    for key, value in fields.items():
        if key not in allowed:
            continue
        if key == 'config':
            source = get_source(source_id, user_id)
            value = dict(value or {})
            if source and source['type'] == DIR_TYPE and value.get('path'):
                clean = _clean_dir(value.get('path'))
                if not clean or not os.path.isdir(clean):
                    return {'status': 'error', 'error': '目录不存在：%s' % value.get('path')}
                value['path'] = clean
            value = json.dumps(value, ensure_ascii=False)
        sets.append('%s=?' % key)
        params.append(value)
    if not sets:
        return {'status': 'error', 'error': '没有要更新的字段'}
    params += [source_id, user_id]
    with _conn() as conn:
        conn.execute('UPDATE kb_sources SET %s, updated_at=? WHERE id=? AND user_id=?' % ', '.join(sets),
                     params[:-2] + [_now(), source_id, user_id])
    return {'status': 'success', 'source': get_source(source_id, user_id)}


def delete_source(source_id, user_id=1):
    init_db()
    source = get_source(source_id, user_id)
    if not source:
        return {'status': 'error', 'error': '数据源不存在'}
    if source['type'] == LEGACY_TYPE:
        return {'status': 'error', 'error': '「历史文档」是内置分类，不能删除'}
    from services.ai.knowledge_base import get_knowledge_base
    kb = get_knowledge_base(user_id)
    removed = 0
    if source['type'] == DIR_TYPE:
        try:
            from services import kb_workspace
            kb_workspace.stop_index(source_id)
            job_file = kb_workspace._job_file(source_id)
            if os.path.exists(job_file):
                os.remove(job_file)
        except Exception as exc:
            logger.warning('停止目录导入任务失败: %s', exc)
    with _conn() as conn:
        notes = conn.execute('SELECT * FROM kb_source_notes WHERE source_id=?', (source_id,)).fetchall()
    for note in notes:
        try:
            kb.delete_document(note['doc_id'])
            removed += 1
        except Exception as exc:
            logger.warning('删除手动输入文档失败: %s', exc)
    if source['type'] in (URL_TYPE, CR_TYPE, DIR_TYPE):
        for doc in kb.list_documents():
            if doc.get('source_id') == source_id:
                if kb.delete_document(doc['doc_id']):
                    removed += 1
    with _conn() as conn:
        conn.execute('DELETE FROM kb_source_notes WHERE source_id=?', (source_id,))
        conn.execute('DELETE FROM kb_sources WHERE id=? AND user_id=?', (source_id, user_id))
        conn.execute('INSERT INTO kb_source_logs (source_id,name,type,at,status,detail,added) '
                     'VALUES (?,?,?,?,?,?,?)',
                     (source_id, source['name'], source['type'], _now(), 'ok',
                      '已删除数据源', -removed))
    # 同步到 D 盘归档目录的副本一并清理，避免删源后文件残留占空间
    try:
        import shutil
        arch = os.path.join(docs_dir(), 'source_%s' % source_id)
        if os.path.isdir(arch):
            shutil.rmtree(arch, ignore_errors=True)
    except Exception as exc:
        logger.warning('清理归档目录失败: %s', exc)
    return {'status': 'success', 'removed_docs': removed}


def _log(source, status, detail='', added=0, updated=0):
    try:
        with _conn() as conn:
            conn.execute('INSERT INTO kb_source_logs (source_id,name,type,at,status,detail,added,updated) '
                         'VALUES (?,?,?,?,?,?,?,?)',
                         (source['id'], source['name'], source['type'], _now(), status,
                          detail[:500], added, updated))
    except Exception as exc:
        logger.warning('写数据源日志失败: %s', exc)


def _mark(source_id, status, error=None, item_count=None, content_hash=None):
    sets = ['last_status=?', 'last_error=?', 'last_sync_at=?']
    params = [status, (error or '')[:400], _now()]
    if item_count is not None:
        sets.append('item_count=?')
        params.append(item_count)
    if content_hash is not None:
        sets.append('content_hash=?')
        params.append(content_hash)
    params += [source_id]
    with _conn() as conn:
        conn.execute('UPDATE kb_sources SET %s, updated_at=? WHERE id=?' % ', '.join(sets),
                     params[:-1] + [_now(), source_id])


# ---------------------------------------------------------------- 文档若干

def _hash(text):
    return hashlib.sha1((text or '').encode('utf-8', errors='ignore')).hexdigest()


def _guess_project(raw):
    """把 CR 文件名/标题归到项目短名，便于一个项目一条数据源。"""
    text = raw or ''
    known = ('Santos', 'Arceau', 'Violin', 'Juste', 'Pasha', 'Oboe', 'Atlas',
             'Andes', 'Harmony', 'Madison', 'Oboe', 'TWS', 'AIW')
    for key in known:
        if key.lower() in text.lower():
            return key
    cleaned = re.split(r'[_\-\. ]', text.strip())[0] if text.strip() else ''
    return cleaned or '未命名项目'


def _doc_stats(user_id=1):
    """按 source_id 汇总文档数，避免逐源查库。"""
    from services.ai.knowledge_base import get_knowledge_base
    kb = get_knowledge_base(user_id)
    stats = {}
    for doc in kb.list_documents():
        sid = doc.get('source_id')
        if sid:
            stats[sid] = stats.get(sid, 0) + 1
    return stats


def docs_of_source(source_id, user_id=1):
    from services.ai.knowledge_base import get_knowledge_base
    kb = get_knowledge_base(user_id)
    return [d for d in kb.list_documents() if d.get('source_id') == source_id]


# ---------------------------------------------------------------- 网页抓取

def fetch_url(url, timeout=20):
    import requests
    from bs4 import BeautifulSoup
    headers = {'User-Agent': 'Mozilla/5.0 (compatible; PotentialTools-KB/1.0)'}
    resp = requests.get(url, headers=headers, timeout=timeout)
    resp.raise_for_status()
    html = resp.content.decode(resp.encoding or 'utf-8', errors='ignore')
    soup = BeautifulSoup(html, 'html.parser')
    for tag in soup(['script', 'style', 'noscript']):
        tag.decompose()
    title = ''
    if soup.title and soup.title.string:
        title = soup.title.string.strip()
    if not title:
        h1 = soup.find('h1')
        title = h1.get_text(strip=True) if h1 else url
    text = soup.get_text('\n', strip=True)
    return title[:200], text


def _sync_url(source, user_id):
    from services.ai.knowledge_base import get_knowledge_base
    url = (source['config'].get('url') or '').strip()
    if not url:
        return {'status': 'error', 'error': '链接为空'}
    title, text = fetch_url(url)
    content = '【来源链接】%s\n【标题】%s\n\n%s' % (url, title, text)
    digest = _hash(content)
    if digest == source.get('content_hash'):
        _mark(source['id'], 'unchanged', content_hash=digest)
        _log(source, 'unchanged', '内容无变化，跳过重建')
        return {'status': 'success', 'changed': False, 'title': title}
    doc_id = 'src%d_web' % source['id']
    kb = get_knowledge_base(user_id)
    kb.delete_document(doc_id)
    ok = kb.add_document(doc_id, '网页：%s' % (source['config'].get('name') or title),
                         content, metadata={'source_id': source['id'], 'source_type': URL_TYPE,
                                            'url': url}, replace_same_title=False)
    if not ok:
        return {'status': 'error', 'error': '建立索引失败'}
    try:
        archive_text(source['id'], 'web_%s.txt' % _slug(url, 'page'), content)
    except Exception as exc:
        logger.warning('归档链接正文失败: %s', exc)
    _mark(source['id'], 'ok', content_hash=digest, item_count=1)
    _log(source, 'ok', '抓取成功，正文 %d 字符' % len(text), added=1)
    return {'status': 'success', 'changed': True, 'title': title, 'chars': len(text)}


# ---------------------------------------------------------------- CR

_CR_DOC_PREFIX = 'cr_'


def cr_doc_id(project):
    return _CR_DOC_PREFIX + _slug(project, 'project')


def render_cr(data):
    """把 CR 分析结果渲染成知识库正文（供 CR 页面同步与每日同步共用）。"""
    summary = data.get('summary', {}) or {}
    module_stats = data.get('module_stats', []) or []
    developer_stats = data.get('developer_stats', []) or []
    severity_stats = data.get('severity_stats', {}) or {}
    weekly_stats = data.get('weekly_stats', []) or []
    issues = data.get('issues', []) or []

    parts = [
        '【CR 分析最新数据】',
        '项目名称: %s' % data.get('project_name', '未知项目'),
        '更新时间: %s' % data.get('update_time', '今天'),
        '',
        '=== 总体概览 ===',
        '总问题数: %s' % summary.get('total_issues', 0),
        '已解决: %s' % summary.get('total_resolved', 0),
        '未解决: %s' % summary.get('total_unresolved', 0),
        '解决率: %s%%' % summary.get('resolution_rate', 0),
        '',
        '=== 严重程度分布 ===',
    ]
    for sev, count in severity_stats.items():
        parts.append('%s: %s 个' % (sev, count))
    parts += ['', '=== 模块问题分布（Top 10）===']
    for i, m in enumerate(module_stats[:10], 1):
        parts.append('%d. %s: 共 %s 个，未解决 %s 个'
                     % (i, m.get('name', ''), m.get('total', 0), m.get('unresolved', 0)))
    parts += ['', '=== 开发者问题分布 ===']
    for i, d in enumerate(developer_stats[:15], 1):
        parts.append('%d. %s: 共 %s 个，未解决 %s 个'
                     % (i, d.get('name', ''), d.get('total', 0), d.get('unresolved', 0)))
    if weekly_stats:
        parts += ['', '=== 每周趋势 ===']
        for w in weekly_stats[-8:]:
            parts.append('%s: 新增 %s，解决 %s，累计未解决 %s'
                         % (w.get('week', ''), w.get('new', 0), w.get('resolved', 0),
                            w.get('cumulative_unresolved', 0)))
    resolved_keywords = ('resolved', 'fixed', 'closed', 'done', '已解决', '已关闭')
    unresolved = [i for i in issues
                  if str(i.get('status', '')).lower() not in resolved_keywords]
    parts += ['', '=== 未解决问题列表（前 80 个）===']
    for i, issue in enumerate(unresolved[:80], 1):
        parts.append('%d. [%s] %s - 模块: %s - 负责人: %s'
                     % (i, issue.get('severity', ''), issue.get('title', ''),
                        issue.get('module', ''), issue.get('developer', '')))
    return '\n'.join(parts)


def upsert_cr(data, user_id=1):
    """CR 页面每次同步调用：存快照 + 更新对应项目的数据源 + 重建索引。"""
    raw_project = data.get('project_name') or ''
    project = _guess_project(raw_project)
    with _LOCK:
        init_db()
        with _conn() as conn:
            row = conn.execute("SELECT * FROM kb_sources WHERE user_id=? AND type='cr' "
                               "AND lower(name)=lower(?)", (user_id, project)).fetchone()
        if row:
            source = _row_to_source(row)
        else:
            created = create_source(CR_TYPE, project, {'project': project}, user_id)
            source = created.get('source')
        snapshot = os.path.join(_cr_dir(), _slug(project, 'project') + '.json')
        with open(snapshot, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        content = render_cr(data)
        doc_id = cr_doc_id(project)
        from services.ai.knowledge_base import get_knowledge_base
        kb = get_knowledge_base(user_id)
        kb.delete_document(doc_id)
        kb.delete_document('cr_analysis_latest')  # 旧版遗留
        ok = kb.add_document(doc_id, 'CR 最新数据（%s）' % project, content,
                             metadata={'source_id': source['id'], 'source_type': CR_TYPE,
                                       'project': project}, replace_same_title=False)
        if not ok:
            _mark(source['id'], 'error', error='建立索引失败')
            return {'status': 'error', 'error': '建立索引失败'}
        try:
            archive_text(source['id'], 'cr_%s.txt' % _slug(project, 'project'), content)
        except Exception as exc:
            logger.warning('归档 CR 正文失败: %s', exc)
        _mark(source['id'], 'ok', content_hash=_hash(content), item_count=1)
        _log(source, 'ok', '同步 CR 快照，%d 字符' % len(content), updated=1)
    return {'status': 'success', 'source': source, 'chars': len(content)}


def _sync_cr(source, user_id):
    snapshot = os.path.join(_cr_dir(), _slug(source['name'], 'project') + '.json')
    if not os.path.exists(snapshot):
        return {'status': 'error', 'error': '还没有 CR 快照，请先在 CR 分析页同步一次'}
    with open(snapshot, encoding='utf-8') as f:
        data = json.load(f)
    result = upsert_cr(data, user_id)
    return {'status': result.get('status'), 'error': result.get('error')}


# ---------------------------------------------------------------- 手动输入

def add_note(title, content, source_id=None, user_id=1):
    title = (title or '').strip()
    content = (content or '').strip()
    if not content:
        return {'status': 'error', 'error': '内容不能为空'}
    init_db()
    if not title:
        title = content.splitlines()[0][:40] or '手动输入'
    with _LOCK:
        with _conn() as conn:
            if source_id:
                row = conn.execute('SELECT * FROM kb_sources WHERE id=? AND user_id=?',
                                   (source_id, user_id)).fetchone()
                source = _row_to_source(row) if row else None
            else:
                row = conn.execute("SELECT * FROM kb_sources WHERE user_id=? AND type='note' "
                                   "ORDER BY id LIMIT 1", (user_id,)).fetchone()
                source = _row_to_source(row) if row else None
                if not source:
                    created = create_source(NOTE_TYPE, '手动输入', {}, user_id)
                    source = created.get('source')
            note_id = int(time.time() * 1000)
            doc_id = 'note_%d' % note_id
            from services.ai.knowledge_base import get_knowledge_base
            ok = get_knowledge_base(user_id).add_document(
                doc_id, title, content,
                metadata={'source_id': source['id'], 'source_type': NOTE_TYPE},
                replace_same_title=False)
            if not ok:
                return {'status': 'error', 'error': '建立索引失败'}
            try:
                archive_text(source['id'], 'note_%s.md' % doc_id, '# %s\n\n%s' % (title, content))
            except Exception as exc:
                logger.warning('归档手动输入失败: %s', exc)
            conn.execute('INSERT INTO kb_source_notes (user_id,source_id,title,content,doc_id,'
                         'created_at,updated_at) VALUES (?,?,?,?,?,?,?)',
                         (user_id, source['id'], title, content, doc_id, _now(), _now()))
        _mark(source['id'], 'ok')
        _log(source, 'ok', '新增手动输入：%s' % title, added=1)
    return {'status': 'success', 'title': title, 'doc_id': doc_id}


# ---------------------------------------------------------------- 同步入口

def sync_source(source_id, user_id=1):
    source = get_source(source_id, user_id)
    if not source:
        return {'status': 'error', 'error': '数据源不存在'}
    if source['type'] == DIR_TYPE:
        scan = dir_scan(source_id, user_id, force=True)
        if scan.get('status') != 'success':
            return scan
        started = dir_import(source_id, user_id)
        if started.get('status') != 'success':
            return started
        return {'status': 'success', 'type': 'dir',
                'scan': {k: scan.get(k) for k in ('supported', 'indexed', 'missing',
                                                  'superseded', 'stale')},
                'started': started.get('started', False), 'job': started.get('job', {})}
    if source['type'] == NOTE_TYPE:
        return {'status': 'success', 'type': 'note', 'message': '手动输入无需同步'}
    try:
        if source['type'] == URL_TYPE:
            result = _sync_url(source, user_id)
        else:
            result = _sync_cr(source, user_id)
    except Exception as exc:
        logger.warning('同步数据源失败 %s: %s', source['name'], exc)
        _mark(source_id, 'error', error=str(exc))
        _log(source, 'error', str(exc))
        return {'status': 'error', 'error': str(exc)}
    if result.get('status') == 'error':
        _mark(source_id, 'error', error=result.get('error'))
        _log(source, 'error', result.get('error') or '同步失败')
    return result


_BACKFILLED = set()
_BACKFILL_STARTED = set()

# 目录扫描结果缓存（页面刷新不再实时扫盘）
_DIR_SCAN_CACHE = {}
_DIR_SCAN_LOCK = threading.Lock()
_DIR_SCAN_TTL = 60
_DIR_REFRESHING = set()
_DIR_REFRESH_LOCK = threading.Lock()
_DIR_STAT_KEYS = ('path', 'supported', 'indexed', 'missing', 'superseded', 'stale', 'total_files')


def _dir_stats_payload(info):
    return {k: info.get(k) for k in _DIR_STAT_KEYS}


def _persist_dir_stats(source_id, info):
    """把扫描统计落到 meta 表：页面进来先拿上次结果，不用等实时扫盘。"""
    try:
        _meta_set('dir_scan:%s' % source_id, json.dumps(_dir_stats_payload(info), ensure_ascii=False))
    except Exception as exc:
        logger.debug('保存目录扫描统计失败 %s: %s', source_id, exc)


def _load_dir_stats(source_id):
    raw = _meta_get('dir_scan:%s' % source_id, '')
    if not raw:
        return None
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            data['status'] = 'success'
            data['cached'] = True
            return data
    except (ValueError, TypeError) as exc:
        logger.debug('读取目录扫描统计失败 %s: %s', source_id, exc)
    return None


def _kick_dir_refresh(source_id, user_id=1):
    """后台刷新某个目录源的扫描统计（同一源同时只跑一个刷新线程）。"""
    with _DIR_REFRESH_LOCK:
        if source_id in _DIR_REFRESHING:
            return
        _DIR_REFRESHING.add(source_id)

    def _run():
        try:
            dir_scan(source_id, user_id, force=False)
        except Exception as exc:
            logger.debug('后台刷新目录统计失败 %s: %s', source_id, exc)
        finally:
            with _DIR_REFRESH_LOCK:
                _DIR_REFRESHING.discard(source_id)

    threading.Thread(target=_run, name='kb-dir-refresh-%s' % source_id, daemon=True).start()


def dir_stats_fast(source_id, user_id=1):
    """页面展示用：先给缓存里的扫描统计（内存 → 上次落盘），过期则后台刷新再返回。

    没有缓存时（从未扫过）返回 None，由调用方回退同步 dir_scan。
    """
    from services import kb_workspace
    source = get_source(source_id, user_id)
    if not source or source['type'] != DIR_TYPE:
        return None
    with _DIR_SCAN_LOCK:
        cached = _DIR_SCAN_CACHE.get(source_id)
    fresh = bool(cached and (time.time() - cached[0]) < _DIR_SCAN_TTL)
    if fresh:
        data = dict(cached[1])
        data['job'] = kb_workspace.job_state(source_id)
        data['cached'] = True
        return data
    _kick_dir_refresh(source_id, user_id)
    if cached:
        data = dict(cached[1])
        data['job'] = kb_workspace.job_state(source_id)
        data['cached'] = True
        return data
    persisted = _load_dir_stats(source_id)
    if persisted:
        persisted['job'] = kb_workspace.job_state(source_id)
        return persisted
    return None


def ensure_dir_metadata(user_id=1):
    """把历史入库、没有来源归属的文档集中到「历史文档」源（只做一次，结果持久化）。"""
    key = 'legacy_backfilled:%s' % user_id
    if user_id in _BACKFILLED or _meta_get(key):
        return 0
    init_db()
    with _conn() as conn:
        row = conn.execute("SELECT * FROM kb_sources WHERE user_id=? AND type='legacy' "
                           "ORDER BY id LIMIT 1", (user_id,)).fetchone()
        if row:
            source = _row_to_source(row)
        else:
            created = create_source(LEGACY_TYPE, '历史文档', {'builtin': True}, user_id)
            source = created.get('source')
    try:
        from services.ai.knowledge_base import get_knowledge_base
        kb = get_knowledge_base(user_id)
        data = kb.collection.get()
        ids, metas = [], []
        for i, meta in enumerate(data.get('metadatas') or []):
            if meta.get('source_id'):
                continue
            ids.append(data['ids'][i])
            clean = {k: v for k, v in meta.items() if v is not None and v != ''}
            clean.update({'source_id': source['id'], 'source_type': LEGACY_TYPE})
            metas.append(clean)
        if ids:
            kb.collection.update(ids=ids, metadatas=metas)
            kb._bm25 = None
            _mark(source['id'], 'ok', item_count=len(set(
                m['doc_id'] for m in metas if m.get('doc_id'))))
            _log(source, 'ok', '归档历史文档 %d 个片段' % len(ids))
        _BACKFILLED.add(user_id)
        _meta_set(key, '1')
        return len(ids)
    except Exception as exc:
        logger.warning('回填数据源归属失败: %s', exc)
        return 0


def ensure_dir_metadata_async(user_id=1):
    """后台补历史文档归属：页面请求不再等这一步，首屏不再被它拖住。"""
    key = 'legacy_backfilled:%s' % user_id
    if user_id in _BACKFILLED or user_id in _BACKFILL_STARTED or _meta_get(key):
        return
    _BACKFILL_STARTED.add(user_id)

    def _run():
        try:
            ensure_dir_metadata(user_id)
        except Exception as exc:
            logger.warning('后台历史文档归档失败: %s', exc)

    threading.Thread(target=_run, name='kb-legacy-backfill', daemon=True).start()


def cr_stats(user_id=1):
    """每个 CR 源的最新状态：优先取项目助手的快照，缺失时退回 CR 快照文件。"""
    pa = {_slug(str(r.get('name') or r.get('key') or ''), 'project'): r
          for r in _pa_summaries()}
    out = {}
    for src in list_sources(user_id):
        if src['type'] != CR_TYPE:
            continue
        info = {'project': src['name'], 'total': 0, 'resolved': 0, 'unresolved': 0,
                'rate': None, 'update_time': '', 'last_sync_at': src.get('last_sync_at') or '',
                'status': src.get('last_status') or ''}
        row = pa.get(_slug(src['name'], 'project'))
        if row:
            total = int(row.get('total') or 0)
            unresolved = int(row.get('unresolved') or 0)
            info.update({'project': row.get('name') or src['name'], 'total': total,
                         'resolved': max(total - unresolved, 0), 'unresolved': unresolved,
                         'rate': row.get('resolve_rate'),
                         'update_time': str(row.get('generated_at') or '')[:16]})
            out[src['id']] = info
            continue
        snapshot = os.path.join(_cr_dir(), _slug(src['name'], 'project') + '.json')
        try:
            with open(snapshot, encoding='utf-8') as f:
                data = json.load(f)
            summary = data.get('summary') or {}
            info['total'] = summary.get('total_issues', 0)
            info['resolved'] = summary.get('total_resolved', 0)
            info['unresolved'] = summary.get('total_unresolved', 0)
            info['rate'] = summary.get('resolution_rate')
            info['update_time'] = data.get('update_time') or ''
        except (OSError, ValueError):
            pass
        out[src['id']] = info
    return out


def _pa_summaries():
    """项目助手（项目状态）的最新快照摘要；不可用时返回空列表。"""
    try:
        from services.pa_snapshot import list_snapshot_summaries
        return list_snapshot_summaries() or []
    except Exception as exc:
        logger.warning('读取项目助手快照失败: %s', exc)
        return []


def cr_projects(user_id=1):
    """每个项目的最新 CR 状态：以项目助手的快照为准，CR 源只用来挂同步入口。

    口径与项目助手页面一致（total 为 Bug 单，unresolved 取 stats.unresolved，
    rate 取 resolve_rate），更新时间取快照 generated_at。
    """
    projects = {}
    for row in _pa_summaries():
        key = str(row.get('key') or '').strip()
        name = str(row.get('name') or '').strip() or key
        if not key and not name:
            continue
        total = int(row.get('total') or 0)
        unresolved = int(row.get('unresolved') or 0)
        rate = row.get('resolve_rate')
        if rate is None:
            rate = round((total - unresolved) / total * 100, 1) if total else 0
        projects[key or name] = {
            'project': name, 'key': key,
            'total': total, 'resolved': max(total - unresolved, 0),
            'unresolved': unresolved, 'rate': rate,
            'update_time': str(row.get('generated_at') or '')[:16],
            'health_score': row.get('health_score'),
            'health_label': row.get('health_status') or '',
            'source_id': None, 'last_sync_at': '',
        }

    for src in list_sources(user_id):
        if src['type'] != CR_TYPE:
            continue
        src_slug = _slug(src['name'], 'project')
        for item in projects.values():
            if src_slug in (_slug(item['project'], 'project'), _slug(item['key'], 'project')):
                item['source_id'] = src['id']
                item['last_sync_at'] = src.get('last_sync_at') or ''
                break

    # 项目助手还没有任何快照时，退回 CR 分析页同步下来的快照，避免页面空白
    if not projects:
        for name in os.listdir(_cr_dir()):
            if not name.endswith('.json'):
                continue
            try:
                with open(os.path.join(_cr_dir(), name), encoding='utf-8') as f:
                    data = json.load(f)
                summary = data.get('summary') or {}
                total = int(summary.get('total_issues', 0) or 0)
                unresolved = int(summary.get('total_unresolved', 0) or 0)
                projects[name[:-5]] = {
                    'project': data.get('project_name') or name[:-5], 'key': '',
                    'total': total, 'resolved': int(summary.get('total_resolved', 0) or 0),
                    'unresolved': unresolved, 'rate': summary.get('resolution_rate'),
                    'update_time': str(data.get('update_time') or '')[:16],
                    'health_score': None, 'health_label': '',
                    'source_id': None,
                    'last_sync_at': datetime.fromtimestamp(
                        os.path.getmtime(os.path.join(_cr_dir(), name))).strftime('%Y-%m-%d %H:%M'),
                }
            except (OSError, ValueError):
                continue

    return sorted(projects.values(), key=lambda x: (-(x['unresolved'] or 0), x['project']))


def dir_sources(user_id=1):
    """所有目录型数据源（可以有多条，各自独立扫描与导入）。"""
    return [s for s in list_sources(user_id) if s['type'] == DIR_TYPE]


def dir_source(user_id=1):
    """第一个目录源；仅在从未迁移过时从旧单目录配置迁移一条。

    迁移过（或用户删除过目录源）不再自动重建，否则删掉后一刷新就「长回来」。
    """
    init_db()
    seeded_key = 'auto_dir_seeded:%s' % user_id
    with _conn() as conn:
        row = conn.execute("SELECT * FROM kb_sources WHERE user_id=? AND type='dir' "
                           "ORDER BY id LIMIT 1", (user_id,)).fetchone()
        if row:
            # 已有目录源：标记已迁移，之后删除不再自动重建
            if not conn.execute('SELECT 1 FROM kb_source_meta WHERE key=?', (seeded_key,)).fetchone():
                conn.execute('INSERT OR REPLACE INTO kb_source_meta (key,value) VALUES (?,?)',
                             (seeded_key, '1'))
            return _row_to_source(row)
        if conn.execute('SELECT 1 FROM kb_source_meta WHERE key=?', (seeded_key,)).fetchone():
            return None
        from services import kb_workspace
        cfg = kb_workspace.get_source_config() or {}
        path = cfg.get('effective') or ''
        if not path:
            return None
        name = os.path.basename(path.rstrip('\\/')) or '本地目录'
        conn.execute('INSERT INTO kb_sources (user_id,type,name,config,created_at,updated_at) '
                     "VALUES (?,?,?,?,?,?)",
                     (user_id, DIR_TYPE, name, json.dumps({'path': path}, ensure_ascii=False),
                      _now(), _now()))
        conn.execute('INSERT OR REPLACE INTO kb_source_meta (key,value) VALUES (?,?)',
                     (seeded_key, '1'))
        row = conn.execute("SELECT * FROM kb_sources WHERE user_id=? AND type='dir' "
                           "ORDER BY id LIMIT 1", (user_id,)).fetchone()
    return _row_to_source(row) if row else None


def dir_scan(source_id, user_id=1, force=False):
    """扫描某个目录源，返回文件统计 + 该源的导入任务状态。

    非强制扫描走 60 秒缓存：OneDrive 等慢盘上扫描可能几秒，
    页面每次打开都实时扫会让首屏一直卡住；点「同步」才强制重扫。
    """
    from services import kb_workspace
    source = get_source(source_id, user_id)
    if not source:
        return {'status': 'error', 'error': '数据源不存在'}
    if source['type'] != DIR_TYPE:
        return {'status': 'error', 'error': '不是目录类数据源'}
    path = _clean_dir((source.get('config') or {}).get('path') or '')
    if not path or not os.path.isdir(path):
        _mark(source_id, 'error', error='目录不存在或不可访问：%s' % path)
        return {'status': 'error', 'error': '目录不存在或不可访问：%s' % path,
                'source': source, 'job': kb_workspace.job_state(source_id)}
    if not force:
        with _DIR_SCAN_LOCK:
            cached = _DIR_SCAN_CACHE.get(source_id)
        if cached and (time.time() - cached[0]) < _DIR_SCAN_TTL:
            data = dict(cached[1])
            data['job'] = kb_workspace.job_state(source_id)
            data['cached'] = True
            return data
    rows, _sources = kb_workspace.scan_path(path, label=source['name'], force=force)
    data = kb_workspace.summary(rows)
    data.update({'status': 'success', 'source': source, 'path': path,
                 'job': kb_workspace.job_state(source_id)})
    with _DIR_SCAN_LOCK:
        _DIR_SCAN_CACHE[source_id] = (time.time(), dict(data))
    _persist_dir_stats(source_id, data)
    _mark(source_id, 'ok', item_count=data.get('indexed', 0))
    _log(source, 'ok', '扫描完成：%d 个文件，已索引 %d，待导入 %d'
         % (data.get('supported', 0), data.get('indexed', 0), data.get('missing', 0)))
    return data


def dir_import(source_id, user_id=1, folder_filter=''):
    """对某个目录源启动后台导入（独立线程、独立进度）。"""
    from services import kb_workspace
    source = get_source(source_id, user_id)
    if not source:
        return {'status': 'error', 'error': '数据源不存在'}
    if source['type'] != DIR_TYPE:
        return {'status': 'error', 'error': '不是目录类数据源'}
    path = _clean_dir((source.get('config') or {}).get('path') or '')
    started = kb_workspace.start_index(source_id, root=path, folder_filter=folder_filter)
    if started.get('error'):
        _mark(source_id, 'error', error=started['error'])
        return {'status': 'error', 'error': started['error']}
    _log(source, 'ok', '启动导入：%s' % (path or ''))
    return {'status': 'success', 'started': started.get('started'),
            'job': kb_workspace.job_state(source_id)}


def dir_job(source_id, user_id=1):
    from services import kb_workspace
    source = get_source(source_id, user_id)
    if not source:
        return {'status': 'error', 'error': '数据源不存在'}
    return {'status': 'success', 'job': kb_workspace.job_state(source_id)}


def dir_stop(source_id, user_id=1):
    from services import kb_workspace
    return {'status': 'success', 'job': kb_workspace.stop_index(source_id)}


# ---------------------------------------------------------------- 每日拉取

def _meta_get(key, default=''):
    try:
        with _conn() as conn:
            row = conn.execute('SELECT value FROM kb_source_meta WHERE key=?', (key,)).fetchone()
        return row['value'] if row else default
    except sqlite3.Error:
        return default


def _meta_set(key, value):
    with _conn() as conn:
        conn.execute('INSERT INTO kb_source_meta (key,value) VALUES (?,?) '
                     'ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key, value))


def _next_run_at(now=None):
    now = now or datetime.now()
    target = now.replace(hour=DAILY_HOUR, minute=0, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return target


def scheduler_state():
    init_db()
    return {
        'hour': DAILY_HOUR,
        'last_run': _meta_get('last_run', ''),
        'last_result': _meta_get('last_result', ''),
        'next_run': _meta_get('next_run', '') or _next_run_at().strftime('%Y-%m-%d %H:%M'),
    }


def run_daily_pull(user_id=1):
    """链接源 / CR 源拉取，目录源扫描后把新增与改动过的文件自动重建索引。"""
    init_db()
    started = _now()
    summary = {'checked': 0, 'changed': 0, 'failed': 0, 'dir_new': 0, 'dir_stale': 0}
    sources = [s for s in list_sources(user_id) if s['enabled']]
    for source in sources:
        if source['type'] in (NOTE_TYPE, LEGACY_TYPE):
            if source.get('last_status') == 'error':
                _mark(source['id'], 'ok')
            continue
        if source['type'] == DIR_TYPE:
            try:
                from services import kb_workspace
                path = _clean_dir((source.get('config') or {}).get('path'))
                rows, _ = kb_workspace.scan_path(path, label=source['name'], force=True)
                stats = kb_workspace.summary(rows)
                new_count = int(stats.get('missing') or 0)
                stale_count = int(stats.get('stale') or 0)
                summary['dir_new'] += new_count
                summary['dir_stale'] += stale_count
                _mark(source['id'], 'ok', item_count=stats.get('indexed', 0))
                if new_count or stale_count:
                    # 文件被外部更新时只扫描不重建，知识库里会一直是旧内容，
                    # 这里直接排一个后台导入：没索引的建，改过的删旧重建。
                    started_job = dir_import(source['id'], user_id)
                    if started_job.get('status') == 'error':
                        summary['failed'] += 1
                        _log(source, 'error', started_job.get('error') or '自动导入启动失败')
                    else:
                        _log(source, 'ok', '扫描完成：新增 %d，已更新 %d，已启动自动重建'
                             % (new_count, stale_count))
                else:
                    _log(source, 'ok', '扫描完成，没有变更')
            except Exception as exc:
                summary['failed'] += 1
                _mark(source['id'], 'error', error=str(exc))
                _log(source, 'error', str(exc))
            continue
        summary['checked'] += 1
        result = sync_source(source['id'], user_id)
        if result.get('status') == 'error':
            summary['failed'] += 1
        elif result.get('changed'):
            summary['changed'] += 1
    text = ('检查 %d 个源，更新 %d 个，失败 %d 个，目录新增 %d / 已更新 %d' %
            (summary['checked'], summary['changed'], summary['failed'],
             summary['dir_new'], summary['dir_stale']))
    _meta_set('last_run', started)
    _meta_set('last_result', text)
    _meta_set('next_run', _next_run_at().strftime('%Y-%m-%d %H:%M'))
    return summary


def _loop():
    while not _STOP.is_set():
        try:
            state = scheduler_state()
            due = state['next_run']
            if due and datetime.now() >= datetime.strptime(due, '%Y-%m-%d %H:%M'):
                logger.info('数据源每日拉取开始')
                run_daily_pull(1)
        except Exception as exc:
            logger.warning('数据源定时任务异常: %s', exc)
        _STOP.wait(60)


def start_scheduler():
    global _THREAD
    if _THREAD and _THREAD.is_alive():
        return
    init_db()
    if not _meta_get('next_run'):
        _meta_set('next_run', _next_run_at().strftime('%Y-%m-%d %H:%M'))
    _STOP.clear()
    _THREAD = threading.Thread(target=_loop, name='kb-source-scheduler', daemon=True)
    _THREAD.start()
    logger.info('数据源定时拉取已启动，每天 %02d:00', DAILY_HOUR)
