# -*- coding: utf-8 -*-
"""知识库问答智能体（只读）：JSON 协议驱动的 ReAct 循环。

为什么不用供应商原生 function calling：`providers.py` 的 chat() 只支持
model / temperature / max_tokens，各家兼容层的 tools 字段支持不一致。
这里用最稳的「JSON 协议」：

  1. 系统提示里给工具清单（名字 + 参数）；每轮只让模型输出一个 JSON 对象：
       {"thought": "...", "action": "工具名", "input": {...}}
     或
       {"thought": "...", "action": "final", "answer": "..."}
  2. 我们解析 JSON、执行工具、把结果（截断后）追加到观察记录里喂回模型；
  3. 最多 MAX_STEPS 次工具调用，之后强制收口出 final。

工具都是只读的（不写库、不发通知）：
  - list_projects        项目清单（key / 显示名 / 未解决数 / 健康分）
  - query_cr_status      单项目 CR 快照（未解决、解决率、健康分、Top B/C）
  - query_plan_progress  计划进度 / 里程碑完成度
  - query_ebl            EBL / DOU（单次充电可用天数）
  - search_knowledge     知识库语义检索

对外入口：
  run_stream(question, user_id=1, doc_filter=None) -> 生成器
    yield {"type": "status", "stage": "read|generate", "text": "..."}
    yield {"type": "final",  "answer": str, "contexts": [...], "steps": [...]}
    yield {"type": "error",  "error": str}
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

MAX_STEPS = 5
_OBS_LIMIT = 1400          # 每条观察喂回模型的字符上限
_SEARCH_TOP_K = 6

# 工具输出本身就是完整答案的（不必再让模型转述一遍）：单工具直达用
_DIRECT_TOOLS = {'query_cr_status', 'query_plan_progress', 'query_ebl', 'query_stability',
                 'query_cr_trend'}

# ==================== 答案缓存 ====================
# key = (user_id, 问题, doc_filter, 数据版本戳)；数据版本由 CR 快照 + 计划清单算出，
# 快照或计划一更新 key 就变，不会拿旧数据答新问题。
_AGENT_CACHE: Dict[Tuple, Dict[str, Any]] = {}
_AGENT_CACHE_TTL = 1800
_AGENT_CACHE_MAX = 200


def clear_cache() -> None:
    _AGENT_CACHE.clear()


def _data_stamp(user_id: int = 1) -> str:
    bits: List[str] = []
    try:
        for r in _all_rows():
            bits.append('%s:%s:%s:%s' % (r.get('key'), r.get('total'),
                                         r.get('unresolved'), r.get('update_time')))
    except Exception as e:
        logger.debug('kb_agent 数据戳（快照）失败: %s', e)
    try:
        from services.plan_progress import _load_plans
        for p in (_load_plans(user_id) or []):
            bits.append('p:%s:%s' % (p.get('id'),
                                     p.get('updatedAt') or p.get('updated_at') or p.get('updateTime') or ''))
    except Exception as e:
        logger.debug('kb_agent 数据戳（计划）失败: %s', e)
    return hashlib.md5('|'.join(bits).encode('utf-8')).hexdigest()[:12]


def _cache_get(key):
    ent = _AGENT_CACHE.get(key)
    if not ent:
        return None
    if time.time() - ent.get('ts', 0) > _AGENT_CACHE_TTL:
        _AGENT_CACHE.pop(key, None)
        return None
    return ent


def _cache_put(key, answer: str, contexts: List[Dict[str, Any]]) -> None:
    if key is None:
        return
    if len(_AGENT_CACHE) >= _AGENT_CACHE_MAX:
        for k in sorted(_AGENT_CACHE, key=lambda k: _AGENT_CACHE[k].get('ts', 0))[:50]:
            _AGENT_CACHE.pop(k, None)
    _AGENT_CACHE[key] = {'answer': answer, 'contexts': contexts, 'ts': time.time()}


# ==================== 工具清单 ====================
TOOL_SPECS: List[Dict[str, Any]] = [
    {
        "name": "list_projects",
        "description": "列出系统里所有项目和它们的 key、当前 Bug 总数/未解决数/健康分。"
                       "不确定项目 key 时先调这个。",
        "input": {},
    },
    {
        "name": "query_cr_status",
        "description": "查询单个项目的 CR / Bug 快照：未解决数、总数、解决率、健康分、"
                       "未解决严重度分布、Top 未解决 Blocker / Critical。",
        "input": {"project_key": "项目 key，如 EKARCEAULT / EKSANTOS（必填）"},
    },
    {
        "name": "query_plan_progress",
        "description": "查询项目的计划进度与完成度（总体百分比 + 各计划块进度）。"
                       "适合「bringup 完成度」「里程碑进度」「某模块完成多少」。",
        "input": {"project_key": "项目 key，如 EKARCEAULT",
                  "scope": "可选，限定计划范围关键词，如 bring up / Device SW / Device HW / "
                           "Companion APP / MR0；不填返回该项目全部计划"},
    },
    {
        "name": "query_ebl",
        "description": "查询项目的 EBL / DOU（Days of Use，单次充电可用天数）最新值、"
                       "最近几个固件的趋势与数据新鲜度。",
        "input": {"project_key": "项目 key，如 EKSANTOS（必填）"},
    },
    {
        "name": "search_knowledge",
        "description": "在知识库文档里做语义检索，返回最相关的若干片段（标题、分类、摘录）。"
                       "适合规范、流程、会议纪要、方案、问题记录等文档类问题。",
        "input": {"query": "检索问题或关键词（必填）"},
    },
    {
        "name": "query_stability",
        "description": "查询单个项目的稳定性专项问题（死机 / 卡死 / 重启 / 冻屏 / 黑屏 / 崩溃 / 闪退类 CR）："
                       "历史命中数、按类型分布、未解决数、未解决清单（CR 号、标题、模块、状态、严重度）。",
        "input": {"project_key": "项目 key，如 EKSANTOS（必填）"},
    },
    {
        "name": "query_cr_trend",
        "description": "查询单个项目近 N 天的 CR（Bug 单）每日新增与解决数据：汇总、每日明细表、峰值与最近 7 天观察。"
                       "适合「近 20 天 CR 新增和解决」「最近一周解决趋势」这类问题。",
        "input": {"project_key": "项目 key，如 EKSANTOS（必填）",
                  "days": "天数，默认 14；「近 20 天」填 20"},
    },
]

_TOOL_NAMES = {t["name"] for t in TOOL_SPECS}

_SYSTEM_TMPL = """你是「项目状态助手 · 智能知识库」的问答智能体，通过调用工具获取事实后回答。

【工具】
1. list_projects 参数 {} —— 列出所有项目及 key、Bug 总数/未解决数/健康分；不知道项目 key 时先调它。
2. query_cr_status 参数 {"project_key":"EK..."} —— 单个项目的 CR/Bug 快照：未解决数、解决率、健康分、Top B/C。
3. query_plan_progress 参数 {"project_key":"EK...","scope":"可选"} —— 计划进度 / 完成度百分比（bringup、里程碑、某模块）；scope 可填 bring up / Device SW / Device HW / Companion APP / MR0。
4. query_ebl 参数 {"project_key":"EK..."} —— EBL / DOU（单次充电可用天数）最新值、固件趋势。
5. search_knowledge 参数 {"query":"..."} —— 知识库语义检索（规范、流程、方案、会议纪要等文档）。
6. query_stability 参数 {"project_key":"EK..."} —— 项目的稳定性专项（死机 / 卡死 / 重启 / 冻屏 / 崩溃 / 闪退类 CR）：命中数、类型分布、未解决数与清单。
7. query_cr_trend 参数 {"project_key":"EK...","days":20} —— 项目近 N 天 CR 每日新增与解决数据：汇总、每日明细、峰值与近 7 天观察。

【必须遵守】
- 问「稳定性 / 死机 / 重启 / 冻屏 / 崩溃 / 闪退」→ 必须调 query_stability，并在回答里列出未解决条目（保留 CR 号、标题要点、模块、严重度），不要只给个数。
- 问「近 N 天 / 最近 N 周 CR 新增、解决、趋势」→ 必须调 query_cr_trend（days 按问题里的天数填），并把返回的汇总表、每日明细表、观察完整给出。
- 问「进度 / 完成度 / 百分比 / bringup / 里程碑」→ 必须调 query_plan_progress；只调 list_projects 不够。
- 问「Bug / CR / 未解决 / 解决率 / 健康分 / 风险 / 状态」→ 必须调 query_cr_status。
- 问「EBL / DOU / 续航 / 可用天数」→ 必须调 query_ebl。
- 文档内容类问题 → 必须调 search_knowledge。
- 所有数字必须来自工具返回，禁止凭记忆猜测；工具说没有数据就如实说没有数据。
- 不知道项目 key 就先 list_projects 再调对应工具；最多 %MAX% 次工具调用。

【回答格式（必须）】
- 第一句给结论，带上关键数字。
- 再给结构化数据：能用 Markdown 表格就用表格（汇总一行一指标；多条目用明细表）。
- 多条目问题逐条列出（保留 CR 号 / 模块 / 严重度 / 状态等字段），禁止用「包括 xxx 等」「主要是…」一笔带过。
- 结尾给 1–3 条短观察（峰值、趋势、风险项），没有就不写。
- 不要空话和套话，不要提工具、JSON 等内部过程。

【输出格式】只输出一个 JSON 对象，不要代码块、不要任何解释文字：
调工具：{"thought":"简短思考","action":"工具名","input":{...}}
回答：{"thought":"简短思考","action":"final","answer":"给用户的回答"}
回答简洁，先结论后关键数据，不要提及工具、JSON 等内部过程。"""


def _system_prompt() -> str:
    return _SYSTEM_TMPL.replace('%MAX%', str(MAX_STEPS))


def _intent_hint(question: str) -> Dict[str, Any]:
    """用已有的确定性规则给弱模型一条「该调哪个工具 / 项目 key 可能是谁」的提示。

    只是提示：模型仍可自己选工具，最终以工具返回为准。
    """
    q = question or ''
    tools: List[str] = []
    try:
        from services.cr_trend import is_trend_question
        if is_trend_question(q):
            tools.append('query_cr_trend')
    except Exception as e:
        logger.debug('kb_agent 趋势预判失败: %s', e)
    if not tools:
        try:
            from services.stability import is_stability_question
            if is_stability_question(q):
                tools.append('query_stability')
        except Exception as e:
            logger.debug('kb_agent 稳定性预判失败: %s', e)
    if not tools:
        try:
            from services.plan_progress import is_progress_question
            if is_progress_question(q):
                tools.append('query_plan_progress')
        except Exception as e:
            logger.debug('kb_agent 进度预判失败: %s', e)
    try:
        from services.ebl_answer import is_ebl_question
        if is_ebl_question(q):
            tools.append('query_ebl')
    except Exception as e:
        logger.debug('kb_agent EBL 预判失败: %s', e)
    if not tools:
        try:
            from routes.knowledge_base import _wants_project_cr
            if _wants_project_cr(q):
                tools.append('query_cr_status')
        except Exception as e:
            logger.debug('kb_agent CR 预判失败: %s', e)

    key = ''
    try:
        rows = _all_rows()
        ql = ' ' + _norm_text(q) + ' '
        ql_c = ql.replace(' ', '')
        for r in rows:
            nm = _norm_text(r.get('project'))
            kk = str(r.get('key') or '')
            if nm and ((' %s ' % nm) in ql or nm.replace(' ', '') in ql_c):
                key = kk
                break
            if kk and kk.lower() in ql.replace(' ', ''):
                key = kk
                break
            if kk.upper().startswith('EK') and len(kk) > 2 and \
                    (' %s ' % kk[2:].lower()) in ql:
                key = kk
                break
        if not key and tools == ['query_ebl']:
            from services.ebl_answer import _match_project
            key = _match_project(q) or ''
    except Exception as e:
        logger.debug('kb_agent 项目 key 预判失败: %s', e)
    return {'tools': tools, 'key': key}


# ==================== 项目 key 归一 ====================
def _norm_text(s: str) -> str:
    return re.sub(r'[\s_\-]+', ' ', (s or '').strip().lower())


def _all_rows() -> List[Dict[str, Any]]:
    try:
        from services.kb_sources import cr_projects
        return cr_projects() or []
    except Exception as e:
        logger.debug('kb_agent 取项目清单失败: %s', e)
        return []


def _resolve_key(raw: Any, rows: Optional[List[Dict[str, Any]]] = None) -> str:
    """把项目 key / 显示名 / 去 EK 前缀的写法归一到快照里的 key。"""
    k = str(raw or '').strip()
    if not k:
        return ''
    rows = rows if rows is not None else _all_rows()
    ku = k.upper().replace('-', '_').replace(' ', '_')
    kn = _norm_text(k)
    for r in rows:
        if ku == str(r.get('key') or '').upper():
            return r['key']
        if kn and kn == _norm_text(r.get('project')):
            return r['key']
    for r in rows:
        kk = str(r.get('key') or '').upper()
        if kk.startswith('EK') and ku in (kk[2:], 'EK' + ku):
            return r['key']
    # 常见别名
    alias = {'ARCEAU': 'EKARCEAULT', 'ARCEAU LITE': 'EKARCEAULT',
             'ARCEAU_LITE': 'EKARCEAULT'}
    if ku in alias:
        return alias[ku]
    if kn in alias:
        return alias[kn]
    return ku


# ==================== 工具实现 ====================
# 每个 handler: (args, user_id) -> (observation, contexts, status_text)
def _tool_list_projects(args, user_id):
    rows = _all_rows()
    items = [{'key': r.get('key') or '', 'name': r.get('project') or '',
              'total': r.get('total'), 'unresolved': r.get('unresolved'),
              'health_score': r.get('health_score')} for r in rows]
    # 计划里存在、但 CR 快照还没有的项目也补上，避免模型找不到 key
    seen = {i['key'] for i in items if i['key']}
    try:
        from services.plan_progress import _load_plans
        for p in _load_plans(user_id) or []:
            key = str((p.get('meta') or {}).get('projectKey') or '').upper()
            if key and key not in seen:
                seen.add(key)
                items.append({'key': key, 'name': p.get('projectName') or key,
                              'total': None, 'unresolved': None, 'health_score': None})
    except Exception as e:
        logger.debug('kb_agent 读取计划项目清单失败: %s', e)
    return {'projects': items}, [], '查看项目清单…'


def _tool_query_cr_status(args, user_id):
    rows = _all_rows()
    key = _resolve_key(args.get('project_key') or args.get('project') or '', rows)
    row = next((r for r in rows if str(r.get('key') or '').upper() == key), None)
    if row is None:
        avail = ', '.join([str(r.get('key') or '') for r in rows if r.get('key')])
        return {'error': '未找到项目 %s；可用 key：%s' % (key or '（空）', avail)}, [], '查询 CR 快照…'
    try:
        from routes.knowledge_base import _project_cr_answer
        text, _ctx = _project_cr_answer(row)
    except Exception as e:
        logger.debug('kb_agent CR 快照格式化失败: %s', e)
        text = ('%s（%s）：总 Bug %s，未解决 %s，解决率 %s%%，健康分 %s，数据时间 %s。' % (
            row.get('project'), row.get('key'), row.get('total'), row.get('unresolved'),
            row.get('rate'), row.get('health_score'), row.get('update_time')))
    return text, [], '查询 %s 的 CR 快照…' % (row.get('project') or key)


def _tool_query_plan_progress(args, user_id):
    key = _resolve_key(args.get('project_key') or args.get('project') or '')
    scope = str(args.get('scope') or '').strip() or None
    try:
        from services.plan_progress import answer_for
        ans = answer_for(project_key=key or None, scope=scope, user_id=user_id)
    except Exception as e:
        logger.debug('kb_agent 计划进度计算失败: %s', e)
        ans = None
    label = key or '全部项目'
    if not ans:
        return {'error': '没有找到 %s%s 的计划数据（可能尚未创建计划或 key 不存在）。'
                         % (label, (' / ' + scope) if scope else '')}, [], '计算 %s 的计划进度…' % label
    return ans, [], '计算 %s 的计划进度…' % label


def _tool_query_ebl(args, user_id):
    key = _resolve_key(args.get('project_key') or args.get('project') or '',
                       rows=_all_rows())
    if not key:
        return {'error': '缺少 project_key'}, [], '读取 EBL / DOU 数据…'
    try:
        from services.ebl_answer import answer_for_project
        ans = answer_for_project(key)
    except Exception as e:
        logger.debug('kb_agent EBL 取数失败: %s', e)
        ans = None
    if not ans:
        return {'error': '没有读取到 %s 的 EBL / DOU 数据。' % key}, [], '读取 %s 的 EBL / DOU 数据…' % key
    return ans, [], '读取 %s 的 EBL / DOU 数据…' % key


def _tool_query_stability(args, user_id):
    key = _resolve_key(args.get('project_key') or args.get('project') or '')
    if not key:
        return {'error': '缺少 project_key'}, [], '查询稳定性问题…'
    try:
        from services.stability import answer_for_project
        ans = answer_for_project(key)
    except Exception as e:
        logger.debug('kb_agent 稳定性取数失败: %s', e)
        ans = None
    if not ans:
        return {'error': '没有读取到 %s 的稳定性数据（可能快照不存在）。' % key}, [], '查询 %s 的稳定性问题…' % key
    return ans, [], '查询 %s 的稳定性问题…' % key


def _tool_query_cr_trend(args, user_id):
    key = _resolve_key(args.get('project_key') or args.get('project') or '')
    if not key:
        return {'error': '缺少 project_key'}, [], '查询 CR 新增 / 解决趋势…'
    try:
        days = int(args.get('days') or args.get('day') or 14)
    except (TypeError, ValueError):
        days = 14
    try:
        from services.cr_trend import answer_for
        ans = answer_for(key, days)
    except Exception as e:
        logger.debug('kb_agent CR 趋势取数失败: %s', e)
        ans = None
    if not ans:
        return ({'error': '没有读取到 %s 的 CR 每日趋势数据（可能快照不存在）。' % key},
                [], '查询 %s 的 CR 趋势…' % key)
    return ans, [], '查询 %s 近 %d 天 CR 新增 / 解决…' % (key, days)


def _tool_search_knowledge(args, user_id, doc_filter=None):
    q = str(args.get('query') or args.get('question') or '').strip()
    if not q:
        return {'error': '缺少 query'}, [], '检索知识库…'
    try:
        from services.ai.knowledge_base import get_knowledge_base, _filter_contexts_by_project
        kb = get_knowledge_base(user_id)
        ctxs = kb.query(q, top_k=_SEARCH_TOP_K, doc_filter=doc_filter or None) or []
        # 点名了项目就只留该项目（或通用）文档，别把 Andes / Juste 的旧报告塞给 Santos 的问题
        if ctxs and not doc_filter:
            ctxs = _filter_contexts_by_project(ctxs, q)
    except Exception as e:
        logger.debug('kb_agent 知识库检索失败: %s', e)
        ctxs = []
    if not ctxs:
        return {'results': [], 'note': '知识库中没有命中相关片段'}, [], '检索知识库：%s…' % q[:20]
    obs = []
    contexts = []
    seen_titles = set()
    for c in ctxs:
        meta = c.get('metadata') or {}
        title = str(meta.get('title') or c.get('title') or '').strip()
        cat = str(meta.get('category') or '其他')
        content = str(c.get('content') or '')
        if not content.strip():
            continue
        if title and title not in seen_titles:
            seen_titles.add(title)
            contexts.append({'title': title, 'category': cat,
                             'content': content[:600],
                             'doc_id': str(meta.get('doc_id') or '')})
        obs.append({'title': title or '未命名', 'category': cat,
                    'snippet': content[:420].replace('\n', ' ')})
    return {'results': obs}, contexts, '检索知识库：%s…' % q[:20]


# ==================== JSON 解析 ====================
def _parse_action(raw: str) -> Optional[Dict[str, Any]]:
    """从模型输出里抠出第一个合法 JSON 对象（容忍 ```json 代码块 / 前后废话）。"""
    t = (raw or '').strip()
    if not t:
        return None
    if t.startswith('```'):
        t = re.sub(r'^```(?:json)?\s*', '', t)
        t = re.sub(r'\s*```$', '', t).strip()
    try:
        obj = json.loads(t)
        if isinstance(obj, dict):
            return obj
    except ValueError:
        pass                                  # 不是纯 JSON，下面逐个 { 抠
    dec = json.JSONDecoder()
    for i, ch in enumerate(t):
        if ch != '{':
            continue
        try:
            obj, _end = dec.raw_decode(t[i:])
            if isinstance(obj, dict) and ('action' in obj or 'answer' in obj):
                return obj
        except ValueError:
            continue                          # 这个 { 起头不是合法 JSON，试下一个
    return None


def _clip(text: Any) -> str:
    if isinstance(text, (dict, list)):
        try:
            s = json.dumps(text, ensure_ascii=False)
        except Exception:
            s = str(text)
    else:
        s = str(text if text is not None else '')
    s = s.strip()
    if len(s) > _OBS_LIMIT:
        s = s[:_OBS_LIMIT] + '…（已截断）'
    return s


def _build_prompt(question: str, history: List[str], extra: str = '', hint: str = '',
                  dialogue: str = '') -> str:
    parts = ['用户问题：%s\n' % question]
    if dialogue:
        parts.append(dialogue + '\n')
    if hint:
        parts.append(hint + '\n')
    if history:
        parts.append('已执行的工具调用与结果：\n' + '\n'.join(history))
        parts.append('\n请判断信息是否足够：足够就输出 final 直接回答；不够再调一个工具。只输出 JSON。')
    else:
        parts.append('请判断是否需要调用工具获取数据，或直接 final 回答。只输出 JSON。')
    if extra:
        parts.append(extra)
    return '\n'.join(parts)


def _execute(action: str, args: Dict[str, Any], user_id: int, doc_filter=None):
    if action == 'list_projects':
        return _tool_list_projects(args, user_id)
    if action == 'query_cr_status':
        return _tool_query_cr_status(args, user_id)
    if action == 'query_plan_progress':
        return _tool_query_plan_progress(args, user_id)
    if action == 'query_ebl':
        return _tool_query_ebl(args, user_id)
    if action == 'query_stability':
        return _tool_query_stability(args, user_id)
    if action == 'query_cr_trend':
        return _tool_query_cr_trend(args, user_id)
    if action == 'search_knowledge':
        return _tool_search_knowledge(args, user_id, doc_filter=doc_filter)
    return ({'error': '未知工具 %s，可用工具：%s' % (action, ', '.join(sorted(_TOOL_NAMES)))},
            [], '调用工具…')


# ==================== 回答质量兜底 ====================
# 小模型（如 glm-4-flash）在 JSON 协议下偶尔会吐出 {"action":"final","answer":"足够"}
# 这类把「思考词」当答案的垃圾输出。判为坏回答时不直接给用户，改用普通散文再汇总一次。
_BAD_ANSWERS = {'足够', '可以回答', '可以了', '回答', '答案', '结论', '好', '好的', 'ok', 'okay',
                'final', 'done', '是', '否', '无', '暂无', '没有', '是的', '否的', '...'}

_COMPOSE_SYSTEM = ('你是「项目状态助手 · 智能知识库」的问答助手。只依据用户消息里给出的工具结果回答：'
                   '第一句给结论并带上关键数字；能用表格就用 Markdown 表格（汇总一行一指标，多条目逐条列出，'
                   '保留 CR 号 / 模块 / 严重度 / 状态等字段），不要用「包括…等」一笔带过；'
                   '结尾最多 3 条短观察；数字必须与工具结果一致，不得编造；'
                   '工具结果里没有的就如实说没有。用中文回答，不要空话套话，不要提"工具""JSON"等内部字眼。')


def _looks_bad_answer(ans: str) -> bool:
    """LLM 给的 final 文本是否明显不可用（空 / 太短 / 思考词 / JSON 残片）。"""
    t = (ans or '').strip()
    if not t:
        return True
    if t.strip('。.!！ ') in _BAD_ANSWERS or t.lower() in _BAD_ANSWERS:
        return True
    if t.startswith('{') or '"action"' in t or '"thought"' in t:
        return True
    if len(t) < 12:
        return True
    return False


def _compose_answer(question: str, history: List[str], get_llm_response) -> str:
    """拿工具观察结果做一次普通散文汇总，返回整理好的回答；失败返回空串。"""
    from services.ai.knowledge_base import _is_llm_error_text
    prompt = ('用户问题：%s\n\n以下是系统查到的真实数据：\n%s\n\n'
              '请直接写出给用户的回答（只输出回答正文，不要 JSON，不要再调用工具）。'
              % (question, '\n'.join(history)))
    try:
        ans = get_llm_response(prompt, system=_COMPOSE_SYSTEM, temperature=0.2, max_tokens=1500)
    except Exception as e:
        logger.debug('kb_agent 收口回答失败: %s', e)
        return ''
    if not ans or _is_llm_error_text(ans):
        return ''
    return ans.strip()


# ==================== 主循环 ====================
def run_stream(question: str, user_id: int = 1, doc_filter: Optional[List[str]] = None,
               max_steps: int = MAX_STEPS):
    """执行一次智能体问答，yield status / final / error 事件。"""
    from services.ai.knowledge_base import get_llm_response, _is_llm_error_text

    question = (question or '').strip()
    if not question:
        yield {'type': 'error', 'error': '问题不能为空'}
        return

    # 缓存：同问题 + 同数据版本 → 直接回上次的答案
    cache_key = None
    try:
        cache_key = (int(user_id or 1), question, tuple(doc_filter or ()), _data_stamp(user_id))
        ent = _cache_get(cache_key)
    except Exception as e:
        logger.debug('kb_agent 缓存查询失败: %s', e)
        ent = None
    if ent:
        yield {'type': 'status', 'stage': 'generate', 'text': '命中缓存，直接回答…'}
        yield {'type': 'final', 'answer': ent['answer'], 'contexts': ent.get('contexts') or [],
               'steps': [], 'cached': True}
        return

    system = _system_prompt()
    hint = _intent_hint(question)
    hint_bits = []
    if hint.get('tools'):
        hint_bits.append('建议调用 ' + ' / '.join(hint['tools']))
    if hint.get('key'):
        hint_bits.append('项目 key 可能是 ' + hint['key'])
    hint_line = ('（系统预判，仅供参考，以工具返回为准：%s）' % '；'.join(hint_bits)) if hint_bits else ''

    history: List[str] = []
    contexts: List[Dict[str, Any]] = []
    seen_ctx = set()
    steps: List[Dict[str, Any]] = []
    called: Dict[str, str] = {}       # 相同 (工具, 参数) 只真执行一次
    llm_calls = 0

    def _call(prompt: str) -> str:
        nonlocal llm_calls
        llm_calls += 1
        return get_llm_response(prompt, system=system, temperature=0.1, max_tokens=1200)

    answer = ''
    nudge = ''            # 模型一步没查就想直接答 → 提醒它先调工具（只提醒一次）
    nudged = False
    for step in range(max_steps):
        prompt = _build_prompt(question, history, extra=nudge,
                               hint='' if history else hint_line)
        nudge = ''
        raw = _call(prompt)
        if _is_llm_error_text(raw):
            yield {'type': 'error', 'error': raw.strip()}
            return
        obj = _parse_action(raw)
        if obj is None:
            # 给一次纠正机会
            raw2 = _call(prompt + '\n\n注意：你上次的输出不是合法 JSON 对象，'
                                  '这次只输出一个 JSON，例如 {"thought":"...","action":"final","answer":"..."}')
            if _is_llm_error_text(raw2):
                yield {'type': 'error', 'error': raw2.strip()}
                return
            obj = _parse_action(raw2)
        if obj is None:
            # 解析失败两次：如果已有工具结果，把这些结果直接整理给用户
            if history:
                answer = '我查到了以下数据，但整理回答时出错了，原始结果如下：\n\n' + '\n\n'.join(history)
                yield {'type': 'final', 'answer': answer, 'contexts': contexts, 'steps': steps}
            else:
                yield {'type': 'error', 'error': '智能体没有按格式返回结果，请重试或关闭「智能体」开关。'}
            return

        action = str(obj.get('action') or obj.get('tool') or '').strip()
        thought = str(obj.get('thought') or '').strip()

        if action in ('', 'final', 'answer', 'done', 'respond'):
            ans = str(obj.get('answer') or obj.get('final') or '').strip()
            # 一次工具都没调就想答：项目数据类问题模型很容易凭记忆瞎编，先逼它查一次
            if not history and not nudged:
                nudged = True
                nudge = ('\n\n注意：你还没有调用任何工具。如果问题涉及具体项目、Bug / CR、进度 / 完成度、'
                         'EBL / DOU 或知识库文档，不要凭记忆回答，请先调用合适的工具；'
                         '如果只是纯闲聊或通用概念，再输出 final。')
                continue
            answer = ans
            # 已有工具结果、但模型给的 final 是「足够」这类垃圾：别直接给用户，走下面的散文重汇总
            if history and _looks_bad_answer(answer):
                logger.info('kb_agent final 文本异常，改为重新汇总: %r', answer[:40])
                answer = ''
            break

        if action not in _TOOL_NAMES:
            history.append('[%d] %s → 未知工具，已忽略。' % (step + 1, action))
            steps.append({'action': action, 'unknown': True})
            continue

        args = obj.get('input') if isinstance(obj.get('input'), dict) else {}
        if not args and isinstance(obj.get('arguments'), dict):
            args = obj['arguments']
        sig = action + '|' + json.dumps(args, ensure_ascii=False, sort_keys=True)
        if sig in called:
            history.append('[%d] %s(%s) → 重复调用，结果同前。' % (
                step + 1, action, json.dumps(args, ensure_ascii=False)))
            steps.append({'action': action, 'dup': True})
            continue

        obs, ctxs, status_text = _execute(action, args, user_id, doc_filter=doc_filter)
        if status_text:
            yield {'type': 'status', 'stage': 'read', 'text': status_text}
        called[sig] = _clip(obs)
        history.append('[%d] %s(%s) → %s' % (
            step + 1, action, json.dumps(args, ensure_ascii=False), _clip(obs)))
        steps.append({'action': action, 'args': args, 'thought': thought})
        for c in ctxs or []:
            t = c.get('title') or ''
            if t and t in seen_ctx:
                continue
            if t:
                seen_ctx.add(t)
            contexts.append(c)

        # 单工具直达：问题预判只需要这一个工具，且工具输出已是完整 Markdown 答案
        # → 直接把工具结果当回答，省掉最后一轮 LLM 汇总（又快，又不会被小模型概括坏）
        if (isinstance(obs, str) and len(obs.strip()) >= 30 and action in _DIRECT_TOOLS
                and hint.get('tools') == [action]):
            answer = obs.strip()
            _cache_put(cache_key, answer, contexts)
            yield {'type': 'final', 'answer': answer, 'contexts': contexts,
                   'steps': steps, 'direct': True}
            return

    if not answer and history:
        # 工具次数用完 / final 文本异常：用普通散文根据观察结果重新汇总
        yield {'type': 'status', 'stage': 'generate', 'text': '正在汇总回答…'}
        answer = _compose_answer(question, history, get_llm_response)
        if answer and _looks_bad_answer(answer):
            logger.info('kb_agent 汇总文本仍异常: %r', answer[:40])
            answer = ''

    if not answer:
        if history:
            answer = '我查到了以下数据，但没能整理成回答：\n\n' + '\n\n'.join(history)
        else:
            yield {'type': 'error', 'error': '智能体没有给出回答，请重试。'}
            return

    answer = answer.strip()
    _cache_put(cache_key, answer, contexts)
    # 统一以 token 形式在终态里给出（路由负责发 token + done）
    yield {'type': 'final', 'answer': answer, 'contexts': contexts, 'steps': steps}