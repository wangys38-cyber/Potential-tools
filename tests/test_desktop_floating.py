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
    assert 'html.pt-floating .pt-nav-bar { display: none !important; }' in html
    assert '_ttsAuto = true' in html


def test_desktop_launcher_contract():
    with open('desktop_assistant.py', encoding='utf-8') as f:
        src = f.read()
    assert '/desktop/entry?token=' in src
    assert "TOKEN_FILE = 'desktop_token.json'" in src
    assert 'frameless=True' in src and 'on_top=True' in src and 'easy_drag=False' in src
    assert "webview.create_window(" in src
    assert 'try:\n        import webview' in src or 'import webview' in src
    # 窗口默认更紧凑 + 任务栏/桌面图标
    assert 'DEFAULT_SIZE = (360, 520)' in src
    assert 'agent.ico' in src and '_apply_window_chrome' in src
    assert 'pt-float-icon' in open('templates/knowledge_base.html', encoding='utf-8').read()
    import os
    assert os.path.exists('static/desktop/agent.ico') and os.path.exists('static/desktop/agent.png')