# -*- coding: utf-8 -*-
"""手机控制入口（v13.4.1）回归测试。

锁定：
1. /m/entry 手机免密入口：校验 token → 记住登录（mobile- 会话）→ 跳 /m；错 token 给 403 提示页；
2. /m 未登录时给扫码提示页；登录后渲染手机极简页（pt-mobile 样式钩子）；
3. 公网隧道访问闸门：经隧道（Host=*.lhr.life 或 Cf-Ray）只放行手机页与对话接口，其它一律 404；
4. /mobile 控制台与 /api/mobile/*：状态字段、二维码 PNG、令牌重置；
5. 隧道输出解析（localhost.run 的 https://*.lhr.life）与隧道路径白名单。
"""
import json
import time

import pytest


def _setup(monkeypatch, tmp_path):
    import app as app_mod
    import db
    from services import mobile_access, mobile_tunnel
    monkeypatch.setattr(mobile_access, 'runtime_dir', lambda: str(tmp_path))
    monkeypatch.setattr(mobile_tunnel, 'runtime_dir', lambda: str(tmp_path))
    monkeypatch.setattr(db, 'get_user_by_id', lambda uid: {
        'id': uid, 'name': '本机用户', 'username': 'local', 'email': '', 'avatar': '',
        'provider': 'local', 'is_admin': 1, 'nickname': '本机用户'})
    monkeypatch.setattr(db, 'is_user_deleted', lambda uid: False)
    app_mod.app.config['TESTING'] = True
    return app_mod, mobile_access, mobile_tunnel


def _login(app_mod, c, mobile_access):
    tok = mobile_access.get_token()
    r = c.get('/m/entry?t=' + tok, follow_redirects=False)
    assert r.status_code in (301, 302)
    return tok


def test_mobile_entry_logs_in_and_redirects_to_m(monkeypatch, tmp_path):
    app_mod, ma, _mt = _setup(monkeypatch, tmp_path)
    c = app_mod.app.test_client()
    tok = ma.get_token()
    assert tok and len(tok) >= 24
    r = c.get('/m/entry?t=' + tok, follow_redirects=False)
    assert r.status_code in (301, 302)
    assert r.headers['Location'].rstrip('/').endswith('/m')
    with c.session_transaction() as s:
        assert s.get('user_id') == 1
        assert s.get('remember_me') is True
        assert str(s.get('session_token', '')).startswith('mobile-')
        assert s.get('_csrf_token')
    page = c.get('/m')
    assert page.status_code == 200
    html = page.get_data(as_text=True)
    assert 'pt-mobile' in html and '/knowledge-base/api/ask-stream' in html
    # 手机 token 持久化：再读一次不变
    assert ma.get_token() == tok


def test_mobile_entry_rejects_bad_or_missing_token(monkeypatch, tmp_path):
    app_mod, ma, _mt = _setup(monkeypatch, tmp_path)
    c = app_mod.app.test_client()
    ma.get_token()
    for url in ('/m/entry', '/m/entry?t=wrong'):
        r = c.get(url, follow_redirects=False)
        assert r.status_code == 403
        assert '链接已失效' in r.get_data(as_text=True)
        with c.session_transaction() as s:
            assert not s.get('user_id')
    # 重置令牌后旧链接立即失效、新链接可进
    old = ma.get_token()
    new = ma.rotate_token()
    assert new != old
    assert c.get('/m/entry?t=' + old, follow_redirects=False).status_code == 403
    assert c.get('/m/entry?t=' + new, follow_redirects=False).status_code in (301, 302)


def test_mobile_page_without_session_shows_gate(monkeypatch, tmp_path):
    app_mod, _ma, _mt = _setup(monkeypatch, tmp_path)
    c = app_mod.app.test_client()
    r = c.get('/m')
    assert r.status_code == 401
    assert '需要用手机扫码进入' in r.get_data(as_text=True)
    g = c.get('/m/gate')
    assert g.status_code == 200
    assert '需要用手机扫码进入' in g.get_data(as_text=True)


def _assert_blocked(resp):
    assert resp.status_code == 404


def test_tunnel_request_gate_only_allows_mobile_surface(monkeypatch, tmp_path):
    app_mod, ma, _mt = _setup(monkeypatch, tmp_path)
    c = app_mod.app.test_client()
    _login(app_mod, c, ma)

    # 本地正常访问控制台是通的
    local = c.get('/mobile')
    assert local.status_code == 200
    assert '手机控制' in local.get_data(as_text=True)
    assert '/api/mobile/status' in local.get_data(as_text=True)

    # 经 SSH 隧道（Host 为 *.lhr.life）：手机页可用，其它页面与接口一律 404
    # 真实流程里登录和访问都发生在隧道域名下，所以用主机头相同的新客户端完成扫码登录
    ct = app_mod.app.test_client()
    tlogin = ct.get('/m/entry?t=' + ma.get_token(), headers={'Host': 'abc123.lhr.life'}, follow_redirects=False)
    assert tlogin.status_code in (301, 302)
    _assert_blocked(ct.get('/settings', headers={'Host': 'abc123.lhr.life'}))
    _assert_blocked(ct.get('/mobile', headers={'Host': 'abc123.lhr.life'}))
    _assert_blocked(ct.get('/api/mobile/status', headers={'Host': 'abc123.lhr.life'}))
    _assert_blocked(ct.get('/knowledge-base/api/documents', headers={'Host': 'abc123.lhr.life'}))
    _assert_blocked(ct.get('/admin/users', headers={'Host': 'abc123.lhr.life'}))
    allowed = ct.get('/m', headers={'Host': 'abc123.lhr.life'})
    assert allowed.status_code == 200
    assert 'pt-mobile' in allowed.get_data(as_text=True)
    static = ct.get('/static/css/theme.css', headers={'Host': 'abc123.lhr.life'})
    assert static.status_code == 200

    # 经 Cloudflare 隧道（带 CF-Ray）：同样只放行手机面
    _assert_blocked(ct.get('/settings', headers={'Host': 'abc123.lhr.life', 'CF-Ray': '8a1b2c3d4e5f-SJC'}))
    _assert_blocked(ct.get('/api/mobile/status', headers={'Host': 'abc123.lhr.life', 'CF-Ray': '8a1b2c3d4e5f-SJC'}))
    assert ct.get('/m', headers={'Host': 'abc123.lhr.life', 'CF-Ray': '8a1b2c3d4e5f-SJC'}).status_code == 200


def test_tunnel_request_not_blocked_for_local_host(monkeypatch, tmp_path):
    app_mod, ma, _mt = _setup(monkeypatch, tmp_path)
    c = app_mod.app.test_client()
    _login(app_mod, c, ma)
    assert c.get('/settings').status_code == 200
    assert c.get('/mobile').status_code == 200


def test_is_tunnel_and_path_helpers():
    from services import mobile_access as ma
    assert ma.is_tunnel_request({'Host': '127.0.0.1:5000'}) is False
    assert ma.is_tunnel_request({'Host': 'my-pc.local:5000'}) is False
    assert ma.is_tunnel_request({'Host': '248cf209f4b471.app.lhr.life'}) is True
    assert ma.is_tunnel_request({'Host': 'x.trycloudflare.com'}) is True
    assert ma.is_tunnel_request({'Host': '127.0.0.1:5000', 'Cf-Ray': 'abc-SJC'}) is True
    assert ma.is_tunnel_request({'Host': '127.0.0.1:5000', 'Cf-Connecting-Ip': '1.2.3.4'}) is True
    assert ma.tunnel_path_allowed('/m') is True
    assert ma.tunnel_path_allowed('/m/entry') is True
    assert ma.tunnel_path_allowed('/static/css/theme.css') is True
    assert ma.tunnel_path_allowed('/knowledge-base/api/ask-stream') is True
    assert ma.tunnel_path_allowed('/knowledge-base/api/tts') is True
    assert ma.tunnel_path_allowed('/settings') is False
    assert ma.tunnel_path_allowed('/mobile') is False
    assert ma.tunnel_path_allowed('/api/mobile/status') is False
    assert ma.tunnel_path_allowed('/admin/users') is False


def test_tunnel_extract_url():
    from services import mobile_tunnel as mt
    line = '248cf209f4b471.app.lhr.life tunneled with tls termination, https://248cf209f4b471.app.lhr.life'
    assert mt.extract_url(line) == 'https://248cf209f4b471.app.lhr.life'
    assert mt.extract_url('\x1b[32mhttps://abc-123.lhr.life\x1b[0m ready') == 'https://abc-123.lhr.life'
    assert mt.extract_url('Open your tunnel address on your mobile with this QR:') == ''
    assert mt.extract_url('https://evil.example.com') == ''


def test_mobile_status_and_qr_endpoints(monkeypatch, tmp_path):
    app_mod, ma, mt = _setup(monkeypatch, tmp_path)
    c = app_mod.app.test_client()
    _login(app_mod, c, ma)

    r = c.get('/api/mobile/status')
    assert r.status_code == 200
    data = r.get_json()
    assert data['status'] == 'success'
    assert data['lan_url'].startswith('http://')
    assert '/m/entry?t=' in data['lan_link']
    assert isinstance(data['tunnel'], dict) and 'running' in data['tunnel']
    assert data['token_tail'] == ma.get_token()[-4:]

    qr = c.get('/api/mobile/qr.png?target=lan')
    assert qr.status_code == 200
    assert qr.mimetype == 'image/png'
    assert qr.data[:8] == b'\x89PNG\r\n\x1a\n'
    # 没开公网隧道时 public 二维码回落到局域网链接，仍然出图
    qr2 = c.get('/api/mobile/qr.png?target=public')
    assert qr2.status_code == 200 and qr2.data[:4] == b'\x89PNG'

    # 重置令牌接口：旧链接失效
    old_tok = ma.get_token()
    rr = c.post('/api/mobile/token/rotate', headers={'X-CSRF-Token': _csrf(c)})
    assert rr.status_code == 200
    assert ma.get_token() != old_tok
    assert c.get('/m/entry?t=' + old_tok, follow_redirects=False).status_code == 403


def _csrf(c):
    with c.session_transaction() as s:
        return s.get('_csrf_token', '')


def test_tunnel_start_and_stop_endpoints_use_manager(monkeypatch, tmp_path):
    app_mod, ma, mt = _setup(monkeypatch, tmp_path)
    c = app_mod.app.test_client()
    _login(app_mod, c, ma)
    calls = []
    monkeypatch.setattr(mt, 'start', lambda **kw: (calls.append('start'), {
        'running': True, 'starting': False, 'url': 'https://demo123.lhr.life', 'error': ''})[1])
    monkeypatch.setattr(mt, 'stop', lambda: (calls.append('stop'), {
        'running': False, 'starting': False, 'url': '', 'error': ''})[1])
    csrf = _csrf(c)
    r = c.post('/api/mobile/tunnel/start', headers={'X-CSRF-Token': csrf})
    assert r.status_code == 200
    data = r.get_json()
    assert calls[-1] == 'start'
    assert data['public_url'] == 'https://demo123.lhr.life'
    assert data['public_link'].startswith('https://demo123.lhr.life/m/entry?t=')
    r2 = c.post('/api/mobile/tunnel/stop', headers={'X-CSRF-Token': csrf})
    assert r2.status_code == 200
    assert calls[-1] == 'stop'
    assert r2.get_json()['public_url'] == ''


def test_mobile_templates_and_mode_hooks():
    with open('templates/knowledge_base.html', encoding='utf-8') as f:
        html = f.read()
    assert "location.pathname === '/m'" in html
    assert "document.documentElement.classList.add('pt-mobile')" in html
    assert 'html.pt-mobile .kb-shell {' in html
    assert 'safe-area-inset-bottom' in html
    # 桌面悬浮窗原有钩子不能被破坏
    assert "params.get('floating') !== '1'" in html
    assert 'pt-float-bar' in html

    with open('templates/mobile_hub.html', encoding='utf-8') as f:
        hub = f.read()
    assert '手机控制' in hub and '开启隧道' in hub and '/api/mobile/status' in hub
    assert '/api/mobile/tunnel/start' in hub and '/api/mobile/qr.png' in hub

    with open('templates/mobile_gate.html', encoding='utf-8') as f:
        gate = f.read()
    assert '链接已失效' in gate and '手机扫码进入' in gate

    with open('templates/index.html', encoding='utf-8') as f:
        idx = f.read()
    assert "url: '/mobile'" in idx

    with open('routes/mobile.py', encoding='utf-8') as f:
        routes = f.read()
    assert "session['session_token'] = 'mobile-'" in routes


def test_real_qr_png_bytes():
    from services import mobile_access as ma
    png = ma.make_qr_png('https://example.lhr.life/m/entry?t=abc')
    assert png[:8] == b'\x89PNG\r\n\x1a\n'
    assert len(png) > 200