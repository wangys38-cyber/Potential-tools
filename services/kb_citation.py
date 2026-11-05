# -*- coding: utf-8 -*-
"""知识库问答的证据链（V10.0 P3）。

职责：
1. 从命中的 chunk 里取出"文档标题 + 数据时间"，生成回答末尾的引用块；
2. 识别"依据不足"的回答，避免把模型猜测当成结论展示；
3. 给前端返回结构化的 citations（可点回原文 doc_id）。

数据时间优先来自 chunk metadata（项目状态同步写入的 synced_at 等），
其次从正文头部解析（项目状态文档固定带 `数据更新时间：`）。
"""
import re

INSUFFICIENT_MESSAGE = '知识库中没有足够依据回答这个问题。'

# 常见的数据时间写法：数据更新时间 / 数据时间 / Data as of / generated at / 截止
_TIME_PATTERNS = [
    re.compile(r'数据更新时间[：:]\s*\**\s*([0-9]{4}-[0-9]{2}-[0-9]{2}(?:[ T][0-9]{2}:[0-9]{2})?)'),
    re.compile(r'数据时间[：:]\s*\**\s*([0-9]{4}-[0-9]{2}-[0-9]{2}(?:[ T][0-9]{2}:[0-9]{2})?)'),
    re.compile(r'数据截止[：:]\s*\**\s*([0-9]{4}-[0-9]{2}-[0-9]{2}(?:[ T][0-9]{2}:[0-9]{2})?)'),
    re.compile(r'Data as of[：:]?\s*([0-9]{4}-[0-9]{2}-[0-9]{2}(?:[ T][0-9]{2}:[0-9]{2})?)', re.I),
    re.compile(r'generated at\s*([0-9]{4}-[0-9]{2}-[0-9]{2}(?:[ T][0-9]{2}:[0-9]{2})?)', re.I),
]

_META_TIME_KEYS = ('synced_at', 'data_time', 'generated_at', 'updated_at', 'built_at', 'date')


def normalize_time(value):
    raw = str(value or '').strip()
    if not raw:
        return ''
    return raw.replace('T', ' ')[:16]


def extract_data_time(metadata, content):
    """metadata 优先，正文兜底；取不到返回 ''。"""
    meta = metadata or {}
    for k in _META_TIME_KEYS:
        v = normalize_time(meta.get(k))
        if v:
            return v
    head = (content or '')[:600]
    for pat in _TIME_PATTERNS:
        m = pat.search(head)
        if m:
            return normalize_time(m.group(1))
    return ''


def build_citations(contexts, limit=5, snippet_chars=80):
    """把检索结果转成结构化引用列表（按标题+数据时间去重）。

    兼容两种上下文结构：嵌套 metadata（离线脚本/旧索引）与扁平字段
    （在线检索返回的 title/doc_id/category）。
    """
    citations, seen = [], set()
    for c in contexts or []:
        meta = c.get('metadata') or {}
        title = str(meta.get('title') or c.get('title') or '').strip()
        if not title:
            continue
        merged = dict(c)
        merged.update(meta)
        data_time = extract_data_time(merged, c.get('content', ''))
        key = (title, data_time)
        if key in seen:
            continue
        seen.add(key)
        snippet = ' '.join(str(c.get('content') or '').split())[:snippet_chars]
        citations.append({
            'index': len(citations) + 1,
            'title': title,
            'category': str(merged.get('category') or '其他'),
            'data_time': data_time,
            'doc_id': str(merged.get('doc_id') or ''),
            'snippet': snippet,
        })
        if len(citations) >= max(1, limit):
            break
    return citations


def format_citation_block(citations):
    if not citations:
        return ''
    lines = ['', '---', '**引用来源**']
    for c in citations:
        suffix = ' · 数据时间 %s' % c['data_time'] if c.get('data_time') else ' · 数据时间未标注'
        lines.append('%d. %s%s' % (c['index'], c['title'], suffix))
    return '\n'.join(lines)


def append_citations(answer, citations):
    """把引用块拼到回答末尾；回答里已有引用块时不重复追加。"""
    text = str(answer or '').rstrip()
    if not citations or not text:
        return text
    if '**引用来源**' in text:
        return text
    if is_insufficient(text):
        return text
    return text + format_citation_block(citations)


_INSUFFICIENT_MARKERS = (
    '没有足够依据', '没有足够的信息', '知识库中没有找到相关', '无法从知识库',
    '知识库中没有', '知识库未收录', '没有关于', '未找到相关', '暂无相关',
    '无法提供', '无法回答', '无法确定',
)


def is_insufficient(answer, sentences=2):
    """回答是否属于"依据不足/拒答"。

    拒答一定出现在开头（模型先声明没有依据再补充说明）；正常回答正文里的
    "某小节暂无数据""变化趋势没有足够依据"属于局部免责，不能据此判整体拒答。
    因此只看开头的前两句。
    """
    text = str(answer or '').strip()
    if INSUFFICIENT_MESSAGE in text:
        return True
    parts = [p.strip() for p in re.split(r'[。！？\n]', text) if p.strip()]
    lead = '。'.join(parts[:sentences])
    return any(m in lead for m in _INSUFFICIENT_MARKERS)


def trace_payload(citations):
    """落到执行记录/接口的紧凑结构。"""
    return [{
        'title': c['title'], 'data_time': c.get('data_time', ''),
        'doc_id': c.get('doc_id', ''), 'category': c.get('category', ''),
    } for c in citations or []]
