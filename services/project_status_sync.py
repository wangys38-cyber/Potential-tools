# -*- coding: utf-8 -*-
"""项目状态同步到智能知识库模块。

把项目状态助手最新拉取的快照，整理成一份可检索的 Markdown 状态文档，
以固定 doc_id（project_status_<项目KEY>）写入知识库：同一天重复同步时覆盖更新，
不会堆出多份副本。

触发点：
1. build_project_snapshot() 强制/到期重新拉取数据之后（见 services/project_assistant.py）
2. 每日日报保存之后（见 save_daily_report_to_notes）
"""
import logging

from services.ai.knowledge_base import get_knowledge_base

logger = logging.getLogger(__name__)

# 文档内列表展示上限（知识库文档不宜过长，避免切片过多）
FAIL_MODULE_LIMIT = 40
PASS_MODULE_LIMIT = 30
BC_LIMIT = 30


def _cell(value):
    """表格单元格转义，避免内容里的竖线破坏表格结构。"""
    return str(value if value is not None else '').replace('|', '｜').replace('\n', ' ').strip()


def _health_score(snap):
    """与前端 static/js/project_assistant.js 完全一致的健康度算法，返回 (score, 明细)。"""
    stats = snap.get('stats', {}) or {}
    total = stats.get('total', 0) or 0
    unresolved = stats.get('unresolved', 0) or 0
    bc = stats.get('bc_unresolved', 0) or 0
    fail_n = stats.get('fail', 0) or 0
    pass_n = stats.get('pass', 0) or 0

    score = 100
    bc_penalty = min(bc * 5, 40)
    score -= bc_penalty

    rate_penalty = 0
    if total > 0:
        unresolved_rate = unresolved / total
        if unresolved_rate > 0.3:
            rate_penalty = min((unresolved_rate - 0.3) * 50, 20)
            score -= rate_penalty

    fail_penalty = 0
    total_modules = fail_n + pass_n
    if total_modules > 0:
        fail_rate = fail_n / total_modules
        if fail_rate > 0.2:
            fail_penalty = min((fail_rate - 0.2) * 50, 25)
            score -= fail_penalty

    # 未解决 Blocker 数量：直接取全量 unresolved_bc（与前端 top_list 口径核对过，结果一致）
    blocker_count = sum(
        1 for it in (snap.get('unresolved_bc') or [])
        if str(it.get('sev') or '').strip().lower() == 'blocker'
        and str(it.get('status') or '') not in ('Resolved', 'Closed')
    )
    blocker_penalty = min(blocker_count * 3, 15)
    score -= blocker_penalty

    score = max(0, min(100, round(score)))
    return score, {
        'total': total, 'unresolved': unresolved, 'bc': bc,
        'fail': fail_n, 'pass': pass_n,
        'bc_penalty': bc_penalty,
        'rate_penalty': round(rate_penalty),
        'fail_penalty': round(fail_penalty),
        'blocker_count': blocker_count,
        'blocker_penalty': blocker_penalty,
    }


def _health_label(score):
    if score >= 80:
        return '健康'
    if score >= 60:
        return '关注'
    return '风险'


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
    lines.append('| CR 总数 | %s |' % total)
    lines.append('| 未解决 CR | %s |' % unresolved)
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
        lines.append('| 模块 | CR总数 | 未解决 | BC数 |')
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
        lines.append('| 模块 | CR总数 | 未解决 | BC数 |')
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


def sync_to_knowledge_base(snap, user_id=1):
    """把快照写入知识库；同一项目固定 doc_id，重复同步即覆盖为最新状态。"""
    try:
        key = snap.get('project_key', '')
        name = snap.get('project_name', '') or key
        if not key:
            return False

        doc_id = 'project_status_' + key
        title = '项目状态 - ' + name + '（' + key + '）'
        content = format_snapshot_for_kb(snap)

        kb = get_knowledge_base(user_id)
        # 先删除旧文档（如果存在），确保知识库里只有最新一份
        try:
            kb.delete_document(doc_id)
        except Exception:
            pass
        success = kb.add_document(doc_id, title, content, metadata={
            'category': '项目状态',
            'tags': '项目状态,' + key + ',自动同步',
            'source': 'project_assistant',
            'project_key': key,
            'project_name': name,
            'synced_at': snap.get('generated_at', ''),
        })

        if success:
            logger.info('项目状态已同步到知识库: %s（%s）', doc_id, snap.get('generated_at', ''))
        return success
    except Exception as e:
        logger.warning('同步到知识库失败: %s', e, exc_info=True)
        return False


def sync_project_status_to_kb(project_key, user_id=1):
    """按项目 KEY 读取当前快照并同步到知识库（日报等入口复用）。"""
    try:
        from services.project_assistant import load_snapshot
        snap = load_snapshot(project_key)
        if not snap:
            logger.warning('同步知识库跳过：%s 暂无项目状态快照', project_key)
            return False
        return sync_to_knowledge_base(snap, user_id=user_id)
    except Exception as e:
        logger.warning('按项目同步知识库失败: %s', e, exc_info=True)
        return False
