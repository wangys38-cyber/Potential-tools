"""
智能知识库服务 v3.0 - 检索质量终局版
- 混合检索：向量语义 + BM25关键词 + 语义触发
- 上下文感知分块：表格/甘特图整块保留
- 查询改写：LLM自动扩展查询意图
- 引用溯源：精确到chunk
- 中文Embedding (bge-small-zh-v1.5)
- Rerank重排序
- 对话历史 + 回答缓存
"""
import os
import logging

logger = logging.getLogger(__name__)

os.environ['HF_ENDPOINT'] = 'https://hf-mirror.com'
os.environ['HF_HUB_DISABLE_SYMLINKS_WARNING'] = '1'
os.environ['HF_HUB_DISABLE_XET'] = '1'
os.environ['TOKENIZERS_PARALLELISM'] = 'false'

# CPU推理线程优化：22 核实测 12 线程最快（bge-large-zh 8 条约 7s；4 线程要 18s，20 线程反而更慢），
# 留出其余核心给 Web 服务，批量导入时问答请求不会被饿死。
_EMBED_THREADS = max(4, min(12, (os.cpu_count() or 8) - 2))

# ==================== v13.3.37 Embedding 换 ONNX int8（内存从 ~2GB 降到 ~420MB） ====================
# 原实现用 sentence-transformers + torch 跑 bge-large-zh-v1.5(fp32)：
#   torch 一导入就多开 30+ 线程；模型加载后进程 830MB，第一次 encode 后涨到 2GB（工作集）/3.4GB（提交），
#   光这一个模型就占了服务 70% 的内存。
# 改为 onnxruntime 跑官方权重量化后的 int8 ONNX（Xenova/bge-large-zh-v1.5 onnx/model_int8.onnx，311MB）：
#   常驻 ~420MB、单条查询 0.02s；服务进程里不再 import torch。
#   检索一致性实测（知识库 18580 个 chunk）：与 torch 版 top10 重合 8.9/10、top1 一致 8/10，分数只差 ~0.005。
# 可用环境变量切换/覆盖：
#   PT_KB_EMBED_ENGINE=torch   回退到旧的 sentence-transformers（需要 torch）
#   PT_KB_EMBED_ONNX_DIR=...   指定模型目录（默认 <项目>/models/bge-large-zh-v1.5-onnx）
_ROOT_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_ONNX_EMBED_ENGINE = (os.environ.get('PT_KB_EMBED_ENGINE', 'onnx').strip().lower() or 'onnx')
_ONNX_EMBED_DIR = (os.environ.get('PT_KB_EMBED_ONNX_DIR', '').strip()
                   or os.path.join(_ROOT_DIR, 'models', 'bge-large-zh-v1.5-onnx'))
# ONNX 推理批大小：4×512token 一批时峰值只多 ~10MB（关闭内存池后每批都归还）；批太大反而拉高峰值
_ONNX_EMBED_BATCH = 4
_ONNX_EMBED_MAX_LEN = 512

import logging
import gc
import hashlib
import math
import re
import time
import threading
from collections import Counter
from typing import List, Dict, Any, Optional

KB_DIR = os.path.join(os.environ.get('DB_DIR', r'D:\app\data'), 'knowledge_base')
os.makedirs(KB_DIR, exist_ok=True)

# 检索相关性下限：低于该分数视为「知识库里没有相关内容」，避免模型拿无关片段硬编
RELEVANCE_FLOOR = 0.10

# 全局缓存
_embedding_model = None
_rerank_model = None
_answer_cache: Dict[str, Dict] = {}
_chat_history: Dict[int, List[Dict]] = {}
_bm25_index = None  # BM25索引 {user_id: (docs, bm25_obj)}
_embedding_cache = {}  # query->embedding缓存

CACHE_TTL = 24 * 3600
MAX_HISTORY_TURNS = 5


def _history_oldest_first(history) -> List[Dict]:
    """把对话历史归一化成「时间正序（最早 → 最新）」再交给检索 / 提示词（v13.4.8）。

    路由以前传的是 DB 的倒序列表（最新在前）：``recent[-MAX_HISTORY_TURNS:]`` 取到的是最旧几轮，
    ``for h in reversed(history)`` 拿到的是最旧那一问，追问时上下文完全对不上。
    有 created_at 时按时间判断并翻转；没有时间戳时认为调用方已按时间正序传（路由侧已保证）。
    """
    rows = [h for h in (history or []) if isinstance(h, dict)]
    if len(rows) < 2:
        return rows
    stamps = [str(r.get('created_at') or '') for r in rows]
    if all(stamps) and stamps[0] > stamps[-1]:
        rows.reverse()
    return rows

# v13.3.39：全局缓存加上限，避免常驻服务越跑越慢/越吃越多。
# _answer_cache 每条都带 1024 维 q_emb，语义缓存命中要逐条做纯 Python 点积；
# 无上限时条目只增不减，既占内存又让每次问答的缓存查找越来越慢。
_ANSWER_CACHE_MAX = 300
_EMBEDDING_CACHE_MAX = 500

# HyDE（假设性回答）要多一次 LLM 往返，实测每次 2~6s；默认关闭，需要时设 PT_KB_HYDE=1 打开
_ENABLE_HYDE = os.environ.get('PT_KB_HYDE', '').strip().lower() in ('1', 'true', 'yes')
_rewrite_cache: Dict[str, str] = {}
_hyde_cache: Dict[str, str] = {}
_AUX_CACHE_MAX = 200

# 回答生成后的数字核验（services.kb_verify）
from services.kb_verify import verify_note  # noqa: E402


def _live_asof(live_block):
    """实时数据块的数据时间，用作答案缓存键的一部分：快照更新后旧答案不再命中。"""
    m = re.search(r'数据时间 (\d{4}-\d{2}-\d{2} \d{2}:\d{2})', live_block or '')
    return m.group(1) if m else ''


def _put_answer_cache(cache_key, entry):
    """写答案缓存，超过上限时淘汰时间戳最旧的一条。"""
    _answer_cache[cache_key] = entry
    while len(_answer_cache) > _ANSWER_CACHE_MAX:
        oldest = min(_answer_cache, key=lambda k: _answer_cache[k].get('timestamp', 0))
        _answer_cache.pop(oldest, None)


def _live_context(live_block):
    """把实时数据块包装成一条「来源」，供前端来源面板展示（不占 [来源N] 编号）。"""
    m = re.search(r'【实时数据】(.+?)（', live_block or '')
    return {'title': '项目助手实时快照 · %s' % (m.group(1) if m else '项目数据'),
            'category': '实时数据', 'content': (live_block or '')[:600], 'doc_id': '',
            'live': True}

_ANSWER_SYSTEM = (
    '你是项目经理的研究助理，只基于给定的知识库片段作答，不凭记忆补充事实；'
    '资料里确实没有的，明确说没有。'
    '【命名对照】文档编号里的 ARL = Arceau Lite（如 ARL-FR-PAY-001 就是 Arceau Lite 的 NFC 文档）；'
    'EKSANTOS = Santos，EKATLAS = Atlas，EKANDES = Andes，EKPASHA = Pasha，EKHARMONY = Harmony。'
    '标题、编号或正文出现上述代号，就等同于同一个产品；不要因为它写成缩写就判定“不适用于该产品”'
    '或者说“知识库中没有提及”。')

# 项目关键词 -> eDart 项目Key（用于按项目范围过滤检索上下文，防止跨项目文档混入）
# 长关键词在前，避免 'pasha row' 被 'pasha' 抢先命中
_PROJECT_KEYWORDS = [
    ('pasha row', 'EKPASHALOC'),
    ('pashaloc', 'EKPASHALOC'),
    ('pasha', 'EKPASHA'),
    ('santos', 'EKSANTOS'),
    ('桑托斯', 'EKSANTOS'),
    ('三朝', 'EKSANTOS'),
    ('三超', 'EKSANTOS'),
    ('三潮', 'EKSANTOS'),
    ('harmony', 'EKHARMONY'),
    ('arceau', 'EKARCEAULT'),
    ('阿索莱特', 'EKARCEAULT'),
    ('andes', 'EKANDES'),
    ('atlas', 'EKATLAS'),
    ('juste', 'EKJUSTE'),
    ('madison', 'EKMADISON'),
    ('qira', 'EKQIRA'),
    ('moto', 'EKMOTO'),
]


def _match_project(text):
    """从文本（问题或文档标题）中识别所属项目Key；识别不到返回None。"""
    if not text:
        return None
    low = text.lower()
    for kw, key in _PROJECT_KEYWORDS:
        if kw in low:
            return key
    return None


def is_noise_title(title):
    """自测 / 临时 / CSV 行片段类文档不值得当来源。"""
    t = str(title or '').strip().lower()
    return bool(t) and (t.startswith('_') or '__' in t or 'selftest' in t)


def build_suggestions(question, contexts=None, limit=3):
    """规则生成推荐追问：不调 LLM，零延迟、零成本。

    思路同 Copilot Chat 的 suggested follow-ups：围绕「同一个项目 + 换一个维度」，
    让用户从一次问答自然滑到下一次，而不是每次都从零想问题。
    """
    q = (question or '').strip()
    low = q.lower()
    _display = {
        'EKSANTOS': 'Santos', 'EKATLAS': 'Atlas', 'EKANDES': 'Andes',
        'EKHARMONY': 'Harmony', 'EKARCEAULT': 'Arceau', 'EKPASHA': 'Pasha',
        'EKPASHALOC': 'Pasha Row',
    }
    key = _match_project(q)
    if key is None:
        for c in (contexts or []):
            key = _match_project((c.get('metadata') or {}).get('title', ''))
            if key:
                break
    subject = _display.get(key, 'Santos')

    metric_kw = ('性能', '功耗', '续航', 'ebl', 'thermal', '温度', '发热', '内存', 'cpu', 'fps', '跑分', '待机')
    cr_kw = ('cr', 'bug', 'blocker', '未解决', '严重', '解决率', '缺陷', '工单', 'critical')
    sched_kw = ('排期', '计划', '节点', '进度', '时间表', 'cwv', '什么时候', 'milestone', 'mr')
    roster_kw = ('成员', '分工', '名单', 'roster', '负责人', '团队')

    if any(k in low for k in metric_kw):
        cand = [f'{subject} 的 EBL 续航数据怎么样？',
                f'{subject} 的功耗趋势如何？',
                f'{subject} 相比上周性能有什么变化？',
                f'{subject} 的 Thermal 表现怎么样？']
    elif any(k in low for k in cr_kw):
        cand = [f'{subject} 当前有哪些 Blocker？',
                f'{subject} 本周新增了多少 CR？',
                f'{subject} 未解决 CR 的趋势怎么样？',
                f'{subject} 的 Critical 问题主要在哪些模块？']
    elif any(k in low for k in sched_kw):
        cand = [f'{subject} 下一个节点是什么时候？',
                f'{subject} 的排期相比上周有什么变化？',
                f'{subject} 目前有哪些风险？',
                f'{subject} 的 MR 节点完成情况如何？']
    elif any(k in low for k in roster_kw):
        cand = [f'{subject} 的模块负责人是谁？',
                f'{subject} 的分工表最新版本是哪个？',
                f'{subject} 项目成员有多少人？',
                f'{subject} 的 RACI 是怎么分的？']
    else:
        cand = [f'{subject} 当前项目状态如何？',
                f'{subject} 有哪些未解决 Blocker？',
                f'{subject} 的性能数据如何？',
                f'{subject} 的排期节点有哪些？']

    def _norm(s):
        return re.sub(r'[\s，。？?！!、：:；;（）()【】\[\]]+', '', s or '')

    out = []
    nq = _norm(q)
    for s in cand:
        if not s:
            continue
        ns = _norm(s)
        # 与原问题高度重合的追问没有价值，跳过
        if ns == nq or (len(ns) >= 6 and (ns in nq or nq in ns)):
            continue
        if s not in out:
            out.append(s)
        if len(out) >= limit:
            break
    return out


def _filter_contexts_by_project(contexts, question):
    """若问题点名了某个项目，剔除明显属于其他项目的上下文。

    - 上下文标题识别到与所问项目相同的项目 -> 保留
    - 上下文标题未识别到任何项目（通用文档/SOP） -> 保留
    - 上下文标题识别到不同项目 -> 剔除（防止 Santos 回答混入 Harmony 工单）
    - 一条都不剩时返回空列表：宁可回答「知识库中没有相关资料」，也不能拿别的项目的旧文档硬凑
      （v13.3.22：之前这里会兜底把原上下文全塞回去，导致问 Santos 时拿 Andes/Juste 文档编答案）
    """
    asked = _match_project(question)
    if not asked:
        return contexts
    return [c for c in contexts
            if _match_project((c.get('metadata') or {}).get('title', '')) in (None, asked)]


def _pick_by_docs(items, need, per_doc=2):
    """按「文档条数」保量截断：保证 need 个不同文档进入最终上下文。

    只按 chunk 数截断（旧逻辑 [ : top_k]）会把多 chunk 的长文档切碎，
    合并之后最终上下文可能只剩一两条，LLM 拿到的依据太少，就容易答
    「知识库中没有足够依据」。这里改成按文档保量，同一文档最多留 per_doc 个 chunk。
    """
    if need <= 0:
        return []
    seen, out = {}, []
    for c in items:
        m = c.get('metadata') or {}
        k = m.get('doc_id') or m.get('title') or c.get('_did') or (c.get('content') or '')[:40]
        if seen.get(k, 0) >= per_doc:
            continue
        seen[k] = seen.get(k, 0) + 1
        out.append(c)
        if len(seen) >= need:
            break
    return out


# (标题特征, 该文档适用的提问意图, 不属于该意图时的权重系数)
# 这些文档覆盖面广、领域词密集，向量相似度天然偏高，会把真正的 HLD / 规格文档挤到榜外。
_DOC_TYPE_PRIOR = [
    ('cross_module_conflicts', ('冲突', '矛盾', '依赖', 'conflict', 'overlap', '重复'), 0.55),
    ('workbook', ('报表', '统计', 'workbook', '数据表', 'dashboard', 'kpi', '指标', '汇总', '进展'), 0.62),
    ('数据报表', ('报表', '统计', '数据', '指标', 'kpi', 'dashboard', '进展'), 0.62),
    ('baseline_feature_checklist', ('checklist', '清单', '功能列表', '基线', 'feature list', 'feature 数量'), 0.70),
    ('competitive_product', ('竞品', '对比', 'competitive', '竞对'), 0.75),
]

# 项目名/通用词不参与"标题命中"加权，否则所有 ARL 文档一起加分，等于没加
_TITLE_BONUS_STOPWORDS = {
    'arceau', 'lite', 'arl', 'santos', 'atlas', 'andes', 'pasha', 'harmony',
    'moto', 'qira', 'project', 'hld', 'doc', 'the', 'and', 'for', 'how', 'what',
}


def _title_token_bonus(question, candidates):
    """问题里的专业英文词/编号（SOS、OTA、NFC、BLE、W47…）出现在文档标题时加权。

    「arceau lite 的 SOS 功能流程」这类提问，真正的 SAFE-001 规格书往往和几十篇
    文档一起被通用报告压住；标题里带 SOS 的文档才是用户要的那一篇。
    """
    tokens = {t for t in re.findall(r'[A-Za-z][A-Za-z0-9\-]{2,}', question or '')
              if t.lower() not in _TITLE_BONUS_STOPWORDS}
    if not tokens:
        return
    for c in candidates:
        title = ((c.get('metadata') or {}).get('title') or '').lower()
        if not title:
            continue
        n = sum(1 for t in tokens if t.lower() in title)
        if n:
            # 上限压在 2.0 以下：2.0 是 boosted 池的门槛，加权分如果越线会被当成
            # "语义触发"文档，反过来挤掉普通候选的有效名额。
            c['score'] = min(1.98, c.get('score', 0) * (1.0 + min(0.6, 0.4 * n)))
            c['_title_bonus'] = n


_DOC_PREFIX_RE = re.compile(r'^\s*【文档：[^】]*】\s*【分类：[^】]*】\s*')
_EXCEL_PREFIX_RE = re.compile(r'【Excel 表格数据】[^\n]*?===')
# 语义触发（排期甘特图 / 指标数据文档）的最低正文长度：低于这个长度的 chunk
# 只剩表头（例如空排期表只有一个 Sheet1 说明），它回答不了任何问题，
# 但会拿到 2.0 分挤占名额，必须挡在 boost 之外。
BOOST_MIN_TEXT = 120


def _boost_text(text):
    """去掉 chunk 的文档头/工作表头，返回"真正有内容的正文"。"""
    t = _DOC_PREFIX_RE.sub('', text or '')
    t = _EXCEL_PREFIX_RE.sub('', t)
    return t.strip()


def _cap_boosted(boosted, normal, question, top_k):
    """给语义触发/时效加成的"满分候选"设名额上限。

    触发逻辑按关键词扫全库，命中多少就塞多少（排期类 95 条 chunk / 22 份文档，
    指标类 1963 条 / 14 份文档）。若让它们全占 boosted，`top_k - len(boosted)`
    会算出 0 个普通名额，精排被彻底旁路——返回的就成了"库里前几份含甘特图
    字样的文档"，与问题无关。

    这里最多保留 `min(3, top_k-1)` 份文档，落选的降级回 normal 参与精排。
    保留哪几份不按"库顺序/正文长度"，而按：项目是否匹配 → 标题专业词 →
    问题 token 在正文的命中数 → 正文长度。
    """
    if not boosted:
        return boosted, normal
    groups = {}
    for c in boosted:
        m = c.get('metadata') or {}
        key = m.get('doc_id') or m.get('title') or c.get('_did')
        groups.setdefault(key, []).append(c)
    quota = max(1, min(3, top_k - 1))
    if len(groups) <= quota:
        return boosted, normal

    qproj = _match_project(question)
    qtokens = {t.lower() for t in re.findall(r'[A-Za-z][A-Za-z0-9\-]{1,}', question or '')}
    qtokens -= _TITLE_BONUS_STOPWORDS

    def _tok_hits(text):
        low = (text or '').lower()
        return sum(1 for t in qtokens if t in low)

    def _key(kv):
        items = kv[1]
        best = max(items, key=lambda x: x.get('score', 0))
        title = (best.get('metadata') or {}).get('title') or ''
        # 排期推演文档：问题问"模拟/留多少周"时，它比任何甘特图都权威
        sim = 1 if any('sim' in (x.get('source') or '') for x in items) else 0
        proj = 1 if (qproj and _match_project(title) == qproj) else 0
        bonus = max((x.get('_title_bonus', 0) for x in items), default=0)
        hits = max(_tok_hits(x.get('content')) for x in items)
        length = max(len(x.get('content') or '') for x in items)
        return (sim, proj, bonus, hits, length)

    ranked = sorted(groups.items(), key=_key, reverse=True)
    keep, drop = ranked[:quota], ranked[quota:]
    for _, items in drop:
        for c in items:
            # 落选者必须掉到正常候选之下（原值 1.98 高于绝大多数 RRF 分，
            # 等于"假降级"：被降级的 6 份文档仍霸占 normal 前 12 条，
            # 真正的语义相关文档连精排候选池都进不去）。
            c['score'] = 1.9
            c['source'] = c.get('source', '') + '+demoted'
            normal.append(c)
    return [c for _, items in keep for c in items], normal


def _apply_doc_type_prior(question, candidates):
    """对通用型文档做意图匹配降权（只调排序，不删候选）。"""
    q = (question or '').lower()
    for c in candidates:
        title = ((c.get('metadata') or {}).get('title') or '').lower()
        for sig, intents, factor in _DOC_TYPE_PRIOR:
            if sig in title and not any(k in q for k in intents):
                c['score'] = c.get('score', 0) * factor
                c['_type_penalized'] = sig
                break


class _OnnxBgEmbedder:
    """bge-large-zh-v1.5（ONNX int8，onnxruntime CPU）——CLS pooling + L2 归一化，与 torch 版口径一致。

    内存口径（实测）：会话加载后 RSS ≈ 410MB，任意长度输入后仍 ≈ 420MB。
    关键：SessionOptions.enable_cpu_mem_arena=False —— 开着内存池时一批 4×400token 会把 RSS 顶到 690MB、
    8 条长文档到 940MB，32 条更是 2.5GB 且一直不归还；关掉后每批执行完即归还，速度不变。
    """

    def __init__(self, model_dir, threads=None, batch_size=None, max_length=None):
        import threading as _th
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer
        model_file = None
        for name in ('model_int8.onnx', 'model_quantized.onnx', 'model.onnx'):
            p = os.path.join(model_dir, name)
            if os.path.isfile(p):
                model_file = p
                break
        tok_file = os.path.join(model_dir, 'tokenizer.json')
        if not model_file or not os.path.isfile(tok_file):
            raise FileNotFoundError('ONNX embedding 模型缺失: %s' % model_dir)
        tok = Tokenizer.from_file(tok_file)
        tok.enable_truncation(max_length=max_length or _ONNX_EMBED_MAX_LEN)
        tok.enable_padding(pad_id=0, pad_token='[PAD]')
        so = ort.SessionOptions()
        so.intra_op_num_threads = threads or _EMBED_THREADS
        so.inter_op_num_threads = 1
        so.enable_cpu_mem_arena = False   # 不缓存中间张量内存，跑完即还（见类注释）
        so.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        sess = ort.InferenceSession(model_file, so, providers=['CPUExecutionProvider'])
        self._np = np
        self._tokenizer = tok
        self._session = sess
        self._lock = _th.Lock()
        self._batch = batch_size or _ONNX_EMBED_BATCH
        self._in_names = {i.name for i in sess.get_inputs()}
        self._model_file = model_file
        self._threads = so.intra_op_num_threads

    def __call__(self, texts):
        np = self._np
        items = [texts] if isinstance(texts, str) else list(texts or [])
        if not items:
            return []
        items = ['' if t is None else str(t) for t in items]
        outs = []
        with self._lock:     # 同一时刻只跑一路：并发 run 会把峰值内存翻倍
            for i in range(0, len(items), self._batch):
                encs = self._tokenizer.encode_batch(items[i:i + self._batch])
                ids = np.array([e.ids for e in encs], dtype=np.int64)
                mask = np.array([e.attention_mask for e in encs], dtype=np.int64)
                feed = {'input_ids': ids, 'attention_mask': mask,
                        'token_type_ids': np.zeros_like(ids)}
                feed = {k: v for k, v in feed.items() if k in self._in_names}
                hidden = self._session.run(None, feed)[0]
                cls = hidden[:, 0, :].astype(np.float32)
                norms = np.linalg.norm(cls, axis=1, keepdims=True)
                norms[norms == 0] = 1.0
                outs.append(cls / norms)
        return np.vstack(outs).tolist()


def _build_onnx_embedder():
    """构建 ONNX Embedding；模型缺失 / 依赖异常返回 None（调用方回退 torch 路径）。"""
    if _ONNX_EMBED_ENGINE == 'torch':
        return None
    try:
        emb = _OnnxBgEmbedder(_ONNX_EMBED_DIR, threads=_EMBED_THREADS)
        logger.info('加载Embedding模型: bge-large-zh-v1.5 ONNX int8 (%s, threads=%s, batch=%s)',
                    os.path.basename(emb._model_file), emb._threads, emb._batch)
        return emb
    except Exception as e:
        logger.warning('ONNX Embedding 不可用，回退 sentence-transformers(torch): %s', e)
        return None


def get_embedding_func():
    global _embedding_model
    if _embedding_model is not None:
        touch_model_use()
        return _embedding_model
    _onnx = _build_onnx_embedder()
    if _onnx is not None:
        _embedding_model = _onnx
        touch_model_use()
        return _embedding_model
    try:
        from sentence_transformers import SentenceTransformer
        # 推理线程数：实测最优值（见文件顶部 _EMBED_THREADS）
        try:
            import torch
            torch.set_num_threads(_EMBED_THREADS)
        except Exception as e:
            logger.debug('设置推理线程数失败: %s', e)
        # 只从本地缓存加载：SentenceTransformer 默认每次加载都会去 hf-mirror 校验/拉取
        # 配置元数据，遇到 429 限流会退避等待 70s+（实测冷加载 42~134s）；
        # 模型文件本机已缓存，local_files_only 实测 1.4s。缓存缺失时才联网下载。
        try:
            model = SentenceTransformer('BAAI/bge-large-zh-v1.5', local_files_only=True)
        except Exception as e:
            logger.warning('本地缓存加载 bge-large-zh 失败，改为联网加载: %s', e)
            model = SentenceTransformer('BAAI/bge-large-zh-v1.5')
        logger.info("加载Embedding模型: bge-large-zh-v1.5 (threads=%s)", _EMBED_THREADS)
        _embedding_model = lambda texts: model.encode(texts, normalize_embeddings=True).tolist()
        touch_model_use()
        return _embedding_model
    except Exception as e:
        logger.warning(f"bge-large-zh加载失败: {e}")
        def simple_embed(texts):
            vectors = []
            for text in texts:
                v = [0.0] * 1024
                for i, ch in enumerate(text):
                    h = int(hashlib.md5(ch.encode()).hexdigest(), 16)
                    v[h % 1024] += 1.0
                norm = sum(x*x for x in v) ** 0.5 or 1.0
                vectors.append([x/norm for x in v])
            return vectors
        _embedding_model = simple_embed
        return _embedding_model


_RERANK_DISABLED = False      # 加载失败一次后不再重试，避免每次查询都白等一遍
# 生产默认不加载 reranker：实测负收益，且常驻多占 ~1.06GB（见 get_rerank_model 注释）。
KB_RERANK_ENABLED = os.environ.get("KB_RERANK_ENABLED", "0").lower() in ("1", "true", "yes", "on")
_INLINE_BINARY = re.compile(r'data:image/[a-zA-Z0-9.+-]+;base64,[A-Za-z0-9+/=]{200,}')


def strip_inline_binary(text):
    """剔除 Markdown 里内联的 base64 图片数据。

    702KB 的 HLD 里往往有 300KB+ 的 base64 图片，直接切块会产生上百个纯乱码 chunk，
    既占向量库空间，又会把真正相关的章节挤到后面。
    """
    if not text:
        return text
    cleaned = _INLINE_BINARY.sub('[图片]', text)
    # 兜底：任何超过 2000 字符且几乎没有空白的行，基本都是二进制/base64
    lines = []
    for line in cleaned.split('\n'):
        if len(line) > 2000 and line.count(' ') < len(line) * 0.02:
            lines.append('[图片]')
        else:
            lines.append(line)
    return '\n'.join(lines)


def get_rerank_model():
    global _rerank_model, _RERANK_DISABLED
    if _rerank_model is not None:
        touch_model_use()
        return _rerank_model
    if _RERANK_DISABLED:
        return None
    if not KB_RERANK_ENABLED:
        # 默认关闭：实测 rerank 是负收益（NFC 主题 recall 0.70→0.80，但 MRR 0.570→0.362、
        # top1 0.300→0.100，单条 165ms→4084ms），而且 bge-reranker-base 常驻要吃 1.06GB。
        # 需要 A/B 时设 KB_RERANK_ENABLED=1 再打开。
        return None
    try:
        from sentence_transformers import CrossEncoder
        import glob
        local = glob.glob(os.path.expanduser(
            '~/.cache/huggingface/hub/models--BAAI--bge-reranker-base/snapshots/*'))
        model_path = local[0] if local else 'BAAI/bge-reranker-base'
        model = CrossEncoder(model_path, device='cpu')
        logger.info(f"加载Rerank模型: bge-reranker-base")
        _rerank_model = model
        touch_model_use()
        return _rerank_model
    except Exception as e:
        _RERANK_DISABLED = True
        logger.warning(f"Rerank模型加载失败（本次启动将不再重试）: {e}")
        return None


_KB_LAST_USE = time.time()
# 空闲多久后释放模型（秒）。v13.3.37 起默认 30 分钟：ONNX embedding 常驻约 420MB，
# 重载只要 ~1.5s（比 torch 的十几秒快得多），闲时还内存几乎无感。
KB_IDLE_UNLOAD_SECONDS = int(os.environ.get("KB_IDLE_UNLOAD_SECONDS", 900))


def trim_working_set():
    """Windows：把已经 free 的堆内存尽快还给系统（EmptyWorkingSet），否则工作集可能居高不下。"""
    if os.name != 'nt':
        return
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.EmptyWorkingSet.argtypes = [wintypes.HANDLE]
        psapi.EmptyWorkingSet.restype = wintypes.BOOL
        psapi.EmptyWorkingSet(kernel32.GetCurrentProcess())
        # v13.4.2：同时让 MSVC 堆把空闲块还给系统，压低「提交大小」（否则工作集降了，commit 仍虚高 1GB+）
        try:
            import msvcrt
            msvcrt.heapmin()
        except Exception as he:
            logger.debug('heapmin 跳过（可忽略）: %s', he)
    except Exception as e:
        logger.debug('EmptyWorkingSet 失败（可忽略）: %s', e)


def touch_model_use():
    """记录一次模型使用，供空闲释放判断。"""
    global _KB_LAST_USE
    _KB_LAST_USE = time.time()


def release_idle_models(now=None, idle_seconds=None):
    """空闲超过阈值就释放 embedding / reranker，把内存还给系统。

    get_embedding_func() / get_rerank_model() 本身就是「None 即加载」，
    释放后下一次问答会自动重载，代价是首次查询多等十几秒。
    bge-large-zh(1.24GB) + bge-reranker-base(1.06GB) 合起来常驻约 2.3GB，
    对 32GB 机器不算小，闲时释放收益明显。
    """
    global _embedding_model, _rerank_model, _RERANK_DISABLED, _KB_LAST_USE
    idle = KB_IDLE_UNLOAD_SECONDS if idle_seconds is None else idle_seconds
    now = time.time() if now is None else now
    if now - _KB_LAST_USE < idle:
        return []
    if _embedding_model is None and _rerank_model is None:
        return []
    released = []
    if _embedding_model is not None:
        _embedding_model = None
        released.append("embedding")
    if _rerank_model is not None:
        _rerank_model = None
        released.append("reranker")
    # 释放后重新计时，避免下一分钟重复进入释放分支
    _KB_LAST_USE = now
    _RERANK_DISABLED = False   # 允许下次问答重新尝试加载
    gc.collect()
    trim_working_set()
    logger.info("知识库模型空闲释放: %s（下次问答自动重载）", ", ".join(released))
    return released


def classify_document(title: str, content: str) -> str:
    text = (title + " " + content[:500]).lower()
    if any(kw in text for kw in ['cr分析', 'cr问题', 'bug', '问题总数', '解决率', 'cr trend']):
        return 'CR数据'
    if any(kw in text for kw in ['sop', '操作步骤', '升级流程', '日志拉取']):
        return 'SOP操作指南'
    if any(kw in text for kw in ['schedule', '计划', '排期', 'gantt', 'cp1', 'cp2', 'dvt', 'evt', 'evb', 'ok2p']):
        return '项目计划'
    if any(kw in text for kw in ['hld', '设计文档', '架构', '接口定义']):
        return '技术文档'
    if any(kw in text for kw in ['截图', 'bug截图', 'error']):
        return '图片资料'
    if any(kw in text for kw in ['测试报告', '测试用例']):
        return '测试文档'
    return '其他'


def _friendly_llm_error(e):
    """把底层模型报错翻译成用户能看懂的提示。"""
    msg = str(e)
    if '401' in msg or 'Unauthorized' in msg:
        return ('模型 API Key 无效或已过期（401）。数据类问题可以直接问我，'
                '例如「所有项目状态」「Santos 未解决 CR」；'
                '文档问答请先到「AI 助手」页更新 API Key。')
    if '429' in msg or 'quota' in msg.lower():
        if '余额不足' in msg or 'insufficient' in msg.lower():
            return ('模型账户余额不足（429）：该模型需付费资源包，请充值，'
                    '或在「设置 → AI 配置」切到免费模型（如 GLM-4.7 Flash）。')
        if '1302' in msg or '速率限制' in msg or 'rate limit' in msg.lower():
            return ('触发了模型的频率限制（429 速率限制）。免费档限制更严，'
                    '一次问答会连发几次请求，已自动退避重试仍被拦住；请等 30–60 秒再问，'
                    '或把默认模型换成付费档。')
        if '1305' in msg or '访问量过大' in msg:
            return '所选模型当前访问量过大（429 过载），已自动重试仍未恢复，请稍后再试或临时切换其它模型。'
        return ('模型调用超限（429）。免费模型按分钟计请求数，一次问答会连发多次调用，'
                '已自动退避重试仍未通过；请等 30–60 秒再问，或在「设置 → AI 配置」换成付费模型。')
    return f"AI 回答失败: {msg}"


def _is_llm_error_text(text) -> bool:
    """判断一段「AI 输出」其实是失败提示。

    get_llm_response 不抛异常、只返回中文错误串，改写/HyDE/拆子问题这些
    辅助环节若不拦，会把「模型调用超限（429）」当成检索词甚至缓存下来。
    """
    t = (text or '').strip()
    if not t:
        return False
    markers = ('模型调用超限', '模型账户请求频率', '模型账户余额不足', '模型 API Key',
               'AI 回答失败', 'AI 服务未配置', 'AI 服务错误', '所选模型当前访问量',
               '触发了模型的频率限制')
    return any(t.startswith(m) or m in t[:40] for m in markers)


def get_llm_response(prompt: str, system: str = None, temperature: float = 0.3,
                     max_tokens: int = 2000) -> str:
    from services.ai.factory import get_ai_service
    from services.ai.base import ChatMessage
    ai = get_ai_service()
    if not ai:
        return "AI 服务未配置。"
    try:
        sys_msg = system or "你是一个专业的研发知识库助手。"
        messages = [
            ChatMessage(role="system", content=sys_msg),
            ChatMessage(role="user", content=prompt)
        ]
        resp = ai.chat(messages, temperature=temperature, max_tokens=max_tokens)
        return resp.content
    except Exception as e:
        logger.error(f"AI 调用失败: {e}")
        return _friendly_llm_error(e)


def get_llm_stream(prompt, system=None, temperature=0.3, max_tokens=2000):
    # 流式LLM生成，逐token yield字符串
    from services.ai.factory import get_ai_service
    from services.ai.base import ChatMessage
    ai = get_ai_service()
    if not ai:
        yield "AI 服务未配置。"
        return
    sys_msg = system or "你是一个专业的研发知识库助手。"
    messages = [
        ChatMessage(role="system", content=sys_msg),
        ChatMessage(role="user", content=prompt)
    ]
    try:
        for chunk in ai.chat_stream(messages, temperature=temperature, max_tokens=max_tokens):
            if chunk:
                yield chunk
    except Exception as e:
        logger.error(f"AI 流式调用失败: {e}")
        yield _friendly_llm_error(e)


def get_ai_config():
    try:
        import os
        os.environ.setdefault('DB_DIR', r'D:\app\data')
        from db.base import engine
        from sqlalchemy import text
        with engine.connect() as conn:
            row = conn.execute(text(
                "SELECT api_key, base_url, model FROM ai_configs WHERE is_active=1 LIMIT 1"
            )).fetchone()
            if row and row[0]:
                return {'api_key': row[0], 'base_url': row[1] or 'https://open.bigmodel.cn/api/paas/v4', 'model': row[2] or 'glm-4.7-flash'}
    except Exception as e:
        logger.error(f"获取AI配置失败: {e}")
    # 兜底：ai_configs 表为空时，复用全局 AI 服务配置（user_preferences 旧格式 / 环境变量）
    try:
        from services.ai.factory import get_ai_service
        svc = get_ai_service()
        if svc and getattr(svc, 'api_key', ''):
            return {
                'api_key': svc.api_key,
                'base_url': getattr(svc, 'base_url', '') or 'https://open.bigmodel.cn/api/paas/v4',
                'model': getattr(svc, 'model', 'glm-4.6v'),
            }
    except Exception as e:
        logger.error(f"获取AI配置(兜底)失败: {e}")
    return None


def analyze_image_with_ai(image_bytes: bytes, image_format: str = 'png') -> str:
    import base64, requests, time
    config = get_ai_config()
    if not config:
        return "AI 服务未配置。"
    from ai_utils import _record_usage
    started = time.time()
    b64 = base64.b64encode(image_bytes).decode('utf-8')
    url = config['base_url'].rstrip('/') + '/chat/completions'
    headers = {'Authorization': f'Bearer {config["api_key"]}', 'Content-Type': 'application/json'}
    prompt = ('请详细描述这张图片的内容，包括：1.图片类型 2.所有文字内容(OCR) '
              '3.如果是Bug截图描述错误 4.如果是图表描述数据 5.如果是流程图描述步骤。用结构化方式输出。')
    payload = {
        'messages': [{'role': 'user', 'content': [
            {'type': 'image_url', 'image_url': {'url': f'data:image/{image_format};base64,{b64}'}},
            {'type': 'text', 'text': prompt}
        ]}],
        'temperature': 0.3, 'max_tokens': 1024
    }
    try:
        import time
        from ai_utils import (resolve_vision_models, is_model_missing, is_quota_limited,
                              resolve_temperature_override)
        last_err = None
        # 视觉模型按服务商解析：显式配置 > 服务商默认 >（未知服务商时）文本模型兜底
        for model in resolve_vision_models(config):
            payload['model'] = model
            for attempt in range(5):
                try:
                    resp = requests.post(url, headers=headers, json=payload, timeout=60)
                    resp.raise_for_status()
                    data = resp.json()
                    # 识图是直连供应商的，不走 call_ai，用量要在这里补记，
                    # 否则「图片分析」这一类开销在台账里完全看不见。
                    _record_usage(config, True, (time.time() - started) * 1000,
                                  usage=data.get('usage'), feature='vision')
                    return data['choices'][0]['message']['content']
                except requests.exceptions.HTTPError as e:
                    last_err = e
                    status = e.response.status_code if e.response is not None else 0
                    body = e.response.text[:300] if e.response is not None else ''
                    if is_model_missing(status, body):
                        break  # 该模型不可用，换下一个候选
                    allowed_temp = resolve_temperature_override(status, body, payload.get('temperature'))
                    if allowed_temp is not None and attempt < 4:
                        payload['temperature'] = allowed_temp
                        continue
                    if (is_quota_limited(status, body) or status >= 500) and attempt < 4:
                        time.sleep(4 + 5 * attempt)
                        continue
                    raise
                except (KeyError, IndexError, requests.exceptions.RequestException) as e:
                    last_err = e
                    if attempt < 2:
                        time.sleep(3 * (attempt + 1))
                        continue
                    raise
        raise last_err if last_err else Exception('unknown')
    except Exception as e:
        try:
            _record_usage(config, False, (time.time() - started) * 1000,
                          error=str(e), feature='vision')
        except Exception as rec_err:
            logger.debug('识图用量记录失败: %s', rec_err)
        return f"图片识别失败: {e}"


# ========== 文档时效判定 ==========
_TIME_KEYS = ('generated_at', 'data_time', 'synced_at', 'updated_at', 'built_at')


def _context_epoch(metadata):
    """从元数据里取文档数据时间，返回 epoch 秒；取不到返回 0。"""
    for k in _TIME_KEYS:
        raw = str(metadata.get(k) or '').strip()
        if not raw:
            continue
        raw = raw.replace('T', ' ')[:19]
        for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
            try:
                return time.mktime(time.strptime(raw, fmt))
            except ValueError:
                continue
    return 0


# ========== BM25 实现 ==========
class SimpleBM25:
    """轻量BM25，不依赖外部库。

    v13.3.38 内存优化：词表映射成整数 id，倒排表用 numpy 紧凑数组（CSR）存——
    旧实现把 325 万个 token 字符串 + 170 万个 Counter 词频都当 Python 对象常驻（实测 ~285MB），
    现在同样 18580 个 chunk 常驻约 25MB；检索公式不变（结果与旧实现一致）。
    """
    k1 = 1.5
    b = 0.75

    def __init__(self, documents: List[str]):
        import numpy as np
        docs = [d if isinstance(d, str) else ('' if d is None else str(d)) for d in (documents or [])]
        self.n_docs = len(docs)
        vocab: Dict[str, int] = {}
        doc_len = np.zeros(self.n_docs, dtype='float32')
        postings: List[list] = []        # term_id -> [(doc_idx, tf), ...]
        for di, d in enumerate(docs):
            ids = []
            for t in self._tokenize(d):
                tid = vocab.get(t)
                if tid is None:
                    tid = len(vocab)
                    vocab[t] = tid
                    postings.append([])
                ids.append(tid)
            doc_len[di] = len(ids)
            if not ids:
                continue
            for tid, f in Counter(ids).items():
                postings[tid].append((di, f))
        self.vocab = vocab
        self.doc_len = doc_len
        self.avgdl = float(doc_len.mean()) if self.n_docs else 0.0
        # 倒排表压平成 CSR：post_off[i]:post_off[i+1] 是第 i 个词命中的 (doc, tf)
        counts = np.array([len(p) for p in postings], dtype='int64')
        self.post_off = np.zeros(len(postings) + 1, dtype='int64')
        if len(postings):
            np.cumsum(counts, out=self.post_off[1:])
        total = int(self.post_off[-1])
        self.post_docs = np.empty(total, dtype='uint32')
        self.post_tfs = np.empty(total, dtype='uint16')
        for tid, plist in enumerate(postings):
            if not plist:
                continue
            s, e = int(self.post_off[tid]), int(self.post_off[tid + 1])
            arr = np.asarray(plist, dtype='uint32')
            self.post_docs[s:e] = arr[:, 0]
            self.post_tfs[s:e] = np.clip(arr[:, 1], 1, 65535).astype('uint16')
        df = counts.astype('float32')
        N = max(self.n_docs, 1)
        self.idf = np.log(1 + (N - df + 0.5) / (df + 0.5)).astype('float32')

    def __getstate__(self):
        return {'n_docs': self.n_docs, 'vocab': self.vocab, 'doc_len': self.doc_len,
                'avgdl': self.avgdl, 'post_off': self.post_off,
                'post_docs': self.post_docs, 'post_tfs': self.post_tfs, 'idf': self.idf}

    def __setstate__(self, state):
        self.__dict__.update(state)

    def _tokenize(self, text: str) -> List[str]:
        # 中文按字+英文按词
        text = (text or '').lower()
        # 提取英文单词和数字
        en_words = re.findall(r'[a-z0-9]+', text)
        # 中文按2-gram
        cn_chars = re.findall(r'[\u4e00-\u9fff]', text)
        cn_bigrams = [cn_chars[i] + cn_chars[i+1] for i in range(len(cn_chars)-1)]
        return en_words + cn_bigrams

    def search(self, query: str, top_k: int = 20) -> List[tuple]:
        import numpy as np
        q_tokens = self._tokenize(query)
        if not q_tokens or not self.n_docs:
            return []
        scores = np.zeros(self.n_docs, dtype='float32')
        k1, b = self.k1, self.b
        avgdl = max(self.avgdl, 1e-6)
        denom_base = k1 * (1 - b)
        for t in q_tokens:
            tid = self.vocab.get(t)
            if tid is None:
                continue
            s, e = int(self.post_off[tid]), int(self.post_off[tid + 1])
            if e <= s:
                continue
            docs = self.post_docs[s:e]
            tf = self.post_tfs[s:e].astype('float32')
            dl = self.doc_len[docs]
            scores[docs] += float(self.idf[tid]) * (tf * (k1 + 1)) / (tf + denom_base + k1 * b * dl / avgdl)
        cand = np.nonzero(scores > 0)[0]
        if cand.size == 0:
            return []
        ranked = sorted(((float(scores[i]), int(i)) for i in cand), reverse=True)[:top_k]
        return ranked


# ========== 查询改写 ==========
_ENABLE_LLM_REWRITE = os.environ.get('PT_KB_REWRITE', '').strip().lower() in ('1', 'true', 'yes')

# 零成本术语扩展：中英缩写互相补全，替代一次 LLM 往返（实测 LLM 改写占检索耗时的 60%+）
_TERM_EXPANSIONS = {
    'nfc': ('NFC', '近场通信'),
    'ota': ('OTA', '升级'),
    'ebl': ('EBL', '电池寿命', '续航'),
    'cr': ('CR', '缺陷', '未解决'),
    'bug': ('Bug', '缺陷'),
    'bring up': ('bring up', '启动'),
    'gate': ('Gate', '节点'),
    'rrr': ('RRR', '就绪'),
    'hld': ('HLD', '设计'),
    'spm': ('SPM', '项目管理'),
}


def rewrite_query(question: str) -> str:
    """检索查询扩展：默认零成本规则扩展；设 PT_KB_REWRITE=1 才启用 LLM 改写。"""
    if not _ENABLE_LLM_REWRITE:
        low = question.lower()
        extra = []
        for key, words in _TERM_EXPANSIONS.items():
            if key in low:
                extra.extend(w for w in words if w not in question)
        return (question + ' ' + ' '.join(extra)).strip() if extra else question
    try:
        prompt = f"""请将以下用户问题改写为更适合知识库检索的查询。
要求：
1. 保留原始语义
2. 补充可能的同义词和专业术语（中文+英文）
3. 不要加废话，直接输出改写后的查询，用空格分隔关键词

用户问题：{question}

改写后的检索关键词："""
        result = get_llm_response(prompt, system="你是查询改写专家，只输出关键词，不要解释。", temperature=0.1)
        if result and len(result) > 5 and not _is_llm_error_text(result):
            return result.strip()
    except Exception as e:
        logger.warning(f"查询改写失败: {e}")
    return question


_CHROMA_INIT_LOCK = threading.RLock()

# v13.3.39：整库 chunk 快照（ids/documents/metadatas）的进程内缓存秒数。
# 增删文档会立刻把它置空，TTL 只用来兜底外部（非本进程）改动。
_CHUNKS_CACHE_TTL = 600


class KnowledgeBase:
    """智能知识库 v3.0"""
    def __init__(self, user_id: int = 1):
        self.user_id = user_id
        self.db_path = os.path.join(KB_DIR, f'user_{user_id}')
        os.makedirs(self.db_path, exist_ok=True)
        self._client = None
        self._collection = None
        self._bm25 = None
        self._docs_cache = None      # (ts, [docs])：10 秒短缓存，数据源页两个接口共用
        self._chunks_cache = None    # (ts, {'ids','documents','metadatas'})：整库 chunk 快照，见 _get_all_chunks
        self._chunks_lock = threading.Lock()

    @property
    def client(self):
        if self._client is None:
            with _CHROMA_INIT_LOCK:
                if self._client is None:
                    import chromadb
                    self._client = chromadb.PersistentClient(path=self.db_path)
        return self._client

    @property
    def collection(self):
        if self._collection is None:
            with _CHROMA_INIT_LOCK:
                if self._collection is None:
                    self._collection = self.client.get_or_create_collection(
                        name="knowledge_docs_v2",
                        metadata={"hnsw:space": "cosine"}
                    )
        return self._collection

    def _bm25_sig(self, data):
        ids = data.get('ids') or []
        return '%d:%s' % (len(ids), hashlib.md5('|'.join(ids).encode()).hexdigest()[:16])

    def _collection_ids_fast(self):
        """拿集合的全部 id（只用来算 BM25 缓存签名）。

        直接只读打开 chroma 的 sqlite：`select embedding_id from embeddings order by rowid` 的顺序
        与 `collection.get(include=[])` 实测完全一致（签名相同），只占 ~1MB 内存 / 0.01s；
        chroma 自己的 get 哪怕只要 ids 也要把整张表读进对象，实测多占 ~196MB。
        任何异常都回退到 chroma 的 get，结果不受影响。
        """
        db_file = os.path.join(self.db_path, 'chroma.sqlite3')
        if os.path.isfile(db_file):
            try:
                import sqlite3
                from urllib.parse import quote
                uri = 'file:%s?mode=ro' % quote(db_file.replace('\\', '/'))
                con = sqlite3.connect(uri, uri=True, timeout=5)
                try:
                    rows = con.execute('select embedding_id from embeddings order by rowid').fetchall()
                finally:
                    con.close()
                return [r[0] for r in rows]
            except Exception as e:
                logger.debug('直读 chroma sqlite 取 ids 失败，回退 collection.get: %s', e)
        return (self.collection.get(include=[]) or {}).get('ids') or []

    def _get_all_chunks(self):
        """整库 chunk 快照（ids / documents / metadatas），进程内缓存。

        v13.3.39：query() 每个问题都要遍历全库（BM25 命中映射 + 排期/指标/CR/名单
        语义触发扫描），旧写法每次都 collection.get(include=['documents','metadatas'])：
        实测冷 2.4s、热 0.8s，占一次检索耗时的 80% 以上，还每次都重新分配几万个对象。
        现在取一次缓存在内存里（常驻约 45MB），增删文档立刻失效，TTL 兜底。
        """
        now = time.time()
        cached = self._chunks_cache
        if cached and (now - cached[0]) < _CHUNKS_CACHE_TTL:
            return cached[1]
        with self._chunks_lock:
            cached = self._chunks_cache
            now = time.time()
            if cached and (now - cached[0]) < _CHUNKS_CACHE_TTL:
                return cached[1]
            data = self.collection.get(include=['documents', 'metadatas']) or {}
            snap = {
                'ids': data.get('ids') or [],
                'documents': data.get('documents') or [],
                'metadatas': data.get('metadatas') or [],
            }
            if snap['ids']:
                self._chunks_cache = (now, snap)
            return snap

    def _rebuild_bm25(self):
        """重建 BM25 索引；命中磁盘缓存时直接加载（冷启动可省 10 秒以上）。

        v13.3.38：先只算签名——旧写法每次都把 18580 条正文从 chroma 取回来
        （临时 ~270MB，且常驻工作集），缓存命中时完全没必要；只有真的要重建时才取正文。
        缓存文件换 v2（紧凑倒排表格式），旧的 bm25_cache.pkl 不再读取。
        """
        try:
            ids = self._collection_ids_fast()
            if not ids:
                self._bm25 = None
                return
            sig = self._bm25_sig({'ids': ids})
            cache_path = os.path.join(self.db_path, 'bm25_cache_v2.pkl')
            if os.path.exists(cache_path):
                try:
                    import pickle
                    with open(cache_path, 'rb') as f:
                        payload = pickle.load(f)
                    if payload.get('sig') == sig and payload.get('index') is not None:
                        self._bm25 = payload['index']
                        logger.info(f"BM25索引从缓存加载: {len(ids)} 个chunk")
                        return
                except Exception as e:
                    logger.debug('BM25缓存读取失败: %s', e)
            # 重建时统一走 chunk 快照（同一个 get 顺带把快照缓存填好，后面的语义触发
            # 扫描不用再整表取第二遍）；不取 embeddings：2 万 chunk 的向量转成
            # Python float 列表要几百 MB，BM25 根本用不上
            docs = self._get_all_chunks().get('documents') or []
            if not docs:
                self._bm25 = None
                return
            self._bm25 = SimpleBM25(docs)
            docs = None
            gc.collect()
            try:
                import pickle
                tmp = cache_path + '.tmp'
                with open(tmp, 'wb') as f:
                    pickle.dump({'sig': sig, 'index': self._bm25}, f, protocol=4)
                os.replace(tmp, cache_path)
            except Exception as e:
                logger.debug('BM25缓存写入失败: %s', e)
            logger.info(f"BM25索引重建: {len(ids)} 个chunk")
            # 旧格式缓存（39MB，Python 对象）已废弃，顺手清掉
            old_cache = os.path.join(self.db_path, 'bm25_cache.pkl')
            try:
                if os.path.exists(old_cache):
                    os.remove(old_cache)
            except OSError as e:
                logger.debug('旧 BM25 缓存清理失败: %s', e)
        except Exception as e:
            logger.error(f"BM25重建失败: {e}")

    def add_document(self, doc_id: str, title: str, content: str, metadata: Dict = None,
                     replace_same_title: bool = True) -> bool:
        try:
            # 解析失败占位文本不入库：否则知识库里会出现"有文档但内容是报错"的垃圾条目，
            # 检索命中后既回答不了问题，还会挤掉真正有用的内容
            _probe = (content or '').strip()
            if (not _probe) or len(_probe) < 20 \
                    or _probe.startswith(('Excel 解析失败', 'PDF 解析失败', 'Word 解析失败', '解析失败')) \
                    or '云文件提供程序未运行' in _probe[:200] \
                    or 'Invalid argument' in _probe[:120]:
                logger.warning(f"跳过无效内容入库: {title} ({_probe[:60]})")
                return False

            # 同名替换：如果已有同名文档，先删旧版本
            if replace_same_title:
                existing = self.list_documents()
                for doc in existing:
                    if doc.get('title') == title and doc.get('doc_id') != doc_id:
                        old_id = doc.get('doc_id')
                        if old_id:
                            try:
                                self.delete_document(old_id)
                                logger.info(f"替换旧版本: {old_id} -> {doc_id}")
                            except Exception as e:
                                logger.warning(f"删除旧版本失败: {e}")
            
            content = strip_inline_binary(content)
            chunks = self._split_text(content, chunk_size=800, overlap=150)
            if not chunks:
                return False
            doc_category = classify_document(title, content)
            chunks = [f"【文档：{title}】【分类：{doc_category}】\n{c}" for c in chunks]
            n = len(chunks)
            metadatas = [{
                "doc_id": doc_id, "title": title, "category": doc_category,
                "chunk_index": i, **(metadata or {})
            } for i in range(n)]
            ids = [f"{doc_id}_chunk_{i}" for i in range(n)]

            # 分批 embedding + upsert，避免大文档一次性 CPU 编码/写入造成卡死或内存峰值
            BATCH = 32
            embed_fn = get_embedding_func()
            for _s in range(0, n, BATCH):
                _e = min(_s + BATCH, n)
                _emb = embed_fn(chunks[_s:_e])
                self.collection.upsert(ids=ids[_s:_e], documents=chunks[_s:_e],
                                       embeddings=_emb, metadatas=metadatas[_s:_e])
            logger.info(f"文档已添加: {title} ({doc_category}), {n} chunks")
            # BM25懒重建：不阻塞响应，下次查询时自动建
            self._bm25 = None
            self._docs_cache = None
            self._chunks_cache = None
            return True
        except Exception as e:
            logger.exception(f"添加文档失败: {e}")
            return False

    def query(self, question: str, top_k: int = 8, category: str = None,
              doc_filter: List[str] = None) -> List[Dict]:
        """混合检索：向量 + BM25 + 语义触发"""
        _qt0 = time.time()
        try:
            # 只取 ids + 正文 + 元数据（进程内快照缓存，增删文档时失效）：
            # 旧写法每个问题都重新 collection.get 整表（冷 2.4s / 热 0.8s）。
            # embeddings 用不上：Chroma 返回的是 Python float 列表，2 万 chunk × 1024 维
            # 要几百 MB，每次问答都分配一遍会把内存水位推高。
            all_data = self._get_all_chunks()
            _t_get = time.time() - _qt0
            if not all_data or not all_data['documents']:
                return []

            # 1. 向量检索
            # Query扩展：空格/下划线变体一起搜
            variants = [question]
            # "AI 003" -> "AI_003"
            if ' ' in question and any(ch.isdigit() for ch in question):
                variants.append(question.replace(' ', '_'))
                variants.append(question.replace(' ', ''))
            
            if len(_embedding_cache) > _EMBEDDING_CACHE_MAX:
                _embedding_cache.clear()
            if question in _embedding_cache:
                q_embedding = _embedding_cache[question]
            else:
                q_embedding = get_embedding_func()([question])
                _embedding_cache[question] = q_embedding
            
            candidates = []
            seen_ids = set()
            by_chunk = {}

            for v in variants[:3]:
                if v in _embedding_cache:
                    ve = _embedding_cache[v]
                else:
                    ve = get_embedding_func()([v])
                    _embedding_cache[v] = ve
                # @ 引用指定文档时，向量检索直接按 doc_id 收窄，减少后续过滤量
                _where = {"category": category} if category else None
                if doc_filter:
                    _df = {"doc_id": {"$in": list(doc_filter)}}
                    _where = {"$and": [_where, _df]} if _where else _df
                vr = self.collection.query(query_embeddings=ve, n_results=15, where=_where)
                if not (vr and vr['documents'] and vr['documents'][0]):
                    continue
                _dists = vr['distances'][0] if vr['distances'] else [0] * len(vr['documents'][0])
                for rank, (doc, meta, did, dist) in enumerate(
                        zip(vr['documents'][0], vr['metadatas'][0], vr['ids'][0], _dists)):
                    if did in by_chunk:
                        # 同一 chunk 被多个变体命中，取最好的名次
                        by_chunk[did]['_vrank'] = min(by_chunk[did].get('_vrank', 999), rank + 1)
                        continue
                    c = {
                        "content": doc,
                        "metadata": meta or {},
                        "score": 1 - dist,
                        "source": "vector",
                        "_did": did,
                        "_vrank": rank + 1,
                    }
                    by_chunk[did] = c
                    seen_ids.add(did)
                    candidates.append(c)

            # 2. BM25关键词检索
            if self._bm25 is None:
                _t_b0 = time.time()
                self._rebuild_bm25()
                _t_bm25 = time.time() - _t_b0
            else:
                _t_bm25 = 0.0
            if self._bm25:
                bm25_hits = self._bm25.search(question, top_k=20)
                for rank, (score, idx) in enumerate(bm25_hits):
                    did = all_data['ids'][idx]
                    if did in by_chunk:
                        by_chunk[did]['_brank'] = rank + 1
                        continue
                    c = {
                        "content": all_data['documents'][idx],
                        "metadata": all_data['metadatas'][idx] or {},
                        "score": score / 10,  # 归一化
                        "source": "bm25",
                        "_did": did,
                        "_brank": rank + 1,
                    }
                    by_chunk[did] = c
                    seen_ids.add(did)
                    candidates.append(c)

            # 2.5 融合排序：RRF（倒数排名融合）
            # 向量相似度是 0~1 的余弦值，BM25 在中文 2-gram 上轻松到 20+，
            # 两者直接相加会让"通用词多"的会议记录压过真正相关的专业文档
            # （例如问 NFC 设计，命中却被项目状态/会议纪要挤到榜外）。
            # RRF 只看名次不看绝对分，量纲问题一次性解决。
            K_RRF = 60.0
            for c in candidates:
                if c.get('source') in ('vector', 'bm25'):
                    c['score'] = K_RRF * (
                        1.0 / (K_RRF + c.get('_vrank', 10 ** 6))
                        + 1.0 / (K_RRF + c.get('_brank', 10 ** 6)))

            # 2.6 文档类型先验：跨模块冲突报告 / Workbook / 基线清单 / 竞品表
            # 在非对应意图的提问里降权，避免它们靠"通用词密度高"霸榜
            _apply_doc_type_prior(question, candidates)
            # 2.7 标题专业词命中加权：问 SOS/OTA/NFC 时，真正那本规格书顶上来
            _title_token_bonus(question, candidates)

            # 3. 语义触发：排期类查询强制拉甘特图chunk
            q_lower = question.lower()
            schedule_triggers = ['schedule', '排期', '计划', '甘特', '时间节点', '进度', 'cwv', '什么时候', '几号', '节点', 'plan']
            if any(kw in q_lower for kw in schedule_triggers):
                # "排期模拟 / what-if"类问题：答案不在常规甘特图里，而在 Schedule Simulation
                # 这种推演文档里；它正文没有"甘特图"字样，原触发条件完全看不到它。
                _sim_intent = any(kw in q_lower for kw in ('模拟', '仿真', 'simulation', 'what-if', 'whatif'))
                # 同一份文档只送 1 条甘特图 chunk：原来全库 95 条命中 chunk 全量入池，
                # 22 份文档把 boosted 名额吃干，normal 通道一条不剩（排期类提问因此
                # 只能按文档库顺序返回前 5 个"含甘特图字样"的文档，与问题无关）。
                _sched_docs = set()
                for idx, doc in enumerate(all_data['documents']):
                    meta = all_data['metadatas'][idx] or {}
                    _title = (meta.get('title') or '').lower()
                    _hit = ('甘特图' in doc or '- Plan】' in doc or '- CWV】' in doc
                            or 'Bring up finish' in doc)
                    if not _hit and _sim_intent:
                        _hit = 'schedule' in _title and ('simulation' in _title or '模拟' in _title)
                    if not _hit:
                        continue
                    if len(_boost_text(doc)) < BOOST_MIN_TEXT:
                        continue
                    did = all_data['ids'][idx]
                    _key = meta.get('doc_id') or meta.get('title') or did
                    if _key in _sched_docs:
                        continue
                    _sched_docs.add(_key)
                    if did not in seen_ids:
                        seen_ids.add(did)
                    _is_sim = _sim_intent and ('schedule' in _title and ('simulation' in _title or '模拟' in _title))
                    if _is_sim:
                        # 推演类文档优先：问题问"留了多少周"，答案只在这份文档里，
                        # 让它排在其它甘特图/周报前面（后续名额治理也按此优先）。
                        candidates.append({
                            "content": doc,
                            "metadata": meta,
                            "score": 2.1,
                            "source": "sim_boost",
                            "_did": did
                        })
                        continue
                    candidates.append({
                        "content": doc,
                        "metadata": meta,
                        "score": 2.0,
                        "source": "boosted",
                        "_did": did
                    })

            # 3.5 语义触发：CR/bug类查询强制拉cr_analysis_latest的概览chunk
            # 注意：'性能/功耗/续航/数据' 属于指标类问题，不能被当成 CR 问题处理，
            # 否则「Santos 的性能数据如何」会被 CR 概览（Bug 数）抢答。
            metric_triggers = ['性能', '功耗', '续航', '待机', '发热', '温度', 'thermal', 'power',
                               'battery', 'ebl', '电流', '耗电', '内存', 'cpu', 'fps', '卡顿',
                               '流畅度', 'benchmark', '跑分']
            is_metric_q = any(kw in q_lower for kw in metric_triggers)
            cr_triggers = ['cr', 'bug', '问题状态', '未解决', '严重', '阻塞', 'blocker', 'critical',
                          '解决率', '新增问题', '趋势', 'mttr', 'mttf', '缺陷', '工单', '闭环率']
            if is_metric_q:
                # 指标类问题：优先把真正的数据文档（报表/Workbook/功耗/Thermal）送进候选
                # 点名了项目时，明确属于其它项目的指标文档不参与（避免 AIW 的功耗文档回答 Santos）
                asked_key = _match_project(question)
                # 同样按文档收敛：全库 1963 条"数据类"chunk 全量入池时，14 份文档
                # 会把 boosted 名额占满，normal 通道归零，功耗/续航类提问就只能按
                # 库顺序返回 Thermal_summary、数据报表，真正的 PWR HLD 永远进不来。
                _metric_docs = {}
                for idx, doc in enumerate(all_data['documents']):
                    meta = all_data['metadatas'][idx] or {}
                    title = (meta.get('title') or '').lower()
                    # 标题白名单要覆盖"电源/功率"类设计文档：ARL-FR-PWR-001_Power_Management_HLD
                    # 这种英文命名的规格书原来看不到，而"功耗策略/待机电流"的合同值恰恰写在里面。
                    if not any(k in title for k in ('数据报表', 'workbook', 'thermal', '功耗', '性能',
                                                    'ebl', '续航', 'pwr', 'power', 'battery', '电池',
                                                    '电源', '电源管理', '功耗管理')):
                        continue
                    if not any(k in doc for k in ('功耗', '续航', '性能', 'Thermal', 'EBL', '电流',
                                                  'mAh', 'mA', '待机', '低电')):
                        continue
                    if len(_boost_text(doc)) < BOOST_MIN_TEXT:
                        continue
                    doc_key = _match_project(meta.get('title') or '')
                    if asked_key and doc_key and doc_key != asked_key:
                        continue
                    _mkey = meta.get('doc_id') or meta.get('title') or all_data['ids'][idx]
                    _metric_docs.setdefault(_mkey, []).append(idx)
                # 同一份文档只留 1 条 chunk，但不要取"第一个命中"（往往是范围表/目录），
                # 而取与该问题词重合度最高的那条（"NFC 待机电流"应命中状态电流表，而非封面）。
                _qtokens = {t.lower() for t in re.findall(r'[A-Za-z][A-Za-z0-9\-]{1,}', question or '')}
                _qtokens -= _TITLE_BONUS_STOPWORDS

                def _hit_score(i):
                    body = (all_data['documents'][i] or '').lower()
                    return (sum(1 for t in _qtokens if t in body), len(_boost_text(all_data['documents'][i])))

                for _mkey, idxs in _metric_docs.items():
                    idx = max(idxs, key=_hit_score)
                    doc = all_data['documents'][idx]
                    meta = all_data['metadatas'][idx] or {}
                    title = (meta.get('title') or '').lower()
                    # 设计/需求类文档（HLD、FR、SPEC）里的指标是"合同值"，
                    # 比测试报告与数据报表更能回答"策略是怎么定的"，给它接近 boosted 的保底分。
                    is_design = any(k in title for k in ('hld', 'fr-', 'spec', '设计', '规格', '需求'))
                    doc_key = _match_project(meta.get('title') or '')
                    did = all_data['ids'][idx]
                    existing = by_chunk.get(did)
                    if existing is not None:
                        # 已有向量/BM25 名次的 chunk：保留 RRF 分，只做小幅加成。
                        # 原实现把这类 chunk 的分数直接覆盖成 1.5/1.9，量纲上高于
                        # 大部分真实相关的 RRF 分（0.5~1.0），结果"只要文档标题带功耗、
                        # 正文出现 mA"的报表就能压住语义真正相关的 PWR HLD，
                        # 功耗/电流类提问的前几名全是数据报表与温升模板。
                        base = 1.20 if is_design else existing.get('score', 0) + 0.15
                        existing['score'] = min(1.98, max(existing.get('score', 0), base))
                        existing['_metric_hit'] = True
                        existing['source'] = existing.get('source', '') + '+metric'
                        continue
                    if did not in seen_ids:
                        seen_ids.add(did)
                    candidates.append({
                        "content": doc,
                        "metadata": meta,
                        # 设计文档给保底分；仅靠关键词被拉进来的数据文档给低基础分，
                        # 让它参与精排但不越级压过真正相关的文档。
                        "score": 1.20 if is_design else 0.5,
                        "source": "metric_boost",
                        "_did": did,
                    })
            elif any(kw in q_lower for kw in cr_triggers):
                for idx, doc in enumerate(all_data['documents']):
                    meta = all_data['metadatas'][idx] or {}
                    if meta.get('doc_id') == 'cr_analysis_latest' and ('总问题数' in doc or '未解决' in doc or '解决率' in doc):
                        did = all_data['ids'][idx]
                        candidates.append({
                            "content": doc,
                            "metadata": meta,
                            "score": 2.5,
                            "source": "cr_boosted",
                            "_did": did
                        })

            # 4. Rerank
            # 4.0 先按项目范围收敛，避免其它项目的当日快照把名额占满
            # @ 引用：只在用户点名的文档里找，BM25/语义触发拉进来的其它文档一律剔除
            if doc_filter:
                _dfs = set(doc_filter)
                candidates = [c for c in candidates
                              if (c.get('metadata') or {}).get('doc_id') in _dfs]
            candidates = _filter_contexts_by_project(candidates, question)
            # 4.1 时效优先：带 48h 内数据时间的文档（如当日项目快照）直接进入 boosted 池，
            # 保证不被历史文档（"Santos的状态"之类）在语义精排里压过去。
            now_epoch = time.time()
            metric_intent = any(kw in q_lower for kw in ('性能', '功耗', '续航', '待机', '发热', '温度',
                                                         'thermal', 'power', 'battery', 'ebl', '电流', '耗电'))
            cr_intent = any(kw in q_lower for kw in ('cr', 'bug', '问题', '未解决', '阻塞', 'blocker',
                                                     'critical', '缺陷', '工单', '解决率'))
            # 技术方案类提问（怎么设计/架构/原理/流程/协议）：当日项目状态快照毫无价值，
            # 必须让位给真正的设计文档，否则 224 个 chunk 的 HLD 会被 3 条状态快照挤到榜外
            tech_intent = any(kw in q_lower for kw in ('设计', '架构', '方案', '原理', '流程', '实现',
                                                       '机制', '接口', '协议', '拓扑', 'design',
                                                       'architecture', 'protocol', 'implementation',
                                                       # "去找那份文档"的意图：依赖关系、跨模块冲突、
                                                       # 评审结论写在规格书/冲突报告里，当日快照回答不了
                                                       '依赖关系', '跨模块', '冲突报告', '评审结论',
                                                       '评审记录', '规格书', '需求文档'))
            if (metric_intent and not cr_intent) or tech_intent:
                # 纯指标/纯技术问题：CR 状态与项目状态快照完全不参与
                def _is_snapshot(c):
                    m = c.get('metadata') or {}
                    return (m.get('doc_id') == 'cr_analysis_latest'
                            or m.get('category') == 'CR数据'
                            or '项目状态' in (m.get('title') or ''))
                candidates = [c for c in candidates if not _is_snapshot(c)]
            for c in candidates:
                t = _context_epoch(c.get('metadata') or {})
                meta = c.get('metadata') or {}
                is_snapshot = (meta.get('doc_id') == 'cr_analysis_latest'
                               or meta.get('category') == 'CR数据'
                               or '项目状态' in (meta.get('title') or ''))
                # 指标/技术类问题不吃"当日快照"时效加成
                if (metric_intent or tech_intent) and is_snapshot:
                    continue
                if t and (now_epoch - t) <= 48 * 3600 and c.get('score', 0) < 2.0:
                    c['score'] = 2.2
                    c['source'] = c.get('source', '') + '+fresh_boost'
            boosted = [c for c in candidates if c.get('score', 0) >= 2.0]
            normal = [c for c in candidates if c.get('score', 0) < 2.0]
            boosted, normal = _cap_boosted(boosted, normal, question, top_k)

            # 名额按「文档」算：boosted 里同一文档可能带多条 chunk，
            # 直接拿 chunk 数扣名额会算出 need=0，最终上下文只剩 1 条（LLM 只能答"没有依据"）。
            _boosted_docs = len({((c.get('metadata') or {}).get('doc_id')
                                  or (c.get('metadata') or {}).get('title')
                                  or c.get('_did')) for c in boosted})

            # 先用向量粗排截断，再送reranker精排，控制CPU耗时
            normal.sort(key=lambda x: x["score"], reverse=True)
            rerank_budget = max(top_k - len(boosted), 6)
            # 同一文档最多进 2 个 chunk：否则一份模板文档能把精排名额全占满，把真正的项目文档挤掉
            # 候选池放宽到 12：没有 reranker 时就是纯向量排序，池子太小会让长文档永远进不了最终答案
            _seen_doc = {}
            _short = []
            for c in normal:
                _m = c.get('metadata') or {}
                _k = _m.get('doc_id') or _m.get('title') or c.get('_did')
                if _seen_doc.get(_k, 0) >= 2:
                    continue
                _seen_doc[_k] = _seen_doc.get(_k, 0) + 1
                _short.append(c)
                if len(_short) >= max(12, top_k * 3):
                    break
            normal_for_rerank = _short
            if len(normal) > top_k - len(boosted):
                reranker = get_rerank_model()
                if reranker:
                    # 只截前 600 字送精排：rerank 看的是相关性，长表格全文进模型纯浪费 CPU
                    pairs = [(question, (c["content"] or "")[:600]) for c in normal_for_rerank]
                    scores = reranker.predict(pairs)
                    for i, c in enumerate(normal_for_rerank):
                        c["rerank_score"] = float(scores[i])
                    normal_for_rerank.sort(key=lambda x: x["rerank_score"], reverse=True)
                    normal = _pick_by_docs(normal_for_rerank, max(0, top_k - _boosted_docs))
                else:
                    normal = _pick_by_docs(normal_for_rerank, max(0, top_k - _boosted_docs))

            # 4.5 如果问"所有人/名单/roster/团队"，追加命中文档的所有chunk
            roster_keywords = ['所有人', '名单', 'roster', '团队', 'contact', '人员', '同事', '成员', '分工', '分工表', 'project member', '人员表']
            if any(kw in question.lower() for kw in roster_keywords):
                hit_doc_ids = set()
                for r in boosted + normal:
                    did = r.get('metadata', {}).get('doc_id', '')
                    if did and 'roster' in r['metadata'].get('title', '').lower():
                        hit_doc_ids.add(did)
                if hit_doc_ids:
                    extra = []
                    for idx, doc in enumerate(all_data['documents']):
                        meta = all_data['metadatas'][idx] or {}
                        if meta.get('doc_id') in hit_doc_ids:
                            did = all_data['ids'][idx]
                            if did not in seen_ids:
                                seen_ids.add(did)
                                extra.append({
                                    "content": doc,
                                    "metadata": meta,
                                    "score": 2.0,
                                    "source": "roster_boost",
                                    "_did": did
                                })
                    boosted.extend(extra)

            # 5. 反馈权重调整：点踩多的chunk降权
            all_results = boosted + normal
            for c in all_results:
                fb = c.get('metadata', {}).get('feedback_score', 0)
                base = c.get('rerank_score', c.get('score', 0))
                if fb and fb < 0:
                    base = base + fb * 0.1
                # 5.0 归一化相关性(0~1)：rerank 输出是 logits（可正可负），
                # 不能直接和余弦相似度、触发分混在一起比阈值，否则相关问题会被全判成"低相关"
                if 'rerank_score' in c:
                    rel = 1.0 / (1.0 + math.exp(-max(-20.0, min(20.0, c['rerank_score']))))
                elif c.get('source', '').startswith(('vector',)):
                    rel = max(0.0, min(1.0, c.get('score', 0)))
                elif 'boost' in c.get('source', '') or c.get('score', 0) >= 1.5:
                    rel = 0.9
                else:
                    rel = max(0.0, min(1.0, c.get('score', 0)))
                c['_rel'] = rel
                # 5.1 数据新鲜度：带近期数据时间的文档小幅加分，长期未更新的降权，
                # 避免旧文档压过当日快照（引用块的"数据时间"与核心数值才一致）
                t = _context_epoch(c.get('metadata') or {})
                if t:
                    age_h = (time.time() - t) / 3600.0
                    if age_h <= 48:
                        base += 0.35
                    elif age_h > 168:
                        base -= 0.35
                c['_adjusted_score'] = base
            all_results.sort(key=lambda x: x.get('_adjusted_score', 0), reverse=True)
            # 按文档聚合：同一文档的多个chunk合并，保留最高分chunk的分数
            by_doc = {}
            for c in all_results:
                meta = c.get('metadata') or {}
                # 没有 doc_id 时用标题兜底，避免所有无 id 的 chunk 被合并成一条
                did = meta.get('doc_id') or meta.get('title') or c.get('_did') or (c.get('content') or '')[:40]
                if did not in by_doc:
                    by_doc[did] = c
                else:
                    # 合并内容
                    by_doc[did]['content'] += '\n' + c['content']
            merged = sorted(by_doc.values(), key=lambda x: x.get('_adjusted_score', 0), reverse=True)
            # 相关性下限：全都接近 0 说明知识库里确实没有相关内容，
            # 宁可回答"没有资料"，也不要让模型拿无关片段编答案。
            best_score = max((m.get('_rel', 0) for m in merged), default=0)
            if merged and best_score < RELEVANCE_FLOOR:
                logger.info(f"检索相关性过低(best_rel={best_score:.2f})，视为无相关内容: {question!r}")
                return []
            logger.info('query 细分 get=%.2fs bm25=%.2fs total=%.2fs | %s',
                        _t_get, _t_bm25, time.time() - _qt0, question[:30])
            return merged[:top_k]
        except Exception as e:
            logger.error(f"查询失败: {e}")
            return []

    def _cache_lookup(self, question, extra_facts, use_cache, salt=''):
        facts_str = ('|'.join(extra_facts) if extra_facts else '') + (salt or '')
        cache_key = hashlib.md5((question + facts_str).encode()).hexdigest()
        if use_cache and cache_key in _answer_cache:
            cached = _answer_cache[cache_key]
            if time.time() - cached['timestamp'] < CACHE_TTL:
                return cache_key, {"answer": cached['answer'], "contexts": cached['contexts'],
                                   "citations": cached.get('citations', []),
                                   "insufficient": cached.get('insufficient', False),
                                   "cached": True}
        if use_cache:
            try:
                emb_func = get_embedding_func()
                q_emb = emb_func([question])[0]
                best_sim, best_cache = 0, None
                for ck, cv in _answer_cache.items():
                    if 'q_emb' in cv:
                        sim = sum(a*b for a, b in zip(q_emb, cv['q_emb']))
                        if sim > best_sim:
                            best_sim, best_cache = sim, cv
                if best_cache and best_sim > 0.95 and time.time() - best_cache['timestamp'] < CACHE_TTL:
                    logger.info(f"语义缓存命中: sim={best_sim:.3f}")
                    return cache_key, {"answer": best_cache['answer'], "contexts": best_cache['contexts'],
                                       "citations": best_cache.get('citations', []),
                                       "insufficient": best_cache.get('insufficient', False),
                                       "cached": True}
            except Exception as e:
                logger.debug('忽略异常: %s', e)
        return cache_key, None

    def _retrieve(self, question, history=None, doc_filter=None):
        """检索管线：路由/改写/multihop/联系上文/HyDE/混合检索，返回contexts"""
        _t0 = time.time()
        has_specific_entity = any(kw in question for kw in ['andes', 'arceau', 'santos', 'harmony', 'madison', 'qira', 'cwv', 'spm', '负责人', '成员', '名单', '分工', 'roster', '计划', '排期'])
        is_simple = len(question) < 15 and has_specific_entity
        metric_q = any(kw in question for kw in ('性能', '功耗', '续航', '待机', '发热', '温度', '电流',
                                                 '耗电', 'thermal', 'power', 'battery', 'EBL', '内存', 'CPU'))

        # 指标类问题不做改写/HyDE：改写容易把它带上"CR/状态"的语义，反而检索到无关快照
        rewrite_needed = (not is_simple and not metric_q and len(question) > 12
                          and any(kw in question for kw in ['怎么', '为什么', '如何', '区别', '对比', '分析', '多少', '哪些', '怎么修', '状态']))
        _t_rewrite = 0.0
        if rewrite_needed:
            rewritten = _rewrite_cache.get(question)
            if rewritten is None:
                _tic = time.time()
                rewritten = rewrite_query(question)
                _t_rewrite = time.time() - _tic
                if len(_rewrite_cache) < _AUX_CACHE_MAX:
                    _rewrite_cache[question] = rewritten
        else:
            rewritten = question
        logger.info(f"查询改写: '{question}' -> '{rewritten}'")

        hop_keywords = ['对比', '比较', '和上周', '和本周', '和昨天', '对得上', '跨']
        needs_multihop = any(kw in question for kw in hop_keywords) and len(question) > 20
        extra_contexts = []
        if needs_multihop:
            try:
                split_prompt = f"把这个复杂问题拆成2-3个简单的检索子问题，每个一行，不要编号：\n{question}"
                sub = get_llm_response(split_prompt, system="只输出子问题，每行一个，不要解释。", temperature=0.1)
                sub_questions = [l.strip() for l in sub.strip().split('\n')
                                 if l.strip() and len(l.strip()) > 3 and not _is_llm_error_text(l)]
                for sq in sub_questions[:3]:
                    extra_contexts.extend(self.query(sq, top_k=4, doc_filter=doc_filter))
                logger.info(f"Multi-hop: {len(sub_questions)}个子问题，{len(extra_contexts)}个额外chunk")
            except Exception as e:
                logger.warning(f"Multi-hop失败: {e}")

        search_query = rewritten
        hist_ordered = _history_oldest_first(history) if history else []
        if len(question) < 10 and hist_ordered:
            export_kws = ['excel', 'excle', '导出', 'xlsx', 'csv', '输出']
            last_q = ''
            for h in reversed(hist_ordered):
                q = h.get('question', '')
                if q and q != question and len(q) > 5 and not any(ek in q.lower() for ek in export_kws):
                    last_q = q
                    break
            if last_q:
                search_query = last_q + ' ' + question
                logger.info(f"短问题联系上文: '{question}' -> '{search_query}'")

        hyde_query = search_query
        _t_hyde = 0.0
        if (_ENABLE_HYDE and not metric_q and not is_simple and len(question) > 10
                and any(kw in question for kw in ['是什么', '有什么', '怎么', '如何', '为什么', '哪些', '多少', '状态', '趋势'])):
            hyde_doc = _hyde_cache.get(question)
            if hyde_doc is None:
                try:
                    hyde_prompt = f"请用2-3句话假设性回答这个问题，用于知识库检索增强。问题：{question}"
                    _tic = time.time()
                    hyde_doc = get_llm_response(hyde_prompt, system="你是检索增强专家，生成假设性回答帮助检索。", temperature=0.3)
                    _t_hyde = time.time() - _tic
                    if _is_llm_error_text(hyde_doc):
                        hyde_doc = None   # 失败提示既不能进检索词，也不能进缓存
                    if hyde_doc and len(hyde_doc) > 20 and len(_hyde_cache) < _AUX_CACHE_MAX:
                        _hyde_cache[question] = hyde_doc[:300]
                except Exception as e:
                    logger.debug('忽略异常: %s', e)
            if hyde_doc and len(hyde_doc) > 20:
                hyde_query = search_query + " " + hyde_doc[:300]

        _t_query0 = time.time()
        contexts = self.query(hyde_query, top_k=5, doc_filter=doc_filter)
        if not contexts:
            contexts = self.query(question, top_k=5, doc_filter=doc_filter)
        _t_query = time.time() - _t_query0
        if extra_contexts:
            seen = set()
            for c in contexts:
                seen.add(c.get('_did', c.get('content', '')[:50]))
            for ec in extra_contexts:
                key = ec.get('_did', ec.get('content', '')[:50])
                if key not in seen:
                    contexts.append(ec)
                    seen.add(key)
        # 按项目范围过滤，防止跨项目文档（如 Harmony 工单）混入其他项目（如 Santos）的回答
        contexts = _filter_contexts_by_project(contexts, question)
        logger.info('检索耗时 rewrite=%.2fs hyde=%.2fs query=%.2fs total=%.2fs | %s',
                    _t_rewrite, _t_hyde, _t_query, time.time() - _t0, question[:40])
        return contexts

    def _build_prompt(self, question, contexts, extra_facts, history, live_block=None):
        history_context = ""
        # v13.4.8：历史统一按时间正序，取最后 MAX_HISTORY_TURNS 轮（最近几轮），不再取成最旧几轮
        recent = _history_oldest_first(history) if history else []
        if not recent:
            recent = _chat_history.get(self.user_id, [])[-MAX_HISTORY_TURNS:]
        if recent:
            lines = []
            for h in recent[-MAX_HISTORY_TURNS:]:
                lines.append(f"用户之前问：{h.get('question','')}")
                lines.append(f"之前回答：{h.get('answer','')[:150]}...")
            history_context = ("\n## 对话历史（时间正序，最新一轮在最后；用于理解用户的追问、指代与省略，"
                               "如「那 XX 呢」「它」「发给我」——沿用上文提过的项目 / 收件人 / 话题作答，"
                               "与当前问题冲突时以当前问题为准）：\n" + "\n".join(lines) + "\n")
        facts_context = ""
        if extra_facts:
            facts_context = "\n## 用户自定义事实（必须优先参考）：\n" + "\n".join([f"- {f}" for f in extra_facts]) + "\n"
        # 实时数据（项目助手快照）：数值以它为准，引用时标注 [实时数据]
        live_section = ""
        if live_block:
            live_section = ("\n## 实时数据（项目助手快照，引用时标注 [实时数据]；与知识库内容冲突时以它为准）：\n"
                            + live_block + "\n")
        context_text = "\n\n---\n\n".join([
            f"[来源{i+1}: {c['metadata'].get('title', '未知')} | {c['metadata'].get('category', '其他')}]\n{c['content']}"
            for i, c in enumerate(contexts)
        ])
        q_lower = (question or '').lower()
        metric_q = any(k in question for k in ('性能', '功耗', '续航', '待机', '发热', '温度', '电流',
                                              '耗电', 'thermal', 'power', 'battery', 'EBL', '内存', 'CPU'))
        cr_q = any(k in q_lower for k in ('cr', 'bug', '问题', '风险', '状态', '阻塞', 'blocker',
                                          'critical', '缺陷', '工单', '解决率'))
        if metric_q:
            special_rules = """13. **指标类问题专用格式（强制）**：用户要的是可量化指标（性能/功耗/续航/内存/温度等），不是 CR 问题清单。
    回答必须：
    - 直接给指标数值 + 单位 + 数据时间 + 来源（如 [来源2]）；有多组数值就列表格。
    - 严禁用 Bug 数、CR 状态、健康度分数代替指标回答。
    - 如果知识库内容里没有这项指标的数据，直接回复"知识库中没有该指标的数据（现有资料仅包含…）"，不要推测、不要拿其它指标凑数。
    - 上面若有「实时数据」：其中专项测试类 CR 的标题带实测值与标准值（如"亮屏时延 623ms，标准 300ms"），这属于指标数据，应当引用并标注 [实时数据]，不能因为"知识库文档里没有"就说没有数据。"""
        elif cr_q:
            special_rules = """13. **项目问题 / 状态类问题的回答方式**（用户问"有什么问题""现在怎么样""风险""CR 情况"等）：

    **核心结论**：1–2 句说清整体状态（最严重的问题是什么、集中在哪），并写明数据截止时间。

    **按严重程度分组**：Blocker / Critical / Major，只列资料里确实有的，每条格式：[CR单号] 问题标题（模块）[来源N]。

    **根因与共性**：只有当资料里多条问题指向同一原因时才写，并说明是哪几条支撑了这个判断；资料不足以判断时写"资料不足以判断根因"，不要推测。

    **趋势**：只有资料里有前后两个时间点的数字时才写，格式"从 X（日期）到 Y（日期）"；没有就不写这一节。

    **建议**：只给资料里能支撑的方向（已有结论、负责人、计划节点）；属于你自己推断的，句末标"（推断）"。

    以上各节按需出现，没有依据的小节直接省略，不要为了凑结构写空话。不要用 emoji 色块。"""
        else:
            special_rules = """13. **通用格式**：先给结论（含数据截止时间），再分点给支撑事实，每点标来源；结论不清楚时直接说明资料不足。"""
        prompt = f"""请根据以下知识库内容回答用户的问题。
{live_section}
## 知识库内容：
{context_text}
{facts_context}{history_context}
## 用户问题：
{question}

## 要求：
1. 语言一致：中文问用中文答，英文问用英文答
2. 专业术语保留原文（CP1, DVT, TR, EVB, OTA 等不翻译）
3. **结论先行**：第一段直接回答问题并写明数据的截止时间，再给支撑事实；内容多时用 **小标题** 分节
4. **只用资料里的事实**：数字、日期、结论必须来自上面的知识库内容，不要用常识或记忆补全；资料与问题无关时直接说明"知识库中没有相关资料"，不要用无关内容强行拼凑答案
5. **每个关键结论都要有出处**：句末标 [来源N]；由证据推理出来、资料里没有原话的判断，句末标"（推断）"
6. **数字纪律**：数字照抄原文（保留单位与千分位）；需要你自己计算（求和、差值、占比）时，在结果后紧跟"（推算）"
7. **时效优先**：同一指标多个来源数值不同时，以数据时间最新的为准作为结论，旧值注明"（历史：来源N，数据时间…）"；没有标注时间的来源不能压过带明确时间的来源
8. **冲突要摆出来**：不同来源对同一事实说法不同、又无法判断新旧时，列出各说法并标来源
9. **严重度口径不混用**："未解决 BC（Blocker+Critical）"是合计数，"未解决 Blocker"是单一口径；问 Blocker 只取 Blocker 那一行的数值，禁止用 BC 合计数代替
10. **里程碑日期**：问项目整体 Schedule 时优先用 Device HW / Device SW 的 Plan 行，不用子模块（Strap / Companion APP / Moto Fit）的日期代替
11. 多指标对比用 Markdown 表格；用户要"表格 / Excel"时直接输出 Markdown 表格（前端有导出按钮）
12. 回答简洁，重点突出；不用 emoji
13. **依据不足时直说**：知识库内容不足以回答时，回复"知识库中没有足够依据回答这个问题。"并说明缺哪类资料，不要猜测
{special_rules}"""
        return prompt

    def _dedup_contexts(self, contexts):
        seen_titles, unique_contexts = set(), []
        for c in contexts:
            t = c['metadata'].get('title', '')
            if t and is_noise_title(t):
                continue                      # 自测/临时文档不进入来源
            if t and t not in seen_titles:
                seen_titles.add(t)
                unique_contexts.append({
                    "title": t,
                    "category": c['metadata'].get('category', '其他'),
                    "content": c['content'][:600],
                    "doc_id": c['metadata'].get('doc_id', '')
                })
        return unique_contexts

    def _save_turn(self, question, answer):
        self.user_id and _chat_history.setdefault(self.user_id, []).append({"question": question, "answer": answer})
        if self.user_id in _chat_history and len(_chat_history[self.user_id]) > MAX_HISTORY_TURNS * 2:
            _chat_history[self.user_id] = _chat_history[self.user_id][-MAX_HISTORY_TURNS*2:]

    def ask(self, question, use_cache=True, extra_facts=None, history=None, live_block=None):
        _t0 = time.time()
        cache_key, cached = self._cache_lookup(question, extra_facts, use_cache,
                                               salt='live:' + _live_asof(live_block))
        if cached:
            return cached
        contexts = self._retrieve(question, history)
        if not contexts and not live_block:
            return {"answer": "知识库中没有找到相关信息，请先上传文档。", "contexts": [],
                    "citations": [], "insufficient": True}
        prompt = self._build_prompt(question, contexts, extra_facts, history, live_block)
        answer = get_llm_response(prompt, system=_ANSWER_SYSTEM)
        self._save_turn(question, answer)
        unique_contexts = self._dedup_contexts(contexts)
        if live_block:
            unique_contexts.append(_live_context(live_block))
        from services.kb_citation import append_citations, build_citations, is_insufficient
        insufficient = is_insufficient(answer)
        # 数字核验：回答里的数字/日期逐个到证据里找出处，没出处的附在末尾提示复核
        evidence = [live_block or ''] + [c.get('content', '') for c in contexts]
        note = '' if insufficient else verify_note(answer, evidence)
        if note:
            answer += note
        citations = [] if insufficient else build_citations(contexts)
        answer = append_citations(answer, citations)
        try:
            q_emb = get_embedding_func()([question])[0]
        except Exception:
            q_emb = None
        entry = {"answer": answer, "contexts": unique_contexts,
                 "citations": citations, "insufficient": insufficient, "timestamp": time.time()}
        if q_emb:
            entry['q_emb'] = q_emb
        _put_answer_cache(cache_key, entry)
        logger.info('ask 总耗时 %.2fs | %s', time.time() - _t0, question[:40])
        return {"answer": answer, "contexts": unique_contexts,
                "citations": citations, "insufficient": insufficient, "cached": False}

    def ask_stream(self, question, extra_facts=None, history=None, doc_filter=None, live_block=None):
        """流式问答生成器：yield dict 事件

        事件类型：
          status : stage=retrieve/read/generate，用于前端展示真实检索过程
          token  : 增量正文
          empty  : 没检索到相关内容
          done   : 结束，带 contexts / citations / suggestions

        live_block：项目助手快照的实时数据文本（指标类问题用），会并入证据并参与数字核验。
        """
        t0 = time.time()
        t_retrieve = None
        t_first_token = None
        # @ 引用了具体文档时不复用全局缓存：否则「限定某篇文档」会命中「不限文档」的旧答案
        if doc_filter:
            cache_key = 'df:' + hashlib.md5(
                (question + '|' + '|'.join(sorted(doc_filter))).encode()).hexdigest()
            cached = None
        else:
            cache_key, cached = self._cache_lookup(question, extra_facts, True,
                                                   salt='live:' + _live_asof(live_block))
        if cached:
            yield {"type": "status", "stage": "read", "cached": True,
                   "text": "命中缓存，直接回答",
                   "titles": [c.get("title") for c in (cached.get("contexts") or [])][:3]}
            yield {"type": "token", "token": cached["answer"]}
            yield {"type": "done", "contexts": cached["contexts"],
                   "citations": cached.get("citations", []),
                   "insufficient": cached.get("insufficient", False), "cached": True,
                   "suggestions": build_suggestions(question, cached.get("contexts"))}
            return
        yield {"type": "status", "stage": "retrieve", "text": "正在检索知识库…"}
        contexts = self._retrieve(question, history, doc_filter=doc_filter)
        t_retrieve = time.time() - t0
        if not contexts and not live_block:
            yield {"type": "status", "stage": "read", "text": "没有命中相关片段"}
            yield {"type": "empty"}
            return
        # 检索完立刻把「读了哪几篇」推给前端：这几秒等待因此变成可见的工作过程
        _titles = []
        for c in contexts:
            t = (c.get("metadata") or {}).get("title") or c.get("title")
            if t and t not in _titles:
                _titles.append(t)
        if live_block:
            _titles.append('项目助手实时快照')
        yield {"type": "status", "stage": "read",
               "text": "正在阅读 " + "、".join(_titles[:3]) + ("…" if len(_titles) > 3 else ""),
               "titles": _titles[:5], "count": len(_titles)}
        yield {"type": "status", "stage": "generate", "text": "正在生成回答…"}
        prompt = self._build_prompt(question, contexts, extra_facts, history, live_block)
        parts = []
        for token in get_llm_stream(prompt, system=_ANSWER_SYSTEM):
            if t_first_token is None:
                t_first_token = time.time() - t0
            parts.append(token)
            yield {"type": "token", "token": token}
        answer = "".join(parts)
        if not answer.strip():
            # 模型只回了空内容（常见于推理模型把预算烧在 reasoning 上，或被限流截断）
            msg = "模型没有返回正文内容（可能被限流或推理预算耗尽），请重试；仍失败可在「AI 助手」页切换模型。"
            yield {"type": "error", "error": msg}
            yield {"type": "done", "contexts": self._dedup_contexts(contexts),
                   "citations": [], "insufficient": True, "cached": False,
                   "suggestions": build_suggestions(question, contexts), "answer": msg}
            return
        self._save_turn(question, answer)
        unique_contexts = self._dedup_contexts(contexts)
        if live_block:
            unique_contexts.append(_live_context(live_block))
        from services.kb_citation import append_citations, build_citations, is_insufficient
        insufficient = is_insufficient(answer)
        evidence = [live_block or ''] + [c.get('content', '') for c in contexts]
        note = '' if insufficient else verify_note(answer, evidence)
        if note:
            yield {"type": "token", "token": note}
            answer += note
        citations = [] if insufficient else build_citations(contexts)
        if citations:
            block = append_citations('', citations)
            if block:
                yield {"type": "token", "token": block}
                answer = answer + block
        try:
            q_emb = get_embedding_func()([question])[0]
        except Exception:
            q_emb = None
        entry = {"answer": answer, "contexts": unique_contexts,
                 "citations": citations, "insufficient": insufficient, "timestamp": time.time()}
        if q_emb:
            entry['q_emb'] = q_emb
        _put_answer_cache(cache_key, entry)
        _timing = {"retrieve": round(t_retrieve or 0, 2),
                   "first_token": round(t_first_token or 0, 2),
                   "total": round(time.time() - t0, 2)}
        logger.info('ask-stream 首字 %.2fs 检索 %.2fs 总 %.2fs | %s',
                    t_first_token or 0, t_retrieve or 0, time.time() - t0, question[:40])
        yield {"type": "done", "contexts": unique_contexts,
               "citations": citations, "insufficient": insufficient, "cached": False,
               "answer": answer, "timing": _timing,
               "suggestions": build_suggestions(question, unique_contexts)}

    def _fast_list_documents(self) -> Optional[List[Dict]]:
        """直接读 Chroma 的 sqlite 元数据表汇总文档列表。

        collection.get(include=['metadatas']) 在 2 万 chunk 上冷启动要 8s、热调 2s，
        数据源页 / 文档列表一进就卡在这；同样的信息 sqlite 一条查询 ~0.3s 就够。
        读失败（schema 变了 / 文件不存在）返回 None，调用方回退 Chroma 接口。
        """
        import sqlite3
        path = os.path.join(self.db_path, 'chroma.sqlite3')
        if not os.path.exists(path):
            return None
        try:
            conn = sqlite3.connect('file:%s?mode=ro' % path.replace('\\', '/'), uri=True, timeout=5)
            try:
                rows = conn.execute(
                    "SELECT id, key, string_value, int_value FROM embedding_metadata "
                    "WHERE key IN ('doc_id','title','category','source_id','source_type')"
                ).fetchall()
            finally:
                conn.close()
        except Exception as e:
            logger.debug('读取 Chroma 元数据 sqlite 失败，回退 collection.get: %s', e)
            return None
        by_chunk: Dict[Any, Dict[str, Any]] = {}
        for cid, key, sv, iv in rows:
            d = by_chunk.setdefault(cid, {})
            if key == 'source_id':
                if iv is not None:
                    d[key] = int(iv)
                elif sv is not None and str(sv).isdigit():
                    d[key] = int(sv)
            else:
                d[key] = sv
        docs_map: Dict[str, Dict] = {}
        for d in by_chunk.values():
            did = d.get('doc_id')
            if not did:
                continue
            item = docs_map.get(did)
            if item is None:
                item = {
                    "doc_id": did, "title": d.get('title') or '未命名',
                    "category": d.get('category') or '其他', "chunk_count": 0,
                    "source_id": d.get('source_id'),
                    "source_type": d.get('source_type'),
                }
                docs_map[did] = item
            item['chunk_count'] += 1
        return list(docs_map.values())

    def list_documents(self) -> List[Dict]:
        now = time.time()
        cached = self._docs_cache
        if cached and (now - cached[0]) < 10:
            return [dict(d) for d in cached[1]]
        fast = self._fast_list_documents()
        if fast is not None:
            self._docs_cache = (now, fast)
            return [dict(d) for d in fast]
        for attempt in range(2):
            try:
                data = self.collection.get(include=['metadatas'])
                docs_map = {}
                if data and data['metadatas']:
                    for meta in data['metadatas']:
                        did = meta.get('doc_id')
                        if did and did not in docs_map:
                            docs_map[did] = {
                                "doc_id": did, "title": meta.get('title', '未命名'),
                                "category": meta.get('category', '其他'), "chunk_count": 0,
                                "source_id": meta.get('source_id'),
                                "source_type": meta.get('source_type'),
                            }
                        if did:
                            docs_map[did]['chunk_count'] += 1
                return list(docs_map.values())
            except Exception as e:
                logger.error(f"列出文档失败(第{attempt + 1}次): {e}")
                # 进程内首次连接偶发 tenant 未就绪，重建客户端后重试一次
                if attempt == 0:
                    import time as _t
                    self._client = None
                    self._collection = None
                    _t.sleep(1)
                    continue
                return []

    def delete_document(self, doc_id: str) -> bool:
        try:
            data = self.collection.get(where={"doc_id": doc_id})
            if data and data['ids']:
                self.collection.delete(ids=data['ids'])
            self._bm25 = None  # 懒重建
            self._docs_cache = None
            self._chunks_cache = None
            return True
        except Exception as e:
            logger.error(f"删除文档失败: {e}")
            return False

    def full_text_search(self, keyword: str, top_k: int = 20) -> List[Dict]:
        """全文精确搜索（不经过AI）"""
        try:
            data = self._get_all_chunks()
            if not data or not data['documents']:
                return []
            kw = keyword.lower()
            results = []
            for i, doc in enumerate(data['documents']):
                if kw in doc.lower():
                    results.append({
                        "content": doc[:500],
                        "title": data['metadatas'][i].get('title', '') if data['metadatas'] else '',
                        "category": data['metadatas'][i].get('category', '其他') if data['metadatas'] else '其他'
                    })
                    if len(results) >= top_k:
                        break
            return results
        except Exception as e:
            logger.error(f"全文搜索失败: {e}")
            return []

    def clear_history(self):
        global _chat_history
        if self.user_id in _chat_history:
            del _chat_history[self.user_id]

    def clear_cache(self):
        global _answer_cache
        _answer_cache.clear()

    def _split_text(self, text: str, chunk_size: int = 800, overlap: int = 150) -> List[str]:
        """上下文感知分块：表格/甘特图整块保留，普通文本按段落切"""
        # 检测是否是表格/甘特图类内容
        is_table = any(kw in text for kw in ['=== 工作表', '甘特图', '【文档：', '【分类：', '【CSV', '【Excel'])

        if is_table and len(text) <= 3000:
            # 表格类内容如果不太长，整块保留
            return [text]

        if len(text) <= chunk_size:
            return [text] if text.strip() else []

        chunks = []
        start = 0
        while start < len(text):
            end = start + chunk_size
            if end < len(text):
                # 优先在段落边界切
                for sep in ['\n\n', '。', '！', '？', '\n', '.', '!', '?']:
                    last_sep = text.rfind(sep, start, end)
                    if last_sep > start + chunk_size // 2:
                        end = last_sep + len(sep)
                        break
            chunk = text[start:end].strip()
            if chunk:
                chunks.append(chunk)
            start = end - overlap
            if start >= len(text):
                break
        return chunks


_kb_instances: Dict[int, KnowledgeBase] = {}

def get_knowledge_base(user_id: int = 1) -> KnowledgeBase:
    if user_id not in _kb_instances:
        _kb_instances[user_id] = KnowledgeBase(user_id)
    return _kb_instances[user_id]
