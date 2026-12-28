# -*- coding: utf-8 -*-
"""等待回复雷达（v13.10.0）。

扫描本机 Outlook「已发送邮件」近 N 天，与收件箱（含已读）最近 M 封做会话 / 主题关联，
找出「发出后 ≥ min_days 个工作日仍未收到对方回复」的邮件，按等待时长排序，
并为每封生成一封可直接发送的中文 / 英文催办草稿（只出草稿，不自动发送）。

关键细节：本工具的所有外发邮件都会自动抄送自己（自有邮箱，见邮件发送配置 / 通讯录），
这些抄送副本会出现在收件箱且与会话同 ID —— 匹配回复时必须排除「发件人是我自己」的邮件，
否则每封邮件都会被误判为「已回复」。

公开 API::

    build_followups(user_id=1, min_days=2, days=14, today=None,
                    sent_items=None, inbox_index=None) -> dict
    build_reminder_draft(item, today=None) -> dict
    filter_by_who(items, who) -> list
"""
from __future__ import annotations

import datetime
import logging
import re
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_PREFIX_RE = re.compile(r'^(?:(?:RE|FW|FWD|AW|SV|回复|转发|答复)\s*[:：]?\s*)+', re.IGNORECASE)
_AUTO_RECIPIENT_HINTS = (
    'noreply', 'no-reply', 'donotreply', 'do-not-reply', 'mailer-daemon', 'postmaster',
    'notifications', 'notification', 'newsletter', 'no_reply',
)
_CJK_RE = re.compile(r'[\u4e00-\u9fff]')


def _as_date(value: Any) -> datetime.date:
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, str) and value.strip():
        for fmt in ('%Y-%m-%d', '%Y/%m/%d'):
            try:
                return datetime.datetime.strptime(value.strip()[:10], fmt).date()
            except ValueError:
                continue
    return datetime.date.today()


def _parse_dt(value: Any) -> Optional[datetime.datetime]:
    if isinstance(value, datetime.datetime):
        return value
    if not value:
        return None
    txt = str(value).strip()
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d', '%Y/%m/%d %H:%M:%S'):
        try:
            return datetime.datetime.strptime(txt[:19], fmt)
        except ValueError:
            continue
    return None


def _norm_subject(subject: str) -> str:
    s = str(subject or '').strip()
    prev = None
    while prev != s:
        prev = s
        s = _PREFIX_RE.sub('', s).strip()
    s = re.sub(r'\s+', ' ', s).lower()
    return s


def _self_emails(user_id: int = 1) -> set:
    out = set()
    try:
        from services import email_contacts
        hint = (email_contacts.self_email_hint() or '').strip().lower()
        if '@' in hint:
            out.add(hint)
        try:
            for c in email_contacts.list_contacts() or []:
                if c.get('is_self') and c.get('email'):
                    out.add(str(c['email']).strip().lower())
        except Exception:
            logger.debug('读取通讯录 self 邮箱失败', exc_info=True)
    except Exception as exc:
        logger.debug('读取 self 邮箱失败: %s', exc)
    if not out:
        # 通讯录未标 is_self：退回到发信配置里「抄送自己」用的自有邮箱 / 本机 Outlook 默认账号
        try:
            from services import mail_transport
            addr = (mail_transport.self_cc_address() or '').strip().lower()
            if '@' in addr:
                out.add(addr)
        except Exception as exc:
            logger.debug('读取抄送自有邮箱失败: %s', exc)
    if not out:
        try:
            from services import outlook_mail
            accounts = outlook_mail.list_accounts() or []
            if accounts and '@' in str(accounts[0]):
                out.add(str(accounts[0]).strip().lower())
        except Exception as exc:
            logger.debug('读取本机 Outlook 账号失败: %s', exc)
    return out


def _is_self_sender(mail: Dict[str, Any], self_emails: set) -> bool:
    addr = str(mail.get('sender') or '').strip().lower()
    if addr and '@' in addr and addr in self_emails:
        return True
    # Exchange 内部邮件 SenderEmailAddress 可能是 X500，退而比对显示名里的邮箱
    blob = f"{mail.get('sender') or ''} {mail.get('sender_name') or ''}".lower()
    for se in self_emails:
        if se and se in blob:
            return True
        local = se.split('@')[0] if '@' in se else ''
        if local and len(local) >= 5 and local in blob and addr and '@' not in addr:
            # 如 "Wang, Yongs (YS)" 之类的显示名
            return True
    return False


def _replied(sent: Dict[str, Any], inbox_index: List[Dict[str, Any]], self_emails: set) -> bool:
    """收件箱里是否有「对方（非我自己）」在发出之后发来的同会话 / 同主题邮件。"""
    sent_dt = _parse_dt(sent.get('sent_time'))
    conv = str(sent.get('conversation_id') or '').strip()
    norm_subj = _norm_subject(sent.get('subject') or '')
    for m in inbox_index or []:
        if _is_self_sender(m, self_emails):
            continue
        m_dt = _parse_dt(m.get('received_time'))
        if sent_dt and m_dt and m_dt < sent_dt:
            continue
        m_conv = str(m.get('conversation_id') or '').strip()
        if conv and m_conv and conv == m_conv:
            return True
        if norm_subj and _norm_subject(m.get('subject') or '') == norm_subj:
            return True
    return False


def _recipient_text(recipients: Any, fallback: str = '') -> str:
    names: List[str] = []
    for r in recipients or []:
        if isinstance(r, dict):
            nm = str(r.get('name') or '').strip()
            em = str(r.get('email') or '').strip()
            val = nm or em
            if val and val not in names:
                names.append(val)
    if names:
        return '、'.join(names[:4])
    return str(fallback or '').strip()


def _draft_target(recipients: Any, fallback: str = '') -> str:
    emails: List[str] = []
    names: List[str] = []
    for r in recipients or []:
        if not isinstance(r, dict):
            continue
        em = str(r.get('email') or '').strip()
        nm = str(r.get('name') or '').strip()
        if '@' in em and em.lower() not in [x.lower() for x in emails]:
            emails.append(em)
        elif nm:
            names.append(nm)
    if emails:
        return ', '.join(emails[:6])
    if names:
        return '、'.join(names[:4])
    return str(fallback or '').strip()


def _is_english(text: str) -> bool:
    s = str(text or '')
    if not s.strip():
        return False
    cjk = len(_CJK_RE.findall(s))
    letters = len(re.findall(r'[A-Za-z]', s))
    return cjk == 0 and letters >= 12


def build_reminder_draft(item: Dict[str, Any], today: Any = None) -> Dict[str, Any]:
    """为一封等待回复的邮件生成催办草稿（主题 Re: 原主题；不改动正文原意）。"""
    t = _as_date(today)
    subject = str(item.get('subject') or '').strip() or '(无主题)'
    sent_time = str(item.get('sent_time') or '').strip()
    sent_date = sent_time[:10] if len(sent_time) >= 10 else sent_time
    who = str(item.get('to') or '').strip() or '您好'
    first_who = re.split(r'[、,，;；]', who)[0].strip() if who else ''
    wait_txt = ''
    if item.get('wait_workdays') is not None:
        wait_txt = f"{item.get('wait_workdays')} 个工作日"
    snippet = str(item.get('snippet') or '').strip()
    to = str(item.get('draft_to') or item.get('to') or '').strip()
    re_subject = subject if _norm_subject(subject) == subject.lower().strip() and subject.lower().startswith('re:') else f"Re: {subject}"
    if _is_english(subject + ' ' + str(item.get('snippet') or '')):
        body = (
            f"Hi {first_who or 'there'},\n\n"
            f"Following up on my email sent on {sent_date or 'earlier'} regarding \"{subject}\" — "
            f"I haven't received a reply yet{(' (waiting about ' + wait_txt + ')') if wait_txt else ''}.\n\n"
            + (f"Quick recap: {snippet}\n\n" if snippet else '')
            + "Could you please share a quick update, or let me know when I can expect your reply? "
              "Happy to provide any additional information you need.\n\n"
              "If you have already replied, please disregard this reminder. Thanks!\n"
        )
    else:
        body = (
            f"{first_who or '您好'}：\n\n"
            f"关于「{subject}」（我于 {sent_date or '此前'} 发出），目前尚未收到回复"
            f"{('，已等待约 ' + wait_txt) if wait_txt else ''}，想跟您确认一下进展。\n\n"
            + (f"原邮件要点：{snippet}\n\n" if snippet else '')
            + "方便的话，请告知当前的进展或预计反馈时间；如果需要我补充任何信息，也请直接告诉我。\n\n"
              "如已回复或已在处理，请忽略此提醒，谢谢！\n"
        )
    return {
        'to': to,
        'subject': re_subject,
        'body': body,
        'body_html': '<div style="font-family:Microsoft YaHei,Arial,sans-serif;font-size:14px;line-height:1.7">'
                     + '<br><br>'.join(x.replace('&', '&amp;').replace('<', '&lt;') for x in body.split('\n\n'))
                     + '</div>',
    }


def _build_item(sent: Dict[str, Any], today: datetime.date) -> Dict[str, Any]:
    from services import inbox_brief
    from services.milestone_ready import working_days_between
    subject = str(sent.get('subject') or '').strip() or '(无主题)'
    body = str(sent.get('body') or '')
    sent_time = str(sent.get('sent_time') or '')
    sent_dt = _parse_dt(sent_time)
    sent_date = sent_dt.date() if sent_dt else today
    wait_days = max(0, (today - sent_date).days)
    wait_workdays = working_days_between(sent_date, today) if sent_date < today else 0
    tags = inbox_brief._detect_tags(subject, body)
    item = {
        'entry_id': str(sent.get('entry_id') or ''),
        'subject': subject,
        'to': _recipient_text(sent.get('recipients'), sent.get('to') or ''),
        'draft_to': _draft_target(sent.get('recipients'), sent.get('to') or ''),
        'sent_time': sent_time,
        'conversation_id': str(sent.get('conversation_id') or ''),
        'snippet': inbox_brief._clean_snippet(body, 120),
        'tags': tags,
        'project': tags[0] if tags else '',
        'wait_days': wait_days,
        'wait_workdays': wait_workdays,
    }
    item['draft'] = build_reminder_draft(item, today=today)
    return item


def _fetch_from_outlook(days: int):
    """返回 (sent, inbox_index, available, reason)。"""
    try:
        from services import outlook_mail
    except Exception as exc:
        return [], [], False, f'Outlook 模块不可用：{exc}'
    if not outlook_mail.available():
        return [], [], False, '本机未检测到 Outlook（需 Windows + 已安装桌面版 Outlook）'
    try:
        running = outlook_mail._outlook_running()
    except Exception:
        running = True
    if not running:
        return [], [], False, 'Outlook 未运行：打开桌面版 Outlook 后刷新即可查看等待回复的邮件'
    try:
        sent = outlook_mail.fetch_sent_items(days=days, limit=80) or []
        inbox = outlook_mail.fetch_mail_index(limit=300) or []
        return sent, inbox, True, ''
    except Exception as exc:
        logger.debug('读取已发送 / 收件箱失败: %s', exc)
        return [], [], False, f'读取 Outlook 邮件失败：{exc}'


def filter_by_who(items: List[Dict[str, Any]], who: str) -> List[Dict[str, Any]]:
    w = str(who or '').strip().lower()
    if not w:
        return list(items or [])
    out = []
    for it in items or []:
        hay = f"{it.get('to') or ''} {it.get('draft_to') or ''} {it.get('subject') or ''}".lower()
        if w in hay:
            out.append(it)
    return out


def build_followups(user_id: int = 1, min_days: int = 2, days: int = 14, today: Any = None,
                    sent_items: Optional[List[Dict[str, Any]]] = None,
                    inbox_index: Optional[List[Dict[str, Any]]] = None,
                    who: str = '') -> Dict[str, Any]:
    """列出等待回复的已发送邮件，并附催办草稿。传入 sent_items/inbox_index 时不读 Outlook。"""
    t = _as_date(today)
    now_txt = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
    try:
        min_days = max(0, int(min_days))
    except (TypeError, ValueError):
        min_days = 2
    try:
        days = max(1, min(int(days or 14), 60))
    except (TypeError, ValueError):
        days = 14

    available, reason = True, ''
    if sent_items is None or inbox_index is None:
        sent_items, inbox_index, available, reason = _fetch_from_outlook(days)
    sent_items = list(sent_items or [])
    inbox_index = list(inbox_index or [])
    self_emails = _self_emails(user_id)

    if not available:
        md = (f"# 等待回复雷达 · {t.strftime('%Y-%m-%d')}\n\n"
              f"- ⚠️ {reason}\n"
              "- 说明：需要本机 Outlook（已登录）才能读取已发送与收件箱做回复匹配。")
        return {'available': False, 'reason': reason, 'total': 0, 'fetched_at': now_txt,
                'items': [], 'counts': {}, 'projects': {}, 'min_days': min_days,
                'markdown': md}

    waiting: List[Dict[str, Any]] = []
    skipped_self = 0
    for s in sent_items:
        if not isinstance(s, dict):
            continue
        recips = s.get('recipients') or []
        emails = [str(r.get('email') or '').lower() for r in recips
                  if isinstance(r, dict) and r.get('email')]
        if emails and all(e in self_emails for e in emails):
            skipped_self += 1
            continue
        to_blob = (str(s.get('to') or '') + ' ' + ' '.join(emails)).lower()
        if any(h in to_blob for h in _AUTO_RECIPIENT_HINTS):
            skipped_self += 1
            continue
        if not str(s.get('subject') or '').strip() and not str(s.get('to') or '').strip():
            continue
        if _replied(s, inbox_index, self_emails):
            continue
        item = _build_item(s, t)
        if item['wait_workdays'] < min_days:
            continue
        waiting.append(item)

    waiting.sort(key=lambda x: (-x['wait_workdays'], -x['wait_days'], x['sent_time']))
    if who:
        waiting = filter_by_who(waiting, who)

    projects: Dict[str, int] = {}
    for it in waiting:
        if it['project']:
            projects[it['project']] = projects.get(it['project'], 0) + 1

    lines = [f"# 等待回复雷达 · {t.strftime('%Y-%m-%d')} {now_txt[11:]}", '']
    if not waiting:
        lines.append(f"- 近 {days} 天没有等待 ≥{min_days} 个工作日仍未回复的邮件")
    else:
        lines.append(f"共 **{len(waiting)} 封**已发送邮件等待回复 ≥{min_days} 个工作日（扫描已发送 {len(sent_items)} 封，"
                     f"已排除自动抄送自己的副本 {skipped_self} 封）")
        if projects:
            top = sorted(projects.items(), key=lambda kv: (-kv[1], kv[0]))
            lines.append('涉及项目：' + ' · '.join(f'{k} {v}' for k, v in top[:6]))
        lines.append('')
        for idx, it in enumerate(waiting[:12], 1):
            tag = f"［{it['project']}］" if it['project'] else ''
            when = it['sent_time'][5:16] if len(it['sent_time']) >= 16 else it['sent_time']
            lines.append(f"{idx}. **{tag}{it['subject']}** → {it['to'] or '（收件人未知）'}"
                         f"（发出 {when}，已等待 **{it['wait_workdays']} 个工作日** / {it['wait_days']} 天）")
            if it['snippet']:
                lines.append(f"   - 原文摘要：{it['snippet']}")
        if len(waiting) > 12:
            lines.append(f"- 其余 {len(waiting) - 12} 封见页面 /follow-ups")
        lines.append('')
        lines.append('（页面 /follow-ups 可一键生成催办邮件并通过本机 Outlook 发送；也可说「催一下丰华」）')

    md = '\n'.join(lines).strip() + '\n'
    return {
        'available': True, 'reason': '', 'total': len(waiting), 'fetched_at': now_txt,
        'items': waiting, 'counts': {'waiting': len(waiting), 'scanned_sent': len(sent_items),
                                     'excluded_self': skipped_self},
        'projects': projects, 'min_days': min_days, 'days': days, 'markdown': md,
    }