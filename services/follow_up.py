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
import json
import logging
import os
import re
import threading
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_PREFIX_RE = re.compile(r'^(?:(?:RE|FW|FWD|AW|SV|回复|转发|答复)\s*[:：]?\s*)+', re.IGNORECASE)
_AUTO_RECIPIENT_HINTS = (
    'noreply', 'no-reply', 'donotreply', 'do-not-reply', 'mailer-daemon', 'postmaster',
    'notifications', 'notification', 'newsletter', 'no_reply',
)
_CJK_RE = re.compile(r'[\u4e00-\u9fff]')

# ==================== Outlook 索引缓存（v13.11.0） ====================
# 已发送 80 封 + 收件箱 300 封索引一次扫描要 5~10 秒（COM 逐封读取）；
# 5 分钟内复用同一份结果，并发请求只扫一次；发信后主动失效，保证刚发的邮件立刻可见。
_MAIL_CACHE_TTL = 300
_MAIL_CACHE_TTL_DOWN = 15
_SCAN_LOCK = threading.Lock()
_MAIL_CACHE: Dict[str, Any] = {
    'ts': 0.0, 'days': 0, 'sent': [], 'inbox': [],
    'available': False, 'reason': '', 'ttl': _MAIL_CACHE_TTL, 'disk_checked': False,
}


def _cache_dir() -> str:
    db_dir = (os.environ.get('DB_DIR') or '').strip()
    if db_dir:
        return db_dir
    return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data')


def _cache_file() -> str:
    return os.path.join(_cache_dir(), 'mail_index_cache.json')


def _save_disk_cache(c: Dict[str, Any]) -> None:
    try:
        path = _cache_file()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + '.tmp'
        payload = {'ts': c['ts'], 'days': c['days'], 'sent': c['sent'], 'inbox': c['inbox']}
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(payload, fh, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception as exc:
        logger.debug('写入邮件索引缓存失败: %s', exc)


def _load_disk_cache() -> bool:
    """进程重启后 5 分钟内仍可直接复用上一份索引，免去冷启动的 COM 全量扫描。"""
    try:
        path = _cache_file()
        if not os.path.exists(path):
            return False
        with open(path, encoding='utf-8') as fh:
            data = json.load(fh)
        ts = float(data.get('ts') or 0)
        if not ts or time.time() - ts >= _MAIL_CACHE_TTL or not isinstance(data.get('sent'), list):
            return False
        _MAIL_CACHE.update({'ts': ts, 'days': int(data.get('days') or 14),
                            'sent': data.get('sent') or [], 'inbox': data.get('inbox') or [],
                            'available': True, 'reason': '', 'ttl': _MAIL_CACHE_TTL})
        return True
    except Exception as exc:
        logger.debug('读取邮件索引缓存失败: %s', exc)
        return False


def invalidate_mail_cache() -> None:
    """发信 / 手动刷新后清空索引缓存（内存 + 落盘）。"""
    with _SCAN_LOCK:
        _MAIL_CACHE.update({'ts': 0.0, 'days': 0, 'sent': [], 'inbox': [],
                            'available': False, 'reason': '', 'ttl': _MAIL_CACHE_TTL,
                            'disk_checked': True})
    try:
        path = _cache_file()
        if os.path.exists(path):
            os.remove(path)
    except OSError as exc:
        logger.debug('清理邮件索引缓存文件失败: %s', exc)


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


def _scan_outlook(days: int):
    """真正去读本机 Outlook（COM）；返回 (sent, inbox_index, available, reason)。"""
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


def _fetch_from_outlook(days: int):
    """带 5 分钟缓存的 Outlook 扫描：同一份索引 5 分钟内只扫一次（并发也只扫一次）。"""
    days = max(1, int(days or 14))
    c = _MAIL_CACHE
    now = time.time()
    if not c.get('disk_checked'):
        c['disk_checked'] = True
        if not c['ts']:
            _load_disk_cache()
    if c['ts'] and (now - c['ts'] < c['ttl']) and c['days'] >= days:
        return list(c['sent']), list(c['inbox']), c['available'], c['reason']
    with _SCAN_LOCK:
        now = time.time()
        if c['ts'] and (now - c['ts'] < c['ttl']) and c['days'] >= days:
            return list(c['sent']), list(c['inbox']), c['available'], c['reason']
        sent, inbox, available, reason = _scan_outlook(days)
        if available:
            c.update({'ts': time.time(), 'days': days, 'sent': sent, 'inbox': inbox,
                      'available': True, 'reason': '', 'ttl': _MAIL_CACHE_TTL})
            _save_disk_cache(c)
        else:
            c.update({'ts': time.time(), 'days': days, 'sent': [], 'inbox': [],
                      'available': False, 'reason': reason, 'ttl': _MAIL_CACHE_TTL_DOWN})
        return list(sent), list(inbox), available, reason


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


# ==================== 沟通画像：按人看回复（v13.11.0） ====================

def _fmt_hours(h: Optional[float]) -> str:
    if h is None:
        return '—'
    if h < 1:
        return f'{max(1, int(round(h * 60)))} 分钟'
    if h < 48:
        return f'{h:.1f} 小时'
    return f'{h / 24:.1f} 天'


def _reply_delay_hours(sent: Dict[str, Any], inbox_index: List[Dict[str, Any]],
                       self_emails: set) -> Optional[float]:
    """对方（非自己）在该封发出后首次回复的时间差（小时）；没回复返回 None。"""
    sent_dt = _parse_dt(sent.get('sent_time'))
    if not sent_dt:
        return None
    conv = str(sent.get('conversation_id') or '').strip()
    norm = _norm_subject(sent.get('subject') or '')
    earliest = None
    for m in inbox_index or []:
        if _is_self_sender(m, self_emails):
            continue
        m_dt = _parse_dt(m.get('received_time'))
        if not m_dt or m_dt < sent_dt:
            continue
        m_conv = str(m.get('conversation_id') or '').strip()
        if (conv and m_conv and conv == m_conv) or (norm and _norm_subject(m.get('subject') or '') == norm):
            if earliest is None or m_dt < earliest:
                earliest = m_dt
    if earliest is None:
        return None
    return max(0.0, (earliest - sent_dt).total_seconds() / 3600.0)


def _sent_targets(sent: Dict[str, Any], self_emails: set) -> List[Dict[str, str]]:
    """一封已发送邮件的外部收件人（去重；排除自己和自动通知地址）。"""
    out: List[Dict[str, str]] = []
    seen = set()
    for r in sent.get('recipients') or []:
        if not isinstance(r, dict):
            continue
        email = str(r.get('email') or '').strip().lower()
        name = str(r.get('name') or '').strip()
        if email and email in self_emails:
            continue
        blob = (name + ' ' + email).lower()
        if any(h in blob for h in _AUTO_RECIPIENT_HINTS):
            continue
        key = email or name
        if not key:
            continue
        if key in seen:
            continue
        seen.add(key)
        out.append({'key': key, 'name': name, 'email': email if '@' in email else ''})
    if not out and not sent.get('recipients'):
        # 部分邮件只拿到 To 显示名（无 Recipients 集合）
        txt = str(sent.get('to') or '').strip()
        for part in re.split(r'[;,；，]', txt):
            nm = part.strip()
            if not nm:
                continue
            low = nm.lower()
            if low in self_emails or any(h in low for h in _AUTO_RECIPIENT_HINTS):
                continue
            if nm in seen:
                continue
            seen.add(nm)
            out.append({'key': nm, 'name': nm, 'email': nm if '@' in nm else ''})
    return out


def build_contact_profiles(user_id: int = 1, days: int = 14, today: Any = None,
                           sent_items: Optional[List[Dict[str, Any]]] = None,
                           inbox_index: Optional[List[Dict[str, Any]]] = None,
                           self_emails: Optional[set] = None,
                           who: str = '', refresh: bool = False) -> Dict[str, Any]:
    """按联系人聚合往来与回复情况：发出数、已回复数、平均回复时长、未回复数、最近联系。"""
    t = _as_date(today)
    now_txt = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
    try:
        days = max(1, min(int(days or 14), 60))
    except (TypeError, ValueError):
        days = 14
    available, reason = True, ''
    if sent_items is None or inbox_index is None:
        if refresh:
            invalidate_mail_cache()
        sent_items, inbox_index, available, reason = _fetch_from_outlook(days)
    sent_items = list(sent_items or [])
    inbox_index = list(inbox_index or [])
    if self_emails is None:
        self_emails = _self_emails(user_id)

    if not available:
        md = (f"# 沟通画像（按人回复统计）· {t.strftime('%Y-%m-%d')}\n\n"
              f"- ⚠️ {reason}\n"
              "- 说明：需要本机 Outlook（已登录）才能读取已发送与收件箱统计回复情况。")
        return {'available': False, 'reason': reason, 'generated_at': now_txt, 'days': days,
                'total': 0, 'profiles': [], 'counts': {}, 'markdown': md}

    from services.milestone_ready import working_days_between
    people: Dict[str, Dict[str, Any]] = {}

    def _entry(key: str, name: str, email: str) -> Dict[str, Any]:
        p = people.get(key)
        if p is None:
            p = {'key': key, 'name': name or email or key, 'email': email or '',
                 'sent_count': 0, 'received_count': 0, 'replied': 0, 'waiting': 0,
                 'delays': [], 'max_wait_workdays': 0, 'last_contact': '', 'last_sent': '',
                 'recent_subject': '', '_waiting_subjects': []}
            people[key] = p
        else:
            if not p['name'] and (name or email):
                p['name'] = name or email
            if not p['email'] and email:
                p['email'] = email
        return p

    for s in sent_items:
        if not isinstance(s, dict):
            continue
        recips = _sent_targets(s, self_emails)
        if not recips:
            continue
        replied = _replied(s, inbox_index, self_emails)
        delay = _reply_delay_hours(s, inbox_index, self_emails) if replied else None
        sent_time = str(s.get('sent_time') or '')
        sent_dt = _parse_dt(sent_time)
        wait_wd = working_days_between(sent_dt.date(), t) if sent_dt and sent_dt.date() < t else 0
        for r in recips:
            p = _entry(r['key'], r['name'], r['email'])
            p['sent_count'] += 1
            if replied:
                p['replied'] += 1
                if delay is not None:
                    p['delays'].append(delay)
            else:
                p['waiting'] += 1
                p['max_wait_workdays'] = max(p['max_wait_workdays'], wait_wd)
                subj = str(s.get('subject') or '').strip()
                if subj:
                    p['_waiting_subjects'].append(subj)
            if sent_time and sent_time > p['last_sent']:
                p['last_sent'] = sent_time
            if sent_time and sent_time > p['last_contact']:
                p['last_contact'] = sent_time
                p['recent_subject'] = str(s.get('subject') or '').strip()

    for m in inbox_index:
        if not isinstance(m, dict) or _is_self_sender(m, self_emails):
            continue
        email = str(m.get('sender') or '').strip().lower()
        name = str(m.get('sender_name') or '').strip()
        blob = (name + ' ' + email).lower()
        if any(h in blob for h in _AUTO_RECIPIENT_HINTS):
            continue
        key = (email if '@' in email else '') or name
        if not key:
            continue
        if key not in people and name:
            # 发件箱里只有显示名、收件箱里是邮箱：尝试按名字合并
            for k, p in people.items():
                if p['name'] and name and p['name'].lower() == name.lower():
                    key = k
                    break
        p = _entry(key, name, email if '@' in email else '')
        p['received_count'] += 1
        rt = str(m.get('received_time') or '')
        if rt and rt > p['last_contact']:
            p['last_contact'] = rt

    profiles: List[Dict[str, Any]] = []
    for p in people.values():
        delays = p.pop('delays')
        waiting_subjects = p.pop('_waiting_subjects')
        avg = (sum(delays) / len(delays)) if delays else None
        profiles.append({
            'key': p['key'], 'name': p['name'], 'email': p['email'],
            'sent_count': p['sent_count'], 'received_count': p['received_count'],
            'replied': p['replied'], 'waiting': p['waiting'],
            'reply_rate': round(p['replied'] / p['sent_count'], 2) if p['sent_count'] else None,
            'avg_reply_hours': round(avg, 2) if avg is not None else None,
            'avg_reply_text': _fmt_hours(avg),
            'max_wait_workdays': p['max_wait_workdays'],
            'last_contact': p['last_contact'],
            'recent_subject': p['recent_subject'],
            'waiting_subjects': waiting_subjects[:3],
        })

    if who:
        w = str(who).strip().lower()
        profiles = [x for x in profiles
                    if w in (x['name'] + ' ' + x['email']).lower()]

    profiles.sort(key=lambda x: (-x['waiting'], -x['sent_count'], -x['received_count'], x['name']))

    with_waiting = [x for x in profiles if x['waiting'] > 0]
    with_reply = [x for x in profiles if x['avg_reply_hours'] is not None]
    fastest = min(with_reply, key=lambda x: x['avg_reply_hours']) if with_reply else None
    slowest = max(with_waiting, key=lambda x: (x['max_wait_workdays'], x['waiting'])) if with_waiting else None

    lines = [f"# 沟通画像（按人回复统计）· {t.strftime('%Y-%m-%d')}", '']
    if not profiles:
        lines.append(f"- 近 {days} 天没有匹配到往来联系人")
    else:
        lines.append(f"近 {days} 天共 {len(profiles)} 位联系人：{len(with_waiting)} 人存在未回复邮件")
        if fastest:
            lines.append(f"- 回复最快：**{fastest['name']}**（平均 {fastest['avg_reply_text']}，已回复 {fastest['replied']}/{fastest['sent_count']} 封）")
        if slowest:
            lines.append(f"- 最需要跟进：**{slowest['name']}**（未回复 {slowest['waiting']} 封，最长已等待 {slowest['max_wait_workdays']} 个工作日）")
        lines.append('')
        lines.append('| 联系人 | 发出 | 已回复 | 未回复 | 平均回复 | 最长等待 | 最近联系 |')
        lines.append('|---|---|---|---|---|---|---|')
        for x in profiles[:15]:
            name = x['name'] + (f"（{x['email']}）" if x['email'] and x['email'].lower() != x['name'].lower() else '')
            last = x['last_contact'][5:16] if len(x['last_contact']) >= 16 else (x['last_contact'][:10] or '—')
            rate = f"（{int(round((x['reply_rate'] or 0) * 100))}%）" if x['reply_rate'] is not None else ''
            wait_txt = f"{x['max_wait_workdays']} 个工作日" if x['waiting'] else '—'
            lines.append(f"| {name} | {x['sent_count']} | {x['replied']}{rate} | {x['waiting']} | "
                         f"{x['avg_reply_text']} | {wait_txt} | {last} |")
        if len(profiles) > 15:
            lines.append(f"\n- 其余 {len(profiles) - 15} 位联系人见页面 /follow-ups「按人」视图")
        lines.append('')
        lines.append('（页面 /follow-ups「按人」可查看全部，并可说「谁经常不回邮件」「丰华平均多久回我」）')

    md = '\n'.join(lines).strip() + '\n'
    return {
        'available': True, 'reason': '', 'generated_at': now_txt, 'days': days,
        'total': len(profiles), 'profiles': profiles,
        'counts': {'contacts': len(profiles), 'with_waiting': len(with_waiting)},
        'markdown': md,
    }


def build_followups(user_id: int = 1, min_days: int = 2, days: int = 14, today: Any = None,
                    sent_items: Optional[List[Dict[str, Any]]] = None,
                    inbox_index: Optional[List[Dict[str, Any]]] = None,
                    who: str = '', refresh: bool = False) -> Dict[str, Any]:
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
        if refresh:
            invalidate_mail_cache()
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
                'contacts': {'available': False, 'reason': reason, 'total': 0, 'profiles': [],
                             'counts': {}, 'markdown': ''},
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
    contacts = build_contact_profiles(user_id=user_id, days=days, today=t,
                                      sent_items=sent_items, inbox_index=inbox_index,
                                      self_emails=self_emails, who='')
    return {
        'available': True, 'reason': '', 'total': len(waiting), 'fetched_at': now_txt,
        'items': waiting, 'counts': {'waiting': len(waiting), 'scanned_sent': len(sent_items),
                                     'excluded_self': skipped_self},
        'projects': projects, 'min_days': min_days, 'days': days, 'contacts': contacts,
        'markdown': md,
    }