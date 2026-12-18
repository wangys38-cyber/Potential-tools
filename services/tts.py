# -*- coding: utf-8 -*-
"""在线神经语音合成（edge-tts）——知识库页「语音播报」用。

- 替代浏览器自带的 speechSynthesis（Windows SAPI 老语音很机械），用微软 Edge 朗读引擎的神经音色，
  默认 zh-CN-XiaoxiaoNeural，另有 xiaoyi / yunxi / yunyang / yunxia 可选；
- 短文本内存缓存（OrderedDict，最多 64 条），同一条回答重复播报不再重复请求；
- 不需要 API Key，但需要外网；请求失败时路由返回 500，前端自动回退浏览器自带语音。
"""
from __future__ import annotations

import asyncio
import logging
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
_CACHE_MAX = 64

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


def synthesize(text: str, voice: str = '') -> bytes:
    """文本 → mp3 字节；空文本返回 b''，合成失败抛异常。"""
    t = (text or '').strip()[:MAX_CHARS]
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