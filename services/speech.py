# -*- coding: utf-8 -*-
"""本地语音识别——知识库页「语音提问」用。

v13.3.36 提速（实测 5 秒语音 4.5~19 秒 → 0.15~0.25 秒）：
- 主引擎换成 SenseVoice-Small（sherpa-onnx ONNX int8，非自回归，CPU 上 RTF≈0.025）：
  默认读取 models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17/，
  可用环境变量 PT_KB_SENSEVOICE_DIR 指定目录、PT_KB_ASR_ENGINE=whisper 切回 faster-whisper；
- faster-whisper large-v3-turbo 保留为兜底：只有 SenseVoice 不可用 / 识别抛异常时才加载，
  平时不占内存也不加载；两遍解码（beam=1，低置信再 beam=3）逻辑不变；
- 识别后同样过热词纠错（新增 Sandals / blocker 等 SenseVoice 常见英文写法）与低置信 / 幻觉过滤，
  仍有明显听错痕迹时才调用一次 LLM 保底校对。

v13.3.15 准确率优化（whisper 引擎仍在用）：
- 默认模型 large-v3-turbo（809M）；音频先解码到 16k 单声道 float32 并做峰值归一化；
- beam_size=3 + 温度 0 + 手表项目 hotwords / initial_prompt 提示；
- 识别后按项目热词表纠正常见同音错字（如「3投资 / 桑托斯」→ Santos、「阿索莱特」→ Arceau Lite、
  「E B L / EBD」→ EBL、「布洛克」→ Blocker 等）；
- 过滤低置信片段与 whisper 常见的静音幻觉字幕。

v13.3.22 纠错增强：
- 热词表补齐 Santos 的同音变体（三朝 / 三超 / 三潮 等）与 Arceau Lite / Blocker 的更多口语写法；
- 确定性规则之后若仍留有明显的听错痕迹（如「经过有限」= 经过梳理），调用一次 LLM 做保底校对，
  LLM 输出经长度/改动幅度/语气校验，不合格就丢弃，绝不把模型的「回答」当日志写进去。
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher
import gc
import logging
import os
import re
import threading
import time
from typing import Optional

logger = logging.getLogger(__name__)

_MODEL_NAME = os.environ.get('PT_KB_WHISPER_MODEL', 'large-v3-turbo').strip() or 'large-v3-turbo'
# 识别引擎：sensevoice（默认，快）| whisper（慢但兼容旧环境）
_ENGINE = (os.environ.get('PT_KB_ASR_ENGINE', 'sensevoice').strip().lower() or 'sensevoice')
_SENSEVOICE_DIR = (os.environ.get('PT_KB_SENSEVOICE_DIR', '').strip()
                   or os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                   'models', 'sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17'))
_SENSEVOICE_THREADS = 4
# SenseVoice 单次最多约 30 秒；更长的录音按静音位置切成 ≤25 秒的片段依次识别
_SENSEVOICE_CHUNK_SEC = 25
_INITIAL_PROMPT = (
    '以下是关于智能手表项目的中文提问，可能出现 Santos、Arceau Lite、Pasha、Atlas、Harmony、Andes、Qira、Moto、'
    'Juste、CR、Bug、Blocker、Critical、Major、EBL、DOU、bring up、CP0、CP1、MR0、ODM、NFC、OTA、固件、版本、稳定性、'
    '新增、解决、续航、功耗、日报、周报、纪要、计划、邮件、知识库 等词。'
)
_HOTWORDS = (
    'Santos Arceau Lite Pasha Atlas Harmony Andes Qira Moto Juste CR Bug Blocker Critical Major '
    'EBL DOU bring up CP0 CP1 MR0 ODM NFC OTA 桑托斯 日报 周报 纪要 计划 邮件'
)
# 两遍解码：先用贪心（beam=1）快速出字；平均对数概率偏低 / 结果过短时再用 beam=3 复算，
# 常见清晰语音更快，含糊的长句仍然拿高准确率结果。
_BEAM_FAST = 1
_BEAM_ACCURATE = 3
_RETRY_LOGP = -0.45
_RETRY_MIN_CHARS = 4

_model = None
_sv_model = None
_lock = threading.Lock()
_sv_lock = threading.Lock()
_sv_decode_lock = threading.Lock()   # sherpa-onnx 识别器同一时刻只跑一路解码（每次 0.1~0.2 秒，排队也感觉不到）
_load_error = ''
# SenseVoice 常驻约 300MB：闲时释放（默认 30 分钟），下次点麦克风时前端先调 /api/speech-warm 后台重载
_SV_LAST_USE = time.time()
SENSEVOICE_IDLE_UNLOAD_SECONDS = int(os.environ.get('PT_KB_SENSEVOICE_IDLE_SECONDS', 900))

# whisper 在静音 / 纯底噪上常见的"幻觉字幕"（与手表项目提问无关，整句命中就直接丢弃）
_HALLUCINATION_RE = re.compile(
    r'(请不吝点赞|订阅.{0,4}转发|打赏|明镜与点点|字幕由.{0,12}提供|字幕志愿者|'
    r'Amara\.org|感谢观看|谢谢观看|谢谢收看|Thanks for watching|请订阅)',
    re.IGNORECASE,
)

# 热词纠正：ASR 同音错字 → 项目里的标准写法（按顺序执行，长词在前）
_LATIN_LETTERS_RE = re.compile(r'(?<![A-Za-z])((?:[A-Za-z]\s+){1,4}[A-Za-z])(?![A-Za-z])')
_FIX_RULES = [
    # 项目名
    (re.compile(r'(?:3|三|[桑森圣山])\s*投资'), 'Santos'),
    (re.compile(r'[桑森圣三]托[斯寺士特司]|三特斯|桑特斯|桑托司'), 'Santos'),
    # 「三朝 / 三超 / 三潮」：whisper 听快读的 Santos 常落的同音字
    (re.compile(r'三\s*[朝超潮巢]'), 'Santos'),
    # SenseVoice 听快读的 Santos 常写成英文近音词（注意别用 \b：中文字符也算 \w，「Sandals当前」会匹配不到）
    (re.compile(r'(?<![A-Za-z])(?:sandals?|sando[s]?|santus|santos)(?![A-Za-z])', re.IGNORECASE), 'Santos'),
    (re.compile(r'(?:阿|阿尔)[索搜所]\s*[莱利来]\s*特|阿[尔]?索\s*lite', re.IGNORECASE), 'Arceau Lite'),
    (re.compile(r'(?:阿索|阿尔索|阿搜|艾索)(?!\s*[A-Za-z])'), 'Arceau'),
    (re.compile(r'普拉萨|帕莎|普沙|帕萨'), 'Pasha'),
    (re.compile(r'阿特[拉勒]斯|亚特拉斯'), 'Atlas'),
    (re.compile(r'哈[莫摩]尼'), 'Harmony'),
    (re.compile(r'安[第迪]斯'), 'Andes'),
    (re.compile(r'[奇琪启起]拉'), 'Qira'),
    # 术语
    (re.compile(r'E\s*[B比笔]\s*[L1l]|EBO|EBD|e\s*b\s*l', re.IGNORECASE), 'EBL'),
    (re.compile(r'[布不][洛罗劳][克客科]'), 'Blocker'),
    (re.compile(r'克[里瑞]提[口克]|克里蒂克'), 'Critical'),
    (re.compile(r'[CＣ]\s*二|西二'), 'CR'),
    (re.compile(r'(?<![A-Za-z])D\s*O\s*U(?![A-Za-z])', re.IGNORECASE), 'DOU'),
    # SenseVoice 会把英文术语写成小写（blocker / critical / cr），统一成系统里的写法
    (re.compile(r'(?<![A-Za-z])blocker(?![A-Za-z])', re.IGNORECASE), 'Blocker'),
    (re.compile(r'(?<![A-Za-z])critical(?![A-Za-z])', re.IGNORECASE), 'Critical'),
    (re.compile(r'(?<![A-Za-z])cr(?![A-Za-z])', re.IGNORECASE), 'CR'),
]

# 确定性规则跑完后仍像听错的残留痕迹 → 交给 LLM 做一次保底校对
_NEEDS_POLISH_RE = re.compile(
    r'(?:经过|过)\s*[^，。？?！!]{0,3}有限'
    r'|有限\s*(?:一下|梳理)?\s*$'
    r'|不[洛罗]克|克[里瑞]提'
)

_POLISH_SYSTEM = '你是语音识别纠错员：只替换同音/近音错字，不改写句子，不回答问题，只输出纠正后的一句话。'
_POLISH_PROMPT = (
    '公司内部系统专有名词：项目 Santos、Arceau Lite、Pasha、Atlas、Harmony、Andes、Qira、Moto；'
    '术语 CR、Bug、Blocker、Critical、EBL、DOU、固件、续航、功耗、死机、重启、稳定性、梳理、总结、日报、周报、计划、邮件。\n'
    '下面这句话是同事语音提问的转写，可能有个别同音/近音错字（例如“经过有限”其实是“经过梳理”）。'
    '只替换听错的字词，保持原句结构，不要回答问题，只输出纠正后的那一句话；没有错字就原样输出。\n原句：%s'
)
# 单线程池：同一时刻只跑一次校对，避免并发占用模型额度；超时直接放弃（沿用规则结果）
_POLISH_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix='asr-polish')
_POLISH_TIMEOUT = 4.0
_POLISH_BAD_MARKS = ('未配置', '失败', '抱歉', '无法回答', 'AI 服务', '模型错误', '请求超时')


def _contact_words():
    """邮件通讯录里的联系人姓名/别名：加入识别提示词，提升语音说人名的准确率。"""
    try:
        from services import email_contacts as _ec
        return [n for n in _ec.names_for_prompt(limit=30) if n]
    except Exception:
        return []


def _accept_polish(src: str, out: str) -> Optional[str]:
    """LLM 校对结果验收：像一句被修好的原话才收，否则丢回规则结果。"""
    t = (out or '').strip().strip('"\'“”‘’').splitlines()
    t = t[0].strip() if t else ''
    if not t or t == src:
        return None
    if any(m in t for m in _POLISH_BAD_MARKS):
        return None
    if len(t) < len(src) * 0.5 or len(t) > len(src) * 1.6 + 10:
        return None
    # 原文没有问号/句号时，输出也不能变成一句「回答」
    for mark in ('？', '?', '。'):
        if mark in t and mark not in src:
            return None
    if SequenceMatcher(None, src, t).ratio() < 0.45:
        return None
    return t


def polish_transcript(text: str) -> str:
    """识别结果终处理：确定性热词纠错 → 仍有明显听错痕迹时 LLM 保底校对。"""
    t = apply_hotword_fixes(text)
    if not t or not _NEEDS_POLISH_RE.search(t):
        return t
    _names = _contact_words()
    _prompt = _POLISH_PROMPT
    if _names:
        _prompt = _prompt.replace(
            '原句：%s',
            '通讯录联系人姓名（语音可能听成同音字，如「张威」其实是「张伟」）：' + '、'.join(_names) + '。\n原句：%s')
    try:
        from services.ai.knowledge_base import get_llm_response
        fut = _POLISH_POOL.submit(
            get_llm_response, _prompt % t, system=_POLISH_SYSTEM,
            temperature=0.0, max_tokens=100)
        raw = fut.result(timeout=_POLISH_TIMEOUT)
    except Exception as exc:
        logger.debug('语音转写 LLM 校对跳过（沿用规则结果）: %s', exc)
        return t
    fixed = _accept_polish(t, raw)
    if fixed:
        # 校对结果再过一遍规则，保证专有名词写法统一
        fixed = apply_hotword_fixes(fixed)
        logger.info('语音转写 LLM 校对: %r -> %r', t, fixed)
        return fixed
    return t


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


def _sensevoice_files():
    """SenseVoice 模型文件路径：优先 int8（239MB，最快），其次全精度（~1GB）。"""
    for name in ('model.int8.onnx', 'model.onnx'):
        model = os.path.join(_SENSEVOICE_DIR, name)
        tokens = os.path.join(_SENSEVOICE_DIR, 'tokens.txt')
        if os.path.isfile(model) and os.path.isfile(tokens):
            return model, tokens
    return None, None


def get_sensevoice_model():
    """懒加载常驻 SenseVoice 识别器（sherpa-onnx，CPU）；模型缺失/加载失败抛异常。"""
    global _sv_model
    if _sv_model is not None:
        return _sv_model
    with _sv_lock:
        if _sv_model is not None:
            return _sv_model
        model, tokens = _sensevoice_files()
        if not model:
            raise FileNotFoundError('SenseVoice 模型未安装: %s' % _SENSEVOICE_DIR)
        import sherpa_onnx
        rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=model, tokens=tokens,
            num_threads=_SENSEVOICE_THREADS, use_itn=True,
            language='auto', provider='cpu', debug=False,
        )
        _sv_model = rec
        logger.info('语音识别模型已加载: SenseVoice int8 (sherpa-onnx, threads=%s)', _SENSEVOICE_THREADS)
        return _sv_model


def _split_long_audio(arr, limit_sec: float = _SENSEVOICE_CHUNK_SEC, sr: int = 16000):
    """超过 limit_sec 的录音按最安静的位置切开（避免 SenseVoice 30 秒上限丢尾音）。"""
    import numpy as np
    limit = int(limit_sec * sr)
    n = int(arr.size)
    if n <= limit:
        return [arr]
    step = int(0.02 * sr)
    chunks, start = [], 0
    while n - start > limit:
        lo, hi = start + int(limit * 0.6), start + limit
        best_pos, best_energy = hi, None
        for p in range(lo, hi, step):
            seg = arr[p:p + step]
            if seg.size == 0:
                continue
            e = float(np.sqrt((seg * seg).mean()))
            if best_energy is None or e < best_energy:
                best_energy, best_pos = e, p + step // 2
        chunks.append(arr[start:best_pos])
        start = best_pos
    if start < n:
        chunks.append(arr[start:])
    return [c for c in chunks if c.size > 0]


def _transcribe_sensevoice(path: str, arr=None) -> str:
    """SenseVoice 转写：一段音频 0.1~0.3 秒出字；多段长音频依次识别后拼接。"""
    global _SV_LAST_USE
    if arr is None:
        arr = _decode_16k(path)
    if arr is None or arr.size == 0:
        raise ValueError('音频解码失败')
    rec = get_sensevoice_model()
    _SV_LAST_USE = time.time()
    parts = []
    for chunk in _split_long_audio(arr):
        with _sv_decode_lock:
            stream = rec.create_stream()
            stream.accept_waveform(16000, chunk.tolist())
            rec.decode_stream(stream)
            t = clean_text(getattr(stream.result, 'text', '') or '')
        if t:
            parts.append(t)
    return clean_text(' '.join(parts))


def warmup() -> bool:
    """后台预热（启动线程里调用），失败只记日志。"""
    global _SV_LAST_USE
    try:
        if _ENGINE != 'whisper':
            try:
                get_sensevoice_model()
                _SV_LAST_USE = time.time()
                return True
            except Exception as exc:
                logger.warning('SenseVoice 预热失败，退回 faster-whisper: %s', exc)
        get_model()
        return True
    except Exception as exc:
        global _load_error
        _load_error = str(exc)
        logger.warning('语音识别模型预热失败（语音提问首次会再试）: %s', exc)
        return False


def warmup_async() -> None:
    """后台线程预热（点麦克风那一刻由 /api/speech-warm 触发）：闲时模型已释放时提前加载，说完就能直接识别。"""
    if _ENGINE != 'whisper' and _sv_model is not None:
        return
    if _ENGINE == 'whisper' and _model is not None:
        return
    if getattr(warmup_async, '_running', False):
        return
    warmup_async._running = True

    def _run():
        try:
            warmup()
        finally:
            warmup_async._running = False
    try:
        threading.Thread(target=_run, daemon=True, name='asr-warm').start()
    except Exception:
        warmup_async._running = False
        raise


def release_idle(now=None, idle_seconds=None) -> bool:
    """语音模型空闲超过阈值就释放（SenseVoice ~300MB / faster-whisper 常驻 GB 级），下次点麦克风自动重载。"""
    global _sv_model, _model, _SV_LAST_USE
    if _sv_model is None and _model is None:
        return False
    idle = SENSEVOICE_IDLE_UNLOAD_SECONDS if idle_seconds is None else idle_seconds
    cur = time.time() if now is None else now
    if cur - _SV_LAST_USE < idle:
        return False
    released = []
    if _sv_model is not None:
        _sv_model = None
        released.append('SenseVoice')
    if _model is not None:
        _model = None
        released.append('faster-whisper')
    _SV_LAST_USE = cur
    gc.collect()
    try:
        from services.ai.knowledge_base import trim_working_set
        trim_working_set()
    except Exception as exc:
        logger.debug('语音模型释放后整理内存跳过: %s', exc)
    logger.info('语音识别模型空闲释放: %s（下次点麦克风自动重载）', ' + '.join(released))
    return True


def _decode_16k(path: str):
    """任意音频（webm/ogg/wav/mp4…）→ 16k 单声道 float32 并峰值归一化，返回 numpy 数组或 None。"""
    try:
        import av
        import numpy as np
        chunks = []
        with av.open(path) as container:
            if not container.streams.audio:
                return None
            stream = container.streams.audio[0]
            resampler = av.AudioResampler(format='flt', layout='mono', rate=16000)
            for frame in container.decode(stream):
                for rf in resampler.resample(frame):
                    chunks.append(rf.to_ndarray().reshape(-1))
            for rf in resampler.resample(None):
                chunks.append(rf.to_ndarray().reshape(-1))
        if not chunks:
            return None
        arr = np.concatenate(chunks).astype('float32')
        if arr.size == 0:
            return None
        peak = float(np.abs(arr).max())
        if peak > 1e-4:
            arr = arr * (0.9 / peak)
        return arr
    except Exception as exc:
        logger.debug('音频解码失败，退回直接传文件路径: %s', exc)
        return None


def _decode_pass(model, src, beam: int):
    """跑一遍解码，返回 (文本, 平均对数概率)；低置信片段在这里丢弃。"""
    prompt, hot = _INITIAL_PROMPT, _HOTWORDS
    _names = _contact_words()
    if _names:
        prompt = _INITIAL_PROMPT + ' 可能出现联系人姓名：' + '、'.join(_names) + '。'
        hot = _HOTWORDS + ' ' + ' '.join(_names)
    segments, _info = model.transcribe(
        src, language='zh', beam_size=beam, temperature=0.0,
        vad_filter=True, vad_parameters={'min_silence_duration_ms': 400},
        initial_prompt=prompt, hotwords=hot,
        condition_on_previous_text=False, without_timestamps=True,
    )
    kept, logps = [], []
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
        logps.append(float(alp))
    text = clean_text(''.join(kept))
    return text, (sum(logps) / len(logps) if logps else 0.0)


def _transcribe_whisper(path: str, arr=None) -> str:
    """faster-whisper 兜底引擎（慢但兼容旧环境，PT_KB_ASR_ENGINE=whisper 时也走这里）。"""
    model = get_model()
    if arr is None:
        arr = _decode_16k(path)
    src = arr if arr is not None else path
    _t0 = time.time()
    text, logp = _decode_pass(model, src, _BEAM_FAST)
    if not text or logp < _RETRY_LOGP or len(text) < _RETRY_MIN_CHARS:
        _t1 = time.time()
        _first_logp = logp
        text2, logp2 = _decode_pass(model, src, _BEAM_ACCURATE)
        logger.info('语音识别两遍解码: 首遍 %.2fs(logp=%.2f) 复算 %.2fs(logp=%.2f)',
                    _t1 - _t0, _first_logp, time.time() - _t1, logp2)
        if text2:
            text, logp = text2, logp2
    else:
        logger.info('语音识别一次通过: %.2fs(logp=%.2f)', time.time() - _t0, logp)
    return text


def transcribe(path: str) -> str:
    """把音频文件转成文字；没识别到 / 只有幻觉字幕返回空串。

    默认走 SenseVoice（0.2 秒级）；SenseVoice 不可用或识别异常时无缝回退 faster-whisper。
    """
    _t0 = time.time()
    arr = _decode_16k(path)
    text = None
    if _ENGINE != 'whisper':
        try:
            text = _transcribe_sensevoice(path, arr)
            logger.info('语音识别 SenseVoice: %.2fs → %d 字', time.time() - _t0, len(text or ''))
        except Exception as exc:
            logger.warning('SenseVoice 识别失败，回退 faster-whisper: %s', exc)
            text = None
    if text is None:
        try:
            text = _transcribe_whisper(path, arr)
        except Exception:
            raise
    if text and len(text) <= 40 and _HALLUCINATION_RE.search(text):
        return ''
    return polish_transcript(text)


def apply_hotword_fixes(text: str) -> str:
    """按项目热词表纠正同音错字；空串原样返回。"""
    t = text or ''
    if not t.strip():
        return t
    # 单字母被拆开读的情况：E B L → EBL、C R → CR
    t = _LATIN_LETTERS_RE.sub(lambda m: m.group(1).replace(' ', ''), t)
    for pat, rep in _FIX_RULES:
        t = pat.sub(rep, t)
    return clean_text(t)


def clean_text(text: str) -> str:
    """去掉首尾空白与多余空格，保留正常标点。"""
    t = (text or '').replace('\u3000', ' ').strip()
    t = re.sub(r'\s+', ' ', t)
    return t.strip()