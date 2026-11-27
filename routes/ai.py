"""
v8.0 AI 原生 - AI API 路由
提供 AI 对话、配置管理、自然语言查询等功能
"""
import os
import json
import time
import uuid
import logging
import threading
from flask import Blueprint, request, jsonify, session, Response, stream_with_context

from db import ai as ai_db
from services.ai import create_ai_service, get_ai_service, reset_ai_service, is_ai_configured
from services.ai.base import ChatMessage, AIError
from services.ai.prompts import get_prompt, render_prompt
from services.ai import nl2sql
from services.ai import agent as ai_agent_service
from db import agent as agent_db
from db import report as report_db
from services.ai import report_generator, report_pusher
from services.ai import data_pipeline
from db import pipeline as pipeline_db
from services import agent_trace
from services.pa_common import localize_result

logger = logging.getLogger(__name__)

bp = Blueprint('ai_native', __name__, url_prefix='/api/ai')


def _get_current_user():
    """获取当前用户"""
    user_id = session.get('user_id')
    if not user_id:
        return None
    return user_id


def _require_login():
    """要求登录"""
    user_id = _get_current_user()
    if not user_id:
        return None, (jsonify({'status': 'error', 'error': '未登录'}), 401)
    return user_id, None


def _get_user_ai_config(user_id):
    """获取用户的 AI 配置并创建服务"""
    config = ai_db.get_ai_config(user_id)
    if not config or not config.get('api_key'):
        # 兼容旧版设置页：配置写在 user_preferences.ai_config（或环境变量）
        try:
            import ai_utils
            legacy = ai_utils.get_ai_config(user_id) or {}
            if legacy.get('enabled'):
                config = {
                    'provider': legacy.get('provider') or 'openai',
                    'api_key': legacy.get('api_key', ''),
                    'base_url': legacy.get('base_url', ''),
                    'model': legacy.get('model', ''),
                    'temperature': legacy.get('temperature', 0.7),
                    'max_tokens': legacy.get('max_tokens', 2000),
                }
        except Exception as e:
            logger.error(f'读取旧版 AI 配置失败: {e}')
    if not config or not config.get('api_key'):
        return None, (jsonify({'status': 'error', 'error': 'AI 未配置，请先在设置中配置 API Key'}), 400)

    service_config = {
        'provider': config.get('provider', 'openai'),
        'api_key': config.get('api_key', ''),
        'base_url': config.get('base_url', ''),
        'model': config.get('model', 'gpt-3.5-turbo'),
        'temperature': config.get('temperature', 0.7),
        'max_tokens': config.get('max_tokens', 2000),
    }
    service = create_ai_service(service_config)
    return service, None


# ==================== AI 配置 ====================

@bp.route('/config', methods=['GET'])
def get_config():
    """获取 AI 配置"""
    user_id, err = _require_login()
    if err:
        return err

    configs = ai_db.list_ai_configs(user_id)
    active = ai_db.get_ai_config(user_id)
    source = 'ai_configs'
    if not active:
        # 旧版设置页写入的配置也应当被视为「已配置」
        try:
            import ai_utils
            legacy = ai_utils.get_ai_config(user_id) or {}
            if legacy.get('enabled'):
                active = {
                    'provider': legacy.get('provider') or 'openai',
                    'base_url': legacy.get('base_url', ''),
                    'model': legacy.get('model', ''),
                    'is_active': 1,
                }
                source = 'user_preferences'
        except Exception as e:
            logger.debug('忽略异常: %s', e)
    # 不返回 api_key
    for c in configs:
        c.pop('api_key', None)
    if active:
        active.pop('api_key', None)

    return jsonify({
        'status': 'success',
        'configs': configs,
        'active': active,
        'config_source': source,
        'is_configured': active is not None,
    })


@bp.route('/config', methods=['POST'])
def save_config():
    """保存 AI 配置"""
    user_id, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    provider = data.get('provider', 'openai')
    api_key = data.get('api_key', '').strip()
    base_url = data.get('base_url', '').strip()
    model = data.get('model', 'gpt-3.5-turbo')
    temperature = float(data.get('temperature', 0.7))
    max_tokens = int(data.get('max_tokens', 2000))

    if not api_key and provider != 'ollama':
        return jsonify({'status': 'error', 'error': 'API Key 不能为空'}), 400

    # 简单的 API Key 加密（base64，生产环境建议用 AES）
    import base64
    encrypted_key = base64.b64encode(api_key.encode()).decode() if api_key else ''

    success = ai_db.save_ai_config(
        user_id=user_id,
        provider=provider,
        api_key=encrypted_key,
        base_url=base_url,
        model=model,
        temperature=temperature,
        max_tokens=max_tokens,
    )

    if success:
        reset_ai_service()
        return jsonify({'status': 'success', 'message': '配置已保存'})
    else:
        return jsonify({'status': 'error', 'error': '保存失败'}), 500


@bp.route('/config/test', methods=['POST'])
def test_config():
    """测试 AI 配置是否可用"""
    user_id, err = _require_login()
    if err:
        return err

    service, err = _get_user_ai_config(user_id)
    if err:
        return err

    try:
        response = service.chat([
            ChatMessage(role='system', content='你是一个测试助手'),
            ChatMessage(role='user', content='请回复"连接成功"'),
        ], max_tokens=20)
        return jsonify({
            'status': 'success',
            'message': '连接成功',
            'response': response.content,
            'latency_ms': response.latency_ms,
        })
    except AIError as e:
        return jsonify({'status': 'error', 'error': str(e), 'code': e.code}), 400
    except Exception as e:
        logger.error(f"AI 测试失败: {e}")
        return jsonify({'status': 'error', 'error': f'测试失败: {str(e)}'}), 500


# ==================== AI 对话 ====================

@bp.route('/chat', methods=['POST'])
def chat():
    """AI 对话（非流式）"""
    user_id, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    message = data.get('message', '').strip()
    session_id = data.get('session_id') or str(uuid.uuid4())
    system_prompt = data.get('system_prompt', '')

    if not message:
        return jsonify({'status': 'error', 'error': '消息不能为空'}), 400

    service, err = _get_user_ai_config(user_id)
    if err:
        return err

    try:
        # 构建消息列表
        messages = []
        if system_prompt:
            messages.append(ChatMessage(role='system', content=system_prompt))
        else:
            default_system = render_prompt('default', 'system')
            messages.append(ChatMessage(role='system', content=default_system))

        # 获取历史消息
        history = ai_db.get_ai_conversation(user_id, session_id, limit=20)
        for msg in history:
            messages.append(ChatMessage(role=msg['role'], content=msg['content']))

        # 添加当前消息
        messages.append(ChatMessage(role='user', content=message))

        # 保存用户消息
        ai_db.save_ai_message(user_id, session_id, 'user', message)

        # 调用 AI
        response = service.chat(messages)

        # 保存 AI 回复
        ai_db.save_ai_message(
            user_id, session_id, 'assistant',
            response.content, response.tokens_used, response.model
        )

        return jsonify({
            'status': 'success',
            'response': response.content,
            'session_id': session_id,
            'tokens_used': response.tokens_used,
            'latency_ms': response.latency_ms,
        })
    except AIError as e:
        return jsonify({'status': 'error', 'error': str(e), 'code': e.code}), 400
    except Exception as e:
        logger.error(f"AI 对话失败: {e}")
        return jsonify({'status': 'error', 'error': f'对话失败: {str(e)}'}), 500


@bp.route('/chat/stream', methods=['POST'])
def chat_stream():
    """AI 对话（流式输出）"""
    user_id, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    message = data.get('message', '').strip()
    session_id = data.get('session_id') or str(uuid.uuid4())
    system_prompt = data.get('system_prompt', '')

    if not message:
        return jsonify({'status': 'error', 'error': '消息不能为空'}), 400

    service, err = _get_user_ai_config(user_id)
    if err:
        return err

    # 保存用户消息
    ai_db.save_ai_message(user_id, session_id, 'user', message)

    # 构建消息
    messages = []
    if system_prompt:
        messages.append(ChatMessage(role='system', content=system_prompt))
    else:
        default_system = render_prompt('default', 'system')
        messages.append(ChatMessage(role='system', content=default_system))

    history = ai_db.get_ai_conversation(user_id, session_id, limit=20)
    for msg in history:
        messages.append(ChatMessage(role=msg['role'], content=msg['content']))
    messages.append(ChatMessage(role='user', content=message))

    def generate():
        full_content = ''
        try:
            for chunk in service.chat_stream(messages):
                full_content += chunk
                yield f"data: {json.dumps({'content': chunk})}\n\n"
            # 保存完整回复
            ai_db.save_ai_message(user_id, session_id, 'assistant', full_content)
            yield f"data: {json.dumps({'done': True, 'session_id': session_id})}\n\n"
        except AIError as e:
            yield f"data: {json.dumps({'error': str(e)})}\n\n"
        except Exception as e:
            logger.error(f"流式对话失败: {e}")
            yield f"data: {json.dumps({'error': str(e)})}\n\n"

    return Response(
        stream_with_context(generate()),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'X-Accel-Buffering': 'no',
        }
    )


# ==================== 对话历史 ====================

@bp.route('/conversations', methods=['GET'])
def list_conversations():
    """列出会话列表"""
    user_id, err = _require_login()
    if err:
        return err

    sessions = ai_db.list_ai_sessions(user_id)
    return jsonify({'status': 'success', 'sessions': sessions})


@bp.route('/conversations/<session_id>', methods=['GET'])
def get_conversation(session_id):
    """获取某个会话的历史"""
    user_id, err = _require_login()
    if err:
        return err

    messages = ai_db.get_ai_conversation(user_id, session_id)
    return jsonify({'status': 'success', 'messages': messages, 'session_id': session_id})


@bp.route('/conversations/<session_id>', methods=['DELETE'])
def delete_conversation(session_id):
    """删除会话"""
    user_id, err = _require_login()
    if err:
        return err

    count = ai_db.delete_ai_conversation(user_id, session_id)
    return jsonify({'status': 'success', 'deleted': count})


# ==================== 使用统计 ====================

@bp.route('/usage', methods=['GET'])
def get_usage():
    """获取 AI 使用统计"""
    user_id, err = _require_login()
    if err:
        return err

    days = int(request.args.get('days', 30))
    stats = ai_db.get_ai_usage_stats(user_id, days)
    return jsonify({'status': 'success', 'stats': stats, 'days': days})


# ==================== AI 报告 ====================

@bp.route('/reports', methods=['GET'])
def list_reports():
    """列出 AI 报告"""
    user_id, err = _require_login()
    if err:
        return err

    report_type = request.args.get('type')
    reports = ai_db.list_ai_reports(user_id, report_type)
    return jsonify({'status': 'success', 'reports': reports})


@bp.route('/reports/<int:report_id>', methods=['GET'])
def get_report(report_id):
    """获取 AI 报告详情"""
    user_id, err = _require_login()
    if err:
        return err

    report = ai_db.get_ai_report(report_id)
    if not report or report['user_id'] != user_id:
        return jsonify({'status': 'error', 'error': '报告不存在'}), 404
    return jsonify({'status': 'success', 'report': report})


@bp.route('/reports/<int:report_id>', methods=['DELETE'])
def delete_report(report_id):
    """删除 AI 报告"""
    user_id, err = _require_login()
    if err:
        return err

    success = ai_db.delete_ai_report(user_id, report_id)
    if success:
        return jsonify({'status': 'success'})
    else:
        return jsonify({'status': 'error', 'error': '删除失败'}), 400


# ==================== 自然语言查询 (NL2SQL) ====================

@bp.route('/query/schema', methods=['GET'])
def get_query_schema():
    """获取可查询的表结构"""
    user_id, err = _require_login()
    if err:
        return err

    from services.ai.nl2sql import QUERYABLE_TABLES
    tables = []
    for name, info in QUERYABLE_TABLES.items():
        tables.append({
            'name': name,
            'description': info['description'],
            'columns': list(info['columns'].keys()),
        })
    return jsonify({'status': 'success', 'tables': tables})


@bp.route('/query', methods=['POST'])
def natural_language_query():
    """自然语言查询数据"""
    user_id, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    question = data.get('question', '').strip()

    if not question:
        return jsonify({'status': 'error', 'error': '问题不能为空'}), 400

    service, err = _get_user_ai_config(user_id)
    if err:
        return err

    try:
        # 判断是否管理员
        from db import get_user_by_id
        user = get_user_by_id(user_id)
        is_admin = bool(user and user.get('is_admin'))

        # 执行 NL2SQL 查询
        result = nl2sql.query(question, service, user_id, is_admin)

        # 保存到对话历史
        session_id = data.get('session_id') or 'nl2sql_' + str(int(time.time()))
        ai_db.save_ai_message(user_id, session_id, 'user', question)
        ai_db.save_ai_message(
            user_id, session_id, 'assistant',
            result['explanation'], 0, service.model
        )

        return jsonify({
            'status': 'success',
            'question': result['question'],
            'sql': result['sql'],
            'columns': result['columns'],
            'rows': result['rows'],
            'row_count': result['row_count'],
            'explanation': result['explanation'],
            'latency_ms': result['latency_ms'],
        })
    except ValueError as e:
        return jsonify({'status': 'error', 'error': str(e)}), 400
    except AIError as e:
        return jsonify({'status': 'error', 'error': str(e), 'code': e.code}), 400
    except Exception as e:
        logger.error(f'NL2SQL 查询失败: {e}')
        return jsonify({'status': 'error', 'error': f'查询失败: {str(e)}'}), 500


# ==================== v8.0 AI Agent 自动分析 ====================

@bp.route('/agent/config', methods=['GET'])
def get_agent_config():
    """获取 Agent 配置"""
    user_id, err = _require_login()
    if err:
        return err

    name = request.args.get('name', 'default')
    config = agent_db.get_agent_config(user_id, name)
    if not config:
        # 返回默认配置
        config = {
            'user_id': user_id,
            'name': name,
            'enabled': 0,
            'schedule_type': 'daily',
            'schedule_time': '09:00',
            'monitor_metrics': ['unresolved_bugs', 'critical_bugs', 'new_today'],
            'alert_threshold': {'critical_bugs': 5, 'new_today': 10, 'unresolved_bugs': 50},
            'auto_report': 1,
            'alert_enabled': 1,
            'data_sources': [],
        }
    return jsonify({'status': 'success', 'config': config})


@bp.route('/agent/config', methods=['POST'])
def save_agent_config():
    """保存 Agent 配置"""
    user_id, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    name = data.get('name', 'default')

    config_id = agent_db.save_agent_config(user_id, name, data)

    # 如果启用了，计算下次运行时间
    if data.get('enabled'):
        config = agent_db.get_agent_config(user_id, name)
        if config:
            scheduler = ai_agent_service.get_agent_scheduler()
            next_run = scheduler._calculate_next_run(config)
            agent_db.update_agent_run_time(config_id, 0, next_run)

    return jsonify({'status': 'success', 'config_id': config_id})


@bp.route('/agent/run', methods=['POST'])
def run_agent_manually():
    """手动触发 Agent 运行"""
    user_id, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    name = data.get('name', 'default')

    config = agent_db.get_agent_config(user_id, name)
    if not config:
        return jsonify({'status': 'error', 'error': 'Agent 配置不存在'}), 404

    # 创建运行记录
    run_id = agent_db.create_agent_run(user_id, config['id'], 'manual')

    try:
        # 获取 AI 服务
        service = None
        try:
            service, _ = _get_user_ai_config(user_id)
        except Exception:
            pass

        # 执行分析
        result = ai_agent_service.run_agent_analysis(user_id, config, service)

        # 更新运行记录
        agent_db.update_agent_run(
            run_id=run_id,
            status='completed' if result['status'] == 'success' else result['status'],
            metrics_summary=result.get('metrics', {}),
            anomalies=result.get('anomalies', []),
            report_id=result.get('report_id', 0),
        )

        return jsonify({
            'status': 'success',
            'run_id': run_id,
            'result': result,
        })
    except Exception as e:
        logger.error(f'Agent 手动运行失败: {e}')
        agent_db.update_agent_run(run_id, 'failed', error_message=str(e))
        return jsonify({'status': 'error', 'error': str(e)}), 500


@bp.route('/agent/runs', methods=['GET'])
def list_agent_runs():
    """获取 Agent 运行历史"""
    user_id, err = _require_login()
    if err:
        return err

    limit = int(request.args.get('limit', 20))
    runs = agent_db.list_agent_runs(user_id, limit)
    return jsonify({'status': 'success', 'runs': runs})


@bp.route('/agent/alerts', methods=['GET'])
def list_agent_alerts():
    """获取告警列表"""
    user_id, err = _require_login()
    if err:
        return err

    only_unread = request.args.get('unread', '0') == '1'
    limit = int(request.args.get('limit', 50))
    alerts = agent_db.list_alerts(user_id, only_unread, limit)
    unread_count = agent_db.get_unread_alert_count(user_id)
    return jsonify({'status': 'success', 'alerts': alerts, 'unread_count': unread_count})


@bp.route('/agent/alerts/<int:alert_id>/read', methods=['POST'])
def mark_alert_read(alert_id):
    """标记告警已读"""
    user_id, err = _require_login()
    if err:
        return err

    success = agent_db.mark_alert_read(user_id, alert_id)
    return jsonify({'status': 'success' if success else 'error'})


@bp.route('/agent/alerts/read-all', methods=['POST'])
def mark_all_alerts_read():
    """标记所有告警已读"""
    user_id, err = _require_login()
    if err:
        return err

    count = agent_db.mark_all_alerts_read(user_id)
    return jsonify({'status': 'success', 'marked_count': count})


@bp.route('/agent/alerts/<int:alert_id>/resolve', methods=['POST'])
def resolve_alert(alert_id):
    """解决告警"""
    user_id, err = _require_login()
    if err:
        return err

    success = agent_db.resolve_alert(user_id, alert_id)
    return jsonify({'status': 'success' if success else 'error'})


@bp.route('/agent/status', methods=['GET'])
def get_agent_status():
    """获取 Agent 运行状态"""
    user_id, err = _require_login()
    if err:
        return err

    config = agent_db.get_agent_config(user_id)
    recent_runs = agent_db.list_agent_runs(user_id, limit=5)
    unread_count = agent_db.get_unread_alert_count(user_id)

    scheduler = ai_agent_service.get_agent_scheduler()

    return jsonify({
        'status': 'success',
        'enabled': bool(config and config.get('enabled')),
        'scheduler_running': scheduler.running,
        'last_run_at': config.get('last_run_at', 0) if config else 0,
        'next_run_at': config.get('next_run_at', 0) if config else 0,
        'recent_runs': recent_runs,
        'unread_alerts': unread_count,
    })


# ==================== v8.0 智能报告生成与推送 ====================

@bp.route('/report/templates', methods=['GET'])
def list_report_templates():
    """列出报告模板"""
    user_id, err = _require_login()
    if err:
        return err

    templates = report_db.list_report_templates(user_id)
    # 加上内置模板
    builtin = []
    for t_type, t_data in report_generator.BUILTIN_TEMPLATES.items():
        builtin.append({
            'id': 0,
            'name': t_data['name'],
            'template_type': t_type,
            'is_builtin': True,
            'title_format': t_data['title_format'],
            'include_metrics': t_data['include_metrics'],
        })
    return jsonify({'status': 'success', 'templates': templates, 'builtin_templates': builtin})


@bp.route('/report/templates', methods=['POST'])
def save_report_template():
    """保存报告模板"""
    user_id, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    template_id = report_db.save_report_template(user_id, data)
    return jsonify({'status': 'success', 'template_id': template_id})


@bp.route('/report/templates/<int:template_id>', methods=['DELETE'])
def delete_report_template(template_id):
    """删除报告模板"""
    user_id, err = _require_login()
    if err:
        return err

    success = report_db.delete_report_template(user_id, template_id)
    return jsonify({'status': 'success' if success else 'error'})


@bp.route('/report/generate', methods=['POST'])
def generate_report():
    """生成报告（预览）"""
    user_id, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    issues = data.get('issues', [])
    daily_data = data.get('daily_data', [])
    template_type = data.get('template_type', 'daily')

    if not issues:
        return jsonify({'status': 'error', 'error': '缺少问题数据'}), 400

    template = report_generator.get_builtin_template(template_type)
    if data.get('template_id'):
        custom = report_db.get_report_template(data['template_id'])
        if custom:
            template = custom

    service = None
    try:
        service, _ = _get_user_ai_config(user_id)
    except Exception:
        pass

    report = report_generator.generate_report(issues, daily_data, template, service)
    return jsonify({'status': 'success', 'report': report})


@bp.route('/report/schedules', methods=['GET'])
def list_report_schedules():
    """列出推送计划"""
    user_id, err = _require_login()
    if err:
        return err

    schedules = report_db.list_report_schedules(user_id)
    return jsonify({'status': 'success', 'schedules': schedules})


@bp.route('/report/schedules', methods=['POST'])
def save_report_schedule():
    """保存推送计划"""
    user_id, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    schedule_id = report_db.save_report_schedule(user_id, data)

    # 如果启用了，计算下次发送时间
    if data.get('enabled'):
        schedule = report_db.get_report_schedule(schedule_id)
        if schedule:
            next_send = report_pusher.calculate_next_send_time(schedule)
            report_db.update_schedule_send_time(schedule_id, 0, next_send)

    return jsonify({'status': 'success', 'schedule_id': schedule_id})


@bp.route('/report/schedules/<int:schedule_id>', methods=['DELETE'])
def delete_report_schedule(schedule_id):
    """删除推送计划"""
    user_id, err = _require_login()
    if err:
        return err

    success = report_db.delete_report_schedule(user_id, schedule_id)
    return jsonify({'status': 'success' if success else 'error'})


@bp.route('/report/schedules/<int:schedule_id>/run', methods=['POST'])
def run_report_schedule(schedule_id):
    """手动触发推送"""
    user_id, err = _require_login()
    if err:
        return err

    schedule = report_db.get_report_schedule(schedule_id)
    if not schedule or schedule['user_id'] != user_id:
        return jsonify({'status': 'error', 'error': '推送计划不存在'}), 404

    # 收集数据
    from db import user_data as user_data_db
    issues, daily_data = [], []
    try:
        records = user_data_db.list_user_data(user_id, data_type='cr_analysis', limit=1)
        if not records:
            records = user_data_db.list_user_data(user_id, limit=5)
        for record in records:
            content = record.get('content', '')
            if content:
                try:
                    data = json.loads(content) if isinstance(content, str) else content
                    issues = data.get('issues') or data.get('bugs') or data.get('rows') or []
                    daily_data = data.get('dailyTrend') or data.get('daily_data') or []
                    if issues:
                        break
                except Exception:
                    continue
    except Exception:
        pass

    if not issues:
        return jsonify({'status': 'error', 'error': '没有可分析的 CR 数据，请先上传 CR 数据'}), 400

    # 获取模板
    template = None
    if schedule.get('template_id'):
        template = report_db.get_report_template(schedule['template_id'])

    # 获取 AI 服务
    service = None
    try:
        service, _ = _get_user_ai_config(user_id)
    except Exception:
        pass

    # 获取 SMTP 配置
    from db import get_config
    smtp_config = get_config('smtp_mail_config') or {}

    # 生成并推送
    result = report_pusher.generate_and_push_report(
        user_id=user_id,
        schedule=schedule,
        issues=issues,
        daily_data=daily_data,
        template=template,
        ai_service=service,
        smtp_config=smtp_config,
    )

    return jsonify(result)


@bp.route('/report/logs', methods=['GET'])
def list_report_logs():
    """列出推送日志"""
    user_id, err = _require_login()
    if err:
        return err

    limit = int(request.args.get('limit', 20))
    logs = report_db.list_push_logs(user_id, limit)
    return jsonify({'status': 'success', 'logs': logs})


# ==================== v8.0 跨工具数据联动 ====================

@bp.route('/pipeline/list', methods=['GET'])
def list_pipelines():
    """获取可用的工作流列表"""
    pipelines = data_pipeline.get_available_pipelines()
    return jsonify({'status': 'success', 'pipelines': pipelines})


@bp.route('/pipeline/push', methods=['POST'])
def push_to_pipeline():
    """推送数据到工作流管道"""
    user_id, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    pipeline_key = data.get('pipeline_key', '')
    pipeline_data = data.get('data', {})
    title = data.get('title', '')
    metadata = data.get('metadata', {})

    if not pipeline_key:
        return jsonify({'status': 'error', 'error': '缺少 pipeline_key'}), 400

    if not pipeline_data:
        return jsonify({'status': 'error', 'error': '缺少数据'}), 400

    result = data_pipeline.push_to_pipeline(
        user_id=user_id,
        pipeline_key=pipeline_key,
        data=pipeline_data,
        title=title,
        metadata=metadata,
    )
    return jsonify(result)


@bp.route('/pipeline/consume', methods=['POST'])
def consume_pipeline():
    """消费流转数据（目标工具调用）"""
    user_id, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    target_tool = data.get('target_tool', '')

    if not target_tool:
        return jsonify({'status': 'error', 'error': '缺少 target_tool'}), 400

    data_list = data_pipeline.consume_pipeline_data(user_id, target_tool)
    return jsonify({'status': 'success', 'data': data_list, 'count': len(data_list)})


@bp.route('/pipeline/peek', methods=['GET'])
def peek_pipeline():
    """查看待消费的流转数据（不标记）"""
    user_id, err = _require_login()
    if err:
        return err

    target_tool = request.args.get('target_tool', '')
    if not target_tool:
        return jsonify({'status': 'error', 'error': '缺少 target_tool'}), 400

    data_list = data_pipeline.peek_pipeline_data(user_id, target_tool)
    return jsonify({'status': 'success', 'data': data_list, 'count': len(data_list)})


@bp.route('/pipeline/history', methods=['GET'])
def pipeline_history():
    """获取流转历史"""
    user_id, err = _require_login()
    if err:
        return err

    limit = int(request.args.get('limit', 20))
    history = pipeline_db.list_pipeline_history(user_id, limit)
    return jsonify({'status': 'success', 'history': history})


@bp.route('/pipeline/<int:pipeline_id>/status', methods=['POST'])
def update_pipeline_status(pipeline_id):
    """更新流转状态"""
    user_id, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    status = data.get('status', 'consumed')

    success = pipeline_db.update_pipeline_status(pipeline_id, status)
    return jsonify({'status': 'success' if success else 'error'})


@bp.route('/pipeline/full-workflow', methods=['POST'])
def execute_full_workflow():
    """执行完整工作流：CR → 趋势 → 邮件 → 任务"""
    user_id, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    cr_data = data.get('cr_data', {})
    trend_image = data.get('trend_image')

    if not cr_data:
        return jsonify({'status': 'error', 'error': '缺少 CR 数据'}), 400

    result = data_pipeline.execute_full_workflow(
        user_id=user_id,
        cr_data=cr_data,
        trend_image=trend_image,
    )
    return jsonify(result)


# ==================== 对话式 Agent 2.0 ====================

# 工具 id 只用于调度与日志，界面上给人看的是动作本身。
# 新增工具时在这里补一条；缺失时前端回退到 category 的中文名，不会再露出 snake_case。
TOOL_DISPLAY_NAMES = {
    'query_project_status': '查项目状态',
    'list_projects': '列出项目',
    'query_module_status': '查模块状态',
    'query_unresolved_bc': '查未解决 BC',
    'search_by_label': '按标签查问题',
    'analyze_cr_trend': '分析 CR 趋势',
    'assess_project_risk': '评估项目风险',
    'generate_report': '生成报告',
    'generate_weekly_report': '生成周报',
    'create_cr': '建 CR',
    'analyze_image': '识别图片',
    'knowledge_search': '检索知识库',
    'search_notes': '搜索笔记',
    'create_note': '新建笔记',
    'send_email': '发邮件',
    'send_feishu_notification': '发飞书通知',
    'get_system_status': '查系统状态',
}

TOOL_CATEGORY_NAMES = {
    'project': '项目',
    'analysis': '分析',
    'report': '报告',
    'knowledge': '知识库',
    'notes': '笔记',
    'communication': '沟通',
    'notification': '通知',
    'system': '系统',
    'general': '通用',
}


@bp.route('/agent/tools', methods=['GET'])
def list_agent_tools():
    """获取所有可用的Agent工具"""
    from services.agent_engine import tool_registry
    tools = tool_registry.list_tools()
    return jsonify({
        'status': 'ok',
        'tools': [{
            'name': t.name,
            'display_name': TOOL_DISPLAY_NAMES.get(t.name) or TOOL_CATEGORY_NAMES.get(t.category, '工具'),
            'description': t.description,
            'category': t.category,
        } for t in tools]
    })


@bp.route('/agent/history', methods=['GET'])
def get_agent_history():
    """获取Agent执行历史"""
    user_id, err = _require_login()
    if err:
        return err
    limit = request.args.get('limit', 20, type=int)
    from db import agent_v2
    executions = agent_v2.list_executions(user_id, limit=limit)
    return jsonify({'status': 'ok', 'executions': executions})


def _save_agent_image(ctx, image_b64, image_name=''):
    """解码图片 base64，写入临时文件，并注入 ctx.data（供 analyze_image 工具读取）"""
    import base64, tempfile, os
    raw = base64.b64decode(image_b64)
    ext = os.path.splitext(image_name or '')[1] or '.png'
    tmpdir = os.path.join(tempfile.gettempdir(), 'potential_agent_imgs')
    os.makedirs(tmpdir, exist_ok=True)
    path = os.path.join(tmpdir, 'img_%s%s' % (ctx.agent_id, ext))
    with open(path, 'wb') as f:
        f.write(raw)
    ctx.data['image_path'] = path
    ctx.data['image_data'] = image_b64


# 需确认步骤的暂停状态：execution_id -> {'event': threading.Event, 'confirmed': bool|None}
_CONFIRM_STATE = {}


def _format_confirm_details(tool_name, resolved_input):
    """把需确认工具的实际参数格式化为可读文本，供前端确认框展示"""
    if not resolved_input:
        return f'即将执行 {tool_name}，请确认是否继续'
    try:
        lines = [f'即将执行 {tool_name}，请核对以下参数：']
        for k, v in resolved_input.items():
            if v is None or str(v).strip() == '':
                continue
            if isinstance(v, list):
                if not v:
                    continue
                lines.append(f'• {k}:')
                for item in v:
                    lines.append(f'    - {item}')
            elif isinstance(v, dict):
                lines.append(f'• {k}: {str(v)[:400]}')
            else:
                lines.append(f'• {k}: {str(v)[:400]}')
        return '\n'.join(lines)
    except Exception:
        return f'即将执行 {tool_name}，请确认是否继续'


@bp.route('/agent/execute', methods=['POST'])
def execute_agent_task():
    """执行Agent任务（SSE流式输出）；支持附带图片（image_data=base64）→ 前置识图步骤"""
    user_id, err = _require_login()
    if err:
        return err

    task = request.form.get('task', '').strip()
    session_id = request.form.get('session_id', '')
    agent_role = request.form.get('agent_role', 'auto')  # auto, general, project_manager, cr_analyst, data_engineer, reporter, multi
    project_key_input = request.form.get('project_key', '').strip()
    recent_project_key = request.form.get('recent_project_key', '').strip()
    image_data = request.form.get('image_data', '')
    image_name = request.form.get('image_name', '')
    file_data = request.form.get('file_data', '')
    file_name = request.form.get('file_name', '')
    if not task:
        return jsonify({'status': 'error', 'error': '任务内容不能为空'}), 400

    # 解析@提及语法
    task, mentioned_agent = _parse_mention(task)

    # 如果有@提及，优先使用提及的Agent
    if mentioned_agent:
        agent_role = mentioned_agent

    # 智能调度：如果是auto模式，判断任务复杂度
    if agent_role == 'auto':
        agent_role = _smart_dispatch(task)

    # 如果是multi模式，调用多Agent协作
    if agent_role == 'multi':
        return _execute_multi_agent_task(user_id, task, session_id)

    from db import agent_v2
    from services.agent_engine import AgentEngine, ExecutionContext, tool_registry
    import uuid as _uuid

    # 创建执行记录
    execution_id = agent_v2.create_execution(user_id, task, agent_role=agent_role, session_id=session_id)
    if not session_id:
        session_id = f'sess_{_uuid.uuid4().hex[:12]}'

    def generate():
        try:
            # 初始化Agent引擎
            engine = AgentEngine()
            ctx = ExecutionContext(
                agent_id=f'agent_{user_id}',
                task=task
            )
            ctx.data['user_id'] = user_id
            ctx.data['execution_id'] = execution_id
            ctx.data['agent_role'] = agent_role
            ctx.data['recent_project_key'] = recent_project_key
            try:
                from services.pa_snapshot import resolve_project_context
                project_context = resolve_project_context(
                    task, explicit_key=project_key_input, recent_key=recent_project_key)
                ctx.data['project_candidates'] = project_context.get('candidates') or []
                if project_context.get('key'):
                    ctx.data['project_key'] = project_context['key']
            except Exception as _pe:
                logger.warning('项目上下文解析失败: %s', _pe)

            # 附带图片：解码保存到临时文件，注入上下文
            if image_data:
                try:
                    _save_agent_image(ctx, image_data, image_name)
                except Exception as _ie:
                    ctx.data['image_error'] = str(_ie)

            # 附带图片：预先识别（供规划器参考，避免 create_cr 等步骤缺标题）
            pre_ocr = ''
            if ctx.data.get('image_path'):
                try:
                    _ai_tool = tool_registry.get('analyze_image')
                    if _ai_tool:
                        _ai_res = _ai_tool.handler(AgentEngine._resolve_input({'image_path': '@attach'}, ctx), ctx)
                        pre_ocr = str(_ai_res.get('image_text') or _ai_res.get('recognized') or '')
                        ctx.data['image_text'] = pre_ocr
                        ctx.data['_image_pre_analyzed'] = True
                except Exception as _ae:
                    ctx.data['image_error'] = str(_ae)

            # 附带表格（xlsx / csv）：解析成文本注入上下文，供 create_plan 等工具使用
            sheet_text = ''
            if file_data:
                try:
                    import base64 as _b64
                    from routes.plans import parse_excel
                    raw = _b64.b64decode(file_data)
                    nodes, _info, _meta = parse_excel(raw, file_name or 'attachment.xlsx')
                    header = '节点 | 工期(周) | 日期 | 负责人 | 说明'
                    rows = [header] + [
                        f"{n['name']} | {n['duration']} | {n['date']} | {n['owner']} | {(n['note'] or '')[:60]}"
                        for n in nodes
                    ]
                    sheet_text = '\n'.join(rows)
                    ctx.data['sheet_text'] = sheet_text
                except Exception as _fe:
                    ctx.data['sheet_error'] = str(_fe)

            # 发送开始事件（包含Agent角色信息）
            role_names = {
                'general': '通用助手',
                'project_manager': '项目管理专家',
                'cr_analyst': 'CR分析专家',
                'data_engineer': '数据工程师',
                'reporter': '报告专家'
            }
            yield f"data: {json.dumps({'type': 'execution_started', 'execution_id': execution_id, 'session_id': session_id, 'agent_role': agent_role, 'agent_name': role_names.get(agent_role, '通用助手')})}\n\n"

            # 步骤1：规划任务（使用AI规划器）
            yield f"data: {json.dumps({'type': 'thinking', 'content': '正在分析任务需求，规划执行步骤...'})}\n\n"

            from services.ai_planner import get_planner
            planner = get_planner()

            # 获取可用工具列表
            tools_info = [{'name': t.name, 'description': t.description} for t in tool_registry.list_tools()]

            # 使用AI生成计划（带图时把识别结果拼进任务，让规划器能填出 create_cr 标题等）
            plan_task = task
            if pre_ocr:
                plan_task = task + '\n\n[用户附带图片，已识别出如下内容]\n' + pre_ocr + \
                    '\n（要做计划请调用 create_plan：节点名、工期、日期必须逐条照抄上面的真实内容，禁止使用「节点 1」这类占位名；不确定就直接把上面这段原文放进 text 参数）'
            if sheet_text:
                plan_task = plan_task + '\n\n[用户附带表格，已解析出如下节点数据]\n' + sheet_text + \
                    '\n（要做计划请调用 create_plan，nodes 必须逐条复制上面的节点名/工期/日期/负责人，禁止使用占位名；也可以把这段原文放进 text 参数让服务端解析）'
            plan = planner.generate_plan(plan_task, tools_info)
            steps = [
                {
                    'tool_name': s.tool_name,
                    'tool_input': s.tool_input,
                    'reasoning': s.reasoning,
                    'description': s.description,
                    'depends_on': s.depends_on
                }
                for s in plan.steps
            ]

            # 带图时，把 analyze_image 步骤强制前置，保证先识别图片
            if ctx.data.get('image_path') and not any((s.get('tool_name') or '') == 'analyze_image' for s in steps):
                steps.insert(0, {
                    'tool_name': 'analyze_image',
                    'tool_input': {'image_path': '@attach'},
                    'reasoning': '识别用户附带的图片',
                    'description': '识别图片',
                    'depends_on': []
                })

            yield f"data: {json.dumps({'type': 'plan_created', 'steps': steps, 'plan_summary': localize_result(plan.summary), 'is_ai_generated': plan.is_ai_generated}, ensure_ascii=False)}\n\n"

            # 更新执行记录
            agent_v2.update_execution(execution_id, status='executing', total_steps=len(steps), plan_summary=plan.summary)

            # 步骤2：执行每个步骤
            completed = 0
            # 从任务 + 当前项目上下文解析；没有上下文时不默认任何项目
            default_project_key = ctx.data.get('project_key') or _extract_project_key(
                task, explicit_key=project_key_input, recent_key=recent_project_key)
            for i, step in enumerate(steps):
                tool_name = (step.get('tool_name') or '').strip()
                reasoning = step.get('reasoning', '')
                tool_input = step.get('tool_input', {}) or {}

                # 防御：规划器理论上已净化，但兜底防止 tool_name 为空导致"工具 None 不存在"
                if not tool_name:
                    agent_v2.update_execution(execution_id, completed_steps=completed)
                    yield f"data: {json.dumps({'type': 'step_failed', 'step_index': i, 'tool_name': tool_name, 'error': '规划步骤未指定工具名（已跳过）'})}\n\n"
                    continue

                # 兜底：如果需要项目key的工具没有提供，自动补充
                tools_needing_project = ['query_project_status', 'analyze_cr_trend', 'query_unresolved_bc',
                                          'query_module_status', 'generate_report', 'generate_weekly_report',
                                          'assess_project_risk']
                if tool_name in tools_needing_project and not tool_input.get('project_key'):
                    tool_input['project_key'] = ctx.data.get('project_key') or default_project_key

                # 发送步骤开始事件
                yield f"data: {json.dumps({'type': 'step_started', 'step_index': i, 'tool_name': tool_name})}\n\n"

                # 创建步骤记录
                step_id = agent_v2.create_step(execution_id, i, tool_name, tool_input, reasoning)
                step_started_at = time.time()

                try:
                    # 查找并执行工具
                    tool = tool_registry.get(tool_name)
                    if tool:
                        # 解析工具输入（含 @image/@attach 占位符）+ create_cr 标题兜底
                        resolved_input = AgentEngine._resolve_input(tool_input, ctx)
                        if tool_name == 'create_cr' and not str(resolved_input.get('summary') or '').strip() and ctx.data.get('image_text'):
                            _txt = str(ctx.data['image_text']).strip()
                            _head = '\n'.join(l.strip() for l in _txt.splitlines() if l.strip())[:120]
                            if _head:
                                resolved_input['summary'] = _head

                        # 需要确认的工具：暂停等用户确认（展示实际参数）
                        if tool.requires_confirmation:
                            details = _format_confirm_details(tool_name, resolved_input)
                            yield f"data: {json.dumps({'type': 'needs_confirmation', 'step_index': i, 'tool_name': tool_name, 'details': details})}\n\n"
                            evt = threading.Event()
                            _CONFIRM_STATE[execution_id] = {'event': evt, 'confirmed': None}
                            evt.wait(timeout=180)
                            state = _CONFIRM_STATE.pop(execution_id, {})
                            confirmed = bool(state.get('confirmed'))
                            if not confirmed:
                                agent_v2.update_step(
                                    step_id, status='skipped', tool_output='用户未确认，已跳过',
                                    duration_ms=int((time.time() - step_started_at) * 1000),
                                    trace=agent_trace.trace_json(
                                        tool_name=tool_name, tool_input=resolved_input,
                                        tool_output='用户未确认，已跳过',
                                        started_at=step_started_at, skipped=True))
                                yield f"data: {json.dumps({'type': 'step_failed', 'step_index': i, 'tool_name': tool_name, 'error': '用户未确认，已跳过'})}\n\n"
                                continue

                        # 执行工具（已预识别的 analyze_image 直接复用结果）
                        if tool_name == 'analyze_image' and ctx.data.get('_image_pre_analyzed'):
                            result = ctx.data.get('image_text') or ''
                        else:
                            result = tool.handler(resolved_input, ctx)
                        agent_v2.update_step(
                            step_id, status='completed', tool_output=result,
                            duration_ms=int((time.time() - step_started_at) * 1000),
                            trace=agent_trace.trace_json(
                                tool_name=tool_name, tool_input=resolved_input,
                                tool_output=result, started_at=step_started_at))
                        completed += 1

                        # 发送步骤完成事件
                        yield f"data: {json.dumps({'type': 'step_completed', 'step_index': i, 'tool_name': tool_name, 'result': result})}\n\n"
                    else:
                        error_msg = f'工具 {tool_name} 不存在'
                        agent_v2.update_step(
                            step_id, status='failed', error_message=error_msg,
                            duration_ms=int((time.time() - step_started_at) * 1000),
                            trace=agent_trace.trace_json(
                                tool_name=tool_name, tool_input=tool_input,
                                started_at=step_started_at, error=error_msg))
                        yield f"data: {json.dumps({'type': 'step_failed', 'step_index': i, 'tool_name': tool_name, 'error': error_msg})}\n\n"
                except Exception as e:
                    error_msg = f'{type(e).__name__}: {str(e)}'
                    agent_v2.update_step(
                        step_id, status='failed', error_message=error_msg,
                        duration_ms=int((time.time() - step_started_at) * 1000),
                        trace=agent_trace.trace_json(
                            tool_name=tool_name, tool_input=tool_input,
                            started_at=step_started_at, error=error_msg))
                    yield f"data: {json.dumps({'type': 'step_failed', 'step_index': i, 'tool_name': tool_name, 'error': error_msg})}\n\n"

                agent_v2.update_execution(execution_id, completed_steps=completed)

            # 步骤3：生成最终结果
            final_result = ctx.data.get('last_report') or ctx.data.get('final_result') or {'message': '任务执行完成', 'completed_steps': completed, 'total_steps': len(steps)}
            # 对外只换独立项目 Key 为显示名；CR 号（EKSANTOS-9047）与反引号内 JQL 保留
            final_result = localize_result(final_result)

            yield f"data: {json.dumps({'type': 'final_result', 'result': final_result}, ensure_ascii=False)}\n\n"

            # 更新执行记录为完成
            agent_v2.update_execution(execution_id, status='completed', final_result=json.dumps(final_result, ensure_ascii=False) if isinstance(final_result, dict) else str(final_result))

            # 记录性能指标
            agent_v2.record_metric(user_id, execution_id, agent_role='general', success=1, total_steps=len(steps), tool_calls=completed)

            yield f"data: {json.dumps({'type': 'execution_completed', 'execution_id': execution_id})}\n\n"

        except Exception as e:
            import traceback
            error_detail = f'{type(e).__name__}: {str(e)}\n{traceback.format_exc()}'
            logger.error(f"Agent执行失败: {error_detail}")
            agent_v2.update_execution(execution_id, status='failed', error_message=str(e))
            agent_v2.record_metric(user_id, execution_id, agent_role='general', success=0, error_type=type(e).__name__)
            yield f"data: {json.dumps({'type': 'execution_failed', 'error': str(e)})}\n\n"

    return Response(stream_with_context(generate()), mimetype='text/event-stream', headers={
        'Cache-Control': 'no-cache',
        'X-Accel-Buffering': 'no',
        'Connection': 'keep-alive',
    })


def _extract_project_key(task, explicit_key='', recent_key=''):
    """从任务文本 + 当前项目上下文解析项目；无法确定时返回 None，不默认 EKSANTOS。"""
    from services.pa_snapshot import resolve_project_context
    result = resolve_project_context(task, explicit_key=explicit_key, recent_key=recent_key)
    return result.get('key') or None


def _parse_mention(task):
    """解析@提及语法，返回(清理后的任务, 提及的Agent角色)"""
    import re
    # Agent角色映射
    mention_mapping = {
        '项目管理专家': 'project_manager',
        'pm': 'project_manager',
        'CR分析专家': 'cr_analyst',
        'cr': 'cr_analyst',
        '数据工程师': 'data_engineer',
        '数据': 'data_engine',
        '报告专家': 'reporter',
        '报告': 'reporter',
        '通用助手': 'general',
        '通用': 'general',
        '多Agent': 'multi',
        '协调者': 'multi',
        '协作': 'multi'
    }

    mentioned_agent = None
    # 匹配 @xxx 模式
    pattern = r'@([^\s@]+)'
    matches = re.findall(pattern, task)

    for mention in matches:
        # 精确匹配
        if mention in mention_mapping:
            mentioned_agent = mention_mapping[mention]
            break
        # 模糊匹配
        for key, role in mention_mapping.items():
            if key in mention or mention in key:
                mentioned_agent = role
                break
        if mentioned_agent:
            break

    # 清理任务中的@提及
    cleaned_task = re.sub(pattern, '', task).strip()
    # 移除多余空格
    cleaned_task = re.sub(r'\s+', ' ', cleaned_task)

    return cleaned_task, mentioned_agent


def _smart_dispatch(task):
    """智能调度：根据任务复杂度决定使用哪个Agent"""
    task_lower = task.lower()

    # 复杂任务关键词（需要多Agent协作）
    complex_keywords = ['全面分析', '综合报告', '完整分析', '全部', '所有',
                        '深入分析', '端到端', '全流程', '多维度', '全方位']
    # 报告类任务
    report_keywords = ['报告', '周报', '日报', '总结', '汇报', '生成文档']
    # CR分析类任务
    cr_keywords = ['趋势', 'cr分析', '缺陷分析', '根因', '聚类', '统计']
    # 项目管理类任务
    pm_keywords = ['风险', '进度', '状态', '项目评估', '健康度', '里程碑']

    # 检查是否是复杂任务
    for kw in complex_keywords:
        if kw in task_lower:
            return 'multi'

    # 检查任务类型
    is_report = any(kw in task_lower for kw in report_keywords)
    is_cr = any(kw in task_lower for kw in cr_keywords)
    is_pm = any(kw in task_lower for kw in pm_keywords)

    # 如果同时涉及多个领域，使用多Agent协作
    domain_count = sum([is_report, is_cr, is_pm])
    if domain_count >= 2:
        return 'multi'

    # 单领域任务使用对应专家
    if is_report:
        return 'reporter'
    if is_cr:
        return 'cr_analyst'
    if is_pm:
        return 'project_manager'

    # 默认使用通用助手
    return 'general'


def _execute_multi_agent_task(user_id, task, session_id):
    """执行多Agent协作任务（SSE流式输出）"""
    from db import agent_v2
    from services.multi_agent import get_orchestrator
    import uuid as _uuid

    execution_id = agent_v2.create_execution(user_id, task, agent_role='multi', session_id=session_id)
    if not session_id:
        session_id = f'multi_{_uuid.uuid4().hex[:12]}'

    def generate():
        try:
            orchestrator = get_orchestrator()

            def on_event(event):
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

            # 发送开始事件
            yield f"data: {json.dumps({'type': 'execution_started', 'execution_id': execution_id, 'session_id': session_id, 'agent_role': 'multi', 'agent_name': '多Agent协作'})}\n\n"

            # 执行协作任务
            result = localize_result(orchestrator.execute_collaborative_task(task, on_event=on_event))

            # 更新执行记录
            agent_v2.update_execution(
                execution_id,
                status='completed' if result.get('success') else 'failed',
                final_result=json.dumps(result, ensure_ascii=False),
                total_steps=result.get('total_subtasks', 0),
                completed_steps=result.get('completed_subtasks', 0)
            )

            yield f"data: {json.dumps({'type': 'final_result', 'result': result}, ensure_ascii=False)}\n\n"
            yield f"data: {json.dumps({'type': 'execution_completed', 'execution_id': execution_id})}\n\n"

        except Exception as e:
            import traceback
            logger.error(f"多Agent协作失败: {traceback.format_exc()}")
            agent_v2.update_execution(execution_id, status='failed', error_message=str(e))
            yield f"data: {json.dumps({'type': 'execution_failed', 'error': str(e)}, ensure_ascii=False)}\n\n"

    return Response(stream_with_context(generate()), mimetype='text/event-stream', headers={
        'Cache-Control': 'no-cache',
        'X-Accel-Buffering': 'no',
    })


def _generate_simple_plan(task, ctx):
    """根据任务内容生成简单的执行计划（简化版，后续可接入AI规划）"""
    task_lower = task.lower()
    steps = []
    summary = ''

    # 项目状态查询相关
    if any(kw in task_lower for kw in ['项目状态', '检查项目', '项目情况', 'project status']):
        # 项目名从文本/上下文解析；解析不到就不生成“查 EKSANTOS”的假计划
        from services.pa_snapshot import resolve_project_context
        project_context = resolve_project_context(
            task,
            explicit_key=(ctx.data.get('project_key') if ctx else '') or '',
            recent_key=(ctx.data.get('recent_project_key') if ctx else '') or '',
        )
        project_key = project_context.get('key')
        if not project_key:
            return {'steps': [], 'summary': '未指定项目；请说明要检查 Santos、Pasha 还是其他项目。'}
        steps.append({
            'tool_name': 'query_project_status',
            'tool_input': {'project_key': project_key},
            'reasoning': f'查询{project_key}项目的当前状态数据'
        })
        summary = f'查询{project_key}项目状态'

        # 如果需要生成报告
        if any(kw in task_lower for kw in ['报告', 'report', '生成']):
            steps.append({
                'tool_name': 'generate_report',
                'tool_input': {},
                'reasoning': '基于项目状态数据生成Markdown格式报告'
            })
            summary += '并生成状态报告'

        # 如果需要风险评估
        if any(kw in task_lower for kw in ['风险', 'risk', '评估']):
            steps.append({
                'tool_name': 'assess_project_risk',
                'tool_input': {},
                'reasoning': '综合评估项目风险等级和风险因素'
            })
            summary += '，评估项目风险'

    # CR趋势分析
    elif any(kw in task_lower for kw in ['趋势', 'trend', '分析cr']):
        steps.append({
            'tool_name': 'query_project_status',
            'tool_input': {'project_key': 'AUTO_DETECT'},
            'reasoning': '先获取项目状态数据'
        })
        steps.append({
            'tool_name': 'analyze_cr_trend',
            'tool_input': {},
            'reasoning': '分析CR数量的趋势变化'
        })
        summary = '分析CR趋势变化'

    # 列出所有项目
    elif any(kw in task_lower for kw in ['所有项目', '列出项目', '项目列表', 'all projects']):
        steps.append({
            'tool_name': 'list_projects',
            'tool_input': {},
            'reasoning': '列出所有已同步的项目'
        })
        summary = '列出所有已同步项目'

    # 知识库搜索
    elif any(kw in task_lower for kw in ['知识库', '搜索', 'knowledge', 'search']):
        query = task.replace('搜索', '').replace('知识库', '').strip() or '项目状态'
        steps.append({
            'tool_name': 'knowledge_search',
            'tool_input': {'query': query},
            'reasoning': f'在知识库中搜索"{query}"相关内容'
        })
        summary = f'知识库搜索：{query}'

    # 默认：查询项目状态
    else:
        steps.append({
            'tool_name': 'query_project_status',
            'tool_input': {'project_key': 'AUTO_DETECT'},
            'reasoning': '查询项目状态数据'
        })
        steps.append({
            'tool_name': 'assess_project_risk',
            'tool_input': {},
            'reasoning': '评估项目风险等级'
        })
        summary = '查询项目状态并评估风险'

    return {'steps': steps, 'summary': summary}


@bp.route('/agent/confirm', methods=['POST'])
def confirm_agent_step():
    """确认Agent步骤执行：把确认结果通知给正在等待的SSE执行"""
    user_id, err = _require_login()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    execution_id = data.get('execution_id')
    step_index = data.get('step_index')
    confirmed = data.get('confirmed', False)
    state = _CONFIRM_STATE.get(execution_id)
    if state:
        state['confirmed'] = bool(confirmed)
        state['event'].set()
    return jsonify({'status': 'ok', 'confirmed': confirmed, 'execution_id': execution_id, 'step_index': step_index})


# ==================== 多Agent协作系统 ====================

@bp.route('/multi-agent/status', methods=['GET'])
def get_multi_agent_status():
    """获取所有Agent状态"""
    from services.multi_agent import get_orchestrator
    orchestrator = get_orchestrator()
    return jsonify({'status': 'ok', 'agents': orchestrator.get_agent_status()})


@bp.route('/multi-agent/execute', methods=['POST'])
def execute_multi_agent_task():
    """执行多Agent协作任务（SSE流式）"""
    user_id, err = _require_login()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    task = data.get('task', '').strip()
    if not task:
        return jsonify({'status': 'error', 'error': '任务内容不能为空'}), 400

    from services.multi_agent import get_orchestrator
    from db import agent_v2
    import uuid as _uuid

    execution_id = agent_v2.create_execution(user_id, task, agent_role='multi_agent', session_id=f'multi_{_uuid.uuid4().hex[:12]}')

    def generate():
        try:
            orchestrator = get_orchestrator()

            def on_event(event):
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

            # 执行协作任务
            result = localize_result(orchestrator.execute_collaborative_task(task, on_event=on_event))

            # 更新执行记录
            agent_v2.update_execution(
                execution_id,
                status='completed' if result.get('success') else 'failed',
                final_result=json.dumps(result, ensure_ascii=False),
                total_steps=result.get('total_subtasks', 0),
                completed_steps=result.get('completed_subtasks', 0)
            )

            yield f"data: {json.dumps({'type': 'final_result', 'result': result}, ensure_ascii=False)}\n\n"

        except Exception as e:
            import traceback
            logger.error(f"多Agent协作失败: {traceback.format_exc()}")
            agent_v2.update_execution(execution_id, status='failed', error_message=str(e))
            yield f"data: {json.dumps({'type': 'execution_failed', 'error': str(e)}, ensure_ascii=False)}\n\n"

    return Response(stream_with_context(generate()), mimetype='text/event-stream', headers={
        'Cache-Control': 'no-cache',
        'X-Accel-Buffering': 'no',
    })


# ==================== 工作流编排系统 ====================

@bp.route('/workflows', methods=['GET'])
def list_workflows():
    """列出用户的工作流"""
    user_id, err = _require_login()
    if err:
        return err
    from db import agent_v2
    workflows = agent_v2.list_workflows(user_id)
    return jsonify({'status': 'ok', 'workflows': workflows})


@bp.route('/workflows/templates', methods=['GET'])
def list_workflow_templates():
    """获取所有工作流模板"""
    from services.workflow_engine import get_workflow_templates
    templates = get_workflow_templates()
    return jsonify({'status': 'ok', 'templates': templates})


@bp.route('/workflows', methods=['POST'])
def create_workflow():
    """创建工作流"""
    user_id, err = _require_login()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    name = data.get('name', '').strip()
    if not name:
        return jsonify({'status': 'error', 'error': '工作流名称不能为空'}), 400
    from db import agent_v2
    workflow_id = agent_v2.create_workflow(
        user_id=user_id,
        name=name,
        description=data.get('description', ''),
        nodes=data.get('nodes', []),
        edges=data.get('edges', []),
        is_template=data.get('is_template', 0)
    )
    return jsonify({'status': 'ok', 'workflow_id': workflow_id})


@bp.route('/workflows/<int:workflow_id>', methods=['GET'])
def get_workflow(workflow_id):
    """获取工作流详情"""
    from db import agent_v2
    workflow = agent_v2.get_workflow(workflow_id)
    if not workflow:
        return jsonify({'status': 'error', 'error': '工作流不存在'}), 404
    return jsonify({'status': 'ok', 'workflow': workflow})


@bp.route('/workflows/<int:workflow_id>', methods=['PUT'])
def update_workflow(workflow_id):
    """更新工作流"""
    user_id, err = _require_login()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    from db import agent_v2
    agent_v2.update_workflow(workflow_id, **data)
    return jsonify({'status': 'ok'})


@bp.route('/workflows/<int:workflow_id>/run', methods=['POST'])
def run_workflow(workflow_id):
    """执行工作流"""
    user_id, err = _require_login()
    if err:
        return err
    from db import agent_v2
    from services.workflow_engine import WorkflowEngine

    workflow = agent_v2.get_workflow(workflow_id)
    if not workflow:
        return jsonify({'status': 'error', 'error': '工作流不存在'}), 404

    # 创建运行记录
    run_id = agent_v2.create_workflow_run(workflow_id, user_id, trigger_type='manual')

    # 执行工作流
    engine = WorkflowEngine()
    engine.load_workflow(workflow.get('nodes', []), workflow.get('edges', []))
    result = engine.execute()

    # 更新运行记录
    agent_v2.update_workflow_run(
        run_id,
        status='completed' if result.get('success') else 'failed',
        logs=result.get('logs', []),
        result_data=result
    )

    return jsonify({'status': 'ok', 'run_id': run_id, 'result': result})


@bp.route('/workflows/<int:workflow_id>/runs', methods=['GET'])
def list_workflow_runs(workflow_id):
    """获取工作流运行历史"""
    from db import agent_v2
    runs = agent_v2.get_workflow_runs(workflow_id)
    return jsonify({'status': 'ok', 'runs': runs})


# ==================== Agent 记忆系统 ====================

@bp.route('/agent/memories', methods=['GET'])
def list_agent_memories():
    """列出Agent记忆"""
    user_id, err = _require_login()
    if err:
        return err
    memory_type = request.args.get('type')
    from db import agent_v2
    memories = agent_v2.list_memories(user_id, memory_type=memory_type)
    return jsonify({'status': 'ok', 'memories': memories})


@bp.route('/agent/memories', methods=['POST'])
def add_agent_memory():
    """添加Agent记忆"""
    user_id, err = _require_login()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    content = data.get('content', '').strip()
    if not content:
        return jsonify({'status': 'error', 'error': '记忆内容不能为空'}), 400
    from db import agent_v2
    memory_id = agent_v2.add_memory(
        user_id=user_id,
        content=content,
        memory_type=data.get('memory_type', 'other'),
        title=data.get('title', ''),
        metadata=data.get('metadata', {}),
        source=data.get('source', '')
    )
    return jsonify({'status': 'ok', 'memory_id': memory_id})


@bp.route('/agent/memories/<int:memory_id>', methods=['DELETE'])
def delete_agent_memory(memory_id):
    """删除Agent记忆"""
    user_id, err = _require_login()
    if err:
        return err
    from db import agent_v2
    success = agent_v2.delete_memory(memory_id, user_id)
    return jsonify({'status': 'ok' if success else 'error', 'deleted': success})


@bp.route('/agent/memories/search', methods=['POST'])
def search_agent_memories():
    """语义搜索Agent记忆（使用TF-IDF向量检索）"""
    user_id, err = _require_login()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    query = data.get('query', '').strip()
    if not query:
        return jsonify({'status': 'error', 'error': '搜索关键词不能为空'}), 400
    from db import agent_v2
    from services.vector_store import semantic_search
    all_memories = agent_v2.list_memories(user_id)
    # 转换为向量搜索格式
    docs = [
        {'id': m.get('id', ''), 'content': f"{m.get('title', '')} {m.get('content', '')}", 'metadata': m}
        for m in all_memories
    ]
    # 使用向量语义搜索
    results = semantic_search(query, docs, top_k=10)
    # 还原原始记忆数据
    final_results = []
    for r in results:
        memory = r.get('metadata', {})
        memory['similarity'] = r.get('similarity', 0)
        memory['score'] = r.get('score', 0)
        final_results.append(memory)
    return jsonify({'status': 'ok', 'results': final_results, 'total': len(final_results), 'search_method': 'tfidf_vector'})


# ==================== Agent 性能监控 ====================

@bp.route('/agent/metrics/summary', methods=['GET'])
def get_agent_metrics_summary():
    """获取Agent性能统计摘要"""
    user_id, err = _require_login()
    if err:
        return err
    days = request.args.get('days', 7, type=int)
    from db import agent_v2
    summary = agent_v2.get_metrics_summary(user_id, days=days)
    return jsonify({'status': 'ok', 'summary': summary})


# ==================== 对话导出与分享 ====================

def _format_ts(value):
    """把 epoch 秒格式化成可读本地时间；已是字符串/空值原样返回。"""
    if not value:
        return ''
    try:
        ts = float(value)
    except (TypeError, ValueError):
        return str(value)
    try:
        import datetime
        return datetime.datetime.fromtimestamp(ts).strftime('%Y-%m-%d %H:%M')
    except (OverflowError, OSError, ValueError):
        return str(value)


@bp.route('/agent/executions/<int:execution_id>/export', methods=['GET'])
def export_agent_execution(execution_id):
    """导出Agent执行记录为Markdown"""
    from db import agent_v2
    execution = agent_v2.get_execution(execution_id)
    if not execution:
        return jsonify({'status': 'error', 'error': '执行记录不存在'}), 404

    steps = agent_v2.get_steps(execution_id)

    # 生成Markdown
    md_lines = [
        f"# Agent 执行报告",
        f"",
        f"**任务**: {execution.get('task', '')}",
        f"**状态**: {execution.get('status', '')}",
        f"**Agent角色**: {execution.get('agent_role', '')}",
        f"**创建时间**: {_format_ts(execution.get('created_at'))}",
        f"**总步骤**: {execution.get('total_steps', 0)}",
        f"**已完成**: {execution.get('completed_steps', 0)}",
        f"",
        f"---",
        f"",
        f"## 执行步骤",
        f""
    ]

    for step in steps:
        status_icon = {'completed': '✅', 'failed': '❌', 'running': '🔄', 'pending': '⏳'}.get(step.get('status', ''), '❓')
        md_lines.append(f"### {status_icon} 步骤 {step.get('step_index', 0) + 1}: {step.get('tool_name', '')}")
        md_lines.append(f"")
        md_lines.append(f"- **状态**: {step.get('status', '')}")
        if step.get('reasoning'):
            md_lines.append(f"- **推理**: {step.get('reasoning', '')}")
        if step.get('error_message'):
            md_lines.append(f"- **错误**: {step.get('error_message', '')}")
        if step.get('trace'):
            trace = agent_trace.parse_trace(step.get('trace'))
            trace_text = agent_trace.trace_line(trace)
            if trace_text:
                md_lines.append(f"- **调用留痕**: {trace_text}")
        if step.get('tool_output'):
            md_lines.append(f"- **输出**:")
            md_lines.append(f"```json")
            output_str = step.get('tool_output', '')
            if isinstance(output_str, dict):
                output_str = json.dumps(output_str, ensure_ascii=False, indent=2)
            md_lines.append(str(output_str)[:2000])
            md_lines.append(f"```")
        md_lines.append(f"")

    if execution.get('final_result'):
        md_lines.append(f"---")
        md_lines.append(f"")
        md_lines.append(f"## 最终结果")
        md_lines.append(f"")
        md_lines.append(f"```json")
        md_lines.append(str(execution.get('final_result', ''))[:3000])
        md_lines.append(f"```")

    md_content = '\n'.join(md_lines)

    # 返回Markdown文件下载
    from flask import Response
    return Response(
        md_content,
        mimetype='text/markdown',
        headers={'Content-Disposition': f'attachment; filename=agent_execution_{execution_id}.md'}
    )


@bp.route('/agent/executions/<int:execution_id>/share', methods=['POST'])
def share_agent_execution(execution_id):
    """生成执行记录的分享链接"""
    from db import agent_v2
    import uuid as _uuid
    execution = agent_v2.get_execution(execution_id)
    if not execution:
        return jsonify({'status': 'error', 'error': '执行记录不存在'}), 404

    # 生成分享token（简化版，实际应该存储到数据库）
    share_token = _uuid.uuid4().hex[:16]
    share_url = f"/agent/executions/{execution_id}/shared?token={share_token}"

    return jsonify({
        'status': 'ok',
        'share_url': share_url,
        'share_token': share_token,
        'expires_in': 86400  # 24小时过期
    })


# ==================== 项目专属Agent配置 ====================

@bp.route('/agent/project-config/<project_key>', methods=['GET'])
def get_project_agent_config(project_key):
    """获取项目专属Agent配置"""
    user_id, err = _require_login()
    if err:
        return err
    from db.config import get_config, set_config
    config_key = f'agent_config_{project_key}'
    config = get_config(config_key)
    if not config:
        # 返回默认配置
        config = {
            'project_key': project_key,
            'agent_role': 'project_manager',
            'system_prompt': '',
            'enabled_tools': ['query_project_status', 'analyze_cr_trend', 'assess_project_risk', 'generate_report'],
            'knowledge_base_ids': [],
            'temperature': 0.7,
            'max_tokens': 2000,
            'auto_memory': True,
            'risk_warning': True
        }
    return jsonify({'status': 'ok', 'config': config})


@bp.route('/agent/project-config/<project_key>', methods=['POST'])
def update_project_agent_config(project_key):
    """更新项目专属Agent配置"""
    user_id, err = _require_login()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    from db.config import set_config
    config_key = f'agent_config_{project_key}'
    data['project_key'] = project_key
    set_config(config_key, data)
    return jsonify({'status': 'ok', 'message': f'项目 {project_key} 的Agent配置已更新'})


@bp.route('/agent/project-configs', methods=['GET'])
def list_project_agent_configs():
    """列出所有项目的Agent配置"""
    user_id, err = _require_login()
    if err:
        return err
    from db.config import get_config
    # 简化版：返回已知项目的配置
    projects = ['EKSANTOS', 'EKPASHA', 'EKRHODES', 'EKGOPHER']
    configs = []
    for p in projects:
        config = get_config(f'agent_config_{p}')
        if config:
            configs.append(config)
    return jsonify({'status': 'ok', 'configs': configs})


# ==================== Agent能力评估 ====================

@bp.route('/agent/eval/test-cases', methods=['GET'])
def get_eval_test_cases():
    """获取评估测试用例集"""
    from services.agent_evaluator import get_evaluator
    evaluator = get_evaluator()
    return jsonify({'status': 'ok', 'test_cases': evaluator.get_test_cases()})


@bp.route('/agent/eval/run', methods=['POST'])
def run_agent_evaluation():
    """运行Agent能力评估"""
    user_id, err = _require_login()
    if err:
        return err
    data = request.get_json(silent=True) or {}
    execution_results = data.get('execution_results', [])

    from services.agent_evaluator import get_evaluator
    evaluator = get_evaluator()

    # 如果提供了基线，设置基线
    if data.get('baseline_scores'):
        evaluator.set_baseline(data['baseline_scores'])

    result = evaluator.run_full_evaluation(execution_results)

    # 记录评估结果到性能指标
    from db import agent_v2
    agent_v2.record_metric(
        user_id=user_id,
        execution_id=None,
        agent_role='evaluation',
        success=1 if result.get('pass_rate', 0) >= 0.6 else 0,
        total_steps=result.get('total_tests', 0),
        tool_calls=result.get('executed_tests', 0),
        duration_ms=0,
        metadata={'eval_score': result.get('total_score', 0), 'pass_rate': result.get('pass_rate', 0)}
    )

    return jsonify({'status': 'ok', 'evaluation': result})


@bp.route('/agent/eval/dimensions', methods=['GET'])
def get_eval_dimensions():
    """获取评估维度定义"""
    from services.agent_evaluator import EVAL_DIMENSIONS
    return jsonify({'status': 'ok', 'dimensions': EVAL_DIMENSIONS})
