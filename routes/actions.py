# -*- coding: utf-8 -*-
"""行动项看板 / 每日早报 / 邮件即指令 路由（v13.7.0）。"""
from __future__ import annotations

import logging

from flask import Blueprint, g, jsonify, render_template, request, session

logger = logging.getLogger(__name__)

actions_bp = Blueprint('actions', __name__)


def _uid() -> int:
    return int(getattr(g, 'user_id', None) or session.get('user_id') or 1)


# ==================== 页面 ====================

@actions_bp.route('/action-items')
def action_items_page():
    return render_template('action_items.html', nav_title='行动项')


# ==================== 行动项 API ====================

@actions_bp.route('/api/action-items', methods=['GET'])
def api_list_action_items():
    from services import action_items
    uid = _uid()
    include_done = str(request.args.get('include_done') or '').lower() in ('1', 'true', 'yes')
    project = (request.args.get('project') or '').strip() or None
    try:
        items = action_items.list_items(uid, include_done=include_done, project=project)
        return jsonify({'status': 'success', 'items': items,
                        'summary': action_items.summary(uid)})
    except Exception as exc:
        logger.warning('列出行动项失败: %s', exc)
        return jsonify({'status': 'error', 'error': str(exc)}), 500


@actions_bp.route('/api/action-items', methods=['POST'])
def api_add_action_item():
    from services import action_items
    uid = _uid()
    data = request.get_json(silent=True, force=True) or {}
    try:
        text = (data.get('text') or '').strip()
        if text and not (data.get('title') or '').strip():
            item = action_items.quick_add(uid, text)
            if not item:
                return jsonify({'status': 'error', 'error': '无法解析该行动项'}), 400
            return jsonify({'status': 'success', 'item': item})
        item = action_items.add_item(
            uid, data.get('title') or '', owner=data.get('owner') or '',
            project=data.get('project') or '', due_date=data.get('due_date') or '',
            notes=data.get('notes') or '', source=data.get('source') or 'manual')
        if not item:
            return jsonify({'status': 'error', 'error': '标题不能为空'}), 400
        return jsonify({'status': 'success', 'item': item})
    except Exception as exc:
        logger.warning('新增行动项失败: %s', exc)
        return jsonify({'status': 'error', 'error': str(exc)}), 500


@actions_bp.route('/api/action-items/extract', methods=['POST'])
def api_extract_action_items():
    from services import action_items
    data = request.get_json(silent=True, force=True) or {}
    text = data.get('text') or ''
    save = bool(data.get('save'))
    try:
        cands = action_items.extract_candidates(text)
        if save:
            uid = _uid()
            cands = [action_items.add_item(uid, c['title'], owner=c.get('owner', ''),
                                           due_date=c.get('due_date', ''), source='extract') or c
                     for c in cands]
        return jsonify({'status': 'success', 'candidates': cands})
    except Exception as exc:
        logger.warning('抽取行动项失败: %s', exc)
        return jsonify({'status': 'error', 'error': str(exc)}), 500


@actions_bp.route('/api/action-items/reminder', methods=['POST'])
def api_action_reminder():
    from services import action_items
    uid = _uid()
    data = request.get_json(silent=True, force=True) or {}
    ids = [str(x) for x in (data.get('ids') or [])]
    try:
        items = action_items.list_items(uid, include_done=False)
        chosen = [x for x in items if x['id'] in ids] if ids else (
            action_items.summary(uid)['overdue'] + action_items.summary(uid)['due_soon'])
        if not chosen:
            return jsonify({'status': 'error', 'error': '没有需要催办的事项'}), 400
        draft = action_items.reminder_draft(chosen)
        return jsonify({'status': 'success', 'draft': draft, 'count': len(chosen)})
    except Exception as exc:
        logger.warning('生成催办草稿失败: %s', exc)
        return jsonify({'status': 'error', 'error': str(exc)}), 500


@actions_bp.route('/api/action-items/<item_id>', methods=['PATCH', 'PUT', 'DELETE'])
def api_update_action_item(item_id):
    from services import action_items
    uid = _uid()
    try:
        if request.method == 'DELETE':
            ok = action_items.delete_item(uid, item_id)
            if not ok:
                return jsonify({'status': 'error', 'error': '行动项不存在'}), 404
            return jsonify({'status': 'success'})
        data = request.get_json(silent=True, force=True) or {}
        fields = {k: data[k] for k in ('title', 'owner', 'project', 'due_date', 'status', 'notes')
                  if k in data}
        item = action_items.update_item(uid, item_id, **fields)
        if not item:
            return jsonify({'status': 'error', 'error': '行动项不存在'}), 404
        return jsonify({'status': 'success', 'item': item})
    except Exception as exc:
        logger.warning('更新行动项失败: %s', exc)
        return jsonify({'status': 'error', 'error': str(exc)}), 500


# ==================== 早报 / 会前简报 API ====================

@actions_bp.route('/api/brief', methods=['GET'])
def api_brief():
    from services import morning_brief
    scope = (request.args.get('scope') or '').strip()
    try:
        ahead = int(request.args.get('ahead_days') or 7)
    except (TypeError, ValueError):
        ahead = 7
    try:
        brief = morning_brief.build_brief(user_id=_uid(), ahead_days=max(1, min(ahead, 30)), scope=scope)
        return jsonify({'status': 'success', 'brief': brief})
    except Exception as exc:
        logger.warning('生成早报失败: %s', exc)
        return jsonify({'status': 'error', 'error': str(exc)}), 500


@actions_bp.route('/api/meeting-brief', methods=['GET'])
def api_meeting_brief():
    from services import morning_brief
    project = (request.args.get('project') or '').strip()
    try:
        brief = morning_brief.build_meeting_brief(project, user_id=_uid())
        return jsonify({'status': 'success', 'brief': brief})
    except Exception as exc:
        logger.warning('生成会前简报失败: %s', exc)
        return jsonify({'status': 'error', 'error': str(exc)}), 500


# ==================== 邮件即指令 API ====================

@actions_bp.route('/api/mail-command/status', methods=['GET'])
def api_mail_command_status():
    from services import mail_command
    try:
        return jsonify({'status': 'success', 'last': mail_command.status(),
                        'prefix': mail_command.PREFIX})
    except Exception as exc:
        logger.warning('读取邮件指令状态失败: %s', exc)
        return jsonify({'status': 'error', 'error': str(exc)}), 500


@actions_bp.route('/api/mail-command/poll', methods=['POST'])
def api_mail_command_poll():
    from services import mail_command
    try:
        res = mail_command.poll_once()
        return jsonify({'status': 'success' if res.get('ok') else 'error', 'result': res})
    except Exception as exc:
        logger.warning('邮件指令轮询失败: %s', exc)
        return jsonify({'status': 'error', 'error': str(exc)}), 500