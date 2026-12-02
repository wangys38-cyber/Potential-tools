"""
V9.2 定时任务路由
"""
from flask import Blueprint, request, jsonify
from services import scheduler as sched
from feishu_push import normalize_webhook

bp = Blueprint('scheduler', __name__, url_prefix='/api/scheduler')


def _validate_feishu_fields(data, feishu_notify):
    """校验并归一化任务级飞书机器人配置。

    feishu_notify 为假时不校验飞书字段，并主动清空：表单里隐藏的残留值
    不应阻塞任务保存（未启用飞书的用户只想要日报本身）。
    """
    if not feishu_notify:
        return {'feishu_webhook': '', 'feishu_secret': ''}, None
    result = {}
    if 'feishu_webhook' in data:
        webhook, err = normalize_webhook(data.get('feishu_webhook'))
        if err:
            return None, err
        result['feishu_webhook'] = webhook
    if 'feishu_secret' in data:
        result['feishu_secret'] = (data.get('feishu_secret') or '').strip()
    return result, None


@bp.route('/status', methods=['GET'])
def scheduler_status():
    """获取调度器状态"""
    try:
        status = sched.get_scheduler_status()
        return jsonify({'status': 'success', 'data': status})
    except Exception as e:
        return jsonify({'status': 'error', 'error': str(e)}), 200


@bp.route('/notify-config', methods=['GET'])
def notify_config():
    """通知渠道配置状态，供新建任务面板提前提示"""
    try:
        from db.config import get_config
        smtp = get_config('smtp_mail_config') or {}
        feishu = get_config('feishu_bot_config') or {}
        return jsonify({'status': 'success', 'data': {
            'smtp_configured': bool(
                (smtp.get('smtp_host') or '').strip()
                and (smtp.get('username') or '').strip()
                and (smtp.get('password') or '').strip()
            ),
            'feishu_configured': bool((feishu.get('webhook_url') or '').strip()),
        }})
    except Exception as e:
        return jsonify({'status': 'error', 'error': str(e)}), 200


@bp.route('/start', methods=['POST'])
def start_scheduler():
    """启动调度器"""
    try:
        sched.start_scheduler()
        return jsonify({'status': 'success', 'message': '调度器已启动'})
    except Exception as e:
        return jsonify({'status': 'error', 'error': str(e)}), 200


@bp.route('/stop', methods=['POST'])
def stop_scheduler():
    """停止调度器"""
    try:
        sched.stop_scheduler()
        return jsonify({'status': 'success', 'message': '调度器已停止'})
    except Exception as e:
        return jsonify({'status': 'error', 'error': str(e)}), 200


@bp.route('/tasks', methods=['GET'])
def list_tasks():
    """获取所有定时任务（只读，不推进 next_run）"""
    try:
        tasks = sched.get_all_tasks()
        return jsonify({'status': 'success', 'data': {'tasks': tasks}})
    except Exception as e:
        return jsonify({'status': 'error', 'error': str(e)}), 200


@bp.route('/tasks', methods=['POST'])
def create_task():
    """创建定时任务"""
    try:
        data = request.get_json(silent=True) or {}
        task_type = data.get('type', '')
        project_key = data.get('project_key', '')
        freq = data.get('freq', 'daily')
        time_str = data.get('time', '18:00')
        weekday = int(data.get('weekday', 4))
        interval_minutes = int(data.get('interval_minutes', 60))
        email_recipients = data.get('email_recipients', [])
        name = data.get('name', '')
        feishu_notify = bool(data.get('feishu_notify', False))
        feishu_fields, err = _validate_feishu_fields(data, feishu_notify)
        if err:
            return jsonify({'status': 'error', 'error': err}), 400
        
        if not task_type or not project_key:
            return jsonify({'status': 'error', 'error': '任务类型和项目Key不能为空'}), 400
        
        task = sched.create_task(
            task_type=task_type,
            project_key=project_key,
            freq=freq,
            time_str=time_str,
            weekday=weekday,
            interval_minutes=interval_minutes,
            email_recipients=email_recipients,
            name=name,
            feishu_notify=feishu_notify,
            feishu_webhook=feishu_fields.get('feishu_webhook', ''),
            feishu_secret=feishu_fields.get('feishu_secret', ''),
        )
        return jsonify({'status': 'success', 'data': {'task': task}})
    except Exception as e:
        return jsonify({'status': 'error', 'error': str(e)}), 200


@bp.route('/tasks/<task_id>', methods=['GET'])
def get_task(task_id):
    """获取单个定时任务"""
    try:
        task = sched.get_task(task_id)
        if not task:
            return jsonify({'status': 'error', 'error': '任务不存在'}), 404
        return jsonify({'status': 'success', 'data': {'task': task}})
    except Exception as e:
        return jsonify({'status': 'error', 'error': str(e)}), 200


@bp.route('/tasks/<task_id>', methods=['PUT'])
def update_task(task_id):
    """更新定时任务"""
    try:
        data = request.get_json(silent=True) or {}
        existing = sched.get_task(task_id)
        if not existing:
            return jsonify({'status': 'error', 'error': '任务不存在'}), 404
        feishu_notify = bool(data.get('feishu_notify', existing.get('feishu_notify', False)))
        feishu_fields, err = _validate_feishu_fields(data, feishu_notify)
        if err:
            return jsonify({'status': 'error', 'error': err}), 400
        data.update(feishu_fields)
        task = sched.update_task(task_id, **data)
        if not task:
            return jsonify({'status': 'error', 'error': '任务不存在'}), 404
        return jsonify({'status': 'success', 'data': {'task': task}})
    except Exception as e:
        return jsonify({'status': 'error', 'error': str(e)}), 200


@bp.route('/tasks/<task_id>', methods=['DELETE'])
def delete_task(task_id):
    """删除定时任务"""
    try:
        if not sched.delete_task(task_id):
            return jsonify({'status': 'error', 'error': '任务不存在或已被删除'}), 404
        return jsonify({'status': 'success', 'message': '任务已删除'})
    except Exception as e:
        return jsonify({'status': 'error', 'error': str(e)}), 500


@bp.route('/tasks/<task_id>/run', methods=['POST'])
def run_task_now(task_id):
    """立即执行任务"""
    try:
        task, msg = sched.run_task_now(task_id)
        if not task:
            return jsonify({'status': 'error', 'error': msg}), 404
        if msg.startswith('该任务正在执行中'):
            return jsonify({'status': 'busy', 'message': msg}), 409
        return jsonify({'status': 'success', 'message': msg})
    except Exception as e:
        return jsonify({'status': 'error', 'error': str(e)}), 200


@bp.route('/tasks/<task_id>/resend', methods=['POST'])
def resend_task_notifications(task_id):
    """只补发通知（邮件/飞书），不重跑任务、不新增笔记。"""
    data = request.get_json(silent=True) or {}
    channels = data.get('channels')
    if not isinstance(channels, list) or not channels:
        channels = ['email', 'feishu']
    try:
        results, err = sched.resend_notifications(task_id, channels)
        if err:
            return jsonify({'status': 'error', 'error': err}), 404
        ok_all = all(r.get('ok') for r in results.values()) if results else False
        return jsonify({'status': 'success' if ok_all else 'partial',
                        'data': {'results': results}})
    except Exception as e:
        return jsonify({'status': 'error', 'error': str(e)}), 500


@bp.route('/tasks/<task_id>/toggle', methods=['POST'])
def toggle_task(task_id):
    """启用/禁用任务"""
    try:
        task = sched.get_task(task_id)
        if not task:
            return jsonify({'status': 'error', 'error': '任务不存在'}), 404
        new_enabled = not task.get('enabled', True)
        task = sched.update_task(task_id, enabled=new_enabled)
        return jsonify({'status': 'success', 'data': {'task': task, 'enabled': new_enabled}})
    except Exception as e:
        return jsonify({'status': 'error', 'error': str(e)}), 200


@bp.route('/logs', methods=['GET'])
def get_logs():
    """获取执行日志"""
    try:
        task_id = request.args.get('task_id')
        limit = int(request.args.get('limit', 20))
        logs = sched.get_task_logs(task_id=task_id, limit=limit)
        return jsonify({'status': 'success', 'data': {'logs': logs}})
    except Exception as e:
        return jsonify({'status': 'error', 'error': str(e)}), 200


@bp.route('/stats', methods=['GET'])
def get_stats():
    """获取执行统计数据（折线图用）"""
    try:
        days = int(request.args.get('days', 30))
        stats = sched.get_execution_stats(days=days)
        return jsonify({'status': 'success', 'data': stats})
    except Exception as e:
        return jsonify({'status': 'error', 'error': str(e)}), 200


@bp.route('/health', methods=['GET'])
def get_health():
    """任务健康看板：成功率、连续失败、最近产物时间、数据新鲜度"""
    try:
        health = sched.get_task_health()
        return jsonify({'status': 'success', 'data': health})
    except Exception as e:
        return jsonify({'status': 'error', 'error': str(e)}), 200
