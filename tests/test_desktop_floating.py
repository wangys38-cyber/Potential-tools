# -*- coding: utf-8 -*-
"""桌面悬浮窗（v13.3.26）回归测试。

锁定：
1. /desktop/entry 校验本机 token 后免密登录并跳转 /knowledge-base?floating=1；
2. token 错误/缺失一律回登录页；
3. 悬浮窗会话标记 remember_me，不写活跃会话表（不会把浏览器端挤下线）；
4. 模板含悬浮窗标题栏、窗口控制与紧凑样式钩子；启动器入口存在。
"""
import json
import time


def _write_token(tmp_path, token='tok-ok', uid=1):
    (tmp_path / 'desktop_token.json').write_text(
        json.dumps({'token': token, 'user_id': uid, 'created_at': time.time()}), encoding='utf-8')


def test_desktop_entry_logs_in_with_valid_token(monkeypatch, tmp_path):
    import app as app_mod
    import db
    monkeypatch.setattr(app_mod, '_desktop_runtime_dir', lambda: str(tmp_path))
    monkeypatch.setattr(db, 'get_user_by_id', lambda uid: {
        'id': uid, 'name': '本机用户', 'username': 'local', 'email': '', 'avatar': '',
        'provider': 'local', 'is_admin': 1})
    monkeypatch.setattr(db, 'is_user_deleted', lambda uid: False)
    app_mod.app.config['TESTING'] = True
    c = app_mod.app.test_client()
    _write_token(tmp_path)

    r = c.get('/desktop/entry?token=tok-ok', follow_redirects=False)
    assert r.status_code in (301, 302)
    assert '/knowledge-base?floating=1' in r.headers['Location']

    with c.session_transaction() as s:
        assert s.get('user_id') == 1
        assert s.get('remember_me') is True
        assert str(s.get('session_token', '')).startswith('desktop-')
        assert s.get('_csrf_token')

    page = c.get('/knowledge-base?floating=1')
    assert page.status_code == 200


def test_desktop_entry_rejects_bad_or_missing_token(monkeypatch, tmp_path):
    import app as app_mod
    monkeypatch.setattr(app_mod, '_desktop_runtime_dir', lambda: str(tmp_path))
    app_mod.app.config['TESTING'] = True
    c = app_mod.app.test_client()
    _write_token(tmp_path)

    for url in ('/desktop/entry', '/desktop/entry?token=wrong'):
        r = c.get(url, follow_redirects=False)
        assert r.status_code in (301, 302)
        assert '/login' in r.headers['Location']
        with c.session_transaction() as s:
            assert not s.get('user_id')

    # token 文件不存在同样拒绝
    (tmp_path / 'desktop_token.json').unlink()
    r = c.get('/desktop/entry?token=tok-ok', follow_redirects=False)
    assert '/login' in r.headers['Location']


def test_floating_window_template_hooks():
    with open('templates/knowledge_base.html', encoding='utf-8') as f:
        html = f.read()
    assert "params.get('floating') !== '1'" in html
    assert 'pt-float-bar' in html and 'pywebview-drag-region' in html
    assert 'toggle_pin' in html and 'cycle_size' in html and 'minimize' in html
    assert 'html.pt-floating #ptNavBar' in html and 'display: none !important' in html
    assert '_ttsAuto = true' in html


def test_floating_layout_keeps_input_bar_on_screen():
    """v13.3.29 回归：全站导航曾把聊天区顶下去 52px，输入框被挤出窗口。

    外壳必须固定在自绘标题栏下方、占满剩余可视区，且聊天区可收缩滚动——
    这样无论窗口大小（含最小 300×400），输入框 / 麦克风 / 发送始终可见。
    """
    with open('templates/knowledge_base.html', encoding='utf-8') as f:
        html = f.read()
    assert 'html.pt-floating .kb-shell {' in html
    # v13.3.30：标题栏收到 34px，外壳贴在它下面
    assert 'position: fixed; top: 34px; left: 0; right: 0; bottom: 0;' in html
    assert 'position: fixed; top: 0; left: 0; right: 0; height: 34px;' in html
    # 不能再用会被导航栏高度影响的流式高度
    assert 'html.pt-floating .kb-shell { height: calc(100vh' not in html
    assert 'html.pt-floating .kb-chat { padding: 6px 0 0; min-height: 0; }' in html
    assert 'html.pt-floating .kb-inputbar { padding: 6px 0 10px; flex: 0 0 auto; }' in html
    # v13.3.30 视觉重设计：单条 composer + 无框 AI 气泡
    assert 'html.pt-floating .kb-composer {' in html
    assert 'html.pt-floating .kb-msg.ai .kb-bubble {' in html
    assert 'background: transparent; border: 0; color: #d9dee8;' in html
    # 小窗里只留 3 个示例，首屏就能看到输入框
    assert 'html.pt-floating .kb-sample:nth-child(n+4) { display: none; }' in html


def test_floating_glass_theme_v1343():
    """v13.4.3：桌面悬浮窗换成 macOS 浅色玻璃主题（仅桌面小窗，手机端仍深色）。"""
    with open('templates/knowledge_base.html', encoding='utf-8') as f:
        html = f.read()
    # 磨砂玻璃面板 + 圆角 + 细亮边 + 内高光 + 投影
    assert 'html.pt-floating:not(.pt-mobile) .kb-shell {' in html
    assert 'background: rgba(255,255,255,.60)' in html
    assert 'border-radius: 24px' in html
    assert 'inset 0 1px 0 rgba(255,255,255,.95)' in html
    assert '0 24px 56px rgba(31,41,82,.20)' in html
    # v13.4.4：WebView2 是软件渲染（--disable-gpu），大面积 backdrop-filter 实时模糊会卡死窗口，禁止再引入
    assert 'backdrop-filter: blur' not in html
    assert 'background-attachment: fixed' not in html
    # macOS 三点标题栏 + 居中标题
    for cls in ('pt-float-lights', 'pt-float-close', 'pt-float-min', 'pt-float-max'):
        assert cls in html
    assert 'id="ptFloatClose"' in html and 'id="ptFloatMin"' in html and 'id="ptFloatSize"' in html
    assert 'id="ptFloatPin"' in html
    # 浅色配色：蓝色用户气泡 + 深色正文
    assert 'background: #0a84ff' in html
    assert 'html.pt-floating:not(.pt-mobile) .kb-msg.ai .kb-bubble {' in html
    assert 'color: #1d1d1f' in html
    # 手机端深色主题不受影响
    assert 'html.pt-mobile .pt-float-bar { display: none !important; }' in html
    with open('desktop_assistant.py', encoding='utf-8') as f:
        src = f.read()
    assert "background_color='#eef2fb'" in src
    assert 'DwmSetWindowAttribute(hwnd, 20' in src


def test_desktop_launcher_contract():
    with open('desktop_assistant.py', encoding='utf-8') as f:
        src = f.read()
    assert '/desktop/entry?token=' in src
    assert "TOKEN_FILE = 'desktop_token.json'" in src
    assert 'frameless=True' in src and 'on_top=pinned' in src and 'easy_drag=False' in src
    assert "webview.create_window(" in src
    assert 'try:\n        import webview' in src or 'import webview' in src
    # 窗口默认更紧凑 + 任务栏/桌面图标
    assert 'DEFAULT_SIZE = (360, 520)' in src
    assert 'agent.ico' in src and '_apply_window_chrome' in src
    assert 'pt-float-icon' in open('templates/knowledge_base.html', encoding='utf-8').read()
    import os
    assert os.path.exists('static/desktop/agent.ico') and os.path.exists('static/desktop/agent.png')

def test_window_state_roundtrip(monkeypatch, tmp_path):
    """v13.4.5：窗口位置/大小/置顶状态持久化，损坏文件时安全回退。"""
    import desktop_assistant as da
    monkeypatch.setattr(da, '_runtime_dir', lambda: str(tmp_path))
    assert da.load_window_state() == {}
    st = {'pinned': False, 'size_idx': 1}
    da.save_window_state(st)
    assert da.load_window_state() == st
    (tmp_path / da.STATE_FILE).write_text('{broken', encoding='utf-8')
    assert da.load_window_state() == {}


def test_floating_api_persists_pin_and_size(monkeypatch):
    import desktop_assistant as da
    saved = []
    monkeypatch.setattr(da, 'save_window_state', lambda s: saved.append(dict(s)))
    topmost_calls = []
    monkeypatch.setattr(da, '_top_hwnd_of', lambda w: 4242)
    monkeypatch.setattr(da, '_set_window_topmost', lambda hwnd, on: topmost_calls.append((hwnd, on)) or True)

    class Win:
        def __init__(self):
            self.width, self.height, self.x, self.y = 360, 520, 100, 100

        @property
        def on_top(self):
            return True

        @on_top.setter
        def on_top(self, v):
            raise AssertionError('v13.4.6：不能走 pywebview window.on_top（跨线程改 WinForms TopMost 会卡死）')

        def resize(self, w, h):
            self.width, self.height = w, h

    api = da.FloatingApi({'pinned': True, 'size_idx': 0})
    api._window = Win()
    assert api.toggle_pin() is False
    assert topmost_calls == [(4242, False)]
    assert saved[-1] == {'pinned': False, 'size_idx': 0}
    assert api.toggle_pin() is True
    assert topmost_calls[-1] == (4242, True)
    api.cycle_size()
    assert saved[-1] == {'pinned': True, 'size_idx': 1}
    with open('desktop_assistant.py', encoding='utf-8') as f:
        src = f.read()
    assert 'self._window.on_top' not in src  # 禁止再走会卡死的调用路径
    assert 'SetWindowPos' in src


def test_idle_trimmer_trims_only_when_idle(monkeypatch):
    """v13.4.5：空闲时回收 WebView2 进程树工作集；CPU 仍在增长（正在对话/播报）时不打扰。"""
    import threading, time
    import desktop_assistant as da
    monkeypatch.setattr(da, 'IDLE_TRIM_FIRST_SECONDS', 0.05)
    monkeypatch.setattr(da, 'IDLE_TRIM_INTERVAL', 0.05)
    monkeypatch.setattr(da, 'IDLE_TRIM_MAX_CPU_SECONDS', 0.5)
    monkeypatch.setattr(da, '_trim_own_working_set', lambda: None)
    monkeypatch.setattr(da, '_descendant_webview_pids', lambda pid: [11, 22])

    calls = []
    monkeypatch.setattr(da, '_trim_process_working_sets', lambda pids: calls.append(list(pids)) or len(pids))
    seq = iter([10.0, 10.1, 10.2, 10.3, 10.4, 10.5, 10.6, 10.7])
    monkeypatch.setattr(da, '_webview_cpu_seconds', lambda pids: next(seq, 99.0))
    stop = threading.Event()
    da._start_webview_idle_trimmer(1234, stop)
    for _ in range(50):
        if calls:
            break
        time.sleep(0.05)
    stop.set()
    assert calls and calls[0] == [11, 22]

    calls.clear()
    busy = iter([10.0 + i * 5.0 for i in range(200)])
    monkeypatch.setattr(da, '_webview_cpu_seconds', lambda pids: next(busy, 9999.0))
    stop2 = threading.Event()
    da._start_webview_idle_trimmer(1234, stop2)
    time.sleep(0.35)
    stop2.set()
    assert calls == []


def test_webview_helpers_real(monkeypatch):
    """当前进程树枚举与 CPU 统计在真实 Windows 上可用。"""
    import os
    import desktop_assistant as da
    pids = da._descendant_webview_pids(os.getpid())
    assert isinstance(pids, list)
    cpu = da._webview_cpu_seconds([os.getpid()])
    assert cpu is not None and cpu >= 0
