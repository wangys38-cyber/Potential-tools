# -*- coding: utf-8 -*-
"""邮件通讯录（v13.3.28）

本地发邮件（本机 Outlook / 备用 SMTP）时，用户通过语音输入说「给张伟发邮件」「抄送李四」，
可能只说出来名字，甚至是同音字（张威 / 张伟）；本模块负责把这些口语称呼解析成真实邮箱地址：

- 存储：运行时数据目录 `email_contacts.json`（默认 D:\\Potential-tools\\data），原子写入；
- 匹配：姓名 / 别名精确匹配 → 子串匹配 → 拼音全拼 / 首字母（含同音字，如 张威→张伟）→
  字符/拼音相似度模糊匹配；按使用次数、收藏加权排序；
- 歧义处理：多个联系人难分高下时返回候选列表，让用户确认，绝不瞎选一个发出去；
- 「我 / 自己 / 我邮箱」→ 通讯录里标记 is_self 的联系人（或发件箱配置的邮箱）；
- 支持从本机 Outlook「联系人」文件夹导入，也支持批量导入 / 手动维护；
- 对外提供 `resolve_recipient()`（发信前解析）、`recipient_from_text()`（从整句语音里找收件人）、
  `names_for_prompt()`（给语音识别 / LLM 校对当提示词，提升中文人名识别准确率）。
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import uuid
from difflib import SequenceMatcher
from email.utils import getaddresses

logger = logging.getLogger(__name__)

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_LOCK = threading.RLock()

EMAIL_RE = re.compile(r'[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}')
_STRICT_EMAIL_RE = re.compile(r'^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$')

_SCORE_MIN = 60.0
_SELF_TOKENS = {'我', '自己', '我自己', '本人', '我的', '我邮箱', '我的邮箱', '我自己邮箱', '我自己的邮箱'}
_GENERIC_WORDS = {'大家', '所有人', '全部', '全体', '团队', '你', '你们', '他', '她', '他们', '她们', '对方'}

_TOKEN_PREFIX = re.compile(
    r'^(?:请|帮我|麻烦|那个|把|将|给|发送给|发送到|发给|发到|寄给|转发给|转给|抄送给|抄送|通知|收件人(?:是|为)?|邮箱(?:是|为)?)[:：\s]*'
)
_TOKEN_SUFFIX = re.compile(
    r'(?:的邮箱地址|的邮箱|邮箱地址|邮箱|的地址|收件人|那边|这里|一下|一份|一封|邮件|吧|啊|呀|呢|哦)+$'
)


# ==================== 存储 ====================
def _store_path():
    custom = os.environ.get('PT_EMAIL_CONTACTS_FILE', '').strip()
    if custom:
        return custom
    base = os.environ.get('DB_DIR', '').strip() or os.path.join(_ROOT, 'data')
    return os.path.join(base, 'email_contacts.json')


def _load():
    path = _store_path()
    if not os.path.exists(path):
        return []
    try:
        with open(path, 'r', encoding='utf-8') as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            data = data.get('contacts') or []
        return [c for c in data if isinstance(c, dict) and c.get('email')]
    except Exception as exc:
        logger.warning('读取邮件通讯录失败: %s', exc)
        return []


def _save(contacts):
    path = _store_path()
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump({'version': 1, 'contacts': contacts}, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _clean_aliases(aliases):
    if not aliases:
        return []
    if isinstance(aliases, str):
        aliases = re.split(r'[,，;；、/\n]+', aliases)
    out = []
    for a in aliases:
        s = str(a or '').strip()
        if s and s not in out:
            out.append(s)
    return out


def _clean_name(name, email):
    s = str(name or '').strip()
    return s or (email.split('@', 1)[0] if email else '未命名')


# ==================== CRUD ====================
def list_contacts():
    """按 收藏 > 使用次数 > 姓名 排序返回全部联系人。"""
    with _LOCK:
        items = _load()
    items.sort(key=lambda c: (0 if c.get('favorite') else 1, -int(c.get('usage_count') or 0),
                              str(c.get('name') or '')))
    return items


def get_contact(contact_id):
    for c in _load():
        if c.get('id') == contact_id:
            return c
    return None


def add_contact(name, email, aliases=None, note='', is_self=False, favorite=False, source='manual'):
    """新增或按邮箱合并更新一条联系人；返回联系人 dict。邮箱不合法抛 ValueError。"""
    email = str(email or '').strip()
    if not _STRICT_EMAIL_RE.match(email):
        raise ValueError('邮箱地址格式不正确：%s' % (email or '（空）'))
    name = _clean_name(name, email)
    aliases = _clean_aliases(aliases)
    with _LOCK:
        contacts = _load()
        now = time.time()
        for c in contacts:
            if str(c.get('email') or '').lower() == email.lower():
                if name and (name != c.get('email', '').split('@')[0]):
                    c['name'] = name
                merged = list(c.get('aliases') or [])
                for a in aliases:
                    if a not in merged and a != c.get('name'):
                        merged.append(a)
                c['aliases'] = merged
                if note:
                    c['note'] = str(note).strip()
                if is_self:
                    c['is_self'] = True
                if favorite:
                    c['favorite'] = True
                c['updated_at'] = now
                _save(contacts)
                return c
        rec = {
            'id': 'ct_' + uuid.uuid4().hex[:10],
            'name': name,
            'email': email,
            'aliases': [a for a in aliases if a != name],
            'note': str(note or '').strip(),
            'is_self': bool(is_self),
            'favorite': bool(favorite),
            'source': source or 'manual',
            'usage_count': 0,
            'last_used_at': 0,
            'created_at': now,
            'updated_at': now,
        }
        contacts.append(rec)
        if rec['is_self']:
            for c in contacts:
                if c is not rec and c.get('is_self'):
                    c['is_self'] = False
        _save(contacts)
        return rec


def update_contact(contact_id, **fields):
    with _LOCK:
        contacts = _load()
        for i, c in enumerate(contacts):
            if c.get('id') != contact_id:
                continue
            if 'email' in fields and fields['email']:
                em = str(fields['email']).strip()
                if not _STRICT_EMAIL_RE.match(em):
                    raise ValueError('邮箱地址格式不正确：%s' % em)
                c['email'] = em
            if 'name' in fields and fields['name']:
                c['name'] = str(fields['name']).strip()
            if 'aliases' in fields and fields['aliases'] is not None:
                c['aliases'] = _clean_aliases(fields['aliases'])
            if 'note' in fields and fields['note'] is not None:
                c['note'] = str(fields['note']).strip()
            if 'is_self' in fields:
                c['is_self'] = bool(fields['is_self'])
                if c['is_self']:
                    for j, other in enumerate(contacts):
                        if j != i:
                            other['is_self'] = False
            if 'favorite' in fields:
                c['favorite'] = bool(fields['favorite'])
            c['updated_at'] = time.time()
            contacts[i] = c
            _save(contacts)
            return c
    return None


def delete_contact(contact_id):
    with _LOCK:
        contacts = _load()
        new = [c for c in contacts if c.get('id') != contact_id]
        if len(new) == len(contacts):
            return False
        _save(new)
        return True


def import_contacts(items):
    """批量导入 [{name, email, aliases?, note?, source?}]，按邮箱去重。返回统计。"""
    added = updated = skipped = 0
    for it in items or []:
        if not isinstance(it, dict):
            skipped += 1
            continue
        em = str(it.get('email') or '').strip()
        if not _STRICT_EMAIL_RE.match(em):
            skipped += 1
            continue
        name = _clean_name(it.get('name'), em)
        aliases = _clean_aliases(it.get('aliases'))
        source = it.get('source') or 'import'
        try:
            existed = any(str(c.get('email') or '').lower() == em.lower() for c in _load())
            add_contact(name, em, aliases=aliases, note=it.get('note') or '', source=source)
            if existed:
                updated += 1
            else:
                added += 1
        except Exception:
            skipped += 1
    return {'added': added, 'updated': updated, 'skipped': skipped}


def import_from_text(text):
    """从纯文本批量导入：每行一个联系人，支持
    `姓名, 邮箱`、`姓名 <邮箱>`、`邮箱, 姓名`、`姓名<Tab>邮箱`，以及只写邮箱（姓名取邮箱前缀）；
    也接受 `姓名：邮箱` / 中文逗号 / 分号分隔。按邮箱去重（重复的合并姓名/别名）。"""
    items = []
    for raw in str(text or '').splitlines():
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        m = EMAIL_RE.search(line)
        if not m:
            continue
        email = m.group(0).strip()
        before = line[:m.start()]
        after = line[m.end():]
        name = ''
        # `姓名 <邮箱>`：邮箱前的内容；或 `邮箱, 姓名`：邮箱后的内容
        cand_before = re.sub(r'[<〈(（\s,，;；:：\-]+$', '', before).strip(' ,，;；:：\t<>〈〉()（）')
        cand_after = after.strip(' ,，;；:：\t<>〈〉()（）')
        if cand_before and not EMAIL_RE.search(cand_before):
            name = cand_before
        elif cand_after and not EMAIL_RE.search(cand_after):
            name = re.split(r'[,，;；\t]', cand_after)[0].strip()
        name = re.sub(r'^(?:姓名|名字|name)[:：\s]+', '', name, flags=re.IGNORECASE).strip()
        items.append({'name': name, 'email': email, 'source': 'import'})
    return import_contacts(items)


def import_from_outlook(limit=800, timeout=25.0):
    """从本机 Outlook「联系人」导入（带超时，Outlook 卡住时不拖死请求）；失败返回 ok=False + 说明。"""
    from services import outlook_mail
    if not outlook_mail.available():
        return {'ok': False, 'error': '本机未检测到 Outlook（仅 Windows 安装 Outlook 且装有 pywin32 时可用）'}
    import threading as _th
    box = {}

    def _run():
        try:
            box['items'] = outlook_mail.list_contacts(limit=limit)
        except Exception as exc:  # pragma: no cover - 防御
            box['error'] = str(exc)

    t = _th.Thread(target=_run, name='outlook-contacts-import', daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        return {'ok': False, 'error': '读取本机 Outlook 联系人超时（Outlook 可能未打开或未登录）'}
    if box.get('error'):
        return {'ok': False, 'error': '读取本机 Outlook 联系人失败：%s' % box['error']}
    items = box.get('items') or []
    if not items:
        return {'ok': False, 'error': '本机 Outlook 没有读到联系人（Outlook 未打开 / 未登录，或「联系人」文件夹为空）'}
    for it in items:
        it.setdefault('source', 'outlook')
        extra = []
        if it.get('company'):
            extra.append(it['company'])
        if it.get('title'):
            extra.append(it['title'])
        if extra:
            it['aliases'] = _clean_aliases(list(it.get('aliases') or []) + extra)
            it['note'] = ' '.join([x for x in [it.get('company'), it.get('title')] if x])
    stats = import_contacts(items)
    stats['ok'] = True
    stats['read'] = len(items)
    return stats


def record_usage_by_emails(emails):
    targets = {str(e or '').strip().lower() for e in (emails or []) if e}
    if not targets:
        return
    with _LOCK:
        contacts = _load()
        changed = False
        for c in contacts:
            if str(c.get('email') or '').lower() in targets:
                c['usage_count'] = int(c.get('usage_count') or 0) + 1
                c['last_used_at'] = time.time()
                changed = True
        if changed:
            _save(contacts)


# ==================== 匹配 ====================
def _norm(s):
    s = str(s or '').lower().strip()
    s = re.sub(r'[\s·•\-_.,，。;；:：()（）\[\]【】"\'“”‘’\u3000]', '', s)
    return s


_PINYIN_CACHE = {}


def _pinyin_forms(s):
    """返回 [(全拼, 首字母)]；没有 pypinyin 时返回空列表（仍可用字面匹配）。"""
    raw = str(s or '').strip()
    if not raw:
        return []
    if raw in _PINYIN_CACHE:
        return _PINYIN_CACHE[raw]
    forms = []
    try:
        from pypinyin import lazy_pinyin, Style
        full = ''.join(lazy_pinyin(raw, style=Style.NORMAL)).lower()
        initials = ''.join(lazy_pinyin(raw, style=Style.FIRST_LETTER)).lower()
        if full:
            forms.append((full, initials))
    except Exception as exc:
        logger.debug('pypinyin 拼音转换失败（退回字面匹配）: %s', exc)
    _PINYIN_CACHE[raw] = forms
    return forms


def _score_contact(token_norm, token_pys, c):
    names = [c.get('name') or ''] + list(c.get('aliases') or [])
    best = 0.0
    for nm in names:
        n = _norm(nm)
        if not n:
            continue
        s = 0.0
        if token_norm == n:
            s = 100.0
        elif len(n) >= 2 and (n in token_norm or token_norm in n):
            short, long_ = (n, token_norm) if len(n) <= len(token_norm) else (token_norm, n)
            if len(short) >= 2:
                s = 78.0 + 12.0 * len(short) / max(len(long_), 1)
        if s < 90 and token_pys:
            for tf, ti in token_pys:
                for cf, ci in _pinyin_forms(nm):
                    if tf and tf == cf:
                        s = max(s, 92.0)
                    elif ti and ci and ti == ci and len(ti) >= 2 and len(ti) == len(ci):
                        s = max(s, 80.0)
                    elif len(tf) >= 3 and len(cf) >= 3 and (tf in cf or cf in tf):
                        short, long_ = (tf, cf) if len(tf) <= len(cf) else (cf, tf)
                        s = max(s, 70.0 + 12.0 * len(short) / max(len(long_), 1))
        if s < 60:
            r = SequenceMatcher(None, token_norm, n).ratio()
            if r >= 0.66:
                s = max(s, 40.0 + r * 30.0)
            if token_norm and len(token_norm) >= 4 and len(token_norm) <= len(c.get('email') or '') \
                    and token_norm in str(c.get('email') or '').lower():
                s = max(s, 70.0)
        if s > best:
            best = s
    if best <= 0:
        return 0.0
    best += min(6.0, float(c.get('usage_count') or 0) * 0.6)
    if c.get('favorite'):
        best += 2.0
    return best


def _lookup(token, contacts=None, self_name='', self_email=''):
    """把单个称呼解析为候选联系人列表（已按分数降序）。"""
    token = str(token or '').strip()
    tnorm = _norm(token)
    if not tnorm:
        return []
    contacts = _load() if contacts is None else contacts
    if tnorm in {_norm(x) for x in _SELF_TOKENS}:
        # 我 / 自己 → 本人：通讯录里显式标记 is_self 的联系人优先，其次调用方给的 self_email，再次发件邮箱
        for c in contacts:
            if c.get('is_self') and c.get('email'):
                return [{'id': c.get('id'), 'name': c.get('name'), 'email': c.get('email'), 'score': 100.0}]
        if self_email and _STRICT_EMAIL_RE.match(self_email):
            for c in contacts:
                if str(c.get('email') or '').lower() == self_email.lower():
                    return [{'id': c.get('id'), 'name': c.get('name'), 'email': c.get('email'), 'score': 100.0}]
            return [{'id': '', 'name': self_name or '我', 'email': self_email, 'score': 100.0}]
        if self_name:
            cands = _lookup(self_name, contacts)
            if cands:
                return cands
        return []
    if _STRICT_EMAIL_RE.match(token):
        for c in contacts:
            if str(c.get('email') or '').lower() == token.lower():
                return [{'id': c.get('id'), 'name': c.get('name'), 'email': c.get('email'), 'score': 100.0}]
        return [{'id': '', 'name': '', 'email': token, 'score': 100.0}]
    tpys = _pinyin_forms(token)
    out = []
    for c in contacts:
        sc = _score_contact(tnorm, tpys, c)
        if sc >= _SCORE_MIN:
            out.append({'id': c.get('id'), 'name': c.get('name'), 'email': c.get('email'),
                        'aliases': list(c.get('aliases') or []), 'score': round(sc, 1)})
    out.sort(key=lambda x: -x['score'])
    return out


def _clean_token(token):
    t = str(token or '').strip()
    t = re.sub(r'^[<《「『"\'“”‘’\s]+|[>》」』"\'“”‘’\s]+$', '', t)
    t = _TOKEN_PREFIX.sub('', t)
    t = _TOKEN_SUFFIX.sub('', t)
    t = _TOKEN_PREFIX.sub('', t)
    return t.strip()


def resolve_recipient(text, self_name='', self_email='', contacts=None):
    """把收件人文本（邮箱 / 姓名 / 语音同音字 / 混合列表）解析为邮箱地址。

    返回 dict：
      recipients: [{name, email, token, score, contact_id}]
      emails: ['a@x.com', ...]
      unresolved: ['xxx']            # 通讯录里找不到
      ambiguous: [{token, candidates: [{name, email, score}]}]
      ok: bool
    """
    raw = str(text or '').strip()
    contacts = _load() if contacts is None else contacts
    recipients, unresolved, ambiguous = [], [], []
    if not raw:
        return {'input': raw, 'recipients': [], 'emails': [], 'unresolved': [],
                'ambiguous': [], 'ok': False}

    seen_emails = set()

    def _add(email, name='', token='', score=100.0, cid=''):
        low = str(email or '').strip().lower()
        if not low or low in seen_emails:
            return
        seen_emails.add(low)
        recipients.append({'name': name or '', 'email': str(email).strip(), 'token': token,
                           'score': score, 'contact_id': cid})

    # 1) Name <email> 形式整段认领
    rest = raw
    try:
        for nm, addr in getaddresses([raw]):
            if addr and _STRICT_EMAIL_RE.match(addr) and ('<' in raw and addr in raw):
                known = next((c for c in contacts if str(c.get('email') or '').lower() == addr.lower()), None)
                _add(addr, nm or (known or {}).get('name') or '', token=addr,
                     cid=(known or {}).get('id', ''))
                rest = re.sub(r'[^,;，；\n]*<\s*' + re.escape(addr) + r'\s*>', ' ', rest, flags=re.IGNORECASE)
        # 2) 裸邮箱
        for addr in EMAIL_RE.findall(rest):
            known = next((c for c in contacts if str(c.get('email') or '').lower() == addr.lower()), None)
            _add(addr, (known or {}).get('name') or '', token=addr, cid=(known or {}).get('id', ''))
        rest = EMAIL_RE.sub(' ', rest)
    except Exception as exc:
        logger.debug('解析邮箱地址片段失败: %s', exc)

    # 3) 其余按称呼切分
    parts = re.split(r'[,，;；、\n]+|\s+(?:和|与|及)\s+', rest)
    tokens = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        # 英文姓名带空格：整体保留；中文整段也整体保留
        cleaned = _clean_token(p)
        if cleaned and cleaned not in _GENERIC_WORDS:
            tokens.append(cleaned)
    # 兜底：空格分隔的多个称呼（如「张伟 李四」），仅当逐个都能识别时展开
    expanded = []
    for tok in tokens:
        if ' ' in tok:
            sub = [_clean_token(x) for x in tok.split() if _clean_token(x)]
            if len(sub) >= 2 and all(_lookup(x, contacts, self_name=self_name, self_email=self_email) for x in sub):
                expanded.extend(sub)
                continue
        expanded.append(tok)
    tokens = expanded
    for tok in tokens:
        if _norm(tok) in _GENERIC_WORDS:
            continue
        cands = _lookup(tok, contacts, self_name=self_name, self_email=self_email)
        if not cands:
            unresolved.append(tok)
            continue
        top = cands[0]
        if len(cands) == 1:
            _add(top['email'], top['name'], token=tok, score=top['score'], cid=top.get('id', ''))
            continue
        second = cands[1]
        if top['score'] >= 90 and (top['score'] - second['score']) >= 12:
            _add(top['email'], top['name'], token=tok, score=top['score'], cid=top.get('id', ''))
        elif (top['score'] - second['score']) >= 15:
            _add(top['email'], top['name'], token=tok, score=top['score'], cid=top.get('id', ''))
        else:
            ambiguous.append({'token': tok, 'candidates': cands[:4]})

    ok = bool(recipients) and not unresolved and not ambiguous
    return {'input': raw, 'recipients': recipients, 'emails': [r['email'] for r in recipients],
            'unresolved': unresolved, 'ambiguous': ambiguous, 'ok': ok}


def resolve_to_emails(text, self_name='', self_email=''):
    """发信前调用：返回 (emails, recipients, error)。出错时 error 是可直接展示给用户的中文说明。"""
    res = resolve_recipient(text, self_name=self_name, self_email=self_email)
    if res['ambiguous']:
        bits = []
        for amb in res['ambiguous']:
            opts = '、'.join('%s（%s）' % (c.get('name') or c.get('email'), c.get('email')) for c in amb['candidates'])
            bits.append('「%s」匹配到多个联系人：%s' % (amb['token'], opts))
        return [], [], '；'.join(bits) + '。请说全名或直接给出邮箱地址'
    if res['unresolved']:
        miss = '、'.join('「%s」' % t for t in res['unresolved'])
        return [], [], '邮件通讯录里没找到收件人%s，请先在「设置 → 邮件通讯录」里添加，或直接说出完整邮箱地址' % miss
    if not res['emails']:
        return [], [], '未指定收件人，请告诉我要发给谁（通讯录里的姓名或邮箱地址）'
    return res['emails'], res['recipients'], ''


def _all_contacts_result(token=''):
    """通讯录全部联系人 → CC 收件人（去重，按 收藏 > 使用次数 > 姓名 排序）。"""
    recipients, seen = [], set()
    for c in list_contacts():
        em = str(c.get('email') or '').strip()
        low = em.lower()
        if not em or low in seen or not _STRICT_EMAIL_RE.match(em):
            continue
        seen.add(low)
        recipients.append({'name': c.get('name') or '', 'email': em, 'token': token,
                           'score': 100.0, 'contact_id': c.get('id') or ''})
    return {'status': 'ok' if recipients else 'none',
            'emails': [r['email'] for r in recipients],
            'names': [r.get('name') or '' for r in recipients],
            'recipients': recipients, 'token': token, 'scope': 'all',
            'message': '' if recipients else '邮件通讯录为空，没有可抄送的联系人'}


_CC_ALL_RE = re.compile(
    r'(?:'
    r'(?:通讯录|邮件通讯录)(?:里|中|内)?(?:的)?(?:所有|全部|全体)(?:的)?(?:联系人|人|成员|邮箱)?'
    r'|(?:所有|全部|全体)(?:的)?(?:联系人|人|成员)'
    r'|(?:通讯录|邮件通讯录)(?:里|中|内)?(?:的)?全部'
    r'|all\s*(?:the\s*)?contacts?'
    r'|everyone\s*in\s*(?:the\s*)?(?:address\s*book|contacts?)'
    r')', re.I)


def _is_all_contacts_phrase(text):
    s = re.sub(r'\s+', '', str(text or '')).lower()
    if not s:
        return False
    # 必须带「所有 / 全部 / 全体」语义才展开通讯录，避免把「抄送联系人」误展开成全部
    if not any(w in s for w in ('所有', '全部', '全体', 'allcontacts', 'everyone')):
        return False
    return bool(_CC_ALL_RE.search(s))


def _resolve_cc_raw(raw, self_name='', self_email='', contacts=None):
    """解析抄送文本：支持「通讯录中的所有人」或 邮箱 / 姓名 / 同音字列表。"""
    text = str(raw or '').strip()
    if not text:
        return {'status': 'none', 'emails': [], 'names': [], 'recipients': [],
                'token': '', 'scope': '', 'message': ''}
    # 去掉前缀「抄送给 / cc:」与引号
    cleaned = re.sub(r'^(?:抄送(?:给|至|到)?|cc)\s*[:：]?\s*', '', text, flags=re.I).strip()
    cleaned = re.sub(r'^(?:通讯录|邮件通讯录)(?:里|中|内)?的?', '', cleaned).strip()
    if _is_all_contacts_phrase(text) or _is_all_contacts_phrase(cleaned):
        return _all_contacts_result(token=text)
    # 「抄送我 / 我自己 / 本人」：已由全局自动抄送规则处理，不重复加
    if _norm(cleaned) in {_norm(x) for x in _SELF_TOKENS}:
        return {'status': 'none', 'emails': [], 'names': [], 'recipients': [],
                'token': text, 'scope': 'self', 'message': ''}
    res = resolve_recipient(cleaned, self_name=self_name, self_email=self_email,
                            contacts=contacts)
    if res['ambiguous']:
        return {'status': 'ambiguous', 'emails': [], 'names': [],
                'candidates': res['ambiguous'][0]['candidates'],
                'recipients': [], 'token': cleaned, 'scope': 'specific',
                'message': '抄送人「%s」匹配到多个联系人' % cleaned}
    if res['unresolved']:
        return {'status': 'unresolved', 'emails': [], 'names': [], 'recipients': [],
                'candidates': [], 'token': '、'.join(res['unresolved']),
                'scope': 'specific',
                'message': '邮件通讯录里没找到抄送人「%s」' % '、'.join(res['unresolved'])}
    if not res['emails']:
        return {'status': 'none', 'emails': [], 'names': [], 'recipients': [],
                'token': cleaned, 'scope': '', 'message': ''}
    return {'status': 'ok', 'emails': res['emails'],
            'names': [r.get('name') or '' for r in res['recipients']],
            'recipients': res['recipients'], 'token': cleaned, 'scope': 'specific', 'message': ''}


def resolve_cc_emails(text):
    """发信工具调用：把 cc 参数解析成 (emails, recipients, error)。"""
    res = _resolve_cc_raw(text)
    if res['status'] == 'ambiguous':
        opts = '、'.join('%s（%s）' % (c.get('name') or c.get('email'), c.get('email'))
                        for c in (res.get('candidates') or []))
        return [], [], '抄送人匹配到多个联系人：%s。请说全名或直接给出邮箱地址' % opts
    if res['status'] == 'unresolved':
        return [], [], '邮件通讯录里没找到抄送人「%s」，请先在「设置 → 邮件通讯录」里添加，或直接给出完整邮箱地址' % (
            res.get('token') or '')
    if res['status'] != 'ok':
        return [], [], ''
    return list(res['emails']), list(res['recipients']), ''


def cc_from_text(question):
    """从整句语音提问里找抄送要求（支持「抄送通讯录中的所有人」「抄送张三、李四」）。

    返回 dict：{'status': 'ok'|'none'|'unresolved'|'ambiguous', 'emails': [...],
                'names': [...], 'recipients': [...], 'scope': 'all'|'specific',
                'token': str, 'message': str}
    """
    q = str(question or '').strip()
    empty = {'status': 'none', 'emails': [], 'names': [], 'recipients': [],
             'candidates': [], 'token': '', 'scope': '', 'message': ''}
    if not q:
        return empty
    m = re.search(r'(?:抄送|cc)\s*(?:给|至|到)?\s*[:：]?\s*(.+)$', q, re.I)
    if not m:
        return empty
    seg = m.group(1).strip()
    # 截到句末或客套话之前
    seg = re.split(r'[。；;\n]|(?:\s|,|，)*(?:谢谢|感谢|请确认|请查收|辛苦了|thanks|thank you)',
                   seg, maxsplit=1, flags=re.I)[0].strip(' ，,、')
    if not seg:
        return empty
    # 「抄送张三，同时发给李四」这类倒装：只取抄送后到下一个动作前
    seg = re.split(r'[，,]\s*(?:并|同时|然后|再)\s*(?:发送|发|通知|生成)', seg, maxsplit=1)[0].strip(' ，,、')
    # 若同一句里还出现了多个逗号分隔的抄送对象，只取紧跟抄送的那一段；
    # 但「抄送通讯录中的所有 人」被截断时用原句兜底
    res = _resolve_cc_raw(seg)
    return res


# 「发给我 / 发个邮件给我 / 给我发邮件 / 发我邮箱 / 我自己的邮箱」→ 本人邮箱（v13.4.7）
# 口语里「邮件」「给」常夹在「发」和「我」中间（发个邮件给我），旧正则只认「发…我」紧挨着会漏掉，
# 结果「发个邮件给我，告诉我要完成 ios 的上架工作」被反问「要发给谁」。这里把常见说法都认上，
# 同时用 (?<!告) 排除「告诉我」的干扰，用 (?!们) 避免把「我们」当本人。
_SELF_ADDR_PATTERNS = (
    re.compile(r'(?:发|发送|寄|抄送|转|传)(?:个|封|一封|一份|一个|一下|条)?\s*'
               r'(?:邮件|mail|email|信息|消息)?\s*(?:给|到|至)\s*(?:我|自己|本人)(?!们)'),
    re.compile(r'(?:发|发送|寄)(?:个|封|一封|一份|一个|一下|条)?\s*(?:邮件|mail|email)\s*'
               r'(?:来)?\s*(?:提醒|通知|告诉)\s*我(?!们)'),
    re.compile(r'(?<!告)给\s*(?:我|自己|本人)\s*(?:发|发送|寄|抄送|转|传)'),
    re.compile(r'(?:发|送|寄|抄送|转|传)(?:送|给|到|至)?\s*(?:我|自己|本人)(?!们)\s*(?:的)?\s*'
               r'(?:邮箱|邮件地址|email|mail)?'),
    re.compile(r'(?:我|自己|本人)(?:的)?\s*(?:邮箱|邮件地址|email|mail)'),
)


def _has_self_address(question):
    """句子里出现「给我 / 发个邮件给我 / 发我邮箱 …」这类把收件人指向自己的说法。"""
    q = str(question or '')
    return any(p.search(q) for p in _SELF_ADDR_PATTERNS)


def recipient_from_text(question, self_name='', self_email=''):
    """从整句语音提问里找收件人（用于小模型没调工具时的确定性兜底）。

    返回 dict：{'status': 'ok'|'ambiguous'|'unresolved'|'none', 'emails': [...], 'names': [...],
                'candidates': [...], 'token': str, 'message': str}
    """
    q = str(question or '').strip()
    if not q:
        return {'status': 'none', 'emails': [], 'names': [], 'candidates': [], 'token': '', 'message': ''}

    # 1) 明确邮箱
    m = EMAIL_RE.search(q)
    if m:
        res = resolve_recipient(m.group(0), self_name=self_name, self_email=self_email)
        return {'status': 'ok', 'emails': res['emails'], 'names': [r.get('name') or '' for r in res['recipients']],
                'candidates': [], 'token': m.group(0), 'message': ''}

    # 2) 发给我 / 发个邮件给我 / 给我发 / 我邮箱 → 本人邮箱
    if _has_self_address(q):
        res = resolve_recipient('我', self_name=self_name, self_email=self_email)
        if res['ok']:
            return {'status': 'ok', 'emails': res['emails'], 'names': [r.get('name') or '我' for r in res['recipients']],
                    'candidates': [], 'token': '我', 'message': ''}

    contacts = _load()
    # 3) 整句里直接出现了联系人姓名 / 别名（如「把 Santos 的 Blocker 发给张伟」）
    qn = _norm(q)
    hits = []
    for c in contacts:
        for nm in [c.get('name') or ''] + list(c.get('aliases') or []):
            n = _norm(nm)
            if len(n) >= 2 and n in qn:
                hits.append((_score_contact(n, _pinyin_forms(nm), c), c))
                break
    if hits:
        hits.sort(key=lambda x: -x[0])
        top_sc, top_c = hits[0]
        if len(hits) >= 2 and (top_sc - hits[1][0]) < 12:
            # 同名 / 同分多个联系人 → 不瞎选，交给用户确认
            return {'status': 'ambiguous', 'emails': [], 'names': [],
                    'candidates': [{'id': c.get('id'), 'name': c.get('name'),
                                    'email': c.get('email'), 'score': round(sc, 1)}
                                   for sc, c in hits[:4]],
                    'token': top_c.get('name') or '', 'message': '收件人「%s」匹配到多个联系人' % (top_c.get('name') or '')}
        c = top_c
        res = resolve_recipient(c.get('email'), self_name=self_name, self_email=self_email)
        return {'status': 'ok', 'emails': res['emails'], 'names': [c.get('name') or ''],
                'candidates': [], 'token': c.get('name') or '', 'message': ''}

    # 4) 「发给 / 转给 / 抄送给 / 通知 XXX」后面的称呼（可能是同音字）
    for pat in (r'(?:发送给|发给|转发给|转给|抄送给|抄送|通知|收件人是|收件人|给)\s*([\u4e00-\u9fa5A-Za-z·]{2,16})',):
        mm = re.search(pat, q)
        if not mm:
            continue
        tok = mm.group(1)
        # 截断常见的后续词
        tok = re.split(r'(?:发|寄|转|抄|看|一下|一份|一封|邮件|邮箱|吧|啊|的)', tok)[0]
        tok = _clean_token(tok)
        if not tok or tok in _GENERIC_WORDS or _norm(tok) in {'我', '自己'}:
            continue
        res = resolve_recipient(tok, self_name=self_name, self_email=self_email)
        if res['ambiguous']:
            return {'status': 'ambiguous', 'emails': [], 'names': [], 'candidates': res['ambiguous'][0]['candidates'],
                    'token': tok, 'message': '收件人「%s」匹配到多个联系人' % tok}
        if res['ok']:
            return {'status': 'ok', 'emails': res['emails'],
                    'names': [r.get('name') or '' for r in res['recipients']],
                    'candidates': [], 'token': tok, 'message': ''}
        if res['unresolved']:
            return {'status': 'unresolved', 'emails': [], 'names': [], 'candidates': [],
                    'token': tok, 'message': '通讯录里没找到收件人「%s」' % tok}
    return {'status': 'none', 'emails': [], 'names': [], 'candidates': [], 'token': '', 'message': ''}


def find_contacts(query, limit=12):
    """搜索联系人（姓名 / 别名 / 邮箱 / 拼音），供智能体工具与页面筛选使用。"""
    q = str(query or '').strip()
    contacts = _load()
    if not q:
        items = sorted(contacts, key=lambda c: (0 if c.get('favorite') else 1,
                                                -int(c.get('usage_count') or 0), str(c.get('name') or '')))
        return items[:limit]
    qn = _norm(q)
    qpys = _pinyin_forms(q)
    scored = []
    for c in contacts:
        sc = _score_contact(qn, qpys, c)
        if qn and qn in str(c.get('email') or '').lower():
            sc = max(sc, 75.0)
        if qn and qn in _norm(c.get('note') or ''):
            sc = max(sc, 65.0)
        if sc >= _SCORE_MIN:
            scored.append((sc, c))
    scored.sort(key=lambda x: -x[0])
    return [c for _, c in scored[:limit]]


def names_for_prompt(limit=80):
    """给语音识别初始提示词 / LLM 校对用的联系人姓名列表（去重、限制数量）。"""
    names = []
    for c in list_contacts():
        for nm in [c.get('name') or ''] + list(c.get('aliases') or []):
            nm = str(nm).strip()
            if 2 <= len(nm) <= 12 and nm not in names and not EMAIL_RE.match(nm):
                names.append(nm)
            if len(names) >= limit:
                return names
    return names


def self_email_hint():
    """「我」的兜底邮箱：通讯录里标记 is_self 的联系人 → 设置里的发件邮箱。"""
    contacts = _load()
    for c in contacts:
        if c.get('is_self') and c.get('email'):
            return str(c.get('email'))
    try:
        from db import get_config
        cfg = get_config('smtp_mail_config') or {}
        em = str(cfg.get('username') or '').strip()
        if _STRICT_EMAIL_RE.match(em):
            return em
    except Exception as exc:
        logger.debug('读取发件邮箱配置失败: %s', exc)
    return ''