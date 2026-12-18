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
    assert '/api/mic-start' not in html
    assert 'id="ttsToggle"' in html and 'speechSynthesis' in html
    assert 'function speakAnswer(' in html and 'kb-fb-tts' in html
    assert 'function toggleMic(' in html and 'function stopTts(' in html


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