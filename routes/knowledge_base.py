"""
知识库路由
"""
import os
os.environ['HF_ENDPOINT'] = 'https://hf-mirror.com'
os.environ['HF_HUB_DISABLE_XET'] = '1'
import csv
import io
import logging
import re
import secrets
import sqlite3
import threading
import time
from datetime import datetime
from flask import Blueprint, request, jsonify, render_template, g, Response, current_app, redirect, session, url_for
from werkzeug.exceptions import RequestEntityTooLarge
from services.ai.knowledge_base import (get_knowledge_base, analyze_image_with_ai,
                                       get_llm_response, build_suggestions)
from services import kb_synthesis

logger = logging.getLogger(__name__)

def _resolve_db_path():
    """知识库元数据库必须跟主库走同一个 DB_DIR，不能写死旧部署路径。"""
    base = (os.environ.get('DB_DIR') or '').strip()
    if not base:
        base = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'data')
    return os.path.join(os.path.abspath(base), 'users.db')


DB_PATH = _resolve_db_path()

# 知识库依赖的元数据表：新部署 / 迁移过的库可能没有，首次连接时补齐
_KB_SCHEMA = """
CREATE TABLE IF NOT EXISTS knowledge_docs (
    doc_id TEXT PRIMARY KEY,
    user_id INTEGER DEFAULT 1,
    title TEXT,
    category TEXT,
    tags TEXT DEFAULT '',
    file_hash TEXT DEFAULT '',
    chunk_count INTEGER DEFAULT 0,
    file_path TEXT DEFAULT '',
    file_name TEXT DEFAULT '',
    file_mtime INTEGER DEFAULT 0,
    file_size INTEGER DEFAULT 0,
    version INTEGER DEFAULT 1,
    created_at DATETIME,
    updated_at DATETIME
);
CREATE TABLE IF NOT EXISTS kb_chat_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER DEFAULT 1,
    question TEXT,
    answer TEXT,
    created_at DATETIME
);
CREATE TABLE IF NOT EXISTS kb_feedback (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER DEFAULT 1,
    question TEXT,
    feedback TEXT,
    created_at DATETIME
);
CREATE TABLE IF NOT EXISTS user_facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER DEFAULT 1,
    fact TEXT,
    created_at DATETIME
);
CREATE INDEX IF NOT EXISTS idx_knowledge_docs_user ON knowledge_docs(user_id);
CREATE INDEX IF NOT EXISTS idx_kb_chat_user ON kb_chat_history(user_id);
CREATE INDEX IF NOT EXISTS idx_kb_feedback_user ON kb_feedback(user_id);
CREATE INDEX IF NOT EXISTS idx_user_facts_user ON user_facts(user_id);
"""

_KB_TABLES_READY = False


def _ensure_kb_tables(conn):
    global _KB_TABLES_READY
    if _KB_TABLES_READY:
        return
    conn.executescript(_KB_SCHEMA)
    # 老库补列：目录源靠入库时的 mtime/size 判断文件是否被外部更新过
    cols = {row[1] for row in conn.execute('PRAGMA table_info(knowledge_docs)').fetchall()}
    for name, ddl in (('file_mtime', 'INTEGER DEFAULT 0'), ('file_size', 'INTEGER DEFAULT 0')):
        if name not in cols:
            conn.execute('ALTER TABLE knowledge_docs ADD COLUMN %s %s' % (name, ddl))
    conn.commit()
    _KB_TABLES_READY = True


# ==================== 跨项目状态 / PPT ====================
_CROSS_PROJECT_WORDS = ('所有项目', '全部项目', '各项目', '全项目', '多个项目',
                        '所有产品', '全部产品')
_PPT_WORDS = ('ppt', '幻灯片', '演示文稿', 'slides', 'slide')


def _wants_all_projects(question):
    """「所有项目」类问题必须走跨项目汇总，不能交给单项目检索。"""
    q = (question or '').lower()
    if any(w in q for w in _CROSS_PROJECT_WORDS):
        return True
    return bool(re.search(r'\d+\s*个项目', q))


def _wants_ppt(question):
    return any(w in (question or '').lower() for w in _PPT_WORDS)


def _all_projects_answer(question):
    """确定性的全项目状态回答；要 PPT 时真实生成 .pptx。返回 (answer, contexts)。"""
    from services.kb_sources import cr_projects
    rows = cr_projects()
    if not rows:
        return ('项目助手还没有项目快照，暂时无法汇总所有项目状态。'
                '请先在「数据源」页同步 CR 数据。', [])

    total = sum(int(r.get('total') or 0) for r in rows)
    unresolved = sum(int(r.get('unresolved') or 0) for r in rows)
    overall = round((total - unresolved) / total * 100, 1) if total else 0
    label_map = {'good': '健康', 'warning': '关注', 'danger': '风险'}

    table = ['| 项目 | 总 Bug | 未解决 | 解决率 | 健康分 | 更新时间 |',
             '|:---|---:|---:|---:|---:|---|']
    for r in rows:
        score = r.get('health_score')
        score_txt = f"{int(round(float(score)))}" if score is not None else '—'
        table.append('| %s · `%s` | %s | %s | %.1f%% | %s %s | %s |' % (
            r.get('project') or r.get('key') or '', r.get('key') or '',
            f"{int(r.get('total') or 0):,}", f"{int(r.get('unresolved') or 0):,}",
            float(r.get('rate') or 0), score_txt,
            label_map.get(r.get('health_label') or '', ''), r.get('update_time') or ''))
    table_txt = '\n'.join(table)

    ppt_block = ''
    if _wants_ppt(question):
        try:
            from services.project_status_ppt import build_all_projects_pptx
            path, filename, count = build_all_projects_pptx()
            ppt_block = ('\n\n[下载 PPT · 所有项目状态总览](/static/generated/%s)\n' % filename)
            intro = ('已生成《所有项目状态总览》PPT，共 %d 页，覆盖 %d 个项目，'
                     '含组合风险分布与逐项目页。\n\n' % (count + 3, count))
        except Exception as e:
            logger.error('生成项目状态 PPT 失败: %s', e, exc_info=True)
            intro = ('PPT 生成失败（%s）。下面是可直接使用的全项目状态汇总。\n\n' % e)
    else:
        intro = ('当前 %d 个项目的状态如下（按未解决数量排序）。\n\n' % len(rows))

    summary = ('合计 %s 个 Bug，%s 个未解决，整体解决率 %.1f%%；'
               '未解决最多的是 %s（%s 个），其次是 %s（%s 个）。\n\n' % (
                   f'{total:,}', f'{unresolved:,}', overall,
                   rows[0].get('project') or rows[0].get('key') or '', f"{int(rows[0].get('unresolved') or 0):,}",
                   (rows[1].get('project') if len(rows) > 1 else '—') or '—',
                   f"{int(rows[1].get('unresolved') or 0):,}" if len(rows) > 1 else '0'))

    tail = '' if _wants_ppt(question) else '\n\n需要的话，我可以把这份汇总生成一份 PPT。'
    return intro + summary + table_txt + ppt_block + tail, []


# ==================== 单项目 CR / 状态（走项目助手快照，不走文档检索） ====================
_CR_STATUS_WORDS = ('未解决', '解决率', '健康', '状态', '进展', '情况', '怎么样',
                    '多少', '几个', '风险', '问题', '质量')

# 指标类措辞：性能/功耗/续航等问题不能走 CR 快照，必须走文档检索
_METRIC_WORDS = ('性能', '功耗', '续航', '待机', '发热', '温度', '电流', '耗电', 'thermal',
                 'power', 'battery', 'ebl', '内存', 'cpu', 'fps', '跑分', '卡顿', '流畅')


def _wants_project_cr(question):
    """项目名 + CR/状态类措辞 → 用快照直接回答，避免检索到无关文档。"""
    q = (question or '').lower()
    # 进度类问题（bringup 完成度 / 里程碑进度 / 百分比）走「计划」模块，
    # 不能被下面的「多少 / 状态」带进 CR 快照
    from services.plan_progress import is_progress_question
    if is_progress_question(q):
        return False
    # 指标类措辞（性能/功耗/续航…）优先：用户要的是这项指标的实测情况，
    # 「功耗问题多吗」里的"问题"不该把它带回 CR 汇总；点名了 CR/Blocker/未解决 的除外
    if any(w in q for w in _METRIC_WORDS) and not re.search(
            r'\bcrs?\b|\bbugs?\b|blocker|critical|未解决|解决率', q):
        return False
    if re.search(r'\bcrs?\b|\bbugs?\b', q):
        return True
    return any(w in q for w in _CR_STATUS_WORDS)


def _match_project_row(rows, question):
    """按显示名 / Key / 去 EK 前缀的 Key 匹配项目，返回最佳行。"""
    q = ' ' + re.sub(r'\s+', ' ', (question or '').lower().replace('_', ' ')) + ' '
    best, best_rank = None, None
    for r in rows:
        name = (r.get('project') or '').lower().replace('_', ' ').strip()
        key = (r.get('key') or '').lower().strip()
        rank = None
        if name and (' %s ' % name) in q:
            rank = 0          # 显示名整词命中
        elif key and (' %s ' % key) in q:
            rank = 1          # Key 整词命中
        elif name and name in q:
            rank = 2
        elif key and key in q:
            rank = 3
        elif key.startswith('ek') and len(key) > 2 and (' %s ' % key[2:]) in q:
            rank = 4          # EKSANTOS -> santos 兜底
        if rank is not None and (best_rank is None or rank < best_rank):
            best, best_rank = r, rank
    return best


def _project_cr_answer(row):
    """单项目 CR 状态的确定性回答。"""
    from services.pa_snapshot import load_snapshot
    label_map = {'good': '健康', 'warning': '关注', 'danger': '风险'}
    name = row.get('project') or row.get('key') or '该项目'
    key = row.get('key') or ''
    total = int(row.get('total') or 0)
    unresolved = int(row.get('unresolved') or 0)
    rate = float(row.get('rate') or 0)
    score = row.get('health_score')
    score_txt = str(int(round(float(score)))) if score is not None else '—'
    label = label_map.get(row.get('health_label') or '', '')
    updated = row.get('update_time') or ''
    head = ('%s（%s）当前未解决 %s 个：总 Bug %s，解决率 %.1f%%，健康分 %s%s，数据时间 %s。' % (
        name, key or '—', f'{unresolved:,}', f'{total:,}', rate, score_txt,
        (' · ' + label) if label else '', updated))

    snap = load_snapshot(key) if key else None
    lines = []
    if snap:
        sev = snap.get('unresolved_severity_counts') or {}
        parts = ['%s %s' % (k.capitalize(), v) for k, v in (
            ('blocker', sev.get('blocker', 0)), ('critical', sev.get('critical', 0)),
            ('major', sev.get('major', 0))) if v]
        if parts:
            lines.append('未解决严重度：' + '，'.join(parts) + '。')
        stats = snap.get('stats') or {}
        if stats.get('fail') is not None:
            lines.append('模块状态：FAIL %s 个，PASS %s 个。' % (stats.get('fail'), stats.get('pass')))
        bc = snap.get('unresolved_bc') or []
        if bc:
            lines.append('Top 未解决 Blocker / Critical：')
            for it in bc[:5]:
                title = str(it.get('title') or '').strip()
                if len(title) > 60:
                    title = title[:60] + '…'
                lines.append('- [%s] %s（%s，%s）' % (
                    it.get('id') or '', title, it.get('module') or '',
                    (it.get('sev') or '').capitalize()))
    lines.append('口径与「项目助手」一致：状态未关闭即计入未解决（含 Verified）。'
                 '要看全部项目对比，可以问"所有项目状态"。')
    return head + '\n\n' + '\n'.join(lines), []


def _project_status_answer(question):
    """单项目 CR/状态问题；未匹配到项目时返回 None（继续走原问答链路）。"""
    row = _status_row(question)
    return _project_cr_answer(row) if row else None


def _compare_rows(question):
    """问题里同时点名两个及以上项目、且在问对比 → 返回这几行。"""
    if not kb_synthesis.is_compare_question(question):
        return []
    from services.kb_sources import cr_projects
    rows = cr_projects() or []
    q = (question or '').lower()
    hits = []
    for r in rows:
        nm = (r.get('project') or '').lower()
        key = (r.get('key') or '').lower()
        if (nm and nm in q) or (key and key in q):
            hits.append(r)
    return hits[:2] if len(hits) >= 2 else []


def _clarify_projects(question):
    """状态类问题但没点名项目 → 反问是哪几个项目里的哪一个。"""
    # CR / 状态 / 问题类问题本来就是按项目查的：没识别出项目时宁可反问一句，
    # 也不要落到旧文档检索里拿别的项目（Andes / Juste 等）的旧报告硬凑答案（v13.3.22）
    if not kb_synthesis.is_summary_question(question) and not _wants_project_cr(question):
        return None
    # 指标类问题（性能/功耗/续航…）本来就不该走项目状态澄清，直接检索文档
    q = (question or '').lower()
    if any(w in q for w in _METRIC_WORDS):
        return None
    # v13.3.41：跨项目的全局问法（按标签看分布 / 各项目排行 / 对比 …）不是「想问哪个项目」，
    # 反问一句「你问的是哪个项目？」只会答非所问，交给下面统一检索 / 数据链路
    if any(w in q for w in ('标签', 'label', '分布', '排行', '排名', '各项目', '所有项目',
                             '全部项目', '对比', '整体', '汇总')):
        return None
    from services.kb_sources import cr_projects
    rows = cr_projects() or []
    if len(rows) < 2:
        return None
    # 问题里已经点名了某个项目（显示名 / Key / EKSANTOS 这种），就不该反问「哪个项目」
    if _match_project_row(rows, question):
        return None
    names = '、'.join('%s（%s）' % (r.get('project') or '', r.get('key') or '') for r in rows[:6])
    return ('你问的是哪个项目？当前有实时数据的项目：%s。\n\n'
            '点名项目后我就能给出带来源的状态综述；如果问的是通用流程/规范，请把问题写具体一点。' % names)


def _plan_progress_answer(question, user_id=1):
    """计划进度（bringup / 里程碑 / 完成度）的确定性回答；不命中返回 None。"""
    try:
        from services.plan_progress import answer_for_question
        return answer_for_question(question, user_id=user_id)
    except Exception as e:
        logger.debug('计划进度回答失败: %s', e)
        return None


def _ebl_answer(question):
    """EBL / DOU（单次充电使用天数）的确定性回答；不命中返回 None。"""
    try:
        from services.ebl_answer import answer_for_question
        return answer_for_question(question)
    except Exception as e:
        logger.debug('EBL 回答失败: %s', e)
        return None


def _wants_kb_agent(data):
    """请求是否开启「智能体」模式：前端开关 agent: true，且不是记忆类指令。"""
    if not data or not data.get('agent'):
        return False
    q = (data.get('question') or '').strip()
    if not q:
        return False
    try:
        intent, _ = detect_intent(q)
    except Exception:
        intent = 'question'
    return intent == 'question'


def _kb_agent_sync(question, user_id, doc_filter=None):
    """同步跑一遍智能体，返回 {answer, contexts}；失败返回 None（调用方退回普通链路）。"""
    try:
        from services import kb_agent
    except Exception as e:
        logger.debug('kb_agent 导入失败: %s', e)
        return None
    answer, contexts = '', []
    try:
        for ev in kb_agent.run_stream(question, user_id=user_id, doc_filter=doc_filter):
            et = ev.get('type')
            if et == 'final':
                answer = ev.get('answer') or ''
                contexts = ev.get('contexts') or []
            elif et == 'error':
                logger.info('智能体问答失败，退回普通链路: %s', ev.get('error'))
                return None
    except Exception as e:
        logger.warning('智能体问答异常，退回普通链路: %s', e)
        return None
    if not answer:
        return None
    return {'answer': answer, 'contexts': contexts}


def _fast_deterministic_answer(question, user_id=1, doc_filter=None):
    """确定性可秒回的问题（全项目汇总 / EBL / 计划进度 / CR 趋势 / 稳定性 / 单项目 CR 快照）。

    智能体模式下也先过这一层：命中就直接返回，不让模型白跑一轮（5–10s 省掉，
    也避免弱模型把完整清单概括成一句话）。返回 (answer, contexts) 或 None。

    v13.5.0：改为复用确定性路由表（_DETERMINISTIC_ROUTES），不再自己写一遍顺序；
    需要流式（对比 / 明确要综述）的命中直接返回 None，交给主链路的同一张表走流式。
    """
    if doc_filter:
        return None
    try:
        hit = deterministic_route(question, user_id=user_id, doc_filter=doc_filter, kb=None)
        if hit and hit.get('events') is None and hit.get('answer'):
            return hit['answer'], hit.get('contexts') or []
    except Exception as e:
        logger.debug('确定性直达失败，交给智能体: %s', e)
    return None


def _cr_trend_answer(question):
    """CR 新增 / 解决趋势（近 N 天）的确定性回答；不命中/没点名项目返回 None。"""
    try:
        from services.cr_trend import is_trend_question, parse_days, answer_for
    except Exception as e:
        logger.debug('CR 趋势模块不可用: %s', e)
        return None
    if not is_trend_question(question):
        return None
    from services.kb_sources import cr_projects
    rows = cr_projects() or []
    if not rows:
        return None
    row = _match_project_row(rows, question)
    if not row or not row.get('key'):
        return None
    try:
        return answer_for(row.get('key'), parse_days(question))
    except Exception as e:
        logger.debug('CR 趋势回答失败: %s', e)
        return None


def _stability_answer(question):
    """稳定性问题（死机 / 重启 / 冻屏 / 崩溃）的确定性回答；不命中/没点名项目返回 None。"""
    try:
        from services.stability import is_stability_question, answer_for_project
    except Exception as e:
        logger.debug('稳定性问答模块不可用: %s', e)
        return None
    if not is_stability_question(question):
        return None
    from services.kb_sources import cr_projects
    rows = cr_projects() or []
    if not rows:
        return None
    row = _match_project_row(rows, question)
    if not row or not row.get('key'):
        return None
    try:
        return answer_for_project(row.get('key'))
    except Exception as e:
        logger.debug('稳定性回答失败: %s', e)
        return None


def _status_row(question):
    """问题点名了某个项目且在问 CR / 状态 → 返回该项目在项目助手里的行，否则 None。"""
    if not _wants_project_cr(question):
        return None
    from services.kb_sources import cr_projects
    rows = cr_projects()
    if not rows:
        return None
    return _match_project_row(rows, question)


# ==================== 确定性问答路由表（v13.5.0） ====================
# 以前 ask-stream 里是一条串行 if 链（顺序敏感、和 _fast_deterministic_answer 各写一遍、容易互相抢答）。
# 现在收敛成一张显式优先级表：每项 (name, handler)，handler(ctx) 命中返回
#   {'answer': str, 'contexts': [...]}   直接可发的确定性回答
#   {'events': generator}                需要流式（多项目对比 / 明确要综述）
# 未命中返回 None，按表顺序继续往下试。ctx = {'question','user_id','doc_filter','kb'}；
# kb 为 None 表示「只取可秒回答案」的快速路径（对比 / 综述这类要 kb 的命中直接让位给主链路）。
def _route_all_projects(ctx):
    if not _wants_all_projects(ctx['question']):
        return None
    answer, contexts = _all_projects_answer(ctx['question'])
    return {'answer': answer, 'contexts': contexts}


def _route_compare(ctx):
    if ctx['doc_filter'] or ctx['kb'] is None:
        return None
    rows = _compare_rows(ctx['question'])
    if not rows:
        return None

    def _gen():
        for ev in kb_synthesis.synthesize_compare_stream(ctx['kb'], ctx['question'], rows):
            yield ev
    return {'events': _gen()}


def _route_ebl(ctx):
    if ctx['doc_filter']:
        return None
    ans = _ebl_answer(ctx['question'])
    return {'answer': ans, 'contexts': []} if ans else None


def _route_plan_progress(ctx):
    if ctx['doc_filter']:
        return None
    ans = _plan_progress_answer(ctx['question'], user_id=ctx['user_id'])
    return {'answer': ans, 'contexts': []} if ans else None


def _route_cr_trend(ctx):
    if ctx['doc_filter']:
        return None
    ans = _cr_trend_answer(ctx['question'])
    return {'answer': ans, 'contexts': []} if ans else None


def _route_stability(ctx):
    if ctx['doc_filter']:
        return None
    ans = _stability_answer(ctx['question'])
    return {'answer': ans, 'contexts': []} if ans else None


def _route_mail_intel(ctx):
    """v13.12.0 邮箱项目情报：遍历 Outlook 邮件，补 CR/计划里没有的项目信息（如 iOS 上架）。"""
    if ctx['doc_filter']:
        return None
    ans = None
    try:
        from services import mail_intel
        ans = mail_intel.answer_question(ctx['question'], user_id=ctx['user_id'])
    except Exception as e:
        logger.debug('邮箱项目情报路由失败，跳过: %s', e)
        return None
    if not ans:
        return None
    return {'answer': ans, 'contexts': []}


def _route_status_row(ctx):
    """单项目 CR / 状态：快照必答；明确要综述才走 LLM 综述（综述降级，v13.5.0）。

    v13.6.0 两段式：明确要综述时先 0.1s 吐实时快照，再续流 LLM 综述 —— 首字不再等模型 20+ 秒。
    """
    if ctx['doc_filter']:
        return None
    q = ctx['question']
    row = _status_row(q)
    if row is None:
        return None
    snap_ans, snap_ctxs = _project_cr_answer(row)
    if kb_synthesis.wants_summary(q):
        if ctx['kb'] is None:
            return None               # 快速路径不做综述，让主链路的同一张表走流式

        def _gen():
            # 第一段：实时快照（确定性，毫秒级）
            yield {"type": "status", "stage": "live",
                   "text": "已给出实时快照，正在串联知识库里的里程碑 / 风险 / 进展（约 20–40 秒）…"}
            yield {"type": "token", "token": snap_ans + "\n\n---\n\n"}
            # 第二段：LLM 综述（流式；命中缓存则秒回，数据刷新时先答上次的并在后台重算）
            for ev in kb_synthesis.synthesize_stream(ctx['kb'], q, row):
                if isinstance(ev, dict) and ev.get('type') == 'done' and ev.get('answer'):
                    # done.answer 是客户端最终显示口径（前端/评测以它为准）→ 把第一段快照拼回去
                    ev = dict(ev)
                    ev['answer'] = snap_ans + "\n\n---\n\n" + str(ev['answer'])
                yield ev
        return {'events': _gen()}
    if kb_synthesis.is_summary_question(q):
        # 「状态 / 最近 / 怎么样」这类宽泛问法：先 0.1s 给实时快照，想串知识库里程碑 / 风险再明说要综述
        name = row.get('project') or row.get('key') or '该项目'
        snap_ans += ('\n\n（以上是实时快照；想让我把知识库里的里程碑 / 风险 / 进展也串起来，'
                     '说「%s 状态综述」即可。）' % name)
    return {'answer': snap_ans, 'contexts': snap_ctxs}


def _route_brief(ctx):
    """v13.7.0 每日早报 / 会前简报：规则拼装，毫秒级。"""
    if ctx['doc_filter']:
        return None
    q = ctx['question'] or ''
    if not any(k in q for k in ('早报', '每日简报', '今日简报', '晨报', '会前简报')):
        return None
    from services import morning_brief
    scope = ''
    low = q.lower()
    for kw in ('santos', 'arceau', 'pasha', 'atlas', 'harmony', 'andes'):
        if kw in low:
            scope = kw
            break
    if '会前' in q:
        brief = morning_brief.build_meeting_brief(scope or 'Santos', user_id=ctx['user_id'])
    else:
        brief = morning_brief.build_brief(user_id=ctx['user_id'], scope=scope)
    return {'answer': brief['markdown'], 'contexts': []}


def _route_action_items(ctx):
    """v13.7.0 行动项/承诺追踪查询：直接读 action_items 表。"""
    if ctx['doc_filter']:
        return None
    q = ctx['question'] or ''
    if not any(k in q for k in ('行动项', '承诺追踪', '未闭环事项')):
        return None
    from services import action_items
    s = action_items.summary(ctx['user_id'])
    if not s['open']:
        return {'answer': '当前没有未闭环的行动项。', 'contexts': []}
    lines = [f"## 行动项（未闭环 {s['open']} 项：逾期 {s['counts']['overdue']}，"
             f"3 天内到期 {s['counts']['due_soon']}）", '']
    for it in (s['overdue'] + s['due_soon']):
        dl = it.get('days_left')
        tag = f"逾期 {abs(dl)} 天" if dl is not None and dl < 0 else (
            '今天到期' if dl == 0 else f"还有 {dl} 天")
        who = it.get('owner') or '未指定'
        lines.append(f"- **{it['title']}**（{who}，{it.get('due_date') or '无日期'}，{tag}）")
    if s['open_no_due']:
        lines.append(f"- 另有 {s['open_no_due']} 项未设截止日期，完整列表见「行动项」看板 /action-items")
    return {'answer': '\n'.join(lines), 'contexts': []}


def _route_one_pager(ctx):
    """v13.8.0 一页纸高管汇报：规则拼装，直接返回 Markdown。"""
    if ctx['doc_filter']:
        return None
    q = ctx['question'] or ''
    if not any(k in q for k in ('一页纸', '高管汇报', '一页汇报', 'executive one')):
        return None
    from services import one_pager
    scope = ''
    low = q.lower()
    for kw in ('santos', 'arceau', 'pasha', 'atlas', 'harmony', 'andes'):
        if kw in low:
            scope = kw
            break
    data = one_pager.build_one_pager(project=scope, user_id=ctx['user_id'])
    ans = data['markdown'] + '\n（页面 /one-pager 可一键导出 PPTX 并发邮件）'
    return {'answer': ans, 'contexts': []}


def _route_cr_approval(ctx):
    """v13.8.0 CR 审批助手：输入 CR 单号 → 审批表 + 中英意见草稿。"""
    if ctx['doc_filter']:
        return None
    q = ctx['question'] or ''
    from services import cr_approval
    ids = cr_approval.extract_ids(q)
    wants = any(k in q for k in ('审批', '合入', '意见', 'review', 'approve'))
    if not ids and not any(k in q for k in ('CR审批', 'CR 审批', '审批助手')):
        return None
    if ids and not wants:
        return None
    result = cr_approval.build_approval(ids)
    ans = result['markdown']
    if ids:
        ans += '\n（页面 /cr-approval 可批量输入并一键复制中英文审批意见）'
    return {'answer': ans, 'contexts': []}


def _route_plan_diff(ctx):
    """v13.8.0 计划变更 Diff：最近 N 天计划库节点改动。"""
    if ctx['doc_filter']:
        return None
    q = ctx['question'] or ''
    if not any(k in q for k in ('计划变更', '计划diff', '计划 diff', '计划改了什么', '计划变动',
                                '节点变更', '计划历史')):
        return None
    from services import plan_diff
    scope = ''
    low = q.lower()
    for kw in ('santos', 'arceau', 'pasha', 'atlas', 'harmony', 'andes'):
        if kw in low:
            scope = kw
            break
    changes = plan_diff.recent_changes(ctx['user_id'], days=14, scope=scope)
    if not changes:
        return {'answer': ('最近 14 天计划库没有记录到节点变更。\n'
                           '说明：计划库每次保存都会自动记录快照，下一次修改并保存计划后即可在这里看到 Diff。'),
                'contexts': []}
    lines = [f"## 计划变更（近 14 天，共 {len(changes)} 次）", '']
    lines += plan_diff.format_changes_markdown(changes, limit=12).splitlines()
    return {'answer': '\n'.join(lines), 'contexts': []}


def _route_milestone_ready(ctx):
    """v13.9.0 里程碑就绪度：计划库主里程碑倒计时 + BC 缺口 + 速率外推。"""
    if ctx['doc_filter']:
        return None
    q = ctx['question'] or ''
    low = q.lower()
    triggers = ('就绪度', '里程碑就绪', 'milestone ready', '能按期', '能否按期',
                '来得及', '按期吗', '能按时', '倒计时')
    related = any(k in low for k in ('里程碑', 'mr1', 'mr0', 'mr2'))
    ask_days = any(k in q for k in ('还剩', '剩多少天', '几天', '多久', '距离', '还有多少天'))
    if not (any(k in q for k in triggers) or (related and ask_days)):
        return None
    project = ''
    for kw in ('santos', 'arceau', 'pasha', 'atlas', 'harmony', 'andes'):
        if kw in low:
            project = kw
            break
    milestone = ''
    import re as _re
    m = _re.search(r'\b(MR\d\s*(?:start|FC|DF|CF|RRR)?)\b', q, _re.IGNORECASE)
    if m:
        milestone = m.group(1).strip()
    from services import milestone_ready
    data = milestone_ready.build_readiness(project=project, user_id=ctx['user_id'], milestone=milestone)
    ans = data['markdown']
    if data.get('primary'):
        ans += '\n（页面 /milestone-ready 可查看卡片并发送就绪度邮件）'
    return {'answer': ans, 'contexts': []}


def _route_inbox_brief(ctx):
    """v13.9.0 收件箱简报：本机 Outlook 未读邮件 → 需回复/待办/知会分类摘要。"""
    if ctx['doc_filter']:
        return None
    q = ctx['question'] or ''
    low = q.lower()
    if not any(k in q for k in ('收件箱', '未读邮件', '邮件简报', '未读的邮件')) and 'inbox' not in low:
        return None
    if any(k in q for k in ('发邮件', '发送', '发给', '转发', '回复邮件', '清空', '标记')):
        return None
    from services import inbox_brief
    data = inbox_brief.build_inbox_brief(user_id=ctx['user_id'])
    return {'answer': data['markdown'], 'contexts': []}


def _route_follow_up(ctx):
    """v13.10.0 等待回复雷达：已发送邮件里等待对方回复 ≥2 个工作日的清单 + 催办建议。"""
    if ctx['doc_filter']:
        return None
    q = ctx['question'] or ''
    low = q.lower()
    triggers = ('等待回复', '还没回复', '没回复', '未回复', '没回我', '没回邮件', '催一下', '催催', '催办',
                'follow up', 'follow-up', 'followup', '等回复', '回复了吗', '催进度')
    if not any(k in low for k in triggers):
        return None
    if any(k in q for k in ('收件箱简报', '未读邮件', '未读的邮件')):
        return None
    # 「催一下丰华」「跟进一下 OTA」→ 按收件人 / 主题筛选；「哪些邮件还没回复」→ 全量
    who = ''
    import re as _re
    m = _re.search(r'(?:催一下|催催|催办|跟进一下|跟进|催)\s*([^\s，。,.!！?？]{1,12})', q)
    if m:
        who = m.group(1).strip()
        who = _re.sub(r'(的事|的事情|一下|吧|呢|啊|邮件|进度)$', '', who).strip()
        if who in ('一下', '邮件', '进度', '回复', '进度吧'):
            who = ''
    if any(k in q for k in ('哪些', '有没有', '还有', '多少', '列表', '清单')):
        who = ''
    from services import follow_up
    data = follow_up.build_followups(user_id=ctx['user_id'], who=who)
    ans = data['markdown']
    if data.get('total'):
        ans += '\n（页面 /follow-ups 可逐封生成催办草稿并用本机 Outlook 发送，自动抄送自己）'
    return {'answer': ans, 'contexts': []}


def _route_contact_profile(ctx):
    """v13.11.0 沟通画像：按联系人统计发出 / 已回复 / 平均回复时长 / 未回复。"""
    if ctx['doc_filter']:
        return None
    q = ctx['question'] or ''
    triggers = ('谁经常不回', '谁总是不回', '谁不回邮件', '谁不回我', '不回邮件的人', '谁回复最快', '谁回复最慢',
                '回复最快', '回复最慢', '回复多快', '平均多久回', '沟通画像', '联系人画像', '联系人回复',
                '按人看', '按人统计', '回复统计', '回复情况')
    if not any(k in q for k in triggers):
        return None
    who = ''
    import re as _re
    if not any(k in q for k in ('谁', '哪些', '哪个', '多少人', '几个', '大家', '所有人', '全员')):
        m = _re.match(r'^\s*([\u4e00-\u9fffA-Za-z]{1,10}?)\s*(?:最近|平时|一般|平均|回复|多久|的|和|跟)', q)
        if m:
            cand = m.group(1).strip()
            if cand and cand not in ('我', '他', '她', '他们', '客户', '对方', '邮件', '大家'):
                who = cand
    from services import follow_up
    data = follow_up.build_contact_profiles(user_id=ctx['user_id'], who=who)
    ans = data['markdown']
    if data.get('total'):
        ans += '\n（页面 /follow-ups 切到「按人（回复画像）」可看全部联系人）'
    return {'answer': ans, 'contexts': []}


def _route_risk_radar(ctx):
    """v13.10.0 风险雷达：今日 vs 昨日快照 Δ 变化 + 临期/逾期计划节点。"""
    if ctx['doc_filter']:
        return None
    q = ctx['question'] or ''
    if not any(k in q for k in ('风险雷达', '今日风险', '风险变化', '新增风险', '比昨天', '风险有', '恶化')):
        return None
    from services import risk_radar
    data = risk_radar.build_risk_radar(user_id=ctx['user_id'])
    return {'answer': data['markdown'], 'contexts': []}


def _route_weekly_review(ctx):
    """v13.11.0 风险走势 / 周度复盘：近 7~14 天风险雷达记录的趋势与关键风险回顾。"""
    if ctx['doc_filter']:
        return None
    q = ctx['question'] or ''
    triggers = ('风险走势', '风险趋势', '本周风险', '这周风险', '本周质量回顾', '质量回顾',
                '周度复盘', '周复盘', '本周复盘', '本周总结', '周度回顾')
    if not any(k in q for k in triggers):
        return None
    from services import risk_radar
    days = 14 if any(k in q for k in ('两周', '14 天', '14天', '近两周')) else 7
    data = risk_radar.weekly_review(user_id=ctx['user_id'], days=days)
    return {'answer': data['markdown'], 'contexts': []}


def _route_today(ctx):
    """v13.10.0 今日总控台：主里程碑 + 行动项 + 等待回复 + 未读需回复 + 风险变化 + 计划变更。"""
    if ctx['doc_filter']:
        return None
    q = ctx['question'] or ''
    triggers = ('今日总控', '总控台', '今天要忙什么', '今日工作台', '今天重点', '今日概览',
                '今日总览', '今日待办', '今天要做什么', '今天有什么要处理', '今天重点是什么')
    if not any(k in q for k in triggers):
        return None
    from services import today_cockpit
    data = today_cockpit.build_today(user_id=ctx['user_id'])
    return {'answer': data['markdown'], 'contexts': []}


_DETERMINISTIC_ROUTES = (
    ('one_pager', _route_one_pager),
    ('cr_approval', _route_cr_approval),
    ('plan_diff', _route_plan_diff),
    ('milestone_ready', _route_milestone_ready),
    ('follow_up', _route_follow_up),
    ('contact_profile', _route_contact_profile),
    ('risk_radar', _route_risk_radar),
    ('weekly_review', _route_weekly_review),
    ('today', _route_today),
    ('inbox_brief', _route_inbox_brief),
    ('brief', _route_brief),
    ('action_items', _route_action_items),
    ('all_projects', _route_all_projects),
    ('compare', _route_compare),
    ('ebl', _route_ebl),
    ('plan_progress', _route_plan_progress),
    ('cr_trend', _route_cr_trend),
    ('stability', _route_stability),
    ('mail_intel', _route_mail_intel),
    ('status_row', _route_status_row),
)


def deterministic_route(question, user_id=1, doc_filter=None, kb=None):
    """按优先级表跑确定性回答；命中返回 {'route','answer','contexts','events'}，全部未命中返回 None。"""
    ctx = {'question': question or '', 'user_id': user_id,
           'doc_filter': doc_filter or [], 'kb': kb}
    for name, handler in _DETERMINISTIC_ROUTES:
        try:
            hit = handler(ctx)
        except Exception as e:
            logger.debug('确定性路由 %s 执行失败，跳过: %s', name, e)
            continue
        if hit:
            logger.info('确定性路由命中: %s | %s', name, ctx['question'][:40])
            return {'route': name, 'answer': hit.get('answer'),
                    'contexts': hit.get('contexts') or [], 'events': hit.get('events')}
    return None


# ==================== LLM 结果缓存 ====================
# 知识洞察 / 图谱每次请求都要调 LLM，单次 40~60s。
# 这里按「用户 + 文档集合签名 + 结果类型」缓存结果：
#   文档集合没变且缓存新鲜 -> 直接返回；
#   文档集合没变但缓存过期 -> 先返回旧结果，后台线程刷新（stale-while-revalidate）；
#   文档集合变了 -> 同步重算（保证新文档立刻能被反映）。
_KN_LLM_CACHE = {}
_KN_LLM_LOCK = threading.Lock()
_KN_LLM_TTL = 900  # 15 分钟


def _kb_signature(docs):
    """文档集合签名：标题/分类/片段数量任一变化即视为知识库变了"""
    return (
        len(docs),
        tuple(sorted(
            (str(d.get('title', '')), str(d.get('category', '')), int(d.get('chunk_count', 0) or 0))
            for d in docs
        )),
    )


def _cached_llm_payload(kind, user_id, docs, compute):
    """取缓存或计算。返回 (payload, cached_flag)。"""
    key = (kind, user_id)
    sig = _kb_signature(docs)
    now = time.time()
    with _KN_LLM_LOCK:
        entry = _KN_LLM_CACHE.get(key)

    if entry and entry['sig'] == sig:
        if now - entry['ts'] < _KN_LLM_TTL:
            return entry['payload'], True

        def _refresh():
            try:
                payload = compute()
            except Exception as e:  # 后台刷新失败不影响已返回的旧结果
                logger.warning(f"知识库 {kind} 后台刷新失败: {e}")
                return
            with _KN_LLM_LOCK:
                _KN_LLM_CACHE[key] = {'sig': sig, 'ts': time.time(), 'payload': payload}

        threading.Thread(target=_refresh, daemon=True).start()
        return entry['payload'], True

    payload = compute()
    with _KN_LLM_LOCK:
        _KN_LLM_CACHE[key] = {'sig': sig, 'ts': time.time(), 'payload': payload}
    return payload, False

def _get_db():
    """打开知识库元数据库；表缺失时自动补齐，避免整条入库链路 500。"""
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    _ensure_kb_tables(conn)
    return conn

def save_doc_meta(doc_id, title, category, tags='', file_hash='', chunk_count=0, user_id=1):
    conn = _get_db()
    c = conn.cursor()
    c.execute('SELECT version FROM knowledge_docs WHERE doc_id=?', (doc_id,))
    row = c.fetchone()
    if row:
        c.execute('UPDATE knowledge_docs SET title=?, category=?, tags=?, file_hash=?, chunk_count=?, updated_at=? WHERE doc_id=?',
                  (title, category, tags, file_hash, chunk_count, datetime.now(), doc_id))
    else:
        c.execute('INSERT INTO knowledge_docs (doc_id, title, category, tags, file_hash, chunk_count, user_id) VALUES (?,?,?,?,?,?,?)',
                  (doc_id, title, category, tags, file_hash, chunk_count, user_id))
    conn.commit()
    conn.close()

def save_chat_history(user_id, question, answer):
    conn = _get_db()
    c = conn.cursor()
    c.execute('INSERT INTO kb_chat_history (user_id, question, answer) VALUES (?,?,?)', (user_id, question, answer))
    conn.commit()
    conn.close()

def _get_chat_history_from_db(user_id, limit=20):
    """最近问答记录（最新在前）——前端「历史」展示与导出用；做上下文请用 _get_chat_context_turns。"""
    conn = _get_db()
    c = conn.cursor()
    c.execute('SELECT question, answer, created_at FROM kb_chat_history WHERE user_id=? ORDER BY id DESC LIMIT ?', (user_id, limit))
    rows = [dict(r) for r in c.fetchall()]
    conn.close()
    return rows


def _get_chat_context_turns(user_id, limit=8):
    """多轮上下文用的最近对话：时间正序（最早 → 最新），最新一条在最后。

    v13.4.8：以前直接把 _get_chat_history_from_db 的倒序列表传给知识库 / 智能体，
    `_build_prompt` 取 `[-MAX_HISTORY_TURNS:]` 实际拿到的是最旧几轮，`_retrieve` 的
    `reversed(history)` 第一问也变成最旧的一问——追问时上下文对不上。
    """
    return list(reversed(_get_chat_history_from_db(user_id, limit=limit)))


# ==================== 多轮上下文（v13.4.8 起；v13.5.0 逻辑迁到 services.conversation） ====================
# 这里只做薄封装：保留原函数名给路由与测试用，状态存储 / 合并 / 指代补全都在 conversation 模块。
def _rows_mentioned(rows, text):
    from services import conversation
    return conversation.rows_mentioned(rows, text)


def _context_project_name(question, recent):
    from services import conversation
    return conversation.context_project_name(question, recent)


def _resolve_followup(question, user_id, recent):
    """把用户这一句和上文接起来：先看上一轮是不是反问（短答合并回原问题），再补指代的项目名。"""
    from services import conversation
    return conversation.resolve_followup(user_id, question, recent)


def parse_csv_file(file_obj) -> str:
    """CSV 文件结构化解析，转为易理解的文本"""
    try:
        # 读取内容
        raw = file_obj.read()
        # 尝试多种编码
        for encoding in ['utf-8', 'gbk', 'gb2312', 'latin-1']:
            try:
                text = raw.decode(encoding)
                break
            except Exception:
                logger.debug("[silent] parse_csv_file 忽略异常", exc_info=True)
                continue
        
        # 用 csv 模块解析
        reader = csv.reader(io.StringIO(text))
        rows = list(reader)
        
        if len(rows) < 2:
            return f"CSV 文件内容:\n{text[:2000]}"
        
        headers = rows[0]
        data_rows = rows[1:]
        
        # 生成结构化描述
        result_parts = [
            f"【CSV 表格数据】",
            f"文件共 {len(data_rows)} 行数据，{len(headers)} 个字段",
            f"字段列表: {', '.join(headers)}",
            f"",
            f"=== 数据概览 ==="
        ]
        
        # 如果行数不多，逐行描述
        if len(data_rows) <= 50:
            for i, row in enumerate(data_rows[:50]):
                row_dict = {}
                for j, h in enumerate(headers):
                    if j < len(row):
                        row_dict[h] = row[j]
                # 转成易读格式
                line = " | ".join([f"{k}: {v}" for k, v in row_dict.items() if v.strip()])
                result_parts.append(f"第{i+1}行: {line}")
        else:
            # 行数多，统计关键字段分布
            result_parts.append(f"（数据较多，以下为前 20 行 + 字段统计）")
            for i, row in enumerate(data_rows[:20]):
                row_dict = {}
                for j, h in enumerate(headers):
                    if j < len(row):
                        row_dict[h] = row[j]
                line = " | ".join([f"{k}: {v}" for k, v in row_dict.items() if v.strip()])
                result_parts.append(f"第{i+1}行: {line}")
            
            # 统计每个字段的唯一值数量
            from collections import Counter
            for j, h in enumerate(headers):
                values = [row[j] for row in data_rows if j < len(row) and row[j].strip()]
                unique = len(set(values))
                result_parts.append(f"字段「{h}」: 共 {len(values)} 条有效数据，{unique} 个不同值")
                
                # 如果是分类字段（唯一值不多），统计每个值的数量
                if unique <= 20:
                    counter = Counter(values)
                    result_parts.append(f"  分布: " + "、".join([f"{k}={v}个" for k, v in counter.most_common()]))
        
        return "\n".join(result_parts)
    except Exception as e:
        logger.error(f"CSV 解析失败: {e}")
        # 降级为纯文本
        raw = file_obj.read()
        return raw.decode('utf-8', errors='ignore')



def parse_excel_file(file_obj) -> str:
    """Excel 文件结构化解析 - 识别甘特图/排计划格式"""
    try:
        import pandas as pd
        xls = pd.ExcelFile(file_obj)
        
        result_parts = [
            f"【Excel 表格数据】",
            f"文件包含 {len(xls.sheet_names)} 个工作表: {', '.join(xls.sheet_names)}",
            ""
        ]
        
        for sheet_name in xls.sheet_names:
            try:
                df = pd.read_excel(xls, sheet_name=sheet_name, header=None)
                result_parts.append(f"=== 工作表: {sheet_name} ===")
                
                if len(df) == 0:
                    result_parts.append("（空表，无数据）")
                    result_parts.append("")
                    continue
                
                # 尝试识别甘特图格式（前几行是时间节点表头）
                gantt_keywords = ['TR', 'EVB', 'EVT', 'DVT', 'PVT', 'CP1', 'CP2', 'SR5', 'SR6', 'Plan', 'CWV', 'Bring', 'launch', 'FC', 'CF', 'LC']
                header_row = None
                for i in range(min(5, len(df))):
                    row_vals = [str(v).strip() for v in df.iloc[i].values if pd.notna(v)]
                    match_count = sum(1 for kw in gantt_keywords if any(kw in v for v in row_vals))
                    if match_count >= 3:
                        header_row = i
                        break
                
                if header_row is not None:
                    # 甘特图格式：横向时间节点，纵向模块
                    file_name = os.path.basename(file_obj.name) if hasattr(file_obj, 'name') else 'Excel文件'
                    result_parts.append(f"【{file_name} - {sheet_name}工作表 - 项目计划/排期/Schedule】")
                    result_parts.append("（识别为甘特图/排计划格式）")
                    result_parts.append("")
                    
                    # 第一步：从表头行读取时间节点名
                    header_row_vals = df.iloc[header_row]
                    time_nodes = []  # [(col_idx, node_name)]
                    for j in range(2, df.shape[1]):
                        if pd.notna(header_row_vals.iloc[j]):
                            node_name = str(header_row_vals.iloc[j]).strip()
                            if node_name and node_name != 'nan':
                                time_nodes.append((j, node_name))
                    
                    # 第二步：逐行读取数据，模块名是合并单元格，向下继承
                    current_module = ""
                    
                    for i in range(header_row + 1, len(df)):
                        row = df.iloc[i]
                        
                        # 第一列：模块名（合并单元格，向下继承）
                        if pd.notna(row.iloc[0]):
                            current_module = str(row.iloc[0]).strip()
                            if current_module == 'nan':
                                current_module = ""
                        
                        # 第二列：Plan/CWV/Bring up 等行名
                        row_type = str(row.iloc[1]).strip() if len(row) > 1 and pd.notna(row.iloc[1]) else ""
                        if row_type == 'nan':
                            row_type = ""
                        
                        if not current_module:
                            continue
                        
                        # 第三列开始是日期值，用表头行的节点名对应
                        tasks = []
                        for col_idx, node_name in time_nodes:
                            if col_idx < len(row) and pd.notna(row.iloc[col_idx]):
                                val = row.iloc[col_idx]
                                # 格式化日期
                                if hasattr(val, 'strftime'):
                                    val_str = val.strftime('%Y-%m-%d')
                                else:
                                    val_str = str(val).strip()
                                if val_str and val_str != 'nan' and val_str != '':
                                    tasks.append(f"{node_name}: {val_str}")
                        
                        if tasks:
                            label = f"{current_module} - {row_type}" if row_type else current_module
                            result_parts.append(f"【{label}】")
                            result_parts.append("  " + "、".join(tasks))
                            result_parts.append("")
                else:
                    # 普通表格格式
                    result_parts.append(f"共 {len(df)} 行，{len(df.columns)} 列")
                    result_parts.append("")
                    
                    # 完整数据
                    result_parts.append("完整数据:")
                    for idx, row in df.iterrows():
                        row_str = " | ".join([f"{df.columns[j] if j < len(df.columns) else f'列{j}'}: {row.iloc[j]}" for j in range(len(row)) if pd.notna(row.iloc[j])])
                        if row_str.strip():
                            result_parts.append(f"第{idx+1}行: {row_str}")
                
                result_parts.append("")
            except Exception as sheet_err:
                result_parts.append(f"=== 工作表: {sheet_name}（读取失败: {str(sheet_err)[:50]}）===")
                result_parts.append("")
        
        return "\n".join(result_parts)
    except Exception as e:
        logger.error(f"Excel 解析失败: {e}")
        return f"Excel 解析失败: {str(e)}"

kb_bp = Blueprint('knowledge_base', __name__, url_prefix='/knowledge-base')


@kb_bp.route('/')
def index():
    """知识库主页"""
    return render_template('knowledge_base.html', nav_title='智能体')


@kb_bp.route('/api/archive', methods=['GET'])
def list_archive_versions():
    """列出某个文档的历史版本；不传 doc_id 时列出所有有归档的文档。"""
    import re
    from services import project_status_sync as sync

    doc_id = (request.args.get('doc_id') or '').strip()
    try:
        if doc_id:
            if not re.match(r'^[A-Za-z0-9_\-]+$', doc_id):
                return jsonify({"status": "error", "error": "doc_id 非法"}), 400
            versions = sync.list_archived(doc_id)
            return jsonify({"status": "success", "doc_id": doc_id, "versions": versions})

        base = sync.ARCHIVE_DIR
        docs = []
        if os.path.isdir(base):
            for name in sorted(os.listdir(base)):
                if not re.match(r'^[A-Za-z0-9_\-]+$', name):
                    continue
                versions = sync.list_archived(name)
                if versions:
                    docs.append({"doc_id": name, "count": len(versions), "latest": versions[0]["date"]})
        return jsonify({"status": "success", "documents": docs})
    except Exception as e:
        logger.error(f"列出历史版本失败: {e}")
        return jsonify({"status": "error", "error": str(e)}), 500


@kb_bp.route('/api/archive/<doc_id>/<date>', methods=['GET'])
def read_archive_version(doc_id, date):
    """读取某天的历史版本正文。"""
    import re
    from services import project_status_sync as sync

    if not re.match(r'^[A-Za-z0-9_\-]+$', doc_id) or not re.match(r'^\d{4}-\d{2}-\d{2}$', date):
        return jsonify({"status": "error", "error": "参数非法"}), 400
    try:
        datetime.strptime(date, '%Y-%m-%d')
    except ValueError:
        return jsonify({"status": "error", "error": "日期非法"}), 400

    base = os.path.abspath(sync.ARCHIVE_DIR)
    path = os.path.abspath(os.path.join(base, doc_id, date + '.md'))
    # 防目录穿越：解析后的绝对路径必须仍在归档目录内
    if not path.startswith(base + os.sep) or not os.path.isfile(path):
        return jsonify({"status": "error", "error": "历史版本不存在"}), 404
    try:
        with open(path, 'r', encoding='utf-8') as f:
            content = f.read()
        return jsonify({"status": "success", "doc_id": doc_id, "date": date,
                        "size": len(content), "content": content})
    except Exception as e:
        logger.error(f"读取历史版本失败: {e}")
        return jsonify({"status": "error", "error": str(e)}), 500


@kb_bp.route('/api/documents', methods=['GET'])
def list_documents():
    """列出所有文档（含版本/标签）"""
    try:
        user_id = getattr(g, 'user_id', 1) or 1
        kb = get_knowledge_base(user_id)
        docs = kb.list_documents()
        # 合并数据库元数据（一次查询建 map，逐条 SELECT 在文档多时也慢）
        conn = _get_db()
        try:
            rows = conn.execute(
                'SELECT doc_id, version, tags, updated_at FROM knowledge_docs WHERE user_id=?',
                (user_id,)).fetchall()
        finally:
            conn.close()
        meta_map = {r['doc_id']: r for r in rows}
        for d in docs:
            row = meta_map.get(d['doc_id'])
            if row:
                d['version'] = row['version']
                d['tags'] = row['tags'] or ''
                d['updated_at'] = row['updated_at']
            else:
                d['version'] = 1
                d['tags'] = ''
        return jsonify({"status": "success", "documents": docs})
    except Exception as e:
        logger.error(f"列出文档失败: {e}")
        return jsonify({"status": "error", "error": str(e)}), 500


@kb_bp.route('/api/documents', methods=['POST'])
def upload_document():
    """上传文档"""
    try:
        title = request.form.get('title', '')
        content = request.form.get('content', '')
        
        if not content:
            return jsonify({"status": "error", "error": "内容不能为空"}), 400
        
        if not title:
            title = f"文档_{len(content)}字"
        
        user_id = getattr(g, 'user_id', 1) or 1
        kb = get_knowledge_base(user_id)
        doc_id = f"doc_{os.urandom(4).hex()}"
        success = kb.add_document(doc_id, title, content)
        
        if success:
            return jsonify({
                "status": "success",
                "message": "文档上传成功",
                "doc_id": doc_id,
                "title": title
            })
        else:
            return jsonify({"status": "error", "error": "文档处理失败"}), 500
    except Exception as e:
        logger.error(f"上传文档失败: {e}")
        return jsonify({"status": "error", "error": str(e)}), 500


@kb_bp.route('/api/documents/<doc_id>', methods=['DELETE'])
def delete_document(doc_id):
    """删除文档"""
    try:
        user_id = getattr(g, 'user_id', 1) or 1
        kb = get_knowledge_base(user_id)
        success = kb.delete_document(doc_id)
        if success:
            return jsonify({"status": "success", "message": "删除成功"})
        else:
            return jsonify({"status": "error", "error": "删除失败"}), 500
    except Exception as e:
        logger.error(f"删除文档失败: {e}")
        return jsonify({"status": "error", "error": str(e)}), 500


def detect_intent(question):
    """快速判断用户意图：question/remember/forget/list"""
    remember_keywords = ['记得', '记住', '要记得', '切记', '提醒我', '你要记住', '你要记得', '别忘了']
    forget_keywords = ['忘记', '删掉', '忘了']
    list_keywords = ['你记住了什么', '你记住了哪些', '你的记忆', '你知道什么']
    
    if any(kw in question for kw in forget_keywords):
        fact = question.replace('忘记','').replace('删掉','').replace('忘了','').strip('，,：: ')
        return 'forget', fact
    if any(kw in question for kw in list_keywords):
        return 'list', None
    # 冲突选择："以1为准"/"选2"/"选A"
    if any(kw in question for kw in remember_keywords) or '为准' in question or question.strip().startswith('选'):
        fact = question
        for prefix in ['你要记得', '你要记住', '要记得', '记住：', '记住:', '记住', '记得：', '记得:', '记得']:
            if fact.startswith(prefix):
                fact = fact[len(prefix):]
                break
        return 'remember', fact.strip('，,：: ')
    return 'question', None


@kb_bp.route('/api/ask', methods=['POST'])
def ask():
    """智能问答"""
    try:
        data = request.get_json()
        question = data.get('question', '').strip()
        
        if not question:
            return jsonify({"status": "error", "error": "问题不能为空"}), 400
        
        user_id = getattr(g, 'user_id', 1) or 1
        # @ 引用：前端选中的文档 id 列表，检索只在指定文档内进行
        doc_filter = [d for d in (data.get('doc_filter') or []) if isinstance(d, str) and d.strip()]
        kb = get_knowledge_base(user_id)

        # 智能体模式（前端开关 agent: true）：确定性可秒回的先用规则直达，
        # 其余才走工具调用智能体；失败则退回下面的普通链路
        if _wants_kb_agent(data):
            fast = _fast_deterministic_answer(question, user_id, doc_filter)
            if fast:
                ans, ctxs = fast
                save_chat_history(user_id, question, ans)
                return jsonify({"status": "success", "answer": ans,
                                "contexts": ctxs or [], "citations": [],
                                "insufficient": False,
                                "suggestions": build_suggestions(question, ctxs or [])})
            agent_res = _kb_agent_sync(question, user_id, doc_filter)
            if agent_res:
                save_chat_history(user_id, question, agent_res['answer'])
                return jsonify({"status": "success", "answer": agent_res['answer'],
                                "contexts": agent_res['contexts'], "citations": [],
                                "insufficient": False,
                                "suggestions": build_suggestions(question, agent_res['contexts'])})

        if _wants_all_projects(question):
            answer, contexts = _all_projects_answer(question)
            save_chat_history(user_id, question, answer)
            return jsonify({"status": "success", "answer": answer, "contexts": contexts,
                            "citations": [], "insufficient": False,
                            "suggestions": build_suggestions(question, contexts)})

        # 多项目对比（Santos vs Pasha 谁风险更高）
        cmp_rows = [] if doc_filter else _compare_rows(question)
        if cmp_rows:
            result = kb_synthesis.synthesize_compare(kb, question, cmp_rows)
            save_chat_history(user_id, question, result["answer"])
            return jsonify({"status": "success", "answer": result["answer"],
                            "contexts": result["contexts"],
                            "citations": result.get("citations", []),
                            "insufficient": False,
                            "suggestions": build_suggestions(question, result["contexts"])})

        # EBL / DOU（使用天数）：直接读 EBL 快照，避免检索到几个月前的旧异常文档
        ebl_ans = None if doc_filter else _ebl_answer(question)
        if ebl_ans:
            save_chat_history(user_id, question, ebl_ans)
            return jsonify({"status": "success", "answer": ebl_ans,
                            "contexts": [], "citations": [], "insufficient": False,
                            "suggestions": build_suggestions(question, [])})

        # 计划进度（bringup / 里程碑 / 完成度）：直接读计划模块算百分比，秒回
        plan_ans = None if doc_filter else _plan_progress_answer(question, user_id)
        if plan_ans:
            save_chat_history(user_id, question, plan_ans)
            return jsonify({"status": "success", "answer": plan_ans,
                            "contexts": [], "citations": [], "insufficient": False,
                            "suggestions": build_suggestions(question, [])})

        # CR 新增 / 解决趋势（近 N 天）：读快照 daily_stats，直接给汇总 + 明细表
        trend_ans = None if doc_filter else _cr_trend_answer(question)
        if trend_ans:
            save_chat_history(user_id, question, trend_ans)
            return jsonify({"status": "success", "answer": trend_ans,
                            "contexts": [], "citations": [], "insufficient": False,
                            "suggestions": build_suggestions(question, [])})

        # 稳定性问题（死机 / 重启 / 冻屏 / 崩溃）：直接读快照的 stability 专项
        stab_ans = None if doc_filter else _stability_answer(question)
        if stab_ans:
            save_chat_history(user_id, question, stab_ans)
            return jsonify({"status": "success", "answer": stab_ans,
                            "contexts": [], "citations": [], "insufficient": False,
                            "suggestions": build_suggestions(question, [])})

        # 单项目 CR / 状态：纯查数秒回确定性答案；「最近状态 / 风险 / 进展」类走综述
        row = _status_row(question)
        if row is not None:
            result = None
            if kb_synthesis.is_summary_question(question):
                result = kb_synthesis.synthesize(kb, question, row)
            if result is None:
                answer, contexts = _project_cr_answer(row)
                result = {"answer": answer, "contexts": contexts, "citations": [], "insufficient": False}
            save_chat_history(user_id, question, result["answer"])
            return jsonify({"status": "success", "answer": result["answer"],
                            "contexts": result["contexts"],
                            "citations": result.get("citations", []),
                            "insufficient": result.get("insufficient", False),
                            "suggestions": build_suggestions(question, result["contexts"])})

        # 状态类问题没点名项目 → 先反问，别乱猜一个项目
        clarify = None if row is not None else _clarify_projects(question)
        if clarify:
            save_chat_history(user_id, question, clarify)
            return jsonify({"status": "success", "answer": clarify, "contexts": [],
                            "citations": [], "insufficient": False,
                            "suggestions": build_suggestions(question, [])})

        # 学习：LLM判断用户意图 + 智能提取
        learn_match = None
        forget_match = None
        list_facts = False
        
        intent, fact_extracted = detect_intent(question)
        # 关键词没命中时LLM兜底
        if intent == 'question' and any(kw in question for kw in ['应该', '以后', '注意', '不要', '必须']):
            try:
                classify_prompt = ("判断意图：question/remember/forget/list。用户这句话：" + question + "。只回复一个词")
                intent_raw = get_llm_response(classify_prompt, system="只回复一个英文词", temperature=0.1).strip().lower()
                if 'remember' in intent_raw:
                    intent = 'remember'
                    fact_extracted = question
            except Exception:
                logger.debug("[silent] ask 忽略异常", exc_info=True)
        
        if 'remember' in intent:
            fact = fact_extracted if fact_extracted else question
            fact = fact.strip().rstrip('。.！!')
            if fact:
                conn = _get_db()
                cur = conn.cursor()
                cur.execute('SELECT fact FROM user_facts WHERE user_id=?', (user_id,))
                existing = [r[0] for r in cur.fetchall()]
                is_duplicate = False
                is_conflict = False
                def _ngram_sim(a, b):
                    sa = set(a[i:i+2] for i in range(len(a)-1))
                    sb = set(b[i:i+2] for i in range(len(b)-1))
                    if not sa or not sb: return 0
                    return len(sa & sb) / max(len(sa | sb), 1)
                for old_f in existing:
                    overlap = _ngram_sim(old_f, fact)
                    if overlap > 0.5:
                        is_duplicate = True
                        if old_f != fact:
                            is_conflict = True
                            cur.execute('UPDATE user_facts SET fact=? WHERE user_id=? AND fact=?', (fact, user_id, old_f))
                if not is_duplicate:
                    cur.execute('INSERT INTO user_facts (user_id, fact) VALUES (?,?)', (user_id, fact))
                conn.commit()
                conn.close()
                if is_conflict:
                    learn_match = '已更新：' + fact
                elif is_duplicate:
                    learn_match = '已记住：' + fact
                else:
                    learn_match = fact
        elif 'forget' in intent:
            fact = fact_extracted if fact_extracted else question.replace('忘记', '').replace('删掉', '').strip('，,：: ')
            if fact:
                conn = _get_db()
                cur = conn.cursor()
                cur.execute('DELETE FROM user_facts WHERE user_id=? AND fact LIKE ?', (user_id, f'%{fact}%'))
                deleted = cur.rowcount
                conn.commit()
                conn.close()
                forget_match = fact if deleted > 0 else None
        elif 'list' in intent:
            list_facts = True
        
        # 把用户自定义事实加入上下文
        conn = _get_db()
        cur = conn.cursor()
        cur.execute('SELECT fact FROM user_facts WHERE user_id=? ORDER BY id DESC LIMIT 50', (user_id,))
        facts = [r[0] for r in cur.fetchall()]
        conn.close()
        
        if learn_match:
            if learn_match.startswith('已更新：'):
                answer = '好的，我更新了这条记忆：' + learn_match[4:] + '。'
            else:
                answer = '好的，我记住了：' + learn_match + '。之后回答会参考这个信息。'
            result = {'answer': answer, 'contexts': []}
        elif forget_match:
            answer = f'好的，我已经忘记了关于"{forget_match}"的记忆。'
            result = {'answer': answer, 'contexts': []}
        elif list_facts:
            conn = _get_db()
            cur = conn.cursor()
            cur.execute('SELECT fact FROM user_facts WHERE user_id=? ORDER BY id DESC LIMIT 50', (user_id,))
            facts_list = [r[0] for r in cur.fetchall()]
            conn.close()
            if facts_list:
                answer = '我记住了以下事实：\n' + '\n'.join([f'{i+1}. {f}' for i, f in enumerate(facts_list)])
            else:
                answer = '目前还没有记住任何事实。你可以说"记住：XXX"来教我。'
            result = {'answer': answer, 'contexts': []}
        else:
            # 检索用原始问题，facts只加到LLM prompt；历史按时间正序传（v13.4.8）
            recent = _get_chat_context_turns(user_id, limit=10)
            _lb = [b for b in (kb_synthesis.metric_block(question),
                               kb_synthesis.ebl_block(question)) if b]
            result = kb.ask(question, extra_facts=facts, history=recent,
                            live_block='\n\n'.join(_lb) or None)
        
        # 保存到历史
        save_chat_history(user_id, question, result['answer'])
        
        return jsonify({
            "status": "success",
            "answer": result['answer'],
            "contexts": result['contexts'],
            "citations": result.get('citations', []),
            "insufficient": result.get('insufficient', False),
            "suggestions": build_suggestions(question, result.get('contexts'))
        })
    except Exception as e:
        logger.error(f"问答失败: {e}")
        return jsonify({"status": "error", "error": str(e)}), 500


@kb_bp.route('/api/ask-stream', methods=['POST'])
def ask_stream_route():
    """流式问答（SSE）：检索后逐token返回，首字延迟低"""
    import json as _json
    data = request.get_json(silent=True) or {}
    question = (data.get('question') or '').strip()
    if not question:
        return jsonify({"status": "error", "error": "问题不能为空"}), 400
    user_id = getattr(g, 'user_id', 1) or 1
    # @ 引用：前端选中的文档 id 列表，检索只在指定文档内进行
    doc_filter = [d for d in (data.get('doc_filter') or []) if isinstance(d, str) and d.strip()]
    kb = get_knowledge_base(user_id)

    def sse(obj):
        return f"data: {_json.dumps(obj, ensure_ascii=False)}\n\n"

    def generate():
        nonlocal question
        try:
            # v13.4.8 多轮上下文：最近对话（时间正序，最新在最后）+ 短答合并 + 指代补全项目名。
            # 合并 / 补全后的 question 照常走下面的直达与智能体链路，历史记录也存合并后的问题，
            # 下一轮追问时还能接着用。
            recent = _get_chat_context_turns(user_id, limit=8)
            question = _resolve_followup(question, user_id, recent)
            # 统一智能体（前端默认 agent: true）：既能查数据/知识库，也能发邮件、生成计划、写笔记等。
            # 纯问答且确定性可秒回的先规则直达（不让模型白跑）；任务类请求必须交给智能体真的执行。
            if _wants_kb_agent(data):
                try:
                    from services import unified_agent as _ua
                except Exception as _e:
                    _ua = None
                    logger.debug('unified_agent 导入失败: %s', _e)
                if _ua is not None:
                    _is_action = _ua.has_action_intent(question)
                    if not _is_action:
                        _fast = _fast_deterministic_answer(question, user_id, doc_filter)
                        if _fast:
                            _fans, _fctx = _fast
                            yield sse({"type": "token", "token": _fans})
                            yield sse({"type": "done", "contexts": _fctx or [], "citations": [],
                                       "insufficient": False,
                                       "suggestions": build_suggestions(question, _fctx or [])})
                            save_chat_history(user_id, question, _fans)
                            return
                    _agent_answer, _agent_ctx, _agent_steps, _agent_failed = '', [], [], False
                    _agent_streamed = False
                    # v13.3.40：纯文档 / 概念类问答（没有数据类意图）不绕智能体——小模型常常不调工具、
                    # 白跑两轮 LLM 再回退（实测每题多花 5~6 秒）；直接落到下方知识库 RAG 流式链路。
                    # 任务请求（发邮件/建计划/记笔记）和要查项目数据的问题才交给智能体循环。
                    if _is_action or _ua.needs_tool_agent(question):
                        try:
                            for ev in _ua.run_stream(question, user_id=user_id, doc_filter=doc_filter,
                                                     history=recent):
                                et = ev.get('type')
                                if et == 'status':
                                    yield sse({"type": "status", "stage": ev.get('stage') or 'read',
                                               "text": ev.get('text') or ''})
                                elif et == 'token':
                                    _tok = ev.get('token') or ''
                                    if _tok:
                                        _agent_streamed = True
                                        yield sse({"type": "token", "token": _tok})
                                elif et == 'tool':
                                    yield sse({"type": "tool", "name": ev.get('name') or '',
                                               "label": ev.get('label') or '',
                                               "status": ev.get('status') or 'done'})
                                elif et == 'confirm':
                                    yield sse({"type": "confirm", "confirm_id": ev.get('confirm_id') or '',
                                               "tool": ev.get('tool') or '',
                                               "label": ev.get('label') or '',
                                               "details": ev.get('details') or ''})
                                elif et == 'ping':
                                    yield ': ping\n\n'
                                elif et == 'final':
                                    _agent_answer = ev.get('answer') or ''
                                    _agent_ctx = ev.get('contexts') or []
                                    _agent_steps = ev.get('steps') or []
                                elif et == 'error':
                                    logger.info('统一智能体失败，退回普通链路: %s', ev.get('error'))
                                    _agent_failed = True
                        except Exception as _e:
                            logger.warning('统一智能体异常，退回普通链路: %s', _e)
                            _agent_failed = True
                        if _agent_answer and not _agent_failed:
                            if not _agent_streamed:
                                yield sse({"type": "token", "token": _agent_answer})
                            # v13.6.0：done 附带最终回答 —— 模型边生成边流出的「草稿」可能和最终结论不一致
                            # （如已取消的发邮件被说成「已发送」），前端/客户端以 done.answer 为准替换显示
                            yield sse({"type": "done", "contexts": _agent_ctx, "citations": [],
                                       "insufficient": False, "steps": _agent_steps,
                                       "answer": _agent_answer,
                                       "suggestions": build_suggestions(question, _agent_ctx)})
                            save_chat_history(user_id, question, _agent_answer)
                            return
                        if _agent_streamed:
                            # 正文已经边生成边发给前端了：不能再回退到普通链路重答一遍（界面会追加第二段回答）
                            yield sse({"type": "done", "contexts": _agent_ctx, "citations": [],
                                       "insufficient": False, "steps": _agent_steps,
                                       "suggestions": build_suggestions(question, _agent_ctx)})
                            return
                    else:
                        logger.debug('纯文档问答跳过统一智能体，直接走知识库 RAG: %s', question[:40])

            # 确定性问答（优先级表 _DETERMINISTIC_ROUTES）：全项目 / 对比 / EBL / 计划进度 / CR 趋势 /
            # 稳定性 / 单项目状态（明确要综述才流式综述，否则先 0.1s 给快照）。@ 引用文档时表内自动跳过。
            hit = deterministic_route(question, user_id=user_id, doc_filter=doc_filter, kb=kb)
            if hit:
                if hit.get('events') is not None:
                    full = ''
                    for ev in hit['events']:
                        if ev.get("type") == "token":
                            full += ev["token"]
                        yield sse(ev)
                    save_chat_history(user_id, question, full)
                    return
                _det_ans = hit.get('answer') or ''
                _det_ctxs = hit.get('contexts') or []
                yield sse({"type": "token", "token": _det_ans})
                yield sse({"type": "done", "contexts": _det_ctxs, "citations": [],
                           "insufficient": False,
                           "suggestions": build_suggestions(question, _det_ctxs)})
                save_chat_history(user_id, question, _det_ans)
                return

            # 状态类问题没点名项目 → 反问哪个项目
            clarify = None if doc_filter else _clarify_projects(question)
            if clarify:
                # v13.4.8：记住「上一轮是反问」，用户下一句短答（「Santos」）自动合并回原问题再查
                # v13.5.0：状态落库（conversation_state），服务重启后仍能接上
                try:
                    from services import conversation as _conv_mt
                    _conv_mt.note_clarify(user_id, question, clarify)
                except Exception as _e:
                    logger.debug('记录待澄清追问失败: %s', _e)
                yield sse({"type": "token", "token": clarify})
                yield sse({"type": "done", "contexts": [], "citations": [], "insufficient": False,
                           "suggestions": build_suggestions(question, [])})
                save_chat_history(user_id, question, clarify)
                return

            # 学习意图识别（remember/forget/list），命中则直接返回整句
            intent, fact_extracted = detect_intent(question)
            direct_answer = None
            if intent == 'question' and any(kw in question for kw in ['应该', '以后', '注意', '不要', '必须']):
                try:
                    raw = get_llm_response("判断意图：question/remember/forget/list。用户这句话：" + question + "。只回复一个词", system="只回复一个英文词", temperature=0.1).strip().lower()
                    if 'remember' in raw:
                        intent, fact_extracted = 'remember', question
                except Exception as e:
                    logger.debug('忽略异常: %s', e)

            if 'remember' in intent:
                fact = (fact_extracted or question).strip().rstrip('。.！!')
                if fact:
                    conn = _get_db(); cur = conn.cursor()
                    cur.execute('SELECT fact FROM user_facts WHERE user_id=?', (user_id,))
                    existing = [r[0] for r in cur.fetchall()]
                    dup, conflict = False, False
                    def _gsim(a, b):
                        sa = set(a[i:i+2] for i in range(len(a)-1)); sb = set(b[i:i+2] for i in range(len(b)-1))
                        return len(sa & sb)/max(len(sa | sb), 1) if sa and sb else 0
                    for of in existing:
                        if _gsim(of, fact) > 0.5:
                            dup = True
                            if of != fact:
                                conflict = True
                                cur.execute('UPDATE user_facts SET fact=? WHERE user_id=? AND fact=?', (fact, user_id, of))
                    if not dup:
                        cur.execute('INSERT INTO user_facts (user_id, fact) VALUES (?,?)', (user_id, fact))
                    conn.commit(); conn.close()
                    direct_answer = ('好的，我更新了这条记忆：' + fact + '。') if conflict else ('好的，我记住了：' + fact + '。之后回答会参考这个信息。')
            elif 'forget' in intent:
                fact = fact_extracted or question.replace('忘记', '').replace('删掉', '').strip('，,：: ')
                if fact:
                    conn = _get_db(); cur = conn.cursor()
                    cur.execute('DELETE FROM user_facts WHERE user_id=? AND fact LIKE ?', (user_id, f'%{fact}%'))
                    deleted = cur.rowcount; conn.commit(); conn.close()
                    if deleted:
                        direct_answer = f'好的，我已经忘记了关于"{fact}"的记忆。'
            elif 'list' in intent:
                conn = _get_db(); cur = conn.cursor()
                cur.execute('SELECT fact FROM user_facts WHERE user_id=? ORDER BY id DESC LIMIT 50', (user_id,))
                fl = [r[0] for r in cur.fetchall()]; conn.close()
                direct_answer = ('我记住了以下事实：\n' + '\n'.join(f'{i+1}. {x}' for i, x in enumerate(fl))) if fl else '目前还没有记住任何事实。你可以说"记住：XXX"来教我。'

            if direct_answer is not None:
                yield sse({"type": "token", "token": direct_answer})
                yield sse({"type": "done", "contexts": []})
                save_chat_history(user_id, question, direct_answer)
                return

            conn = _get_db(); cur = conn.cursor()
            cur.execute('SELECT fact FROM user_facts WHERE user_id=? ORDER BY id DESC LIMIT 50', (user_id,))
            facts = [r[0] for r in cur.fetchall()]; conn.close()
            # 上面的 recent（时间正序）已取好，RAG 链路直接复用，不再查成倒序

            final_answer_parts = []
            final_contexts = []
            final_suggestions = []
            _live_blocks = []
            if not doc_filter:
                # 指标类：项目助手快照里对应模块的未解决 CR；EBL/续航：EBL 页同步的真实曲线
                for _blk in (kb_synthesis.metric_block(question), kb_synthesis.ebl_block(question)):
                    if _blk:
                        _live_blocks.append(_blk)
            _live_block = '\n\n'.join(_live_blocks) or None

            for ev in kb.ask_stream(question, extra_facts=facts, history=recent,
                                    doc_filter=doc_filter,
                                    live_block=_live_block):
                et = ev.get("type")
                if et == "status":
                    yield sse(ev)
                elif et == "token":
                    final_answer_parts.append(ev["token"])
                    yield sse(ev)
                elif et == "empty":
                    msg = "知识库中没有找到相关信息，请先上传文档。"
                    final_answer_parts.append(msg)
                    yield sse({"type": "token", "token": msg})
                elif et == "done":
                    final_contexts = ev.get("contexts", [])
                    final_suggestions = ev.get("suggestions", [])
                    yield sse({"type": "done", "contexts": final_contexts,
                               "citations": ev.get("citations", []),
                               "insufficient": ev.get("insufficient", False),
                               "answer": ev.get("answer") or "".join(final_answer_parts),
                               "suggestions": final_suggestions})
            save_chat_history(user_id, question, "".join(final_answer_parts))
        except Exception as e:
            logger.error(f"流式问答失败: {e}")
            msg = str(e)
            if '401' in msg or 'Unauthorized' in msg:
                msg = ('模型 API Key 无效或已过期（401），数据类问题可直接问我'
                       '（如「所有项目状态」「Santos 未解决」），文档问答请先到「AI 助手」页更新 API Key。')
            yield sse({"type": "error", "error": msg})

    return Response(generate(), mimetype='text/event-stream',
                    headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no', 'Connection': 'keep-alive'})


@kb_bp.route('/api/agent/confirm', methods=['POST'])
def agent_confirm_route():
    """统一智能体写操作确认：{'confirm_id': ..., 'approved': true/false} → 放行/取消等待中的动作。"""
    data = request.get_json(silent=True) or {}
    confirm_id = str(data.get('confirm_id') or '').strip()
    if not confirm_id:
        return jsonify({"status": "error", "error": "缺少 confirm_id"}), 400
    approved = bool(data.get('approved'))
    user_id = getattr(g, 'user_id', 1) or 1
    try:
        from services import unified_agent
    except Exception as e:
        logger.error('unified_agent 导入失败: %s', e)
        return jsonify({"status": "error", "error": "智能体模块不可用"}), 500
    if unified_agent.resolve_confirmation(confirm_id, approved, user_id=user_id):
        return jsonify({"status": "success", "approved": approved})
    # v13.6.0 确认卡片持久化：服务重启后内存等待已丢失，用落库记录收尾（取消直接取消；确认则由服务端补执行）
    res = unified_agent.resolve_persisted_confirmation(confirm_id, approved, user_id=user_id) or {}
    if res.get('ok'):
        return jsonify({"status": "success", "approved": approved, "persisted": True,
                        "executed": bool(res.get('executed')),
                        "result": res.get('result') or ''})
    return jsonify({"status": "error",
                    "error": res.get('reason') or "确认已失效（超时或已处理），请重新提问"}), 404


@kb_bp.route('/api/upload-file', methods=['POST'])
def upload_file():
    """上传文件"""
    try:
        # 显式大小预检：给出清晰中文提示，避免 Werkzeug 原始 413 英文文本
        _max_len = current_app.config.get('MAX_CONTENT_LENGTH') or 0
        if _max_len and request.content_length and request.content_length > _max_len:
            return jsonify({"status": "error",
                            "error": f"文件过大（约 {request.content_length // 1024 // 1024}MB），最大支持 {_max_len // 1024 // 1024}MB。含大量截图的 Excel 建议先移除表内图片或拆分工作表后再上传。"}), 413
        if 'file' not in request.files:
            return jsonify({"status": "error", "error": "没有文件"}), 400

        file = request.files['file']
        if file.filename == '':
            return jsonify({"status": "error", "error": "没有选择文件"}), 400
        
        filename = file.filename
        ext = os.path.splitext(filename)[1].lower()
        
        # 图片文件 - 用多模态 AI 识别
        if ext in ['.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp']:
            image_bytes = file.read()
            image_format = ext[1:]  # 去掉点号
            
            # 调用多模态 AI 识别图片内容
            recognized_content = analyze_image_with_ai(image_bytes, image_format)
            
            if not recognized_content or recognized_content.startswith('图片识别失败'):
                return jsonify({"status": "error", "error": recognized_content}), 500
            
            content = f"【图片识别结果】\n文件: {filename}\n\n{recognized_content}"
            title = os.path.splitext(filename)[0]
        elif ext == '.csv':
            # CSV 结构化解析
            content = parse_csv_file(file)
            title = os.path.splitext(filename)[0]
        elif ext in ['.xlsx', '.xls']:
            # Excel 结构化解析
            content = parse_excel_file(file)
            title = os.path.splitext(filename)[0]
        elif ext in ['.txt', '.md']:
            content = file.read().decode('utf-8', errors='ignore')
            title = os.path.splitext(filename)[0]
        elif ext == '.pdf':
            try:
                import PyPDF2
                reader = PyPDF2.PdfReader(file)
                content = "\n".join([page.extract_text() for page in reader.pages])
            except ImportError:
                return jsonify({"status": "error", "error": "PDF 解析库未安装"}), 500
        elif ext in ['.doc', '.docx']:
            try:
                from docx import Document
                doc = Document(file)
                content = "\n".join([p.text for p in doc.paragraphs])
            except ImportError:
                return jsonify({"status": "error", "error": "Word 解析库未安装"}), 500
        else:
            return jsonify({"status": "error", "error": f"不支持的文件格式: {ext}"}), 400
        
        if not content.strip():
            return jsonify({"status": "error", "error": "文件内容为空"}), 400
        
        user_id = getattr(g, 'user_id', 1) or 1
        kb = get_knowledge_base(user_id)
        doc_id = f"doc_{os.urandom(4).hex()}"
        title = os.path.splitext(filename)[0]
        success = kb.add_document(doc_id, title, content)
        
        # 保存原始文件到磁盘，供下载
        saved_path = ""
        try:
            upload_dir = os.path.join('data', 'kb_files', f'user_{user_id}')
            os.makedirs(upload_dir, exist_ok=True)
            safe_name = filename.replace('/', '_').replace('\\', '_')
            saved_path = os.path.join(upload_dir, f'{doc_id}_{safe_name}')
            file.seek(0)
            file.save(saved_path)
        except Exception as e:
            logger.warning(f"保存原始文件失败: {e}")
        
        if success:
            # 记录文件路径到数据库
            conn = _get_db()
            cur = conn.cursor()
            # 同名上传会替换旧文档，元数据也要同步清掉旧行，避免文档列表出现重复条目
            cur.execute('DELETE FROM knowledge_docs WHERE user_id=? AND title=? AND doc_id<>?',
                        (user_id, title, doc_id))
            cur.execute('INSERT OR IGNORE INTO knowledge_docs (doc_id, user_id, title, file_path, file_name) VALUES (?,?,?,?,?)',
                       (doc_id, user_id, title, saved_path, filename))
            conn.commit()
            conn.close()

            # 异步备份到 OneDrive
            if saved_path:
                try:
                    import threading as _th
                    from services import onedrive as _onedrive
                    def _sync_onedrive():
                        try:
                            if _onedrive.is_backup_available(user_id):
                                _onedrive.upload_file(user_id, saved_path, f'{doc_id}_{filename}')
                        except Exception as _exc:
                            logger.warning('自动备份到 OneDrive 失败: %s', _exc)
                    _th.Thread(target=_sync_onedrive, daemon=True).start()
                except Exception as e:
                    logger.debug('忽略异常: %s', e)

            return jsonify({
                "status": "success",
                "message": "文件上传成功",
                "doc_id": doc_id,
                "title": title,
                "size": len(content)
            })
        else:
            return jsonify({"status": "error", "error": "文档处理失败"}), 500
    except RequestEntityTooLarge:
        _max_len = current_app.config.get('MAX_CONTENT_LENGTH') or 0
        mb = _max_len // 1024 // 1024 if _max_len else 1024
        return jsonify({"status": "error", "error": f"文件过大，最大支持 {mb}MB。含大量截图的 Excel 建议先移除表内图片或拆分工作表后再上传。"}), 413
    except Exception as e:
        logger.error(f"文件上传失败: {e}")
        return jsonify({"status": "error", "error": str(e)}), 500


@kb_bp.route('/api/sync-cr', methods=['POST'])
def sync_cr_to_kb():
    """将 CR 分析数据同步到数据源（每个项目一条，覆盖该项目最新一份）。"""
    try:
        data = request.get_json()
        if not data:
            return jsonify({"status": "error", "error": "没有数据"}), 400
        user_id = getattr(g, 'user_id', 1) or 1
        from services import kb_sources
        result = kb_sources.upsert_cr(data, user_id)
        if result.get('status') != 'success':
            return jsonify({"status": "error",
                            "error": result.get('error') or '同步失败'}), 500
        return jsonify({
            "status": "success",
            "message": "CR 数据已同步到数据源",
            "project": result['source']['name'],
            "source_id": result['source']['id'],
            "size": result.get('chars', 0),
        })
    except Exception as e:
        logger.error(f"CR 同步失败: {e}")
        return jsonify({"status": "error", "error": str(e)}), 500



@kb_bp.route('/api/chat-history', methods=['GET'])
def get_chat_history_api():
    """获取历史问答记录（最新在前）；?limit=N 可限制条数（默认 50，最多 200）。"""
    try:
        user_id = getattr(g, 'user_id', 1) or 1
        try:
            limit = max(1, min(int(request.args.get('limit') or 50), 200))
        except (TypeError, ValueError):
            limit = 50
        history = _get_chat_history_from_db(user_id, limit=limit)
        return jsonify({"status": "success", "history": history})
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500


@kb_bp.route('/api/export', methods=['GET'])
def export_chat():
    """导出对话历史为Markdown"""
    try:
        user_id = getattr(g, 'user_id', 1) or 1
        history = _get_chat_history_from_db(user_id, limit=100)
        md = "# 知识库问答记录\n\n"
        for h in reversed(history):
            md += f"## Q: {h['question']}\n\n{h['answer']}\n\n---\n\n"
        return md, 200, {'Content-Type': 'text/markdown; charset=utf-8',
                          'Content-Disposition': 'attachment; filename=chat_history.md'}
    except Exception as e:
        return str(e), 500


@kb_bp.route('/api/insights', methods=['GET'])
def get_insights():
    """知识洞察：谁擅长什么、问题集中在哪、缺什么文档"""
    try:
        user_id = getattr(g, 'user_id', 1) or 1
        kb = get_knowledge_base(user_id)
        
        # 获取所有文档列表
        docs = kb.list_documents()
        if not docs:
            return jsonify({"status": "error", "error": "暂无文档"}), 400
        
        # 获取文档分类统计
        cat_count = {}
        for d in docs:
            cat = d.get('category', '其他')
            cat_count[cat] = cat_count.get(cat, 0) + 1

        def _compute():
            # 用LLM生成洞察
            doc_list_text = "\n".join([f"- {d['title']} ({d['category']}, {d['chunk_count']}片段)" for d in docs])

            prompt = f"""你是研发知识库分析专家。根据以下已上传的文档列表，分析：

{doc_list_text}

请输出JSON格式：
{{
  "coverage": "一句话总结文档覆盖情况",
  "gaps": ["缺失的文档类型，比如没有SOP、没有测试报告等"],
  "suggestions": ["建议补充的文档"],
  "entities": [
    {{"type": "模块/负责人/项目", "name": "xxx", "doc": "来自哪个文档"}}
  ]
}}

只输出JSON，不要其他内容。"""

            import json as json_lib
            result = get_llm_response(prompt, system="你是知识库分析专家，只输出JSON。", temperature=0.1)

            try:
                payload = json_lib.loads(result)
            except Exception:
                payload = {"coverage": f"共{len(docs)}个文档", "gaps": [], "suggestions": [], "entities": []}

            payload['doc_count'] = len(docs)
            payload['categories'] = cat_count
            return payload

        insights, cached = _cached_llm_payload('insights', user_id, docs, _compute)
        return jsonify({"status": "success", "insights": insights, "cached": cached})
    except Exception as e:
        logger.error(f"洞察分析失败: {e}")
        return jsonify({"status": "error", "error": str(e)}), 500


@kb_bp.route('/api/stats', methods=['GET'])
def get_stats():
    """知识库统计看板"""
    try:
        user_id = getattr(g, 'user_id', 1) or 1
        kb = get_knowledge_base(user_id)
        docs = kb.list_documents()
        total_chunks = sum(d.get('chunk_count', 0) for d in docs)
        
        # 问答数
        conn = _get_db()
        c = conn.cursor()
        c.execute('SELECT COUNT(*) FROM kb_chat_history WHERE user_id=?', (user_id,))
        qa_count = c.fetchone()[0]
        conn.close()
        
        # 分类统计
        cats = {}
        for d in docs:
            cat = d.get('category', '其他')
            cats[cat] = cats.get(cat, 0) + 1
        
        return jsonify({
            "status": "success",
            "stats": {
                "doc_count": len(docs),
                "chunk_count": total_chunks,
                "qa_count": qa_count,
                "categories": cats
            }
        })
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500


@kb_bp.route('/api/feedback', methods=['POST'])
def save_feedback():
    """用户反馈：点赞/点踩，影响后续检索权重"""
    try:
        data = request.get_json()
        user_id = getattr(g, 'user_id', 1) or 1
        question = data.get('question', '')
        answer = data.get('answer', '')
        feedback = data.get('feedback', '')

        # 记录反馈
        conn = _get_db()
        c = conn.cursor()
        c.execute('INSERT INTO kb_feedback (user_id, question, feedback) VALUES (?,?,?)', (user_id, question, feedback))
        conn.commit()
        conn.close()
        # 带回答全文再落一份 JSONL：把点踩的坏案例转成评测集用例
        try:
            import json as _json
            from datetime import datetime as _dt
            base = os.environ.get('DB_DIR') or os.path.dirname(DB_PATH) or '.'
            rec = {'at': _dt.now().strftime('%Y-%m-%d %H:%M:%S'), 'user': user_id,
                   'question': question, 'feedback': feedback, 'answer': (answer or '')[:4000]}
            with open(os.path.join(base, 'kb_feedback.jsonl'), 'a', encoding='utf-8') as f:
                f.write(_json.dumps(rec, ensure_ascii=False) + '\n')
        except Exception as _e:
            logger.warning('反馈落盘失败: %s', _e)

        # 学习：点踩时降低相关chunk的权重
        if feedback == 'down' and question:
            try:
                kb = get_knowledge_base(user_id)
                # 找到和这个问题相关的chunk
                results = kb.query(question, top_k=5)
                for r in results:
                    did = r.get('_did', '')
                    if did:
                        meta = r.get('metadata', {})
                        old_score = meta.get('feedback_score', 0)
                        new_score = old_score - 1  # 每次点踩-1
                        # 更新metadata
                        kb.collection.update(
                            ids=[did],
                            metadatas=[{**meta, 'feedback_score': new_score}]
                        )
                logger.info(f"反馈学习: 问题'{question[:30]}...' 点踩，{len(results)}个chunk降权")
            except Exception as e:
                logger.warning(f"反馈学习失败: {e}")
        
        return jsonify({"status": "success"})
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500


# 系统麦克风录音（不依赖浏览器权限）
import threading as _threading
import numpy as _np
try:
    import sounddevice as _sd
except Exception:  # Linux/CI 无 PortAudio，麦克风能力降级，不影响其它路由
    _sd = None
import tempfile as _tempfile
import os as _os

_mic_state = {
    "recording": False,
    "frames": [],
    "samplerate": 16000,
    "stream": None,
    "result": None,
    "error": None,
    # 音量 / 静音自动断句（浏览器拿不到麦克风时的兜底录音，前端轮询 /api/mic-status）
    "level": 0.0,
    "noise": None,
    "heard": False,
    "last_voice": 0.0,
    "started": 0.0,
}

def _mic_start_threshold(noise):
    """起说阈值：环境安静时约 0.008，嘈杂环境随底噪抬高。"""
    return max(0.005, float(noise or 0.0) * 2.4 + 0.002)


def _mic_keep_threshold(noise):
    """续说阈值（迟滞）：已开口后轻声、尾音也算在说话，避免句子中间被误判成静音。"""
    return max(0.003, float(noise or 0.0) * 1.5 + 0.0012)


def _audio_callback(indata, frames, time_info, status):
    if not _mic_state["recording"]:
        return
    _mic_state["frames"].append(indata.copy())
    try:
        arr = indata.reshape(-1)
        rms = float((arr * arr).mean()) ** 0.5
    except Exception:
        rms = 0.0
    st = _mic_state
    st["level"] = rms
    # 环境底噪跟踪：初始按安静底噪起步（避免第一帧就是说话声把阈值抬高）；
    # 没开口时快速贴合底噪，开口后只在非说话帧缓慢更新
    noise = st.get("noise")
    if noise is None:
        noise = min(rms, 0.0025)
        st["noise"] = noise
    heard = bool(st.get("heard"))
    th = _mic_keep_threshold(noise) if heard else _mic_start_threshold(noise)
    voiced = rms > th
    if voiced:
        st["heard"] = True
        st["last_voice"] = time.time()
    else:
        weight = 0.03 if heard else 0.15
        st["noise"] = noise * (1 - weight) + rms * weight

@kb_bp.route('/api/mic-start', methods=['POST'])
def mic_start():
    """开始系统麦克风录音"""
    try:
        if _sd is None:
            return jsonify({"status": "unavailable", "error": "当前环境缺少 PortAudio，无法使用系统麦克风"}), 503
        if _mic_state["recording"]:
            return jsonify({"status": "already"})
        _mic_state["recording"] = True
        _mic_state["frames"] = []
        _mic_state["result"] = None
        _mic_state["error"] = None
        _mic_state["level"] = 0.0
        _mic_state["noise"] = None
        _mic_state["heard"] = False
        _mic_state["last_voice"] = 0.0
        _mic_state["started"] = time.time()
        _mic_state["stream"] = _sd.InputStream(
            samplerate=16000, channels=1, dtype='float32',
            callback=_audio_callback
        )
        _mic_state["stream"].start()
        return jsonify({"status": "recording"})
    except Exception as e:
        _mic_state["recording"] = False
        return jsonify({"status": "error", "error": str(e)}), 500


@kb_bp.route('/api/mic-status', methods=['GET'])
def mic_status():
    """录音状态：给前端做音量显示 + 静音自动断句（说完了自动停）。"""
    st = _mic_state
    now = time.time()
    recording = bool(st.get("recording"))
    last = st.get("last_voice") or 0.0
    noise = st.get("noise")
    return jsonify({
        "status": "success",
        "recording": recording,
        "level": round(float(st.get("level") or 0.0), 5),
        "heard": bool(st.get("heard")),
        "elapsed_ms": int((now - (st.get("started") or now)) * 1000) if recording else 0,
        "silence_ms": int((now - last) * 1000) if (recording and last) else None,
        "threshold": round(_mic_keep_threshold(noise) if st.get("heard") else _mic_start_threshold(noise), 5),
    })

@kb_bp.route('/api/mic-stop', methods=['POST'])
def mic_stop():
    """停止录音并识别"""
    try:
        if not _mic_state["recording"]:
            return jsonify({"status": "error", "error": "未在录音"}), 400
        _mic_state["recording"] = False
        if _mic_state["stream"]:
            _mic_state["stream"].stop()
            _mic_state["stream"].close()
            _mic_state["stream"] = None
        
        if not _mic_state["frames"]:
            return jsonify({"status": "error", "error": "没有录到声音"}), 400
        # 全程没检测到说话声：直接返回空（别把底噪丢给 whisper，否则会幻觉出一段话）
        if not _mic_state.get("heard"):
            _mic_state["frames"] = []
            return jsonify({"status": "success", "text": "", "empty": True})
        
        audio = _np.concatenate(_mic_state["frames"], axis=0).flatten()
        # 保存wav
        import soundfile as sf
        tmp = _tempfile.NamedTemporaryFile(suffix='.wav', delete=False)
        sf.write(tmp.name, audio, 16000)
        tmp.close()
        
        # 本地语音识别（SenseVoice int8，0.2 秒级；模型常驻单例，异常时 speech 内部回退 faster-whisper）
        from services import speech as speech_svc
        text = speech_svc.transcribe(tmp.name)
        try:
            _os.unlink(tmp.name)
        except OSError:
            pass

        return jsonify({"status": "success", "text": text})
    except Exception as e:
        logger.warning('语音识别失败: %s', e)
        return jsonify({"status": "error", "error": f"语音识别失败: {e}"}), 500


@kb_bp.route('/api/speech-warm', methods=['POST'])
def speech_warm():
    """点麦克风那一刻先后台预热识别模型（闲时已释放时不用等）：立即返回，不阻塞录音。"""
    try:
        from services import speech as speech_svc
        speech_svc.warmup_async()
    except Exception as e:
        logger.debug('语音模型预热跳过: %s', e)
    return jsonify({"status": "success"})


@kb_bp.route('/api/speech-to-text', methods=['POST'])
def speech_to_text():
    """语音识别：接收浏览器录音（webm / ogg / wav / mp4），返回文字。"""
    tmp_name = ''
    try:
        if 'audio' not in request.files:
            return jsonify({"status": "error", "error": "没有音频文件"}), 400
        audio_file = request.files['audio']
        ext = os.path.splitext(audio_file.filename or '')[1].lower()
        if ext not in ('.webm', '.ogg', '.wav', '.mp3', '.m4a', '.mp4'):
            ext = '.webm'
        import tempfile
        tmp = tempfile.NamedTemporaryFile(suffix=ext, delete=False)
        tmp_name = tmp.name
        audio_file.save(tmp.name)
        tmp.close()
        try:
            size = os.path.getsize(tmp_name)
        except OSError:
            size = 0
        if size < 800:
            return jsonify({"status": "success", "text": "", "empty": True})

        from services import speech as speech_svc
        text = speech_svc.transcribe(tmp_name)
        return jsonify({"status": "success", "text": text})
    except Exception as e:
        logger.warning('语音识别失败: %s', e)
        return jsonify({"status": "error", "error": f"语音识别失败: {e}"}), 500
    finally:
        if tmp_name:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


@kb_bp.route('/api/tts', methods=['POST'])
def tts():
    """语音播报：文本 → mp3（edge-tts 神经语音，比浏览器自带语音自然）。"""
    try:
        data = request.get_json(silent=True) or {}
        text = (data.get('text') or '').strip()
        if not text:
            return jsonify({"status": "error", "error": "文本为空"}), 400
        from services import tts as tts_svc
        # 朗读稿润色统一在 synthesize() 内部做一次（路由不再重复 speech_text，省一层正则）
        audio = tts_svc.synthesize(text, data.get('voice') or '')
        if not audio:
            return jsonify({"status": "error", "error": "语音合成失败"}), 500
        resp = Response(audio, mimetype='audio/mpeg')
        resp.headers['Cache-Control'] = 'no-store'
        return resp
    except Exception as e:
        logger.warning('语音播报合成失败: %s', e)
        return jsonify({"status": "error", "error": f"语音合成失败: {e}"}), 500


@kb_bp.route('/api/export-report', methods=['GET'])
def export_weekly_report():
    """导出为周报格式（Markdown）"""
    try:
        user_id = getattr(g, 'user_id', 1) or 1
        conn = _get_db()
        c = conn.cursor()
        c.execute('SELECT question, answer, created_at FROM kb_chat_history WHERE user_id=? ORDER BY id DESC LIMIT 20', (user_id,))
        rows = c.fetchall()
        conn.close()
        
        from datetime import datetime
        report = f"# 知识库周报\n\n生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M')}\n\n"
        report += "## 近期问答摘要\n\n"
        for q, a, t in reversed(rows):
            report += f"### Q: {q}\n\n{a[:500]}\n\n---\n\n"
        
        return jsonify({"status": "success", "report": report})
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500


@kb_bp.route('/api/health', methods=['GET'])
def kb_health():
    """知识库健康度：过期文档/重复检测/统计"""
    try:
        user_id = getattr(g, 'user_id', 1) or 1
        kb = get_knowledge_base(user_id)
        docs = kb.list_documents()
        
        import time
        now = time.time()
        stale_days = 30 * 86400
        stale_docs = []
        for d in docs:
            created = d.get('created_at', '')
            try:
                if isinstance(created, str):
                    ct = time.mktime(time.strptime(created[:19], '%Y-%m-%d %H:%M:%S'))
                else:
                    ct = float(created)
                if now - ct > stale_days:
                    stale_docs.append({
                        'title': d.get('title', ''),
                        'days_old': int((now - ct) / 86400)
                    })
            except Exception:
                logger.debug("[silent] kb_health 忽略异常", exc_info=True)
        
        return jsonify({
            "status": "success",
            "health": {
                "total_docs": len(docs),
                "stale_docs": stale_docs,
                "stale_count": len(stale_docs),
                "categories": list(set(d.get('category', '其他') for d in docs))
            }
        })
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500


@kb_bp.route('/api/daily-brief', methods=['GET'])
def daily_brief():
    """每日自动分析：生成CR简报"""
    try:
        user_id = getattr(g, 'user_id', 1) or 1
        kb = get_knowledge_base(user_id)
        # 检索CR最新数据
        results = kb.query("CR问题总数 未解决 严重 性能 MTTF 本周新增", top_k=5)
        if not results:
            return jsonify({"status": "error", "error": "无CR数据"}), 400
        
        context = "\n".join([r['content'] for r in results[:3]])
        prompt = f"""根据以下知识库数据，生成今日CR简报：
1. 总体概览（总问题/未解决/解决率）
2. 严重问题未解决数
3. 性能/MTTF未解决数
4. 需要关注的Top3问题
5. 今日建议

内容：
{context}

简洁专业，不要废话。"""
        brief = get_llm_response(prompt, system="你是项目质量分析师。", temperature=0.3)
        
        # 存到对话历史
        save_chat_history(user_id, "[系统] 每日自动分析", brief)
        
        return jsonify({"status": "success", "brief": brief})
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500


@kb_bp.route('/api/graph', methods=['GET'])
def knowledge_graph():
    """知识图谱：提取实体和关系"""
    try:
        user_id = getattr(g, 'user_id', 1) or 1
        kb = get_knowledge_base(user_id)
        docs = kb.list_documents()
        
        # 收集文档标题和分类作为节点
        def _compute():
            nodes = []
            edges = []
            node_set = set()

            for d in docs:
                cat = d.get('category', '其他')
                # 分类节点
                if cat not in node_set:
                    nodes.append({"id": cat, "type": "category", "label": cat})
                    node_set.add(cat)
                # 文档节点
                title = d.get('title', '')
                if title not in node_set:
                    nodes.append({"id": title, "type": "document", "label": title})
                    node_set.add(title)
                edges.append({"source": cat, "target": title})

            # 用LLM提取关键实体
            if docs:
                doc_list = "\n".join([f"- {d['title']} ({d['category']})" for d in docs])
                prompt = f"""从以下文档列表中提取关键实体（人名、模块名、项目名），输出JSON：
{{
  "entities": [
    {{"name": "实体名", "type": "人/模块/项目", "from": "来源文档"}}
  ]
}}

文档：
{doc_list}

只输出JSON。"""
                result = get_llm_response(prompt, system="只输出JSON。", temperature=0.1)
                import json as j
                try:
                    data = j.loads(result)
                    for e in data.get('entities', []):
                        name = e.get('name', '')
                        if name and name not in node_set:
                            nodes.append({"id": name, "type": e.get('type', '其他'), "label": name})
                            node_set.add(name)
                            # 连到来源文档
                            frm = e.get('from', '')
                            if frm in node_set:
                                edges.append({"source": frm, "target": name})
                except Exception as e:
                    logger.debug('忽略异常: %s', e)

            return {"nodes": nodes, "edges": edges}

        graph, cached = _cached_llm_payload('graph', user_id, docs, _compute)
        return jsonify({"status": "success", "graph": graph, "cached": cached})
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500


@kb_bp.route('/api/cr-summary', methods=['GET'])
def cr_summary():
    """从知识库提取CR周报摘要（供邮件助手/趋势看板调用）"""
    try:
        user_id = getattr(g, 'user_id', 1) or 1
        kb = get_knowledge_base(user_id)
        # 检索CR数据
        results = kb.query("CR问题总数 未解决 严重 性能 MTTF", top_k=5)
        if not results:
            return jsonify({"status": "error", "error": "知识库中无CR数据"}), 400
        
        # 提取关键数字
        context = "\n".join([r['content'] for r in results[:3]])
        prompt = f"""从以下知识库内容提取CR周报关键数字，输出JSON：
{{
  "total": 总问题数,
  "unresolved": 未解决数,
  "resolved": 已解决数,
  "rate": 解决率,
  "critical_unresolved": 严重/致命未解决数,
  "performance_unresolved": 性能未解决数,
  "mttr_unresolved": MTTF未解决数,
  "top_issues": ["Top3未解决问题简述"]
}}

内容：
{context}

只输出JSON。"""
        result = get_llm_response(prompt, system="你是数据分析专家，只输出JSON。", temperature=0.1)
        import json as j
        try:
            data = j.loads(result)
        except Exception:
            data = {"raw": result}
        return jsonify({"status": "success", "summary": data})
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500


@kb_bp.route('/api/feedback-report', methods=['GET'])
def feedback_report():
    """学习报告：分析用户反馈"""
    try:
        user_id = getattr(g, 'user_id', 1) or 1
        conn = _get_db()
        c = conn.cursor()
        # 统计
        c.execute('SELECT feedback, COUNT(*) as cnt FROM kb_feedback WHERE user_id=? GROUP BY feedback', (user_id,))
        stats = {row[0]: row[1] for row in c.fetchall()}
        # 最近点踩的问题
        c.execute('SELECT question, created_at FROM kb_feedback WHERE user_id=? AND feedback=\'down\' ORDER BY id DESC LIMIT 10', (user_id,))
        down_questions = [{'question': row[0], 'time': row[1]} for row in c.fetchall()]
        conn.close()
        return jsonify({
            "status": "success",
            "report": {
                "total_up": stats.get('up', 0),
                "total_down": stats.get('down', 0),
                "down_questions": down_questions
            }
        })
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500


@kb_bp.route('/api/export-answer', methods=['POST'])
def export_answer():
    """导出单条回答为xlsx/docx/md"""
    try:
        data = request.get_json()
        text = data.get('text', '')
        fmt = data.get('format', 'md')
        from flask import send_file
        import io
        
        if fmt == 'xlsx':
            from openpyxl import Workbook
            wb = Workbook()
            ws = wb.active
            ws.title = "回答"
            for i, line in enumerate(text.split('\n'), 1):
                ws.cell(row=i, column=1, value=line)
            buf = io.BytesIO()
            wb.save(buf)
            buf.seek(0)
            return send_file(buf, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                           as_attachment=True, download_name='answer.xlsx')
        
        elif fmt == 'docx':
            from docx import Document
            doc = Document()
            for line in text.split('\n'):
                doc.add_paragraph(line)
            buf = io.BytesIO()
            doc.save(buf)
            buf.seek(0)
            return send_file(buf, mimetype='application/vnd.openxmlformats-officedocument.wordprocessingml.document',
                           as_attachment=True, download_name='answer.docx')
        
        else:
            buf = io.BytesIO(text.encode('utf-8'))
            return send_file(buf, mimetype='text/markdown', as_attachment=True, download_name='answer.md')
    
    except Exception as e:
        import traceback
        traceback.print_exc()
        return jsonify({"status": "error", "error": str(e)}), 500


@kb_bp.route('/api/download/<doc_id>', methods=['GET'])
def download_doc(doc_id):
    """下载原始文件"""
    try:
        user_id = getattr(g, 'user_id', 1) or 1
        conn = _get_db()
        c = conn.cursor()
        c.execute('SELECT file_path, file_name FROM knowledge_docs WHERE doc_id=?', (doc_id,))
        row = c.fetchone()
        conn.close()
        if not row or not row[0]:
            return jsonify({"status": "error", "error": "文件不存在"}), 404
        return send_file(row[0], as_attachment=True, download_name=row[1] or 'file')
    except Exception as e:
        return jsonify({"status": "error", "error": str(e)}), 500


@kb_bp.route('/api/clear-history', methods=['POST'])
def clear_history():
    """清空对话历史（内存 + 数据库 + 待澄清追问）。

    v13.4.8 起多轮上下文从 kb_chat_history 读取，只清内存的话客户端的「清空对话」后
    老话题还会接着影响新问题——这里一并清掉，才是真正重新开始。
    """
    user_id = getattr(g, 'user_id', 1) or 1
    kb = get_knowledge_base(user_id)
    kb.clear_history()
    try:
        conn = _get_db()
        conn.execute('DELETE FROM kb_chat_history WHERE user_id=?', (user_id,))
        conn.commit()
        conn.close()
    except Exception as e:
        logger.debug('清空对话历史失败: %s', e)
    try:
        from services import conversation as _conv_mt
        _conv_mt.clear_user(user_id)
    except Exception as e:
        logger.debug('清空会话状态失败: %s', e)
    return jsonify({"status": "success", "message": "对话历史已清空"})


@kb_bp.route('/api/clear-cache', methods=['POST'])
def clear_cache():
    """清空回答缓存"""
    kb = get_knowledge_base(g.user_id if hasattr(g, 'user_id') else 1)
    kb.clear_cache()
    return jsonify({"status": "success", "message": "缓存已清空"})

_reindex_status = {"running": False, "done": 0, "total": 0, "failed": [], "current": ""}

def _do_reindex(user_id):
    global _reindex_status
    conn = _get_db()
    cur = conn.cursor()
    cur.execute('SELECT doc_id, title, file_path, file_name FROM knowledge_docs WHERE user_id=?', (user_id,))
    docs = cur.fetchall()
    conn.close()
    _reindex_status = {"running": True, "done": 0, "total": len(docs), "failed": [], "current": ""}

    kb = get_knowledge_base(user_id)
    kb.clear_cache()

    for doc_id, title, file_path, file_name in docs:
        _reindex_status["current"] = title
        try:
            if not file_path or not os.path.exists(file_path):
                _reindex_status["failed"].append(f"{title}(文件不存在)")
                continue
            ext = os.path.splitext(file_path)[1].lower()
            with open(file_path, 'rb') as f:
                if ext in ['.xlsx', '.xls']:
                    content = parse_excel_file(f)
                elif ext == '.csv':
                    content = parse_csv_file(f)
                elif ext in ['.txt', '.md']:
                    content = f.read().decode('utf-8', errors='ignore')
                elif ext == '.pdf':
                    import PyPDF2
                    reader = PyPDF2.PdfReader(f)
                    content = "\n".join([p.extract_text() for p in reader.pages])
                elif ext in ['.doc', '.docx']:
                    from docx import Document
                    doc = Document(f)
                    content = "\n".join([p.text for p in doc.paragraphs])
                else:
                    _reindex_status["failed"].append(f"{title}(不支持{ext})")
                    continue
            if not content or not content.strip():
                _reindex_status["failed"].append(f"{title}(内容为空)")
                continue
            kb.delete_document(doc_id)
            kb.add_document(doc_id, title, content, replace_same_title=False)
            _reindex_status["done"] += 1
        except Exception as e:
            _reindex_status["failed"].append(f"{title}({str(e)[:50]})")
    _reindex_status["running"] = False
    _reindex_status["current"] = ""


@kb_bp.route('/api/reindex-all', methods=['POST'])
def reindex_all():
    """后台重新索引所有文档"""
    if _reindex_status["running"]:
        return jsonify({"status": "running", "message": "索引进行中", "done": _reindex_status["done"], "total": _reindex_status["total"]})
    import threading
    user_id = g.user_id if hasattr(g, 'user_id') else 1
    t = threading.Thread(target=_do_reindex, args=(user_id,), daemon=True)
    t.start()
    return jsonify({"status": "started", "message": "开始重新索引"})


@kb_bp.route('/api/reindex-status', methods=['GET'])
def reindex_status():
    return jsonify(_reindex_status)


@kb_bp.route('/api/search', methods=['GET'])
def full_search():
    """全文精确搜索（不经过AI）"""
    keyword = request.args.get('q', '').strip()
    if not keyword:
        return jsonify({"status": "error", "error": "请输入搜索关键词"}), 400
    kb = get_knowledge_base(g.user_id if hasattr(g, 'user_id') else 1)
    results = kb.full_text_search(keyword, top_k=20)
    return jsonify({"status": "success", "results": results, "count": len(results)})

# ========== OneDrive 云盘集成（Microsoft Graph OAuth） ==========

_CLOUD_SUPPORTED_EXT = ('.xlsx', '.xls', '.csv', '.txt', '.md', '.pdf', '.doc', '.docx',
                        '.pptx', '.html', '.htm',
                        '.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp')


def _extract_local_file(path):
    """按扩展名解析本地文件为知识库正文。"""
    ext = os.path.splitext(path)[1].lower()
    if ext in ('.png', '.jpg', '.jpeg', '.gif', '.bmp', '.webp'):
        with open(path, 'rb') as f:
            content = analyze_image_with_ai(f.read(), ext[1:])
        if not content or content.startswith('图片识别失败'):
            raise ValueError(content or '图片识别失败')
        return '【图片识别结果】\n' + content
    with open(path, 'rb') as f:
        if ext in ('.xlsx', '.xls'):
            return parse_excel_file(f)
        if ext == '.csv':
            return parse_csv_file(f)
        if ext in ('.txt', '.md'):
            return f.read().decode('utf-8', errors='ignore')
        if ext == '.pdf':
            import PyPDF2
            return "\n".join([p.extract_text() for p in PyPDF2.PdfReader(f).pages])
        if ext in ('.doc', '.docx'):
            from docx import Document
            return "\n".join([p.text for p in Document(f).paragraphs])
        if ext == '.pptx':
            from pptx import Presentation
            prs = Presentation(f)
            parts = []
            for idx, slide in enumerate(prs.slides, 1):
                parts.append('【第 %d 页】' % idx)
                for shape in slide.shapes:
                    if shape.has_text_frame and shape.text_frame.text.strip():
                        parts.append(shape.text_frame.text.strip())
                    if getattr(shape, 'has_table', False) and shape.has_table:
                        for row in shape.table.rows:
                            cells = [c.text.strip() for c in row.cells]
                            if any(cells):
                                parts.append(' | '.join(cells))
                if slide.has_notes_slide and slide.notes_slide.notes_text_frame.text.strip():
                    parts.append('备注：' + slide.notes_slide.notes_text_frame.text.strip())
            return "\n".join(parts)
        if ext in ('.html', '.htm'):
            from bs4 import BeautifulSoup
            raw = f.read().decode('utf-8', errors='ignore')
            soup = BeautifulSoup(raw, 'html.parser')
            for tag in soup(['script', 'style', 'noscript']):
                tag.decompose()
            return soup.get_text('\n', strip=True)
    raise ValueError('不支持的文件格式: %s' % ext)


def _indexed_chunks_by_doc(user_id):
    """直接读 Chroma 元数据统计每个文档的片段数，避免把整库向量载入内存。"""
    kb_path = os.path.join(
        os.path.abspath(os.environ.get('DB_DIR', r'D:\app\data')),
        'knowledge_base', 'user_%s' % user_id, 'chroma.sqlite3')
    if os.path.exists(kb_path):
        try:
            conn = sqlite3.connect('file:%s?mode=ro' % kb_path.replace('\\', '/'), uri=True, timeout=5)
            rows = conn.execute(
                "SELECT string_value, COUNT(*) FROM embedding_metadata "
                "WHERE key='doc_id' GROUP BY string_value").fetchall()
            conn.close()
            return {r[0]: int(r[1]) for r in rows if r[0]}
        except Exception as e:
            logger.warning('读取 Chroma 元数据统计失败，回退 list_documents: %s', e)
    return {d.get('doc_id'): int(d.get('chunk_count') or 0)
            for d in get_knowledge_base(user_id).list_documents()}


def _indexed_file_meta(user_id):
    """每个已入库文件入库时的 mtime / size，用于判断目录源里的文件是否被改过。"""
    conn = _get_db()
    try:
        rows = conn.execute(
            'SELECT doc_id, file_mtime, file_size FROM knowledge_docs WHERE user_id=?',
            (user_id,)).fetchall()
        return {r['doc_id']: (int(r['file_mtime'] or 0), int(r['file_size'] or 0)) for r in rows}
    except Exception as e:
        logger.warning('读取文件指纹失败: %s', e)
        return {}
    finally:
        conn.close()


def _cloud_file_rows(user_id):
    """本地 OneDrive 备份目录里的文件清单与索引状态。"""
    from services import onedrive
    folder = onedrive.get_local_folder()
    if not folder or not os.path.isdir(folder):
        return [], folder
    indexed = _indexed_chunks_by_doc(user_id)
    rows = []
    for root, _dirs, files in os.walk(folder):
        for name in files:
            path = os.path.join(root, name)
            ext = os.path.splitext(name)[1].lower()
            doc_id = ''
            if name.startswith('doc_') and '_' in name:
                candidate = name.split('_', 1)[0] + '_' + name.split('_', 1)[1][:8]
                if len(candidate) == 12:
                    doc_id = candidate
            display = name
            if doc_id and name.startswith(doc_id + '_'):
                display = name[len(doc_id) + 1:]
            try:
                size = os.path.getsize(path)
            except OSError:
                size = 0
            chunks = indexed.get(doc_id, 0)
            rows.append({
                'file_name': display,
                'stored_name': name,
                'relative_path': os.path.relpath(path, folder),
                'doc_id': doc_id,
                'size': size,
                'supported': ext in _CLOUD_SUPPORTED_EXT,
                'indexed': chunks > 0,
                'chunks': chunks,
            })
    rows.sort(key=lambda x: x['file_name'].lower())
    return rows, folder


@kb_bp.route('/cloud/files', methods=['GET'])
def cloud_files():
    user_id = getattr(g, 'user_id', 1) or 1
    rows, folder = _cloud_file_rows(user_id)
    return jsonify({
        'status': 'success',
        'folder': folder,
        'total': len(rows),
        'indexed': sum(1 for r in rows if r['indexed']),
        'missing': sum(1 for r in rows if not r['indexed']),
        'files': rows,
    })


@kb_bp.route('/cloud/index-files', methods=['POST'])
def cloud_index_files():
    """把 OneDrive 目录中尚未索引的文件补入知识库。"""
    user_id = getattr(g, 'user_id', 1) or 1
    rows, _folder = _cloud_file_rows(user_id)
    kb = get_knowledge_base(user_id)
    existing = {d.get('doc_id'): d for d in kb.list_documents()}
    titles = {str(d.get('title') or '') for d in existing.values()}

    done, failed = 0, []
    for row in rows:
        if row['indexed'] or not row['supported']:
            continue
        path = os.path.join(_folder, row['relative_path'])
        doc_id = row['doc_id']
        if not doc_id or doc_id in existing:
            import hashlib
            doc_id = 'doc_' + hashlib.md5(path.encode('utf-8')).hexdigest()[:8]
        try:
            content = _extract_local_file(path)
            if not content or not content.strip():
                failed.append(f"{row['file_name']}(内容为空)")
                continue
            title = os.path.splitext(row['file_name'])[0]
            if title in titles:
                title = f'{title} · {doc_id}'
            if not kb.add_document(doc_id, title, content, replace_same_title=False):
                failed.append(f"{row['file_name']}(建立索引失败)")
                continue
            conn = _get_db()
            cur = conn.cursor()
            cur.execute('SELECT 1 FROM knowledge_docs WHERE doc_id=?', (doc_id,))
            if cur.fetchone():
                cur.execute('UPDATE knowledge_docs SET title=?, file_path=?, file_name=?, updated_at=? WHERE doc_id=?',
                            (title, path, row['file_name'], datetime.now(), doc_id))
            else:
                cur.execute('INSERT INTO knowledge_docs (doc_id, user_id, title, file_path, file_name) VALUES (?,?,?,?,?)',
                            (doc_id, user_id, title, path, row['file_name']))
            conn.commit()
            conn.close()
            titles.add(title)
            existing[doc_id] = {'doc_id': doc_id, 'title': title}
            done += 1
        except Exception as e:
            logger.warning('导入 OneDrive 文件失败 %s: %s', row['file_name'], e)
            failed.append(f"{row['file_name']}({str(e)[:60]})")
    return jsonify({'status': 'success', 'done': done, 'failed': failed})


# ========== OneDrive 工作目录数据源（递归扫描 + 后台导入） ==========

@kb_bp.route('/workspace/files', methods=['GET'])
def workspace_files():
    """扫描真实 OneDrive 工作目录，返回逐文件索引状态。"""
    from services import kb_workspace
    rows, sources = kb_workspace.scan(force=request.args.get('force') == '1')
    data = kb_workspace.summary(rows)
    data.update({
        'status': 'success',
        'sources': [{'label': s[0], 'path': s[1]} for s in sources],
        'source_config': kb_workspace.get_source_config(),
        'files': [{k: r.get(k) for k in ('file_name', 'relative_path', 'folder', 'sub_folder',
                                         'doc_id', 'size', 'supported', 'indexed', 'chunks',
                                         'selected', 'duplicate_of')}
                  for r in rows],
        'job': kb_workspace.job_state(),
    })
    return jsonify(data)


@kb_bp.route('/workspace/source', methods=['GET', 'POST'])
def workspace_source():
    """读取/修改要索引的目录（由用户在页面上输入）。"""
    from services import kb_workspace
    if request.method == 'GET':
        return jsonify({'status': 'success', 'config': kb_workspace.get_source_config()})
    payload = request.get_json(silent=True) or {}
    result = kb_workspace.set_source_dir(payload.get('dir') or '')
    if result.get('status') == 'success':
        # 目录变了，旧队列作废
        kb_workspace.stop_index()
    return jsonify(result)


@kb_bp.route('/workspace/index', methods=['POST'])
def workspace_index():
    """把未索引的工作目录文件放入后台队列逐个入库。"""
    from services import kb_workspace
    payload = request.get_json(silent=True) or {}
    folder = (payload.get('folder') or '').strip()
    started = kb_workspace.start_index(folder_filter=folder)
    return jsonify({'status': 'success', 'started': started.get('started'),
                    'job': kb_workspace.job_state()})


@kb_bp.route('/workspace/index-status', methods=['GET'])
def workspace_index_status():
    from services import kb_workspace
    return jsonify({'status': 'success', 'job': kb_workspace.job_state()})


@kb_bp.route('/workspace/index-stop', methods=['POST'])
def workspace_index_stop():
    from services import kb_workspace
    return jsonify({'status': 'success', 'job': kb_workspace.stop_index()})


@kb_bp.route('/sources', methods=['GET', 'POST'])
def kb_sources_api():
    """数据源：列表 / 新增（目录、链接、手动输入）。"""
    from services import kb_sources
    user_id = getattr(g, 'user_id', 1) or 1
    if request.method == 'GET':
        items = kb_sources.list_sources(user_id)
        # 首次进入页面时补一条目录源（仅首次；用户删除后不再自动重建）
        source = kb_sources.dir_source(user_id)
        if source and not any(s['id'] == source['id'] for s in items):
            items.insert(0, source)
        kb_sources.ensure_dir_metadata_async(user_id)
        from services.ai.knowledge_base import get_knowledge_base
        docs = get_knowledge_base(user_id).list_documents()
        stats = {}
        for doc in docs:
            sid = doc.get('source_id')
            if sid:
                stats[sid] = stats.get(sid, 0) + 1
        dir_stats, dir_jobs = {}, {}
        for src in items:
            if src['type'] != 'dir':
                continue
            # 先用缓存统计秒回（过期后台刷新）；完全没缓存时才同步扫一次
            info = kb_sources.dir_stats_fast(src['id'], user_id)
            if not info:
                info = kb_sources.dir_scan(src['id'], user_id, force=False)
            if info.get('status') == 'success':
                dir_stats[src['id']] = {
                    'path': info.get('path'),
                    'supported': info.get('supported', 0),
                    'indexed': info.get('indexed', 0),
                    'missing': info.get('missing', 0),
                    'stale': info.get('stale', 0),
                    'superseded': info.get('superseded', 0),
                    'total_files': info.get('total_files', 0),
                }
            else:
                dir_stats[src['id']] = {'path': (src.get('config') or {}).get('path'),
                                        'error': info.get('error') or '',
                                        'supported': 0, 'indexed': 0, 'missing': 0,
                                        'superseded': 0, 'total_files': 0}
            dir_jobs[src['id']] = info.get('job') or {}
        return jsonify({'status': 'success', 'sources': items, 'stats': stats,
                        'dir_stats': dir_stats, 'dir_jobs': dir_jobs,
                        'cr_stats': kb_sources.cr_stats(user_id),
                        'cr_projects': kb_sources.cr_projects(user_id),
                        'docs_dir': kb_sources.docs_dir(),
                        'scheduler': kb_sources.scheduler_state()})
    payload = request.get_json(silent=True) or {}
    stype = (payload.get('type') or '').strip().lower()
    if stype == 'note':
        result = kb_sources.add_note(payload.get('title') or '', payload.get('content') or '',
                                     payload.get('source_id') or None, user_id)
    elif stype == 'dir':
        result = kb_sources.create_source('dir', payload.get('name') or '',
                                          {'path': payload.get('path') or ''}, user_id)
    else:
        config = {'url': (payload.get('url') or '').strip(),
                  'name': payload.get('name') or ''}
        result = kb_sources.create_source(stype, payload.get('name') or config['url'],
                                          config, user_id)
        if result.get('status') == 'success':
            kb_sources.sync_source(result['source']['id'], user_id)
            result['source'] = kb_sources.get_source(result['source']['id'], user_id)
    code = 200 if result.get('status') == 'success' else 400
    return jsonify(result), code


@kb_bp.route('/sources/<int:source_id>', methods=['GET', 'PATCH', 'DELETE'])
def kb_source_api(source_id):
    from services import kb_sources
    user_id = getattr(g, 'user_id', 1) or 1
    if request.method == 'GET':
        source = kb_sources.get_source(source_id, user_id)
        if not source:
            return jsonify({'status': 'error', 'error': '数据源不存在'}), 404
        return jsonify({'status': 'success', 'source': source,
                        'docs': kb_sources.docs_of_source(source_id, user_id)})
    if request.method == 'DELETE':
        result = kb_sources.delete_source(source_id, user_id)
        return jsonify(result)
    payload = request.get_json(silent=True) or {}
    before = kb_sources.get_source(source_id, user_id) or {}
    result = kb_sources.update_source(source_id, user_id, **{
        k: v for k, v in payload.items() if k in ('name', 'config', 'enabled')})
    if result.get('status') == 'success' and before.get('type') == 'dir':
        old_path = (before.get('config') or {}).get('path') or ''
        new_path = (result.get('source', {}).get('config') or {}).get('path') or ''
        if old_path and os.path.normcase(os.path.abspath(old_path)) != os.path.normcase(os.path.abspath(new_path or old_path)):
            from services import kb_workspace
            kb_workspace.stop_index(source_id)
            kb_workspace.invalidate(old_path)
            kb_workspace.invalidate(new_path)
    return jsonify(result)


@kb_bp.route('/sources/<int:source_id>/sync', methods=['POST'])
def kb_source_sync_api(source_id):
    from services import kb_sources
    user_id = getattr(g, 'user_id', 1) or 1
    result = kb_sources.sync_source(source_id, user_id)
    return jsonify(result)


@kb_bp.route('/sources/<int:source_id>/scan', methods=['POST'])
def kb_source_scan_api(source_id):
    """目录源：重新扫描，返回文件统计。"""
    from services import kb_sources
    user_id = getattr(g, 'user_id', 1) or 1
    result = kb_sources.dir_scan(source_id, user_id, force=True)
    code = 200 if result.get('status') == 'success' else 400
    return jsonify(result), code


@kb_bp.route('/sources/<int:source_id>/import', methods=['POST'])
def kb_source_import_api(source_id):
    """目录源：后台导入未索引文件（每个源独立队列）。"""
    from services import kb_sources
    user_id = getattr(g, 'user_id', 1) or 1
    payload = request.get_json(silent=True) or {}
    result = kb_sources.dir_import(source_id, user_id,
                                   (payload.get('folder') or '').strip())
    code = 200 if result.get('status') == 'success' else 400
    return jsonify(result), code


@kb_bp.route('/sources/<int:source_id>/job', methods=['GET'])
def kb_source_job_api(source_id):
    from services import kb_sources
    user_id = getattr(g, 'user_id', 1) or 1
    result = kb_sources.dir_job(source_id, user_id)
    code = 200 if result.get('status') == 'success' else 404
    return jsonify(result), code


@kb_bp.route('/sources/<int:source_id>/stop', methods=['POST'])
def kb_source_stop_api(source_id):
    from services import kb_sources
    user_id = getattr(g, 'user_id', 1) or 1
    return jsonify(kb_sources.dir_stop(source_id, user_id))


@kb_bp.route('/sources/<int:source_id>/docs', methods=['GET'])
def kb_source_docs_api(source_id):
    from services import kb_sources
    user_id = getattr(g, 'user_id', 1) or 1
    docs = kb_sources.docs_of_source(source_id, user_id)
    source = kb_sources.get_source(source_id, user_id)
    return jsonify({'status': 'success', 'source': source, 'documents': docs})


@kb_bp.route('/sources/pull', methods=['POST'])
def kb_sources_pull_api():
    """手动触发一次每日拉取（排查用）。"""
    from services import kb_sources
    user_id = getattr(g, 'user_id', 1) or 1
    return jsonify({'status': 'success', 'result': kb_sources.run_daily_pull(user_id)})


@kb_bp.route('/cloud/status', methods=['GET'])
def cloud_status():
    from services import onedrive
    user_id = g.user_id if hasattr(g, 'user_id') else 1
    return jsonify(onedrive.get_status(user_id))


@kb_bp.route('/onedrive/authorize', methods=['GET'])
def onedrive_authorize():
    """跳转到 Microsoft 授权页。"""
    from services import onedrive
    if not onedrive.is_configured():
        return redirect(url_for('knowledge_base.index', onedrive='not_configured'))
    state = secrets.token_urlsafe(24)
    session['onedrive_oauth_state'] = state
    return redirect(onedrive.get_auth_url(state))


@kb_bp.route('/onedrive/callback', methods=['GET'])
def onedrive_callback():
    """Microsoft OAuth 回调：校验 state、换 token、绑定当前用户。"""
    from services import onedrive
    error = (request.args.get('error') or '').strip()
    if error:
        logger.warning('OneDrive 授权被拒绝: %s', error)
        return redirect(url_for('knowledge_base.index', onedrive='error'))

    state = (request.args.get('state') or '').strip()
    expected = session.pop('onedrive_oauth_state', '')
    if not expected or state != expected:
        logger.warning('OneDrive OAuth state 校验失败')
        return redirect(url_for('knowledge_base.index', onedrive='invalid_state'))

    code = (request.args.get('code') or '').strip()
    if not code:
        return redirect(url_for('knowledge_base.index', onedrive='error'))

    user_id = g.user_id if hasattr(g, 'user_id') else session.get('user_id', 1)
    try:
        tokens = onedrive.exchange_code(code)
        onedrive.save_tokens(user_id, tokens)
    except Exception as exc:
        logger.warning('OneDrive 授权回调失败: %s', exc)
        return redirect(url_for('knowledge_base.index', onedrive='error'))
    return redirect(url_for('knowledge_base.index', onedrive='connected'))


@kb_bp.route('/cloud/unbind', methods=['POST'])
def cloud_unbind():
    from services import onedrive
    user_id = g.user_id if hasattr(g, 'user_id') else 1
    onedrive.unbind(user_id)
    return jsonify({"status": "success", "message": "已解绑 OneDrive"})


@kb_bp.route('/cloud/sync', methods=['POST'])
def cloud_sync():
    """将本地所有原始文档上传到 OneDrive。"""
    from services import onedrive
    user_id = g.user_id if hasattr(g, 'user_id') else 1
    if not onedrive.is_backup_available(user_id):
        return jsonify({"status": "error", "error": "未找到可用 OneDrive（未绑定 OAuth，且本机无 OneDrive 同步目录）"}), 400

    conn = _get_db()
    cur = conn.cursor()
    cur.execute('SELECT doc_id, title, file_path, file_name FROM knowledge_docs WHERE user_id=? AND file_path != ""', (user_id,))
    docs = cur.fetchall()
    conn.close()

    success = 0
    failed = []
    for doc_id, title, file_path, file_name in docs:
        try:
            if file_path and os.path.exists(file_path):
                remote_name = f'{doc_id}_{file_name}'
                file_id = onedrive.upload_file(user_id, file_path, remote_name)
                if file_id:
                    success += 1
                else:
                    failed.append(title)
        except Exception as e:
            logger.warning('同步 OneDrive 失败 %s: %s', title, e)
            failed.append(f'{title}')

    return jsonify({"status": "success", "message": f"同步完成: {success}个成功, {len(failed)}个失败", "failed": failed})


# ========== 本地文件夹扫描导入 ==========

@kb_bp.route('/api/scan-folder', methods=['POST'])
def scan_folder():
    """扫描本地文件夹，自动导入新文件（用户可直接复制文件到该目录）"""
    import shutil
    data = request.get_json(silent=True) or {}
    user_id = getattr(g, 'user_id', 1) or 1

    # 默认扫描目录，也可自定义
    default_dir = os.path.abspath(os.path.join('data', 'kb_files', f'user_{user_id}'))
    watch_dir = os.path.abspath(data.get('folder', '') or default_dir)
    inbox_dir = os.path.abspath(os.path.join('data', 'kb_inbox', f'user_{user_id}'))

    results = {'added': [], 'skipped': [], 'failed': [], 'watch_dir': '', 'inbox_dir': inbox_dir}

    # 确保收件箱目录存在
    os.makedirs(inbox_dir, exist_ok=True)
    results['watch_dir'] = inbox_dir

    supported = {'.txt', '.md', '.pdf', '.docx', '.xlsx', '.xls', '.csv', '.png', '.jpg', '.jpeg'}

    # 查询已入库文件名
    conn = _get_db()
    cur = conn.cursor()
    cur.execute('SELECT file_name FROM knowledge_docs WHERE user_id=?', (user_id,))
    existing = {row[0] for row in cur.fetchall()}
    conn.close()

    kb = get_knowledge_base(user_id)
    upload_dir = default_dir
    os.makedirs(upload_dir, exist_ok=True)

    def _import_file(fpath, original_name):
        """解析并导入单个文件"""
        ext = os.path.splitext(original_name)[1].lower()
        doc_id = f"doc_{os.urandom(4).hex()}"
        title = os.path.splitext(original_name)[0]
        content = ''

        if ext == '.csv':
            with open(fpath, 'rb') as f:
                content = parse_csv_file(f)
        elif ext in ('.xlsx', '.xls'):
            with open(fpath, 'rb') as f:
                content = parse_excel_file(f)
        elif ext in ('.txt', '.md'):
            with open(fpath, 'r', encoding='utf-8', errors='ignore') as f:
                content = f.read()
        elif ext == '.pdf':
            import PyPDF2
            reader = PyPDF2.PdfReader(fpath)
            content = "\n".join([p.extract_text() or '' for p in reader.pages])
        elif ext in ('.doc', '.docx'):
            from docx import Document
            doc = Document(fpath)
            content = "\n".join([p.text for p in doc.paragraphs])
        elif ext in ('.png', '.jpg', '.jpeg'):
            # 图片走多模态
            content = analyze_image_with_ai(fpath) or f'图片: {original_name}'
        else:
            return False, '不支持的格式'

        if not content or not content.strip():
            return False, '内容为空'

        ok = kb.add_document(doc_id, title, content)
        if not ok:
            return False, '索引失败'

        # 复制到正式目录并登记
        safe_name = original_name.replace('/', '_').replace('\\', '_')
        saved_path = os.path.join(upload_dir, f'{doc_id}_{safe_name}')
        if os.path.abspath(fpath) != os.path.abspath(saved_path):
            shutil.copy2(fpath, saved_path)

        conn = _get_db()
        cur = conn.cursor()
        cur.execute('INSERT OR IGNORE INTO knowledge_docs (doc_id, user_id, title, file_path, file_name) VALUES (?,?,?,?,?)',
                   (doc_id, user_id, title, saved_path, original_name))
        conn.commit()
        conn.close()
        return True, doc_id

    # 扫描收件箱目录
    for scan_dir in [inbox_dir]:
        if not os.path.isdir(scan_dir):
            continue
        for fname in sorted(os.listdir(scan_dir)):
            fpath = os.path.join(scan_dir, fname)
            if not os.path.isfile(fpath):
                continue
            ext = os.path.splitext(fname)[1].lower()
            if ext not in supported:
                continue
            # 去掉doc_id前缀来比对原始文件名
            base_name = fname
            if base_name in existing:
                results['skipped'].append(base_name)
                continue
            try:
                ok, info = _import_file(fpath, base_name)
                if ok:
                    results['added'].append(base_name)
                    existing.add(base_name)
                else:
                    results['failed'].append(f'{base_name}({info})')
            except Exception as e:
                results['failed'].append(f'{base_name}({str(e)[:50]})')

    return jsonify({"status": "success", **results})
