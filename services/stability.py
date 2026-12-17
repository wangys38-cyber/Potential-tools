# -*- coding: utf-8 -*-
"""稳定性问题专项：从 CR 标题检索死机 / 重启 / 冻屏 / 崩溃类问题。

日报、周报共用同一套关键词与排序，避免各写一份正则导致口径漂移。
快照生成时对全量 CR 跑一遍 `scan()` 并把结果存进 `snap['stability']`，
渲染时不回读 CSV、不再请求 Jira。

为什么按标题匹配而不是全字段：
- eDart 的 Summary 是问题现象的第一现场，正文/评论里出现「重启」多为复现步骤；
- Component、Labels 里出现 reboot/test 噪声大，容易把压测、重启测试用例误判成缺陷。
标题命中后再用模块名做辅助判断，是精度和召回的折中。
"""
import datetime
import re

from services import org_profile

# 类别 → 关键词。顺序即展示顺序；一条 CR 可同时命中多类（如「死机后重启」）。
CATEGORY_RULES = (
    ('hang', ('死机', '宕机', '卡死', '无响应', '无反应',
              'hang', 'freeze', 'frozen', 'unresponsive', 'not respond', 'no response')),
    ('reboot', ('重启', 'reboot', 'restart')),
    ('screen', ('冻屏', '卡屏', '屏幕冻结', '画面冻结', '黑屏', '白屏',
                'screen freeze', 'frozen screen', 'black screen', 'white screen')),
    ('crash', ('崩溃', '闪退', 'crash')),
)

CATEGORY_LABELS = {
    'hang': '死机/卡死',
    'reboot': '重启',
    'screen': '冻屏/黑屏',
    'crash': '崩溃/闪退',
}

# 与 pa_common 的已解决口径保持一致：Verified 也算已关闭，否则日报会把
# 已验收的单子继续挂在专项里，越积越多。
_RESOLVED_STATUSES = {
    'resolved', 'closed', 'verified', 'done', 'fixed', 'rejected',
    "won't fix", 'wontfix', 'duplicate', 'cannot reproduce', 'not a bug',
}
_SEVERITY_ORDER = {'blocker': 0, 'critical': 1, 'major': 2, 'minor': 3, 'trivial': 4}
_EN_WORD_RE = re.compile(r'^[a-z][a-z\s-]*$')
# "hang up" 是挂断电话，不是死机；只有标题里同时出现中文死机类描述时才仍算 hang。
_HANGUP_RE = re.compile(r'hang(?:s|ing)?\s*up')
_HANG_CN = ('死机', '宕机', '卡死', '无响应', '无反应', '冻屏', '黑屏', '白屏')


def _field(item, *names):
    for name in names:
        value = item.get(name)
        if value not in (None, ''):
            return value
    return ''


def _normalize(text):
    return str(text or '').strip().lower()


def _match_category(text):
    """返回命中的类别列表；英文按词边界匹配，避免 restart 命中 restartable。"""
    text = _normalize(text)
    if not text:
        return []
    hits = []
    hangup_only = bool(_HANGUP_RE.search(text)) and not any(w in text for w in _HANG_CN)
    for key, words in CATEGORY_RULES:
        for word in words:
            if key == 'hang' and word == 'hang' and hangup_only:
                continue
            if _EN_WORD_RE.match(word):
                if re.search(r'(?<![a-z])' + re.escape(word) + r'(?:e?s|ed|ing)?(?![a-z])', text):
                    hits.append(key)
                    break
            elif word in text:
                hits.append(key)
                break
    return hits


def _is_resolved(status):
    return _normalize(status) in _RESOLVED_STATUSES


def _severity(item):
    raw = _normalize(_field(item, 'severity', 'sev', 'sev_raw'))
    if raw in _SEVERITY_ORDER:
        return raw
    # eDart 的中文/英文档位偶尔混用，做一次归并
    if raw in ('p0', 'block'):
        return 'blocker'
    if raw in ('p1', 'critical'):
        return 'critical'
    return 'unknown'


def _created(item):
    return str(_field(item, 'create_date', 'created', 'created_date') or '').strip()


def _age_days(created, today):
    try:
        day = datetime.datetime.strptime(created[:10], '%Y-%m-%d').date()
    except (ValueError, TypeError):
        return None
    return max((today - day).days, 0)


def _short_owner(value):
    return org_profile.short_account(value) or '-'


def _clip(text, limit=70):
    text = str(text or '').replace('|', '/')
    return text if len(text) <= limit else text[:limit] + '…'


def _brief(item):
    """把快照/CSV/BC 清单里字段名不一致的单子归一成同一结构。"""
    title = str(_field(item, 'title', 'summary') or '').strip()
    return {
        'issue_id': str(_field(item, 'issue_id', 'id', 'key') or '').strip(),
        'title': title,
        'module': str(_field(item, 'module', 'component') or '').strip(),
        'status': str(_field(item, 'status') or '').strip(),
        'severity': _severity(item),
        'developer': str(_field(item, 'developer', 'assignee') or '').strip(),
        'created': _created(item),
        'categories': _match_category(title),
        'unresolved': not _is_resolved(_field(item, 'status')),
    }


def scan(issues, limit=50):
    """扫描全量 CR，返回稳定性命中清单。

    limit 只截断展示用的 items，total/unresolved/by_category 始终按全量统计。
    """
    hits = []
    for item in issues or []:
        brief = _brief(item)
        if brief['categories']:
            hits.append(brief)

    # 先按创建时间新→旧，再按「未解决优先、严重度高优先」稳定排序，
    # 这样同档位内仍然是新单在前。
    hits.sort(key=lambda h: h['created'], reverse=True)
    hits.sort(key=lambda h: (0 if h['unresolved'] else 1,
                             _SEVERITY_ORDER.get(h['severity'], len(_SEVERITY_ORDER))))

    by_category = {key: 0 for key, _ in CATEGORY_RULES}
    for hit in hits:
        for key in hit['categories']:
            by_category[key] += 1

    return {
        'total': len(hits),
        'unresolved': sum(1 for h in hits if h['unresolved']),
        'by_category': by_category,
        'items': hits[:limit],
        'truncated': len(hits) > limit,
    }


def _fallback_issues(snap):
    """旧快照没有 stability 字段时的兜底：BC 清单 + 各模块 Top5（均为已存标题的子集）。"""
    seen, out = set(), []

    def _add(item):
        key = _field(item, 'issue_id', 'id', 'key')
        if not key or key in seen:
            return
        seen.add(key)
        out.append(item)

    for item in snap.get('unresolved_bc') or []:
        _add(item)
    for module in snap.get('modules') or []:
        for item in module.get('top_list') or []:
            _add(item)
    return out


_STABILITY_Q = re.compile(
    r'稳定性|稳定度|死机|宕机|重启|卡死|冻屏|黑屏|白屏|崩溃|闪退'
    r'|(?<![a-z0-9])(?:hang|reboot|restart|crash|freeze|frozen|unresponsive)(?![a-z0-9])',
    re.I)


def is_stability_question(question):
    """问题是否在问稳定性（死机 / 重启 / 冻屏 / 崩溃）类问题。"""
    return bool(_STABILITY_Q.search(question or ''))


def answer_for_project(project_key):
    """按项目 key 生成稳定性问题的确定性回答（知识库问答 / 智能体工具共用）。"""
    try:
        from services.pa_snapshot import load_snapshot
    except Exception:
        return None
    snap = load_snapshot(project_key) or {}
    if not snap:
        return None
    name = snap.get('project_name') or project_key
    data = snap.get('stability')
    sampled = False
    if not data:
        data = scan(_fallback_issues(snap))
        sampled = True

    total = int(data.get('total') or 0)
    unresolved = int(data.get('unresolved') or 0)
    by_cat = data.get('by_category') or {}
    as_of = str(snap.get('generated_at') or '')[:16].replace('T', ' ')

    if not total:
        return ('**%s 的稳定性问题**：当前快照（数据时间 %s）的 CR 标题中没有检索到死机、重启、'
                '冻屏、崩溃类问题。' % (name, as_of or '—'))

    parts = '、'.join('%s %d' % (CATEGORY_LABELS[k], int(by_cat.get(k) or 0))
                     for k, _ in CATEGORY_RULES)
    lines = ['**%s 的稳定性问题**：历史累计命中 %d 条（%s），其中未解决 **%d** 条（数据时间 %s）。'
             % (name, total, parts, unresolved, as_of or '—'), '']
    if sampled:
        lines.append('注：本快照未包含全量稳定性扫描，以下仅覆盖未解决 BC 与各模块 Top CR。')
        lines.append('')

    pending = [h for h in (data.get('items') or []) if h.get('unresolved')]
    if pending:
        lines.append('| CR | 问题 | 类型 | 模块 | 状态 | 严重度 |')
        lines.append('|---|---|---|---|---|---|')
        for h in pending:
            lines.append('| %s | %s | %s | %s | %s | %s |' % (
                h.get('issue_id') or '-',
                _clip(h.get('title'), 50),
                '/'.join(CATEGORY_LABELS.get(c, c) for c in (h.get('categories') or [])) or '-',
                (h.get('module') or '-').replace('|', '/'),
                h.get('status') or '-',
                (h.get('severity') or 'unknown').capitalize()))
        lines.append('')
        if unresolved > len(pending):
            lines.append('（仅列出快照中的前 %d 条未解决项，完整清单见项目助手 / CR 项目。）' % len(pending))
            lines.append('')
    else:
        lines.append('未解决项为 0。')
        lines.append('')
    lines.append('口径：按 CR 标题关键词（死机/卡死/重启/冻屏/黑屏/白屏/崩溃/闪退）检索；'
                 '已关闭（含 Verified）不计入未解决。')
    return '\n'.join(lines)


def render(snap):
    """返回日报/周报可直接 extend 的 Markdown 行；无命中时也保留模块，避免读报告的人
    误以为「这期没查」。"""
    data = snap.get('stability')
    sampled = False
    if not data:
        data = scan(_fallback_issues(snap))
        sampled = True

    total = data.get('total', 0)
    unresolved = data.get('unresolved', 0)
    by_category = data.get('by_category') or {}

    today = datetime.date.today()
    generated = str(snap.get('generated_at') or '')[:10]
    try:
        today = datetime.datetime.strptime(generated, '%Y-%m-%d').date()
    except (ValueError, TypeError):
        pass

    lines = ['### 2.1 稳定性问题专项（死机 / 重启 / 冻屏）', '']
    if sampled:
        lines.append('> 本快照未包含全量稳定性扫描结果，以下仅覆盖未解决 BC 与各模块 Top CR，'
                     '建议重建项目快照后再看完整口径。')
        lines.append('')

    if not total:
        lines.append('> 本期 CR 标题中未检索到死机、重启、冻屏类问题。')
        lines.append('')
        return lines

    parts = [f'{CATEGORY_LABELS[key]} {by_category.get(key, 0)}' for key, _ in CATEGORY_RULES]
    lines.append(f'> 从 CR 标题检索：历史累计命中 **{total}** 条（{"、".join(parts)}），'
                 f'其中未解决 **{unresolved}** 条；下表仅列未解决项。')
    lines.append('')

    lines.append('| CR | 问题 | 类型 | 模块 | 状态 | 严重度 | 负责人 | 未解决天数 |')
    lines.append('| --- | --- | --- | --- | --- | --- | --- | --- |')

    for hit in data.get('items') or []:
        if not hit.get('unresolved'):
            continue
        age = _age_days(hit.get('created'), today)
        lines.append('| {id} | {title} | {cats} | {module} | {status} | {sev} | {owner} | {age} |'.format(
            id=hit.get('issue_id') or '-',
            title=_clip(hit.get('title')),
            cats='/'.join(CATEGORY_LABELS.get(c, c) for c in hit.get('categories') or []),
            module=(hit.get('module') or '-').replace('|', '/'),
            status=hit.get('status') or '-',
            sev=(hit.get('severity') or 'unknown').capitalize(),
            owner=_short_owner(hit.get('developer')),
            age='-' if age is None else age,
        ))

    if unresolved == 0:
        lines.append('| - | 本期命中项均已关闭 | - | - | - | - | - | - |')
    lines.append('')

    if data.get('truncated'):
        lines.append(f'> 仅展示前 {len(data.get("items") or [])} 条，完整清单见 CR 项目。')
        lines.append('')
    return lines
