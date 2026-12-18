# -*- coding: utf-8 -*-
"""统一智能体：一个入口同时具备「查数据 / 查知识库 / 直接办事」能力。

在 kb_agent（只读问答 ReAct）的基础上，把 services/agent_tools.py 里注册的行动工具
（发邮件 send_email、生成计划 create_plan、写牛马笔记 create_note、发飞书通知
send_feishu_notification、创建 CR create_cr 等）接进同一个 JSON 协议循环：

  - 查数据 / 文档类问题：与 kb_agent 一致（只读工具 + 单工具直达 + 答案缓存）；
  - 任务类请求：模型先调查询工具拿事实，再调行动工具把事做完，最后用 final 汇报结果；
  - 需要确认的写操作（send_email / create_cr / send_feishu_notification）：
    yield {'type': 'confirm', ...} 后等待 /knowledge-base/api/agent/confirm 回传，
    同意才真正执行；取消则把「用户已取消」喂回模型，由模型如实告知。

事件协议（run_stream 生成器）：
  {'type': 'status',  'stage': 'read|generate', 'text': str}
  {'type': 'tool',    'name': str, 'label': str, 'status': 'running|done|failed|cancelled'}
  {'type': 'confirm', 'confirm_id': str, 'tool': str, 'label': str, 'details': str}
  {'type': 'ping'}                                          确认等待期间的心跳
  {'type': 'final',   'answer': str, 'contexts': [...], 'steps': [...], 'cached'?: True}
  {'type': 'error',   'error': str}
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

from services import kb_agent
from services import agent_tools  # noqa: F401  触发内置工具注册
from services.agent_engine import ExecutionContext, tool_registry

logger = logging.getLogger(__name__)

MAX_STEPS = 6
_ACTION_OBS_LIMIT = 3000

# 接入统一智能体的行动工具（来自 agent_tools.py 注册表）。
# 与 kb_agent 的只读工具重名/重复的（list_projects / knowledge_search）、依赖图片附件的
# analyze_image、以及价值偏低的（get_system_status / search_notes / query_module_status /
# query_project_status）不重复暴露，避免模型挑错工具。
_EXPOSED_AGENT_TOOLS = (
    'query_unresolved_bc',
    'search_by_label',
    'assess_project_risk',
    'generate_report',
    'generate_weekly_report',
    'create_plan',
    'list_plans',
    'create_note',
    'send_email',
    'search_email_contacts',
    'send_feishu_notification',
    'create_cr',
)

TOOL_LABELS = {
    # kb_agent 只读工具
    'list_projects': '查看项目清单',
    'query_cr_status': '查询项目 CR 快照',
    'query_plan_progress': '计算计划进度',
    'query_ebl': '读取 EBL / DOU 数据',
    'query_stability': '查询稳定性问题',
    'query_cr_trend': '查询 CR 新增 / 解决趋势',
    'search_knowledge': '检索知识库',
    # 行动工具
    'query_unresolved_bc': '查询未解决 Blocker / Critical',
    'search_by_label': '按标签检索问题',
    'assess_project_risk': '评估项目风险',
    'generate_report': '生成项目状态报告',
    'generate_weekly_report': '生成项目周报',
    'create_plan': '生成并保存计划',
    'list_plans': '查看计划库',
    'create_note': '写入牛马笔记',
    'send_email': '发送邮件',
    'search_email_contacts': '查邮件通讯录',
    'send_feishu_notification': '发送飞书通知',
    'create_cr': '创建 CR 工单',
}

# 会写入 / 对外发送的工具（不参与"最近一次查询结果"的正文兜底）
_WRITE_TOOLS = {'create_plan', 'create_note', 'send_email', 'send_feishu_notification', 'create_cr'}
# 辅助查询工具：只查通讯录等，不应覆盖「最近一次项目数据结果」（否则邮件正文会变成通讯录）
_AUX_TOOLS = {'search_email_contacts'}

_KB_TOOL_NAMES = {t['name'] for t in kb_agent.TOOL_SPECS} | set()

# ==================== 答案缓存（只缓存纯问答，不缓存执行结果） ====================
_CACHE: Dict[tuple, Dict[str, Any]] = {}
_CACHE_TTL = 1800
_CACHE_MAX = 150


def clear_cache() -> None:
    _CACHE.clear()


def _cache_get(key):
    ent = _CACHE.get(key)
    if not ent:
        return None
    if time.time() - ent.get('ts', 0) > _CACHE_TTL:
        _CACHE.pop(key, None)
        return None
    return ent


def _cache_put(key, answer: str, contexts: List[Dict[str, Any]]) -> None:
    if key is None:
        return
    if len(_CACHE) >= _CACHE_MAX:
        for k in sorted(_CACHE, key=lambda k: _CACHE[k].get('ts', 0))[:40]:
            _CACHE.pop(k, None)
    _CACHE[key] = {'answer': answer, 'contexts': contexts, 'ts': time.time()}


# ==================== 行动意图识别 ====================
# 只用于两件事：① 路由层遇到任务类请求时跳过「确定性直达」（否则一句
# 「把 Santos 的 Blocker 发我邮箱」会被当成查询秒回数据，根本不会发邮件）；
# ② 统一循环里跳过答案缓存 / 单工具直达，并要求模型真的调用行动工具。
_ACTION_TOOLS_BY_KIND = {
    'email': 'send_email',
    'feishu': 'send_feishu_notification',
    'plan': 'create_plan',
    'note': 'create_note',
    'cr': 'create_cr',
}
_ACTION_KIND_LABELS = {
    'email': '发邮件',
    'feishu': '发飞书通知',
    'plan': '生成计划',
    'note': '写牛马笔记',
    'cr': '创建 CR 工单',
}


def detect_action_intent(question: str) -> List[str]:
    """判断用户这句话是不是要「办事」，返回命中的任务类型列表（空列表=普通问答）。"""
    q = re.sub(r'\s+', ' ', str(question or '').strip())
    if not q:
        return []
    ql = q.lower()
    kinds: List[str] = []

    # 1) 发邮件：说「发 / 发送 / 寄 / 抄送 … 邮件」或「邮件发给 / 发到 …」或「发我邮箱」
    if (re.search(r'(发|发送|寄|抄送|转).{0,8}(邮件|mail|email)', ql)
            or re.search(r'(邮件|mail|email).{0,8}(发给|发到|发送|寄给|抄送)', ql)
            or ('邮箱' in ql and re.search(r'(发|寄|送|抄|转).{0,4}(给|到|我|咱)', ql))):
        kinds.append('email')

    # 2) 飞书通知
    if '飞书' in ql and any(v in ql for v in ('发', '通知', '推送', '提醒', '告警', '同步')):
        kinds.append('feishu')

    # 3) 生成 / 创建计划（排除「计划进度 / 计划完成度 / 有哪些计划」这类查询）
    if (re.search(r'(生成|创建|新建|做|建|写|保存|整理|录入|落库|写成|做成).{0,8}(计划|排期)', ql)
            or re.search(r'(计划|排期).{0,6}(生成|创建|新建|保存|写入|做成|落库|放进计划库)', ql)):
        kinds.append('plan')

    # 4) 牛马笔记：提到笔记且带写/记/放的动作
    if '笔记' in ql and any(v in ql for v in ('记', '写', '创建', '保存', '存', '放', '生成', '同步', '整理')):
        kinds.append('note')

    # 5) 创建 CR 工单（「把 CR 发我邮箱」不算：必须有创建/提交类动词贴近 CR）
    if (re.search(r'(创建|新建|提|提交|建|录入|开).{0,4}(cr|工单|bug\s*单|缺陷单)', ql)
            or re.search(r'(cr|工单).{0,4}(创建|新建|提交|录入)', ql)):
        kinds.append('cr')
    return kinds


def has_action_intent(question: str) -> bool:
    return bool(detect_action_intent(question))


# ==================== 工具说明（给模型的提示词） ====================
def _kb_tool_lines() -> List[str]:
    out = []
    for t in kb_agent.TOOL_SPECS:
        inp = json.dumps(t.get('input') or {}, ensure_ascii=False)
        out.append('%s 参数 %s —— %s' % (t['name'], inp, t['description']))
    return out


def _agent_tool_lines() -> List[str]:
    out = []
    for name in _EXPOSED_AGENT_TOOLS:
        tool = tool_registry.get(name)
        if not tool:
            continue
        props = (tool.parameters or {}).get('properties') or {}
        brief: Dict[str, Any] = {}
        for k, v in props.items():
            if isinstance(v, dict):
                brief[k] = v.get('description') or v.get('type') or 'any'
            else:
                brief[k] = 'any'
        flag = '【需要用户确认】' if tool.requires_confirmation else ''
        out.append('%s 参数 %s —— %s%s' % (name, json.dumps(brief, ensure_ascii=False), tool.description, flag))
    return out


_SYSTEM_TMPL = """你是「项目智能体」——项目团队的统一入口助手：既能回答项目数据 / 知识库问题，也能直接执行任务（发邮件、生成计划、写牛马笔记、发飞书通知、创建 CR 工单）。

【查询类工具（只读）】
%(kb_tools)s

【任务类工具（会写入 / 对外发送）】
%(agent_tools)s

【必须遵守】
一、回答数据类问题
- 问「稳定性 / 死机 / 重启 / 冻屏 / 崩溃 / 闪退」→ 必须调 query_stability，并在回答里列出未解决条目（保留 CR 号、标题要点、模块、严重度），不要只给个数。
- 问「近 N 天 / 最近 N 周 CR 新增、解决、趋势」→ 必须调 query_cr_trend（days 按问题里的天数填），把返回的汇总表、每日明细表、观察完整给出。
- 问「进度 / 完成度 / 百分比 / bringup / 里程碑」→ 必须调 query_plan_progress；只调 list_projects 不够。
- 问「Bug / CR / 未解决 / 解决率 / 健康分 / 风险 / 状态」→ 必须调 query_cr_status。
- 问「EBL / DOU / 续航 / 可用天数」→ 必须调 query_ebl。
- 问「带 XX 标签 / XX_blocker」→ 必须调 search_by_label（不能用严重度统计代替标签统计）。
- 文档 / 规范 / 流程 / 方案 / 会议纪要类 → 必须调 search_knowledge。
- 所有数字必须来自工具返回，禁止凭记忆猜测；工具说没有数据就如实说没有数据。
- 不知道项目 key 就先 list_projects 再调对应工具。

二、执行任务（用户要你办事：发邮件、生成计划、记到笔记、发飞书、建 CR 等）
- 必须真的调用对应任务工具把事情做完，再输出 final 汇报结果；不能只回答「我可以帮你发」而不调用工具。
- send_email：先用查询工具拿到要发的内容（query_cr_status / query_cr_trend / query_stability / generate_report / search_knowledge 等），再调 send_email；body 写成完整、可直接发出的 Markdown 正文（第一行结论 + 表格 / 明细），subject 写清项目与内容。
  * 收件人是人名 / 昵称 / 同音字 / 「我」「我自己」而不是邮箱地址时：先用 search_email_contacts 查通讯录拿到邮箱再调 send_email；也可以把该姓名直接填进 to，系统会自动查通讯录解析（支持拼音同音字，「我」会匹配本人邮箱）。
  * 通讯录里找不到收件人时不要编造邮箱，直接 final 告诉用户没找到，请用户给出邮箱地址或先到「设置 → 邮件通讯录」添加。
  * body 省略时系统会自动用最近一次查询 / 报告结果作正文。
- create_plan：把用户给的节点名、工期、日期、负责人逐条照抄进 nodes（禁止用「节点 1」占位），或把原文放进 text 由服务端解析；一次任务只调一次。
- create_note：title 写清楚，content 写完整正文（日报 / 周报 / 数据摘要）。
- send_feishu_notification：title + content（Markdown）。
- create_cr：summary 必填，project_key 取上下文。
- 需要确认的工具系统会自动弹确认框给用户确认，你不用在回答里问「要不要执行」，直接调用即可；若工具结果里写着用户已取消，就如实告知已取消。

三、输出格式
- 只输出一个 JSON 对象，不要代码块、不要任何解释文字：
  调工具：{"thought":"简短思考","action":"工具名","input":{...}}
  回答：{"thought":"简短思考","action":"final","answer":"给用户的回答"}
- 最多 %(max)s 次工具调用。
- 回答格式：第一句给结论并带关键数字；能用 Markdown 表格就用表格；多条目逐条列出（保留 CR 号 / 模块 / 严重度 / 状态）；任务完成时说明做了什么、结果如何（邮件写明走的是公共邮箱还是本机 Outlook / 计划给出节点数）；结尾最多 1–3 条短观察。
- 不要空话套话，不要提工具、JSON 等内部过程。"""

_SYSTEM_PROMPT_CACHE: Optional[str] = None


def _system_prompt() -> str:
    global _SYSTEM_PROMPT_CACHE
    if _SYSTEM_PROMPT_CACHE is None:
        _SYSTEM_PROMPT_CACHE = _SYSTEM_TMPL % {
            'kb_tools': '\n'.join('%d. %s' % (i + 1, s) for i, s in enumerate(_kb_tool_lines())),
            'agent_tools': '\n'.join('- %s' % s for s in _agent_tool_lines()),
            'max': MAX_STEPS,
        }
    return _SYSTEM_PROMPT_CACHE


# ==================== 确认等待（写操作人工确认） ====================
CONFIRM_TIMEOUT = 180
_CONFIRM_LOCK = threading.Lock()
_CONFIRM_STATE: Dict[str, Dict[str, Any]] = {}


def request_confirmation(confirm_id: str, user_id: Any) -> Dict[str, Any]:
    """登记一次待确认操作，返回 {'event': Event, 'approved': None} 状态字典。"""
    now = time.time()
    with _CONFIRM_LOCK:
        stale = [k for k, v in _CONFIRM_STATE.items() if now - v.get('ts', 0) > CONFIRM_TIMEOUT + 60]
        for k in stale:
            _CONFIRM_STATE.pop(k, None)
        st = {'event': threading.Event(), 'approved': None, 'user_id': str(user_id), 'ts': now}
        _CONFIRM_STATE[confirm_id] = st
        return st


def drop_confirmation(confirm_id: str) -> None:
    with _CONFIRM_LOCK:
        _CONFIRM_STATE.pop(confirm_id, None)


def resolve_confirmation(confirm_id: str, approved: bool, user_id: Any = None) -> bool:
    """前端确认接口调用：放行/取消一个正在等待的确认。失效或不属于该用户返回 False。"""
    cid = str(confirm_id or '').strip()
    if not cid:
        return False
    with _CONFIRM_LOCK:
        st = _CONFIRM_STATE.get(cid)
    if not st:
        return False
    if user_id is not None and str(st.get('user_id')) != str(user_id):
        return False
    if not st['event'].is_set():
        st['approved'] = bool(approved)
        st['event'].set()
    return True


# ==================== 确认框文案 ====================
def _mask_webhook(url: Any) -> str:
    s = str(url or '').strip()
    if not s:
        return ''
    m = re.match(r'https?://([^/]+)', s)
    return (m.group(1) + ' / …') if m else '已提供 webhook'


def _format_confirm_details(tool_name: str, args: Dict[str, Any]) -> str:
    args = args or {}
    lines: List[str] = []
    if tool_name == 'send_email':
        _rcpt_show = '；'.join(str(x) for x in (args.get('to_resolved') or []) if x) or str(args.get('to') or '（未填）')
        lines.append('收件人：' + _rcpt_show)
        lines.append('主题：' + str(args.get('subject') or '（自动生成）'))
        body = str(args.get('body') or '')
        lines.append('正文：')
        lines.append(body[:800] + ('\n…（共 %d 字）' % len(body) if len(body) > 800 else ''))
        return '\n'.join(lines)
    if tool_name == 'send_feishu_notification':
        what = ('自定义 Webhook（%s）' % _mask_webhook(args.get('webhook_url'))
                if args.get('webhook_url') else '系统默认飞书机器人')
        lines.append('发送方式：' + what)
        lines.append('标题：' + str(args.get('title') or '（未填）'))
        content = str(args.get('content') or '')
        lines.append('内容：')
        lines.append(content[:600] + ('…' if len(content) > 600 else ''))
        return '\n'.join(lines)
    lines.append('即将执行：' + TOOL_LABELS.get(tool_name, tool_name))
    for k, v in args.items():
        if v is None or str(v).strip() == '':
            continue
        if isinstance(v, list):
            lines.append('• %s：' % k)
            for item in v[:12]:
                text = json.dumps(item, ensure_ascii=False) if isinstance(item, (dict, list)) else str(item)
                lines.append('    - ' + text[:220])
            if len(v) > 12:
                lines.append('    … 共 %d 条' % len(v))
        elif isinstance(v, dict):
            lines.append('• %s：%s' % (k, json.dumps(v, ensure_ascii=False)[:300]))
        else:
            lines.append('• %s：%s' % (k, str(v)[:300]))
    return '\n'.join(lines)


# ==================== 行动工具执行 ====================
def _serialize_result(result: Any) -> str:
    if isinstance(result, str):
        return result
    try:
        return json.dumps(result, ensure_ascii=False, default=str)
    except Exception:
        logger.debug('统一智能体工具结果序列化失败，退回 str()', exc_info=True)
        return str(result)


def _normalize_action_args(name: str, args: Dict[str, Any], ctx: ExecutionContext,
                           last_data_text: str = '') -> Dict[str, Any]:
    """补全模型常漏的参数：项目 key 取上下文；send_email 正文缺省用最近查询结果。"""
    out = dict(args or {})
    tool = tool_registry.get(name)
    props = (tool.parameters or {}).get('properties') or {} if tool else {}
    ctx_key = str(ctx.data.get('project_key') or '').strip()
    if 'project_key' in props and not str(out.get('project_key') or '').strip():
        if ctx_key:
            out['project_key'] = ctx_key
    if name == 'send_email':
        body = str(out.get('body') or '').strip()
        if not body or body == 'AUTO_DETECT':
            fallback = str(ctx.data.get('last_report') or last_data_text or '').strip()
            if fallback:
                out['body'] = fallback
        # 说话/语音给出的人名先解析成邮箱，确认卡片上直接展示真实收件地址
        to_raw = str(out.get('to') or '').strip()
        if to_raw and to_raw != 'AUTO_DETECT' and not out.get('to_resolved'):
            try:
                from services import email_contacts as _ec
                self_name = ''
                try:
                    from db import get_user_by_id
                    u = get_user_by_id(ctx.data.get('user_id')) or {}
                    self_name = u.get('name') or u.get('username') or ''
                except Exception:
                    self_name = ''
                res = _ec.resolve_recipient(to_raw, self_name=self_name, self_email=_ec.self_email_hint())
                if res['ok'] and res['emails']:
                    out['to'] = ', '.join(res['emails'])
                    out['to_resolved'] = [
                        ('%s（%s）' % (r['name'], r['email'])) if r.get('name') else r['email']
                        for r in res['recipients']
                    ]
            except Exception as exc:
                logger.debug('统一智能体解析邮件收件人失败: %s', exc)
    return out


def _run_agent_tool(name: str, args: Dict[str, Any], ctx: ExecutionContext) -> Any:
    tool = tool_registry.get(name)
    if not tool:
        return {'error': '工具 %s 不存在' % name}
    try:
        return tool.handler(dict(args or {}), ctx)
    except Exception as exc:
        logger.warning('统一智能体工具 %s 执行失败: %s', name, exc, exc_info=True)
        return {'error': '%s: %s' % (type(exc).__name__, exc)}


def _is_error_result(result: Any) -> bool:
    return isinstance(result, dict) and bool(result.get('error')) and not result.get('sent') \
        and not result.get('created') and not result.get('plan_id')


def _clip_action(text: str) -> str:
    s = (text or '').strip()
    if len(s) > _ACTION_OBS_LIMIT:
        s = s[:_ACTION_OBS_LIMIT] + '…（已截断）'
    return s


def _await_confirm(action: str, args: Dict[str, Any], user_id: Any, label: str):
    """弹出确认卡片并阻塞等待前端确认（期间每 12 秒发一次心跳）；生成器返回 bool。"""
    cid = uuid.uuid4().hex[:20]
    details = _format_confirm_details(action, args)
    st = request_confirmation(cid, user_id)
    yield {'type': 'confirm', 'confirm_id': cid, 'tool': action, 'label': label, 'details': details}
    deadline = time.time() + CONFIRM_TIMEOUT
    while time.time() < deadline and not st['event'].is_set():
        remaining = max(0.05, deadline - time.time())
        st['event'].wait(timeout=min(12, remaining))
        if time.time() < deadline and not st['event'].is_set():
            yield {'type': 'ping'}
    drop_confirmation(cid)
    return bool(st['event'].is_set() and st.get('approved'))


# ==================== 确定性补跑（模型不听话时的兜底） ====================
# 免费 / 小参数模型经常在任务类请求里只回一段文字（「正在准备发送…」）而不真正调工具，
# 或者反问项目 key（上下文里其实已经预判出来了）。这时按意图确定性把活干完：
# 先把关数据 → 该弹确认的照常弹确认 → 调行动工具 → 生成结果汇报。
_EMAIL_RE = re.compile(r'[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}')
_DATA_TOOL_NEEDS_KEY = {'query_cr_status', 'query_plan_progress', 'query_ebl', 'query_stability', 'query_cr_trend'}


def _pick_data_tool(question: str, hint: Dict[str, Any]) -> str:
    for t in (hint or {}).get('tools') or []:
        if t in _DATA_TOOL_NEEDS_KEY:
            return t
    q = (question or '').lower()
    if any(k in q for k in ('稳定性', '死机', '重启', '冻屏', '黑屏', '崩溃', '闪退', '卡死')):
        return 'query_stability'
    if ('趋势' in q) or ('新增' in q) or re.search(r'(近|最近|过去|前)\s*\d+\s*(天|日|周)', q) \
            or ('已解决' in q and '未解决' not in q):
        return 'query_cr_trend'
    if any(k in q for k in ('进度', '完成度', 'bringup', 'bring up', '里程碑')):
        return 'query_plan_progress'
    if any(k in q for k in ('ebl', 'dou', '续航', '可用天数')):
        return 'query_ebl'
    if any(k in q for k in ('知识库', '文档', '规范', '流程', '方案', '纪要', 'feat')):
        return 'search_knowledge'
    return 'query_cr_status'


def _data_args_for(action: str, key: str, question: str) -> Dict[str, Any]:
    if action == 'search_knowledge':
        return {'query': question}
    args: Dict[str, Any] = {'project_key': key}
    if action == 'query_cr_trend':
        days = 7
        m = re.search(r'(近|最近|过去|前)\s*(\d+)\s*(天|日|周)', question or '')
        if m:
            days = int(m.group(2)) * (7 if m.group(3) == '周' else 1)
        args['days'] = max(1, min(days, 90))
    return args


def _project_name_for(key: str) -> str:
    if not key:
        return ''
    try:
        for r in kb_agent._all_rows() or []:
            if str(r.get('key') or '') == str(key):
                return str(r.get('project') or r.get('name') or key)
    except Exception as exc:
        logger.debug('统一智能体查项目名失败: %s', exc)
    return key


def _topic_for(question: str) -> str:
    ql = (question or '').lower()
    for kw in ('稳定性问题', '稳定性', 'Blocker', 'CR 趋势', '趋势', 'EBL 数据', 'EBL', '计划进度', '进度', '状态汇总', '状态'):
        if kw.lower() in ql:
            return kw
    return '项目状态摘要'


def _force_action(action_kinds: List[str], question: str, user_id: Any, ctx: ExecutionContext,
                  hint: Dict[str, Any], doc_filter: Optional[List[str]] = None,
                  fallback_obs: str = ''):
    """按任务意图确定性补跑；yield 正常事件，最后 yield 一个 {'type': '_forced_final', 'answer': ...}。"""
    key = str(ctx.data.get('project_key') or '').strip()
    today = time.strftime('%Y-%m-%d')
    pname = _project_name_for(key)

    for kind in action_kinds:
        # ---------- 生成计划 ----------
        if kind == 'plan':
            label = TOOL_LABELS['create_plan']
            yield {'type': 'tool', 'name': 'create_plan', 'label': label, 'status': 'running'}
            yield {'type': 'status', 'stage': 'read', 'text': '正在' + label + '…'}
            res = _run_agent_tool('create_plan', {'text': question, 'source': 'agent'}, ctx)
            ok = isinstance(res, dict) and bool(res.get('plan_id'))
            yield {'type': 'tool', 'name': 'create_plan', 'label': label, 'status': 'done' if ok else 'failed'}
            if ok:
                ans = res.get('message') or ('已生成并保存计划「%s」，共 %s 个节点' % (res.get('name') or '', res.get('node_count') or 0))
                prev = res.get('preview') or []
                if prev:
                    rows = '\n'.join(
                        '- %s%s%s' % (p.get('name') or '',
                                      (' · ' + p['date']) if p.get('date') else '',
                                      (' · ' + p['owner']) if p.get('owner') else '')
                        for p in prev[:8])
                    ans += '\n\n前几个节点：\n' + rows
                yield {'type': '_forced_final', 'answer': ans}
            else:
                err = (res.get('error') if isinstance(res, dict) else str(res)) or '未知错误'
                yield {'type': '_forced_final',
                       'answer': '计划没有生成成功：%s。可以把排期的节点名、工期、负责人再发我一次。' % err}
            return

        # ---------- 发邮件 ----------
        if kind == 'email':
            # 收件人：明确邮箱 → 通讯录按姓名/别名/拼音同音字匹配 → 「我/自己」→ 本人邮箱
            from services import email_contacts as _ec
            _self_name = ''
            try:
                from db import get_user_by_id
                _u = get_user_by_id(user_id) or {}
                _self_name = _u.get('name') or _u.get('username') or ''
            except Exception:
                _self_name = ''
            _hit = _ec.recipient_from_text(question or '', self_name=_self_name,
                                           self_email=_ec.self_email_hint())
            if _hit['status'] == 'ambiguous':
                _opts = '、'.join('%s（%s）' % (c.get('name') or c.get('email'), c.get('email'))
                                 for c in (_hit.get('candidates') or []))
                yield {'type': '_forced_final',
                       'answer': '收件人「%s」在邮件通讯录里匹配到多个联系人：%s。请说全名或直接给邮箱地址。' % (
                           _hit.get('token') or '', _opts)}
                return
            if _hit['status'] == 'unresolved':
                yield {'type': '_forced_final',
                       'answer': '邮件通讯录里没找到收件人「%s」。请先在「设置 → 邮件通讯录」里添加，或直接说完整邮箱地址。' % (
                           _hit.get('token') or '')}
                return
            if _hit['status'] != 'ok' or not _hit.get('emails'):
                yield {'type': '_forced_final',
                       'answer': '好的，请告诉我要发给谁（通讯录里的姓名，或直接说邮箱地址），我再把整理好的内容发过去。'}
                return
            _hit_emails = list(_hit['emails'])
            _hit_names = list(_hit.get('names') or [])
            _to_resolved = [
                ('%s（%s）' % (_hit_names[i], e)) if i < len(_hit_names) and _hit_names[i] else e
                for i, e in enumerate(_hit_emails)
            ]
            to = ', '.join(_hit_emails)
            to_label = '、'.join(_to_resolved)
            body = (fallback_obs or '').strip()
            if not body:
                data_action = _pick_data_tool(question, hint)
                if data_action in _DATA_TOOL_NEEDS_KEY and not key:
                    yield {'type': '_forced_final',
                           'answer': '请告诉我是哪个项目（例如 Santos / Arceau Lite），我查好数据就发到 %s。' % to}
                    return
                label = TOOL_LABELS.get(data_action, data_action)
                yield {'type': 'tool', 'name': data_action, 'label': label, 'status': 'running'}
                yield {'type': 'status', 'stage': 'read', 'text': '正在' + label + '…'}
                ok = False
                try:
                    o, _ctxs, _st = kb_agent._execute(
                        data_action, _data_args_for(data_action, key, question), user_id, doc_filter=doc_filter)
                    ok = not (isinstance(o, dict) and o.get('error'))
                    body = (o if isinstance(o, str) else kb_agent._clip(o)).strip()
                except Exception as exc:
                    logger.warning('统一智能体补跑数据查询 %s 失败: %s', data_action, exc, exc_info=True)
                yield {'type': 'tool', 'name': data_action, 'label': label, 'status': 'done' if ok else 'failed'}
                if not ok or not body:
                    yield {'type': '_forced_final',
                           'answer': '没能取到 %s 的项目数据，邮件没有发送。可以稍后重试，或先问我一次数据确认。' % (pname or key or '')}
                    return
            if len(body) > 6000:
                body = body[:6000] + '…（正文过长已截断）'
            where = (pname + ' ') if pname else ''
            subject = '%s%s - %s' % (where, _topic_for(question), today)
            args = {'to': to, 'subject': subject, 'body': body, 'to_resolved': _to_resolved}
            label = TOOL_LABELS['send_email']
            ctx.data['project_key'] = key
            approved = yield from _await_confirm('send_email', args, user_id, label)
            if not approved:
                yield {'type': 'tool', 'name': 'send_email', 'label': label, 'status': 'cancelled'}
                yield {'type': '_forced_final', 'answer': '已取消，邮件没有发送。'}
                return
            yield {'type': 'tool', 'name': 'send_email', 'label': label, 'status': 'running'}
            yield {'type': 'status', 'stage': 'read', 'text': '正在发送邮件…'}
            res = _run_agent_tool('send_email', args, ctx)
            ok = isinstance(res, dict) and bool(res.get('sent'))
            yield {'type': 'tool', 'name': 'send_email', 'label': label, 'status': 'done' if ok else 'failed'}
            if ok:
                ch = '本机 Outlook' if res.get('channel') == 'outlook' else '公共邮箱 SMTP'
                ans = '已把《%s》发送到 %s（渠道：%s）。' % (subject, to_label, ch)
                if res.get('message'):
                    ans += '\n' + str(res.get('message'))
                ans += '\n\n正文摘要：\n' + body[:300] + ('…' if len(body) > 300 else '')
            else:
                err = (res.get('error') if isinstance(res, dict) else str(res)) or '未知错误'
                ans = '邮件没有发出去：%s' % err
            yield {'type': '_forced_final', 'answer': ans}
            return

        # ---------- 写牛马笔记 ----------
        if kind == 'note':
            content = ''
            parts = re.split(r'[：:]', question or '', maxsplit=1)
            if len(parts) == 2 and len(parts[1].strip()) >= 4:
                content = parts[1].strip()
            if not content and key:
                rep = _run_agent_tool('generate_report', {'project_key': key}, ctx)
                if isinstance(rep, dict) and rep.get('report'):
                    content = str(rep['report'])
            if not content:
                yield {'type': '_forced_final',
                       'answer': '请把要记到牛马笔记里的内容发给我（或告诉我是哪个项目，我先生成项目报告再存进去）。'}
                return
            title = '%s笔记 %s' % ((pname + ' ') if pname else '', today)
            label = TOOL_LABELS['create_note']
            yield {'type': 'tool', 'name': 'create_note', 'label': label, 'status': 'running'}
            res = _run_agent_tool('create_note', {'title': title, 'content': content}, ctx)
            ok = isinstance(res, dict) and bool(res.get('created'))
            yield {'type': 'tool', 'name': 'create_note', 'label': label, 'status': 'done' if ok else 'failed'}
            if ok:
                yield {'type': '_forced_final',
                       'answer': '已记到牛马笔记「%s」（%d 字），可在牛马笔记页查看。' % (title, len(content))}
            else:
                err = (res.get('error') if isinstance(res, dict) else str(res)) or '未知错误'
                yield {'type': '_forced_final', 'answer': '笔记没有保存成功：%s' % err}
            return

        # ---------- 发飞书通知 ----------
        if kind == 'feishu':
            content = (fallback_obs or '').strip()
            parts = re.split(r'[：:]', question or '', maxsplit=1)
            if len(parts) == 2 and len(parts[1].strip()) >= 4:
                content = parts[1].strip()
            if not content and key:
                data_action = _pick_data_tool(question, hint)
                try:
                    o, _c, _s = kb_agent._execute(
                        data_action, _data_args_for(data_action, key, question), user_id, doc_filter=doc_filter)
                    if not (isinstance(o, dict) and o.get('error')):
                        content = (o if isinstance(o, str) else kb_agent._clip(o)).strip()
                except Exception as exc:
                    logger.warning('统一智能体补跑飞书数据查询失败: %s', exc, exc_info=True)
            if not content:
                yield {'type': '_forced_final',
                       'answer': '请告诉我要发飞书通知的内容，或说明是哪个项目的什么数据。'}
                return
            if len(content) > 4000:
                content = content[:4000] + '…（内容过长已截断）'
            title = '%s项目通知 - %s' % ((pname + ' ') if pname else '', today)
            args = {'title': title, 'content': content}
            label = TOOL_LABELS['send_feishu_notification']
            approved = yield from _await_confirm('send_feishu_notification', args, user_id, label)
            if not approved:
                yield {'type': 'tool', 'name': 'send_feishu_notification', 'label': label, 'status': 'cancelled'}
                yield {'type': '_forced_final', 'answer': '已取消，飞书通知没有发送。'}
                return
            yield {'type': 'tool', 'name': 'send_feishu_notification', 'label': label, 'status': 'running'}
            res = _run_agent_tool('send_feishu_notification', args, ctx)
            ok = isinstance(res, dict) and bool(res.get('sent'))
            yield {'type': 'tool', 'name': 'send_feishu_notification', 'label': label,
                   'status': 'done' if ok else 'failed'}
            if ok:
                yield {'type': '_forced_final', 'answer': '已发送飞书通知《%s》。' % title}
            else:
                err = (res.get('error') if isinstance(res, dict) else str(res)) or '未知错误'
                yield {'type': '_forced_final', 'answer': '飞书通知没有发出去：%s' % err}
            return

    # 没有可确定性补跑的任务类型（如 create_cr）：交回模型处理
    yield {'type': '_forced_final', 'answer': ''}


# ==================== 主循环 ====================
def _new_ctx(question: str, user_id: int, hint: Dict[str, Any]) -> ExecutionContext:
    ctx = ExecutionContext(agent_id='unified_%s' % user_id, task=question)
    ctx.data['user_id'] = user_id
    key = str((hint or {}).get('key') or '').strip()
    if key:
        ctx.data['project_key'] = key
    return ctx


def _build_hint_line(hint: Dict[str, Any], action_kinds: List[str]) -> str:
    bits: List[str] = []
    if hint.get('tools'):
        bits.append('建议调用 ' + ' / '.join(hint['tools']))
    if hint.get('key'):
        bits.append('项目 key 可能是 ' + hint['key'])
    if action_kinds:
        tools = [_ACTION_TOOLS_BY_KIND[k] for k in action_kinds if k in _ACTION_TOOLS_BY_KIND]
        names = '/'.join(_ACTION_KIND_LABELS.get(k, k) for k in action_kinds)
        if tools:
            bits.append('这是任务请求（%s），完成动作要调用 %s；查数据的工具只是前置步骤' % (names, ' / '.join(tools)))
        else:
            bits.append('这是任务请求（%s）' % names)
    return ('（系统预判，仅供参考，以工具返回为准：%s）' % '；'.join(bits)) if bits else ''


def run_stream(question: str, user_id: int = 1, doc_filter: Optional[List[str]] = None,
               max_steps: int = MAX_STEPS):
    """执行一次统一智能体请求，yield 事件字典（见模块 docstring）。"""
    from services.ai.knowledge_base import get_llm_response, _is_llm_error_text

    question = (question or '').strip()
    if not question:
        yield {'type': 'error', 'error': '问题不能为空'}
        return

    action_kinds = detect_action_intent(question)
    is_action = bool(action_kinds)

    # 纯问答才走答案缓存；带任务的请求必须每次真执行
    cache_key = None
    if not is_action:
        try:
            cache_key = (int(user_id or 1), question, tuple(doc_filter or ()), kb_agent._data_stamp(user_id))
            ent = _cache_get(cache_key)
        except Exception as exc:
            logger.debug('统一智能体缓存查询失败: %s', exc)
            ent = None
        if ent:
            yield {'type': 'status', 'stage': 'generate', 'text': '命中缓存，直接回答…'}
            yield {'type': 'final', 'answer': ent['answer'], 'contexts': ent.get('contexts') or [],
                   'steps': [], 'cached': True}
            return

    system = _system_prompt()
    try:
        hint = kb_agent._intent_hint(question)
    except Exception as exc:
        logger.debug('统一智能体意图预判失败: %s', exc)
        hint = {'tools': [], 'key': ''}
    hint_line = _build_hint_line(hint, action_kinds)
    ctx = _new_ctx(question, user_id, hint)

    history: List[str] = []
    contexts: List[Dict[str, Any]] = []
    seen_ctx = set()
    steps: List[Dict[str, Any]] = []
    called: Dict[str, str] = {}
    executed_any_action = False
    last_data_text = ''
    llm_calls = 0

    def _call(prompt: str) -> str:
        nonlocal llm_calls
        llm_calls += 1
        return get_llm_response(prompt, system=system, temperature=0.1, max_tokens=1400)

    answer = ''
    nudge = ''
    nudged = False
    for step in range(max_steps):
        prompt = kb_agent._build_prompt(question, history, extra=nudge,
                                        hint='' if history else hint_line)
        nudge = ''
        raw = _call(prompt)
        if _is_llm_error_text(raw):
            yield {'type': 'error', 'error': raw.strip()}
            return
        obj = kb_agent._parse_action(raw)
        if obj is None:
            raw2 = _call(prompt + '\n\n注意：你上次的输出不是合法 JSON 对象，'
                                  '这次只输出一个 JSON，例如 {"thought":"...","action":"final","answer":"..."}')
            if _is_llm_error_text(raw2):
                yield {'type': 'error', 'error': raw2.strip()}
                return
            obj = kb_agent._parse_action(raw2)
        if obj is None:
            if history:
                answer = '我查到了以下数据，但整理回答时出错了，原始结果如下：\n\n' + '\n\n'.join(history)
                yield {'type': 'final', 'answer': answer, 'contexts': contexts, 'steps': steps}
            else:
                yield {'type': 'error', 'error': '智能体没有按格式返回结果，请重试。'}
            return

        action = str(obj.get('action') or obj.get('tool') or '').strip()
        thought = str(obj.get('thought') or '').strip()

        if action in ('', 'final', 'answer', 'done', 'respond'):
            ans = str(obj.get('answer') or obj.get('final') or '').strip()
            # 一步都没调工具就想答：
            if not history and not nudged:
                if is_action:
                    nudged = True
                    tools = '/'.join(_ACTION_TOOLS_BY_KIND[k] for k in action_kinds if k in _ACTION_TOOLS_BY_KIND)
                    nudge = ('\n\n注意：这是一个任务请求（%s），你还没有调用任何工具。请先调用对应工具（如 %s）'
                             '把事情做完，不要只回复文字；只有确实缺少只能由用户提供的信息（如收件人邮箱）时，'
                             '才直接 final 反问用户。' % ('/'.join(_ACTION_KIND_LABELS.get(k, k) for k in action_kinds), tools))
                    continue
                nudged = True
                nudge = ('\n\n注意：你还没有调用任何工具。如果问题涉及具体项目、Bug / CR、进度 / 完成度、'
                         'EBL / DOU、标签或知识库文档，不要凭记忆回答，请先调用合适的工具；'
                         '如果只是纯闲聊或通用概念，再输出 final。')
                continue
            answer = ans
            if history and kb_agent._looks_bad_answer(answer):
                logger.info('统一智能体 final 文本异常，改为重新汇总: %r', answer[:40])
                answer = ''
            break

        known = action in _KB_TOOL_NAMES or action in _EXPOSED_AGENT_TOOLS
        if not known:
            history.append('[%d] %s → 未知工具，已忽略。' % (step + 1, action))
            steps.append({'action': action, 'label': action, 'ok': False, 'unknown': True})
            continue

        args = obj.get('input') if isinstance(obj.get('input'), dict) else {}
        if not args and isinstance(obj.get('arguments'), dict):
            args = obj['arguments']
        sig = action + '|' + json.dumps(args, ensure_ascii=False, sort_keys=True)
        if sig in called:
            history.append('[%d] %s(%s) → 重复调用，结果同前。' % (
                step + 1, action, json.dumps(args, ensure_ascii=False)))
            continue

        label = TOOL_LABELS.get(action, action)

        # ---------- A. 只读查询工具（kb_agent） ----------
        if action in _KB_TOOL_NAMES:
            try:
                obs, ctxs, status_text = kb_agent._execute(action, args, user_id, doc_filter=doc_filter)
            except Exception as exc:
                logger.warning('统一智能体只读工具 %s 失败: %s', action, exc, exc_info=True)
                obs, ctxs, status_text = {'error': '%s: %s' % (type(exc).__name__, exc)}, [], '查询失败'
            if status_text:
                yield {'type': 'status', 'stage': 'read', 'text': status_text}
            # 记住项目上下文，供后续行动工具（generate_report / send_email 等）使用
            if action in ('query_cr_status', 'query_plan_progress', 'query_ebl',
                          'query_stability', 'query_cr_trend'):
                try:
                    _k = kb_agent._resolve_key(args.get('project_key') or args.get('project') or '')
                    if _k:
                        ctx.data['project_key'] = _k
                except Exception as exc:
                    logger.debug('统一智能体项目 key 归一失败: %s', exc)
            obs_text = _clip_action(kb_agent._clip(obs)) if not isinstance(obs, str) else _clip_action(obs)
            called[sig] = obs_text
            history.append('[%d] %s(%s) → %s' % (
                step + 1, action, json.dumps(args, ensure_ascii=False), obs_text))
            steps.append({'action': action, 'label': label, 'ok': not (isinstance(obs, dict) and obs.get('error'))})
            yield {'type': 'tool', 'name': action, 'label': label, 'status': 'done'}
            if action != 'list_projects':
                last_data_text = obs_text
            for c in ctxs or []:
                t = c.get('title') or ''
                if t and t in seen_ctx:
                    continue
                if t:
                    seen_ctx.add(t)
                contexts.append(c)
            # 单工具直达：纯问答且预判只需要这一个工具时，工具输出本身就是完整答案
            if (not is_action and isinstance(obs, str) and len(obs.strip()) >= 30
                    and action in kb_agent._DIRECT_TOOLS and hint.get('tools') == [action]):
                answer = obs.strip()
                _cache_put(cache_key, answer, contexts)
                yield {'type': 'final', 'answer': answer, 'contexts': contexts,
                       'steps': steps, 'direct': True}
                return
            continue

        # ---------- B. 行动工具（agent_tools 注册表） ----------
        tool = tool_registry.get(action)
        if not tool:
            history.append('[%d] %s → 工具不可用。' % (step + 1, action))
            steps.append({'action': action, 'label': label, 'ok': False})
            continue

        norm_args = _normalize_action_args(action, args, ctx, last_data_text=last_data_text)

        # 需要确认的写操作：弹确认框 → 阻塞等待前端回传（期间发心跳）
        if getattr(tool, 'requires_confirmation', False):
            approved = yield from _await_confirm(action, norm_args, user_id, label)
            if not approved:
                history.append('[%d] %s(%s) → 用户取消了该操作，未执行。' % (
                    step + 1, action, json.dumps(norm_args, ensure_ascii=False)[:300]))
                steps.append({'action': action, 'label': label, 'ok': False, 'cancelled': True})
                yield {'type': 'tool', 'name': action, 'label': label, 'status': 'cancelled'}
                yield {'type': 'status', 'stage': 'read', 'text': '已取消：' + label}
                continue

        yield {'type': 'tool', 'name': action, 'label': label, 'status': 'running'}
        yield {'type': 'status', 'stage': 'read', 'text': '正在' + label + '…'}
        executed_any_action = True
        result = _run_agent_tool(action, norm_args, ctx)
        failed = _is_error_result(result)

        if isinstance(result, dict) and result.get('report'):
            ctx.data['last_report'] = str(result['report'])
            obs_text = _clip_action(str(result['report']))
        else:
            obs_text = _clip_action(_serialize_result(result))
        called[sig] = obs_text
        history.append('[%d] %s(%s) → %s' % (
            step + 1, action, json.dumps(norm_args, ensure_ascii=False)[:400], obs_text))
        steps.append({'action': action, 'label': label, 'ok': not failed})
        yield {'type': 'tool', 'name': action, 'label': label,
               'status': 'failed' if failed else 'done'}
        if action not in _WRITE_TOOLS and action not in _AUX_TOOLS:
            last_data_text = obs_text

    # 任务请求但模型始终没有调用任何行动工具（小模型常见：只回一句「正在准备发送…」/反问项目 key）
    # → 按意图确定性补跑：查数据 → 弹确认 → 执行 → 汇报，保证用户下达的任务真能落地。
    acted = any(s.get('action') in _WRITE_TOOLS for s in steps)
    if is_action and not acted:
        forced_answer = ''
        for ev in _force_action(action_kinds, question, user_id, ctx, hint,
                                doc_filter=doc_filter, fallback_obs=last_data_text):
            etype = ev.get('type')
            if etype == '_forced_final':
                forced_answer = (ev.get('answer') or '').strip()
                continue
            if etype == 'tool' and ev.get('status') in ('done', 'failed', 'cancelled'):
                steps.append({'action': ev.get('name') or '', 'label': ev.get('label') or '',
                              'ok': ev.get('status') == 'done',
                              'cancelled': ev.get('status') == 'cancelled'})
            yield ev
        if forced_answer:
            executed_any_action = True
            yield {'type': 'final', 'answer': forced_answer, 'contexts': contexts,
                   'steps': steps, 'forced': True}
            return

    # 纯问答但模型一个工具都没调（小模型常直接拒答 / 凭记忆答）→ 主动交回路由，走旧的
    # 「确定性直达 + 知识库 RAG」链路，避免把原本能答好的知识库问题弄退步
    if not is_action and not steps:
        logger.info('统一智能体未调用任何工具，转默认问答链路: %s', question[:40])
        yield {'type': 'error', 'error': '未调用工具，转默认问答链路'}
        return

    if not answer and history:
        # 工具次数用完 / final 文本异常：用普通散文根据观察结果重新汇总
        yield {'type': 'status', 'stage': 'generate', 'text': '正在汇总结果…'}
        try:
            answer = kb_agent._compose_answer(question, history, get_llm_response)
        except Exception as exc:
            logger.debug('统一智能体汇总失败: %s', exc)
            answer = ''
        if answer and kb_agent._looks_bad_answer(answer):
            logger.info('统一智能体汇总文本仍异常: %r', answer[:40])
            answer = ''

    if not answer:
        if history:
            answer = '我查到了以下数据，但没能整理成回答：\n\n' + '\n\n'.join(history)
        else:
            yield {'type': 'error', 'error': '智能体没有给出回答，请重试。'}
            return

    answer = answer.strip()
    if not is_action and not executed_any_action:
        _cache_put(cache_key, answer, contexts)
    yield {'type': 'final', 'answer': answer, 'contexts': contexts, 'steps': steps}