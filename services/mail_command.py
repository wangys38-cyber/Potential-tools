# -*- coding: utf-8 -*-
"""「邮件即指令」手机输入口（v13.7.0）。

用手机 Outlook 给自己发一封邮件，主题写 ``#指令 <要说的话>``，例如::

    #指令 Santos 今日状态
    #指令 所有项目现在什么状态
    #指令 Arceau Lite 的计划进度怎么样

本模块由定时任务 ``mail_command_poll`` 每 5 分钟扫一次本机 Outlook 收件箱：
  1. 只处理「未读」+ 发件人是自己账号 + 主题（或正文首行）以 ``#指令`` 开头；
  2. 去除前缀后交给统一智能体 ``unified_agent.run_stream`` 执行（**写操作一律自动取消**，
     不会因为一封邮件就真发信/真建计划/真建 CR；回信里会说明需要到桌面端确认）；
  3. 自动回一封结果邮件（走本机 Outlook，``mail_transport.send_mail`` 会自动抄送自己）；
  4. 把原邮件标记为已读 + 按 EntryID 去重（已处理的永不重复执行）。

已处理记录保存在 ``conversation_state``（name=``mailcmd_seen`` / ``mailcmd_last``），
重启 / 手机与桌面切换都不会重复执行。测试时可注入 ``fetch / execute / send / mark_read``。
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import getaddresses, formatdate
from html import escape
from typing import Any, Callable, Dict, List, Optional

from services import conversation as conv

logger = logging.getLogger(__name__)

PREFIX = '#指令'
_PREFIX_VARIANTS = ('#指令', '＃指令', '#指令:', '#指令：')
_REPLY_SUBJECT_PREFIXES = ('re:', 're：', '回复:', '回复：', '【指令结果】')
_SEEN_NAME = 'mailcmd_seen'
_LAST_NAME = 'mailcmd_last'
_SEEN_KEEP = 200
_MAX_CMD_LEN = 500
_MAIL_RE = re.compile(r'[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}')

_WRITE_LOCK = threading.Lock()


# ==================== 指令解析 ====================
def _strip_prefix(text: str) -> str:
    s = str(text or '').strip()
    for p in _PREFIX_VARIANTS:
        if s.startswith(p):
            return s[len(p):].strip()
    idx = s.find(PREFIX)
    if idx >= 0:
        return s[idx + len(PREFIX):].strip()
    return s


def extract_command(subject: str, body: str = '') -> str:
    """从邮件主题/正文里取出 ``#指令`` 后面的指令文本；不是指令邮件返回 ''。"""
    subj = str(subject or '').strip()
    low = subj.lower()
    if any(low.startswith(p) for p in _REPLY_SUBJECT_PREFIXES):
        return ''
    cmd = ''
    if PREFIX in subj or any(v in subj for v in _PREFIX_VARIANTS):
        cmd = _strip_prefix(subj)
    if cmd:
        return cmd[:_MAX_CMD_LEN].strip()
    for line in str(body or '').splitlines()[:15]:
        line = line.strip()
        if not line:
            continue
        if any(line.startswith(v) for v in _PREFIX_VARIANTS) or line.startswith(PREFIX):
            rest = _strip_prefix(line)
            if rest:
                return rest[:_MAX_CMD_LEN].strip()
    return ''


def _email_of(sender: str) -> str:
    m = _MAIL_RE.search(str(sender or ''))
    return m.group(0).lower() if m else ''


def _allowed_senders() -> set:
    """允许下达指令的发件人：本机 Outlook 已登录账号 + 自有邮箱（抄送地址/配置发件人）。"""
    out = set()
    try:
        from services import mail_transport
        addr = _email_of(mail_transport.self_cc_address())
        if addr:
            out.add(addr)
        try:
            cfg = mail_transport.get_smtp_config() or {}
            addr = _email_of(cfg.get('username') or '')
            if addr:
                out.add(addr)
        except Exception:
            logger.debug('读取发件配置邮箱失败', exc_info=True)
    except Exception:
        logger.debug('读取自有邮箱失败', exc_info=True)
    try:
        from services import outlook_mail
        for a in outlook_mail.list_accounts() or []:
            addr = _email_of(a)
            if addr:
                out.add(addr)
    except Exception:
        logger.debug('读取 Outlook 账号失败', exc_info=True)
    extra = str(os.environ.get('PT_MAILCMD_ALLOWED', '') or '')
    for part in extra.split(','):
        addr = _email_of(part)
        if addr:
            out.add(addr)
    return out


# ==================== 执行（统一智能体，写操作自动取消） ====================
def execute_question(command: str, user_id: int = 1) -> str:
    """把指令交给统一智能体执行，返回最终回答文本。写操作确认一律自动取消。

    先走和 /knowledge-base/api/ask-stream 同一张确定性路由表（项目状态 / CR / 计划进度 /
    早报 / 行动项等毫秒级直答），命中即返回；未命中再交给统一智能体（可查知识库、办事情）。
    """
    try:
        from routes import knowledge_base as rk
        hit = rk.deterministic_route(command, user_id=user_id, doc_filter=[], kb=None)
        if hit and hit.get('events') is None and hit.get('answer'):
            return str(hit['answer'])
    except Exception as exc:
        logger.debug('邮件指令确定性路由失败，退回智能体: %s', exc)
    from services import unified_agent as ua
    answer = ''
    cancelled: List[str] = []
    try:
        for ev in ua.run_stream(command, user_id=user_id):
            et = ev.get('type')
            if et == 'confirm':
                cid = ev.get('confirm_id')
                try:
                    ua.resolve_confirmation(cid, False, user_id=user_id)
                except Exception:
                    logger.debug('自动取消邮件指令的确认失败 cid=%s', cid, exc_info=True)
                cancelled.append(str(ev.get('label') or ev.get('tool') or '写操作'))
            elif et == 'final':
                answer = str(ev.get('answer') or '').strip()
            elif et == 'error':
                answer = '执行出错：' + str(ev.get('error') or '未知错误')
    except Exception as exc:
        logger.warning('邮件指令执行异常: %s', exc)
        answer = '执行出错：%s' % exc
    if cancelled and not answer:
        answer = '该指令涉及写操作（%s），邮件指令通道不自动执行，请在桌面端智能体里确认执行。' % '、'.join(cancelled)
    if cancelled and answer and '邮件通道自动取消' not in answer:
        answer += '\n\n（提示：涉及写操作「%s」的确认已在邮件通道自动取消，如需执行请到桌面端智能体确认。）' % '、'.join(cancelled)
    return answer or '（没有生成回答）'


# ==================== 回信 ====================
def build_reply_message(src_mail: Dict[str, Any], command: str, answer: str,
                        from_addr: str = '') -> MIMEMultipart:
    to_addr = _email_of(src_mail.get('sender') or '')
    if not to_addr:
        try:
            from services import mail_transport
            to_addr = _email_of(mail_transport.self_cc_address())
        except Exception:
            to_addr = ''
    short = re.sub(r'\s+', ' ', command or '').strip()[:40] or '指令结果'
    subject = f'【指令结果】{short}'
    msg = MIMEMultipart('alternative')
    msg['From'] = from_addr or to_addr or 'Potential Tools'
    msg['To'] = to_addr
    msg['Subject'] = subject
    msg['Date'] = formatdate(localtime=True)
    plain = (f'指令：{command}\n\n回答：\n{answer}\n\n'
             f'—— Potential Tools 邮件即指令（{time.strftime("%Y-%m-%d %H:%M:%S")}）\n'
             f'提示：写操作不会通过邮件通道自动执行；请在桌面端智能体确认。')
    html = (
        '<div style="font-family:Segoe UI,Microsoft YaHei,Arial,sans-serif;font-size:14px;color:#222;line-height:1.7">'
        '<div style="padding:10px 14px;background:#f4f5f7;border-left:3px solid #6b7cff;border-radius:6px;margin-bottom:12px">'
        f'<b>指令：</b>{escape(command)}</div>'
        f'<div style="white-space:pre-wrap">{escape(answer)}</div>'
        '<div style="margin-top:16px;color:#888;font-size:12px;border-top:1px solid #eee;padding-top:8px">'
        f'Potential Tools 邮件即指令 · {time.strftime("%Y-%m-%d %H:%M:%S")} · '
        '写操作不会通过邮件通道自动执行，请在桌面端智能体确认。</div></div>'
    )
    msg.attach(MIMEText(plain, 'plain', 'utf-8'))
    msg.attach(MIMEText(html, 'html', 'utf-8'))
    return msg


def send_reply(mail: Dict[str, Any], command: str, answer: str) -> Dict[str, Any]:
    from services import mail_transport
    try:
        from_addr = mail_transport.self_cc_address() or ''
    except Exception:
        from_addr = ''
    msg = build_reply_message(mail, command, answer, from_addr=from_addr)
    rcpts = [msg['To']] if msg.get('To') else []
    return mail_transport.send_mail(msg, recipients=rcpts)


# ==================== 轮询 ====================
def _seen_ids() -> List[str]:
    val = conv.load_state(0, _SEEN_NAME)
    return [str(x) for x in val] if isinstance(val, list) else []


def _save_seen(ids: List[str]) -> None:
    conv.save_state(0, _SEEN_NAME, ids[-_SEEN_KEEP:])


def poll_once(fetch: Optional[Callable[..., List[Dict[str, Any]]]] = None,
              execute: Optional[Callable[[str], str]] = None,
              send: Optional[Callable[[Dict[str, Any], str, str], Dict[str, Any]]] = None,
              mark_read: Optional[Callable[[str], bool]] = None,
              allowed: Optional[set] = None,
              user_id: int = 1) -> Dict[str, Any]:
    """扫一次收件箱并处理所有 ``#指令`` 未读邮件；返回本次结果摘要（不抛异常）。"""
    now = time.strftime('%Y-%m-%d %H:%M:%S')
    result: Dict[str, Any] = {'ok': True, 'at': now, 'checked': 0, 'processed': 0, 'results': [], 'error': ''}
    with _WRITE_LOCK:
        try:
            if fetch is None:
                from services import outlook_mail as om
                fetch = om.fetch_recent_inbox
            if mark_read is None:
                from services import outlook_mail as om
                mark_read = om.mark_mail_read
            if execute is None:
                execute = lambda q: execute_question(q, user_id=user_id)  # noqa: E731
            if send is None:
                send = send_reply
            if allowed is None:
                allowed = _allowed_senders()

            mails = fetch(limit=30) or []
            result['checked'] = len(mails)
            seen = _seen_ids()
            seen_set = set(seen)
            for mail in mails:
                entry_id = str(mail.get('entry_id') or '')
                if not entry_id or entry_id in seen_set:
                    continue
                cmd = extract_command(mail.get('subject', ''), mail.get('body', ''))
                if not cmd:
                    continue
                sender_email = _email_of(mail.get('sender') or '')
                if sender_email and allowed and sender_email not in allowed:
                    continue
                answer = execute(cmd)
                send_res = send(mail, cmd, answer) or {}
                replied = bool(send_res.get('ok'))
                try:
                    mark_read(entry_id)
                except Exception:
                    logger.debug('标记指令邮件已读失败', exc_info=True)
                seen.append(entry_id)
                seen_set.add(entry_id)
                result['processed'] += 1
                result['results'].append({
                    'subject': str(mail.get('subject') or '')[:120],
                    'command': cmd[:120],
                    'answer_len': len(answer or ''),
                    'replied': replied,
                    'reply_message': str(send_res.get('message') or '')[:120],
                })
                _save_seen(seen)
            _save_seen(seen)
            result['seen_total'] = len(seen_set)
        except Exception as exc:
            logger.warning('邮件即指令轮询异常: %s', exc)
            result['ok'] = False
            result['error'] = str(exc)
        try:
            conv.save_state(0, _LAST_NAME, {k: v for k, v in result.items() if k != 'results'}
                            | {'processed_subjects': [r['command'] for r in result.get('results') or []]})
        except Exception:
            logger.debug('记录邮件指令轮询状态失败', exc_info=True)
    return result


def status() -> Dict[str, Any]:
    """最近一次轮询状态（给页面/诊断用）。"""
    val = conv.load_state(0, _LAST_NAME)
    return val if isinstance(val, dict) else {'ok': None, 'at': '', 'processed': 0}