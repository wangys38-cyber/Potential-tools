# -*- coding: utf-8 -*-
"""收件箱智能简报（v13.9.0）。

读取本机 Outlook 收件箱的未读邮件（只读，不改已读状态），用规则把每封邮件分成
「需回复 / 待办 / 知会」三类，识别项目标签、截止提示，生成可直接阅读或语音播报的
Markdown 简报。纯规则、不调大模型；Outlook 不可用时明确说明原因，不抛异常。

公开 API::

    build_inbox_brief(user_id=1, limit=20, today=None, items=None) -> dict
    explain_item(item) -> dict          # 单封邮件分类（测试 / 复用）
    to_action_title(item) -> str        # 邮件 → 行动项标题
"""
from __future__ import annotations

import datetime
import logging
import re
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# 项目 / 专题标签（命中即打标）
_TAG_RULES = (
    ('Santos', ('santos', 'eksantos')),
    ('Arceau Lite', ('arceau', 'ekarceault')),
    ('Pasha', ('pasha', 'ekpasha')),
    ('Atlas', ('atlas', 'ekatlas')),
    ('Harmony', ('harmony', 'ekharmony')),
    ('Andes', ('andes', 'ekandes')),
    ('MR1', ('mr1', 'mr 1')),
    ('MR0', ('mr0', 'mr 0')),
    ('NFC', ('nfc', 'fidesmo')),
    ('AI Health', ('ai health', 'ai-health')),
    ('Qira', ('qira',)),
    ('ODM', ('zhouhai', '舟海', 'odm')),
    ('OTA', ('ota', 'campaign')),
    ('iOS', ('testflight', 'app store', 'bundle id', 'ios ')),
)

_AUTO_SENDER_HINTS = (
    'noreply', 'no-reply', 'donotreply', 'do-not-reply', 'notification', 'notifications',
    'newsletter', 'mailer', 'mailer-daemon', 'postmaster', 'alert', 'jira', 'confluence',
    'atlassian', 'github', 'linkedin', 'service', 'system', 'automated', 'auto-reply',
    '自动', '通知', '系统', '订阅',
)

_REPLY_HINTS = (
    '?', '？', '请确认', '请回复', '请提供', '请评估', '请反馈', '请给意见', '请指示',
    '请安排', '请跟进', '能否', '是否可以', '是否同意', '是否确认', '什么时候', '确认一下',
    'please confirm', 'please provide', 'please advise', 'please review', 'please reply',
    'please comment', 'could you', 'can you', 'would you', 'need your', 'your input',
    'your feedback', 'your approval', 'approval', 'approve', 'any update', 'eta',
)

_TODO_HINTS = (
    '请', '需要你', '需要您', '需要', '安排', '提交', '发送', '准备', '更新', '跟进', '完成',
    'deadline', 'due', 'action', 'todo', 'to do', 'must', 'please', 'need to', 'submit',
    'prepare', 'send ', 'update ', 'follow up', 'assign', 'review', 'fix',
)

_NOISE_HINTS = ('unsubscribe', '退订', 'view in browser', 'web version', '营销', '广告')

_DEADLINE_SPECIFIC_RE = re.compile(
    r'(\d{4}-\d{2}-\d{2}|\d{1,2}月\d{1,2}日|\d{1,2}/\d{1,2}|'
    r'\bEOD\b|\bCOB\b|\bASAP\b|\btoday\b|\btomorrow\b|\bby\s+(?:today|tomorrow|[A-Za-z]+day)\b)',
    re.IGNORECASE,
)
_DEADLINE_RELATIVE_RE = re.compile(
    r'(今天内|今天|明天|后天|本周内|本周[一二三四五六日天]|下周[一二三四五六日天]|月底)'
)

_QUOTE_LINE_RE = re.compile(
    r'^(?:>|-----Original Message|From:|发件人[:：]|Sent:|发送时间[:：]|To:|收件人[:：]|'
    r'Subject:|主题[:：]|在.{0,20}写道[:：]|Begin forwarded message)',
    re.IGNORECASE,
)


def _as_date(value: Any) -> datetime.date:
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return datetime.datetime.strptime(value.strip()[:10], '%Y-%m-%d').date()
        except ValueError:
            pass
    return datetime.date.today()


def _is_auto_sender(sender: str, sender_name: str, subject: str, body: str) -> bool:
    addr = str(sender or '').strip().lower()
    local = addr.split('@')[0] if '@' in addr else addr
    name = str(sender_name or '').strip().lower()
    hay = f'{local} {name}'
    if any(h in hay for h in _AUTO_SENDER_HINTS):
        return True
    text = f'{subject}\n{body}'.lower()
    if any(h in text for h in _NOISE_HINTS):
        return True
    return False


def _clean_snippet(body: str, limit: int = 120) -> str:
    lines: List[str] = []
    for raw in str(body or '').replace('\r', '\n').split('\n'):
        line = raw.strip()
        if not line or _QUOTE_LINE_RE.match(line):
            if lines and _QUOTE_LINE_RE.match(line):
                break
            continue
        lines.append(line)
        if sum(len(x) for x in lines) > limit * 2:
            break
    text = ' '.join(lines)
    text = re.sub(r'https?://\S+', '', text)
    text = re.sub(r'\s+', ' ', text).strip()
    if len(text) > limit:
        text = text[:limit].rstrip() + '…'
    return text


def _detect_tags(subject: str, body: str) -> List[str]:
    hay = f'{subject}\n{body}'.lower()
    tags: List[str] = []
    for label, kws in _TAG_RULES:
        if any(k in hay for k in kws):
            tags.append(label)
    return tags


def _detect_deadline(subject: str, body: str) -> str:
    text = f'{subject}\n{body}'
    m = _DEADLINE_SPECIFIC_RE.search(text) or _DEADLINE_RELATIVE_RE.search(text)
    return m.group(0).strip() if m else ''


def explain_item(item: Dict[str, Any]) -> Dict[str, Any]:
    """给一封邮件打分类、项目标签、截止提示与摘要。"""
    subject = str(item.get('subject') or '').strip() or '(无主题)'
    body = str(item.get('body') or '')
    sender = str(item.get('sender') or '').strip()
    sender_name = str(item.get('sender_name') or '').strip()
    who = sender_name or sender or '未知发件人'
    received = str(item.get('received_time') or '')
    tags = _detect_tags(subject, body)
    deadline = _detect_deadline(subject, body)
    auto = _is_auto_sender(sender, sender_name, subject, body)
    hay = f'{subject}\n{body}'.lower()

    if auto:
        category = 'fyi'
    elif any(k in hay for k in _REPLY_HINTS):
        category = 'reply'
    elif any(k in hay for k in _TODO_HINTS):
        category = 'todo'
    else:
        category = 'fyi'

    label = {'reply': '需回复', 'todo': '待办', 'fyi': '知会'}[category]
    return {
        'entry_id': str(item.get('entry_id') or ''),
        'subject': subject,
        'sender': sender,
        'sender_name': sender_name,
        'who': who,
        'received_time': received,
        'snippet': _clean_snippet(body),
        'category': category,
        'category_label': label,
        'is_auto': auto,
        'tags': tags,
        'project': tags[0] if tags else '',
        'deadline': deadline,
        'outlook_hint': _hint_for(category, who, subject, deadline, tags),
    }


def _hint_for(category: str, who: str, subject: str, deadline: str, tags: List[str]) -> str:
    tag_txt = f"［{'/'.join(tags[:2])}］" if tags else ''
    if category == 'reply':
        due = f"，截止提示：{deadline}" if deadline else ''
        return f"回复 {who}{tag_txt}{due}"
    if category == 'todo':
        due = f"（{deadline}）" if deadline else ''
        return f"跟进 {who} 的请求{due}，必要时转行动项"
    return '知会即可，可稍后归档'


def _fetch_unread(limit: int) -> tuple:
    """返回 (items, available, reason)。"""
    try:
        from services import outlook_mail
    except Exception as e:  # pragma: no cover - 环境缺库
        logger.debug('导入 outlook_mail 失败: %s', e)
        return [], False, 'Outlook 模块不可用'
    try:
        if not outlook_mail.available():
            return [], False, '本机未检测到 Outlook（需 Windows + 已安装桌面版 Outlook）'
        try:
            running = outlook_mail._outlook_running()
        except Exception as e:
            logger.debug('检查 Outlook 进程失败: %s', e)
            running = True
        if not running:
            return [], False, 'Outlook 未运行：打开桌面版 Outlook 后刷新即可读取未读邮件'
        items = outlook_mail.fetch_recent_inbox(limit=limit) or []
        return items, True, ''
    except Exception as e:
        logger.debug('读取 Outlook 未读邮件失败: %s', e)
        return [], False, f'读取 Outlook 收件箱失败：{e}'


def build_inbox_brief(user_id: int = 1, limit: int = 20, today: Any = None,
                      items: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """生成未读邮件简报。传入 items 时跳过 Outlook 读取（测试 / 回放用）。"""
    t = _as_date(today)
    now_txt = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
    available = True
    reason = ''
    if items is None:
        try:
            limit = max(1, min(int(limit or 20), 60))
        except (TypeError, ValueError):
            limit = 20
        items, available, reason = _fetch_unread(limit)
    else:
        items = list(items or [])

    if not available:
        md = (f"# 收件箱简报 · {t.strftime('%Y-%m-%d')}\n\n"
              f"- ⚠️ {reason}\n"
              "- 说明：收件箱简报只读取本机 Outlook 的未读邮件，不会修改已读状态。")
        return {'available': False, 'reason': reason, 'total': 0,
                'fetched_at': now_txt, 'counts': {'reply': 0, 'todo': 0, 'fyi': 0},
                'items': [], 'groups': {'reply': [], 'todo': [], 'fyi': []},
                'projects': {}, 'markdown': md}

    analyzed = [explain_item(x) for x in items if isinstance(x, dict)]
    groups: Dict[str, List[Dict[str, Any]]] = {'reply': [], 'todo': [], 'fyi': []}
    projects: Dict[str, int] = {}
    for it in analyzed:
        groups[it['category']].append(it)
        for tag in it['tags'][:1]:
            projects[tag] = projects.get(tag, 0) + 1

    counts = {'reply': len(groups['reply']), 'todo': len(groups['todo']),
              'fyi': len(groups['fyi'])}

    lines = [f"# 收件箱简报 · {t.strftime('%Y-%m-%d')} {now_txt[11:]}", '']
    if not analyzed:
        lines.append('- 收件箱当前没有未读邮件')
    else:
        lines.append(f"未读邮件 **{len(analyzed)} 封**：需回复 {counts['reply']} · 待办 {counts['todo']} · 知会 {counts['fyi']}")
        if projects:
            top = sorted(projects.items(), key=lambda kv: (-kv[1], kv[0]))
            lines.append('涉及项目：' + ' · '.join(f'{k} {v}' for k, v in top[:6]))
        lines.append('')
        titles = (('reply', '一、需要你回复'), ('todo', '二、待办 / 需要行动'), ('fyi', '三、知会 / 可稍后处理'))
        num = 0
        for cat, title in titles:
            bucket = groups[cat]
            if not bucket:
                continue
            num += 1
            lines.append(f'## {title}（{len(bucket)} 封）')
            for it in bucket[:12]:
                tag = f"［{it['project']}］" if it['project'] else ''
                when = it['received_time'][5:16] if len(it['received_time']) >= 16 else it['received_time']
                lines.append(f"- **{it['who']}**：{tag}{it['subject']}（{when}）")
                if it['snippet']:
                    lines.append(f"  - 摘要：{it['snippet']}")
                lines.append(f"  - 建议：{it['outlook_hint']}")
            if len(bucket) > 12:
                lines.append(f"- 其余 {len(bucket) - 12} 封见收件箱")
            lines.append('')
        if num == 0:
            lines.append('- 没有可归类的未读邮件')
        lines.append('（页面 /inbox-brief 可逐封转行动项或标记已读；也可对口述「收件箱简报」直接听语音播报）')

    md = '\n'.join(lines).strip() + '\n'
    return {
        'available': True, 'reason': '', 'total': len(analyzed),
        'fetched_at': now_txt, 'counts': counts, 'items': analyzed,
        'groups': groups, 'projects': projects, 'markdown': md,
    }


def to_action_title(item: Dict[str, Any]) -> str:
    """把一封邮件压成行动项标题：优先用主题，去掉 Re/Fw 前缀并截断。"""
    subject = str(item.get('subject') or '').strip()
    subject = re.sub(r'^(?:(?:RE|FW|FWD|回复|转发)\s*[:：]\s*)+', '', subject, flags=re.IGNORECASE).strip()
    if not subject:
        subject = '处理邮件'
    if len(subject) > 90:
        subject = subject[:90] + '…'
    return subject