# -*- coding: utf-8 -*-
"""项目快照域（V10.0 P4 拆分自 services/project_assistant.py）。

职责：路径与配置、项目列表/解析、快照读写、模块与标签索引、快照构建。
行为与原 project_assistant 完全一致，只是搬到独立模块；
原来 `services.project_assistant` 里的同名函数全部从这里重新导出，旧调用方无需改动。
"""
import os
import json
import time
import hashlib
import logging
import datetime
import ttl_cache
from collections import defaultdict, Counter

from excel_analyzers import _analyze_issue_sheet, _match_severity_level
from services import jira_client as jc
from services.project_status_sync import enqueue_sync
from services.snapshot_contract import assert_snapshot
from services.health_score import health_score as compute_health_score
from services.cr_status_summary import (
    build_module_summary, _is_resolved, _SEV_RANK, _issue_num, is_bug_issue,
)

logger = logging.getLogger(__name__)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, 'data')
CACHE_DIR = os.path.join(DATA_DIR, 'project_cache')
UPLOAD_DIR = os.path.join(ROOT, 'uploads')

# 快照缓存有效期（秒）：12 小时内重复打开同一项目直接复用，不重新拉全量
SNAP_TTL = 12 * 3600
# 项目列表缓存有效期（秒）
PROJECTS_TTL = 24 * 3600
# 每个项目保留最近几份快照 CSV（更早的、且无快照引用的会被回收）
CSV_KEEP_VERSIONS = 3
# 快照生成器（jira_client.issues_to_rows）写出的 CSV 表头，用来区分「我们自己生成的」
# 与「用户上传的 Jira/Excel 导出」，回收时只动前者。历史文件是 v10.3.1 的 11 列，
# 新版本多了 Issue Type / Priority，两种表头都认。
_LEGACY_CSV_HEADER = ('Issue key,Summary,Status,Assignee,Component/s,Labels,Created,Resolved,'
                      'Fix Version/s,Custom field (Severity),Custom field (Closed Date)')
CSV_SNAPSHOT_HEADERS = {','.join(jc.CSV_HEADERS), _LEGACY_CSV_HEADER}

_SEV_CN = {'blocker': 'Blocker', 'critical': 'Critical', 'major': 'Major',
           'minor': 'Minor', 'trivial': 'Trivial', '': '未知'}




# ============================ 路径与配置 ============================
def _ensure_dirs():
    os.makedirs(CACHE_DIR, exist_ok=True)
    os.makedirs(UPLOAD_DIR, exist_ok=True)


def _client():
    cfg = jc.load_config(DATA_DIR)
    if not cfg.get('base_url') or not cfg.get('token'):
        raise RuntimeError('尚未配置 eDart/Jira 连接：请先在「CR 问题分析」页点击'
                           '「从 eDart / Jira 直连拉取」填写站点地址并保存 Token')
    return jc.client_from_config(cfg), cfg


def _snap_path(project_key):
    safe = ''.join(ch for ch in project_key.upper() if ch.isalnum() or ch in '_-')
    return os.path.join(CACHE_DIR, f'{safe}.json')


def _projects_cache_path():
    return os.path.join(CACHE_DIR, '_projects.json')


# ============================ 项目列表 / 解析 ============================
def list_projects(force=False):
    """返回当前凭据可访问的项目列表 [{key,name,projectTypeKey}]，带 24h 文件缓存。"""
    cache = _projects_cache_path()
    if not force and os.path.exists(cache):
        try:
            with open(cache, 'r', encoding='utf-8') as f:
                obj = json.load(f)
            if time.time() - obj.get('ts', 0) < PROJECTS_TTL and obj.get('projects'):
                return obj['projects']
        except Exception as e:
            logger.debug('忽略异常: %s', e)
    client, _ = _client()
    projects = client.list_projects()
    _ensure_dirs()
    try:
        with open(cache, 'w', encoding='utf-8') as f:
            json.dump({'ts': time.time(), 'projects': projects}, f,
                      ensure_ascii=False, indent=2)
    except Exception:
        logger.warning('项目列表缓存写入失败', exc_info=True)
    return projects


def list_snapshot_summaries():
    """扫描本地快照目录，返回已同步项目的摘要（只读磁盘，不请求 Jira）。

    字段与 /api/project/overview 完全一致，健康分算法收敛在这里，
    页面接口与 Agent 工具共用同一份口径，避免两边各算一遍导致漂移。
    """
    try:
        names = sorted(os.listdir(CACHE_DIR))
    except OSError:
        return []

    out = []
    for name in names:
        if not name.endswith('.json') or name.startswith('_'):
            continue
        path = os.path.join(CACHE_DIR, name)
        try:
            with open(path, 'r', encoding='utf-8') as f:
                snap = json.load(f)
        except Exception:
            logger.warning('快照摘要读取失败: %s', path, exc_info=True)
            continue
        if not isinstance(snap, dict) or not snap.get('project_key'):
            continue
        stats = snap.get('stats') or {}
        total = snap.get('total') or stats.get('total') or 0
        unresolved = stats.get('unresolved') or 0
        bc = stats.get('bc_unresolved') or 0
        fail = stats.get('fail') or 0
        pass_modules = stats.get('pass') or 0
        total_modules = fail + pass_modules
        # 健康分唯一口径：services/health_score.py（含 blocker 扣分）。
        # 此处过去自带一套近似公式（无阈值、无 blocker），与详情页/AI 报告不一致。
        score, _detail = compute_health_score(snap)
        out.append({
            'key': snap.get('project_key'),
            'name': snap.get('project_name') or '',
            'total': total,
            'unresolved': unresolved,
            'bc_unresolved': bc,
            'fail_modules': fail,
            'pass_modules': pass_modules,
            'modules': total_modules,
            'resolve_rate': round((total - unresolved) / total * 100, 1) if total else 0,
            'pass_rate': round(pass_modules / total_modules * 100, 1) if total_modules else 0,
            'generated_at': snap.get('generated_at') or '',
            'age_hours': snapshot_age_hours(snap),
            'health_score': score,
            'health_status': 'good' if score >= 80 else ('warning' if score >= 60 else 'danger'),
            'source_base_url': snap.get('source_base_url') or '',
        })

    out.sort(key=lambda x: x['health_score'])
    return out


def resolve_project(text, projects=None):
    client, _ = _client()
    if projects is None:
        projects = list_projects()
    return client.resolve_project(text, projects)


def _normalize_project_key(key):
    key = str(key or '').strip().upper()
    if not key:
        return ''
    if not key.startswith('EK'):
        key = 'EK' + key
    return key


def list_project_choices():
    """本地已同步项目清单（只读快照目录，不请求 Jira）。"""
    rows = list_snapshot_summaries()
    out = []
    for row in rows:
        key = str(row.get('key') or '').strip()
        if not key:
            continue
        out.append({'key': key, 'name': str(row.get('name') or '').strip()})
    return out


def resolve_project_context(text='', explicit_key='', recent_key=''):
    """按「文本显式项目 → 请求上下文 → 最近项目」解析项目，绝不默认 EKSANTOS。

    返回 dict：key / name / source / candidates。
    key 为空表示无法确定，调用方必须让用户选择，不能猜测。
    """
    choices = list_project_choices()
    by_key = {str(c['key']).upper(): c for c in choices}

    def _valid(key):
        key = _normalize_project_key(key)
        return key if key in by_key else ''

    # 1) 文本里显式点名的项目，最长别名优先，避免 PASHA 命中 PASHALOC。
    matched = []
    text_lower = str(text or '').lower()
    for choice in choices:
        key = str(choice['key']).upper()
        aliases = {key.lower(), key[2:].lower() if key.startswith('EK') else key.lower()}
        name = str(choice.get('name') or '').strip().lower()
        if name:
            aliases.add(name)
        for alias in aliases:
            if alias and alias in text_lower:
                matched.append((len(alias), choice, alias))
                break
    if matched:
        matched.sort(key=lambda item: (-item[0], item[2]))
        best = matched[0][1]
        return {'key': best['key'], 'name': best.get('name') or best['key'],
                'source': 'text', 'candidates': choices}

    # 2) 请求携带的当前项目；3) 会话最近项目。
    for source, candidate in (('request', explicit_key), ('recent', recent_key)):
        key = _valid(candidate)
        if key:
            choice = by_key[key]
            return {'key': key, 'name': choice.get('name') or key,
                    'source': source, 'candidates': choices}

    return {'key': '', 'name': '', 'source': 'none', 'candidates': choices}


# ============================ 快照读写 ============================
@ttl_cache.ttl_cache(ttl_seconds=10, key_prefix='pa_snapshot')
def load_snapshot(project_key):
    p = _snap_path(project_key)
    if not os.path.exists(p):
        return None
    try:
        with open(p, 'r', encoding='utf-8') as f:
            snap = json.load(f)
    except Exception:
        logger.warning('快照读取失败: %s', p, exc_info=True)
        return None
    if isinstance(snap, dict) and not snap.get('health'):
        # 老快照没有 health 字段：读的时候用唯一算法补上，
        # 前端环形图直接读它，不再自己算第四套分数。
        score, detail = compute_health_score(snap)
        snap['health'] = {
            'score': score,
            'label': '健康' if score >= 80 else ('关注' if score >= 60 else '风险'),
            'blocker_count': detail['blocker_count'],
            'detail': detail,
        }
    return snap


def _save_snapshot(snap):
    # 落盘前过契约：结构不对的快照直接抛错，宁可本次失败也不覆盖上一份好数据
    assert_snapshot(snap, target='项目快照 %s' % snap.get('project_key'))
    _ensure_dirs()
    prev_id = ''
    prev_path = _snap_path(snap['project_key'])
    if os.path.exists(prev_path):
        try:
            with open(prev_path, 'r', encoding='utf-8') as f:
                prev_id = (json.load(f) or {}).get('csv_file_id') or ''
        except Exception:
            prev_id = ''
    with open(prev_path, 'w', encoding='utf-8') as f:
        json.dump(snap, f, ensure_ascii=False)
    # 回收上一份快照独占的 CSV：每次重建都会生成新文件，不回收会一直堆在 uploads/
    _drop_orphan_csv(prev_id, snap.get('csv_file_id'))
    register_snapshot_csv(snap.get('csv_file_id'), snap.get('project_key'))
    _prune_project_csvs(snap.get('project_key'))
    # 每日历史归档（P3）：旁路能力，失败只记日志，不影响主快照
    try:
        from services.snapshot_history import archive_snapshot
        archive_snapshot(snap)
    except Exception:
        logger.warning('快照历史归档失败: %s', snap.get('project_key'), exc_info=True)
    # 保存后失效缓存
    ttl_cache.invalidate(f"pa_snapshot:load_snapshot:('{snap['project_key']}',)")


def _drop_orphan_csv(old_id, new_id):
    """删除上一份快照独占的 CSV。只动「曾经被快照引用过、且现在没有快照引用」的文件，
    用户自己上传的 excel_*.csv 不在这个集合里，不会被误删。"""
    if not old_id or old_id == new_id:
        return
    path = os.path.join(UPLOAD_DIR, f'excel_{old_id}.csv')
    if not os.path.exists(path):
        return
    for name in os.listdir(CACHE_DIR):
        if not name.endswith('.json') or name.startswith('_'):
            continue
        try:
            with open(os.path.join(CACHE_DIR, name), 'r', encoding='utf-8') as f:
                if (json.load(f) or {}).get('csv_file_id') == old_id:
                    return
        except Exception:
            continue
    try:
        os.remove(path)
        logger.info('已回收上一份快照 CSV: %s', os.path.basename(path))
    except OSError as e:
        logger.warning('回收快照 CSV 失败 %s: %s', path, e)


def apply_priority_fallback(all_issues, priority_map):
    """Severity 为空时用 Priority 兜底（eDart 的 Severity 是自定义字段，历史数据有空洞）。

    只补缺失、不覆盖已有 severity；补过的条目记 severity_raw / severity_source 便于审计。
    返回补上的条数。
    """
    count = 0
    for it in all_issues:
        raw = str(it.get('severity') or '').strip()
        it['severity_raw'] = raw
        if _match_severity_level(raw):
            continue
        lvl = _match_severity_level(priority_map.get(it.get('issue_id')) or '')
        if lvl:
            it['severity'] = lvl
            it['severity_source'] = 'priority'
            count += 1
    return count


def _csv_manifest_path():    return os.path.join(os.path.dirname(CACHE_DIR), 'pa_csv_manifest.json')


def _load_csv_manifest():
    try:
        with open(_csv_manifest_path(), 'r', encoding='utf-8') as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_csv_manifest(data):
    p = _csv_manifest_path()
    try:
        tmp = p + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        os.replace(tmp, p)
    except Exception:
        logger.warning('写入 CSV 台账失败', exc_info=True)


def _referenced_csv_ids():
    ids = set()
    try:
        names = os.listdir(CACHE_DIR)
    except OSError:
        return ids
    for name in names:
        if not name.endswith('.json') or name.startswith('_'):
            continue
        try:
            with open(os.path.join(CACHE_DIR, name), 'r', encoding='utf-8') as f:
                fid = (json.load(f) or {}).get('csv_file_id')
                if fid:
                    ids.add(fid)
        except Exception:
            continue
    return ids


def register_snapshot_csv(file_id, project_key, keep=CSV_KEEP_VERSIONS):
    """登记本次快照的 CSV，并按「每项目保留最近 N 份」淘汰更早的。

    只淘汰台账里登记过、且当前没有任何快照引用的文件——台账只在
    build_project_snapshot 里写入，所以用户自己上传的 excel_*.csv 永远不会进来。
    """
    if not file_id:
        return
    try:
        manifest = _load_csv_manifest()
        manifest[file_id] = {'key': project_key, 'ts': time.time(),
                             'size': os.path.getsize(os.path.join(UPLOAD_DIR, f'excel_{file_id}.csv'))
                             if os.path.exists(os.path.join(UPLOAD_DIR, f'excel_{file_id}.csv')) else 0}
        refs = _referenced_csv_ids()
        by_project = {}
        for fid, meta in manifest.items():
            by_project.setdefault(meta.get('key') or '', []).append((fid, meta))
        for key, entries in by_project.items():
            entries.sort(key=lambda kv: kv[1].get('ts') or 0, reverse=True)
            for fid, meta in entries[keep:]:
                if fid in refs:
                    continue
                path = os.path.join(UPLOAD_DIR, f'excel_{fid}.csv')
                if os.path.exists(path):
                    try:
                        os.remove(path)
                        logger.info('按保留策略回收快照 CSV: %s', os.path.basename(path))
                    except OSError as e:
                        logger.warning('回收快照 CSV 失败 %s: %s', path, e)
                        continue
                manifest.pop(fid, None)
        _save_csv_manifest(manifest)
    except Exception:
        logger.warning('快照 CSV 台账处理失败', exc_info=True)


def _prune_project_csvs(project_key, keep=CSV_KEEP_VERSIONS):
    """按项目把历史快照 CSV 收敛到最近 keep 份。

    只认「表头与快照生成器完全一致、且首行 Issue key 前缀等于该项目」的文件，
    用户上传的 Jira/Excel 导出（表头不同）不会被触碰；仍被快照引用的文件保留。
    """
    if not project_key:
        return 0
    refs = _referenced_csv_ids()
    manifest = _load_csv_manifest()
    try:
        names = os.listdir(UPLOAD_DIR)
    except OSError:
        return 0
    found = []
    for name in names:
        if not name.startswith('excel_') or not name.endswith('.csv'):
            continue
        path = os.path.join(UPLOAD_DIR, name)
        try:
            with open(path, 'r', encoding='utf-8', errors='strict') as f:
                header = f.readline().strip().lstrip('\ufeff')
                first = f.readline()
        except Exception:
            continue
        if header not in CSV_SNAPSHOT_HEADERS:
            continue
        prefix = first.split('-')[0].strip() if first and '-' in first else ''
        if prefix != project_key:
            continue
        found.append((os.path.getmtime(path), path, name[6:-4]))
    found.sort(reverse=True)
    removed = 0
    for _, path, fid in found[keep:]:
        if fid in refs:
            continue
        try:
            os.remove(path)
            manifest.pop(fid, None)
            removed += 1
            logger.info('按保留策略回收快照 CSV: %s', os.path.basename(path))
        except OSError as e:
            logger.warning('回收快照 CSV 失败 %s: %s', path, e)
    if removed:
        _save_csv_manifest(manifest)
    return removed


def snapshot_age_hours(snap):
    if not snap or not snap.get('built_ts'):
        return None
    return round((time.time() - snap['built_ts']) / 3600, 1)


# ============================ 结构化聚合（口径同 cr_status_summary） ============================
def structure_modules(all_issues, top_n=5):
    """与 build_module_summary 完全一致的 FAIL/BC 口径，额外产出前端需要的结构化模块表
    与全量未解决 BC 清单。"""
    mods = defaultdict(lambda: {'total': 0, 'unresolved': 0, 'bc': 0,
                                'b': 0, 'c': 0, 'open_bc': []})
    unresolved_bc = []
    for it in all_issues:
        status = str(it.get('status') or '')
        sev_raw = str(it.get('severity') or '')
        sev = _match_severity_level(sev_raw) or ''
        resolved = _is_resolved(status)
        module = (str(it.get('module') or '').strip() or '(未分类)')
        m = mods[module]
        m['total'] += 1
        rec = {
            'id': (it.get('issue_id') or it.get('id') or it.get('key')
                   or it.get('Issue key') or '').strip(),
            'title': it.get('title', ''), 'module': module,
            'sev': sev, 'sev_raw': sev_raw, 'status': status,
            'developer': it.get('developer', ''), 'labels': it.get('labels', ''),
            'num': _issue_num(it.get('id', '')),
            'created': it.get('create_date') or it.get('created') or '',  # 老化预警需要
            'updated': it.get('update_date') or it.get('updated') or '',   # 老化预警需要
        }
        if not resolved:
            m['unresolved'] += 1
            if sev in ('blocker', 'critical'):
                m['bc'] += 1
                if sev == 'blocker':
                    m['b'] += 1
                else:
                    m['c'] += 1
                m['open_bc'].append(rec)
                unresolved_bc.append(rec)

    modules = []
    for name, d in mods.items():
        d['open_bc'].sort(key=lambda x: (_SEV_RANK.get(x['sev'], 5), -x['num']))
        modules.append({
            'module': name, 'fail': d['bc'] > 0,
            'total': d['total'], 'unresolved': d['unresolved'],
            'bc': d['bc'], 'b': d['b'], 'c': d['c'],
            'open_bc_count': len(d['open_bc']),
            'top_list': d['open_bc'][:top_n],
        })
    modules.sort(key=lambda x: (0 if x['fail'] else 1, -x['bc'],
                                -x['unresolved'], x['module']))
    unresolved_bc.sort(key=lambda x: (_SEV_RANK.get(x['sev'], 5), -x['num']))
    return modules, unresolved_bc


# ============================ 标签索引（确定性标签检索，覆盖全量问题） ============================
import re as _re

def _norm_label_key(s):
    """归一化标签名：去空白/分隔符并转小写，用于匹配"""
    return _re.sub(r'[\s_\-./\\]+', '', (s or '').strip().lower())


def _split_label_tokens(s):
    """把标签名按分隔符拆成小写词元，用于相似度"""
    return [t for t in _re.split(r'[\s_\-./\\:]+', (s or '').lower()) if t]


def _issue_sev_level(it):
    """从问题记录取归一化严重度（兼容 all_issues 的 severity 与 unresolved_bc 的 sev）"""
    raw = str(it.get('sev') or it.get('severity') or '')
    return _match_severity_level(raw) or ''


def build_label_index(all_issues, cap=300):
    """从（全量）问题列表构建标签索引，覆盖所有状态，不只未解决 BC。

    返回 dict: label -> {
        total,             # 该标签下所有问题数
        unresolved,        # 未解决问题数
        bc_unresolved,     # 未解决中 Blocker/Critical 数
        ids,               # 全部问题 ID（最多 cap 个）
        unresolved_ids,    # 未解决问题 ID（最多 cap 个）
    }
    """
    idx = {}
    for it in all_issues or []:
        labels = it.get('labels', '')
        if isinstance(labels, (list, tuple)):
            lst = [str(l).strip() for l in labels if str(l).strip()]
        else:
            t = str(labels or '').strip()
            lst = [x.strip() for x in _re.split(r'[,，;；\s]+', t) if x.strip()] if t else []
        if not lst:
            continue
        iid = (it.get('issue_id') or it.get('id') or it.get('key')
               or it.get('Issue key') or '').strip()
        status = str(it.get('status') or '')
        resolved = _is_resolved(status)
        sev = _issue_sev_level(it)
        for lb in lst:
            e = idx.setdefault(lb, {'total': 0, 'unresolved': 0,
                                    'bc_unresolved': 0, 'ids': [],
                                    'unresolved_ids': []})
            e['total'] += 1
            if iid:
                e['ids'].append(iid)
            if not resolved:
                e['unresolved'] += 1
                if sev in ('blocker', 'critical'):
                    e['bc_unresolved'] += 1
                if iid:
                    e['unresolved_ids'].append(iid)
    for e in idx.values():
        e['ids'] = e['ids'][:cap]
        e['unresolved_ids'] = e['unresolved_ids'][:cap]
    return idx


def get_label_index(snap):
    """返回快照的标签索引；旧快照没有时，从未解决 BC 兜底构建（覆盖不全，仅供过渡）。"""
    li = snap.get('label_index')
    if li:
        return li
    return build_label_index(snap.get('unresolved_bc', []) or [])


def find_labels_in_question(q, li):
    """从问题文本中确定性匹配已知标签（归一化后子串匹配），返回命中的标签名列表。"""
    if not li:
        return []
    qn = _norm_label_key(q)
    if not qn:
        return []
    matches = []
    for lb in li:
        ln = _norm_label_key(lb)
        if ln and ln in qn:
            matches.append(lb)
    return matches


def extract_label_keywords(q):
    """从问题文本提取用户显式给出的标签名（含下划线/连字符的候选），用于报"未找到"。"""
    qs = q or ''
    toks = _re.findall(r'[A-Za-z0-9][A-Za-z0-9_\-./\\]{1,60}', qs)
    return [t for t in toks if '_' in t or '-' in t]


def close_labels(name, li, limit=8):
    """对未命中的标签，按词元重合度给出最接近的已知标签建议。"""
    if not li:
        return []
    want = set(_split_label_tokens(name))
    if not want:
        return []
    scored = []
    for lb in li:
        have = set(_split_label_tokens(lb))
        inter = len(want & have)
        # 归一化子串也算加分（如 blocker 命中 santos_CF_Blocker）
        bonus = 1 if _norm_label_key(lb) in _norm_label_key(name) \
                  or _norm_label_key(name) in _norm_label_key(lb) else 0
        s = inter + bonus
        if s > 0:
            scored.append((s, lb))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [lb for _, lb in scored[:limit]]


# ============================ 构建快照（拉取 -> 分析） ============================
def _sync_knowledge_base_async(snap):
    """把快照交给知识库后台队列：仅入队，不阻塞快照生成。"""
    if enqueue_sync(snap, user_id=1):
        logger.info('快照已加入知识库同步队列: %s', snap.get('project_key'))
    else:
        logger.warning('快照入队失败，跳过知识库同步: %s', snap.get('project_key'))


def build_project_snapshot(project_text, on_progress=None, force=False):
    """全流程：解析项目 -> 拉全量 CR -> 落 CSV -> CR 分析 -> 组装并缓存快照。"""
    def _p(pct, msg):
        if on_progress:
            try:
                on_progress(pct, msg)
            except Exception as e:
                logger.debug('忽略异常: %s', e)

    client, cfg = _client()

    _p(4, '正在获取项目列表...')
    projects = client.list_projects()
    proj, cands = client.resolve_project(project_text, projects)
    if proj is None:
        if cands:
            names = '、'.join(f"{c['key']}({c['name']})" for c in cands[:8])
            raise RuntimeError(f'匹配到多个项目：{names}，请输入更精确的 Project Key')
        raise RuntimeError(f'未找到与「{project_text}」匹配的项目，请检查 Project Key 或项目名称')
    key, name = proj['key'], proj['name']

    if not force:
        old = load_snapshot(key)
        if old and (time.time() - old.get('built_ts', 0)) < SNAP_TTL:
            old['_cached'] = True
            _p(100, '已复用当天缓存快照')
            return old

    _p(8, f'已定位项目 {key}（{name}），正在探测字段...')
    fmap = client.discover_fields()
    jql = client.build_jql(project_key=key)
    logger.info('项目助手拉取 JQL: %s', jql)

    _p(14, f'正在从 eDart 拉取 {key} 全量 CR，数据较多时约需 1-3 分钟...')

    def _prog(fetched, total, page):
        pct = 14 + int(66 * fetched / max(1, total))
        _p(pct, f'已拉取 {fetched}/{total} 条（第 {page} 页）')

    # 只拉取CR分析必要的字段，减少数据传输量，提升速度
    # 注意：severity在eDart中是自定义字段，需要用fmap中的实际字段ID
    sev_field = fmap.get('severity', 'severity')
    essential_fields = [
        'summary', 'status', 'components', 'assignee', 'reporter',
        'priority', sev_field, 'issuetype', 'created', 'updated', 'resolutiondate',
        'resolution', 'fixVersions', 'versions', 'labels'
    ]
    # 单页 500：实测 eDart 接受 500/页（100/页 要 7 次请求、200/页 要 4 次），
    # 翻页次数直接决定拉取耗时与 429 触发概率。
    issues = client.search(jql, fields=essential_fields, page_size=500, on_progress=_prog)
    if not issues:
        # 项目有效但未检索到任何问题单（常见于新项目）——属正常空数据，非失败。
        # 继续走完整分析管线，生成 total=0 的空快照，前端以「无数据」状态展示。
        logger.info('项目 %s 暂无任何问题单，将生成空快照', key)

    _p(82, f'正在转换 {len(issues)} 条数据为标准 CSV...')
    rows = client.issues_to_rows(issues, fmap)
    _ensure_dirs()
    file_id = hashlib.md5(f'pa_{key}_{time.time()}'.encode()).hexdigest()[:16]
    csv_path = os.path.join(UPLOAD_DIR, f'excel_{file_id}.csv')
    n = jc.write_rows_to_csv(rows, csv_path)

    _p(88, '正在执行 CR 分析（与 CR 分析页同一套口径）...')
    result = _analyze_issue_sheet(csv_path, 'Sheet1')
    all_issues = result.get('all_issues', [])

    # Severity 为空时用 Priority 兜底：eDart 的 Severity 是自定义字段，历史数据里有
    # 一批单据该字段为空（记为 unknown，不计入 BC），但同时带着 Priority。
    # 兜底后 severity 统一成 blocker/critical/... 五档，模块 FAIL、BC、健康分、
    # 状态分布全部沿用同一份结果，避免"P0 单据因为 Severity 空着被漏算"。
    priority_map = {}
    for _it in issues:
        _pr = ((_it.get('fields') or {}).get('priority') or {})
        if _pr.get('name') and _it.get('key'):
            priority_map[_it['key']] = _pr['name']
    severity_fallback_count = apply_priority_fallback(all_issues, priority_map)

    # 评分只看 Bug 单：eDart 同一项目里混着 Story（需求）/ Task / Engineering Work /
    # Check List / Epic 等类型，它们没有缺陷语义，计入会让未解决率、BC、模块 FAIL 失真。
    # 非 Bug 单据仍保留在 CSV 与标签索引里，但不参与健康分与模块判定。
    bug_issues = [it for it in all_issues if is_bug_issue(it)]
    non_bug_issues = [it for it in all_issues if not is_bug_issue(it)]
    type_unknown_count = sum(1 for it in all_issues if not str(it.get('issue_type') or '').strip())

    today = datetime.datetime.now().strftime('%Y-%m-%d')
    module_md, stats = build_module_summary(bug_issues, project_name=name or key,
                                            date_str=today)
    stats['total_all'] = len(all_issues)
    stats['bug_total'] = len(bug_issues)
    stats['non_bug_total'] = len(non_bug_issues)
    stats['type_unknown'] = type_unknown_count
    modules, unresolved_bc = structure_modules(bug_issues)
    # 全量未解决的状态/严重度分布：AI 回答与多项目监控的中心数字都读这里，
    # 不再用「每个模块 top5 + BC 清单」的抽样冒充全量。
    unresolved_status_counts = Counter()
    unresolved_severity_counts = Counter()
    for it in bug_issues:
        if _is_resolved(it.get('status')):
            continue
        unresolved_status_counts[str(it.get('status') or '未知').strip()] += 1
        unresolved_severity_counts[_match_severity_level(it.get('severity')) or 'unknown'] += 1
    non_bug_status_counts = Counter(
        str(it.get('issue_type') or '未知').strip() for it in non_bug_issues
    )
    severity_totals = {k: {'total': 0, 'resolved': 0}
                       for k in ('blocker', 'critical', 'major', 'minor', 'trivial')}
    for it in bug_issues:
        lvl = _match_severity_level(it.get('severity'))
        if lvl in severity_totals:
            severity_totals[lvl]['total'] += 1
            if _is_resolved(it.get('status')):
                severity_totals[lvl]['resolved'] += 1
    # 全量标签索引（覆盖所有状态，供确定性标签检索）
    label_index = build_label_index(all_issues)

    # 趋势图与 KPI 同源：只统计 Bug 单的新增/解决，避免需求单把曲线抬高
    daily_skeleton = result.get('daily_stats', []) or []
    daily_stats = daily_skeleton
    if daily_skeleton:
        counts = {d.get('date'): {'new': 0, 'resolved': 0} for d in daily_skeleton}
        for it in bug_issues:
            c = str(it.get('create_date') or '')[:10]
            if c in counts:
                counts[c]['new'] += 1
            r = str(it.get('resolved_date') or '')[:10]
            if r in counts:
                counts[r]['resolved'] += 1
        daily_stats = [{'date': d.get('date'),
                        'new_count': counts[d.get('date')]['new'],
                        'resolved_count': counts[d.get('date')]['resolved']}
                       for d in daily_skeleton]

    snap = {
        'project_key': key,
        'project_name': name,
        'built_ts': time.time(),
        'generated_at': datetime.datetime.now().strftime('%Y-%m-%d %H:%M'),
        'source_base_url': (cfg.get('base_url') or '').rstrip('/'),
        'jql': jql,
        'csv_file_id': file_id,
        'total': len(bug_issues),
        'csv_rows': n,
        'bug_total': len(bug_issues),
        'non_bug_total': len(non_bug_issues),
        'non_bug_types': dict(non_bug_status_counts),
        'severity_totals': severity_totals,
        'stats': stats,
        'summary': result.get('summary', {}),
        'daily_stats': daily_stats,
        'modules': modules,
        'unresolved_bc': unresolved_bc,
        'unresolved_status_counts': dict(unresolved_status_counts),
        'unresolved_severity_counts': dict(unresolved_severity_counts),
        'severity_fallback_count': severity_fallback_count,
        'label_index': label_index,
        'module_md': module_md,
    }
    score, detail = compute_health_score(snap)
    snap['health'] = {
        'score': score,
        'label': '健康' if score >= 80 else ('关注' if score >= 60 else '风险'),
        'blocker_count': detail['blocker_count'],
        'detail': detail,
    }
    _save_snapshot(snap)
    # 知识库同步实测要 58s（首次还会加载 embedding 模型），不能卡住快照返回。
    # 改到后台线程：单飞，失败只记日志，不影响主流程。
    _sync_knowledge_base_async(snap)
    _p(100, f'{key} 项目状态生成完成')
    logger.info('项目助手快照完成: %s, %s 条', key, n)
    return snap


# ============================ 问题老化分析 ============================
# 老化分析复用快照同一份 CSV（与 CR 分析页同一口径），按创建日期分桶统计未解决 CR。
_AGING_CACHE = {}
_AGING_CACHE_TTL = 3600
# 快照每次重建都会生成新的 csv_file_id，若不设上限，两个缓存会随重建次数无限增长
_AGING_CACHE_MAX = 32
_MODULE_CR_CACHE_MAX = 8


def _prune_cache(cache, max_entries):
    """按写入时间淘汰旧条目，保证内存不随快照重建次数增长。"""
    while len(cache) > max_entries:
        oldest = min(cache, key=lambda k: (cache[k].get('ts') or 0))
        cache.pop(oldest, None)
_AGING_BUCKETS = (7, 14, 30)


def _parse_issue_date(raw):
    """解析 'YYYY-MM-DD' / 'YYYY-MM-DD HH:MM(:SS)'，失败返回 None。"""
    text = str(raw or '').strip().replace('T', ' ').replace('/', '-')[:19]
    if not text:
        return None
    for fmt, size in (('%Y-%m-%d %H:%M:%S', 19), ('%Y-%m-%d %H:%M', 16), ('%Y-%m-%d', 10)):
        chunk = text[:size]
        try:
            return datetime.datetime.strptime(chunk, fmt).date()
        except ValueError:
            continue
    return None


def analyze_issue_aging(project_key, force=False):
    """统计未解决 CR 的老化天数，返回 (result, err)。

    result 结构：total / unresolved / aging_7_days / aging_14_days / aging_30_days
    每个分桶含 count 与最多 5 条明细（issue_id / title / severity / create_date / age_days）。
    """
    key = str(project_key or '').strip().upper()
    if not key:
        return None, '请输入 Project Key'

    snap = load_snapshot(key)
    if not snap:
        return None, f'项目 {key} 尚无状态快照，请先生成一次项目状态'

    file_id = snap.get('csv_file_id') or ''
    csv_path = os.path.join(UPLOAD_DIR, f'excel_{file_id}.csv') if file_id else ''
    if not csv_path or not os.path.exists(csv_path):
        return None, f'项目 {key} 的 CR 数据文件缺失，请重新生成项目状态'

    cached = _AGING_CACHE.get(file_id)
    if cached and not force and time.time() - cached['ts'] < _AGING_CACHE_TTL:
        return cached['result'], None

    try:
        analyzed = _analyze_issue_sheet(csv_path, 'Sheet1')
    except Exception as e:
        logger.error('老化分析读取 CR 数据失败: %s', e)
        return None, f'读取 CR 数据失败: {e}'

    issues = [it for it in (analyzed.get('all_issues', []) or []) if is_bug_issue(it)]
    today = datetime.date.today()

    buckets = {n: [] for n in _AGING_BUCKETS}
    unresolved = 0
    total = len(issues)
    unknown_date = 0
    for it in issues:
        # 与 KPI 同一套已解决口径：旧的 _RESOLVED_MARKERS 把 deferred/取消/延期 也算解决，
        # 会让老化桶里的未解决数比首页 KPI 少。这里统一走 _is_resolved。
        if _is_resolved(it.get('status')):
            continue
        unresolved += 1
        created = _parse_issue_date(it.get('create_date'))
        if not created:
            unknown_date += 1
            continue
        age = max(0, (today - created).days)
        for n in _AGING_BUCKETS:
            if age >= n:
                buckets[n].append({
                    'issue_id': str(it.get('issue_id', '')),
                    'title': str(it.get('title', '')),
                    'severity': str(it.get('severity', '')),
                    'module': str(it.get('module', '')),
                    'create_date': str(it.get('create_date', '')),
                    'age_days': age,
                })

    result = {
        'project_key': key,
        'generated_at': datetime.datetime.now().strftime('%Y-%m-%d %H:%M'),
        'total': total,
        'unresolved': unresolved,
        'unknown_create_date': unknown_date,
    }
    for n in _AGING_BUCKETS:
        items = sorted(buckets[n], key=lambda x: x['age_days'], reverse=True)
        result[f'aging_{n}_days'] = {'count': len(items), 'items': items[:5]}
    _AGING_CACHE[file_id] = {'ts': time.time(), 'result': result}
    _prune_cache(_AGING_CACHE, _AGING_CACHE_MAX)
    return result, None


# ============================ 单模块 CR 明细（模块榜抽屉用） ============================
# 快照里只有 top_list[:5]，抽屉要整模块必须在原始 CSV 上再算一次。
# 直接解析快照指向的 uploads/excel_<file_id>.csv（10k 行约 30ms），不重新拉 Jira，
# 也就不需要用户为了看明细重新生成一次快照。
_MODULE_CR_CACHE = {}
_MODULE_CR_TTL = 600
_MODULE_CR_LIMIT = 200

# 表头可能是中文/英文（随 eDart 字段发现结果变化），按关键词定位而不是写死列名
_COL_HINTS = {
    'id': ('issue key', 'issue_key', 'key', '问题单号', '单号'),
    'title': ('summary', 'title', '标题'),
    'issue_type': ('issue type', 'issuetype', '类型'),
    'status': ('status', '状态'),
    'assignee': ('assignee', 'developer', '负责人', '经办人'),
    'module': ('component', '模块'),
    'created': ('created', '创建'),
    'resolved': ('resolved', '解决'),
    'severity': ('severity', '严重'),
}


def _map_csv_columns(headers):
    """按关键词把实际表头映射到逻辑列，容忍中英文与顺序变化。"""
    cols = {}
    lower = [(h or '').strip().lower() for h in headers]
    for key, hints in _COL_HINTS.items():
        for hint in hints:
            for i, h in enumerate(lower):
                if hint in h and i not in cols.values():
                    cols[key] = i
                    break
            if key in cols:
                break
    return cols


def _load_module_rows(csv_path):
    """读 CSV，返回 {module: [row, ...]}（只含未解决），按 file mtime 缓存。"""
    import csv as _csv

    try:
        mtime = os.path.getmtime(csv_path)
    except OSError:
        return None
    cached = _MODULE_CR_CACHE.get(csv_path)
    if cached and cached['mtime'] == mtime and time.time() - cached['ts'] < _MODULE_CR_TTL:
        return cached['modules']

    modules = defaultdict(list)
    total = 0
    try:
        with open(csv_path, 'r', encoding='utf-8-sig', newline='') as f:
            reader = _csv.reader(f)
            headers = next(reader, [])
            cols = _map_csv_columns(headers)
            if 'id' not in cols or 'status' not in cols:
                logger.warning('模块明细解析失败：表头无法识别 %s', headers[:8])
                return None

            def cell(row, key):
                i = cols.get(key)
                return (row[i] if i is not None and i < len(row) else '').strip()

            for row in reader:
                if not row:
                    continue
                # 与健康分/模块榜同口径：非 Bug 单（Story / Task / Check List 等）不进明细
                if not is_bug_issue({'issue_type': cell(row, 'issue_type')}):
                    continue
                total += 1
                if _is_resolved(cell(row, 'status')):
                    continue
                module = cell(row, 'module') or '(未分类)'
                iid = cell(row, 'id')
                if not iid:
                    continue
                modules[module].append({
                    'id': iid,
                    'title': cell(row, 'title'),
                    'module': module,
                    'sev': _match_severity_level(cell(row, 'severity')) or '',
                    'sev_raw': cell(row, 'severity'),
                    'status': cell(row, 'status'),
                    'developer': cell(row, 'assignee'),
                    'created': (cell(row, 'created') or '')[:10],
                    'num': _issue_num(iid),
                })
    except Exception as e:
        logger.error('模块明细读取 CSV 失败: %s', e)
        return None

    _MODULE_CR_CACHE[csv_path] = {'ts': time.time(), 'mtime': mtime,
                                  'modules': dict(modules), 'total': total}
    _prune_cache(_MODULE_CR_CACHE, _MODULE_CR_CACHE_MAX)
    return dict(modules)


def module_cr_rows(project_key, module, scope='bc', limit=_MODULE_CR_LIMIT):
    """取某模块的未解决 CR 明细，供值班台模块榜抽屉使用。

    scope='bc'  只取 Blocker/Critical（与模块榜同一口径）
    scope='all' 取该模块全部未解决
    CSV 缺失时降级为快照里的 unresolved_bc（只有 BC），并标记 degraded=True。
    返回 (payload, err)；payload 里的 totals 一律取快照口径，保证和榜上数字一致。
    """
    import urllib.parse

    key = str(project_key or '').strip().upper()
    module = str(module or '').strip()
    if not key:
        return None, '缺少 project_key'
    if not module:
        return None, '缺少 module'

    snap = load_snapshot(key)
    if not snap:
        return None, f'项目 {key} 尚无状态快照，请先生成一次项目状态'

    all_modules = module == '*'
    mods = snap.get('modules') or []
    meta = None if all_modules else next((m for m in mods if (m.get('module') or '') == module), None)
    base = (snap.get('source_base_url') or '').rstrip('/')

    if all_modules:
        # '*' = 整个项目：口径直接取快照顶层的项目汇总，和首屏 KPI 一致
        stats = snap.get('stats') or {}
        totals = {
            'total': snap.get('total', 0),
            'unresolved': stats.get('unresolved', 0),
            'bc': stats.get('bc_unresolved', 0),
        }
    else:
        totals = {
            'total': (meta or {}).get('total', 0),
            'unresolved': (meta or {}).get('unresolved', 0),
            'bc': (meta or {}).get('bc', 0),
        }
        if meta is None:
            return None, f'模块「{module}」不在 {key} 的模块表里，可能快照已过期，请重新生成'

    file_id = snap.get('csv_file_id') or ''
    csv_path = os.path.join(UPLOAD_DIR, f'excel_{file_id}.csv') if file_id else ''
    degraded = False
    rows = None
    if csv_path and os.path.exists(csv_path):
        table = _load_module_rows(csv_path) or {}
        if all_modules:
            rows = [r for group in table.values() for r in group]
        else:
            rows = table.get(module)

    if rows is None:
        degraded = True
        rows = [r for r in (snap.get('unresolved_bc') or [])
                if all_modules or (r.get('module') or '') == module]

    if scope == 'bc':
        items = [r for r in rows if (r.get('sev') or '') in ('blocker', 'critical')]
    else:
        items = list(rows)

    items.sort(key=lambda r: (_SEV_RANK.get(r.get('sev') or '', 5),
                              -(r.get('num') or 0), r.get('id') or ''))
    truncated = len(items) > limit
    items = items[:limit]

    for r in items:
        r['url'] = f'{base}/browse/{r["id"]}' if base else ''
        r['developer_short'] = _short_account(r.get('developer') or '')

    jql = (f'project={key} '
           + ('' if all_modules else f'AND component="{module}" ')
           + 'AND resolution=Unresolved')
    return {
        'project_key': key,
        'module': '全部模块' if all_modules else module,
        'base_url': base,
        'scope': 'bc' if scope == 'bc' else 'all',
        'totals': totals,
        'count': totals['bc'] if scope == 'bc' else totals['unresolved'],
        'returned': len(items),
        'truncated': truncated,
        'degraded': degraded,
        'items': items,
        'search_url': f'{base}/issues/?jql={urllib.parse.quote(jql)}' if base else '',
    }, None


def _short_account(raw):
    """负责人字段是邮箱/域账号，抽屉里只显示人名部分。"""
    name = str(raw or '').split('@')[0].strip()
    for prefix in ('zhouhaismart_', 'extlenovo_'):
        if name.startswith(prefix):
            name = name[len(prefix):]
    return name.replace('_tmp', '') or ''


