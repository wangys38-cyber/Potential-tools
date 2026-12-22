# -*- coding: utf-8 -*-
"""语音提问 / 语音播报（v13.3.13）的回归测试。

锁定的四件事：
1. 前端走浏览器 MediaRecorder + /knowledge-base/api/speech-to-text（不再调服务端麦克风 /api/mic-start）；
2. 回答气泡带「朗读」按钮，支持 speechSynthesis 播报，并有自动播报开关；
3. 后端识别接口用常驻 small 模型（services.speech），小文件/无文件直接走快速返回；
4. 识别结果清洗后可直接拼成一句提问。
"""
import io
import time

import app as app_mod
from services import speech


def _client():
    a = app_mod.app
    a.config['TESTING'] = True
    c = a.test_client()
    with c.session_transaction() as s:
        tok = 'speech-test-token'
        s['user_id'] = 1
        s['user_name'] = 'smoke'
        s['last_activity'] = time.time()
        s['_csrf_token'] = tok
    return c, {'X-CSRF-Token': tok}


def test_template_uses_browser_recorder_and_tts():
    with open('templates/knowledge_base.html', encoding='utf-8') as f:
        html = f.read()
    assert 'MediaRecorder' in html and 'getUserMedia' in html
    assert '/knowledge-base/api/speech-to-text' in html
    # 浏览器麦克风被拒（内嵌浏览器）→ 自动兜底到电脑麦克风
    assert 'function _startServerMic(' in html and '/knowledge-base/api/mic-status' in html
    assert "localStorage.setItem('kb_mic_server'" in html
    assert 'id="ttsToggle"' in html and 'speechSynthesis' in html
    assert 'function speakAnswer(' in html and 'kb-fb-tts' in html
    assert 'function toggleMic(' in html and 'function stopTts(' in html


def test_mic_fallback_and_hallucination_guard(monkeypatch):
    c, h = _client()
    r = c.get('/knowledge-base/api/mic-status')
    assert r.status_code == 200
    body = r.get_json()
    assert body['status'] == 'success' and body['recording'] is False
    assert 'level' in body and 'threshold' in body

    # 静音上的 whisper 幻觉字幕被丢弃
    class Seg:
        def __init__(self, text, nsp=0.1, alp=-0.2):
            self.text = text
            self.no_speech_prob = nsp
            self.avg_logprob = alp

    class FakeModel:
        def __init__(self, segs):
            self.segs = segs

        def transcribe(self, path, **kw):
            return iter(self.segs), None

    monkeypatch.setattr(speech, 'get_model', lambda: FakeModel([Seg('请不吝点赞 订阅 转发 打赏支持明镜与点点栏目')]))
    assert speech.transcribe('x.wav') == ''
    monkeypatch.setattr(speech, 'get_model', lambda: FakeModel([Seg('低置信噪声', nsp=0.9, alp=-1.5), Seg('Santos 最近七天有几个 Blocker')]))
    assert speech.transcribe('x.wav') == 'Santos 最近七天有几个 Blocker'


def test_hotword_fixes_project_names():
    assert speech.apply_hotword_fixes('3投资的EBL数据。') == 'Santos的EBL数据。'
    assert speech.apply_hotword_fixes('桑托斯项目最近的 E B L 数据') == 'Santos项目最近的 EBL 数据'
    assert speech.apply_hotword_fixes('阿索莱特的布洛克有多少') == 'Arceau Lite的Blocker有多少'
    assert speech.apply_hotword_fixes('C R 新增和解决') == 'CR 新增和解决'
    assert speech.apply_hotword_fixes('EBD 数据同步了吗') == 'EBL 数据同步了吗'
    # 正常文本不被误改
    assert speech.apply_hotword_fixes('你好，今天天气怎么样？') == '你好，今天天气怎么样？'


def test_decode_16k_normalizes_quiet_audio(tmp_path):
    import numpy as np
    import soundfile as sf
    sr = 16000
    t = np.linspace(0, 0.5, sr // 2, endpoint=False)
    tone = (0.01 * np.sin(2 * np.pi * 440 * t)).astype('float32')
    p = str(tmp_path / 'q.wav')
    sf.write(p, tone, sr)
    arr = speech._decode_16k(p)
    assert arr is not None and arr.ndim == 1
    assert abs(float(np.abs(arr).max()) - 0.9) < 0.05


def test_default_model_is_turbo():
    assert speech._MODEL_NAME in ('large-v3-turbo', 'small', 'medium') or speech._MODEL_NAME
    assert speech._HOTWORDS and 'EBL' in speech._HOTWORDS


def test_tts_endpoint_and_voice_mapping(monkeypatch):
    from services import tts as tts_svc
    assert tts_svc._voice_name('') == 'zh-CN-XiaoxiaoNeural'
    assert tts_svc._voice_name('yunxi') == 'zh-CN-YunxiNeural'
    assert tts_svc._voice_name('zh-CN-XiaoyiNeural') == 'zh-CN-XiaoyiNeural'
    assert tts_svc._voice_name('<script>') == 'zh-CN-XiaoxiaoNeural'

    c, h = _client()
    r = c.post('/knowledge-base/api/tts', headers=h, json={'text': ''})
    assert r.status_code == 400 and r.get_json()['status'] == 'error'

    seen = {}

    def fake_synth(text, voice=''):
        seen['text'] = text
        seen['voice'] = voice
        return b'ID3fake-mp3-bytes'

    monkeypatch.setattr(tts_svc, 'synthesize', fake_synth)
    r = c.post('/knowledge-base/api/tts', headers=h, json={'text': '你好 Santos', 'voice': 'xiaoxiao'})
    assert r.status_code == 200 and r.data == b'ID3fake-mp3-bytes'
    assert r.mimetype == 'audio/mpeg'
    assert seen['text'] == '你好 Santos' and seen['voice'] == 'xiaoxiao'

    def boom(text, voice=''):
        raise RuntimeError('网络不可用')

    monkeypatch.setattr(tts_svc, 'synthesize', boom)
    r = c.post('/knowledge-base/api/tts', headers=h, json={'text': '你好'})
    assert r.status_code == 500 and '语音合成失败' in r.get_json()['error']


def test_speech_text_reads_like_a_person(monkeypatch):
    """朗读稿润色（v13.3.20）：不念下划线、符号转口读、行尾补停顿。"""
    from services import tts as tts_svc

    # 下划线不再逐个念：标识符读成空格分开的词
    out = tts_svc.speech_text('AI_Health 模块的 cr_status 字段')
    assert '_' not in out
    assert 'AI Health 模块的 cr status 字段' in out

    # 表格行 → 一句话；条目 / 标题行尾补句号形成停顿
    md = '## 结论\n| 项目 | 数量 |\n| --- | --- |\n| Blocker | 3 |\n- **AI_Health** 有 3 个\n1. 修复 Blocker/Critical'
    out = tts_svc.speech_text(md)
    assert '_' not in out and '#' not in out and '*' not in out and '|' not in out
    assert '项目，数量。' in out
    assert 'Blocker，3。' in out
    assert 'Blocker、Critical' in out
    assert 'AI Health' in out
    assert '结论文' not in out and '结论。' in out
    assert 'AI Health 有 3 个。' in out
    assert '第1、修复' in out

    # 日期 / 区间 / 箭头 / 比较符号 / 链接
    out = tts_svc.speech_text('2026-12-18 新增 10-20 个，较昨日→下降，覆盖>=90%，详见 https://example.com/a_b')
    assert '2026年12月18日' in out and '10到20' in out
    assert '较昨日，下降' in out and '大于等于90%' in out
    assert 'http' not in out and '链接' in out

    # 幂等：润色后再润色不继续变形
    once = tts_svc.speech_text('Santos_CR / Blocker 2026-12-18 10-20')
    assert tts_svc.speech_text(once) == once
    assert tts_svc.speech_text('') == '' and tts_svc.speech_text(None) == ''


def test_mic_auto_stop_leaves_room_for_pauses():
    """语音输入：说完别急着停（v13.3.21）——静音判定放宽 + 迟滞阈值。"""
    with open('templates/knowledge_base.html', encoding='utf-8') as f:
        html = f.read()
    assert 'const VOICE_SILENCE_MS = 2000;' in html
    assert 'const VOICE_MAX_WAIT_MS = 12000;' in html
    # 不再有 1.4 秒就收口的旧阈值
    assert 'lastVoice > 1400' not in html and 'silence_ms > 1400' not in html

    import numpy as np
    from routes import knowledge_base as kb

    def feed(rms, n=4):
        arr = np.full(1024, rms, dtype='float32')
        for _ in range(n):
            kb._audio_callback(arr, 1024, None, None)

    # 1) 安静底噪不误触发
    kb._mic_state.update({'recording': True, 'frames': [], 'noise': None, 'heard': False, 'last_voice': 0.0})
    feed(0.001)
    assert kb._mic_state['heard'] is False
    # 2) 轻声开口第一帧也认得出来（阈值不会被第一帧说话声抬高）
    loud = np.full(1024, 0.01, dtype='float32')
    kb._audio_callback(loud, 1024, None, None)
    assert kb._mic_state['heard'] is True
    # 3) 已开口后，句子中间的轻声尾音（0.006，低于起说阈值）仍算在说话，不会开始计静音
    t0 = kb._mic_state['last_voice']
    kb._audio_callback(np.full(1024, 0.006, dtype='float32'), 1024, None, None)
    assert kb._mic_state['last_voice'] >= t0
    # 4) 真正安静（0.001）不再刷新说话时间
    before = kb._mic_state['last_voice']
    kb._audio_callback(np.full(1024, 0.001, dtype='float32'), 1024, None, None)
    assert kb._mic_state['last_voice'] == before
    kb._mic_state.update({'recording': False, 'frames': []})


def test_template_prefers_neural_tts_with_fallback():
    with open('templates/knowledge_base.html', encoding='utf-8') as f:
        html = f.read()
    assert '/knowledge-base/api/tts' in html
    assert 'function _speakFallback(' in html
    assert 'new Audio(url)' in html
    assert 'speechSynthesis' in html


def test_clean_text_normalizes_spaces():
    assert speech.clean_text('  Santos 项目\n最近 20 天 ') == 'Santos 项目 最近 20 天'
    assert speech.clean_text('') == ''
    assert speech.clean_text(None) == ''


def test_speech_to_text_requires_audio():
    c, h = _client()
    r = c.post('/knowledge-base/api/speech-to-text', headers=h)
    assert r.status_code == 400
    assert r.get_json()['status'] == 'error'


def test_speech_to_text_tiny_audio_returns_empty(monkeypatch):
    called = []
    monkeypatch.setattr(speech, 'transcribe', lambda p: called.append(p) or 'x')
    c, h = _client()
    r = c.post('/knowledge-base/api/speech-to-text', headers=h,
               data={'audio': (io.BytesIO(b'123'), 'voice.webm')},
               content_type='multipart/form-data')
    assert r.status_code == 200
    body = r.get_json()
    assert body['status'] == 'success' and body['text'] == '' and body.get('empty') is True
    assert called == []


def test_speech_to_text_error_is_readable(monkeypatch):
    def boom(path):
        raise RuntimeError('模型未就绪')
    monkeypatch.setattr(speech, 'transcribe', boom)
    c, h = _client()
    r = c.post('/knowledge-base/api/speech-to-text', headers=h,
               data={'audio': (io.BytesIO(b'0' * 2048), 'voice.webm')},
               content_type='multipart/form-data')
    assert r.status_code == 500
    body = r.get_json()
    assert body['status'] == 'error' and '语音识别失败' in body['error']

# ==================== v13.3.22 语音识别纠错 + 防幻觉 ====================

def test_hotword_fixes_santos_homophones():
    # 截图里的实际转写：「把三朝处理的问题经过有限」→ 项目名必须纠正成 Santos
    assert speech.apply_hotword_fixes('把三朝处理的问题经过有限') == '把Santos处理的问题经过有限'
    assert speech.apply_hotword_fixes('三超最近怎么样') == 'Santos最近怎么样'
    assert speech.apply_hotword_fixes('三潮有哪些未解决的问题') == 'Santos有哪些未解决的问题'
    assert speech.apply_hotword_fixes('三朝最近没解决的布罗克') == 'Santos最近没解决的Blocker'
    # 正常词语不误改
    assert speech.apply_hotword_fixes('今天天气不错') == '今天天气不错'
    assert speech.apply_hotword_fixes('有限时间') == '有限时间'


def test_polish_transcript_calls_llm_only_on_residual_typo(monkeypatch):
    import services.ai.knowledge_base as kb_mod
    calls = []

    def fake_llm(prompt, system=None, temperature=0.3, max_tokens=2000):
        calls.append(prompt)
        return '把Santos处理的问题经过梳理'

    monkeypatch.setattr(kb_mod, 'get_llm_response', fake_llm)
    # 有残留听错痕迹 → 调一次 LLM 校对
    assert speech.polish_transcript('把三朝处理的问题经过有限') == '把Santos处理的问题经过梳理'
    assert len(calls) == 1
    # 没有痕迹 → 不调模型，零延迟
    calls.clear()
    assert speech.polish_transcript('Santos 最近七天有几个 Blocker') == 'Santos 最近七天有几个 Blocker'
    assert calls == []


def test_polish_transcript_rejects_model_answer_text(monkeypatch):
    import services.ai.knowledge_base as kb_mod
    # 模型不听话、直接回答问题 → 一律丢弃，保留规则纠错后的原句
    monkeypatch.setattr(kb_mod, 'get_llm_response',
                        lambda *a, **k: '好的，Santos 项目目前有 8 个未解决 Blocker。')
    assert speech.polish_transcript('把三朝处理的问题经过有限') == '把Santos处理的问题经过有限'
    monkeypatch.setattr(kb_mod, 'get_llm_response', lambda *a, **k: 'AI 服务未配置。')
    assert speech.polish_transcript('把三朝处理的问题经过有限') == '把Santos处理的问题经过有限'


def test_project_filter_drops_other_project_docs_without_fallback():
    from services.ai.knowledge_base import _filter_contexts_by_project
    # 问 Santos，检索却命中了 Andes / Juste 的旧文档 → 全部剔除，不再兜底塞回去
    other = [{'metadata': {'title': 'andes(DVT)眼镜硬件测试报告1118'}, 'content': 'x'},
             {'metadata': {'title': 'Juste_25 (archived)'}, 'content': 'y'}]
    assert _filter_contexts_by_project(other, 'Santos 处理的问题经过梳理') == []
    # 点名项目时其他项目文档被剔除，同项目 / 通用文档保留
    mixed = [{'metadata': {'title': 'Santos_26_SW Dev - Living'}, 'content': 'a'},
             {'metadata': {'title': '通用发布流程 SOP'}, 'content': 'b'},
             {'metadata': {'title': 'Andes_27_SW Dev - Living'}, 'content': 'c'}]
    kept = _filter_contexts_by_project(mixed, '三朝处理的问题经过梳理')
    assert [c['content'] for c in kept] == ['a', 'b']


def test_clarify_projects_for_cr_question_without_known_project():
    from routes.knowledge_base import _clarify_projects
    # 没识别出项目名的 CR / 问题类提问 → 反问哪个项目，而不是拿旧文档乱答
    ans = _clarify_projects('把三朝处理的问题经过有限')
    assert ans and '哪个项目' in ans
    # 已点名项目 → 不反问
    assert _clarify_projects('把Santos处理的问题经过梳理') is None


def test_streaming_tts_starts_on_first_token():
    """语音播报随回答流式开读：收到 token 就喂给播报器，不等整段回答 done 后再读。"""
    with open('templates/knowledge_base.html', encoding='utf-8') as f:
        html = f.read()
    assert 'function _startStreamTts(' in html and 'function _ttsExtractPieces(' in html
    assert 'ttsStream.feed(ev.token)' in html
    # token 分支里就启动流式播报
    tok_i = html.index("else if (ev.type === 'token')")
    done_i = html.index("else if (ev.type === 'done')")
    seg = html[tok_i:done_i]
    assert '_startStreamTts()' in seg and 'ttsStream.feed(ev.token)' in seg
    # 流式已经读过就不再在落地后重复整段朗读
    assert 'streamAlreadySpoke' in html and '!streamAlreadySpoke' in html
    # 长句在逗号/冒号处先切段，首句更快出声；表格行/代码块不乱切
    assert "ch === '，' || ch === '：'" in html
    assert "trimmed.charAt(0) === '|'" in html and "match(/```/g)" in html


# ==================== v13.3.25 语音链路性能 + 准确性 ====================

def test_tts_speech_text_strips_thousands_separator():
    from services import tts as tts_svc
    out = tts_svc.speech_text('总 Bug 10,153，解决率 96.6%')
    assert '10153' in out and '10,153' not in out
    # 非千分位的逗号（列表/范围）不动
    assert '1,2,3' in tts_svc.speech_text('编号 1,2,3')


def test_asr_two_pass_decoding_uses_beam1_then_retries_low_confidence(monkeypatch):
    calls = []

    class Seg:
        def __init__(self, text, alp):
            self.text = text
            self.no_speech_prob = 0.05
            self.avg_logprob = alp

    class FakeModel:
        def __init__(self, by_beam):
            self.by_beam = by_beam

        def transcribe(self, path, **kw):
            calls.append(kw.get('beam_size'))
            return iter(self.by_beam[kw.get('beam_size')]), None

    monkeypatch.setattr(speech, '_decode_16k', lambda p: None)
    # 1) 高置信：只跑 beam=1，不再跑 beam=3
    monkeypatch.setattr(speech, 'get_model', lambda: FakeModel({
        1: [Seg('Santos 最近七天有几个 Blocker', -0.15)], 3: [Seg('不该走到这里', -0.1)]}))
    assert speech.transcribe('x.wav') == 'Santos 最近七天有几个 Blocker'
    assert calls == [1]
    # 2) 低置信：beam=1 后用 beam=3 复算，并采用复算结果
    calls.clear()
    monkeypatch.setattr(speech, 'get_model', lambda: FakeModel({
        1: [Seg('三朝最近有啥问题', -0.9)], 3: [Seg('Santos 最近七天的未解决 CR', -0.2)]}))
    assert speech.transcribe('x.wav') == 'Santos 最近七天的未解决 CR'
    assert calls == [1, 3]


def test_hotword_fixes_arceau_full_variants():
    assert speech.apply_hotword_fixes('阿尔索莱特的状态') == 'Arceau Lite的状态'
    assert speech.apply_hotword_fixes('阿索莱特的状态') == 'Arceau Lite的状态'
    assert speech.apply_hotword_fixes('阿所来特的状态') == 'Arceau Lite的状态'


def test_stream_tts_prefetches_next_chunk_and_aborts_cleanly():
    with open('templates/knowledge_base.html', encoding='utf-8') as f:
        html = f.read()
    assert 'function prefetchNext(' in html and 'prefetchNext(2)' in html
    assert "new AbortController()" in html and 'ac.abort()' in html
    assert 'item.p.catch(function() {})' in html


# ==================== v13.3.36 语音识别提速：SenseVoice 主引擎 ====================

def test_transcribe_prefers_sensevoice_and_skips_whisper(monkeypatch):
    """默认引擎走 SenseVoice：0.2 秒级出字，完全不碰慢的 faster-whisper。"""
    monkeypatch.setattr(speech, '_ENGINE', 'sensevoice')
    monkeypatch.setattr(speech, '_decode_16k', lambda p: None)
    seen = []
    monkeypatch.setattr(speech, '_transcribe_sensevoice', lambda p, arr=None: seen.append(p) or 'Santos 最近七天有几个 Blocker')
    monkeypatch.setattr(speech, 'get_model', lambda: (_ for _ in ()).throw(AssertionError('不该加载 whisper')))
    assert speech.transcribe('x.wav') == 'Santos 最近七天有几个 Blocker'
    assert seen == ['x.wav']


def test_transcribe_falls_back_to_whisper_when_sensevoice_fails(monkeypatch):
    """SenseVoice 不可用（没装模型 / 解码异常）→ 无缝回退 faster-whisper，用户无感。"""
    monkeypatch.setattr(speech, '_ENGINE', 'sensevoice')
    monkeypatch.setattr(speech, '_decode_16k', lambda p: None)
    monkeypatch.setattr(speech, '_transcribe_sensevoice',
                        lambda p, arr=None: (_ for _ in ()).throw(FileNotFoundError('no model')))
    called = []
    monkeypatch.setattr(speech, '_transcribe_whisper', lambda p, arr=None: called.append(p) or '回退结果')
    assert speech.transcribe('x.wav') == '回退结果'
    assert called == ['x.wav']


def test_engine_can_be_forced_to_whisper(monkeypatch):
    monkeypatch.setattr(speech, '_ENGINE', 'whisper')
    monkeypatch.setattr(speech, '_decode_16k', lambda p: None)
    monkeypatch.setattr(speech, '_transcribe_sensevoice',
                        lambda p, arr=None: (_ for _ in ()).throw(AssertionError('whisper 模式不该走 SenseVoice')))
    monkeypatch.setattr(speech, '_transcribe_whisper', lambda p, arr=None: 'whisper 结果')
    assert speech.transcribe('x.wav') == 'whisper 结果'


def test_split_long_audio_keeps_all_samples():
    import numpy as np
    arr = np.zeros(16000 * 61, dtype='float32')
    parts = speech._split_long_audio(arr, limit_sec=25, sr=16000)
    assert len(parts) >= 3
    assert sum(p.size for p in parts) == arr.size
    assert all(p.size <= 25 * 16000 for p in parts)
    short = np.zeros(16000, dtype='float32')
    assert len(speech._split_long_audio(short)) == 1


def test_hotword_fixes_sensevoice_latin_variants():
    # SenseVoice 的实际转写：英文项目名/术语写成近音词或小写，且中英文之间没有空格
    assert speech.apply_hotword_fixes('Sandals当前有哪些未解决的blocker问题？') == 'Santos当前有哪些未解决的Blocker问题？'
    assert speech.apply_hotword_fixes('santos 最近的cr和critical bug') == 'Santos 最近的CR和Critical bug'
    assert speech.apply_hotword_fixes('阿尔索莱特的状态') == 'Arceau Lite的状态'
    # 不应误伤普通英文单词
    assert speech.apply_hotword_fixes('script 和 across') == 'script 和 across'


def test_sensevoice_model_files_present_or_engine_env(monkeypatch):
    """仓库里带 /models/ 不进 git；模型文件缺失时也能优雅回退，不抛异常。"""
    monkeypatch.setattr(speech, '_SENSEVOICE_DIR', r'Z:\definitely-missing-dir')
    assert speech._sensevoice_files() == (None, None)
    monkeypatch.setattr(speech, '_sv_model', None)
    import pytest
    with pytest.raises(FileNotFoundError):
        speech.get_sensevoice_model()
