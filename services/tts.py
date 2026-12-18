# -*- coding: utf-8 -*-
"""在线神经语音合成（edge-tts）——知识库页「语音播报」用。

- 替代浏览器自带的 speechSynthesis（Windows SAPI 老语音很机械），用微软 Edge 朗读引擎的神经音色，
  默认 zh-CN-XiaoxiaoNeural，另有 xiaoyi / yunxi / yunyang / yunxia 可选；
- 短文本内存缓存（OrderedDict，最多 64 条），同一条回答重复播报不再重复请求；
- 不需要 API Key，但需要外网；请求失败时路由返回 500，前端自动回退浏览器自带语音。
"""
from __future__ import annotations

import asyncio
import html
import logging
import re
import threading
from collections import OrderedDict

logger = logging.getLogger(__name__)

DEFAULT_VOICE = 'zh-CN-XiaoxiaoNeural'
VOICES = {
    'xiaoxiao': 'zh-CN-XiaoxiaoNeural',
    'xiaoyi': 'zh-CN-XiaoyiNeural',
    'yunxi': 'zh-CN-YunxiNeural',
    'yunyang': 'zh-CN-YunyangNeural',
    'yunxia': 'zh-CN-YunxiaNeural',
}
RATE = '+6%'
MAX_CHARS = 1500
_CACHE_MAX = 128

_cache: 'OrderedDict[str, bytes]' = OrderedDict()
_cache_lock = threading.Lock()


def _voice_name(voice: str) -> str:
    v = (voice or '').strip()
    if not v:
        return DEFAULT_VOICE
    if v in VOICES:
        return VOICES[v]
    # 允许直接传完整音色名（zh-CN-XxxNeural）
    if v.startswith('zh-CN-') and v.endswith('Neural') and v.replace('-', '').isalnum():
        return v
    return DEFAULT_VOICE


async def _synth(text: str, voice: str) -> bytes:
    import edge_tts
    comm = edge_tts.Communicate(text, voice, rate=RATE)
    buf = bytearray()
    async for chunk in comm.stream():
        if chunk.get('type') == 'audio':
            buf.extend(chunk['data'])
    return bytes(buf)


def speech_text(text: str) -> str:
    """把回答文本整理成适合朗读的稿子（与前端 mdToSpeech 规则保持一致）。

    - 去掉 Markdown 标记、代码块、表格线、链接地址、emoji；
    - 下划线不再念「下划线」：AI_Health → AI Health，字段名 / 文件名同理；
    - 日期 2026-12-18 → 2026年12月18日；区间 10-20 → 10到20；
    - → 变停顿；A/B → A、B；>=、<= 等读成中文；
    - 标题、条目、表格行行尾补句号，读起来有正常停顿。
    """
    s = str(text or '')
    # HTML → 纯文本
    s = re.sub(r'(?is)<(script|style)[^>]*>.*?</\1>', ' ', s)
    s = re.sub(r'(?i)<br\s*/?>', '\n', s)
    s = re.sub(r'(?i)</(p|div|li|tr|h[1-6]|table)>', '\n', s)
    s = re.sub(r'<[^>]+>', '', s)
    s = html.unescape(s)
    # 代码块 / 图片 / 链接 / 来源角标
    s = re.sub(r'```[\s\S]*?```', '，', s)
    s = re.sub(r'!\[[^\]]*\]\([^)]*\)', '', s)
    s = re.sub(r'\[([^\]]+)\]\([^)]*\)', r'\1', s)
    s = re.sub(r'\[(?:来源\d*|实时数据|\d+)\]', '', s)
    # 表格行 → 每行一句话
    out_lines = []
    for line in s.split('\n'):
        t = line.strip()
        if t.startswith('|'):
            if re.fullmatch(r'\|[\s:|\-]+\|?', t):
                out_lines.append('')
                continue
            cells = [c.strip() for c in t.strip('|').split('|') if c.strip()]
            out_lines.append('，'.join(cells) + ('。' if cells else ''))
        else:
            out_lines.append(line)
    s = '\n'.join(out_lines)
    # Markdown 标记
    s = re.sub(r'^#{1,6}\s*', '', s, flags=re.M)
    s = re.sub(r'^\s*>\s?', '', s, flags=re.M)
    s = re.sub(r'^\s*[-*_]{3,}\s*$', '', s, flags=re.M)
    s = re.sub(r'\*\*([^*]+)\*\*', r'\1', s)
    s = re.sub(r'__([^_]+)__', r'\1', s)
    s = re.sub(r'\*([^*\n]+)\*', r'\1', s)
    s = re.sub(r'`([^`]+)`', r'\1', s)
    s = re.sub(r'^\s*[-*+•]\s+', '', s, flags=re.M)
    s = re.sub(r'^\s*(\d+)[.)、]\s+', r'第\1、', s, flags=re.M)
    # 行尾无标点补句号，条目 / 标题之间形成自然停顿
    lines = []
    for line in s.split('\n'):
        t = line.strip()
        if not t:
            continue
        if not re.search(r'[。！？!?；;，,、：:…]$', t):
            t += '。'
        lines.append(t)
    s = '\n'.join(lines)
    # 日期：2026-12-18 → 2026年12月18日
    s = re.sub(r'(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})', r'\1年\2月\3日', s)
    # 千分位逗号：10,153 → 10153（否则中文语音会把逗号读成停顿「10，153」）
    s = re.sub(r'(?<=\d),(?=\d{3}(?!\d))', '', s)
    # 下划线：不再读「下划线」
    s = re.sub(r'([0-9A-Za-z\u4e00-\u9fff])_+([0-9A-Za-z\u4e00-\u9fff])', r'\1 \2', s)
    s = re.sub(r'_+', ' ', s)
    # 链接地址 → 「链接」
    s = re.sub(r'https?://[^\s，。；）)]+', '链接', s)
    s = re.sub(r'www\.[^\s，。；）)]+', '链接', s)
    # 数字区间 10-20 / 10~20 → 10到20
    s = re.sub(r'(\d)\s*[-~～–—]\s*(\d)', r'\1到\2', s)
    # 符号 → 口读中文 / 停顿
    s = re.sub(r'→|->|⇒|➜', '，', s)
    s = re.sub(r'>=|≥', '大于等于', s)
    s = re.sub(r'<=|≤', '小于等于', s)
    s = re.sub(r'!=|≠', '不等于', s)
    s = (s.replace('≈', '约等于').replace('×', '乘').replace('÷', '除以')
         .replace('℃', '摄氏度').replace('&', '和'))
    # 斜杠：Blocker/Critical → Blocker、Critical
    s = re.sub(r'([\u4e00-\u9fffA-Za-z0-9）)])\s*/\s*(?=[\u4e00-\u9fffA-Za-z0-9（(])', r'\1、', s)
    # 连写：Edge-TTS → Edge TTS，CR-2026 → CR 2026
    s = re.sub(r'([0-9A-Za-z])[–—]([0-9A-Za-z])', r'\1 \2', s)
    s = re.sub(r'([A-Za-z])-(?=[A-Za-z0-9])', r'\1 ', s)
    s = re.sub(r'(\d)-(?=[A-Za-z])', r'\1 ', s)
    # 残留 Markdown / 装饰符号 / emoji
    s = re.sub(r'[`*#|]+', ' ', s)
    s = re.sub(r'[•·●○■□◆◇▶►✓✔✗✘]', '，', s)
    s = re.sub(r'[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]', '', s)
    s = re.sub(r'\s*>\s*', '大于', s)
    s = re.sub(r'\s*<\s*', '小于', s)
    s = s.replace('~', '约')
    # 标点与空白整理
    s = re.sub(r'\s*([，。；：！？、])\s*', r'\1', s)
    s = re.sub(r'[，、]{2,}', '，', s)
    s = re.sub(r'[，、]+([。！？；])', r'\1', s)
    s = re.sub(r'[ \t]+', ' ', s)
    s = re.sub(r'\n{2,}', '\n', s)
    return s.strip()


def synthesize(text: str, voice: str = '') -> bytes:
    """文本 → mp3 字节；空文本返回 b''，合成失败抛异常。"""
    t = speech_text(text)[:MAX_CHARS]
    if not t:
        return b''
    vname = _voice_name(voice)
    key = vname + '\n' + t
    with _cache_lock:
        got = _cache.get(key)
        if got:
            _cache.move_to_end(key)
            return got
    data = asyncio.run(_synth(t, vname))
    if not data:
        raise RuntimeError('语音合成返回空音频')
    with _cache_lock:
        _cache[key] = data
        while len(_cache) > _CACHE_MAX:
            _cache.popitem(last=False)
    return data