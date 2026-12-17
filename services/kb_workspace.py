# -*- coding: utf-8 -*-
"""OneDrive 工作目录 → 知识库数据源。

与 services/onedrive.py 的“备份夹”不同，这里扫描真实的 OneDrive 工作目录树，
就地索引，不复制文件。所有文件按绝对路径生成稳定 doc_id，重复扫描不会重复入库。

环境变量：
- KB_WORKSPACE_DIR：主工作目录（默认 <OneDrive>/IoT PMO & Device SW Dev - General）
- KB_WORKSPACE_ROOTS：额外的数据源，多个路径用 os.pathsep 分隔
"""
import hashlib
import json
import logging
import os
import re
import threading
import time
from datetime import datetime

logger = logging.getLogger(__name__)

SUPPORTED_EXT = ('.xlsx', '.xls', '.csv', '.txt', '.md', '.pdf', '.doc', '.docx',
                 '.pptx', '.html', '.htm',
                 '.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp')

# Windows 文件属性：云端占位（内容不在本机，读取时才去下载）
_CLOUD_STUB_FLAGS = 0x40000 | 0x1000 | 0x400000 | 0x4000000


def is_cloud_stub(path):
    """判断是否为 OneDrive「仅在线」占位文件（本地只有壳，没有真实内容）。"""
    try:
        attrs = os.stat(path).st_file_attributes
    except Exception:
        return False
    return bool(attrs & _CLOUD_STUB_FLAGS)


def friendly_import_error(exc, path=''):
    """把底层报错翻译成用户能看懂、能自己处理的一句话。"""
    msg = str(exc or '')
    ext = os.path.splitext(path)[1].lower() if path else ''
    if is_cloud_stub(path) or '[Errno 22]' in msg or 'WinError 362' in msg:
        return 'OneDrive 云端文件未下载到本机（右键文件/文件夹选「始终保留在此设备上」后重新同步）'
    if 'not a zip file' in msg or 'PackageNotFoundError' in msg:
        if ext in ('.doc', '.ppt'):
            return '旧版 Office 格式（.doc/.ppt），请另存为 .docx/.pptx 后再导入'
        return 'Office 文件内容不合法：已损坏，或仍是未下载完整的云端占位文件'
    if ext in ('.doc', '.ppt'):
        return '旧版 Office 格式（.doc/.ppt）暂不支持解析，请另存为 .docx/.pptx'
    return msg[:120]

# OneDrive 根目录下这些文件夹不是工作数据源
SKIP_DIR_NAMES = {
    'potential-tools-kb', '附件', '图片', '文档', '桌面', 'recordings', 'notenb',
    'microsoft teams 聊天文件', 'microsoft teams chat files', 'microsoft copilot chat 文件',
    'node_modules', '__pycache__', '.git', '.venv',
}

DEFAULT_WORKSPACE_NAME = 'IoT PMO & Device SW Dev - General'

_SCAN_CACHE = {'at': 0.0, 'rows': [], 'sources': []}   # 兼容旧接口（全局合并扫描）
_SCAN_CACHES = {}                                       # 每个目录单独一份缓存
_SCAN_LOCK = threading.Lock()

_JOB_LOCK = threading.Lock()
_IMPORT_LOCK = threading.Lock()   # 全局串行写入向量库，避免多目录并发写坏索引
_JOBS = {}      # source_id -> job dict（0 = 旧单目录任务）
_THREADS = {}   # source_id -> Thread
_STOPS = {}     # source_id -> Event


def _blank_job():
    return {
        'status': 'idle',      # idle | running | stopped | finished
        'total': 0,
        'done': 0,
        'skipped': 0,
        'failed': [],
        'current': '',
        'started_at': None,
        'finished_at': None,
        'duration': 0,
    }


def _load_state():
    """进程重启后把上次中断的任务标记为已暂停，而不是假装仍在运行。

    除旧的 workspace_job.json，还读取每个目录源的 workspace_job_<id>.json。
    """
    files = []
    legacy = _job_file(0)
    if os.path.exists(legacy):
        files.append((0, legacy))
    try:
        for name in os.listdir(_state_dir()):
            m = re.match(r'workspace_job_(\d+)\.json$', name)
            if m:
                files.append((int(m.group(1)), os.path.join(_state_dir(), name)))
    except OSError:
        pass
    for sid, path in files:
        try:
            with open(path, encoding='utf-8') as f:
                saved = json.load(f)
        except (OSError, ValueError) as exc:
            logger.warning('读取导入进度失败 %s: %s', path, exc)
            continue
        if saved.get('status') == 'running':
            saved['status'] = 'stopped'
            saved['current'] = ''
        with _JOB_LOCK:
            job = _JOBS.setdefault(sid, _blank_job())
            for key in ('status', 'total', 'done', 'failed', 'started_at',
                        'finished_at', 'duration'):
                if key in saved:
                    job[key] = saved[key]


def _state_dir():
    base = os.path.abspath(os.environ.get('DB_DIR', r'D:\app\data'))
    path = os.path.join(base, 'knowledge_base')
    os.makedirs(path, exist_ok=True)
    return path


def _job_file(source_id=0):
    if source_id:
        return os.path.join(_state_dir(), 'workspace_job_%s.json' % source_id)
    return os.path.join(_state_dir(), 'workspace_job.json')


def _source_file():
    return os.path.join(_state_dir(), 'workspace_source.json')


def default_source_dir():
    """默认主数据源：<OneDrive>/IoT PMO & Device SW Dev - General。"""
    from services import onedrive
    root = onedrive.get_local_root()
    if not root:
        return ''
    candidate = os.path.join(root, DEFAULT_WORKSPACE_NAME)
    return candidate if os.path.isdir(candidate) else ''


def get_source_config():
    """用户在页面上指定的主数据源目录；未设置时回退到默认。"""
    data = {}
    try:
        with open(_source_file(), encoding='utf-8') as f:
            data = json.load(f) or {}
    except (OSError, ValueError):
        data = {}
    custom = str(data.get('dir') or '').strip()
    effective = custom if custom and os.path.isdir(custom) else (
        os.environ.get('KB_WORKSPACE_DIR', '').strip() or default_source_dir())
    return {
        'dir': custom,
        'effective': effective,
        'default': default_source_dir(),
        'custom': bool(custom),
        'exists': bool(effective and os.path.isdir(effective)),
    }


def set_source_dir(path):
    """保存用户输入的数据源目录，并让扫描缓存失效。"""
    path = (path or '').strip().strip('"')
    if path:
        path = os.path.abspath(os.path.expanduser(path))
        if not os.path.isdir(path):
            return {'status': 'error', 'error': '目录不存在或不可访问：%s' % path}
    try:
        with open(_source_file(), 'w', encoding='utf-8') as f:
            json.dump({'dir': path}, f, ensure_ascii=False, indent=1)
    except OSError as e:
        return {'status': 'error', 'error': '保存失败：%s' % e}
    invalidate()
    return {'status': 'success', 'config': get_source_config()}


def doc_id_for(path):
    """按绝对路径生成稳定 doc_id（大小写不敏感，兼容 Windows）。"""
    key = os.path.normcase(os.path.normpath(path)).encode('utf-8', errors='ignore')
    return 'doc_' + hashlib.md5(key).hexdigest()[:8]


# 同一份文档的多个版本：周次、日期、版本号、副本后缀都属于版本标记
_VERSION_PATTERNS = (
    re.compile(r'[-_ ]?W\d{1,3}(?!\d)', re.IGNORECASE),       # W32 / _W35
    re.compile(r'(?<!\d)20\d{6}(?!\d)'),                       # 20250907
    re.compile(r'\b20\d{2}[-_.]\d{1,2}[-_.]\d{1,2}\b'),        # 2025-09-07
    re.compile(r'\b\d{4}-\d{2}-\d{2}\b'),                      # 2025-9-7
    re.compile(r'\b[Vv]\d+(?:\.\d+)*\b'),                      # V1.101 / v0.3
    re.compile(r'\s*\(\d+\)\s*$'),                             # (1) (2)
    re.compile(r'\s*[-—–]\s*(?:副本|copy|备份)\s*$', re.IGNORECASE),
    re.compile(r'\s*[_ -]?final\s*$', re.IGNORECASE),
)


def version_key(file_name):
    """把同一份文档的不同版本归到同一个 key，用于只保留最新一版。"""
    stem = os.path.splitext(file_name)[0]
    key = stem
    for pattern in _VERSION_PATTERNS:
        key = pattern.sub('', key)
    key = re.sub(r'[_\-\s]+', '_', key).strip('_ ').lower()
    return key or stem.lower()


_DATE_FULL = re.compile(r'(?<!\d)(20\d{2})[-_.](\d{1,2})[-_.](\d{1,2})(?!\d)')
_DATE_COMPACT = re.compile(r'(?<!\d)(20\d{2})(\d{2})(\d{2})(?!\d)')
_WEEK_NO = re.compile(r'[-_ ]?W(\d{1,3})', re.I)


def recency_key(file_name):
    """按文件名判断新旧：日期 > 周次 > 修改时间。

    OneDrive 同步会把旧版本的修改时间刷成更晚，只靠 mtime 会选错版本。
    """
    stem = os.path.splitext(file_name)[0]
    dates = []
    for m in _DATE_FULL.finditer(stem):
        dates.append((int(m.group(1)), int(m.group(2)), int(m.group(3))))
    for m in _DATE_COMPACT.finditer(stem):
        dates.append((int(m.group(1)), int(m.group(2)), int(m.group(3))))
    latest = max(dates) if dates else None
    date_score = latest[0] * 10000 + latest[1] * 100 + latest[2] if latest else 0
    weeks = [int(w) for w in _WEEK_NO.findall(stem)]
    week_score = max(weeks) if weeks else 0
    return date_score, week_score


def _prefer_newest(rows):
    """同一目录、同一版本 key 只保留最新一份，其余标记为旧版本。"""
    groups = {}
    for row in rows:
        group_key = (row['folder'], row['sub_folder'], version_key(row['file_name']))
        groups.setdefault(group_key, []).append(row)
    superseded = 0
    for members in groups.values():
        if len(members) < 2:
            members[0]['selected'] = True
            members[0]['duplicate_of'] = ''
            continue
        supported = [m for m in members if m['supported']]
        pool = supported or members
        winner = max(pool, key=lambda m: (recency_key(m['file_name']), m['mtime'], m['size']))
        for member in members:
            member['selected'] = member is winner
            member['duplicate_of'] = '' if member is winner else winner['file_name']
            if member is not winner:
                superseded += 1
    return superseded


def get_sources():
    """返回 [(label, path, max_depth)]；max_depth=None 表示递归。"""
    from services import onedrive
    sources = []
    root = onedrive.get_local_root()
    main = get_source_config().get('effective') or ''
    if main and os.path.isdir(main):
        sources.append(('工作目录', main, None))
    for extra in (os.environ.get('KB_WORKSPACE_ROOTS') or '').split(os.pathsep):
        extra = extra.strip()
        if extra and os.path.isdir(extra):
            sources.append((os.path.basename(extra.rstrip('\\/')), extra, None))
    # OneDrive 根目录下的散装文件（只扫一层，跳过系统/同步文件夹）
    if root and os.path.isdir(root):
        sources.append(('根目录文件', root, 1))
    return sources


def _skip_dir(name):
    low = name.lower()
    return name.startswith('.') or name.startswith('~') or low in SKIP_DIR_NAMES


def _skip_file(name):
    low = name.lower()
    return name.startswith('~$') or name.startswith('.') or low in ('desktop.ini', 'thumbs.db')


def _collect(sources):
    """按 (label, root, max_depth) 走目录并生成行（未附加索引状态）。"""
    rows = []
    seen = set()
    for label, root, max_depth in sources:
        root_depth = root.rstrip('\\/').count(os.sep)
        for dirpath, dirnames, filenames in os.walk(root):
            depth = dirpath.rstrip('\\/').count(os.sep) - root_depth
            if max_depth is not None and depth >= max_depth:
                dirnames[:] = []
            else:
                dirnames[:] = [d for d in dirnames if not _skip_dir(d)]
            for name in filenames:
                if _skip_file(name):
                    continue
                ext = os.path.splitext(name)[1].lower()
                path = os.path.join(dirpath, name)
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                key = (name.lower(), st.st_size)
                if key in seen:
                    continue
                seen.add(key)
                rows.append({
                    'file_name': name,
                    'path': path,
                    'relative_path': os.path.relpath(path, root),
                    'folder': label,
                    'sub_folder': os.path.relpath(dirpath, root) if depth else '',
                    'doc_id': doc_id_for(path),
                    'size': st.st_size,
                    'mtime': int(st.st_mtime),
                    'supported': ext in SUPPORTED_EXT,
                })
    return rows


def _annotate(rows):
    """附加索引状态并按版本归并，同一份文档只保留最新一版。

    目录源里的文件会被外部更新（OneDrive 同步、同事改周报），doc_id 由路径生成
    不会变，只靠 chunks>0 判断会把旧内容一直留在库里。这里用入库时的 mtime/size
    对比当前文件，标记 stale，交给导入流程重建。
    """
    from routes.knowledge_base import (_indexed_chunks_by_doc, _indexed_file_meta,
                                       _get_db)
    indexed = _indexed_chunks_by_doc(1)
    meta = _indexed_file_meta(1)
    backfill = []
    for row in rows:
        chunks = int(indexed.get(row['doc_id'], 0))
        row['chunks'] = chunks
        row['indexed'] = chunks > 0
        row['stale'] = False
        if chunks <= 0:
            continue
        saved_mtime, saved_size = meta.get(row['doc_id'], (0, 0))
        if not saved_mtime and not saved_size:
            # 老库没有指纹：先回填当前值，避免升级后第一次扫描就全量重建
            backfill.append((row['mtime'], row['size'], row['doc_id']))
        elif saved_mtime != row['mtime'] or saved_size != row['size']:
            row['stale'] = True
    if backfill:
        try:
            conn = _get_db()
            try:
                conn.executemany('UPDATE knowledge_docs SET file_mtime=?, file_size=? '
                                 'WHERE doc_id=?', backfill)
                conn.commit()
            finally:
                conn.close()
        except Exception as exc:
            logger.warning('回填文件指纹失败: %s', exc)
    superseded = _prefer_newest(rows)
    rows.sort(key=lambda r: (r['folder'], r['sub_folder'].lower(), r['file_name'].lower()))
    return superseded


def scan_path(root, label='', force=False, ttl=600):
    """扫描单个目录（多目录数据源用），缓存按目录路径隔离。"""
    root = os.path.abspath((root or '').strip())
    key = os.path.normcase(root)
    now = time.time()
    with _SCAN_LOCK:
        cached = _SCAN_CACHES.get(key)
        if cached and not force and cached['rows'] and now - cached['at'] < ttl:
            return cached['rows'], cached['sources']
    sources = [(label or os.path.basename(root.rstrip('\\/')) or '目录', root, None)]
    rows = _collect(sources)
    superseded = _annotate(rows)
    with _SCAN_LOCK:
        _SCAN_CACHES[key] = {'at': now, 'rows': rows, 'sources': sources,
                             'superseded': superseded}
    return rows, sources


def scan(force=False, ttl=600):
    """扫描数据源，返回文件行列表（含 index 状态）。"""
    now = time.time()
    with _SCAN_LOCK:
        if not force and _SCAN_CACHE['rows'] and now - _SCAN_CACHE['at'] < ttl:
            return _SCAN_CACHE['rows'], _SCAN_CACHE['sources']

    sources = get_sources()
    rows = _collect(sources)
    superseded = _annotate(rows)
    with _SCAN_LOCK:
        _SCAN_CACHE.update({'at': now, 'rows': rows, 'sources': sources,
                            'superseded': superseded})
    return rows, sources


def invalidate(root=None):
    with _SCAN_LOCK:
        if root:
            key = os.path.normcase(os.path.abspath(root))
            _SCAN_CACHES.pop(key, None)
        else:
            _SCAN_CACHES.clear()
        _SCAN_CACHE['at'] = 0.0
        _SCAN_CACHE['rows'] = []


def summary(rows):
    supported = [r for r in rows if r['supported'] and r.get('selected', True)]
    folders = {}
    for row in supported:
        key = row['folder'] if not row['sub_folder'] else '%s / %s' % (
            row['folder'], row['sub_folder'].split(os.sep)[0])
        item = folders.setdefault(key, {'folder': key, 'total': 0, 'indexed': 0})
        item['total'] += 1
        if row['indexed']:
            item['indexed'] += 1
    return {
        'total_files': len(rows),
        'supported': len(supported),
        'indexed': sum(1 for r in supported if r['indexed']),
        'missing': sum(1 for r in supported if not r['indexed']),
        'stale': sum(1 for r in supported if r.get('stale')),
        'total_size': sum(r['size'] for r in supported),
        'superseded': sum(1 for r in rows if not r.get('selected', True)),
        'folders': sorted(folders.values(), key=lambda x: -x['total']),
    }


def _persist(payload, source_id=0):
    try:
        path = _job_file(source_id)
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception as exc:  # 进度写盘失败不应中断导入
        logger.warning('写入导入进度失败: %s', exc)


def job_state(source_id=0):
    with _JOB_LOCK:
        state = dict(_JOBS.get(source_id) or _blank_job())
    state['failed'] = list(state.get('failed') or [])[-20:]
    return state


def _set(source_id=0, **kwargs):
    with _JOB_LOCK:
        job = _JOBS.setdefault(source_id, _blank_job())
        job.update(kwargs)
        payload = dict(job)
    payload['failed'] = list(payload.get('failed') or [])[-50:]
    _persist(payload, source_id)


def _source_id_for(root, source_id=0):
    """把目录映射到数据源 id；旧接口没传时按路径匹配，实在找不到再退回第一个目录源。"""
    from services import kb_sources
    try:
        if source_id:
            return source_id
        root_norm = os.path.normcase(os.path.abspath(root))
        for src in kb_sources.dir_sources(1):
            path = (src.get('config') or {}).get('path') or ''
            if path and os.path.normcase(os.path.abspath(path)) == root_norm:
                return src['id']
        first = kb_sources.dir_source(1)
        return first['id'] if first else 0
    except Exception as exc:
        logger.warning('解析目录数据源 id 失败: %s', exc)
        return source_id or 0


def _worker(source_id, rows, folder_filter):
    targets = [r for r in rows
               if r['supported'] and r.get('selected', True)
               and (not r['indexed'] or r.get('stale'))
               and (not folder_filter or folder_filter in r['folder'] + '/' + r['sub_folder'])]
    if not targets:
        _set(source_id, status='finished', total=0, done=0, current='',
             finished_at=time.time(), duration=0)
        return
    from routes.knowledge_base import _extract_local_file, _get_db
    from services.ai.knowledge_base import get_knowledge_base

    kb = get_knowledge_base(1)
    started = time.time()
    _set(source_id, status='running', total=len(targets), done=0, skipped=0, failed=[],
         current='', started_at=started, finished_at=None, duration=0)

    # 已经被索引的旧版本（同目录同名只保留最新）从向量库移除，避免问答召回旧版
    stale = [r for r in rows if not r.get('selected', True) and r.get('indexed')]
    for row in stale:
        try:
            kb.delete_document(row['doc_id'])
            row['indexed'] = False
            row['chunks'] = 0
            logger.info('移除旧版本索引: %s', row['relative_path'])
        except Exception as exc:
            logger.warning('移除旧版本索引失败 %s: %s', row['relative_path'], exc)
    failed = []
    done = 0
    stop = _STOPS.setdefault(source_id, threading.Event())
    # 已索引的文件也统一归档到 D 盘（只补拷一次，目录源才做）
    if source_id:
        for row in rows:
            if not row.get('indexed'):
                continue
            try:
                from services import kb_sources as _ks
                arch = _ks.archive_copy(source_id, row['path'], row.get('relative_path'))
                if arch and arch != row['path']:
                    conn = _get_db()
                    try:
                        conn.cursor().execute('UPDATE knowledge_docs SET file_path=? WHERE doc_id=?',
                                              (arch, row['doc_id']))
                        conn.commit()
                    finally:
                        conn.close()
            except Exception as exc:
                logger.warning('归档已索引文件失败 %s: %s', row['file_name'], exc)
    for row in targets:
        if stop.is_set():
            _set(source_id, status='stopped', done=done, failed=failed, current='',
                 duration=round(time.time() - started, 1))
            return
        _set(source_id, current=row['file_name'])
        path = row['path']
        doc_id = row['doc_id']
        try:
            content = _extract_local_file(path)
            if not content or not content.strip():
                raise ValueError('内容为空')
            if row.get('stale'):
                # 文件被外部更新过：先清掉旧 chunks，再写新内容，避免残留旧片段
                try:
                    kb.delete_document(doc_id)
                    row['chunks'] = 0
                    logger.info('文件已更新，重建索引: %s', row['relative_path'])
                except Exception as exc:
                    logger.warning('清理旧索引失败 %s: %s', row['relative_path'], exc)
            title = os.path.splitext(row['file_name'])[0]
            archived = path
            if source_id:
                try:
                    from services import kb_sources as _ks
                    archived = _ks.archive_copy(source_id, path, row.get('relative_path'))
                except Exception as exc:
                    logger.warning('归档文件失败 %s: %s', row['file_name'], exc)
            meta = {'source_folder': row['folder'], 'source_path': archived,
                    'source_type': 'dir'}
            if source_id:
                meta['source_id'] = source_id
            if not kb.add_document(doc_id, title, content, metadata=meta, replace_same_title=False):
                raise ValueError('建立索引失败')
            conn = _get_db()
            try:
                cur = conn.cursor()
                cur.execute('SELECT 1 FROM knowledge_docs WHERE doc_id=?', (doc_id,))
                if cur.fetchone():
                    cur.execute('UPDATE knowledge_docs SET title=?, file_path=?, file_name=?, '
                                'file_mtime=?, file_size=?, updated_at=? WHERE doc_id=?',
                                (title, archived, row['file_name'], row.get('mtime') or 0,
                                 row.get('size') or 0, datetime.now(), doc_id))
                else:
                    cur.execute('INSERT INTO knowledge_docs (doc_id, user_id, title, file_path, file_name, '
                                'file_mtime, file_size) '
                                'VALUES (?,?,?,?,?,?,?)',
                                (doc_id, 1, title, archived, row['file_name'],
                                 row.get('mtime') or 0, row.get('size') or 0))
                conn.commit()
            finally:
                conn.close()
            done += 1
            row['indexed'] = True
            row['chunks'] = max(1, int(row.get('chunks') or 0))
        except Exception as exc:
            logger.warning('工作目录文件入库失败 %s: %s', row['file_name'], exc)
            failed.append({'file': row['relative_path'],
                           'error': friendly_import_error(exc, row.get('path'))})
            if len(failed) > 40:
                failed = failed[-40:]
        _set(source_id, done=done, failed=failed, duration=round(time.time() - started, 1))
        time.sleep(0.2)  # 让出 CPU，避免批量导入把在线问答饿死
    invalidate(next((r['root'] for r in rows if r.get('root')), None))
    _set(source_id, status='finished', done=done, failed=failed, current='',
         finished_at=time.time(), duration=round(time.time() - started, 1))


def _run_worker(source_id, rows, folder_filter, root=''):
    """多目录导入共用一把写锁：排队执行，避免并发写向量库。

    rows 为 None 时在后台线程里先扫目录（force 重扫），POST 立即返回不再等扫盘。
    """
    with _IMPORT_LOCK:
        if rows is None:
            root = root or ''
            _set(source_id, status='queued', current='正在扫描目录…')
            rows, _sources = scan_path(root, force=True)
            for row in rows:
                row['root'] = root
        _worker(source_id, rows, folder_filter)


def start_index(source_id=0, root=None, folder_filter=''):
    """启动后台导入；同一目录已运行则直接返回当前状态。"""
    job = job_state(source_id)
    with _JOB_LOCK:
        thread = _THREADS.get(source_id)
        if job['status'] in ('running', 'queued') and thread and thread.is_alive():
            return {'started': False, 'state': job}
    if root is None:
        root = get_source_config().get('effective') or ''
    root = os.path.abspath(root) if root else ''
    if not root or not os.path.isdir(root):
        return {'started': False, 'state': job, 'error': '目录不存在或不可访问：%s' % root}
    _STOPS.setdefault(source_id, threading.Event()).clear()
    _set(source_id, status='queued', total=0, done=0, failed=[], current='正在扫描目录…',
         started_at=None, finished_at=None, duration=0)
    thread = threading.Thread(target=_run_worker, args=(source_id, None, folder_filter, root),
                              name='kb-workspace-index-%s' % source_id, daemon=True)
    _THREADS[source_id] = thread
    thread.start()
    return {'started': True, 'state': job_state(source_id)}


def stop_index(source_id=0):
    _STOPS.setdefault(source_id, threading.Event()).set()
    return job_state(source_id)


def stop_all():
    for sid in list(_THREADS.keys()):
        _STOPS.setdefault(sid, threading.Event()).set()


_load_state()
