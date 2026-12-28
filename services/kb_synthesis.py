# -*- coding: utf-8 -*-
"""项目状态综述：先备好证据，再让模型做推理。

以前「Santos 最近状态」直接返回一段 CR 清单，里程碑、周报结论、DF 反馈都没机会参与。
现在改成两步：

1. 备证据（确定性，不经过模型）
   - 实时数据块：项目助手快照里的总数、严重度、模块 FAIL 排名、每日新增/解决趋势；
   - 知识库资料：按「计划 / 周报 / 测试 / DF」几个方面分别检索，保证每个主题都有机会被取到。
2. 让模型综合作答
   - 结论先行、分主题、风险排序要给理由、逐条标来源；
   - 数字只能来自证据，自己推算的必须标「（推算）」；
   - 生成后再做一次数字核验（services.kb_verify），没出处的数字附在末尾提示复核。

模型不可用（未配置 / 限流 / 报错）时回退到原来的确定性 CR 回答，功能不中断。
"""
import logging
import re
import threading
import time
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

# 「状态 / 最近 / 风险 …」这类要综合判断的问题走综述；「未解决多少 / 哪些 Blocker」这类
# 纯查数的问题仍然走秒回的确定性回答。
SUMMARY_WORDS = ('状态', '最近', '最新', '进展', '怎么样', '如何', '整体', '总结', '汇报',
                 '简报', '周报', '风险', '情况', '动态', '概览', '综合', '帮我梳理', '梳理一下')

# 按主题分别检索，避免一次检索只命中一类文档。
# 第二项是该主题只在这些标题的文档里找（None = 在本项目全部文档里找）。
_ASPECTS = (
    ('里程碑 节点日期 Plan PVT Exit OK2Ship Launch 阶段', ('living', 'plan', 'schedule', 'tracking', 'sw dev')),
    ('Executive Summary 周报 风险 Top Issue 进展 结论', ('executive', '周报', 'weekly')),
    ('SWPD Workbook 模块 状态 测试 进度', ('workbook',)),
    ('DF 用户测试 反馈 Open Issue Fix Rate 问题', None),
)

MAX_TOKENS = 3500
_DOC_CHARS = 1500
_MAX_DOCS = 6
_CACHE_TTL = 600
_STALE_MAX_AGE = 12 * 3600        # v13.6.0：数据刷新后，旧综述最多沿用 12 小时（先给旧的，后台重算）
_cache = {}
_cache_lock = threading.Lock()
_refreshing = set()               # 正在后台刷新缓存的 (question, key)，避免并发重复触发
_refresh_lock = threading.Lock()

_LLM_ERROR_MARKERS = ('AI 回答失败', '模型调用超限', '模型账户', 'AI 服务未配置',
                      'API Key 无效', '所选模型当前访问量过大')

SYSTEM = ('你是项目经理的研究助理，负责基于证据写项目状态综述。'
          '你只做推理和组织，不凭记忆补充事实：资料里没有的，就明确说没有。'
          '【命名对照】文档编号里的 ARL = Arceau Lite（如 ARL-FR-PAY-001 就是 Arceau Lite 的 NFC 文档）；'
          'EKSANTOS = Santos，EKATLAS = Atlas，EKANDES = Andes，EKPASHA = Pasha，EKHARMONY = Harmony。'
          '标题或正文出现上述编号，就等同于同一个项目/产品，不要因此声明“知识库中没有提及”。')

STRUCTURE = """**{项目} 当前状态（截至 {日期}）**

**总体判断**
2–3 句：处在什么阶段、整体是否可控、当前最大的风险是什么。每句都要有依据。

**进度与里程碑**
Markdown 表格：阶段｜计划｜CWV（最新预计）｜偏差，必须原样照抄证据三的行，表后一句结论。

**质量数据**
Markdown 表格：指标｜当前｜趋势。趋势写「近 7 天 vs 前 7 天」的新增/解决，最后给一句总体评价（改善 / 恶化 / 喜忧参半）和理由。

**Top 风险**（最多 4 条，按严重度 → 未解决 BC 数量 → 是否仍在新增 排序）
每条写：模块名（Blocker x / Critical y）→ 为什么排在这里（一句话，依据只能是资料里的事实）→ 代表问题：[CR号] 标题。

**其它进展**
DF / App / 认证 / 会议结论等，只写资料里确实有的。

**如需向上汇报**
3–4 条要点，每条一句话，带关键数字。"""

COMPARE = """**{项目} 对比（截至 {日期}）**

**结论先行**
1–2 句：谁更健康、差距主要在哪（用未解决数 / BC / 模块 FAIL 比例说明）。

**关键指标对比**
Markdown 表格：指标｜A｜B｜差异。指标至少含：Bug 总数、未解决、解决率、Blocker、Critical、BC、FAIL 模块、近 7 天新增/解决。

**风险差异**
各自最大的 2 个风险模块 + 一句话理由（依据只能是资料里的事实）。

**建议**
2–3 条：先看谁、看什么、需要谁决策。"""


RULES = """1. 结论先行：第一行就是标题「X 当前状态（截至 日期）」，日期取【实时数据】的数据时间。
2. 结构里没有资料支撑的小节直接省略，不要为了凑结构编内容，也不要整节写"暂无数据"。
3. 数字纪律：引用【实时数据】里的数字要原样照抄（保留千分位）并标注 [实时数据]；引用资料里的数字、日期、结论标注 [来源N]；两处都没有的数字不许出现。【实时数据】里已经算好的周环比（增减/百分比）、近 7 天新增 BC 的模块分布、里程碑逾期/剩余天数，直接引用原值并标 [实时数据]，不要自己重算。只有证据里没给、又必须给的数才自己算，并在数字后紧跟"（推算）"。每张表格下方单独写一行"数据来源：[来源N]"或"数据来源：[实时数据]"。
4. 排序要有理由：Top 风险每条都写"为什么排在这里"，依据只能是资料里的事实（严重度、数量、新增时间、用户反馈），不要写空话。
5. 冲突处理：【实时数据】与资料不一致时以【实时数据】为准（它更新），并写明"资料（日期）记录为 …"；资料之间不一致时以日期新的为准。
6. 严重度口径不混用：Blocker、Critical、BC（Blocker+Critical 合计）是三个不同的数，问什么答什么。
7. 推断必须标注：由证据推理出来的判断（不是资料原话）在句末标"（推断）"。
8. 不用 emoji；小标题用 **…**；多指标对比用 Markdown 表格；正文控制在 700 字以内（表格不计）。
9. 进度与里程碑：只能原样照抄证据三给出的行（阶段、计划、CWV、偏差），不许新增行、不许改写日期、不许补「当前日期」「实际完成」「状态」这类证据里没有的列；证据三为空时整个小节省略，也不许用资料里的零散日期自己拼一张里程碑表。
10. 引用证据三的里程碑表时，表下写「数据来源：SWPD 计划表（<文件名>）」，不要编造来源编号。
11. 阶段判断只引用资料原文（SW Schedule status、Next milestone、CF ETA 等），不要用 CWV 日期自己推断「现在处于哪个阶段」。"""


def is_summary_question(question):
    q = (question or '').lower()
    return any(w in q for w in SUMMARY_WORDS)


# v13.5.0 综述降级：单项目「状态 / 最近 / 怎么样」这类宽泛问法先 0.1s 给实时快照（CR 数、健康分、
# 严重度、BC 列表），只有用户明确要「综述 / 总结 / 梳理 / 风险 / 详细 / 分析…」才走 30~40s 的 LLM 综述。
_EXPLICIT_SUMMARY_WORDS = ('综述', '总结', '梳理', '汇总', '概览', '整体', '综合', '详细', '展开',
                           '分析', '深入', '汇报', '简报', '周报', '月报', '风险', '全面')


def wants_summary(question):
    """是否明确要求「完整综述」（在摘要类问法基础上，还必须带明确的综述诉求词）。"""
    q = (question or '').lower()
    if not is_summary_question(q):
        return False
    return any(w in q for w in _EXPLICIT_SUMMARY_WORDS)


def _is_llm_error(text):
    t = str(text or '')
    return len(t) < 300 and any(m in t for m in _LLM_ERROR_MARKERS)


# ---------------------------------------------------------------- 实时数据块

def _trend(daily, n=7):
    ds = sorted((d for d in (daily or []) if d.get('date')), key=lambda d: d['date'])
    if len(ds) < n:
        return None
    cur = ds[-n:]
    prev = ds[-2 * n:-n] if len(ds) >= 2 * n else []

    def total(part, k):
        return sum(int(x.get(k) or 0) for x in part)

    return {
        'from': cur[0]['date'], 'to': cur[-1]['date'],
        'new': total(cur, 'new_count'), 'fixed': total(cur, 'resolved_count'),
        'p_new': total(prev, 'new_count') if prev else None,
        'p_fixed': total(prev, 'resolved_count') if prev else None,
        'per_day': [(x['date'][5:].replace('-', '/'), int(x.get('new_count') or 0),
                     int(x.get('resolved_count') or 0)) for x in cur],
    }


def _cut(text, n):
    t = ' '.join(str(text or '').split())
    return t if len(t) <= n else t[:n] + '…'


def _issue_line(it):
    return '- [%s] %s（%s，%s，创建 %s）' % (
        it.get('id') or '', _cut(it.get('title'), 60), _cut(it.get('module'), 40),
        (it.get('sev') or it.get('sev_raw') or '').capitalize(),
        str(it.get('created') or '')[:10] or '未知')


def build_live_block(row):
    """把项目助手快照整理成一段可直接引用的事实清单。返回 (文本, 事实字典)。"""
    from services.pa_snapshot import load_snapshot
    key = row.get('key') or ''
    snap = load_snapshot(key) if key else None
    if not snap:
        return '', {}
    name = row.get('project') or snap.get('project_name') or key
    total = int(row.get('total') or 0)
    unresolved = int(row.get('unresolved') or 0)
    rate = float(row.get('rate') or 0)
    asof = str(row.get('update_time') or snap.get('generated_at') or '')[:16]
    sev = snap.get('unresolved_severity_counts') or {}
    stats = snap.get('stats') or {}
    health = snap.get('health') or {}
    status = snap.get('unresolved_status_counts') or {}
    bc = int(sev.get('blocker') or 0) + int(sev.get('critical') or 0)

    L = ['【实时数据】%s（%s）· 数据时间 %s · 口径与「项目助手」一致（未关闭即计为未解决，含 Verified）'
         % (name, key, asof or '未标注'),
         '- Bug 总数 %s；未解决 %s；解决率 %.1f%%' % (f'{total:,}', f'{unresolved:,}', rate),
         '- 未解决严重度：Blocker %d、Critical %d、Major %d、Minor %d；未解决 BC（Blocker+Critical 合计）%d'
         % (int(sev.get('blocker') or 0), int(sev.get('critical') or 0),
            int(sev.get('major') or 0), int(sev.get('minor') or 0), bc)]
    dist = '、'.join('%s %d' % (k, int(v)) for k, v in status.items() if v)
    if dist:
        L.append('- 未解决状态分布：' + dist)
    if stats.get('modules'):
        L.append('- 模块 %s 个：FAIL %s、PASS %s（模块内有未解决 Blocker/Critical 即 FAIL）'
                 % (stats.get('modules'), stats.get('fail', 0), stats.get('pass', 0)))
    if health:
        L.append('- 健康分 %s（%s）' % (health.get('score', '—'), health.get('label', '')))

    tr = _trend(snap.get('daily_stats'))
    if tr:
        L.append('- 近 7 天（%s ~ %s）：新增 %d、解决 %d；前 7 天：新增 %s、解决 %s'
                 % (tr['from'], tr['to'], tr['new'], tr['fixed'],
                    tr['p_new'] if tr['p_new'] is not None else '—',
                    tr['p_fixed'] if tr['p_fixed'] is not None else '—'))
        L.append('- 近 7 天逐日（日期 新增/解决）：' + '；'.join('%s +%d/-%d' % d for d in tr['per_day']))
        if tr['p_new'] is not None:
            dn = tr['new'] - tr['p_new']
            df = tr['fixed'] - (tr['p_fixed'] or 0)
            pct = ('（%+.1f%%）' % (dn * 100.0 / tr['p_new'])) if tr['p_new'] else ''
            pctf = ('（%+.1f%%）' % (df * 100.0 / tr['p_fixed'])) if tr['p_fixed'] else ''
            L.append('- 周环比（已算好，可直接引用）：新增 %+d 个%s；解决 %+d 个%s；净变化 %+d 个'
                     % (dn, pct, df, pctf, tr['new'] - tr['fixed']))

    mods = [m for m in (snap.get('modules') or []) if m.get('fail')]
    mods.sort(key=lambda m: (int(m.get('b') or 0), int(m.get('bc') or 0),
                             int(m.get('unresolved') or 0)), reverse=True)
    L.append('- FAIL 模块共 %d 个，按未解决 Blocker、BC 数量排序（前 %d 个）：' % (len(mods), min(8, len(mods))))
    for i, m in enumerate(mods[:8], 1):
        rep = None
        for it in (m.get('top_list') or []):
            if (it.get('sev') or '').lower() == 'blocker':
                rep = it
                break
        rep = rep or (m.get('top_list') or [None])[0]
        L.append('  %d. %s：未解决 %d，其中 Blocker %d、Critical %d（BC 合计 %d）%s' % (
            i, m.get('module'), int(m.get('unresolved') or 0), int(m.get('b') or 0),
            int(m.get('c') or 0), int(m.get('b') or 0) + int(m.get('c') or 0),
            ('；代表问题 [%s] %s（%s）' % (rep.get('id'), _cut(rep.get('title'), 50),
                                     (rep.get('sev') or '').capitalize())) if rep else ''))

    blockers = [it for it in (snap.get('unresolved_bc') or [])
                if (it.get('sev') or '').lower() == 'blocker']
    if blockers:
        L.append('- 全部未解决 Blocker（%d）：' % len(blockers))
        L.extend(_issue_line(it) for it in blockers[:8])

    try:
        cutoff = (datetime.strptime(asof, '%Y-%m-%d %H:%M') - timedelta(days=7)).strftime('%Y-%m-%d')
    except ValueError:
        cutoff = ''
    fresh = [it for it in (snap.get('unresolved_bc') or [])
             if cutoff and str(it.get('created') or '')[:10] >= cutoff]
    if fresh:
        fresh.sort(key=lambda it: str(it.get('created') or ''), reverse=True)
        L.append('- 近 7 天新增且仍未解决的 Blocker/Critical 共 %d 个（前 %d 个）：' % (len(fresh), min(6, len(fresh))))
        L.extend(_issue_line(it) for it in fresh[:6])
        # 按模块聚合，回答「哪些模块在恶化」时直接引用这几个数
        from collections import Counter
        cnt = Counter(str(it.get('module') or '未归类') for it in fresh)
        L.append('- 近 7 天新增 BC 的模块分布（已算好，可直接引用）：' +
                 '、'.join('%s %d 个' % (k, v) for k, v in cnt.most_common(6)))

    plan = _plan_lines(name)
    if plan:
        L.append('- 计划库里程碑（来源：%s；逾期天数已算好，可直接引用）：' % plan[0])
        L.extend('  ' + x for x in plan[1:])

    return '\n'.join(L), {'asof': asof, 'name': name, 'key': key,
                          'total': total, 'unresolved': unresolved, 'rate': rate,
                          'blocker': int(sev.get('blocker') or 0),
                          'critical': int(sev.get('critical') or 0), 'bc': bc,
                          'health': health.get('score'), 'fail': stats.get('fail'),
                          'modules': stats.get('modules'),
                          'new7': tr['new'] if tr else None,
                          'fixed7': tr['fixed'] if tr else None}


def _plan_lines(name):
    """计划库里的里程碑 → [计划名, 里程碑行…]；没有计划库时返回 []。"""
    try:
        from services.plan_schedule import get_plan_schedule
        sch = get_plan_schedule(name)
    except Exception as e:
        logger.warning('读取计划库失败: %s', e)
        return []
    if not sch or not sch.get('milestones'):
        return []
    today = datetime.now().date()
    lines = [sch.get('plan_name') or '计划库']
    for m in sch['milestones'][:8]:
        d = m['date']
        st = m.get('status') or ''
        if not d:
            lines.append('%s 计划 待排期（%s）' % (m.get('name') or '', st or '状态未标'))
            continue
        if st in ('in-progress', 'pending', 'not-started', ''):
            if d < today:
                tail = '逾期 %d 天' % (today - d).days
            elif d == today:
                tail = '今天到期'
            else:
                tail = '剩余 %d 天' % (d - today).days
        else:
            tail = '已完成'
        lines.append('%s 计划 %s，%s（%s）' % (m.get('name') or '', d.strftime('%m/%d'), st or '状态未标', tail))
    return lines



def _parse_sw_schedule(text):
    """解析 SWPD Executive Summary 里的「SW Dev Schedule & Status Overview」。

    原件是三行并列：里程碑名 / Plan 日期 / CWV 日期。按行位置配对，
    不做任何日期猜测（此前回答就是把 SR6、CF 两行错位后当成"里程碑"）。
    """
    lines = [l.strip().lstrip('●').strip() for l in (text or '').splitlines() if l.strip()]
    start = None
    for i, l in enumerate(lines):
        if 'SW Dev Schedule' in l:
            start = i
            break
    if start is None:
        return None
    names, j = [], start + 1
    while j < len(lines) and lines[j] != 'Plan':
        names.append(lines[j])
        j += 1
    if j >= len(lines):
        return None
    plans, j = [], j + 1
    while j < len(lines) and lines[j] != 'CWV':
        plans.append(lines[j])
        j += 1
    if j >= len(lines):
        return None
    cwvs, j = [], j + 1
    while j < len(lines) and not lines[j].startswith('●'):
        cwvs.append(lines[j])
        j += 1
    md = re.compile(r'^(\d{1,2})-(\d{1,2})$')
    names = [n for n in names if n and not md.match(n)]
    plans = [p for p in plans if md.match(p)]
    cwvs = [c for c in cwvs if md.match(c)]
    n = min(len(names), len(plans), len(cwvs))
    if n < 3:
        return None
    return names[:n], plans[:n], cwvs[:n]


def _swpd_milestone_block(kb, name, key):
    """取最新一份 SWPD 计划表，整理成可直接照抄的里程碑表；取不到返回 ''。"""
    try:
        lname = (name or '').lower().replace('_', ' ')
        short = (key or '')[2:].lower() if (key or '').upper().startswith('EK') else ''
        docs = kb.list_documents() or []
        cands = []
        for d in docs:
            t = str(d.get('title') or '').lower()
            if not ((lname and lname in t) or (short and len(short) >= 5 and short in t)):
                continue
            if not any(w in t for w in ('swpd', 'executive', 'workbook', 'plan', 'schedule')):
                continue
            cands.append(d)
        if not cands:
            return ''
        cands.sort(key=lambda d: _title_rank(d.get('title') or ''), reverse=True)
        best = cands[0]
        data = kb.collection.get(where={"doc_id": best.get('doc_id')})
        texts = data.get('documents') or []
        src = next((t for t in texts if 'SW Dev Schedule' in (t or '')), '')
        parsed = _parse_sw_schedule(src)
        if not parsed:
            return ''
        alltext = '\n'.join(t or '' for t in texts)
        ym = re.search(r'(20\d{2})', alltext) or re.search(r'(20\d{2})', str(best.get('title') or ''))
        year = int(ym.group(1)) if ym else datetime.now().year
        names, plans, cwvs = parsed

        rows = []
        for nm, p, c in zip(names, plans, cwvs):
            pd = datetime.strptime('%d-%s' % (year, p), '%Y-%m-%d').date()
            cd = datetime.strptime('%d-%s' % (year, c), '%Y-%m-%d').date()
            diff = (cd - pd).days
            tail = '按期' if diff == 0 else ('延后 %d 天' % diff if diff > 0 else '提前 %d 天' % -diff)
            rows.append('| %s | %s | %s | %s |' % (nm, pd.isoformat(), cd.isoformat(), tail))

        gen = re.search(r'Generated\s+(\d{4}-\d{2}-\d{2} \d{2}:\d{2})', alltext)
        nxt = re.search(r'Next milestone\s+([^\n]{2,60})', alltext)
        approved = re.search(r'SW [A-Za-z ]{0,20}approved by\s*(\d{1,2}/\d{1,2})', alltext)
        head = '计划来源：%s%s（源文件 Santos_26_SWPD_Workbook.xlsx）' % (
            best.get('title') or 'SWPD 计划表',
            ('，生成 %s' % gen.group(1)) if gen else '')
        out = [head, '| 阶段 | 计划 | CWV（最新预计） | 偏差 |', '|---|---|---|---|'] + rows
        status_bits = []
        if approved:
            status_bits.append('SW RRR approved by %s' % approved.group(1))
        if nxt:
            status_bits.append('Next milestone %s' % nxt.group(1).strip())
        if status_bits:
            out.append('原文阶段状态：%s' % '；'.join(status_bits))
        return '\n'.join(out)
    except Exception as e:
        logger.warning('读取 SWPD 里程碑失败: %s', e)
        return ''


# ---------------------------------------------------------------- 知识库资料

def _is_noise_title(title):
    from services.ai.knowledge_base import is_noise_title
    return is_noise_title(title)


def collect_docs(kb, name, key):
    """按主题分别检索，只留本项目文档；同一文档的多个版本只取最新的一份。

    返回顺序 = 来源编号顺序：计划 / 周报 / 测试 / 其它。
    """
    status_doc = 'project_status_%s' % key
    lname = (name or '').lower().replace('_', ' ').strip()
    short = (key or '')[2:].lower() if (key or '').upper().startswith('EK') else ''
    all_docs = []
    try:
        all_docs = kb.list_documents() or []
    except Exception as e:
        logger.warning('读取文档清单失败: %s', e)
    project_ids, newest_ids = [], []
    newest = {}                      # 文档族 → 最新版本的 doc_id
    for d in all_docs:
        did = d.get('doc_id')
        title = str(d.get('title') or '')
        t = title.lower().replace('_', ' ')
        if not did or not ((lname and lname in t) or (short and len(short) >= 5 and short in t)):
            continue
        if _is_noise_title(title):
            continue
        project_ids.append(did)
        if did == status_doc:
            continue
        fam = _title_family(title)
        cur = newest.get(fam)
        # 超大文档（如整份 CSV 报表拆出的几千个片段）不参与综述：拉取向量太慢，也容易挤掉真正的结论性文档
        if int(d.get('chunk_count') or 0) > 600:
            continue
        if cur is None or _title_rank(title) > _title_rank(cur[1]):
            newest[fam] = (did, title)
    newest_ids = [v[0] for v in newest.values()]

    aspects = []
    for tpl, title_any in _ASPECTS:
        scope = newest_ids
        if title_any:
            scope = [did for did, title in newest.values()
                     if any(w in title.lower() for w in title_any)]
        if scope:
            aspects.append(('%s %s' % (name, tpl), scope))
    try:
        hits = _scoped_search(kb, aspects)
    except Exception as e:
        logger.warning('综述范围内检索失败，回退全库检索: %s', e)
        hits = []
        for text, scope in aspects:
            hits.extend(kb.query(text, top_k=2, doc_filter=scope) or [])

    picked = {}          # 版本族 → 最新的一个
    order = []
    for c in hits:
        meta = c.get('metadata') or {}
        did = meta.get('doc_id') or ''
        # 项目状态文档与实时数据同源，正文以实时数据块为准，避免重复占篇幅
        if not did or did == status_doc or did not in project_ids:
            continue
        fam = _title_family(meta.get('title') or '')
        if fam not in picked:
            picked[fam] = dict(c)
            picked[fam]['_n'] = 1
            order.append(fam)
        elif picked[fam]['_n'] < 2:          # 同一文档最多带 2 个片段
            picked[fam]['content'] = (picked[fam].get('content') or '') + '\n' + (c.get('content') or '')
            picked[fam]['_n'] += 1
    for c in picked.values():
        c.pop('_n', None)
    return [picked[f] for f in order][:_MAX_DOCS]


def _cos(a, b):
    dot = na = nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    return dot / ((na ** 0.5) * (nb ** 0.5) or 1)


def _scoped_search(kb, aspects, per_aspect=2):
    """只在指定文档内检索：一次取出这些文档的全部片段，在本地按主题打分。

    比逐个主题走全库检索快得多（全库每次都要把几千个片段拉一遍）。
    返回 [{content, metadata}]，按主题顺序。
    """
    from services.ai.knowledge_base import get_embedding_func, get_rerank_model
    ids = sorted({i for _, scope in aspects for i in scope})
    if not ids:
        return []
    data = kb.collection.get(where={"doc_id": {"$in": ids}},
                             include=["documents", "metadatas", "embeddings"])
    docs, metas, embs = data.get('documents') or [], data.get('metadatas') or [], data.get('embeddings')
    if not docs or embs is None:
        raise RuntimeError('范围内没有片段或没有向量')
    q_embs = get_embedding_func()([text for text, _ in aspects])
    reranker = get_rerank_model()
    out = []
    for (text, scope), qe in zip(aspects, q_embs):
        scope = set(scope)
        cand = sorted(((_cos(qe, embs[i]), i) for i in range(len(docs))
                       if (metas[i] or {}).get('doc_id') in scope), reverse=True)[:6]
        if reranker and len(cand) > 1:
            scores = reranker.predict([(text, (docs[i] or '')[:600]) for _, i in cand])
            cand = [cand[j] for j in sorted(range(len(cand)), key=lambda j: -float(scores[j]))]
        for score, i in cand[:per_aspect]:
            out.append({"content": docs[i], "metadata": dict(metas[i] or {}, chunk_index=i),
                        "score": score, "source": "scoped"})
    return out


def _title_rank(title):
    """标题里的周数 / 版本号 / 日期，越大越新。"""
    t = (title or '').lower()
    w = re.search(r'[-_ ]w(\d{1,2})(?![0-9])', t)
    v = re.search(r'[-_ ]v(\d+(?:\.\d+)*)', t)
    d = re.search(r'(20\d{2})[-_.]?(\d{2})[-_.]?(\d{2})', t)
    return (int(d.group(0).replace('-', '').replace('.', '').replace('_', '')) if d else 0,
            int(w.group(1)) if w else 0,
            [int(x) for x in v.group(1).split('.')] if v else [0])


def _title_family(title):
    """去掉周数 / 版本号 / 日期后文档名 → 同一文档的不同版本归为一族。"""
    t = (title or '').lower()
    t = re.sub(r'doc_[0-9a-f]{6,}', '', t)
    t = re.sub(r'[-_ ]?w\d{1,2}([-_]z?[a-z0-9-]+)?', '', t)     # W47 / W38-ZHANSP1-F6FFD92
    t = re.sub(r'v\d+(\.\d+)*', '', t)
    t = re.sub(r'\d{4,}', '', t)
    return re.sub(r'[^a-z0-9\u4e00-\u9fff]+', '', t)


def _context_time(c):
    from services.kb_citation import extract_data_time
    m = c.get('metadata') or {}
    return extract_data_time(m, c.get('content', ''))


def build_prompt(question, live, docs, structure=None, name_hint='', milestones=''):
    head = re.search(r'数据时间 (\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2})?)', live)
    asof = head.group(1) if head else '未知'
    name = ''
    nm = re.search(r'【实时数据】(.+?)（', live)
    if nm:
        name = nm.group(1)
    blocks = []
    for i, c in enumerate(docs):
        m = c.get('metadata') or {}
        t = _context_time(c)
        blocks.append('[来源%d: %s | %s%s]\n%s' % (
            i + 1, m.get('title', '未知'), m.get('category', '其他'),
            ' | 数据时间 %s' % t if t else '', (c.get('content') or '')[:_DOC_CHARS]))
    ms_section = ('\n\n## 证据三：里程碑原件（SWPD 计划表，进度表只能照抄这里）\n' + milestones
                  if milestones else '')
    return """请基于下面两份证据回答用户的问题，并按给定结构组织。

## 证据一：实时数据（项目助手快照，数值以此为准，引用时标注 [实时数据]）
{live}

## 证据二：知识库资料（引用时标注 [来源N]）
{docs}{ms}

## 用户问题：
{q}

## 回答结构（没有资料支撑的小节直接省略）：
{structure}

## 硬性规则：
{rules}""".format(live=live, docs='\n\n---\n\n'.join(blocks) or '（没有检索到相关资料）',
                  ms=ms_section,
                  q=question,
                  structure=(structure or STRUCTURE).replace('{项目}', name_hint or name or '项目').replace('{日期}', asof),
                  rules=RULES)


# ---------------------------------------------------------------- 对外接口

def _fallback(row):
    from routes.knowledge_base import _project_cr_answer
    return _project_cr_answer(row)[0]


def _finalize(answer, live, docs, kb, note=''):
    """组装返回结构。note 是已生成好的核验提示（调用方负责拼进 answer）。

    这里顺手做「数字级引用」：回答里只属于一个证据块的数字，后面补 [来源N]/[实时数据]。
    """
    from services.kb_citation import build_citations
    from services.kb_verify import annotate
    contexts = kb._dedup_contexts(docs) if docs else []
    if live:
        m = re.search(r'【实时数据】(.+?)（(.+?)）· 数据时间 (\S+ \S+|\S+)', live)
        contexts.append({
            'title': '项目助手实时快照 · %s' % (m.group(1) if m else row_name(live)),
            'category': '实时数据', 'content': live[:600], 'doc_id': '',
            'data_time': m.group(3) if m else '', 'live': True,
        })
    blocks = []
    if live:
        blocks.append(('实时数据', live))
    for i, c in enumerate(docs):
        title = ((c.get('metadata') or {}).get('title') or '')
        positions = [j for j, x in enumerate(contexts) if title and x.get('title') == title]
        if len(positions) == 1:                  # 去重后位置唯一才对得上 [来源N]
            blocks.append(('来源%d' % (positions[0] + 1), c.get('content') or ''))
    body = annotate(answer, blocks)
    citations = build_citations(contexts, limit=len(contexts)) if contexts else []
    return {'answer': body + note, 'contexts': contexts, 'citations': citations,
            'insufficient': False, 'note': note}


def row_name(live):
    m = re.search(r'【实时数据】(.+)', live)
    return m.group(1).strip() if m else ''


# 指标类问题（性能 / 功耗 / 续航…）：把项目助手快照里对应模块的未解决 Critical/Blocker
# 作为实时数据附给模型。这些专项测试 CR 的标题里通常带实测值和标准值，是现成的指标数据。
_METRIC_KEYS = (('性能', 'performance'), ('功耗', 'power'), ('续航', 'battery'), ('待机', 'battery'),
                ('ebl', 'ebl'), ('发热', 'thermal'), ('温度', 'thermal'), ('gps', 'gps'),
                ('心率', 'heart'), ('血氧', 'oxygen'), ('压力', 'pressure'), ('睡眠', 'sleep'),
                ('蓝牙', 'bluetooth'), ('内存', 'memory'), ('埋点', 'print log'), ('运动', 'exercise'))


# EBL（电池寿命）专门数据：来自 EBL 页同步的 Looker Studio 曲线，按固件给 EBL75 天数
_EBL_WORDS = ('ebl', '续航', '待机', 'battery', '电池', '使用天数')
# DOU / days of use 也是同一个指标，但中文紧贴英文时 \b 不成立，用 [a-z0-9] 断言
_EBL_RE = re.compile(r'(?<![a-z0-9])(?:dou|ebl)(?![a-z0-9])|days?\s*of\s*use', re.I)


def ebl_block(question):
    """问 EBL/DOU/续航/待机 时，把 EBL 页的真实曲线数据附给模型；不适用返回 ''。"""
    q = (question or '').lower()
    if not any(w in q for w in _EBL_WORDS) and not _EBL_RE.search(q):
        return ''
    try:
        from services import ebl_data
        from services.kb_sources import cr_projects
        from routes.knowledge_base import _match_project_row

        projects = ebl_data.project_options()
        keys = {p['key'] for p in projects}
        row = _match_project_row(cr_projects() or [], question)
        key = (row or {}).get('key') or ''
        if key not in keys:
            key = ''
            for p in projects:
                if (p.get('name') or '').lower() in q or (p.get('key') or '').lower() in q:
                    key = p['key']
                    break
        if not key:
            # 没点名项目时，只有唯一一个有数据的项目才直接用它，避免张冠李戴
            with_data = [p for p in projects if ebl_data.load_raw(p['key'])]
            if len(with_data) == 1:
                key = with_data[0]['key']
            else:
                return ''
        if not key:
            return ''
        raw = ebl_data.load_raw(key) or {}
        series = [s for s in (raw.get('series') or []) if s.get('ebl75_days') is not None]
        if not series:
            return ''
        vals = []
        prev = None
        for s in series:
            try:
                v = round(float(s.get('ebl75_days')), 2)
            except Exception:
                logger.debug("[silent] ebl_block 忽略异常", exc_info=True)
                continue
            delta = None if prev is None else round(v - prev, 2)
            vals.append({'firmware': s.get('firmware') or '', 'value': v, 'delta': delta})
            prev = v
        if not vals:
            return ''
        metric = raw.get('metric') or {}
        label = metric.get('label') or 'EBL 75th'
        unit = metric.get('unit') or '天'
        asof = str((raw.get('source') or {}).get('as_of') or raw.get('captured_at') or '')[:16]
        latest = vals[-1]
        last3 = vals[-3:]
        avg3 = round(sum(x['value'] for x in last3) / len(last3), 2)
        best = max(vals, key=lambda x: x['value'])
        worst = min(vals, key=lambda x: x['value'])
        L = ['【实时数据】EBL · %s（%s）· 数据时间 %s · 指标 %s（%s，来自 EBL 页同步的 Looker Studio 曲线）'
             % (raw.get('project_name') or key, key, asof, label, unit)]
        def _delta_txt(d):
            if d is None:
                return ''
            return '（较上一版 %+.2f，即%s %.2f）' % (d, '上升' if d > 0 else '下降', abs(d))
        L.append('- 最新固件 %s：%s = %s %s%s' % (
            latest['firmware'], label, latest['value'], unit, _delta_txt(latest['delta'])))
        L.append('- 最近 3 个固件均值：%s %s（%s）' % (
            avg3, unit, '、'.join('%s %s' % (x['firmware'], x['value']) for x in last3)))
        L.append('- 区间最佳：%s %s（%s）；最差：%s %s（%s）' % (
            best['value'], unit, best['firmware'], worst['value'], unit, worst['firmware']))
        L.append('- 最近 5 个固件走势：%s' % '；'.join(
            '%s %s%s' % (x['firmware'], x['value'], _delta_txt(x['delta']))
            for x in vals[-5:]))
        note = raw.get('selection_note') or ''
        if note:
            L.append('- 取数口径：%s' % note)
        return '\n'.join(L)
    except Exception as e:
        logger.warning('EBL 实时数据组装失败: %s', e)
        return ''


def metric_block(question):
    """问题提到某项目 + 某项指标 → 返回对应模块的实时数据块；不适用时返回 ''。"""
    q = (question or '').lower()
    keys = [(zh, en) for zh, en in _METRIC_KEYS if zh in q or en in q]
    if not keys:
        return ''
    try:
        from services.kb_sources import cr_projects
        from services.pa_snapshot import load_snapshot
        from routes.knowledge_base import _match_project_row
        rows = cr_projects()
        row = _match_project_row(rows, question) if rows else None
        snap = load_snapshot(row.get('key') or '') if row else None
        if not snap:
            return ''
        mods = [m for m in (snap.get('modules') or [])
                if any(z in (m.get('module') or '').lower() or (len(en) > 2 and en in (m.get('module') or '').lower())
                       for z, en in keys)]
        if not mods:
            return ''
        mods.sort(key=lambda m: (int(m.get('bc') or 0), int(m.get('unresolved') or 0)), reverse=True)
        asof = str(row.get('update_time') or snap.get('generated_at') or '')[:16]
        L = ['【实时数据】%s（%s）· 数据时间 %s · 与问题相关的模块及其未解决 Blocker/Critical'
             '（专项测试 CR 的标题里通常带实测值与标准值）' % (row.get('project') or row.get('key'), row.get('key') or '', asof)]
        for m in mods[:4]:
            L.append('- %s：未解决 %d，其中 Blocker %d、Critical %d（BC 合计 %d），判定 %s' % (
                m.get('module'), int(m.get('unresolved') or 0), int(m.get('b') or 0),
                int(m.get('c') or 0), int(m.get('b') or 0) + int(m.get('c') or 0),
                'FAIL' if m.get('fail') else 'PASS'))
            for it in (m.get('top_list') or [])[:6]:
                L.append('  - [%s] %s（%s，%s，创建 %s）' % (
                    it.get('id') or '', _cut(it.get('title'), 160), (it.get('sev') or '').capitalize(),
                    it.get('status') or '', str(it.get('created') or '')[:10] or '未知'))
        return '\n'.join(L)
    except Exception as e:
        logger.warning('指标实时数据组装失败: %s', e)
        return ''


def _cache_get(question, key, asof):
    k = (question.strip(), key)
    with _cache_lock:
        e = _cache.get(k)
    if e and e['asof'] == asof and time.time() - e['ts'] < _CACHE_TTL:
        return e
    return None


def _cache_put(question, key, asof, result):
    with _cache_lock:
        _cache[(question.strip(), key)] = {'ts': time.time(), 'asof': asof, 'result': result}
        if len(_cache) > 50:
            for old in sorted(_cache, key=lambda x: _cache[x]['ts'])[:20]:
                _cache.pop(old, None)


def _cache_get_stale(question, key, max_age=_STALE_MAX_AGE):
    """v13.6.0 数据刷新后的旧综述：不看 asof，只要不超过 max_age 就返回（先答旧的，后台重算）。"""
    with _cache_lock:
        e = _cache.get((question.strip(), key))
    if e and time.time() - e['ts'] < max_age and (e.get('result') or {}).get('answer'):
        return e
    return None


def _refresh_stale_in_background(kb, question, row):
    """后台重算旧综述并写回缓存；同一个 (问题, 项目) 同时只跑一个刷新线程。"""
    key = (question.strip(), row.get('key'))
    with _refresh_lock:
        if key in _refreshing:
            return False
        _refreshing.add(key)

    def _run():
        try:
            synthesize(kb, question, row)
        finally:
            with _refresh_lock:
                _refreshing.discard(key)

    try:
        threading.Thread(target=_run, name='kb-summary-refresh', daemon=True).start()
        return True
    except Exception as exc:
        logger.debug('综述后台刷新线程启动失败: %s', exc)
        with _refresh_lock:
            _refreshing.discard(key)
        return False


def prepare(kb, question, row, live=None, facts=None):
    """备证据。返回 dict(live, docs, prompt, name, asof)；快照不存在时返回 None。"""
    if live is None:
        live, facts = build_live_block(row)
    if not live:
        return None
    docs = collect_docs(kb, facts['name'], facts['key'])
    milestones = _swpd_milestone_block(kb, facts['name'], facts['key'])
    return {'live': live, 'docs': docs,
            'prompt': build_prompt(question, live, docs, milestones=milestones),
            'name': facts['name'], 'asof': facts['asof'], 'milestones': milestones}


def synthesize(kb, question, row):
    try:
        from services.ai.knowledge_base import get_llm_response
        from services.kb_verify import verify_note
        pack = prepare(kb, question, row)
        if not pack:
            return None
        hit = _cache_get(question, row.get('key'), pack['asof'])
        if hit:
            return hit['result']
        answer = get_llm_response(pack['prompt'], system=SYSTEM, temperature=0.2,
                                  max_tokens=MAX_TOKENS).strip()
        if not answer or _is_llm_error(answer):
            logger.warning('综述模型失败，回退确定性回答: %s', answer[:80])
            return None
        evidence = [pack['live'], pack.get('milestones') or ''] + [(c.get('content') or '') for c in pack['docs']]
        note = verify_note(answer, evidence)
        result = _finalize(answer, pack['live'], pack['docs'], kb, note)
        _cache_put(question, row.get('key'), pack['asof'], result)
        return result
    except Exception as e:
        logger.error('项目状态综述失败: %s', e, exc_info=True)
        return None


def is_compare_question(question):
    q = (question or '').lower()
    return any(w in q for w in ('对比', '相比', '比较', ' vs ', 'vs.', '谁更', '哪个项目更', '差距'))


def synthesize_compare(kb, question, rows):
    """非流式对比（ask 接口用）。"""
    parts, docs = [], []
    for r in rows[:2]:
        block, facts = build_live_block(r)
        if block:
            parts.append(block)
        for c in collect_docs(kb, facts['name'], facts['key'])[:3]:
            docs.append(c)
    live = '\n\n'.join(parts)
    if not live:
        return None
    from services.ai.knowledge_base import get_llm_response
    from services.kb_verify import verify_note
    name = ' vs '.join(r.get('project') or r.get('key') or '' for r in rows)
    prompt = build_prompt(question, live, docs, structure=COMPARE, name_hint=name)
    answer = get_llm_response(prompt, system=SYSTEM, temperature=0.2, max_tokens=MAX_TOKENS).strip()
    if not answer or _is_llm_error(answer):
        return None
    evidence = [live] + [(c.get('content') or '') for c in docs]
    note = verify_note(answer, evidence)
    return _finalize(answer, live, docs, kb, note)


def synthesize_compare_stream(kb, question, rows):
    """多项目对比：把各自实时数据块拼在一起，按对比结构作答。"""
    from services.ai.knowledge_base import get_llm_stream, build_suggestions
    from services.kb_verify import verify_note
    keys = [r.get('key') or '' for r in rows]
    name = ' vs '.join(r.get('project') or r.get('key') or '' for r in rows)
    try:
        parts, docs = [], []
        for r in rows[:2]:
            block, facts = build_live_block(r)
            if block:
                parts.append(block)
            for c in collect_docs(kb, facts['name'], facts['key'])[:3]:
                docs.append(c)
        live = '\n\n'.join(parts)
        if not live:
            raise RuntimeError('快照不存在')
        yield {"type": "status", "stage": "retrieve", "text": "正在调取 %s 的实时数据…" % name}
        prompt = build_prompt(question, live, docs, structure=COMPARE, name_hint=name)
        titles = [(c.get('metadata') or {}).get('title') or '' for c in docs]
        titles = [t for t in titles if t]
        yield {"type": "status", "stage": "read",
               "text": "已读取 %d 个项目的实时快照" % len(parts) + ("，正在阅读 " + "、".join(titles[:3]) if titles else ""),
               "titles": titles[:5], "count": len(titles) + len(parts)}
        yield {"type": "status", "stage": "generate", "text": "正在对比作答…"}
        gen = get_llm_stream(prompt, system=SYSTEM, temperature=0.2, max_tokens=MAX_TOKENS)
        first = next(gen, '')
        if _is_llm_error(first):
            raise RuntimeError(first)
        full = [first]
        yield {"type": "token", "token": first}
        for tok in gen:
            if _is_llm_error(tok):
                break
            full.append(tok)
            yield {"type": "token", "token": tok}
        answer = ''.join(full).strip()
        if not answer:
            raise RuntimeError('模型没有返回内容')
        evidence = [live] + [(c.get('content') or '') for c in docs]
        note = verify_note(answer, evidence)
        if note:
            yield {"type": "token", "token": note}
            answer += note
        result = _finalize(answer, live, docs, kb)
        yield {"type": "done", "contexts": result["contexts"], "citations": result["citations"],
               "insufficient": False, "cached": False, "answer": result["answer"],
               "suggestions": build_suggestions(question, result["contexts"])}
    except Exception as e:
        logger.error('项目对比失败: %s', e, exc_info=True)
        out = ['**%s 对比**（实时数据）' % name, '']
        for r in rows[:2]:
            block, _ = build_live_block(r)
            if block:
                out.append(block)
        yield {"type": "token", "token": '\n\n'.join(out)}
        yield {"type": "done", "contexts": [], "citations": [], "insufficient": False,
               "cached": False, "suggestions": build_suggestions(question, [])}


def synthesize_stream(kb, question, row):
    """流式综述。事件类型与 KnowledgeBase.ask_stream 一致：
    status(retrieve/read/generate) / token / done。模型失败时输出确定性回答。"""
    from itertools import chain
    from services.ai.knowledge_base import get_llm_stream
    from services.ai.knowledge_base import build_suggestions
    from services.kb_verify import verify_note
    name = row.get('project') or row.get('key') or '项目'
    pack = None
    try:
        hit_key = row.get('key')
        live, facts = build_live_block(row)
        asof = facts.get('asof', '')
        hit = _cache_get(question, hit_key, asof) if live else None
        if hit:
            r = hit['result']
            yield {"type": "status", "stage": "read", "cached": True, "text": "命中缓存，直接回答",
                   "titles": [c.get("title") for c in (r.get("contexts") or [])][:3]}
            yield {"type": "token", "token": r["answer"]}
            yield {"type": "done", "contexts": r["contexts"], "citations": r.get("citations", []),
                   "insufficient": False, "cached": True, "answer": r["answer"],
                   "suggestions": build_suggestions(question, r.get("contexts"))}
            return
        # v13.6.0 stale-while-revalidate：数据刷新 / 缓存过期后不干等几十秒重算，先给上次综述，
        # 后台线程用最新快照重算并写回缓存（下次提问即命中新结果）。
        stale = _cache_get_stale(question, hit_key) if live else None
        if stale:
            r = stale['result']
            refreshed = _refresh_stale_in_background(kb, question, row)
            yield {"type": "status", "stage": "read", "cached": True,
                   "text": ("数据有更新，先给出上次综述，后台正在用最新快照刷新…" if refreshed
                            else "命中稍旧的缓存综述，直接回答")}
            yield {"type": "token", "token": r["answer"]}
            yield {"type": "done", "contexts": r.get("contexts") or [], "citations": r.get("citations", []),
                   "insufficient": False, "cached": True, "stale": True, "answer": r["answer"],
                   "suggestions": build_suggestions(question, r.get("contexts"))}
            return
        yield {"type": "status", "stage": "retrieve",
               "text": "实时快照：总 Bug %s · 未解决 %s · Blocker %s · Critical %s · BC %s · 健康分 %s（数据时间 %s），正在检索项目资料…"
               % (facts.get('total') if facts.get('total') is None else '{:,}'.format(facts.get('total')),
                  facts.get('unresolved'), facts.get('blocker'), facts.get('critical'),
                  facts.get('bc'), facts.get('health'), asof or '未标注')}
        pack = prepare(kb, question, row, live=live, facts=facts)
        if not pack:
            raise RuntimeError('快照不存在')
        titles = [((c.get('metadata') or {}).get('title') or '') for c in pack['docs']]
        titles = [t for t in titles if t]
        yield {"type": "status", "stage": "read",
               "text": "已读取实时快照" + ("，正在阅读 " + "、".join(titles[:3]) + ("…" if len(titles) > 3 else "") if titles else ""),
               "titles": titles[:5], "count": len(titles) + 1}
        yield {"type": "status", "stage": "generate", "text": "正在综合作答…"}

        gen = get_llm_stream(pack['prompt'], system=SYSTEM, temperature=0.2, max_tokens=MAX_TOKENS)
        first = next(gen, '')
        if _is_llm_error(first):
            raise RuntimeError(first)
        parts = [first]
        yield {"type": "token", "token": first}
        broke = False
        for tok in gen:
            if _is_llm_error(tok):
                broke = True
                break
            parts.append(tok)
            yield {"type": "token", "token": tok}
        answer = ''.join(parts).strip()
        if not answer:
            raise RuntimeError('模型没有返回内容')
        if broke:
            tail = '\n\n（模型输出中断，以下是实时数据摘要）\n\n' + _fallback(row)
            yield {"type": "token", "token": tail}
            answer += tail
        evidence = [pack['live'], pack.get('milestones') or ''] + [(c.get('content') or '') for c in pack['docs']]
        note = verify_note(answer, evidence)
        if note:
            yield {"type": "token", "token": note}
            answer += note
        result = _finalize(answer, pack['live'], pack['docs'], kb)
        _cache_put(question, row.get('key'), pack['asof'], result)
        yield {"type": "done", "contexts": result["contexts"], "citations": result["citations"],
               "insufficient": False, "cached": False, "answer": result["answer"],
               "suggestions": build_suggestions(question, result["contexts"])}
    except Exception as e:
        logger.error('项目状态综述(流式)失败，回退确定性回答: %s', e)
        yield {"type": "token", "token": _fallback(row)}
        yield {"type": "done", "contexts": [], "citations": [], "insufficient": False,
               "cached": False, "suggestions": build_suggestions(question, [])}
