"""CR 催办 API。"""
from flask import Blueprint, jsonify, request

import auth
from services import cr_reminder

bp = Blueprint('cr_reminder', __name__)


def _operator_name() -> str:
    try:
        user = auth.get_current_user() or {}
        return str(user.get('name') or user.get('nickname') or '')
    except Exception:
        return ''


@bp.route('/api/cr-reminder/overview', methods=['GET'])
def api_overview():
    project = request.args.get('project') or 'EKSANTOS'
    try:
        data = cr_reminder.build_overview(project)
    except ValueError as exc:
        return jsonify({'status': 'error', 'error': str(exc)}), 404
    return jsonify({'status': 'success', 'data': data})


@bp.route('/api/cr-reminder/preview', methods=['POST'])
def api_preview():
    payload = request.get_json(silent=True) or {}
    try:
        data = cr_reminder.preview(
            payload.get('project') or 'EKSANTOS',
            mode=payload.get('mode') or 'severity',
            severities=payload.get('severities') or [],
            cr_ids=payload.get('cr_ids') or [],
        )
    except ValueError as exc:
        return jsonify({'status': 'error', 'error': str(exc)}), 400
    return jsonify({'status': 'success', 'data': data})


@bp.route('/api/cr-reminder/send', methods=['POST'])
def api_send():
    payload = request.get_json(silent=True) or {}
    try:
        result = cr_reminder.send_reminders(
            payload.get('project') or 'EKSANTOS',
            mode=payload.get('mode') or 'severity',
            severities=payload.get('severities') or [],
            cr_ids=payload.get('cr_ids') or [],
            confirm=bool(payload.get('confirm')),
            operator=_operator_name(),
        )
    except ValueError as exc:
        return jsonify({'status': 'error', 'error': str(exc)}), 400
    except RuntimeError as exc:
        return jsonify({'status': 'error', 'error': str(exc)}), 409
    except Exception as exc:
        return jsonify({'status': 'error', 'error': f'发送失败: {str(exc)}'}), 500
    return jsonify({'status': result['status'], 'data': result})


@bp.route('/api/cr-reminder/bindings', methods=['GET'])
def api_get_bindings():
    project = request.args.get('project') or 'EKSANTOS'
    try:
        binding = cr_reminder.get_bindings(project)
    except ValueError as exc:
        return jsonify({'status': 'error', 'error': str(exc)}), 404
    return jsonify({'status': 'success', 'data': binding})


@bp.route('/api/cr-reminder/bindings', methods=['POST'])
def api_save_bindings():
    payload = request.get_json(silent=True) or {}
    try:
        binding = cr_reminder.save_bindings(
            payload.get('project') or 'EKSANTOS',
            payload,
        )
    except ValueError as exc:
        return jsonify({'status': 'error', 'error': str(exc)}), 400
    return jsonify({'status': 'success', 'data': binding})


@bp.route('/api/cr-reminder/smtp', methods=['GET'])
def api_get_smtp():
    return jsonify({'status': 'success', 'data': cr_reminder.get_smtp_config()})


@bp.route('/api/cr-reminder/smtp', methods=['POST'])
def api_save_smtp():
    payload = request.get_json(silent=True) or {}
    try:
        cfg = cr_reminder.save_smtp_config(payload)
    except ValueError as exc:
        return jsonify({'status': 'error', 'error': str(exc)}), 400
    except Exception as exc:
        return jsonify({'status': 'error', 'error': f'保存失败: {str(exc)}'}), 500
    return jsonify({'status': 'success', 'data': cfg})


@bp.route('/api/cr-reminder/smtp/test', methods=['POST'])
def api_test_smtp():
    try:
        cr_reminder.test_smtp_connection()
    except ValueError as exc:
        return jsonify({'status': 'error', 'error': str(exc)}), 400
    except Exception as exc:
        return jsonify({'status': 'error', 'error': f'连接失败: {str(exc)}'}), 502
    return jsonify({'status': 'success', 'message': 'SMTP 连接测试成功'})
