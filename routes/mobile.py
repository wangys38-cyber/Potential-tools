# -*- coding: utf-8 -*-
"""手机控制入口（v13.4.1）。

- /m            手机极简智能体页（复用统一智能体，黑白极简、整屏对话）
- /m/entry?t=   免密登录入口（校验手机 token → 记住登录 7 天 → 进 /m）
- /m/gate       未登录/链接失效时的极简提示页
- /mobile       电脑端控制台：局域网/公网链接、二维码、隧道开关、重置令牌
- /api/mobile/* 控制台用状态与操作接口（经公网隧道一律拒绝）
"""
import json
import logging
import os
import secrets
import sqlite3
import time

from flask import Blueprint, Response, jsonify, render_template, request, redirect, session

import db
import security
from services import mobile_access, mobile_tunnel

logger = logging.getLogger(__name__)


def _runtime_dir():
    return mobile_access.runtime_dir()


def _pick_user_id():
    """手机端默认登录本机管理员（与桌面悬浮窗同一套选人口径）。"""
    env_uid = os.environ.get('PT_MOBILE_USER_ID', '').strip()
    if env_uid.isdigit():
        return int(env_uid)
    try:
        with open(os.path.join(_runtime_dir(), 'desktop_token.json'), 'r', encoding='utf-8') as fh:
            uid = int((json.load(fh) or {}).get('user_id') or 0)
        if uid:
            return uid
    except Exception:
        logger.debug('读取桌面 token 里的 user_id 失败', exc_info=True)
    db_path = os.path.join(_runtime_dir(), 'users.db')
    try:
        con = sqlite3.connect(db_path)
        try:
            row = con.execute(
                "SELECT id FROM users WHERE COALESCE(is_admin, 0) = 1 AND COALESCE(deleted_at, 0) = 0 ORDER BY id LIMIT 1"
            ).fetchone()
            if not row:
                row = con.execute("SELECT id FROM users ORDER BY id LIMIT 1").fetchone()
            if row:
                return int(row[0])
        finally:
            con.close()
    except Exception:
        logger.debug('从 users.db 选择默认用户失败', exc_info=True)
    return 1


def _login_mobile_session(uid):
    """把手机入口的免密登录写进 session：记住登录，且不挤掉桌面浏览器端会话。"""
    try:
        uid = int(uid)
    except (TypeError, ValueError):
        uid = _pick_user_id()
    user = db.get_user_by_id(uid)
    if not user or db.is_user_deleted(uid):
        return None
    session.clear()
    session.permanent = True
    session['user_id'] = user['id']
    session['user_name'] = user.get('name') or user.get('username') or ''
    session['user_email'] = user.get('email') or ''
    session['user_avatar'] = user.get('avatar') or ''
    session['user_provider'] = user.get('provider') or 'local'
    session['user_is_admin'] = bool(user.get('is_admin', 0))
    session['user_nickname'] = user.get('nickname') or ''
    session['user_department'] = user.get('department') or ''
    session['user_role'] = user.get('role') or 'member'
    session['user_skills'] = user.get('skills') if isinstance(user.get('skills'), list) else []
    session['session_token'] = 'mobile-' + secrets.token_urlsafe(16)
    session['last_activity'] = time.time()
    session['remember_me'] = True
    security.generate_csrf_token()
    return user


def _status_payload():
    token = mobile_access.get_token()
    lan = mobile_access.lan_base()
    st = mobile_tunnel.status()
    pub = st.get('url') or ''
    return {
        'status': 'success',
        'lan_url': lan,
        'lan_link': mobile_access.entry_link(lan, token),
        'public_url': pub,
        'public_link': mobile_access.entry_link(pub, token) if pub else '',
        'tunnel': st,
        'token_tail': token[-4:],
    }


def create_mobile_blueprint(cached_render):
    bp = Blueprint('mobile', __name__)

    # ---------- 手机端页面 ----------
    @bp.route('/m')
    def mobile_page():
        if not session.get('user_id'):
            return render_template('mobile_gate.html', invalid=False), 401
        return cached_render('knowledge_base.html', nav_title='智能体')

    @bp.route('/m/gate')
    def mobile_gate():
        return render_template('mobile_gate.html', invalid=False)

    @bp.route('/m/entry')
    def mobile_entry():
        token = request.args.get('t', '') or request.args.get('token', '') or ''
        if not mobile_access.token_valid(token):
            return render_template('mobile_gate.html', invalid=True), 403
        user = _login_mobile_session(_pick_user_id())
        if not user:
            return render_template('mobile_gate.html', invalid=True), 403
        return redirect('/m')

    # ---------- 电脑端控制台 ----------
    @bp.route('/mobile')
    def mobile_hub():
        return cached_render('mobile_hub.html', nav_title='手机控制')

    @bp.route('/api/mobile/status')
    def api_mobile_status():
        return jsonify(_status_payload())

    @bp.route('/api/mobile/qr.png')
    def api_mobile_qr():
        target = (request.args.get('target') or 'lan').strip().lower()
        token = mobile_access.get_token()
        if target == 'public':
            pub = mobile_tunnel.status().get('url') or ''
            text = mobile_access.entry_link(pub, token) if pub else mobile_access.entry_link(mobile_access.lan_base(), token)
        else:
            text = mobile_access.entry_link(mobile_access.lan_base(), token)
        try:
            png = mobile_access.make_qr_png(text)
        except Exception as e:
            return jsonify({'status': 'error', 'error': '二维码生成失败: %s' % e}), 500
        return Response(png, mimetype='image/png', headers={'Cache-Control': 'no-store'})

    @bp.route('/api/mobile/tunnel/start', methods=['POST'])
    def api_mobile_tunnel_start():
        st = mobile_tunnel.start(wait_seconds=20)
        payload = _status_payload()
        payload['tunnel'] = st
        payload['public_url'] = st.get('url') or ''
        payload['public_link'] = mobile_access.entry_link(st.get('url'), mobile_access.get_token()) if st.get('url') else ''
        return jsonify(payload)

    @bp.route('/api/mobile/tunnel/stop', methods=['POST'])
    def api_mobile_tunnel_stop():
        mobile_tunnel.stop()
        payload = _status_payload()
        payload['public_url'] = ''
        payload['public_link'] = ''
        return jsonify(payload)

    @bp.route('/api/mobile/token/rotate', methods=['POST'])
    def api_mobile_token_rotate():
        mobile_access.rotate_token()
        return jsonify(_status_payload())

    return bp