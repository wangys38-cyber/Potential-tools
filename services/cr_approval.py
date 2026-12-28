# -*- coding: utf-8 -*-
"""CR 审批助手（v13.8.0）。

输入一个或多个 CR 单号（如 ``EKSANTOS-10291``），从项目快照指向的 CSV 里取字段，
按规则给出审批参考（不调大模型、毫秒级）：

- 新增 / 既有：按创建时间是否在近 7 天内判定；
- 严重度、状态、所属模块、负责人、创建时间；
- 是否阻塞当前 MR（Blocker/Critical 未解决 → 阻塞；Major 未解决 → 视模块）；
- 是否影响本地化 / 安全 / OTA / 稳定性 / NFC / 蓝牙 / iOS 上架（按标题+模块关键词）；
- 建议结论 + 可直接复制的中英文审批意见草稿。

公开 API::

    extract_ids(text) -> [str]
    build_approval(ids, today=None) -> {'items': [...], 'markdown': str, 'counts': {...}}
"""
from __future__ import annotations

import csv
import datetime
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional

from services.cr_status_summary import _is_resolved, is_bug_issue
from services.pa_snapshot import UPLOAD_DIR, _map_csv_columns

logger = logging.getLogger(__name__)

_INDEX_TTL = 300
_INDEX_CACHE: Dict[str, Dict[str, Any]] = {}

_ID_RE = re.compile(r'\b([A-Z][A-Z0-9]{1,15}-\d{1,7})\b')

_IMPACT_RULES = (
    ('本地化', 'L10n', ('l10n', 'localiz', 'translat', '多语言', '语言', 'qira', 'i18n')),
    ('安全', 'Security', ('security', '安全', 'token', 'keychain', 'encrypt', 'cve', 'auth',
                          'tls', 'ssl', 'certificate', 'permission')),
    ('OTA', 'OTA', ('ota', 'campaign', 'firmware update', 'dfu', '升级')),
    ('稳定性', 'Stability', ('crash', '死机', '重启', 'freeze', '冻屏', 'reboot', 'hang', 'anr',
                            'panic', 'watchdog', '白屏', 'black screen', 'frozen')),
    ('NFC/支付', 'NFC/Payment', ('nfc', 'fidesmo', 'ese', 'payment', '支付')),
    ('蓝牙/连接', 'BT/Connectivity', ('ble', 'bluetooth', '蓝牙', 'pairing', '配对', 'disconnect', '断连')),
    ('iOS/上架', 'iOS/Release', ('ios', 'testflight', 'app store', 'bundle id', 'xcode', 'passport')),
)


def _today(today: Any = None) -> datetime.date:
    if isinstance(today, datetime.datetime):
        return today.date()
    if isinstance(today, datetime.date):
        return today
    if isinstance(today, str) and today.strip():
        try:
            return datetime.datetime.strptime(today.strip()[:10], '%Y-%m-%d').date()
        except ValueError:
            pass
    return datetime.date.today()


def extract_ids(text: Any) -> List[str]:
    """从一段文本里提取 CR 单号，保持输入顺序并去重。"""
    out: List[str] = []
    for m in _ID_RE.finditer(str(text or '').upper()):
        i = m.group(1)
        if i not in out:
            out.append(i)
    return out


def _cell(row, cols, key):
    i = cols.get(key)
    return (row[i] if i is not None and i < len(row) else '').strip()


def _load_index(csv_path: str) -> Optional[Dict[str, Dict[str, Any]]]:
    try:
        mtime = os.path.getmtime(csv_path)
    except OSError:
        return None
    cached = _INDEX_CACHE.get(csv_path)
    if cached and cached['mtime'] == mtime and time.time() - cached['ts'] < _INDEX_TTL:
        return cached['index']
    index: Dict[str, Dict[str, Any]] = {}
    try:
        with open(csv_path, 'r', encoding='utf-8-sig', newline='') as f:
            reader = csv.reader(f)
            headers = next(reader, [])
            cols = _map_csv_columns(headers)
            if 'id' not in cols:
                return None
            for row in reader:
                if not row:
                    continue
                iid = _cell(row, cols, 'id').upper()
                if not iid:
                    continue
                index[iid] = {
                    'id': iid,
                    'title': _cell(row, cols, 'title'),
                    'issue_type': _cell(row, cols, 'issue_type'),
                    'status': _cell(row, cols, 'status'),
                    'assignee': _cell(row, cols, 'assignee'),
                    'module': _cell(row, cols, 'module'),
                    'created': _cell(row, cols, 'created'),
                    'resolved': _cell(row, cols, 'resolved'),
                    'severity_raw': _cell(row, cols, 'severity'),
                }
    except Exception as e:
        logger.error('读取 CR 明细 CSV 失败: %s', e)
        return None
    _INDEX_CACHE[csv_path] = {'ts': time.time(), 'mtime': mtime, 'index': index}
    if len(_INDEX_CACHE) > 12:
        _INDEX_CACHE.clear()
    return index


def find_issues(ids: List[str], project_keys: Optional[List[str]] = None) -> Dict[str, Dict[str, Any]]:
    """在当前项目快照里查 CR 明细；项目 Key 优先按单号前缀匹配，跨项目兜底扫描。"""
    wanted = [str(x).upper() for x in ids or [] if str(x).strip()]
    if not wanted:
        return {}
    prefixes = {i.split('-')[0] for i in wanted}
    found: Dict[str, Dict[str, Any]] = {}
    try:
        from services import project_assistant as pa
        summaries = pa.list_snapshot_summaries() or []
    except Exception as e:
        logger.debug('读取项目快照摘要失败: %s', e)
        return {}
    keys = [str(k).upper() for k in (project_keys or []) if k]
    # 先查前缀匹配的项目，再兜底其他项目
    ordered = sorted(summaries, key=lambda s: 0 if (str(s.get('key') or '').upper() in prefixes or
                                                    (keys and str(s.get('key') or '').upper() in keys)) else 1)
    for s in ordered:
        if len(found) == len(wanted):
            break
        key = str(s.get('key') or '').upper()
        try:
            snap = pa.load_snapshot(key)
        except Exception as e:
            logger.debug('加载快照失败 %s: %s', key, e)
            continue
        if not snap:
            continue
        file_id = snap.get('csv_file_id') or ''
        csv_path = os.path.join(UPLOAD_DIR, f'excel_{file_id}.csv') if file_id else ''
        if not csv_path or not os.path.exists(csv_path):
            continue
        index = _load_index(csv_path)
        if not index:
            continue
        base = (snap.get('source_base_url') or '').rstrip('/')
        for iid in wanted:
            if iid in found or iid not in index:
                continue
            row = dict(index[iid])
            row.update({
                'project_key': key,
                'project_name': str(s.get('name') or snap.get('project_name') or key),
                'url': f'{base}/browse/{iid}' if base else '',
                'is_bug': is_bug_issue({'issue_type': row.get('issue_type')}),
                'snapshot_generated_at': str(snap.get('generated_at') or ''),
            })
            found[iid] = row
    return found


def _sev_level(raw: str) -> str:
    low = str(raw or '').strip().lower()
    for lv in ('blocker', 'critical', 'major', 'minor', 'trivial'):
        if lv in low:
            return lv
    cn = {'严重': 'major', '阻塞': 'blocker', '致命': 'blocker', '一般': 'minor', '轻微': 'trivial'}
    for k, v in cn.items():
        if k in str(raw or ''):
            return v
    return ''


def _match_impacts(issue: Dict[str, Any]) -> List[str]:
    hay = ' '.join(str(issue.get(k) or '') for k in ('title', 'module')).lower()
    out = []
    for cn, en, kws in _IMPACT_RULES:
        if any(k in hay for k in kws):
            out.append(cn)
    return out


def _parse_dt(raw: Any) -> Optional[datetime.date]:
    s = str(raw or '').strip().replace('/', '-')[:10]
    if not s:
        return None
    try:
        return datetime.datetime.strptime(s, '%Y-%m-%d').date()
    except ValueError:
        return None


def _analyze(issue: Dict[str, Any], today: datetime.date,
             fail_modules: Optional[set] = None) -> Dict[str, Any]:
    sev = _sev_level(issue.get('severity_raw') or '')
    status = str(issue.get('status') or '').strip()
    resolved = bool(_is_resolved(status)) or bool(str(issue.get('resolved') or '').strip())
    created_d = _parse_dt(issue.get('created'))
    age_days = (today - created_d).days if created_d else None
    is_new = age_days is not None and 0 <= age_days <= 7
    impacts = _match_impacts(issue)

    if resolved:
        mr_block = '不阻塞（已解决）'
    elif sev in ('blocker', 'critical'):
        mr_block = '阻塞'
    elif sev == 'major':
        mr_block = '可能阻塞（Major 未解决）'
    else:
        mr_block = '不阻塞'

    if resolved:
        rec_zh, rec_en = '同意合入 / 可关闭', 'Approve for merge / can be closed'
    elif sev in ('blocker', 'critical'):
        if is_new:
            rec_zh = '暂缓合入：新增 Blocker/Critical，需先修复或提供风险评估与绕行方案'
            rec_en = 'Hold: newly introduced Blocker/Critical; fix first or provide risk assessment and workaround'
        else:
            rec_zh = '暂缓合入：既有高风险缺陷仍未解决，需给出修复计划与验证证据'
            rec_en = 'Hold: existing unresolved high-severity issue; provide fix plan and verification evidence'
    elif sev == 'major':
        if is_new:
            rec_zh = '有条件同意：补充影响范围与回归测试证据后合入'
            rec_en = 'Conditional approval: merge after providing impact scope and regression test evidence'
        else:
            rec_zh = '需补充信息：既有 Major 缺陷，确认是否影响当前 MR 后再评审'
            rec_en = 'More info needed: existing Major issue; confirm MR impact before approval'
    elif sev in ('minor', 'trivial'):
        rec_zh, rec_en = '同意合入（低风险）', 'Approve for merge (low risk)'
    else:
        rec_zh, rec_en = '需补充严重度与影响范围后评审', 'Need severity and impact scope before review'

    kind_cn = '新增' if is_new else '既有'
    kind_en = 'new' if is_new else 'existing'
    sev_cn = {'blocker': 'Blocker', 'critical': 'Critical', 'major': 'Major',
              'minor': 'Minor', 'trivial': 'Trivial'}.get(sev, '未标注严重度')
    impact_cn = '、'.join(impacts) if impacts else '未识别到本地化/安全/OTA 直接影响'
    impact_en = ', '.join(impacts) if impacts else 'No direct impact on L10n/Security/OTA identified'

    comment_zh = (
        f"【CR 审批建议】{issue['id']}（{issue.get('title') or ''}）为{kind_cn}{sev_cn}缺陷，"
        f"当前状态 {status or '未知'}，模块 {issue.get('module') or '未分类'}。"
        f"MR 影响：{mr_block}。影响评估：{impact_cn}。建议：{rec_zh}。"
    )
    comment_en = (
        f"[CR Approval] {issue['id']} ({issue.get('title') or ''}) is {'a new' if is_new else 'an existing'} {sev_cn} issue, "
        f"status: {status or 'unknown'}, module: {issue.get('module') or 'unclassified'}. "
        f"MR impact: {'Blocks current MR' if mr_block == '阻塞' else ('May block current MR' if '可能' in mr_block else ('Not blocking (resolved)' if resolved else 'Not blocking'))}. "
        f"Impact: {impact_en}. Recommendation: {rec_en}."
    )

    return {
        'id': issue['id'],
        'found': True,
        'title': issue.get('title') or '',
        'project_key': issue.get('project_key') or '',
        'project_name': issue.get('project_name') or '',
        'module': issue.get('module') or '',
        'severity': sev or 'unknown',
        'severity_raw': issue.get('severity_raw') or '',
        'status': status,
        'resolved': resolved,
        'assignee': issue.get('assignee') or '',
        'created': issue.get('created') or '',
        'age_days': age_days,
        'is_new': is_new,
        'kind': kind_cn,
        'mr_block': mr_block,
        'impacts': impacts,
        'recommendation': rec_zh,
        'recommendation_en': rec_en,
        'comment_zh': comment_zh,
        'comment_en': comment_en,
        'url': issue.get('url') or '',
    }


def _fail_modules_for(key: str) -> set:
    try:
        from services import project_assistant as pa
        snap = pa.load_snapshot(key) or {}
        mods = snap.get('modules') or []
        out = set()
        for m in mods:
            if isinstance(m, dict) and str(m.get('status') or '').lower() in ('fail', 'failed', 'red'):
                if m.get('module'):
                    out.add(str(m['module']))
        return out
    except Exception as e:
        logger.debug('读取 FAIL 模块失败: %s', e)
        return set()


def build_approval(ids: List[str], today: Any = None) -> Dict[str, Any]:
    t = _today(today)
    ids = [str(x).upper() for x in (ids or []) if str(x).strip()]
    found = find_issues(ids)
    fail_cache: Dict[str, set] = {}
    items: List[Dict[str, Any]] = []
    for iid in ids:
        issue = found.get(iid)
        if not issue:
            items.append({
                'id': iid, 'found': False,
                'reason': '未在当前项目快照中找到该单号（可能快照过期或单号有误）',
                'comment_zh': f'【CR 审批建议】{iid} 未找到，请确认单号或先刷新对应项目状态快照。',
                'comment_en': f'[CR Approval] {iid} not found in current snapshots; please verify the ID or refresh the project snapshot.',
            })
            continue
        key = str(issue.get('project_key') or '')
        if key not in fail_cache:
            fail_cache[key] = _fail_modules_for(key)
        items.append(_analyze(issue, t, fail_cache[key]))

    found_items = [x for x in items if x.get('found')]
    counts = {
        'total': len(items),
        'found': len(found_items),
        'new': sum(1 for x in found_items if x.get('is_new')),
        'existing': sum(1 for x in found_items if not x.get('is_new')),
        'blocking': sum(1 for x in found_items if x.get('mr_block') == '阻塞'),
    }
    markdown = _render_markdown(items, counts, t)
    return {'items': items, 'counts': counts, 'markdown': markdown, 'date': t.strftime('%Y-%m-%d')}


def _render_markdown(items: List[Dict[str, Any]], counts: Dict[str, Any], t: datetime.date) -> str:
    if not items:
        return ('请提供 CR 单号，例如：`EKSANTOS-10291`（支持一次多个，逗号/空格/换行分隔）。\n\n'
                '我会输出审批表：新增/既有、严重度、是否阻塞当前 MR、是否影响本地化/安全/OTA，'
                '以及可直接复制的中英文审批意见。')
    lines = [f"## CR 审批助手 · {t.strftime('%Y-%m-%d')}", '',
             f"共 {counts['total']} 条：找到 {counts['found']} 条（新增 {counts['new']} / 既有 {counts['existing']}，"
             f"阻塞当前 MR {counts['blocking']} 条）", '']
    rows = ['| CR | 标题 | 新增/既有 | 严重度 | 状态 | 阻塞 MR | 影响面 | 建议 |',
            '|---|---|---|---|---|---|---|---|']
    for it in items:
        if not it.get('found'):
            rows.append(f"| {it['id']} | — | — | — | — | — | — | 未找到：{it.get('reason', '')} |")
            continue
        title = (it.get('title') or '').replace('|', '丨')[:40]
        rows.append(
            f"| {it['id']} | {title} | {it['kind']} | {it.get('severity_raw') or it['severity']} | "
            f"{it.get('status') or '—'} | {it['mr_block']} | {'、'.join(it.get('impacts') or []) or '—'} | "
            f"{it['recommendation']} |"
        )
    lines += rows + ['']
    for it in items:
        if not it.get('found'):
            continue
        lines += [f"### {it['id']}：{it['recommendation']}",
                  '',
                  f"- 模块：{it.get('module') or '未分类'}；负责人：{it.get('assignee') or '未指派'}；"
                  f"创建：{it.get('created') or '未知'}"
                  + (f"（{it['age_days']} 天前）" if it.get('age_days') is not None else ''),
                  f"- 中文审批意见（可直接复制）：{it['comment_zh']}",
                  f"- English comment: {it['comment_en']}",
                  '']
    return '\n'.join(lines).strip() + '\n'