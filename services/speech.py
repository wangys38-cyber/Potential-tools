# -*- coding: utf-8 -*-
"""本地语音识别（faster-whisper，CPU int8）——知识库页「语音提问」用。

- 模型 small（约 460MB）本机缓存，local_files_only 优先，缓存缺失才联网下载；
- 模型单例常驻，首次调用约 3 秒加载，之后 6 秒语音约 1.5 秒出文字（12 线程实测）；
- 给 whisper 一段项目词初始提示，提高 Santos / Arceau Lite / CR / EBL 等专有名词的识别率。
"""
from __future__ import annotations

import logging
import os
import re
import threading
from typing import Optional

logger = logging.getLogger(__name__)

_MODEL_NAME = os.environ.get('PT_KB_WHISPER_MODEL', 'small').strip() or 'small'
_INITIAL_PROMPT = (
    '以下是关于智能手表项目的中文提问，可能涉及 Santos、Arceau Lite、Pasha、Atlas、Harmony、Andes、'
    'Moto、CR、Bug、Blocker、Critical、EBL、DOU、bringup、新增、解决、稳定性 等词。'
)

_model = None
_lock = threading.Lock()
_load_error = ''


def _threads() -> int:
    try:
        cpu = os.cpu_count() or 8
    except Exception:
        cpu = 8
    return max(4, min(12, cpu - 2))


def get_model():
    """懒加载常驻模型；失败抛异常（调用方转成可读错误）。"""
    global _model, _load_error
    if _model is not None:
        return _model
    with _lock:
        if _model is not None:
            return _model
        from faster_whisper import WhisperModel
        kwargs = {'device': 'cpu', 'compute_type': 'int8', 'cpu_threads': _threads()}
        try:
            _model = WhisperModel(_MODEL_NAME, local_files_only=True, **kwargs)
        except Exception as exc:
            logger.info('本地没有 %s 缓存，尝试联网下载: %s', _MODEL_NAME, exc)
            _model = WhisperModel(_MODEL_NAME, **kwargs)
        _load_error = ''
        logger.info('语音识别模型已加载: faster-whisper %s (threads=%s)', _MODEL_NAME, _threads())
        return _model


def warmup() -> bool:
    """后台预热（启动线程里调用），失败只记日志。"""
    try:
        get_model()
        return True
    except Exception as exc:
        global _load_error
        _load_error = str(exc)
        logger.warning('语音识别模型预热失败（语音提问首次会再试）: %s', exc)
        return False


# whisper 在静音 / 纯底噪上常见的"幻觉字幕"（与手表项目提问无关，整句命中就直接丢弃）
_HALLUCINATION_RE = re.compile(
    r'(请不吝点赞|订阅.{0,4}转发|打赏|明镜与点点|字幕由.{0,12}提供|字幕志愿者|'
    r'Amara\.org|感谢观看|谢谢观看|谢谢收看|Thanks for watching|请订阅)',
    re.IGNORECASE,
)


def transcribe(path: str) -> str:
    """把音频文件转成文字；没识别到 / 只有幻觉字幕返回空串。"""
    model = get_model()
    segments, _info = model.transcribe(
        path, language='zh', beam_size=1, vad_filter=True,
        initial_prompt=_INITIAL_PROMPT, condition_on_previous_text=False,
        vad_parameters={'min_silence_duration_ms': 400},
    )
    kept = []
    for seg in segments:
        t = getattr(seg, 'text', '') or ''
        if not t.strip():
            continue
        # 低置信度 + 高"不是语音"概率的片段直接丢
        nsp = getattr(seg, 'no_speech_prob', 0.0) or 0.0
        alp = getattr(seg, 'avg_logprob', 0.0) or 0.0
        if nsp > 0.6 and alp < -0.6:
            continue
        kept.append(t)
    text = clean_text(''.join(kept))
    if text and len(text) <= 40 and _HALLUCINATION_RE.search(text):
        return ''
    return text


def clean_text(text: str) -> str:
    """去掉首尾空白与多余空格，保留正常标点。"""
    t = (text or '').replace('\u3000', ' ').strip()
    t = re.sub(r'\s+', ' ', t)
    return t.strip()