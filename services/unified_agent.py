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
from services import conversation as _conversation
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
    'get_plan',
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
    'get_plan': '读取项目计划',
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


# 「发日报 / 把 Santos 的周报发我邮箱」→ 一律走定时任务同口径的报告邮件，
# 不能用一句 CR 状态摘要凑数（这是用户明确纠正过的行为）。
_REPORT_SEND_RE = re.compile(r'(发|发送|推送|寄|转|抄送).{0,10}(日报|周报|daily\s*report|weekly\s*report)')
_REPORT_SEND_REV_RE = re.compile(
    r'(日报|周报|daily\s*report|weekly\s*report).{0,10}(发给|发到|发我|发送|寄给|推送|给我)')


def detect_report_request(question: str) -> Optional[str]:
    """识别「发送日报 / 把 Santos 的周报发我邮箱」这一类请求。

    返回 'daily_report' | 'weekly_report' | None。
    问「定时任务里有哪些日报 / 日报是什么」、或「把日报发到飞书」不算发日报邮件。
    """
    q = re.sub(r'\s+', ' ', str(question or '').strip())
    ql = q.lower()
    if not ql:
        return None
    if not (_REPORT_SEND_RE.search(ql) or _REPORT_SEND_REV_RE.search(ql)):
        return None
    if re.search(r'(有哪些|哪些|列表|查看|是什么|什么内容|怎么配置)', ql):
        return None
    # 「发到飞书 / 飞书群」是飞书通知，不是邮件（除非同时明确提到邮箱）
    if ('飞书' in ql or 'feishu' in ql) and not re.search(r'邮箱|邮件|mail|@', ql):
        return None
    return 'weekly_report' if ('周报' in ql or 'weekly' in ql) else 'daily_report'


# ==================== 默认发邮件（v13.3.46）====================
# 用户说「发给丰华 / 给丰华发一下 / 把计划发一份给丰华 / 转给王永硕 / 抄送丰华」时，
# 口语里常省略「邮件」二字——这类「发给某人」的指令一律默认按发邮件（本机 Outlook）处理，
# 除非明确说飞书 / 微信等其他渠道（且没提邮件 / 邮箱 / @）。
# 注意：`(?<![开研触引爆散激批分派突头启焕越签])发` 防止把「开发到 / 研发到 / 分发到」误判成「发到」。
_EMAIL_CHANNEL_ONLY_RE = re.compile(
    r'飞书|feishu|lark|微信|weixin|钉钉|dingtalk|企业微信|teams\b|slack|短信|sms\b|公众号')
_MAIL_WORD_RE = re.compile(r'邮件|\bmail\b|\bemail\b|邮箱|@')
_RECIPIENT = r'[\u4e00-\u9fa5A-Za-z·@._-]+(?:\s+[A-Za-z@][\u4e00-\u9fa5A-Za-z·@._-]*)?'
_SEND_TO_PATTERNS = (
    re.compile(r'(?:发给|发送给|转发给|转给|抄送给|抄送|寄给|推送给|传给)\s*(' + _RECIPIENT + r')'),
    re.compile(r'(?<![开研触引爆散激批分派突头启焕越签])(?:发|发送|转发|转|抄送|寄|推送)'
               r'\s*(?:封|一份|一个|个|下|一下|份|点|条)?\s*(?:邮件|mail|email|信息|消息)?'
               r'\s*(?:给|到|至)\s*(' + _RECIPIENT + r')'),
    re.compile(r'给\s*(' + _RECIPIENT + r')\s*(?:发|发送|转发|转|抄送|寄|推送)'),
)
_NOT_RECIPIENT_PREFIX = ('谁', '哪', '什么', '啥', '怎么', '怎', '几', '多少', '为何', '为什么', '如何', '是否', '吗')


def looks_like_send_to_someone(question: str) -> bool:
    """口语化的「发给某人 / 给某人发 / 发一份给某人」→ 默认按发邮件处理。"""
    ql = re.sub(r'\s+', ' ', str(question or '').strip()).lower()
    if not ql:
        return False
    if _EMAIL_CHANNEL_ONLY_RE.search(ql) and not _MAIL_WORD_RE.search(ql):
        return False
    for pat in _SEND_TO_PATTERNS:
        for m in pat.finditer(ql):
            tok = (m.group(1) or '').strip()
            if tok and not tok.startswith(_NOT_RECIPIENT_PREFIX):
                return True
    return False


def detect_action_intent(question: str) -> List[str]:
    """判断用户这句话是不是要「办事」，返回命中的任务类型列表（空列表=普通问答）。"""
    q = re.sub(r'\s+', ' ', str(question or '').strip())
    if not q:
        return []
    ql = q.lower()
    kinds: List[str] = []

    # 1) 发邮件：说「发 / 发送 / 寄 / 抄送 … 邮件」或「邮件发给 / 发到 …」或「发我邮箱」
    #    或「发送日报 / 把周报发我邮箱」（报告邮件走定时任务同口径）
    #    或「发给 XX / 给 XX 发 / 发一份给 XX / 转给 XX / 抄送给 XX」——口语常省略「邮件」二字，
    #    没明确说飞书 / 微信等渠道时一律默认走发邮件（looks_like_send_to_someone）
    if (re.search(r'(发|发送|寄|抄送|转).{0,8}(邮件|mail|email)', ql)
            or re.search(r'(邮件|mail|email).{0,8}(发给|发到|发送|寄给|抄送)', ql)
            or ('邮箱' in ql and re.search(r'(发|寄|送|抄|转).{0,4}(给|到|我|咱)', ql))
            or looks_like_send_to_someone(q)
            or detect_report_request(q)):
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


# ==================== 纯问答是否需要进智能体循环 ====================
# v13.3.40/41：线上多轮实测显示，弱模型在纯问答里两轮（含提醒）都不会调任何工具，全部白跑
# 5~8 秒后被交回路由（日志「统一智能体未调用任何工具，转默认问答链路」）；而路由自己的
# 「确定性直达（稳定性 / 趋势 / 进度 / EBL / 单项目状态）+ 综述合成 + 知识库 RAG 流式」本来
# 就能更快更稳地答好这些题。因此纯问答一律不进智能体循环，只有路由完全没有对应能力的
# 「计划库 / 我的计划」列表类问题才交给 agent 的 list_plans。
_AGENT_INTENT_CN = ('计划库', '有哪些计划', '我的计划', '计划列表', '哪些计划')


def needs_tool_agent(question: str) -> bool:
    """非任务类纯问答是否值得进智能体循环（默认不进，见上方说明）。"""
    ql = (question or '').lower()
    return any(k in ql for k in _AGENT_INTENT_CN)


# ==================== 工具说明（给模型的提示词） ====================
def _kb_tool_lines() -> List[str]:
    out = []
    for t in kb_agent.TOOL_SPECS:
        inp = json.dumps(t.get('input') or {}, ensure_ascii=False)
        out.append('%s 参数 %s —— %s' % (t['name'], inp, t['description']))
    return out


def _brief_desc(s: Any, limit: int) -> str:
    """压缩描述到 limit 字以内（尽量在标点处截断加 …），用于给模型看的工具清单瘦身。"""
    s = ' '.join(str(s or '').split())
    if len(s) <= limit:
        return s
    cut = s[:limit]
    for sep in ('。', '；', '，', ';', ','):
        i = cut.rfind(sep)
        if i >= limit // 2:
            return cut[:i] + '…'
    return cut + '…'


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
                brief[k] = _brief_desc(v.get('description') or v.get('type') or 'any', 28)
            else:
                brief[k] = 'any'
        flag = '【需确认】' if tool.requires_confirmation else ''
        out.append('%s 参数 %s —— %s%s' % (
            name, json.dumps(brief, ensure_ascii=False), _brief_desc(tool.description, 46), flag))
    return out


_SYSTEM_TMPL = """你是「项目智能体」：项目团队的统一入口，既答项目数据 / 知识库问题，也能直接办事（发邮件、生成计划、写笔记、发飞书、建 CR）。

【查询工具（只读）】
%(kb_tools)s

【任务工具（会写入 / 对外发送）】
%(agent_tools)s

【规则】
一、数据问题必须先调工具，数字只来自工具返回（没有就说没有）；不知道项目 key 先 list_projects：
- 稳定性 / 死机 / 重启 / 冻屏 / 崩溃 / 闪退 → query_stability（列出未解决条目：CR 号、标题要点、模块、严重度，不要只给个数）
- 近 N 天 / 近 N 周 CR 新增、解决、趋势 → query_cr_trend（days 按问题填；汇总表、每日明细表、观察完整给出）
- 进度 / 完成度 / bringup / 里程碑 → query_plan_progress；Bug / CR / 未解决 / 解决率 / 健康分 / 风险 / 状态 → query_cr_status
- EBL / DOU / 续航 / 可用天数 → query_ebl；带 XX 标签 / XX_blocker → search_by_label（不能用严重度统计代替）
- 文档 / 规范 / 流程 / 方案 / 会议纪要 → search_knowledge

二、任务请求（发邮件、生成计划、记笔记、发飞书、建 CR）：必须真的调工具做完再 final 汇报，不能只说「我可以帮你」：
- send_email：「发给 XX / 给 XX 发 / 转给 XX / 抄送 XX」没提渠道就默认发邮件，别反问；内容没说用最近查询或状态摘要；body 写可直接发出的 Markdown（结论 + 表格 / 明细），subject 写清项目与内容。收件人是人名 / 昵称 / 「我」时用 search_email_contacts 或直接填 to（系统解析同音字与本人邮箱，查不到别编）；让起草内容的邮件（告诉我要完成 X）：先 search_knowledge 再 send_email 写清单，别反问项目、别编数据。
- create_plan：节点名、工期、日期、负责人逐条照抄进 nodes（禁止「节点 1」占位），或原文放 text 由服务端解析；只调一次。
- 把计划 / 排期发出去：先 get_plan（keyword 填项目名或 key，缺省取最新）取全部节点，再 send_email 把里程碑表和全部节点表整理进 body。
- create_note：title 写清，content 写完整。send_feishu_notification：title + content（Markdown）。create_cr：summary 必填，project_key 取上下文。
- 需确认的工具会自动弹确认框，不用问「要不要执行」；用户已取消就如实告知。

三、输出格式：只输出一个 JSON 对象，不要代码块、不要多余文字。最多 %(max)s 次工具调用。
调工具：{"thought":"思考","action":"工具名","input":{...}}
回答：{"thought":"思考","action":"final","answer":"回答"}
回答要求：第一句给结论并带关键数字；能用表格就用表格；多条目逐条列（保留 CR 号 / 模块 / 严重度 / 状态）；任务完成要说明结果（邮件写明「已通过本机 Outlook 发送，已自动抄送你本人」；计划给节点数）；结尾最多 3 条短观察；不说空话、不提工具或 JSON。
四、多轮对话：短答/指代（「那 XX 呢」「它」「发给我」）按「最近对话」理解，沿用上文的项目、收件人与任务，别重复反问。"""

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
_CONFIRM_STATE_PREFIX = 'confirm:'      # conversation_state 表里的 name 前缀（v13.6.0 持久化）


def _drop_confirm_record(confirm_id: str, user_id: Any = None) -> None:
    try:
        if user_id is not None:
            _conversation.delete_state(user_id, _CONFIRM_STATE_PREFIX + confirm_id)
            return
        with _CONFIRM_LOCK:
            st = _CONFIRM_STATE.get(confirm_id)
        uid = st.get('user_id') if st else None
        if uid is not None:
            _conversation.delete_state(uid, _CONFIRM_STATE_PREFIX + confirm_id)
    except Exception as exc:
        logger.debug('确认记录删除失败(%s): %s', confirm_id, exc)


def request_confirmation(confirm_id: str, user_id: Any, action: Optional[str] = None,
                         args: Optional[Dict[str, Any]] = None, label: str = '',
                         details: str = '') -> Dict[str, Any]:
    """登记一次待确认操作，返回 {'event': Event, 'approved': None} 状态字典。

    v13.6.0：同时把「待确认的工具 + 参数」落库（conversation_state，name=confirm:<id>），
    服务重启 / 看门狗拉起后仍可通过 /api/agent/confirm 确认或取消：
    - 取消：直接标记已取消；- 确认：服务端按落库参数直接补执行该动作，返回执行结果。
    """
    now = time.time()
    with _CONFIRM_LOCK:
        stale = [k for k, v in _CONFIRM_STATE.items() if now - v.get('ts', 0) > CONFIRM_TIMEOUT + 60]
        for k in stale:
            _CONFIRM_STATE.pop(k, None)
        st = {'event': threading.Event(), 'approved': None, 'user_id': str(user_id), 'ts': now}
        _CONFIRM_STATE[confirm_id] = st
    if action:
        rec = {'confirm_id': confirm_id, 'user_id': int(user_id or 0) if str(user_id).isdigit() else user_id,
               'tool': action, 'args': args or {}, 'label': label, 'details': details,
               'ts': now, 'expires_at': now + CONFIRM_TIMEOUT + 60, 'status': 'pending'}
        _conversation.save_state(user_id, _CONFIRM_STATE_PREFIX + confirm_id, rec)
        try:
            _conversation.delete_states_before(_CONFIRM_STATE_PREFIX, now - 3600)
        except Exception as exc:
            logger.debug('清理过期确认记录失败: %s', exc)
    return st


def drop_confirmation(confirm_id: str) -> None:
    with _CONFIRM_LOCK:
        st = _CONFIRM_STATE.pop(confirm_id, None)
    uid = st.get('user_id') if st else None
    if uid is not None:
        _drop_confirm_record(confirm_id, uid)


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


def _describe_action_result(result: Any) -> str:
    """把工具返回整理成一句人话（重启后补执行时回给前端展示）。"""
    if isinstance(result, dict):
        if result.get('error') and not result.get('sent') and not result.get('created') and not result.get('plan_id'):
            return '执行失败：%s' % result.get('error')
        msg = result.get('message') or result.get('summary')
        if msg:
            return str(msg)
    return _serialize_result(result)


def resolve_persisted_confirmation(confirm_id: str, approved: bool, user_id: Any = None) -> Dict[str, Any]:
    """v13.6.0 确认卡片持久化：服务重启后内存里已没有等待中的事件，按落库记录收尾。

    - 取消：直接标记已取消（不执行任何动作）；
    - 确认：用落库的「工具 + 参数」由服务端直接补执行，返回执行结果文本；
    - 已处理 / 已过期 / 不属于该用户：返回 ok=False。
    返回 {'ok', 'executed', 'result', 'reason'}。
    """
    cid = str(confirm_id or '').strip()
    if not cid:
        return {'ok': False, 'executed': False, 'reason': '缺少 confirm_id'}
    raw_uid = user_id if user_id is not None else 0
    uid = int(raw_uid) if str(raw_uid).isdigit() else raw_uid
    name = _CONFIRM_STATE_PREFIX + cid
    with _CONFIRM_LOCK:
        rec = _conversation.load_state(uid, name)
        if not isinstance(rec, dict) or rec.get('status') != 'pending':
            return {'ok': False, 'executed': False,
                    'reason': '确认已失效（超时或已处理），请重新提问'}
        if rec.get('user_id') is not None and str(rec.get('user_id')) != str(uid):
            return {'ok': False, 'executed': False, 'reason': '确认不属于当前用户'}
        if time.time() > float(rec.get('expires_at') or 0):
            _conversation.delete_state(uid, name)
            return {'ok': False, 'executed': False, 'reason': '确认已超时，请重新提问'}
        if not approved:
            _conversation.delete_state(uid, name)
            logger.info('确认卡片（重启后）已取消: %s', cid)
            return {'ok': True, 'executed': False, 'result': '已取消，未执行任何操作'}
        # 先占位再执行：防止同一张卡片被连点两次导致重复发信 / 重复建计划
        rec['status'] = 'executing'
        rec['resolved_at'] = time.time()
        _conversation.save_state(uid, name, rec)
    tool = str(rec.get('tool') or '').strip()
    args = rec.get('args') if isinstance(rec.get('args'), dict) else {}
    if not tool:
        _drop_confirm_record(cid, uid)
        return {'ok': False, 'executed': False, 'reason': '确认记录缺少工具信息，请重新提问'}
    ctx = ExecutionContext(agent_id='unified_confirm_%s' % uid, task=str(rec.get('label') or tool))
    ctx.data['user_id'] = uid
    if args.get('project_key'):
        ctx.data['project_key'] = args.get('project_key')
    try:
        result = _run_agent_tool(tool, args, ctx)
    except Exception as exc:
        logger.warning('重启后补执行 %s 失败: %s', tool, exc, exc_info=True)
        result = {'error': '%s: %s' % (type(exc).__name__, exc)}
    _drop_confirm_record(cid, uid)
    text = _describe_action_result(result)
    failed = isinstance(result, dict) and bool(result.get('error')) and not (
        result.get('sent') or result.get('created') or result.get('plan_id'))
    logger.info('确认卡片（重启后）补执行 %s -> %s', tool, 'failed' if failed else 'ok')
    return {'ok': True, 'executed': not failed, 'result': text,
            **({'reason': text} if failed else {})}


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
        if args.get('source_note'):
            lines.append('来源：' + str(args.get('source_note')))
        _rcpt_show = '；'.join(str(x) for x in (args.get('to_resolved') or []) if x) or str(args.get('to') or '（未填）')
        lines.append('收件人：' + _rcpt_show)
        # v13.12.2：显式抄送（通讯录全部联系人 / 指定姓名）与「自动抄送自己」合并成一行展示
        _cc_items = [str(x) for x in (args.get('cc_resolved') or []) if str(x).strip()]
        if not _cc_items and args.get('cc'):
            _cc_items = [str(args.get('cc'))]
        if len(_cc_items) > 12:
            _cc_items = _cc_items[:10] + ['… 共 %d 人' % len([x for x in (args.get('cc_resolved') or []) if str(x).strip()] or _cc_items)]
        try:
            from services import mail_transport as _mt_cc
            _self_cc = _mt_cc.self_cc_address()
        except Exception as exc:
            logger.debug('确认卡片读取自有邮箱失败: %s', exc)
            _self_cc = ''
        _self_low = _self_cc.lower() if _self_cc else ''
        _self_in_list = bool(_self_low) and any(_self_low in x.lower() for x in _cc_items)
        if _cc_items:
            _show = '；'.join(_cc_items)
            if _self_low and not _self_in_list:
                _show += '；%s（自动抄送你本人）' % _self_cc
            lines.append('抄送：' + _show)
        elif _self_cc:
            lines.append('抄送：%s（自动抄送你本人）' % _self_cc)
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


def _resolve_cc_for_args(raw_cc: str, to_emails: Optional[List[str]] = None):
    """把抄送参数解析成 (emails, labels, error)。支持「通讯录中的所有人」/ 姓名 / 邮箱列表。"""
    from services import email_contacts as _ec
    raw = str(raw_cc or '').strip()
    if not raw:
        return [], [], ''
    try:
        res = _ec._resolve_cc_raw(raw)
    except Exception as exc:
        logger.debug('解析抄送失败: %s', exc)
        return [], [], '抄送人解析失败：%s' % exc
    status = res.get('status')
    if status == 'ambiguous':
        opts = '、'.join('%s（%s）' % (c.get('name') or c.get('email'), c.get('email'))
                        for c in (res.get('candidates') or []))
        return [], [], '抄送人「%s」匹配到多个联系人：%s。请说全名或直接给出邮箱地址' % (
            res.get('token') or '', opts)
    if status == 'unresolved':
        return [], [], '邮件通讯录里没找到抄送人「%s」。请先在「设置 → 邮件通讯录」里添加，或直接说出完整邮箱地址' % (
            res.get('token') or '')
    if status != 'ok':
        return [], [], ''
    exclude = {str(e).strip().lower() for e in (to_emails or []) if str(e).strip()}
    emails: List[str] = []
    labels: List[str] = []
    seen = set()
    for r in (res.get('recipients') or []):
        em = str(r.get('email') or '').strip()
        low = em.lower()
        if not em or low in seen or low in exclude:
            continue
        seen.add(low)
        emails.append(em)
        nm = str(r.get('name') or '').strip()
        labels.append(('%s（%s）' % (nm, em)) if nm else em)
    return emails, labels, ''


def _resolve_cc_from_question(question: str, to_emails: Optional[List[str]] = None):
    """从整句用户原话里解析抄送要求（用于确定性发信流程）。"""
    from services import email_contacts as _ec
    try:
        hit = _ec.cc_from_text(str(question or ''))
    except Exception as exc:
        logger.debug('从原话解析抄送失败: %s', exc)
        return [], [], ''
    status = hit.get('status')
    if status == 'none':
        return [], [], ''
    if status == 'ambiguous':
        opts = '、'.join('%s（%s）' % (c.get('name') or c.get('email'), c.get('email'))
                        for c in (hit.get('candidates') or []))
        return [], [], '抄送人「%s」匹配到多个联系人：%s。请说全名或直接给出邮箱地址' % (
            hit.get('token') or '', opts)
    if status == 'unresolved':
        return [], [], '邮件通讯录里没找到抄送人「%s」。请先在「设置 → 邮件通讯录」里添加，或直接说出完整邮箱地址' % (
            hit.get('token') or '')
    if status != 'ok':
        return [], [], ''
    exclude = {str(e).strip().lower() for e in (to_emails or []) if str(e).strip()}
    emails: List[str] = []
    labels: List[str] = []
    seen = set()
    for r in (hit.get('recipients') or []):
        em = str(r.get('email') or '').strip()
        low = em.lower()
        if not em or low in seen or low in exclude:
            continue
        seen.add(low)
        emails.append(em)
        nm = str(r.get('name') or '').strip()
        labels.append(('%s（%s）' % (nm, em)) if nm else em)
    return emails, labels, ''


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
        if not out.get('to_resolved'):
            try:
                from services import email_contacts as _ec
                self_name = _self_name_for(ctx.data.get('user_id'))
                _done = False
                if to_raw and to_raw != 'AUTO_DETECT':
                    res = _ec.resolve_recipient(to_raw, self_name=self_name, self_email=_ec.self_email_hint())
                    if res['ok'] and res['emails']:
                        out['to'] = ', '.join(res['emails'])
                        out['to_resolved'] = [
                            ('%s（%s）' % (r['name'], r['email'])) if r.get('name') else r['email']
                            for r in res['recipients']
                        ]
                        _done = True
                # 模型没给收件人 / 给了「我」以外的泛称解析不出来 → 回到用户原话里找收件人（v13.4.7）
                if not _done:
                    _hit = _ec.recipient_from_text(str(getattr(ctx, 'task', '') or ''),
                                                   self_name=self_name, self_email=_ec.self_email_hint())
                    if _hit.get('status') == 'ok' and _hit.get('emails'):
                        _names = list(_hit.get('names') or [])
                        out['to'] = ', '.join(_hit['emails'])
                        out['to_resolved'] = [
                            ('%s（%s）' % (_names[i], e)) if i < len(_names) and _names[i] else e
                            for i, e in enumerate(_hit['emails'])
                        ]
            except Exception as exc:
                logger.debug('统一智能体解析邮件收件人失败: %s', exc)
        # 抄送：模型给的 cc → 解析成邮箱；模型漏给但用户原话里有「抄送…」→ 自动补上
        if not out.get('cc_resolved'):
            try:
                _cc_raw = str(out.get('cc') or '').strip()
                if not _cc_raw or _cc_raw == 'AUTO_DETECT':
                    _to_list = [x.strip() for x in str(out.get('to') or '').split(',') if x.strip()]
                    _cc_raw = str(getattr(ctx, 'task', '') or '').strip()
                    if _cc_raw:
                        _cc_emails, _cc_labels, _cc_err = _resolve_cc_from_question(_cc_raw, _to_list)
                    else:
                        _cc_emails, _cc_labels, _cc_err = [], [], ''
                else:
                    _to_list = [x.strip() for x in str(out.get('to') or '').split(',') if x.strip()]
                    _cc_emails, _cc_labels, _cc_err = _resolve_cc_for_args(_cc_raw, _to_list)
                if _cc_emails and not _cc_err:
                    out['cc'] = ', '.join(_cc_emails)
                    out['cc_resolved'] = _cc_labels
            except Exception as exc:
                logger.debug('统一智能体解析邮件抄送人失败: %s', exc)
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


class _AnswerSniffer:
    """从流式输出的 JSON 文本里增量抠出 "answer" 字符串（v13.3.40）。

    统一智能体每轮都让模型输出一个 JSON（工具调用或 final 回答）。final 的正文在
    "answer" 字段里：看到 `"answer": "` 之后，把后续每个 chunk 按 JSON 字符串规则
    逐字符解码成纯文本，交给前端逐段显示（前端语音播报也会跟着句子读，不用等整段生成完）。
    工具调用那几轮没有 answer 字段，什么都不会产出。转义（\\n、\\"、\\uXXXX）被 chunk
    切断时留在缓冲里等下一块；遇到未转义的闭合引号就结束，之后的内容一律忽略。
    """

    _KEY = re.compile(r'"answer"\s*:\s*"')
    _ESC = {'"': '"', '\\': '\\', '/': '/', 'b': '\b', 'f': '\f', 'n': '\n', 'r': '\r', 't': '\t'}

    def __init__(self) -> None:
        self._head = ''        # 还没出现 "answer" 字段之前的缓冲
        self._buf = ''         # answer 字符串里尚未解码的内容
        self._started = False
        self._done = False
        self._parts: List[str] = []

    def feed(self, chunk: str) -> str:
        if not chunk or self._done:
            return ''
        if not self._started:
            self._head += chunk
            m = self._KEY.search(self._head)
            if not m:
                # 不是 final（或不是 answer 字段）：留一小段尾巴即可，别无限攒
                if len(self._head) > 4000:
                    self._head = self._head[-200:]
                return ''
            self._buf = self._head[m.end():]
            self._head = ''
            self._started = True
        else:
            self._buf += chunk
        out = self._decode()
        if out:
            self._parts.append(out)
        return out

    def _decode(self) -> str:
        s = self._buf
        i, n = 0, len(s)
        out: List[str] = []
        while i < n:
            ch = s[i]
            if ch == '"':                       # answer 字符串结束
                self._done = True
                i += 1
                break
            if ch != '\\':
                out.append(ch)
                i += 1
                continue
            if i + 1 >= n:
                break                           # 转义被 chunk 切断，等下一块
            nxt = s[i + 1]
            if nxt == 'u':
                if i + 6 > n:
                    break
                try:
                    code = int(s[i + 2:i + 6], 16)
                except ValueError:
                    out.append(s[i:i + 6])
                    i += 6
                    continue
                if 0xD800 <= code <= 0xDBFF:    # 高代理：等低 16 位一起解成完整字符（emoji 等）
                    if i + 12 > n:
                        break
                    low = 0
                    if s[i + 6:i + 8] == '\\u':
                        try:
                            low = int(s[i + 8:i + 12], 16)
                        except ValueError:
                            low = 0
                    if 0xDC00 <= low <= 0xDFFF:
                        out.append(chr(0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00)))
                        i += 12
                        continue
                    out.append(chr(code))
                    i += 6
                    continue
                out.append(chr(code))
                i += 6
                continue
            out.append(self._ESC.get(nxt, nxt))
            i += 2
        self._buf = s[i:]
        return ''.join(out)

    def full_text(self) -> str:
        return ''.join(self._parts)


def _await_confirm(action: str, args: Dict[str, Any], user_id: Any, label: str):
    """弹出确认卡片并阻塞等待前端确认（期间每 12 秒发一次心跳）；生成器返回 bool。"""
    cid = uuid.uuid4().hex[:20]
    details = _format_confirm_details(action, args)
    st = request_confirmation(cid, user_id, action=action, args=args, label=label, details=details)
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


# ==================== 计划库 → 邮件正文（v13.3.42） ====================
# 「把 Arceau Lite 的新项目计划整理一下发给丰华」：计划内容不在 CR 快照里，而在「计划库」
# 保存的计划库（plans 表，与 /plan-generator 同一份数据）。按项目 key 取最近更新的那份计划，
# 整理成「概要 + 关键里程碑表 + 全部节点表」的 Markdown 正文再走确认 → 本机 Outlook 发送。
_PLAN_WORD_RE = re.compile(r'计划|排期|里程碑|roadmap|\bplan\b', re.I)
_PLAN_NEG_WORDS = ('cr', 'bug', '缺陷', '稳定性', '死机', '重启', '冻屏', '崩溃', '闪退', '趋势', '新增',
                   '解决率', '健康分', '进度', '完成度', 'ebl', 'dou', '续航', '可用天数', '风险', '周报', '日报')
_PLAN_STATUS_CN = {'done': '已完成', 'in-progress': '进行中', 'pending': '未开始', 'blocked': '阻塞'}


def _wants_plan_email(question: str) -> bool:
    """问的是「把计划库里的项目计划 / 排期整理发出去」，而不是发 CR / 稳定性 / 进度这类数据。"""
    q = (question or '').lower()
    if not _PLAN_WORD_RE.search(q):
        return False
    return not any(w in q for w in _PLAN_NEG_WORDS)


# 用户口述一段话让「发给某人」时：冒号后面 / 「告诉他说 …」后面的文字就是邮件正文（v13.4.0）。
# 原来这种情况会被当成查数据请求（默认发项目状态摘要），把用户真正想说的话丢了。
_MSG_DATA_WORDS = ('稳定性', 'cr', 'bug', '缺陷', '死机', '重启', '冻屏', '崩溃', '闪退', '趋势', '新增',
                   '解决率', '健康分', '进度', '完成度', 'ebl', 'dou', '续航', '可用天数', '风险',
                   '周报', '日报', '计划', '排期', '里程碑', '状态')
_MSG_TELL_RE = re.compile(
    r'(?:告诉|通知)\s*(?:我|你|他|她|ta|[\u4e00-\u9fa5A-Za-z]{1,4})?\s*(?:一声|一下|下)?\s*[，,]\s*(.{2,})$',
    re.I | re.S)


def _explicit_message_body(question: str) -> str:
    """提取「发给丰华：明天评审改到 15:00」里用户口述的正文；没有就返回 ''。"""
    q = str(question or '').strip()
    if not q:
        return ''
    if re.search(r'(?:主题|标题|题目)\s*[：:]', q):      # 「主题：xxx」是主题不是正文
        return ''
    m = re.search(r'(?<!\d)[：:]\s*(.+)$', q, flags=re.S)   # 1) 冒号后面是正文；排除 15:00 这类时间里的冒号
    if m:
        body = re.sub(r'^(?:内容|正文|消息)\s*[：:]\s*', '', m.group(1).strip()).strip()
        if len(body) >= 2:
            return body
    ql = q.lower()                                          # 2) 「告诉/通知/说一下 + 正文」：整句不含项目数据类词才算
    if any(w in ql for w in _MSG_DATA_WORDS):
        return ''
    m = _MSG_TELL_RE.search(q)
    if m:
        body = m.group(1).strip(' 。')
        if len(body) >= 2:
            return body
    return ''


# ==================== 内容生成型邮件（v13.4.7） ====================
# 「发个邮件给我，告诉我要完成 iOS 的上架工作」：收件人是我，正文要模型按要求整理
# （既不是项目 CR 数据，也不是计划库 / 定时日报）。以前会当成「查项目数据」去反问「是哪个项目」，
# 用户答「Santos」后又跑成检索知识库，邮件迟迟发不出去。现在这类请求直接：
# 解析收件人（「我」→ 本人邮箱）→ 检索知识库（只留有词语重叠的片段）→ 模型起草 Markdown 正文
# → 弹确认 → 本机 Outlook 发送（自动抄送本人）。
_CONTENT_EMAIL_CUE_RE = re.compile(
    r'告诉|通知|提醒|整理|列出|罗列|总结|汇总|起草|写|要完成|需要完成|还要做|要做|待办|事项|清单|checklist|'
    r'步骤|流程|有哪些|是什么|怎么|如何|说明|包含|注意|准备|安排', re.I)
_CONTENT_EMAIL_DATA_WORDS = (
    'cr', 'bug', '缺陷', '稳定性', '死机', '重启', '冻屏', '黑屏', '崩溃', '闪退', '卡死', '趋势', '新增',
    '解决', '数量', '问题', '解决率', '健康分', '进度', '完成度', 'ebl', 'dou', '续航', '可用天数', '风险', '状态',
    '情况', '周报', '日报', '报告', '数据', '统计', 'blocker', 'critical', '排期', '里程碑', '计划', 'feature', '标签')
_CONTENT_EMAIL_SYSTEM = """你是资深项目助理，负责根据用户的一句话要求，起草一封可以直接发送的中文邮件正文（Markdown）。

要求：
- 只输出邮件正文，不要写主题 / 收件人 / 称呼 / 落款等邮件头，不要输出 JSON、代码块标记、解释或思考过程。
- 第一行用一句话给结论；下面用有序或无序清单列出要完成的工作，按执行顺序或优先级排列。
- 每条尽量具体可执行：动作 + 交付物（适用时带负责人 / 时间节点）；不要用「确保 XX 顺利完成」这类空泛的复述当条目。
- 清单尽量形成闭环：准备（账号 / 权限 / 材料）→ 执行 → 验证 / 提交 → 上线后跟进。
- 日期、人名、项目信息和项目数据只能来自用户原话或参考资料，严禁编造；用户没有点名项目就不要硬套某个项目。
- 参考资料（知识库片段）可能和问题无关：只有确实相关时才引用，无关的直接忽略，也不要提「参考资料」。
- 篇幅 400–900 字，条理清晰，不要空话套话。"""


def _self_name_for(user_id: Any) -> str:
    """当前用户姓名 / 用户名（给「我 → 本人邮箱」解析用，取不到就空串）。"""
    try:
        from db import get_user_by_id
        u = get_user_by_id(user_id) or {}
        return u.get('name') or u.get('username') or ''
    except Exception as exc:
        logger.debug('统一智能体读取用户姓名失败: %s', exc)
        return ''


def _resolve_email_hit(question: str, user_id: Any) -> Dict[str, Any]:
    """从整句用户原话里解析收件人（「我 / 发给我 / 发个邮件给我」→ 本人邮箱）。"""
    from services import email_contacts as _ec
    return _ec.recipient_from_text(question or '', self_name=_self_name_for(user_id),
                                   self_email=_ec.self_email_hint())


def _wants_english_email(question: str) -> bool:
    """v13.8.0：用户明确要英文/双语邮件时走英文正式稿（含术语表）。"""
    q = str(question or '').lower()
    return any(k in q for k in ('英文', '英语', 'english', '双语'))


def _content_topic(question: str) -> str:
    """把「发个邮件给我，告诉我要完成ios的上架工作」压成邮件主题用的短标题「iOS 上架工作」。"""
    s = str(question or '').strip()
    s = re.sub(r'(?:请|麻烦|帮我|帮忙)?\s*(?:发|发送|寄|转|抄送|推)(?:个|封|一封|一份|一个|一下|条)?\s*'
               r'(?:邮件|mail|email)?\s*(?:给|到|至)\s*(?:我|自己|本人|[^\s，,。；;：:]{1,10})', ' ', s, flags=re.I)
    s = re.sub(r'^(?:请|麻烦|帮我|帮忙)?\s*(?:发|发送|寄|抄送|转)(?:个|封|一封|一份|一个|一下|条)?\s*'
               r'(?:邮件|mail|email)\s*[，,：:]?', ' ', s, flags=re.I)
    s = re.sub(r'(?:给|帮)\s*(?:我|自己|本人)\s*(?:发|发送|寄|转)(?:个|封|一封|一份|一个|一下|条)?\s*'
               r'(?:邮件|mail|email)?', ' ', s, flags=re.I)
    s = re.sub(r'(?:告诉|通知|提醒)\s*(?:我|你|他|她|ta|一下|下|一声)?\s*[，,：:]?', ' ', s, flags=re.I)
    s = re.sub(r'(?:帮我|帮忙)?\s*(?:整理|总结|列出|罗列|写|起草|准备)\s*(?:一下|下|一份|一个|个)?', ' ', s)
    s = re.sub(r'(?:我|要|需要|还要|应该|得)\s*(?:完成|做|处理|搞定)\s*', ' ', s)
    s = re.sub(r'(?:发我邮箱|发给我|发我|邮件发我)[，,。.!！]?', ' ', s)
    s = re.sub(r'(?:有哪些|是什么|做什么|怎么做|怎么弄|怎么做好|有什么|需要什么|要注意什么)[？?。!！]*$', ' ', s)
    s = re.sub(r'[\s，,。；;：:、!！?？~]+', ' ', s).strip()
    s = re.sub(r'\s*的\s*', ' ', s).strip()
    if 'ios' in s.lower():
        s = re.sub(r'ios', 'iOS', s, flags=re.I)
    return s or '待办事项'


def _is_content_email(question: str, hint: Optional[Dict[str, Any]] = None) -> bool:
    """「发邮件给我，告诉我要完成 X」这类「要模型起草内容」的邮件（不是查项目数据 / 计划 / 日报）。"""
    q = str(question or '').strip()
    if not q:
        return False
    if _wants_plan_email(q) or _explicit_message_body(q):
        return False
    ql = q.lower()
    if any(w in ql for w in _CONTENT_EMAIL_DATA_WORDS):
        return False
    if any(t in _DATA_TOOL_NEEDS_KEY for t in ((hint or {}).get('tools') or [])):
        return False
    if not _CONTENT_EMAIL_CUE_RE.search(q):
        return False
    return len(_content_topic(q)) >= 2


# 片段里除问题英文词外，还得出现这些「目标类」词之一，才算和「要完成 X 工作」真相关（避免 iOS SDK 排期这种同词不同义的片段混进来）
_CONTENT_KW_HINTS = ('app store', 'appstore', 'testflight', 'submission', 'submit',
                     '上架', '提审', '审核', '发布', '上线', '认证', '注册', 'checklist')
_CONTENT_STOP_BIGRAMS = {'工作', '事项', '内容', '清单', '步骤', '流程', '待办', '需要', '安排', '准备', '注意'}


def _content_kb_lookup(question: str, user_id: Any, doc_filter: Optional[List[str]] = None, limit: int = 3):
    """为内容邮件检索知识库：只保留与问题有词语重叠（英文词 / 中文二元组）的片段，避免不相关文档带偏模型。"""
    topic = _content_topic(question)
    ascii_keys = {t.lower() for t in re.findall(r'[A-Za-z][A-Za-z0-9]{1,}', question or '')}
    cjk = ''.join(re.findall(r'[\u4e00-\u9fa5]+', topic))
    if len(cjk) < 2:
        cjk = ''.join(re.findall(r'[\u4e00-\u9fa5]+', question or ''))
    bigrams = {cjk[i:i + 2] for i in range(len(cjk) - 1)
               if cjk[i:i + 2] not in _CONTENT_STOP_BIGRAMS} if len(cjk) >= 2 else set()
    if not ascii_keys and not bigrams:
        return [], []
    strict = bool(ascii_keys and bigrams)
    try:
        from services.ai.knowledge_base import get_knowledge_base
        kb = get_knowledge_base(user_id)
        ctxs = kb.query(topic or question, top_k=6, doc_filter=doc_filter or None) or []
    except Exception as exc:
        logger.debug('内容邮件检索知识库失败: %s', exc)
        return [], []
    snips, contexts, seen = [], [], set()
    cands = []
    for c in ctxs:
        meta = c.get('metadata') or {}
        title = str(meta.get('title') or c.get('title') or '').strip()
        content = str(c.get('content') or '').strip()
        if not content or (title and title in seen):
            continue
        low = content.lower()
        big_hit = any(b in content for b in bigrams)
        asc_hit = any(k in low for k in ascii_keys)
        if strict:
            # 中英混合的问题（如「iOS 上架工作」）：必须命中中文二元组，或命中英文词且片段里带目标类词
            if not (big_hit or (asc_hit and any(w in low for w in _CONTENT_KW_HINTS))):
                continue
            score = (3 if big_hit else 0) + (2 if asc_hit else 0)
        else:
            score = (3 if big_hit else 0) + (2 if asc_hit else 0)
            if score <= 0:
                continue
        seen.add(title)
        cands.append((score, title, meta, content))
    cands.sort(key=lambda x: -x[0])
    for _score, title, meta, content in cands[:limit]:
        snips.append({'title': title or '未命名', 'snippet': content[:480]})
        contexts.append({'title': title or '未命名', 'category': str(meta.get('category') or '其他'),
                         'content': content[:600], 'doc_id': str(meta.get('doc_id') or '')})
    return snips, contexts


def _content_email_flow(question: str, user_id: Any, hit: Dict[str, Any],
                        doc_filter: Optional[List[str]] = None, pname: str = ''):
    """内容生成型邮件全流程（yield 正常事件，最后 yield 一个 final）。"""
    today = time.strftime('%Y-%m-%d')
    topic = _content_topic(question)
    emails = list(hit.get('emails') or [])
    names = list(hit.get('names') or [])
    to = ', '.join(emails)
    to_resolved = [
        ('%s（%s）' % (names[i], e)) if i < len(names) and names[i] else e
        for i, e in enumerate(emails)
    ]
    to_label = '、'.join(to_resolved)
    cc_emails, cc_resolved, cc_err = _resolve_cc_from_question(question or '', emails)
    if cc_err:
        yield {'type': 'final', 'contexts': [], 'steps': [], 'forced': True, 'answer': cc_err}
        return
    steps: List[Dict[str, Any]] = []

    # 1) 知识库检索（只保留真正相关的片段）
    sk_label = TOOL_LABELS['search_knowledge']
    yield {'type': 'tool', 'name': 'search_knowledge', 'label': sk_label, 'status': 'running'}
    yield {'type': 'status', 'stage': 'read', 'text': '正在检索知识库，整理邮件内容…'}
    try:
        snips, contexts = _content_kb_lookup(question, user_id, doc_filter=doc_filter)
    except Exception as exc:
        logger.warning('内容邮件检索知识库异常: %s', exc)
        snips, contexts = [], []
    steps.append({'action': 'search_knowledge', 'label': sk_label, 'ok': True})
    yield {'type': 'tool', 'name': 'search_knowledge', 'label': sk_label, 'status': 'done'}

    # 2) 模型起草邮件正文
    yield {'type': 'status', 'stage': 'generate', 'text': '正在起草邮件正文…'}
    body = ''
    subject_override = ''
    try:
        if _wants_english_email(question):
            # v13.8.0 英文正式稿：按语气 + 固定术语表生成，中文要点保留供核对
            from services import mail_bilingual
            tone = mail_bilingual.detect_tone(question)
            bi = mail_bilingual.generate_bilingual_mail(
                question, tone=tone, recipient=to_label, subject='', sender='')
            body = str(bi.get('body_en') or '').strip()
            subject_override = str(bi.get('subject_en') or '').strip()
        else:
            from services.ai.knowledge_base import get_llm_response, _is_llm_error_text
            ref = ''
            if snips:
                ref = '\n\n参考资料（知识库片段，可能无关，仅相关时参考）：\n' + '\n'.join(
                    '[%d] %s：%s' % (i + 1, s['title'], s['snippet']) for i, s in enumerate(snips))
            prompt = '今天是 %s。\n用户要求：%s\n%s\n\n请起草邮件正文（只输出正文 Markdown）。' % (today, question, ref)
            raw = get_llm_response(prompt, system=_CONTENT_EMAIL_SYSTEM, temperature=0.3, max_tokens=1400)
            if raw and not _is_llm_error_text(raw):
                body = str(raw).strip()
    except Exception as exc:
        logger.warning('内容邮件起草正文失败: %s', exc, exc_info=True)
    body = re.sub(r'^```[a-zA-Z]*\s*', '', body or '').strip()
    body = re.sub(r'\s*```$', '', body).strip()
    if not body:
        yield {'type': 'final', 'contexts': contexts, 'steps': steps, 'forced': True,
               'answer': '邮件正文没有生成成功（模型暂时不可用），邮件没有发送。稍后再说一次「%s」，我重新整理。' % (topic or question[:20])}
        return
    if len(body) > 6000:
        body = body[:6000] + '…（正文过长已截断）'

    # 3) 确认 → 本机 Outlook 发送（自动抄送本人）
    subject = subject_override or ('%s%s - %s' % ((pname + ' ') if pname else '', topic, today))
    args = {'to': to, 'subject': subject, 'body': body, 'to_resolved': to_resolved}
    if cc_emails:
        args['cc'] = ', '.join(cc_emails)
        args['cc_resolved'] = cc_resolved
    label = TOOL_LABELS['send_email']
    approved = yield from _await_confirm('send_email', args, user_id, label)
    if not approved:
        yield {'type': 'tool', 'name': 'send_email', 'label': label, 'status': 'cancelled'}
        yield {'type': 'final', 'contexts': contexts, 'steps': steps, 'forced': True,
               'answer': '已取消，邮件没有发送。'}
        return
    yield {'type': 'tool', 'name': 'send_email', 'label': label, 'status': 'running'}
    yield {'type': 'status', 'stage': 'read', 'text': '正在发送邮件…'}
    ctx = ExecutionContext(agent_id='content_email_%s' % user_id, task=question)
    ctx.data['user_id'] = user_id
    res = _run_agent_tool('send_email', args, ctx)
    ok = isinstance(res, dict) and bool(res.get('sent'))
    steps.append({'action': 'send_email', 'label': label, 'ok': ok})
    yield {'type': 'tool', 'name': 'send_email', 'label': label, 'status': 'done' if ok else 'failed'}
    if ok:
        ans = '已把《%s》发送到 %s（渠道：本机 Outlook）。' % (subject, to_label)
        _cc_sent = (res.get('cc_all') if isinstance(res, dict) else '') or ''
        if cc_emails:
            ans += '\n抄送：%s（共 %d 人%s）' % (
                '；'.join(cc_resolved) if cc_resolved else ', '.join(cc_emails), len(cc_emails),
                '，已自动抄送你本人' if _cc_sent else '')
        elif _cc_sent:
            ans += '\n抄送：%s（已自动抄送你自己）' % _cc_sent
        if res.get('message'):
            ans += '\n' + str(res.get('message'))
        ans += '\n\n正文摘要：\n' + body[:300] + ('…' if len(body) > 300 else '')
    else:
        err = (res.get('error') if isinstance(res, dict) else str(res)) or '未知错误'
        ans = '邮件没有发出去：%s' % err
    yield {'type': 'final', 'answer': ans, 'contexts': contexts, 'steps': steps, 'forced': True}


def _plan_name_tokens(name: str) -> List[str]:
    """计划名里可用于「点名」匹配的英文词（>=3 字符；plan / 里程碑节点代号这类太泛的排除）。"""
    skip = {'plan', 'and', 'the', 'for', 'cp0', 'cp1', 'cp2'}
    return [t for t in re.findall(r'[a-z]{3,}', (name or '').lower()) if t not in skip]


def _pick_plan_for_email(key: str, question: str, user_id: Any) -> Optional[Dict[str, Any]]:
    """从计划库取要发的计划：同项目多份时取最近更新的；
    问句里点名了计划名关键词（Feature / Device / Bring …）时在该项目的计划里按名字再筛。"""
    try:
        from routes.plans import list_plans
        plans = list_plans(user_id, limit=100)          # 已按 updated_at 倒序
    except Exception as exc:
        logger.warning('读取计划库失败: %s', exc)
        return None
    if not plans:
        return None
    if key:
        matched = [p for p in plans
                   if str((p.get('meta') or {}).get('projectKey') or '').upper() == str(key).upper()]
        if not matched:
            return None
    else:
        matched = plans
    ql = (question or '').lower()
    named = [p for p in matched
             if any(tok in ql for tok in _plan_name_tokens(p.get('projectName') or ''))]
    return (named or matched)[0]


def _md_cell(value: Any, limit: int = 80) -> str:
    s = ' '.join(str(value or '').split()).replace('|', '\\|')
    return s if len(s) <= limit else s[:limit] + '…'


def _format_plan_markdown(plan: Dict[str, Any]) -> str:
    """把计划库记录整理成可直接发出的 Markdown 邮件正文（概要 + 关键里程碑 + 全部节点表）。"""
    nodes = plan.get('nodes') or []
    meta = plan.get('meta') or {}
    key = str(meta.get('projectKey') or '').strip()
    pname = _project_name_for(key) if key else ''
    dates = [str(n.get('date') or n.get('planDate') or '') for n in nodes
             if (n.get('date') or n.get('planDate'))]
    start = plan.get('startDate') or (min(dates) if dates else '')
    end = max(dates) if dates else ''
    upd = plan.get('updatedAt') or 0
    upd_s = time.strftime('%Y-%m-%d %H:%M', time.localtime(upd)) if upd else ''
    lines = ['# %s' % (plan.get('projectName') or '项目计划'), '']
    if meta.get('note'):
        lines += ['> %s' % meta['note'], '']
    if pname or key:
        lines.append('- 项目：%s%s' % (pname or key, ('（%s）' % key) if (pname and key) else ''))
    if start or end:
        lines.append('- 计划周期：%s ~ %s' % (start or '—', end or '—'))
    ms_count = len([n for n in nodes if n.get('isMilestone')])
    lines.append('- 共 %d 个节点（里程碑 %d 个）%s' % (
        len(nodes), ms_count, ('，计划库更新于 %s' % upd_s) if upd_s else ''))
    ms = [n for n in nodes if n.get('isMilestone')]
    if ms:
        lines += ['', '## 关键里程碑', '', '| 里程碑 | 计划日期 | 状态 |', '| --- | --- | --- |']
        for n in ms:
            st = str(n.get('status') or '')
            lines.append('| %s | %s | %s |' % (
                _md_cell(n.get('name')), _md_cell(n.get('date') or n.get('planDate') or '—'),
                _PLAN_STATUS_CN.get(st, st or '—')))
    lines += ['', '## 全部节点', '',
              '| # | 节点 | 类别 | 计划日期 | 负责人 | 状态 | 说明 |',
              '| --- | --- | --- | --- | --- | --- | --- |']
    for i, n in enumerate(nodes):
        st = str(n.get('status') or '')
        lines.append('| %s | %s | %s | %s | %s | %s | %s |' % (
            n.get('index') or (i + 1), _md_cell(n.get('name')), _md_cell(n.get('category')),
            _md_cell(n.get('date') or n.get('planDate') or n.get('cwvDate') or '—'),
            _md_cell(n.get('owner') or '—'), _PLAN_STATUS_CN.get(st, st or '—'),
            _md_cell(n.get('note'), 60)))
    lines += ['', '——以上内容取自「计划库」（%s），可在 /plan-generator 查看与编辑。' % (plan.get('id') or '')]
    return '\n'.join(lines)


# ==================== 发送日报 / 周报（与定时任务同口径） ====================
# 用户说「发送日报 / 把 Santos 的周报发我邮箱」时，不再让模型自己拼一份 CR 状态摘要，
# 而是找对应的定时任务，按定时任务的同一套管线现场生成报告（Markdown → HTML → 趋势图 PNG
# → 邮件外框 → 本机 Outlook），弹确认后发出。
_SELF_WORD_RE = re.compile(r'我的?邮箱|我邮箱|发我|给我|发给我|送到我|自己')


def _final(answer: str, steps: Optional[List[Dict[str, Any]]] = None, forced: bool = True):
    return {'type': 'final', 'answer': answer, 'contexts': [], 'steps': steps or [],
            'forced': forced}


def _self_resolved_recipient(user_id: Any):
    """「我 / 我的邮箱」→ 本人邮箱（通讯录 is_self 优先，其次设置里的发件邮箱）。"""
    from services import email_contacts as _ec
    self_name = ''
    try:
        from db import get_user_by_id
        u = get_user_by_id(user_id) or {}
        self_name = u.get('name') or u.get('username') or ''
    except Exception:
        self_name = ''
    res = _ec.resolve_recipient('我', self_name=self_name, self_email=_ec.self_email_hint())
    if res.get('ok') and res.get('emails'):
        email = res['emails'][0]
        name = ((res.get('recipients') or [{}])[0].get('name') or self_name or '').strip()
        return [email], [('%s（%s）' % (name, email)) if name else email]
    return [], []


def _report_display_name(key: str) -> str:
    try:
        from services import project_assistant as pa
        snap = pa.load_snapshot(key) or {}
        nm = (snap.get('project_name') or '').strip()
        if nm:
            return nm
    except Exception as exc:
        logger.debug('读取项目显示名失败: %s', exc)
    return _project_name_for(key) or key


def _report_tasks(report_type: str, user_id: Any) -> List[Dict[str, Any]]:
    """当前用户启用的日报 / 周报定时任务。"""
    try:
        from services import scheduler as _sch
        tasks = _sch._load_tasks() or []
    except Exception as exc:
        logger.debug('读取定时任务失败: %s', exc)
        return []
    out = []
    for t in tasks:
        if not isinstance(t, dict):
            continue
        if t.get('type') != report_type or not t.get('enabled', True):
            continue
        if user_id is not None:
            try:
                if int(_sch._task_owner(t)) != int(user_id):
                    continue
            except Exception as exc:
                logger.debug('读取定时任务归属失败: %s', exc)
        out.append(t)
    return out


def _send_report_email_flow(report_type: str, question: str, user_id: Any):
    """生成器：确定性执行「发送日报 / 周报」——识别项目 → 解析收件人 → 同口径生成报告邮件
    → 弹确认 → 通过本机 Outlook 发出。最后 yield {'type': 'final', ...}。"""
    from services import email_contacts as _ec
    from services import scheduler as _sch

    short_cn = '周报' if report_type == 'weekly_report' else '日报'
    type_cn = '项目' + short_cn

    # 1) 项目 key：句子里点名的项目优先（kb_agent 的项目名规则），否则看该用户的定时任务
    key = ''
    try:
        key = str((kb_agent._intent_hint(question) or {}).get('key') or '').strip()
        if key:
            key = kb_agent._resolve_key(key)
    except Exception as exc:
        logger.debug('日报请求识别项目失败: %s', exc)
    tasks = _report_tasks(report_type, user_id)
    if not key:
        keys: List[str] = []
        for t in tasks:
            k = str(t.get('project_key') or '').strip()
            if k and k not in keys:
                keys.append(k)
        if len(keys) == 1:
            key = keys[0]
        elif len(keys) > 1:
            names = '、'.join(_report_display_name(k) for k in keys)
            sample = _report_display_name(keys[0])
            yield _final('要发哪个项目的%s？定时任务里配了：%s。直接说「发送 %s %s」就行。' % (
                short_cn, names, sample, short_cn))
            return
        else:
            yield _final('没找到%s的定时任务，也没听出是哪个项目。请带上项目名再说一次，'
                         '比如「发送 %s %s」。' % (short_cn, 'Santos', short_cn))
            return

    pname = _report_display_name(key)
    task = None
    for t in tasks:
        if str(t.get('project_key') or '').strip().upper() == key.upper():
            task = t
            break
    if task is None:
        try:
            task = _sch.find_report_task(key, report_type, owner_id=user_id)
        except Exception as exc:
            logger.debug('查找定时任务失败: %s', exc)

    # 2) 收件人：句子里点名的（邮箱 / 通讯录姓名 / 「我」）→ 没点名默认发给本人
    self_name = ''
    try:
        from db import get_user_by_id
        _u = get_user_by_id(user_id) or {}
        self_name = _u.get('name') or _u.get('username') or ''
    except Exception:
        self_name = ''
    hit = _ec.recipient_from_text(question or '', self_name=self_name, self_email=_ec.self_email_hint())
    emails: List[str] = []
    to_resolved: List[str] = []
    if hit.get('status') == 'ambiguous':
        opts = '、'.join('%s（%s）' % (c.get('name') or c.get('email'), c.get('email'))
                        for c in (hit.get('candidates') or []))
        yield _final('收件人「%s」在邮件通讯录里匹配到多个联系人：%s。请说全名或直接给邮箱地址。' % (
            hit.get('token') or '', opts))
        return
    if hit.get('status') == 'ok' and hit.get('emails'):
        emails = list(hit['emails'])
        names = list(hit.get('names') or [])
        to_resolved = [('%s（%s）' % (names[i], e)) if i < len(names) and names[i] else e
                       for i, e in enumerate(emails)]
    elif hit.get('status') == 'unresolved' and not _SELF_WORD_RE.search(question or ''):
        yield _final('邮件通讯录里没找到收件人「%s」。请先说全名或直接给邮箱地址；'
                     '不指定收件人的话我会发给你的本人邮箱。' % (hit.get('token') or ''))
        return
    else:
        emails, to_resolved = _self_resolved_recipient(user_id)
        if not emails and task:
            recips = [str(e).strip() for e in (task.get('email_recipients') or []) if str(e).strip()]
            emails, to_resolved = recips, list(recips)
        if not emails:
            yield _final('把%s发给谁？告诉联系人姓名或邮箱地址就行（通讯录里还没设置你的本人邮箱）。' % type_cn)
            return

    # 2.1) 抄送：支持「抄送通讯录中的所有人」「抄送张三、李四」；未指定则沿用自动抄送本人
    cc_emails, cc_resolved, cc_err = _resolve_cc_from_question(question or '', emails)
    if cc_err:
        yield _final(cc_err)
        return

    # 3) 按定时任务同口径生成报告邮件
    label_gen = '生成' + type_cn
    yield {'type': 'tool', 'name': report_type, 'label': label_gen, 'status': 'running'}
    yield {'type': 'status', 'stage': 'read',
           'text': '正在按定时任务口径生成 %s %s…' % (pname, type_cn)}
    try:
        rep = _sch.build_report_email(key, report_type)
    except Exception as exc:
        logger.warning('统一智能体生成报告邮件异常: %s', exc, exc_info=True)
        rep = {'ok': False, 'error': '%s: %s' % (type(exc).__name__, exc)}
    if not rep.get('ok'):
        yield {'type': 'tool', 'name': report_type, 'label': label_gen, 'status': 'failed'}
        yield _final('%s %s 没有生成成功：%s。' % (
            pname, type_cn, rep.get('error') or '未知错误'),
            steps=[{'action': report_type, 'label': label_gen, 'ok': False}])
        return
    yield {'type': 'tool', 'name': report_type, 'label': label_gen, 'status': 'done'}

    subject = str(rep.get('subject') or ('【%s】%s' % (type_cn, pname)))
    md = str(rep.get('markdown') or '')
    to = ', '.join(emails)
    to_label = '、'.join(to_resolved) if to_resolved else to
    task_name = str((task or {}).get('name') or '').strip()
    has_chart = bool(rep.get('inline_images'))
    html_desc = '完整 HTML 报告，含趋势图' if has_chart else '完整 HTML 排版报告'
    source_note = ('按定时任务「%s」同口径生成（%s）' % (task_name, html_desc)) if task_name \
        else ('按定时任务同口径生成（%s）' % html_desc)

    # 4) 弹确认 → 通过本机 Outlook 发出（与 _send_scheduler_email 同一条通道）
    confirm_args = {'to': to, 'to_resolved': to_resolved or list(emails),
                    'subject': subject, 'body': md, 'source_note': source_note}
    if cc_emails:
        confirm_args['cc'] = ', '.join(cc_emails)
        confirm_args['cc_resolved'] = cc_resolved
    label = TOOL_LABELS['send_email']
    approved = yield from _await_confirm('send_email', confirm_args, user_id, label)
    steps = [{'action': report_type, 'label': label_gen, 'ok': True}]
    if not approved:
        steps.append({'action': 'send_email', 'label': label, 'ok': False, 'cancelled': True})
        yield {'type': 'tool', 'name': 'send_email', 'label': label, 'status': 'cancelled'}
        yield _final('已取消，%s没有发送。' % type_cn, steps=steps)
        return
    yield {'type': 'tool', 'name': 'send_email', 'label': label, 'status': 'running'}
    yield {'type': 'status', 'stage': 'read', 'text': '正在通过本机 Outlook 发送%s…' % type_cn}
    try:
        if cc_emails:
            ok, msg = _sch._send_scheduler_email(
                list(emails), subject, str(rep.get('html') or ''),
                inline_images=rep.get('inline_images'), cc_emails=cc_emails)
        else:
            ok, msg = _sch._send_scheduler_email(
                list(emails), subject, str(rep.get('html') or ''),
                inline_images=rep.get('inline_images'))
    except Exception as exc:
        logger.warning('统一智能体发送报告邮件异常: %s', exc, exc_info=True)
        ok, msg = False, '%s: %s' % (type(exc).__name__, exc)
    yield {'type': 'tool', 'name': 'send_email', 'label': label, 'status': 'done' if ok else 'failed'}
    steps.append({'action': 'send_email', 'label': label, 'ok': bool(ok)})
    if ok:
        ans = '已通过本机 Outlook 把 %s %s（与定时任务同口径%s）发送到 %s。' % (
            pname, type_cn, '，含趋势图' if has_chart else '', to_label)
        if cc_emails:
            _cc_show = '；'.join(cc_resolved) if cc_resolved else ', '.join(cc_emails)
            ans += '\n抄送：%s（共 %d 人%s）。' % (
                _cc_show, len(cc_emails),
                '，另自动抄送你本人' if not any((_ec.self_email_hint() or '').lower() == e.lower()
                                               for e in cc_emails) else '')
        if msg:
            ans += '\n' + str(msg)
        snap_at = rep.get('snapshot_generated_at')
        if snap_at:
            ans += '\n报告数据快照：%s。' % snap_at
        if md:
            ans += '\n\n正文摘要：\n' + md[:300] + ('…' if len(md) > 300 else '')
    else:
        ans = '%s没有发出去：%s' % (type_cn, msg)
    yield _final(ans, steps=steps)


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
            _cc_emails, _cc_resolved, _cc_err = _resolve_cc_from_question(question or '', _hit_emails)
            if _cc_err:
                yield {'type': '_forced_final', 'answer': _cc_err}
                return
            # v13.4.7：内容生成型邮件（「发个邮件给我，告诉我要完成 iOS 的上架工作」）→ 检索知识库 + 起草正文，不反问项目
            if _is_content_email(question, hint):
                for ev in _content_email_flow(question, user_id, _hit, doc_filter=doc_filter, pname=pname):
                    if ev.get('type') == 'final':
                        yield {'type': '_forced_final', 'answer': ev.get('answer') or ''}
                    else:
                        yield ev
                return
            body = (fallback_obs or '').strip()
            plan_used = None
            # v13.4.0：用户口述正文（「发给丰华：明天评审改到 15:00」/「告诉丰华说明天开会」）优先，
            # 既不被模型顺带查的数据覆盖，也不落进「查项目数据当正文」的默认逻辑
            _dictated = _explicit_message_body(question)
            if _dictated:
                body = _dictated
            # 要发的是「计划库里的项目计划」→ 先按项目 key 取最新计划，整理成 Markdown 正文
            if not body and _wants_plan_email(question):
                plan_used = _pick_plan_for_email(key, question, user_id)
                if plan_used:
                    body = _format_plan_markdown(plan_used)
                    yield {'type': 'status', 'stage': 'read',
                           'text': '已从计划库取出「%s」，正在整理邮件正文…' % (plan_used.get('projectName') or '')}
                    yield {'type': 'tool', 'name': 'get_plan', 'label': TOOL_LABELS['get_plan'], 'status': 'done'}
                else:
                    yield {'type': '_forced_final',
                           'answer': '计划库里没有找到%s的项目计划，邮件没有发送。请先在「计划库」里生成并保存计划，或告诉我计划名。' % (
                               ('「%s」的' % (pname or key)) if key else '')}
                    return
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
            if _dictated:
                _short = (_dictated.splitlines()[0] or '').strip()
                _short = (_short[:18] + '…') if len(_short) > 18 else _short
                subject = '%s%s - %s' % (where, _short or '消息', today)
            elif plan_used:
                _pk = str((plan_used.get('meta') or {}).get('projectKey') or '').strip()
                _where = where or ((_project_name_for(_pk) + ' ') if _pk else '')
                subject = '%s项目计划：%s - %s' % (_where, plan_used.get('projectName') or '', today)
            else:
                subject = '%s%s - %s' % (where, _topic_for(question), today)
            args = {'to': to, 'subject': subject, 'body': body, 'to_resolved': _to_resolved}
            if _cc_emails:
                args['cc'] = ', '.join(_cc_emails)
                args['cc_resolved'] = _cc_resolved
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
                ch = '本机 Outlook'
                ans = '已把《%s》发送到 %s（渠道：%s）。' % (subject, to_label, ch)
                _cc_sent = (res.get('cc_all') if isinstance(res, dict) else '') or ''
                if _cc_emails:
                    ans += '\n抄送：%s（共 %d 人%s）' % (
                        '；'.join(_cc_resolved) if _cc_resolved else ', '.join(_cc_emails), len(_cc_emails),
                        '，已自动抄送你本人' if _cc_sent else '')
                elif _cc_sent:
                    ans += '\n抄送：%s（已自动抄送你自己）' % _cc_sent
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


# ==================== 多轮上下文（v13.4.8 起；v13.5.0 迁到 services.conversation） ====================
# 会话状态统一由 services.conversation 管理：待澄清追问落库（conversation_state 表）+ 内存热缓存，
# 服务重启 / watchdog 拉起后「上一轮是反问」这类状态不再丢；指代补全、对话块、缓存签名也在那里。
# 这里保留同名函数 / 常量（_CLARIFY_STATE、_CLARIFY_TTL、_is_clarify_answer、note_clarify、
# clear_clarify、merge_pending_clarify、_format_dialogue、_history_sig）给路由与测试直接引用。
_CLARIFY_STATE = _conversation.CLARIFY_CACHE
_CLARIFY_TTL = _conversation.CLARIFY_TTL
_is_clarify_answer = _conversation.is_clarify_answer
note_clarify = _conversation.note_clarify
clear_clarify = _conversation.clear_clarify
merge_pending_clarify = _conversation.merge_clarify
_format_dialogue = _conversation.format_dialogue
_history_sig = _conversation.history_sig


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
               max_steps: int = MAX_STEPS, history: Optional[List[Dict[str, Any]]] = None):
    """执行一次统一智能体请求，yield 事件字典（见模块 docstring）。

    v13.4.8：``history`` 是最近对话（时间正序，[{'question','answer'}, ...]）——注入提示词理解追问；
    并在结束时判断这次回答是不是「反问」，记下来供下一句短答合并（见 note_clarify）。
    """
    q = (question or '').strip()
    answer_parts: List[str] = []
    final_answer = ''
    for ev in _run_stream_impl(q, user_id=user_id, doc_filter=doc_filter, max_steps=max_steps,
                               chat_history=history):
        et = ev.get('type')
        if et == 'final':
            final_answer = ev.get('answer') or ''
        elif et == 'token':
            answer_parts.append(ev.get('token') or '')
        yield ev
    try:
        said = final_answer or ''.join(answer_parts)
        if said:
            note_clarify(user_id, q, said)
    except Exception as exc:
        logger.debug('统一智能体记录待澄清追问失败: %s', exc)


def _run_stream_impl(question: str, user_id: int = 1, doc_filter: Optional[List[str]] = None,
                     max_steps: int = MAX_STEPS,
                     chat_history: Optional[List[Dict[str, Any]]] = None):
    """统一智能体主循环；上下文注入与待澄清记录由外层 run_stream 负责。"""
    from services.ai.knowledge_base import get_llm_response, get_llm_stream, _is_llm_error_text

    question = (question or '').strip()
    if not question:
        yield {'type': 'error', 'error': '问题不能为空'}
        return

    # 「发送日报 / 周报」：确定性走定时任务同口径的报告邮件（不经过模型拼正文，保证发的就是那份日报）
    report_type = detect_report_request(question)
    if report_type:
        for ev in _send_report_email_flow(report_type, question, user_id):
            yield ev
        return

    action_kinds = detect_action_intent(question)
    is_action = bool(action_kinds)

    # 纯问答才走答案缓存；带任务的请求必须每次真执行。
    # v13.4.8：缓存键带上上一轮对话的签名——「那 XX 呢」这类追问的答案取决于上文，不能串用。
    dialogue = _format_dialogue(chat_history)
    cache_key = None
    if not is_action:
        try:
            cache_key = (int(user_id or 1), question, tuple(doc_filter or ()),
                         kb_agent._data_stamp(user_id), _history_sig(chat_history))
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
    # v13.4.7：内容生成型邮件直接走确定性流程（解析收件人 → 检索知识库 → 起草正文 → 确认发送），
    # 不进弱模型多轮循环：发「发个邮件给我，告诉我要完成 iOS 的上架工作」不再反问项目 / 误查数据，也更快
    if 'email' in action_kinds and _is_content_email(question, hint):
        _hit0 = _resolve_email_hit(question, user_id)
        if _hit0.get('status') == 'ok' and _hit0.get('emails'):
            _pname0 = _project_name_for(hint.get('key') or '')
            for ev in _content_email_flow(question, user_id, _hit0, doc_filter=doc_filter, pname=_pname0):
                yield ev
            return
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
                                        hint='' if history else hint_line, dialogue=dialogue)
        nudge = ''
        # v13.3.40：final 回答边生成边出字（前端 + 流式语音播报都能跟着读）。
        # 只有已经拿到工具结果（history 非空）之后才允许流式：第一轮（还没调工具）的 final 会被
        # nudge 重答，或者直接交回路由走普通 RAG 链路，先流出去就成了「被否决的回答」。
        # v13.4.0：任务请求里模型只查了只读数据、还没碰任何行动工具就 final（常见于小模型泄气话：
        # 「信息不足，无法直接发送邮件，需要先查询…」）也不流式——这句话马上会被确定性补跑
        # （查数据 → 弹确认 → 发送）的结果取代，先流出去用户会先看到一句「发不了」再看到确认框。
        tried_write = any(s.get('action') in _WRITE_TOOLS for s in steps)
        # v13.6.0：用户已经取消了写操作（且没有写操作成功）→ final 不流式：模型常把「用户取消了」
        # 汇报成「已发送」，先流出去就收不回了；整段收口后由下方的取消兜底改写为「已取消：…没有执行。」
        _cancelled_so_far = any(s.get('cancelled') for s in steps)
        _write_ok_so_far = any(s.get('action') in _WRITE_TOOLS and s.get('ok') and not s.get('cancelled')
                               for s in steps)
        allow_stream = (bool(history) and (not is_action or tried_write or executed_any_action)
                        and not (_cancelled_so_far and not _write_ok_so_far))
        sniffer = _AnswerSniffer()
        chunks: List[str] = []
        llm_calls += 1
        try:
            for _chunk in get_llm_stream(prompt, system=system, temperature=0.1,
                                         max_tokens=(2200 if history else 1400)):
                if not _chunk:
                    continue
                chunks.append(_chunk)
                if allow_stream:
                    _piece = sniffer.feed(_chunk)
                    if _piece:
                        yield {'type': 'token', 'token': _piece}
        except Exception as exc:
            logger.debug('统一智能体流式调用异常，退回整段调用: %s', exc)
            chunks = [_call(prompt)]
        raw = ''.join(chunks)
        streamed_text = sniffer.full_text().strip() if allow_stream else ''
        if _is_llm_error_text(raw):
            yield {'type': 'error', 'error': raw.strip()}
            return
        obj = kb_agent._parse_action(raw)
        if obj is None:
            if streamed_text:
                # JSON 被截断 / 转义没收尾，但 answer 正文已经边生成边发给前端了：以已输出正文收口
                logger.info('统一智能体流式输出 JSON 不完整，按已输出正文收口（%d 字）', len(streamed_text))
                obj = {'action': 'final', 'answer': streamed_text}
            else:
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
                if streamed_text:
                    # 正文已经在界面上流式输出了（收不回），改成另一段重答只会重复，保留已输出内容
                    logger.info('统一智能体 final 文本疑似异常但已流式输出，保留: %r', answer[:40])
                    answer = streamed_text
                else:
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
        elif (action == 'get_plan' and isinstance(result, dict) and result.get('nodes') is not None
              and not result.get('error')):
            # 计划记录直接转成 Markdown 表交给模型（比整段 JSON 省 token、更好抄进邮件正文）
            obs_text = _clip_action(_format_plan_markdown({
                'id': result.get('plan_id'), 'projectName': result.get('name'),
                'projectType': result.get('project_type'), 'startDate': result.get('start_date'),
                'meta': {'projectKey': result.get('project_key') or '', 'note': result.get('note') or ''},
                'nodes': [{
                    'index': n.get('index'), 'name': n.get('name'), 'category': n.get('category'),
                    'date': n.get('date'), 'planDate': n.get('plan_date'), 'cwvDate': n.get('cwv_date'),
                    'owner': n.get('owner'), 'isMilestone': n.get('is_milestone'),
                    'status': n.get('status'), 'note': n.get('note'),
                } for n in (result.get('nodes') or [])],
            }))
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

    # v13.6.0：写操作被用户取消（且没有任何写操作成功）时，最终回答绝不能是「已发送 / 已创建」。
    # 模型没给出回答（原逻辑会重新汇总）或汇总文本宣称已执行 → 直接如实告知已取消。
    _cancelled_steps = [s for s in steps if s.get('cancelled')]
    _write_ok = [s for s in steps if s.get('action') in _WRITE_TOOLS and s.get('ok') and not s.get('cancelled')]
    if _cancelled_steps and not _write_ok:
        _claims_success = any(w in (answer or '') for w in (
            '已通过本机 Outlook 发送', '已发送', '发送成功', '已发出', '已创建', '已保存'))
        if not answer or _claims_success or kb_agent._looks_bad_answer(answer):
            _labels = '、'.join(dict.fromkeys(
                str(s.get('label') or s.get('action') or '操作') for s in _cancelled_steps))
            logger.info('写操作已取消，最终回答如实告知取消: %s', question[:30])
            yield {'type': 'final', 'answer': '已取消：%s没有执行。' % _labels,
                   'contexts': contexts, 'steps': steps, 'cancelled': True}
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