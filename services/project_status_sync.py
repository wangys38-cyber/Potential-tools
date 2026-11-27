# -*- coding: utf-8 -*-
"""项目状态同步到智能知识库模块。

把项目状态助手最新拉取的快照，整理成一份可检索的 Markdown 状态文档，
以固定 doc_id（project_status_<项目KEY>）写入知识库：同一天重复同步时覆盖更新，
不会堆出多份副本。

触发点：
1. build_project_snapshot() 强制/到期重新拉取数据之后（见 services/project_assistant.py）
2. 每日日报保存之后（见 save_daily_report_to_notes）
"""
import datetime
import hashlib
import logging
import os
import queue
import threading

from services.ai.knowledge_base import get_knowledge_base
from services.health_score import health_label, health_score
from services.snapshot_contract import (
    ContractError, assert_kb_doc, assert_snapshot, assert_stored_text,
)

logger = logging.getLogger(__name__)

# 后台同步队列：日报保存、快照刷新只入队，不等待切片/嵌入。
_SYNC_QUEUE = queue.Queue()
_SYNC_PENDING = {}
_SYNC_QUEUED = set()
_SYNC_LOCK = threading.Lock()
_SYNC_WORKER = None

# 历史版本归档：知识库文档本身仍是"固定 doc_id 覆盖"，覆盖前把上一版正文
# 落一份纯文本到 data/kb_archive/<doc_id>/<YYYY-MM-DD>.md，既能回溯又不会二次污染检索。
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ARCHIVE_DIR = os.path.join(BASE_DIR, 'data', 'kb_archive')
ARCHIVE_KEEP_DAYS = 90


# 文档内列表展示上限（知识库文档不宜过长，避免切片过多）
FAIL_MODULE_LIMIT = 40
PASS_MODULE_LIMIT = 30
BC_LIMIT = 30


def _cell(value):
    """表格单元格转义，避免内容里的竖线破坏表格结构。"""
    return str(value if value is not None else '').replace('|', '｜').replace('\n', ' ').strip()


def _health_score(snap):
    """健康度算法唯一实现在 services/health_score.py，这里保留旧名字兼容调用方。"""
    return health_score(snap)


def _health_label(score):
    return health_label(score)


def format_snapshot_for_kb(snap):
    """把项目状态快照格式化为知识库文档内容（Markdown）。"""
    key = snap.get('project_key', '') or ''
    name = snap.get('project_name', '') or key
    generated_at = snap.get('generated_at', '') or ''
    total = snap.get('total', 0) or 0
    stats = snap.get('stats', {}) or {}
    modules = snap.get('modules', []) or []
    unresolved_bc = snap.get('unresolved_bc', []) or []

    score, detail = _health_score(snap)
    unresolved = stats.get('unresolved', 0) or 0
    bc_unresolved = stats.get('bc_unresolved', 0) or 0
    unresolved_rate = (unresolved / total * 100) if total else 0

    # modules 的真实结构：{'module': 名称, 'fail': bool, 'total', 'unresolved', 'bc'}
    fail_modules = [m for m in modules if m.get('fail')]
    pass_modules = [m for m in modules if not m.get('fail')]

    lines = []
    lines.append('# 项目状态 - %s（%s）' % (name, key))
    lines.append('')
    lines.append('**数据更新时间：** %s' % generated_at)
    lines.append('**数据来源：** eDart/Jira 实时拉取')
    lines.append('**健康度评分：** %s/100（%s）' % (score, _health_label(score)))
    lines.append('**判定口径：** 模块内存在未解决的 Blocker/Critical（BC）即 FAIL，否则 PASS；Verified 计为未关闭。')
    lines.append('')

    lines.append('## 一、核心指标')
    lines.append('')
    lines.append('| 指标 | 数值 |')
    lines.append('|------|------|')
    lines.append('| Bug 总数 | %s |' % total)
    lines.append('| 未解决 Bug | %s |' % unresolved)
    lines.append('| 未解决率 | %.1f%% |' % unresolved_rate)
    lines.append('| 未解决 BC（Blocker+Critical） | %s |' % bc_unresolved)
    lines.append('| 未解决 Blocker | %s |' % detail['blocker_count'])
    lines.append('| 模块总数 | %s |' % len(modules))
    lines.append('| FAIL 模块 | %s |' % len(fail_modules))
    lines.append('| PASS 模块 | %s |' % len(pass_modules))
    lines.append('')

    lines.append('## 二、健康度评分构成')
    lines.append('')
    lines.append('| 项目 | 扣分 |')
    lines.append('|------|------|')
    lines.append('| 基础分 | 100 |')
    lines.append('| 未解决 BC 扣分（每个 5 分，最多 40 分） | -%s |' % detail['bc_penalty'])
    if detail['rate_penalty'] > 0:
        lines.append('| 未解决 CR 占比扣分（超 30%%，最多 20 分） | -%s |' % detail['rate_penalty'])
    if detail['fail_penalty'] > 0:
        lines.append('| FAIL 模块比例扣分（超 20%%，最多 25 分） | -%s |' % detail['fail_penalty'])
    lines.append('| Blocker 额外扣分（每个 3 分，最多 15 分） | -%s |' % detail['blocker_penalty'])
    lines.append('| **最终得分** | **%s** |' % score)
    lines.append('')

    lines.append('## 三、模块状态')
    lines.append('')
    lines.append('### FAIL 模块（%d 个）' % len(fail_modules))
    lines.append('')
    if fail_modules:
        lines.append('| 模块 | Bug数 | 未解决 | BC数 |')
        lines.append('|------|--------|--------|------|')
        for m in fail_modules[:FAIL_MODULE_LIMIT]:
            lines.append('| %s | %s | %s | %s |' % (
                _cell(m.get('module')), m.get('total', 0),
                m.get('unresolved', 0), m.get('bc', 0)))
        if len(fail_modules) > FAIL_MODULE_LIMIT:
            lines.append('| ... 另有 %d 个 FAIL 模块 | | | |' % (len(fail_modules) - FAIL_MODULE_LIMIT))
    else:
        lines.append('无 FAIL 模块')
    lines.append('')

    lines.append('### PASS 模块（%d 个）' % len(pass_modules))
    lines.append('')
    if pass_modules:
        lines.append('| 模块 | Bug数 | 未解决 | BC数 |')
        lines.append('|------|--------|--------|------|')
        for m in pass_modules[:PASS_MODULE_LIMIT]:
            lines.append('| %s | %s | %s | %s |' % (
                _cell(m.get('module')), m.get('total', 0),
                m.get('unresolved', 0), m.get('bc', 0)))
        if len(pass_modules) > PASS_MODULE_LIMIT:
            lines.append('| ... 另有 %d 个 PASS 模块 | | | |' % (len(pass_modules) - PASS_MODULE_LIMIT))
    else:
        lines.append('无 PASS 模块')
    lines.append('')

    lines.append('## 四、未解决 BC 问题清单（Top %d）' % BC_LIMIT)
    lines.append('')
    if unresolved_bc:
        lines.append('| CR ID | 标题 | 严重程度 | 状态 | 模块 |')
        lines.append('|-------|------|----------|------|------|')
        for it in unresolved_bc[:BC_LIMIT]:
            title = str(it.get('title') or '')
            if len(title) > 80:
                title = title[:80] + '…'
            sev_raw = it.get('sev_raw') or it.get('sev') or ''
            lines.append('| %s | %s | %s | %s | %s |' % (
                _cell(it.get('id')), _cell(title), _cell(sev_raw),
                _cell(it.get('status')), _cell(it.get('module'))))
        if len(unresolved_bc) > BC_LIMIT:
            lines.append('| ... 另有 %d 条未解决 BC | | | | |' % (len(unresolved_bc) - BC_LIMIT))
    else:
        lines.append('无未解决 BC 问题')
    lines.append('')

    lines.append('---')
    lines.append('*本文档由项目状态助手自动同步，数据时间：%s*' % generated_at)
    return '\n'.join(lines)


def _kb_metadata(snap, key, name):
    """写入知识库的 metadata（沿用历史字段，兼容已存在的文档检索）。"""
    return {
        'category': '项目状态',
        'tags': '项目状态,' + key + ',自动同步',
        'source': 'project_assistant',
        'project_key': key,
        'project_name': name,
        'synced_at': snap.get('generated_at', ''),
    }


def _strip_chunk_prefix(chunk):
    """去掉知识库给每个切片加的 `【文档：X】【分类：Y】` 前缀。"""
    text = chunk or ''
    if text.startswith('【文档：'):
        nl = text.find('\n')
        if nl != -1:
            return text[nl + 1:]
    return text


def _read_doc(kb, doc_id):
    """按 doc_id 读回知识库里已存的全文（用于回读校验与回滚）。"""
    try:
        data = kb.collection.get(where={'doc_id': doc_id})
    except Exception as e:
        logger.warning('回读知识库文档失败: %s（%s）', doc_id, e)
        return ''
    docs = (data or {}).get('documents') or []
    return '\n'.join(_strip_chunk_prefix(c) for c in docs)


def _read_doc_meta(kb, doc_id):
    """读取已存文档的 metadata（用于判断内容是否变化，跳过重复切片/嵌入）。"""
    try:
        data = kb.collection.get(where={'doc_id': doc_id}, include=['metadatas'])
    except Exception as e:
        logger.warning('读取知识库文档 metadata 失败: %s（%s）', doc_id, e)
        return {}
    metas = (data or {}).get('metadatas') or []
    return metas[0] if metas and isinstance(metas[0], dict) else {}


def _archive_previous(doc_id, text, keep_days=ARCHIVE_KEEP_DAYS):
    """覆盖前把旧正文落一份到 data/kb_archive/<doc_id>/<日期>.md，并清理过期归档。

    同一天多次同步只保留当天最后一份（覆盖写），避免一天堆出几十份。
    返回归档文件路径；没有可归档内容时返回 None。
    """
    if not (text or '').strip():
        return None
    try:
        folder = os.path.join(ARCHIVE_DIR, doc_id)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, datetime.date.today().strftime('%Y-%m-%d') + '.md')
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text)
        _purge_archive(folder, keep_days)
        return path
    except Exception as e:
        logger.warning('知识库历史归档失败: %s（%s）', doc_id, e)
        return None


def _purge_archive(folder, keep_days):
    """按文件名日期删除超过保留期的归档。"""
    cutoff = datetime.date.today() - datetime.timedelta(days=keep_days)
    for name in os.listdir(folder):
        if not name.endswith('.md'):
            continue
        try:
            day = datetime.datetime.strptime(name[:-3], '%Y-%m-%d').date()
        except ValueError:
            continue
        if day < cutoff:
            try:
                os.remove(os.path.join(folder, name))
            except OSError as e:
                logger.warning('清理过期归档失败: %s（%s）', name, e)


def list_archived(doc_id, limit=30):
    """列出某文档的历史归档（按日期倒序），供回溯查看。"""
    folder = os.path.join(ARCHIVE_DIR, doc_id)
    if not os.path.isdir(folder):
        return []
    names = sorted((n for n in os.listdir(folder) if n.endswith('.md')), reverse=True)
    return [{'date': n[:-3], 'path': os.path.join(folder, n)} for n in names[:limit]]


def _restore(kb, doc_id, title, old_text, metadata):
    """回滚：把覆盖前的旧内容写回，避免一次失败把知识库文档清空。"""
    if not (old_text or '').strip():
        logger.warning('回滚跳过：%s 没有可用的旧内容', doc_id)
        return False
    try:
        try:
            kb.delete_document(doc_id)
        except Exception as e:
            logger.debug('忽略异常: %s', e)
        ok = kb.add_document(doc_id, title, old_text, metadata=metadata)
        if ok:
            logger.warning('已回滚知识库文档到覆盖前的内容: %s', doc_id)
        else:
            logger.error('回滚失败，知识库文档可能缺失: %s', doc_id)
        return ok
    except Exception as e:
        logger.error('回滚异常: %s（%s）', doc_id, e)
        return False


def _ensure_sync_worker():
    global _SYNC_WORKER
    with _SYNC_LOCK:
        if _SYNC_WORKER and _SYNC_WORKER.is_alive():
            return
        _SYNC_WORKER = threading.Thread(target=_sync_worker_loop, name='kb-project-sync', daemon=True)
        _SYNC_WORKER.start()


def _sync_worker_loop():
    while True:
        key = _SYNC_QUEUE.get()
        with _SYNC_LOCK:
            item = _SYNC_PENDING.pop(key, None)
            _SYNC_QUEUED.discard(key)
        if not item:
            continue
        snap, user_id = item
        try:
            sync_to_knowledge_base(snap, user_id=user_id)
        except Exception as exc:
            logger.warning('后台同步项目状态到知识库失败 %s: %s', key, exc, exc_info=True)


def enqueue_sync(snap, user_id=1):
    """把快照放入后台同步队列；同一项目只保留最新一份待同步内容。

    返回值只表示是否成功入队，不代表知识库已经写完。
    """
    key = str((snap or {}).get('project_key') or '').strip()
    if not key:
        logger.warning('知识库后台同步跳过：快照缺少 project_key')
        return False
    _ensure_sync_worker()
    with _SYNC_LOCK:
        _SYNC_PENDING[key] = (snap, user_id)
        if key in _SYNC_QUEUED:
            return True
        _SYNC_QUEUED.add(key)
    _SYNC_QUEUE.put(key)
    return True


def sync_to_knowledge_base(snap, user_id=1):
    """校验 -> 写入 -> 回读 -> 失败回滚。

    任何一步不达标都返回 False 并留 ERROR 日志，不再出现"写入成功但内容是空的"。
    """
    try:
        key = str(snap.get('project_key') or '').strip()
        name = str(snap.get('project_name', '') or '').strip() or key
        if not key:
            logger.warning('同步知识库跳过：快照缺少 project_key')
            return False

        doc_id = 'project_status_' + key
        title = '项目状态 - ' + name + '（' + key + '）'

        # 1) 快照契约：字段缺失或勾稽不平，不写库
        try:
            assert_snapshot(snap, target='项目快照 %s' % key)
        except ContractError as e:
            logger.error('快照未通过契约校验，拒绝写入知识库：%s', e)
            return False

        score, _detail = _health_score(snap)
        content = format_snapshot_for_kb(snap)

        # 2) 文档结构：小节、关键数字、None 残留
        try:
            assert_kb_doc(content, snap, score, target='知识库文档 %s' % doc_id)
        except ContractError as e:
            logger.error('生成的文档未通过结构校验，拒绝写入知识库：%s', e)
            return False

        kb = get_knowledge_base(user_id)
        metadata = _kb_metadata(snap, key, name)
        content_hash = hashlib.sha256(content.encode('utf-8')).hexdigest()
        metadata['content_hash'] = content_hash

        # 内容未变化时直接跳过：避免重复归档、删除、切片和向量嵌入（单次可能耗时十几秒）。
        existing_meta = _read_doc_meta(kb, doc_id)
        if existing_meta.get('content_hash') == content_hash:
            logger.info('项目状态内容未变化，跳过知识库同步: %s', doc_id)
            return True

        old_text = _read_doc(kb, doc_id)
        if old_text.strip() and old_text.strip() == content.strip():
            logger.info('项目状态内容未变化（按正文比对），跳过知识库同步: %s', doc_id)
            return True

        # 3) 覆盖前留底：先读旧正文、归档历史版本，再覆盖（失败时用同一份副本回滚）
        archived = _archive_previous(doc_id, old_text)
        if archived:
            logger.info('已归档知识库历史版本: %s', archived)

        try:
            kb.delete_document(doc_id)
        except Exception as e:
            logger.debug('忽略异常: %s', e)
        success = kb.add_document(doc_id, title, content, metadata=metadata)
        if not success:
            logger.error('知识库写入失败：%s', doc_id)
            _restore(kb, doc_id, title, old_text, metadata)
            return False

        # 4) 写后回读：确认关键数字真的落到了库里
        stored = _read_doc(kb, doc_id)
        try:
            assert_stored_text(stored, snap, score, target='知识库回读 %s' % doc_id)
        except ContractError as e:
            logger.error('知识库回读校验失败：%s', e)
            _restore(kb, doc_id, title, old_text, metadata)
            return False

        logger.info('项目状态已同步到知识库: %s（%s）', doc_id, snap.get('generated_at', ''))
        return True
    except Exception as e:
        logger.warning('同步到知识库失败: %s', e, exc_info=True)
        return False


def sync_project_status_to_kb(project_key, user_id=1, snap=None):
    """按项目 KEY 读取当前快照并同步到知识库（日报等入口复用）。

    调用方已有快照时可直接传入 snap，避免重复读盘。
    """
    try:
        if snap is None:
            from services.project_assistant import load_snapshot
            snap = load_snapshot(project_key)
        if not snap:
            logger.warning('同步知识库跳过：%s 暂无项目状态快照', project_key)
            return False
        return sync_to_knowledge_base(snap, user_id=user_id)
    except Exception as e:
        logger.warning('按项目同步知识库失败: %s', e, exc_info=True)
        return False
