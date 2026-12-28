# -*- coding: utf-8 -*-
"""邮箱项目情报（v13.12.0）。

CR 快照 / 计划库 / EBL 覆盖的是「单据里的数据」，但像 iOS App 上架进度、TestFlight 审核、
客户沟通结论、ODM 承诺这类信息只存在于邮件里。本模块：

1. 用 Outlook COM 读本机「收件箱 + 已发送」近 N 天邮件（截断正文，过滤自动通知邮件）；
2. 按项目别名筛选，按专题（iOS 上架 / 计划里程碑 / 质量 / OTA / NFC / AI Health / 本地化 / ODM 商务）
   抽取原文结论句，并保留「发件人 · 日期 · 主题」出处；
3. 规则版摘要毫秒级返回；同时后台用 LLM 生成更完整的「AI 归纳」并按邮件签名缓存 6 小时；
4. 语料落盘 `data/mail_intel/corpus.json`，Outlook 未打开时仍可读最近一次扫描结果（标注过期）。

公开 API::

    answer_question(question, user_id=1) -> Optional[str]   # 供确定性路由调用；不命中返回 None
    build_project_digest(project, days=30, ...) -> dict
    warm_mail_intel(projects=None) -> bool                 # 启动后台预热
"""
from __future__ import annotations

import datetime
import hashlib
import json
import logging
import os
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_CORPUS_TTL = 600            # 语料缓存 10 分钟
_CORPUS_TTL_DOWN = 30        # Outlook 未运行时的短缓存
_LLM_TTL = 6 * 3600          # AI 归纳缓存 6 小时
_LLM_KICK_GAP = 600          # 同一项目后台生成 AI 归纳的最小间隔
_MAX_INBOX = 220
_MAX_SENT = 140
_BODY_KEEP = 2200

# ==================== 项目别名 ====================
_PROJECT_ALIASES: Dict[str, Tuple[str, ...]] = {
    'Santos': ('santos', 'eksantos'),
    'Arceau Lite': ('arceau lite', 'arceau_lite', 'arceau', 'ekarceault'),
    'Pasha': ('pasha', 'ekpasha'),
    'Atlas': ('atlas', 'ekatlas'),
    'Andes': ('andes', 'ekandes'),
    'Harmony': ('harmony', 'ekharmony'),
}
_PROJECT_ORDER = ('Santos', 'Arceau Lite', 'Pasha', 'Atlas', 'Andes', 'Harmony')

# ==================== 专题定义 ====================
# 每个专题：id / label / 邮件命中词 / 问句命中词（问句只放意图明确的说法，避免抢 CR/计划路由）
_TOPICS: List[Dict[str, Any]] = [
    {
        'id': 'ios_launch',
        'label': 'iOS 上架 / TestFlight / 审核',
        'mail_kw': ('上架', 'app store', 'apple store', 'testflight', 'bundle id', '提审', '送审',
                    '提交审核', '审核通过', '审核进度', '审核结果', '审核反馈', '被拒', '拒审',
                    '苹果审核', 'apple', 'app review', 'submission', 'submit for review',
                    'store listing', 'app privacy', '隐私', '合规', 'metadata', 'launchcal'),
        'q_kw': ('上架', 'app store', 'testflight', 'bundle id', '提审', '送审', '苹果审核',
                 '苹果商店', 'app review', '审核进度', '审核状态', '能不能上线', '什么时候上线', '上线'),
    },
    {
        'id': 'schedule',
        'label': '计划与里程碑',
        'mail_kw': ('mr0', 'mr1', 'mr2', 'mr3', '里程碑', 'milestone', '排期', 'schedule',
                    'code freeze', 'checkpoint', '节点', '延期', 'delay', 'timeline', 'roadmap',
                    '计划', 'plan'),
        'q_kw': ('排期', '里程碑', 'mr0', 'mr1', 'mr2', 'mr3', '节点', '计划安排', 'schedule'),
    },
    {
        'id': 'quality',
        'label': '质量 / 稳定性 / 质量恢复',
        'mail_kw': ('质量', 'quality', 'quality recovery', '死机', '重启', '冻屏', 'crash',
                    'stability', '稳定性', 'mttf', 'defect', 'bug', 'pasha', '售后', '退货', 'rma'),
        'q_kw': ('质量恢复', 'quality recovery', '售后', '退货', '质量情况', '质量问题'),
    },
    {
        'id': 'ota',
        'label': 'OTA 与升级',
        'mail_kw': ('ota', 'campaign', 'firmware upgrade', '固件升级', '升级推送'),
        'q_kw': ('ota', 'campaign'),
    },
    {
        'id': 'nfc',
        'label': 'NFC / 支付',
        'mail_kw': ('nfc', 'fidesmo', 'apdu', 'pos 交易', '支付'),
        'q_kw': ('nfc', 'fidesmo'),
    },
    {
        'id': 'ai_health',
        'label': 'AI Health',
        'mail_kw': ('ai health', 'ai-health'),
        'q_kw': ('ai health', 'ai-health'),
    },
    {
        'id': 'localization',
        'label': '本地化',
        'mail_kw': ('本地化', 'localization', 'locale', '多语言', '翻译', 'translation'),
        'q_kw': ('本地化', 'localization', '多语言'),
    },
    {
        'id': 'odm',
        'label': 'ODM / SOW / 商务',
        'mail_kw': ('sow', '合同', 'odm', '舟海', 'zhouhai', '报价', '商务', 'deliverable', '交付物'),
        'q_kw': ('sow', '合同', '报价', '商务', 'odm 条款'),
    },
]
_TOPIC_BY_ID = {t['id']: t for t in _TOPICS}

_MAIL_WORDS = ('邮箱', '邮件', '收件箱', '发件箱', '已发送', '邮件里', '邮件中', '邮件提到',
               '邮件说', '邮件怎么说', '邮件怎么讲', 'copilot', 'outlook')

_REPLY_CUT_RE = re.compile(
    r'^(?:>|-----Original Message|From:|发件人[:：]|Sent:|发送时间[:：]|To:|收件人[:：]|'
    r'Subject:|主题[:：]|在.{0,30}写道[:：]|Begin forwarded message)', re.IGNORECASE)
_SIG_CUT_RE = re.compile(r'^(?:--\s*$|—{2,}|_{5,})')
_DISCLAIMER_RE = re.compile(r'(this email and any attachments|本邮件及附件|保密声明|disclaimer)', re.IGNORECASE)
_DATE_RE = re.compile(r'(\d{4}[-/.]\d{1,2}[-/.]\d{1,2}|\d{1,2}月\d{1,2}日|\d{1,2}/\d{1,2})')
_GREETING_RE = re.compile(r'^(hi\b|hello\b|dear\b|thanks?\b|best regards|regards|br\b|你好|您好|各位好|大家好|谢谢|辛苦了|发自我的|sent from)', re.IGNORECASE)
_NOISE_SENT_RE = re.compile(
    r'^(?:职务|职位|tel|mobile|phone|email|e-mail|地址|手机|座机|分机|报告链接|详情链接|报告地址|链接|link|附件|attachment)\s*[:：]?'
    r'|^【[^】]{1,20}】\s*[（(]\d+\s*/\s*\d+[)）]'
    r'|^[一二三四五六七八九十]+、.{0,40}$'
    r'|^[一二三四五六七八九十]+、.{0,30}(?:情况|如下)\s*[:：]?$'
    r'|^(?:device|owner|eta|scope|model|version|date|prepared by)\s*[:：]'
    r'|如下\s*[:：]\s*$'
    r'|测试报告[_A-Za-z0-9]', re.IGNORECASE)
# 本工具自己发出的自动汇总邮件（Blocker 提醒等）不当作「邮件情报」，避免自我循环
_AUTO_SUBJECT_RE = re.compile(r'(?:Blocker\s*-\s*20\d{2}-\d{2}-\d{2}|AIW Daily Executive Report|今日工作汇报)', re.IGNORECASE)
_STATUS_CUES = ('已', '完成', '计划', '预计', '目前', '当前', '状态', '确认', '通过', '失败', '阻塞',
                '风险', '延期', '提交', '待', '需要', '上线', '发布', '审核', '测试', '验证', '准备',
                '将在', '未', '待定', 'pending', 'ready', 'blocked', 'will', 'done', 'submitted',
                'approved', 'rejected', 'in review', 'in progress', 'on track', 'delay', 'eta',
                'launch', 'release', 'confirm', 'status')

# ==================== 缓存与 IO ====================
_CORPUS_LOCK = threading.Lock()
_CORPUS: Dict[str, Any] = {'ts': 0.0, 'days': 0, 'mails': [], 'available': False,
                           'reason': '', 'scanned_at': '', 'ttl': _CORPUS_TTL}
_LLM_LOCKS = threading.Lock()
_LLM_KICK: Dict[str, float] = {}


def _data_dir() -> str:
    db_dir = (os.environ.get('DB_DIR') or '').strip()
    base = db_dir or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data')
    return os.path.join(base, 'mail_intel')


def _corpus_file() -> str:
    return os.path.join(_data_dir(), 'corpus.json')


def _llm_cache_file() -> str:
    return os.path.join(_data_dir(), 'llm_summaries.json')


def _read_json(path: str, default: Any) -> Any:
    try:
        if not os.path.exists(path):
            return default
        with open(path, encoding='utf-8') as fh:
            return json.load(fh)
    except Exception as exc:
        logger.debug('读取邮箱情报缓存失败 %s: %s', path, exc)
        return default


def _write_json(path: str, payload: Any) -> None:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(payload, fh, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception as exc:
        logger.debug('写入邮箱情报缓存失败 %s: %s', path, exc)


def _now_txt() -> str:
    return datetime.datetime.now().strftime('%Y-%m-%d %H:%M')


# ==================== 文本处理 ====================
def _clean_body(raw: str, limit: int = _BODY_KEEP) -> str:
    """去掉引用历史、签名与免责声明，保留正文。"""
    text = str(raw or '').replace('\r\n', '\n').replace('\r', '\n')
    out: List[str] = []
    for raw_line in text.split('\n'):
        line = raw_line.strip()
        if not line:
            if out and out[-1] != '':
                out.append('')
            continue
        if _REPLY_CUT_RE.match(line) or _SIG_CUT_RE.match(line) or _DISCLAIMER_RE.search(line):
            break
        out.append(line)
    cleaned = '\n'.join(out)
    cleaned = re.sub(r'[ \t]+', ' ', cleaned)
    cleaned = re.sub(r'\n{3,}', '\n\n', cleaned)
    return cleaned[:limit].strip()


def _sentences(text: str) -> List[str]:
    parts: List[str] = []
    seen = set()
    for line in str(text or '').split('\n'):
        line = line.strip()
        if not line:
            continue
        line = re.sub(r'^(?:[-*•·]\s+|\d+[.)、]\s*)', '', line)
        for seg in re.split(r'(?<=[。！？!?；;])\s*', line):
            seg = re.sub(r'https?://\S+', '', seg).strip(' \t-—•·')
            seg = re.sub(r'\s+', ' ', seg)
            if not (6 <= len(seg) <= 220):
                continue
            if _GREETING_RE.match(seg):
                continue
            if _NOISE_SENT_RE.search(seg):
                continue
            key = seg.lower()
            if key in seen:
                continue
            seen.add(key)
            parts.append(seg)
    return parts


def _alias_hit(text_low: str, alias: str) -> bool:
    if not alias:
        return False
    if alias.isascii():
        return re.search(r'(?<![a-z0-9])' + re.escape(alias) + r'(?![a-z0-9])', text_low) is not None
    return alias in text_low


def _aliases_of(project: str) -> Tuple[str, ...]:
    key = (project or '').strip()
    if not key:
        return ()
    for name, aliases in _PROJECT_ALIASES.items():
        if key.lower() == name.lower() or key.lower() in aliases:
            return aliases
    return (key.lower(),)


def canonical_project(name: str) -> str:
    """把 Santos / EKSANTOS / arceau_lite 等写法归一成展示名；不认识的原样返回。"""
    key = str(name or '').strip().lower()
    if not key:
        return ''
    for proj, aliases in _PROJECT_ALIASES.items():
        if key == proj.lower() or key in aliases:
            return proj
    return str(name).strip()


def detect_project(question: str) -> str:
    """从问句中识别项目展示名；没点名返回空串。"""
    q = str(question or '').lower()
    for proj in _PROJECT_ORDER:
        if any(_alias_hit(q, a) for a in _PROJECT_ALIASES.get(proj, ())):
            return proj
    return ''


def detect_question_topics(question: str) -> List[str]:
    q = str(question or '').lower()
    hits: List[str] = []
    for topic in _TOPICS:
        if any(k in q for k in topic['q_kw']):
            hits.append(topic['id'])
    return hits


def _match_topics(mail: Dict[str, Any]) -> List[str]:
    hay = (str(mail.get('subject') or '') + '\n' + str(mail.get('body') or '')).lower()
    out: List[str] = []
    for topic in _TOPICS:
        if any(k in hay for k in topic['mail_kw']):
            out.append(topic['id'])
    return out


def _match_project(mail: Dict[str, Any], project: str) -> bool:
    aliases = _aliases_of(project)
    hay = (str(mail.get('subject') or '') + '\n' + str(mail.get('body') or '')).lower()
    return any(_alias_hit(hay, a) for a in aliases)


def _parse_days(question: str) -> int:
    q = str(question or '')
    m = re.search(r'近\s*(\d{1,3})\s*天|最近\s*(\d{1,3})\s*天|(\d{1,3})\s*天内', q)
    if m:
        n = int(next(g for g in m.groups() if g))
        return max(7, min(90, n))
    if any(k in q for k in ('一周', '这周', '本周', '最近一周')):
        return 7
    if any(k in q for k in ('两周', '半月')):
        return 14
    if '本月' in q or '这个月' in q:
        return 30
    return 30


# ==================== 邮件语料 ====================
def _outlook_ready() -> Tuple[bool, str]:
    try:
        from services import outlook_mail
    except Exception as exc:
        logger.debug('导入 outlook_mail 失败: %s', exc)
        return False, 'Outlook 组件不可用'
    try:
        if not outlook_mail.available():
            return False, '本机 Outlook 不可用'
        if not outlook_mail._outlook_running():
            return False, 'Outlook 未运行（请先打开 Outlook）'
        return True, ''
    except Exception as exc:
        logger.debug('检查 Outlook 状态失败: %s', exc)
        return False, '无法检查 Outlook 状态'


def _norm_inbox(m: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    subject = str(m.get('subject') or '').strip()
    body = _clean_body(m.get('body') or '')
    if not subject and not body:
        return None
    sender_name = str(m.get('sender_name') or '').strip()
    sender = str(m.get('sender') or '').strip()
    received = str(m.get('received_time') or '').strip()
    eid = str(m.get('entry_id') or '').strip()
    mid = 'in:' + (eid or hashlib.md5((subject + received).encode('utf-8', 'ignore')).hexdigest())
    return {
        'id': mid,
        'direction': 'in',
        'subject': subject,
        'body': body,
        'time': received[:19],
        'date': received[:10],
        'party': sender_name or sender,
        'party_email': sender if '@' in sender else '',
        'unread': bool(m.get('unread')),
        'conversation_id': str(m.get('conversation_id') or ''),
    }


def _norm_sent(m: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    subject = str(m.get('subject') or '').strip()
    body = _clean_body(m.get('body') or '')
    if not subject and not body:
        return None
    sent_time = str(m.get('sent_time') or '').strip()
    eid = str(m.get('entry_id') or '').strip()
    to_txt = str(m.get('to') or '').strip()
    if not to_txt:
        rec = m.get('recipients') or []
        to_txt = ', '.join(str(r.get('name') or r.get('email') or '') for r in rec if isinstance(r, dict))
    mid = 'out:' + (eid or hashlib.md5((subject + sent_time).encode('utf-8', 'ignore')).hexdigest())
    return {
        'id': mid,
        'direction': 'out',
        'subject': subject,
        'body': body,
        'time': sent_time[:19],
        'date': sent_time[:10],
        'party': to_txt or '对方',
        'party_email': '',
        'unread': False,
        'conversation_id': str(m.get('conversation_id') or ''),
    }


def _scan_outlook(days: int) -> Dict[str, Any]:
    """扫一次 Outlook 收件箱 + 已发送，返回统一结构；不抛异常。"""
    from services import outlook_mail
    from services.inbox_brief import _is_auto_sender
    inbox: List[Dict[str, Any]] = []
    sent: List[Dict[str, Any]] = []
    try:
        inbox = outlook_mail.fetch_inbox_messages(days=days, limit=_MAX_INBOX) or []
    except Exception as exc:
        logger.debug('读取收件箱邮件失败: %s', exc)
    try:
        sent = outlook_mail.fetch_sent_items(days=days, limit=_MAX_SENT) or []
    except Exception as exc:
        logger.debug('读取已发送邮件失败: %s', exc)
    mails: List[Dict[str, Any]] = []
    seen = set()
    for raw in inbox:
        if _AUTO_SUBJECT_RE.search(str(raw.get('subject') or '')):
            continue
        try:
            if _is_auto_sender(str(raw.get('sender') or ''), str(raw.get('sender_name') or ''),
                               str(raw.get('subject') or ''), str(raw.get('body') or '')):
                continue
        except Exception as exc:
            logger.debug('过滤自动邮件失败: %s', exc)
        item = _norm_inbox(raw)
        if item and item['id'] not in seen:
            seen.add(item['id'])
            mails.append(item)
    for raw in sent:
        if _AUTO_SUBJECT_RE.search(str(raw.get('subject') or '')):
            continue
        item = _norm_sent(raw)
        if item and item['id'] not in seen:
            seen.add(item['id'])
            mails.append(item)
    mails.sort(key=lambda x: str(x.get('time') or ''), reverse=True)
    return {'mails': mails, 'available': True, 'reason': '',
            'scanned_at': _now_txt(), 'days': days}


def _load_disk_corpus(max_age_days: int = 7) -> Optional[Dict[str, Any]]:
    data = _read_json(_corpus_file(), None)
    if not isinstance(data, dict):
        return None
    mails = data.get('mails')
    if not isinstance(mails, list) or not mails:
        return None
    ts = float(data.get('ts') or 0)
    if not ts or time.time() - ts > max_age_days * 86400:
        return None
    return {'ts': ts, 'days': int(data.get('days') or 30), 'mails': mails,
            'available': True, 'reason': '', 'scanned_at': str(data.get('scanned_at') or ''),
            'ttl': _CORPUS_TTL}


def _load_corpus(days: int = 30, refresh: bool = False) -> Dict[str, Any]:
    """取邮件语料：优先内存缓存 → Outlook 扫描 → 磁盘缓存（标注 stale）。"""
    days = max(7, min(90, int(days or 30)))
    now = time.time()
    with _CORPUS_LOCK:
        c = _CORPUS
        if (not refresh and c.get('ts')
                and now - float(c.get('ts') or 0) < float(c.get('ttl') or _CORPUS_TTL)
                and int(c.get('days') or 0) >= days and (c.get('available') or c.get('stale'))):
            return dict(c)
        ready, reason = _outlook_ready()
        if not ready:
            disk = _load_disk_corpus()
            if disk:
                disk.update({'available': False, 'reason': reason, 'stale': True, 'ttl': _CORPUS_TTL_DOWN})
                _CORPUS.update(disk)
                return dict(disk)
            fail = {'ts': now, 'days': days, 'mails': [], 'available': False, 'reason': reason,
                    'scanned_at': '', 'stale': False, 'ttl': _CORPUS_TTL_DOWN}
            _CORPUS.update(fail)
            return dict(fail)
        try:
            scanned = _scan_outlook(days)
        except Exception as exc:
            logger.debug('扫描 Outlook 邮件失败: %s', exc)
            scanned = {'mails': [], 'available': False, 'reason': '读取 Outlook 邮件失败',
                       'scanned_at': _now_txt(), 'days': days}
        res = {'ts': time.time(), 'days': days, 'mails': scanned['mails'],
               'available': scanned['available'], 'reason': scanned['reason'],
               'scanned_at': scanned['scanned_at'], 'stale': False, 'ttl': _CORPUS_TTL}
        _CORPUS.update(res)
        if scanned['available']:
            _write_json(_corpus_file(), {'ts': res['ts'], 'days': days, 'scanned_at': res['scanned_at'],
                                         'mails': scanned['mails']})
        return dict(res)


# ==================== 摘要生成 ====================
def _short(text: Any, limit: int = 46) -> str:
    s = re.sub(r'\s+', ' ', str(text or '')).strip()
    if len(s) <= limit:
        return s
    return s[:limit].rstrip() + '…'


def _mmdd(date_txt: str) -> str:
    s = str(date_txt or '')
    if len(s) >= 10 and s[4] == '-' and s[7] == '-':
        return s[5:10]
    return s


def _pick_points(mail: Dict[str, Any], topic: Optional[Dict[str, Any]], limit: int = 2) -> List[str]:
    """从一封邮件里挑与专题最相关的结论句（保留原文）。

    先限定到包含专题词的句子；一条专题句都没有时才退回正文第一句，
    避免把同一封日报里跟本专题无关的其它条目也摘进来。
    """
    sents = _sentences(mail.get('body') or '')
    if not sents:
        return []
    kw = topic['mail_kw'] if topic else ()
    if kw:
        topic_sents = [s for s in sents if any(k in s.lower() for k in kw)]
    else:
        topic_sents = list(sents)
    if topic_sents:
        candidates = topic_sents
    elif kw and any(k in str(mail.get('subject') or '').lower() for k in kw):
        # 专题词只在主题里（正文是简短回复）：退回正文前两句
        candidates = sents[:2]
    else:
        return []
    scored: List[Tuple[float, int, str]] = []
    for idx, sent in enumerate(candidates):
        low = sent.lower()
        score = 0.0
        if kw and any(k in low for k in kw):
            score += 5
        if any(c in low for c in _STATUS_CUES):
            score += 2
        if _DATE_RE.search(sent):
            score += 1
        if idx == 0:
            score += 0.5
        scored.append((score, idx, sent))
    good = [x for x in scored if x[0] >= 2] or scored[:1]
    top = sorted(sorted(good, key=lambda x: (-x[0], x[1]))[:limit], key=lambda x: x[1])
    out: List[str] = []
    for _score, _idx, sent in top:
        if len(sent) > 180:
            sent = sent[:180].rstrip() + '…'
        out.append(sent)
    return out


def _mail_ref(mail: Dict[str, Any]) -> str:
    party = _short(mail.get('party') or '未知', 18)
    return f"{party} · {_mmdd(mail.get('date'))} ·《{_short(mail.get('subject') or '(无主题)', 28)}》"


def _project_mails(corpus: Dict[str, Any], project: str) -> List[Dict[str, Any]]:
    """直接点名项目的邮件 + 与这些邮件同一会话（ConversationID）的往来邮件。"""
    mails = corpus.get('mails') or []
    hit = [m for m in mails if _match_project(m, project)]
    convs = {m.get('conversation_id') for m in hit if m.get('conversation_id')}
    if convs:
        ids = {m.get('id') for m in hit}
        for m in mails:
            if m.get('id') not in ids and m.get('conversation_id') in convs:
                hit.append(m)
                ids.add(m.get('id'))
    hit.sort(key=lambda x: str(x.get('time') or ''), reverse=True)
    return hit


def _signature(mails: List[Dict[str, Any]]) -> str:
    raw = '|'.join(f"{m.get('id')}:{m.get('time')}" for m in mails[:120])
    return hashlib.md5(raw.encode('utf-8', 'ignore')).hexdigest()


def _llm_cache() -> Dict[str, Any]:
    data = _read_json(_llm_cache_file(), {})
    return data if isinstance(data, dict) else {}


def _save_llm_cache(key: str, rec: Dict[str, Any]) -> None:
    with _LLM_LOCKS:
        data = _llm_cache()
        data[key] = rec
        _write_json(_llm_cache_file(), data)


def _llm_prompt(project: str, mails: List[Dict[str, Any]], days: int) -> str:
    lines: List[str] = []
    budget = 7000
    for m in mails[:30]:
        head = (f"[{m.get('date')} | {'收件' if m.get('direction') == 'in' else '发件'} | "
                f"{m.get('party') or '未知'} | 主题：{_short(m.get('subject') or '(无主题)', 70)}]")
        body = _short(m.get('body') or '', 380)
        chunk = head + '\n' + body
        if sum(len(x) + 1 for x in lines) + len(chunk) > budget:
            break
        lines.append(chunk)
    body_txt = '\n\n'.join(lines)
    return (
        f"下面是 {project} 项目近 {days} 天的本机邮件摘录（按时间倒序，已去除引用与签名）。"
        "请只依据这些邮件，用中文归纳该项目的真实进展（尤其是 iOS 上架、审核、计划节点、质量、客户/ODM 结论等"
        "在 CR 单据里看不到的信息）。\n\n"
        "输出格式（Markdown，总长不超过 600 字）：\n"
        "**核心结论**\n"
        "- 3–5 条，每条一句话，只写邮件明确陈述的事实，不做因果推断；句尾用括号标注来源：（发件人 MM-DD《主题》）\n\n"
        "### 分主题进展\n"
        "只输出邮件实际涉及的主题（如 iOS 上架 / 计划与里程碑 / 质量 / OTA / 商务），没提到的主题直接省略，"
        "禁止输出空主题或「邮件未明确」小节。每个主题写清状态、关键日期与结论。\n\n"
        "### 待跟进 / 风险\n"
        "- 仅列邮件里明确写出的待办、等待确认或风险；没有就写「无」。\n\n"
        "硬性要求：禁止编造或推断邮件中没有的事实；日期、数字、人名、专有名词保留原文。\n\n"
        f"【邮件摘录】\n{body_txt}"
    )


def _llm_summarize(project: str, mails: List[Dict[str, Any]], days: int) -> str:
    try:
        from services.ai.knowledge_base import get_llm_response, _is_llm_error_text
    except Exception as exc:
        logger.debug('LLM 模块不可用: %s', exc)
        return ''
    prompt = _llm_prompt(project, mails, days)
    try:
        text = get_llm_response(
            prompt,
            system="你是资深硬件项目情报分析助手，只根据给定邮件原文归纳，绝不允许编造。",
            temperature=0.1,
            max_tokens=1600,
        )
    except Exception as exc:
        logger.debug('邮箱情报 LLM 归纳失败: %s', exc)
        return ''
    text = str(text or '').strip()
    if not text or _is_llm_error_text(text) or len(text) < 20:
        logger.debug('邮箱情报 LLM 返回异常，降级为规则摘要')
        return ''
    return text[:4000]


def _kick_llm_refresh(project: str, days: int) -> None:
    key = f"{project}:{days}"
    now = time.time()
    with _LLM_LOCKS:
        last = float(_LLM_KICK.get(key) or 0)
        if now - last < _LLM_KICK_GAP:
            return
        _LLM_KICK[key] = now

    def _job():
        try:
            build_project_digest(project, days=days, refresh=False, use_llm=True)
        except Exception as exc:
            logger.debug('后台生成邮箱情报 AI 归纳失败(%s): %s', project, exc)

    try:
        threading.Thread(target=_job, daemon=True, name='mail-intel-llm').start()
    except Exception as exc:
        logger.debug('启动邮箱情报 AI 归纳线程失败: %s', exc)


def _render_topic_section(topic: Dict[str, Any], mails: List[Dict[str, Any]], max_mails: int = 5,
                          seen: Optional[set] = None) -> List[str]:
    matched = [m for m in mails if topic['id'] in (m.get('_topics') or [])]
    if not matched:
        return []
    # 主题直接命中专题的排前面，其次按时间倒序
    kw = topic['mail_kw']
    matched = sorted(
        matched,
        key=lambda m: (any(k in str(m.get('subject') or '').lower() for k in kw),
                       str(m.get('time') or '')),
        reverse=True)
    lines = [f"### {topic['label']}"]
    points_seen = seen if seen is not None else set()
    shown = 0
    for m in matched:
        if shown >= max_mails:
            break
        pts = _pick_points(m, topic, limit=2)
        if not pts:
            continue
        added = 0
        for p in pts:
            key = re.sub(r'\s+', '', p.lower())[:60]
            if key in points_seen:
                continue
            points_seen.add(key)
            lines.append(f"- {p}（{_mail_ref(m)}）")
            added += 1
        if added:
            shown += 1
    if len(lines) == 1:
        return []
    lines.append('')
    return lines


def _compose_markdown(project: str, corpus: Dict[str, Any], prog_mails: List[Dict[str, Any]],
                      focus_topics: List[str], llm_md: str = '', days: int = 30) -> str:
    lines: List[str] = [f"## {project} · 邮箱情报（近 {days} 天）", '']
    scanned_total = len(corpus.get('mails') or [])
    if not corpus.get('available') and not prog_mails:
        reason = corpus.get('reason') or 'Outlook 暂不可用'
        lines.append(f"- 当前无法读取邮箱：{reason}。")
        lines.append('- 本地也还没有历史扫描缓存；打开 Outlook 后再问一次即可生成邮箱情报。')
        return '\n'.join(lines)

    n_in = sum(1 for m in prog_mails if m.get('direction') == 'in')
    n_out = len(prog_mails) - n_in
    dates = [m.get('date') for m in prog_mails if m.get('date')]
    rng = f"{min(dates)} ~ {max(dates)}" if dates else '无'
    scan_txt = corpus.get('scanned_at') or _now_txt()
    lines.append(f"> 扫描 Outlook 收件箱 + 已发送 {scanned_total} 封（近 {days} 天），其中 {project} 相关 "
                 f"**{len(prog_mails)} 封**（收件 {n_in} / 发件 {n_out}），邮件时间 {rng}；扫描于 {scan_txt}。")
    if corpus.get('stale'):
        lines.append(f"> 注意：{corpus.get('reason') or 'Outlook 未运行'}，以下为最近一次扫描缓存，可能不是最新。")
    lines.append('')

    if not prog_mails:
        lines.append(f"近 {days} 天已扫描的邮件里没有找到与 **{project}** 相关的内容（可能相关邮件在更早时间或邮箱账户未同步）。")
        return '\n'.join(lines)

    if llm_md:
        lines.append(f"### AI 归纳（更新于 {datetime.datetime.now().strftime('%m-%d %H:%M')}）")
        lines.append('')
        lines.append(llm_md.strip())
        lines.append('')
        lines.append('### 依据邮件（最近 5 封）')
        for m in prog_mails[:5]:
            direction = '收' if m.get('direction') == 'in' else '发'
            lines.append(f"- {_mmdd(m.get('date'))} · {direction} · {_short(m.get('party') or '未知', 16)} ·"
                         f"《{_short(m.get('subject') or '(无主题)', 44)}》")
        lines.append('')
        lines.append(f"<sub>来源：本机 Outlook 近 {days} 天邮件（规则抽取 + AI 归纳，结论以邮件原文为准）。</sub>")
        return '\n'.join(lines)

    # 规则版：重点专题优先
    focus_ids = [t for t in focus_topics if t in _TOPIC_BY_ID]
    rendered_any = False
    seen_points: set = set()
    for tid in focus_ids:
        topic = _TOPIC_BY_ID[tid]
        sec = _render_topic_section(topic, prog_mails, max_mails=6, seen=seen_points)
        if sec:
            lines += sec
            rendered_any = True
        else:
            lines.append(f"### {topic['label']}")
            lines.append(f"- 近 {days} 天邮件里没有直接提到「{topic['label']}」的内容。")
            lines.append('')

    other_ids = [t['id'] for t in _TOPICS if t['id'] not in focus_ids]
    other_lines: List[str] = []
    if focus_ids:
        for tid in other_ids:
            sec = _render_topic_section(_TOPIC_BY_ID[tid], prog_mails, max_mails=3, seen=seen_points)
            if sec:
                other_lines += sec
        if other_lines:
            lines.append('### 其他相关邮件动态')
            lines.append('')
            # 其他主题只保留前 4 个小节，避免回答过长
            joined = other_lines
            out_other: List[str] = []
            sections = 0
            for ln in joined:
                if ln.startswith('### '):
                    sections += 1
                    if sections > 4:
                        break
                out_other.append(ln)
            lines += out_other
    else:
        for tid in other_ids:
            sec = _render_topic_section(_TOPIC_BY_ID[tid], prog_mails, max_mails=4, seen=seen_points)
            if sec:
                lines += sec
                rendered_any = True

    if not rendered_any:
        lines.append('### 最近相关邮件')
        for m in prog_mails[:6]:
            direction = '收' if m.get('direction') == 'in' else '发'
            snippet = _short(m.get('body') or '', 90)
            lines.append(f"- {_mmdd(m.get('date'))} · {direction} · {_short(m.get('party') or '未知', 16)} ·"
                         f"《{_short(m.get('subject') or '(无主题)', 36)}》— {snippet}")
        lines.append('')

    lines.append(f"<sub>来源：本机 Outlook 近 {days} 天邮件（规则抽取原文句，未做推断）。</sub>")
    return '\n'.join(lines)


def build_project_digest(project: str, days: int = 30, refresh: bool = False,
                         use_llm: bool = False, focus_topics: Optional[List[str]] = None) -> Dict[str, Any]:
    """构建某项目的邮箱情报摘要（规则版 + 可选的 LLM 归纳缓存）。"""
    proj = canonical_project(project) or str(project or '').strip()
    days = max(7, min(90, int(days or 30)))
    focus = list(focus_topics or [])
    corpus = _load_corpus(days=days, refresh=refresh)
    prog = _project_mails(corpus, proj)
    for m in prog:
        m['_topics'] = _match_topics(m)
    sig = _signature(prog)

    llm_md = ''
    cache_key = proj.lower()
    rec = _llm_cache().get(cache_key) or {}
    fresh_llm = (rec.get('signature') == sig and int(rec.get('days') or 0) == days
                 and time.time() - float(rec.get('ts') or 0) < _LLM_TTL and rec.get('llm_md'))
    if fresh_llm:
        llm_md = str(rec.get('llm_md') or '')
    elif use_llm and prog:
        llm_md = _llm_summarize(proj, prog, days)
        if llm_md:
            _save_llm_cache(cache_key, {'ts': time.time(), 'signature': sig, 'days': days,
                                        'llm_md': llm_md, 'scanned_at': corpus.get('scanned_at') or ''})

    md = _compose_markdown(proj, corpus, prog, focus, llm_md=llm_md, days=days)
    if not llm_md and prog:
        md += "\n\n> 本次为规则速览；AI 归纳正在后台生成，稍后再问一次可获得更完整的整理。"
    return {
        'project': proj, 'markdown': md, 'mail_count': len(prog),
        'scanned_total': len(corpus.get('mails') or []),
        'available': bool(corpus.get('available')), 'stale': bool(corpus.get('stale')),
        'reason': corpus.get('reason') or '', 'scanned_at': corpus.get('scanned_at') or '',
        'llm': bool(llm_md), 'signature': sig, 'days': days,
    }


_REPORT_SECTIONS = ('整体结论', '关键进展', '当前风险', '下一步行动', '需确认的口径差异')


def _flatten_md_headings(md: str) -> str:
    """把 Markdown 标题降为加粗行，避免嵌进日报第 5 节时破坏章节结构契约。"""
    out: List[str] = []
    for raw in str(md or '').splitlines():
        line = raw.rstrip()
        m = re.match(r'^\s*#{1,6}\s*(.+?)\s*$', line)
        if m:
            out.append(f"**{m.group(1).strip().strip('*')}**")
            continue
        # LLM 偶尔把下一节写成列表项（如 "  - **关键进展**" 或 "- **关键进展**"）
        m2 = re.match(r'^\s*[-*]\s+\*\*(.+?)\*\*\s*$', line)
        if m2 and m2.group(1).strip() in _REPORT_SECTIONS:
            out.append(f"**{m2.group(1).strip()}**")
            continue
        out.append(line)
    # 风险段落已经有真实条目时，去掉 LLM 顺手写的占位话
    cleaned: List[str] = []
    in_risk = False
    risk_lines: List[str] = []
    for line in out:
        if line.strip() == '**当前风险**':
            in_risk = True
            cleaned.append(line)
            continue
        if in_risk and line.strip().startswith('**') and line.strip().endswith('**'):
            # 进入下一节：先清理风险块里的占位话
            real = [x for x in risk_lines if x.strip() and '邮件未提及明确风险' not in x]
            cleaned.extend(real if real else ['- 邮件未提及明确风险'])
            risk_lines = []
            in_risk = False
            cleaned.append(line)
            continue
        if in_risk:
            risk_lines.append(line)
        else:
            cleaned.append(line)
    if in_risk:
        real = [x for x in risk_lines if x.strip() and '邮件未提及明确风险' not in x]
        cleaned.extend(real if real else ['- 邮件未提及明确风险'])
    # 压掉连续空行
    final: List[str] = []
    for line in cleaned:
        if line.strip() == '' and (not final or final[-1].strip() == ''):
            continue
        final.append(line)
    return '\n'.join(final).strip()


def _launch_spotlight(prog: List[Dict[str, Any]], report_md: str, limit: int = 3) -> str:
    """LLM 漏掉 LaunchCal / App Store 等关键上架线索时，追加原文句子作为兜底。"""
    low_md = str(report_md or '').lower()
    terms = ('launchcal', 'coming soon', 'app store', 'apple store', 'testflight')
    if 'launchcal' in low_md:
        return ''
    picked: List[str] = []
    for m in sorted(prog, key=lambda x: str(x.get('time') or x.get('date') or ''), reverse=True):
        if len(picked) >= limit:
            break
        if 'ios_launch' not in _match_topics(m):
            continue
        pieces = re.split(r'(?<=[\n。！？!?;；])', str(m.get('body') or ''))
        for raw in pieces:
            s = ' '.join(str(raw or '').split()).lstrip('*-• ').strip()
            if len(s) < 12:
                continue
            low = s.lower()
            if not any(t in low for t in terms):
                continue
            if 'launchcal' not in low and 'coming soon' not in low:
                continue
            source = f"（{_short(m.get('party') or '未知', 20)} {_mmdd(m.get('date'))}）"
            row = f"- {_short(s, 190)}{source}"
            if row not in picked:
                picked.append(row)
            if len(picked) >= limit:
                break
    if not picked:
        return ''
    return "**补充：上架/审批原文线索**\n" + '\n'.join(picked)


def _select_report_mails(mails: List[Dict[str, Any]], limit: int = 28) -> List[Dict[str, Any]]:
    """为日报归纳挑选邮件：先保证每个专题（尤其 iOS 上架）都有代表邮件，再按时间补足。

    单纯按时间截断会让较早但关键的专项邮件（如 LaunchCal / App Store 审批）被挤出上下文。
    """
    ordered = sorted(mails, key=lambda m: str(m.get('time') or m.get('date') or ''), reverse=True)
    picked: List[Dict[str, Any]] = []
    seen = set()
    for topic in _TOPICS:
        cnt = 0
        for m in ordered:
            if cnt >= 3 or len(picked) >= limit:
                break
            key = id(m)
            if key in seen:
                continue
            if topic['id'] in _match_topics(m):
                picked.append(m)
                seen.add(key)
                cnt += 1
    for m in ordered:
        if len(picked) >= limit:
            break
        if id(m) not in seen:
            picked.append(m)
            seen.add(id(m))
    picked.sort(key=lambda m: str(m.get('time') or m.get('date') or ''), reverse=True)
    return picked


def _report_clip(mail: Dict[str, Any], limit: int = 720) -> str:
    """日报 LLM 上下文用的正文节选：开头 + 全文中的专题关键词句。

    周报等长邮件的关键结论（例如 iOS 上架 High Risk 段）常在正文中后段，
    单纯截前 N 字会把最关键的事实截掉，所以把命中的句子补回上下文。
    """
    body = str(mail.get('body') or '')
    if len(body) <= limit:
        return _short(body, limit)
    head = _short(body, 260)
    kws = tuple(k for t in _TOPICS for k in t['mail_kw'])
    picked: List[str] = []
    used = 0
    for raw in re.split(r'(?<=[\n。！？!?;；])', body):
        s = ' '.join(str(raw or '').split())
        if len(s) < 8 or s in head or any(s in p for p in picked):
            continue
        low = s.lower()
        if any(k in low for k in kws):
            if used + len(s) > 460:
                continue
            picked.append(s)
            used += len(s)
    if picked:
        return head + ' … ' + ' '.join(picked)
    return head + ' … ' + _short(body[260:], 240)


def _report_prompt(project: str, mails: List[Dict[str, Any]], days: int) -> str:
    lines: List[str] = []
    budget = 12000
    for m in _select_report_mails(mails, limit=24):
        direction = '收件' if m.get('direction') == 'in' else '发件'
        head = (f"[{m.get('date')} | {direction} | {m.get('party') or '未知'} | "
                f"主题：{_short(m.get('subject') or '(无主题)', 80)}]")
        body = _report_clip(m, 720)
        chunk = head + '\n' + body
        if sum(len(x) + 2 for x in lines) + len(chunk) > budget:
            break
        lines.append(chunk)
    body_txt = '\n\n'.join(lines)
    return (
        f"下面是 {project} 项目最近 {days} 天与本项目相关的本机 Outlook 邮件摘录（按时间倒序，已去掉引用历史与签名）。"
        "请站在项目经理视角，把它们整理成可直接放进《项目日报》的「邮件同步的项目进展」，"
        "用于补充 CR 快照和计划库看不到的信息（例如 iOS App 上架/TestFlight/审核、客户与 ODM 结论、临时方案等）。\n\n"
        "输出要求（Markdown，不要使用任何 # 标题，只用加粗行 + 列表/表格，总长不超过 600 字）：\n"
        "**整体结论**\n"
        "- 2 句话说明当前阶段、最关键进展与最大阻塞，每条末尾用（发件人 MM-DD《主题简称》）标注来源\n"
        "**关键进展**\n"
        "- 3–5 条事实，带关键日期/数字/负责人，必须优先覆盖外部可见进展（App 上架/审核/测试报告/客户或 ODM 结论）\n"
        "**当前风险**\n"
        "- 最多 4 条，只列邮件明确写出的风险/阻塞；优先级（High Risk / P0 / P1）必须照抄邮件原文，不要自行推断；没有明确风险就写「邮件未提及明确风险」\n"
        "**下一步行动**\n"
        "| 行动 | Owner | 时间 |\n"
        "|---|---|---|\n"
        "| ... | ... | ... |\n"
        "最多 5 行，只选最重要且尚未完成的行动（邮件已标 Done/已完成/已关闭的不要列）；Owner 和时间必须与邮件里的行动一一对应，不得错配；邮件没写 Owner/日期就写「待定」\n"
        "**需确认的口径差异**\n"
        "- 只有确实存在矛盾或待确认点时写 1–2 条（例如测试 PASS 但仍有遗留 Blocker）；没有就省略整个段落，不要写「邮件未提及明确风险」之类占位话\n\n"
        "硬性规则：只能使用邮件里的事实，禁止编造；保留原文专有名词与英文术语；日期/数字不得改动；"
        "若某封邮件只是自动回复/寒暄/与项目无关的周报模板内容，忽略它。"
        "若邮件涉及 App 上架/提交/审核/测试报告/客户公告等重要外部进度，必须单独概括其当前状态与阻塞，不得遗漏。\n\n"
        f"【邮件摘录】\n{body_txt}"
    )


def _llm_report_summary(project: str, mails: List[Dict[str, Any]], days: int) -> str:
    try:
        from services.ai.knowledge_base import get_llm_response, _is_llm_error_text
    except Exception as exc:
        logger.debug('LLM 模块不可用: %s', exc)
        return ''
    try:
        text = get_llm_response(
            _report_prompt(project, mails, days),
            system="你是资深硬件项目 PM 助理，只根据给定邮件原文整理，严禁编造邮件里没有的事实。",
            temperature=0.1,
            max_tokens=1400,
        )
    except Exception as exc:
        logger.debug('日报邮箱情报 LLM 归纳失败: %s', exc)
        return ''
    text = str(text or '').strip()
    if not text or _is_llm_error_text(text) or len(text) < 20:
        logger.debug('日报邮箱情报 LLM 返回异常，降级为邮件原文摘录')
        return ''
    return _flatten_md_headings(text)[:3800]


def build_daily_brief(project: str, days: int = 30, allow_refresh: bool = True,
                      use_llm: bool = True) -> str:
    """生成可嵌入日报第 5 节的「邮件同步的项目进展」片段（无相关邮件返回空串）。

    v13.12.1：日报不再只依赖 CR/计划/EBI，自动把邮箱里的 iOS 上架、审核、沟通结论等并进来。
    - 有邮件语料缓存时直接使用；allow_refresh=True 且 Outlook 在运行时按需刷新；
    - 有 LLM 时生成「整体结论 / 关键进展 / 当前风险 / 下一步行动 / 需确认的口径差异」，按邮件签名缓存 6 小时；
    - LLM 不可用时退回专题原文摘录（同样带出处），保证日报仍可生成。
    """
    proj = canonical_project(project) or str(project or '').strip()
    days = max(7, min(90, int(days or 30)))
    if allow_refresh:
        corpus = _load_corpus(days=days, refresh=False)
    else:
        if _CORPUS.get('mails'):
            corpus = dict(_CORPUS)
        else:
            corpus = _load_disk_corpus() or {'mails': [], 'available': False, 'reason': '',
                                             'scanned_at': '', 'stale': False}
    if not (corpus.get('mails') or []):
        return ''
    prog = _project_mails(corpus, proj)
    if not prog:
        return ''
    sig = _signature(prog)
    cache_key = proj.lower() + ':report'
    rec = _llm_cache().get(cache_key) or {}
    fresh = (rec.get('signature') == sig and int(rec.get('days') or 0) == days
             and time.time() - float(rec.get('ts') or 0) < _LLM_TTL and rec.get('llm_md'))
    report_md = ''
    used_llm = False
    if fresh:
        report_md = str(rec.get('llm_md') or '')
        used_llm = bool(report_md)
    elif use_llm:
        report_md = _llm_report_summary(proj, prog, days)
        if report_md:
            _save_llm_cache(cache_key, {'ts': time.time(), 'signature': sig, 'days': days,
                                        'llm_md': report_md, 'scanned_at': corpus.get('scanned_at') or ''})
            used_llm = True
    if not report_md:
        lines: List[str] = []
        seen: set = set()
        for topic in _TOPICS:
            sec = _render_topic_section(topic, prog, max_mails=3, seen=seen)
            if sec:
                lines += sec
        if lines:
            report_md = _flatten_md_headings('\n'.join(lines))
        else:
            for m in prog[:5]:
                direction = '收' if m.get('direction') == 'in' else '发'
                report_md += (f"- {_mmdd(m.get('date'))} · {direction} · {_short(m.get('party') or '未知', 16)} ·"
                              f"《{_short(m.get('subject') or '(无主题)', 40)}》\n")
            report_md = report_md.strip()

    n_in = sum(1 for m in prog if m.get('direction') == 'in')
    n_out = len(prog) - n_in
    dates = [m.get('date') for m in prog if m.get('date')]
    rng = f"{min(dates)} ~ {max(dates)}" if dates else '—'
    head = (f"**来源：** 本机 Outlook 近 {days} 天邮件（扫描 {len(corpus.get('mails') or [])} 封，"
            f"{proj} 相关 {len(prog)} 封：收件 {n_in} / 发件 {n_out}，{rng}；扫描于 {corpus.get('scanned_at') or _now_txt()}）。")
    if corpus.get('stale'):
        head += f" **注意：** {corpus.get('reason') or 'Outlook 未运行'}，以上为最近一次扫描缓存。"
    meta = (f"**AI 归纳：** 基于上述邮件自动整理（{_now_txt()}）。" if used_llm
            else "**提取方式：** 规则抽取邮件原文（AI 归纳未启用或暂不可用）。")
    spotlight = _launch_spotlight(prog, report_md) if used_llm else ''
    tail = ('\n\n' + spotlight) if spotlight else ''
    return head + '\n\n' + meta + '\n\n' + _flatten_md_headings(report_md) + tail


def answer_question(question: str, user_id: int = 1) -> Optional[str]:
    """邮箱情报问答：命中「项目 + 邮件/专题词」时返回 Markdown，否则返回 None。"""
    q = str(question or '').strip()
    if not q:
        return None
    project = detect_project(q)
    if not project:
        return None
    low = q.lower()
    focus = detect_question_topics(q)
    mail_words = any(k in low for k in _MAIL_WORDS)
    if not (focus or mail_words):
        return None
    days = _parse_days(q)
    digest = build_project_digest(project, days=days, focus_topics=focus)
    if digest.get('mail_count') and not digest.get('llm'):
        _kick_llm_refresh(project, days)
    return digest['markdown']


def warm_mail_intel(projects: Optional[List[str]] = None) -> bool:
    """启动/定时预热：Outlook 在运行时扫描一次并把各项目规则摘要构建好。

    LLM 归纳不在这里做（省 token/内存），用户首次提问时按项目后台生成。
    """
    try:
        ready, _reason = _outlook_ready()
        if not ready:
            return False
        corpus = _load_corpus(days=30, refresh=True)
        if not corpus.get('mails'):
            return False
        for p in (projects or list(_PROJECT_ORDER)):
            try:
                build_project_digest(p, days=30, refresh=False, use_llm=False)
            except Exception as exc:
                logger.debug('预热邮箱情报失败(%s): %s', p, exc)
        return True
    except Exception as exc:
        logger.debug('邮箱情报预热失败: %s', exc)
        return False