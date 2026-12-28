# -*- coding: utf-8 -*-
"""多轮会话状态层（v13.5.0）：把散在路由 / 统一智能体 / 知识库里的上下文逻辑收口到一处。

职责
----
- **状态持久化**：``conversation_state`` 表（与 users.db 同库），内存只做热缓存——
  服务重启 / watchdog 拉起 / 手机端与桌面端切换后，「上一轮是反问」这类状态不再丢；
- **待澄清追问**：反问（缺项目 / 缺收件人 / 信息不足）时记下原问题，用户下一句短答
  （「Santos」「发给我」「丰华」）自动合并回原问题再执行（15 分钟有效）；
- **指代补全**：指代型追问（「那未解决的呢」「它这周新增了多少 CR」）没点名项目时，
  从上一轮对话（问题优先、再看回答）里找回唯一提到的项目名；
- **对话块 / 缓存签名**：给统一智能体的提示词注入最近对话（``format_dialogue``），
  并生成答案缓存键里的上下文签名（``history_sig``）。

数据表（懒创建，首次写入时建）::

    CREATE TABLE IF NOT EXISTS conversation_state (
        user_id INTEGER NOT NULL,
        name    TEXT    NOT NULL,
        value   TEXT,                -- JSON
        updated_at REAL,
        PRIMARY KEY (user_id, name)
    );
"""
from __future__ import annotations

import json
import logging
import os
import re
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_LOCK = threading.RLock()
_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversation_state (
    user_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    value TEXT,
    updated_at REAL,
    PRIMARY KEY (user_id, name)
)
"""

# ---------------- 待澄清追问 ----------------
CLARIFY_TTL = 900             # 15 分钟内有效
CLARIFY_MAX_ANSWER = 300      # 反问式回答通常很短；长回答里出现「哪个项目」不算反问
FOLLOWUP_MAX_LEN = 16         # 超过这个长度视为用户换了新问题，不再合并
_CLARIFY_NAME = 'clarify'

# 内存热缓存：user_key(str) -> {'question','answer','ts'}（与落库的 value 同构）
CLARIFY_CACHE: Dict[str, Dict[str, Any]] = {}

_CLARIFY_PATTERNS = (
    re.compile(r'(是|问的是|说明是|确认是|指的是)?(哪|那)个项目'),
    re.compile(r'(要)?发给谁'),
    re.compile(r'(请|先)?(提供|给出|补充|告诉).{0,8}(收件人|邮箱|姓名)'),
    re.compile(r'收件人.{0,10}(姓名|邮箱|是谁)'),
    re.compile(r'信息不足'),
    re.compile(r'还缺.{0,8}(收件人|项目|内容)'),
    re.compile(r'把.{0,12}发给谁'),
)

# ---------------- 指代补全 ----------------
_FOLLOWUP_PREFIXES = ('那', '那么', '它', '这个', '那个', '该', '还有', '以及', '再', '继续', '同样',
                      '上面', '刚才', '他', '她', '其')
_FOLLOWUP_GLOBAL_WORDS = ('所有', '全部', '各项目', '整体', '对比', '排行', '排名', '分布', '汇总', '标签')
_FOLLOWUP_PRONOUNS = ('它', '这个', '那个', '该', '上面', '刚才', '同样')


# ==================== 存储 ====================
def _resolve_db_path() -> str:
    """与 routes.knowledge_base.DB_PATH 同口径：DB_DIR 环境变量优先，否则 <repo>/data/users.db。"""
    base = (os.environ.get('DB_DIR') or '').strip()
    if not base:
        base = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data')
    return os.path.join(os.path.abspath(base), 'users.db')


def _connect() -> sqlite3.Connection:
    path = _resolve_db_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path, timeout=15)
    conn.execute(_SCHEMA)
    return conn


def _load(user_id: Any, name: str) -> Any:
    """从库里读一个状态（JSON 反序列化）；没有返回 None。"""
    try:
        conn = _connect()
        try:
            row = conn.execute('SELECT value FROM conversation_state WHERE user_id=? AND name=?',
                               (int(user_id or 0), name)).fetchone()
        finally:
            conn.close()
        if not row or not row[0]:
            return None
        return json.loads(row[0])
    except Exception as exc:
        logger.debug('会话状态读取失败(%s/%s): %s', user_id, name, exc)
        return None


def _save(user_id: Any, name: str, value: Any) -> None:
    try:
        payload = json.dumps(value, ensure_ascii=False)
        with _LOCK:
            conn = _connect()
            try:
                conn.execute(
                    'INSERT INTO conversation_state (user_id, name, value, updated_at) VALUES (?,?,?,?) '
                    'ON CONFLICT(user_id, name) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at',
                    (int(user_id or 0), name, payload, time.time()))
                conn.commit()
            finally:
                conn.close()
    except Exception as exc:
        logger.debug('会话状态写入失败(%s/%s): %s', user_id, name, exc)


def _delete(user_id: Any, name: Optional[str] = None) -> None:
    try:
        with _LOCK:
            conn = _connect()
            try:
                if name is None:
                    conn.execute('DELETE FROM conversation_state WHERE user_id=?', (int(user_id or 0),))
                else:
                    conn.execute('DELETE FROM conversation_state WHERE user_id=? AND name=?',
                                 (int(user_id or 0), name))
                conn.commit()
            finally:
                conn.close()
    except Exception as exc:
        logger.debug('会话状态删除失败(%s/%s): %s', user_id, name, exc)


def clear_user(user_id: Any) -> None:
    """清空该用户的全部会话状态（内存 + 库）：客户端「清空对话」时调用。"""
    CLARIFY_CACHE.pop(str(user_id), None)
    _delete(user_id, None)


# ---------------- 通用键值状态（v13.6.0：确认卡片等也落在这张表） ----------------
def save_state(user_id: Any, name: str, value: Any) -> None:
    _save(user_id, name, value)


def load_state(user_id: Any, name: str) -> Any:
    return _load(user_id, name)


def delete_state(user_id: Any, name: str) -> None:
    _delete(user_id, name)


def delete_states_before(prefix: str, cutoff_ts: float) -> int:
    """删除 name 以 prefix 开头、且 updated_at 早于 cutoff_ts 的状态行（过期确认卡片清理）。"""
    try:
        with _LOCK:
            conn = _connect()
            try:
                cur = conn.execute(
                    'DELETE FROM conversation_state WHERE name LIKE ? AND updated_at < ?',
                    (prefix + '%', float(cutoff_ts)))
                conn.commit()
                return cur.rowcount or 0
            finally:
                conn.close()
    except Exception as exc:
        logger.debug('会话状态批量清理失败(%s): %s', prefix, exc)
        return 0


# ==================== 待澄清追问 ====================
def is_clarify_answer(answer: str) -> bool:
    """这句话是不是在向用户反问（缺项目 / 缺收件人 / 信息不足）。"""
    t = (answer or '').strip()
    if not t or len(t) > CLARIFY_MAX_ANSWER:
        return False
    return any(p.search(t) for p in _CLARIFY_PATTERNS)


def _clarify_state(user_id: Any) -> Optional[Dict[str, Any]]:
    """优先内存，未命中回落到库（服务重启后从库恢复）。"""
    key = str(user_id)
    st = CLARIFY_CACHE.get(key)
    if isinstance(st, dict):
        return st
    val = _load(user_id, _CLARIFY_NAME)
    if isinstance(val, dict):
        CLARIFY_CACHE[key] = val
        return val
    return None


def note_clarify(user_id: Any, question: str, answer: str) -> None:
    """回答是反问 → 记住原问题（落库）；不是反问 → 清掉上一轮的待澄清状态。"""
    try:
        if is_clarify_answer(answer) and (question or '').strip():
            val = {'question': question.strip(), 'answer': (answer or '')[:200], 'ts': time.time()}
            CLARIFY_CACHE[str(user_id)] = val
            _save(user_id, _CLARIFY_NAME, val)
        else:
            clear_clarify(user_id)
    except Exception as exc:
        logger.debug('记录待澄清追问失败: %s', exc)


def clear_clarify(user_id: Any) -> None:
    CLARIFY_CACHE.pop(str(user_id), None)
    _delete(user_id, _CLARIFY_NAME)


def merge_clarify(user_id: Any, question: str) -> Optional[str]:
    """上一轮是反问、这一句是短答 → 返回「原问题 + 短答」；否则 None。

    用户换了新问题（句子太长 / 原样重复）时不合并，顺手清掉过期的待澄清状态。
    """
    st = _clarify_state(user_id)
    if not st:
        return None
    if time.time() - float(st.get('ts') or 0) > CLARIFY_TTL:
        clear_clarify(user_id)
        return None
    q = (question or '').strip()
    short = q.strip('。.!！？?，,、 ')
    if not short:
        return None
    if len(short) > FOLLOWUP_MAX_LEN:
        clear_clarify(user_id)                 # 用户重新说了一个完整问题
        return None
    base = (st.get('question') or '').strip()
    if not base or q in base:
        clear_clarify(user_id)
        return None
    clear_clarify(user_id)
    return '%s %s' % (base, short)


# ==================== 指代补全 ====================
def rows_mentioned(rows: List[Dict[str, Any]], text: str) -> List[Dict[str, Any]]:
    """文本里点名了哪些项目（显示名 / key / 去 EK 的 key，去空格后包含匹配），返回命中行列表。"""
    compact = re.sub(r'[\s_\-]+', '', (text or '').lower())
    if not compact:
        return []
    hits: List[Dict[str, Any]] = []
    for r in rows:
        nm = re.sub(r'[\s_\-]+', '', (r.get('project') or '').lower())
        key = (r.get('key') or '').lower()
        bare = key[2:] if key.startswith('ek') else key
        if (nm and nm in compact) or (key and key in compact) or (len(bare) > 2 and bare in compact):
            hits.append(r)
    return hits


def _names_project(rows: List[Dict[str, Any]], text: str) -> bool:
    return bool(rows_mentioned(rows, text))


def context_project_name(question: str, recent: Optional[List[Dict[str, Any]]]) -> str:
    """指代型追问（「那未解决的呢」「它稳定性怎么样」）没点名项目时，从上一轮对话里找回项目名。"""
    try:
        q = (question or '').strip()
        if not q or not recent:
            return ''
        # v13.7.0：早报 / 会前简报 / 行动项这类「自带完整意图」的短问题不补项目名
        # （以前「今日早报」只有 4 个字，会被误当成上一轮的追问而拼上上一轮的项目）
        if any(w in q for w in ('早报', '简报', '晨报', '行动项', '承诺追踪', '未闭环事项',
                                '一页纸', '高管汇报', '计划变更', '计划diff', '计划 diff',
                                'CR审批', 'CR 审批', '审批意见', '审批助手',
                                '收件箱', '未读邮件', '邮件简报', '就绪度', '倒计时', '能按期',
                                '等待回复', '没回复', '未回复', '催一下', '催催', '催办',
                                '今日总控', '总控台', '风险雷达', '风险变化', '今日风险',
                                '回复最快', '回复最慢', '回复多快', '平均多久回', '沟通画像', '联系人画像',
                                '谁经常不回', '谁不回邮件', '回复统计', '按人统计',
                                '风险走势', '风险趋势', '周度复盘', '周复盘', '质量回顾', '本周风险', '这周风险',
                                '邮箱情报', '邮件情报', '邮件里', '邮件中提到', '邮件提到')):
            return ''
        from services.kb_sources import cr_projects
        rows = cr_projects() or []
        if not rows or _names_project(rows, q):
            return ''                     # 本轮已经点名项目，不用补
        if any(w in q for w in _FOLLOWUP_GLOBAL_WORDS):
            return ''
        short = q.rstrip('。.!！?？ ')
        if len(short) > 24:
            return ''
        # 只认「明显在接着上文说」的问法：以「那 / 它 / 还有…」开头、以「呢」结尾、带代词、或极短
        has_pronoun = any(w in short for w in _FOLLOWUP_PRONOUNS)
        if not (short.startswith(_FOLLOWUP_PREFIXES) or short.endswith('呢') or has_pronoun
                or len(short) <= 4):
            return ''
        for h in reversed(list(recent[-2:])):
            if not isinstance(h, dict):
                continue
            for field in ('question', 'answer'):
                hits = rows_mentioned(rows, str(h.get(field) or ''))
                if len(hits) == 1:
                    return hits[0].get('project') or hits[0].get('key') or ''
                if hits:
                    return ''             # 上一轮提到多个项目，指代不清，不乱补
        return ''
    except Exception as exc:
        logger.debug('指代项目补全失败: %s', exc)
        return ''


def resolve_followup(user_id: Any, question: str, recent: Optional[List[Dict[str, Any]]] = None) -> str:
    """把用户这一句和上文接起来：先看上一轮是不是反问（短答合并回原问题），再补指代的项目名。"""
    q = (question or '').strip()
    try:
        merged = merge_clarify(user_id, q)
        if merged:
            prev_q = ''
            if recent:
                prev_q = str((recent[-1] or {}).get('question') or '') if isinstance(recent[-1], dict) else ''
            logger.info('多轮上下文：短答合并 %r + %r → %r', prev_q, q, merged)
            return merged
    except Exception as exc:
        logger.debug('短答合并失败: %s', exc)
    proj = context_project_name(q, recent or [])
    if proj:
        logger.info('多轮上下文：指代补全 %r + 项目 %r', q, proj)
        return '%s %s' % (q, proj)
    return q


# ==================== 提示词对话块 / 缓存签名 ====================
def format_dialogue(history: Optional[List[Dict[str, Any]]], max_turns: int = 3) -> str:
    """把最近对话（时间正序）压成提示词里的上下文块；没有对话返回空串。"""
    rows = [h for h in (history or []) if isinstance(h, dict) and str(h.get('question') or '').strip()]
    if not rows:
        return ''
    lines = ['最近对话（时间正序，最新一轮在最后；只用于理解追问、指代与省略，数据以本轮工具返回为准）：']
    for h in rows[-max_turns:]:
        q = re.sub(r'\s+', ' ', str(h.get('question') or '')).strip()[:120]
        a = re.sub(r'\s+', ' ', str(h.get('answer') or '')).strip()[:240]
        lines.append('用户：' + q)
        if a:
            lines.append('助手：' + a)
    return '\n'.join(lines)


def history_sig(history: Optional[List[Dict[str, Any]]]) -> str:
    """缓存键里的上下文签名：最近一问不同，同一个问题（「那 XX 呢」）的答案也可能不同。"""
    rows = [h for h in (history or []) if isinstance(h, dict)]
    if not rows:
        return ''
    last = rows[-1]
    return (str(last.get('question') or '') + '|' + str(last.get('answer') or '')[:120])[:200]