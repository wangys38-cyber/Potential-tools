"""
AI 相关路由 Blueprint
从 app.py 提取的 AI 配置管理、模型列表、对话、测试路由
依赖：ai_utils（AI 调用）、auth（认证）、db（数据库）
"""
from flask import Blueprint, request, jsonify, Response, stream_with_context
import logging

import auth
import db
import ai_utils
from services.ai import capabilities
from ttl_cache import ttl_cache, invalidate as ttl_invalidate

bp = Blueprint('ai', __name__)
logger = logging.getLogger(__name__)


# ==================== AI 对话助手（SSE 流式） ====================
@bp.route('/api/ai-chat', methods=['POST'])
def api_ai_chat():
    """AI 对话助手 — SSE 流式输出"""
    user = auth.get_current_user()
    if not user and not auth.ALLOW_GUEST:
        return jsonify({'error': '请先登录'}), 401

    data = request.get_json(silent=True) or {}
    messages = data.get('messages', [])
    model = data.get('model')

    if not messages or not isinstance(messages, list):
        return jsonify({'error': '消息不能为空'}), 400

    system_prompt = {
        'role': 'system',
        'content': '你是工具集内置的AI助手。你可以帮助用户回答问题、编写文案、分析数据、生成代码等。请用中文回复，回答要简洁实用。'
    }
    full_messages = [system_prompt] + messages[-20:]

    ai_config = ai_utils.get_ai_config()
    if not ai_config.get('enabled'):
        return jsonify({'error': 'AI功能未配置，请在设置中配置API Key'}), 503

    return Response(
        stream_with_context(ai_utils.call_ai_stream(full_messages, model=model, feature='chat')),
        content_type='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'X-Accel-Buffering': 'no',
            'Connection': 'keep-alive',
        }
    )


# ==================== 模型列表 ====================
@ttl_cache(ttl_seconds=120, key_prefix='ai_models_list')
def _get_models_list(base_url):
    """根据 base_url 返回模型列表（缓存 120 秒，配置变更时主动失效）"""
    base_url_lower = base_url.lower()

    # 豆包（字节跳动）
    if 'volces.com' in base_url_lower or 'ark.cn-beijing' in base_url_lower:
        return [
            {'id': 'doubao-seed-2-1-pro-260915', 'name': 'Doubao Seed 2.1 Pro', 'desc': '旗舰全能，Agent 复杂任务，1024K 上下文'},
            {'id': 'doubao-seed-2-1-turbo-260628', 'name': 'Doubao Seed 2.1 Turbo', 'desc': '旗舰高速版，兼顾速度与能力'},
            {'id': 'doubao-seed-evolving', 'name': 'Doubao Seed Evolving', 'desc': 'Coding & Agent 周级迭代模型，1024K 上下文'},
            {'id': 'doubao-seed-2-0-lite-260215', 'name': 'Doubao Seed 2.0 Lite', 'desc': '均衡成本，高频企业场景'},
            {'id': 'ep-20240101-xxxxx', 'name': '自定义推理接入点', 'desc': '在火山引擎控制台创建接入点后替换'},
        ], 'doubao-seed-2-1-turbo-260628'

    # DeepSeek（deepseek-chat / deepseek-reasoner 已于 2026-07-24 停用）
    if 'deepseek.com' in base_url_lower:
        return [
            {'id': 'deepseek-v4-pro', 'name': 'DeepSeek V4 Pro', 'desc': '旗舰推理，复杂逻辑与 Agent'},
            {'id': 'deepseek-v4-flash', 'name': 'DeepSeek V4 Flash', 'desc': '主力模型，性能与成本均衡'},
        ], 'deepseek-v4-flash'

    # 小米 MiMo（MiMo-V2.5 系列已于 2026-10-21 下线）
    if 'xiaomi.com' in base_url_lower or 'xiaomimimo.com' in base_url_lower:
        return [
            {'id': 'mimo-v2.6-pro', 'name': 'MiMo V2.6 Pro', 'desc': '旗舰全模态，1M 上下文'},
            {'id': 'mimo-v2.6-flash', 'name': 'MiMo V2.6 Flash', 'desc': '高频调用，均衡成本'},
            {'id': 'mimo-v2.6-pro-ultraspeed', 'name': 'MiMo V2.6 Pro UltraSpeed', 'desc': '旗舰超高速版，20x 输出速度'},
        ], 'mimo-v2.6-flash'

    # OpenAI
    if 'openai.com' in base_url_lower:
        return [
            {'id': 'gpt-5.4', 'name': 'GPT-5.4', 'desc': '旗舰模型，编程与 Agent'},
            {'id': 'gpt-5.4-pro', 'name': 'GPT-5.4 Pro', 'desc': '最强推理，复杂任务'},
            {'id': 'gpt-5.2', 'name': 'GPT-5.2', 'desc': '上一代旗舰，稳定可用'},
            {'id': 'gpt-5.2-chat-latest', 'name': 'GPT-5.2 Chat', 'desc': '对话快捷别名，即时响应'},
            {'id': 'gpt-5-mini', 'name': 'GPT-5 Mini', 'desc': '轻量快速，成本低'},
        ], 'gpt-5.2'

    # 通义千问（阿里云）
    if 'dashscope' in base_url_lower or 'aliyuncs.com' in base_url_lower:
        return [
            {'id': 'qwen4-max', 'name': '通义千问 4 Max', 'desc': '新一代旗舰多模态，1M 上下文'},
            {'id': 'qwen3.8-max', 'name': '通义千问 3.8 Max', 'desc': '旗舰推理，编程与长程 Agent'},
            {'id': 'qwen3.8-flash', 'name': '通义千问 3.8 Flash', 'desc': '快速响应，1M 上下文'},
            {'id': 'qwen3.7-plus', 'name': '通义千问 3.7 Plus', 'desc': '均衡质量与速度'},
        ], 'qwen3.8-flash'

    # 智谱清言（GLM）
    if 'bigmodel.cn' in base_url_lower or 'zhipu' in base_url_lower:
        return [
            {'id': 'glm-5.3', 'name': 'GLM-5.3', 'desc': '最新旗舰，编程提升 50%，超长上下文'},
            {'id': 'glm-4.7', 'name': 'GLM-4.7', 'desc': '上一代旗舰，200K 上下文，限时免费'},
            {'id': 'glm-4.7-flash', 'name': 'GLM-4.7 Flash', 'desc': '免费主力，30B 级 SOTA，200K 上下文'},
            {'id': 'glm-4.7-flashx', 'name': 'GLM-4.7 FlashX', 'desc': '高速版，低价快速'},
            {'id': 'glm-4.5-air', 'name': 'GLM-4.5 Air', 'desc': '轻量均衡，低成本'},
        ], 'glm-4.7-flash'

    # 月之暗面（Kimi）
    if 'moonshot' in base_url_lower:
        return [
            {'id': 'kimi-k3.1-pro', 'name': 'Kimi K3.1 Pro', 'desc': '最新旗舰，1M 上下文，原生多模态'},
            {'id': 'kimi-k3', 'name': 'Kimi K3', 'desc': '旗舰模型，长程编程与知识工作'},
        ], 'kimi-k3.1-pro'

    # 腾讯混元（已迁移至 TokenHub）
    if 'hunyuan' in base_url_lower or 'tencent' in base_url_lower:
        return [
            {'id': 'hy4', 'name': 'Hunyuan Hy4', 'desc': '旗舰模型，1M 上下文，视觉理解'},
            {'id': 'hy4-flash', 'name': 'Hunyuan Hy4 Flash', 'desc': '日常主力，极致性价比（2026-11 发布）'},
            {'id': 'hy3', 'name': 'Hunyuan Hy3', 'desc': '上一代，256K 上下文'},
        ], 'hy4-flash'

    # 默认：OpenAI 兼容格式，返回通用模型
    return [
        {'id': 'gpt-4o-mini', 'name': 'GPT-4o Mini（兼容）', 'desc': 'OpenAI 兼容格式'},
        {'id': 'gpt-3.5-turbo', 'name': 'GPT-3.5 Turbo（兼容）', 'desc': 'OpenAI 兼容格式'},
    ], 'gpt-4o-mini'

@bp.route('/api/ai-models', methods=['GET'])
def api_ai_models():
    """获取可用模型列表：优先服务商 /models 真实清单，失败回退静态清单。

    ?refresh=1 强制刷新（跳过 1 小时缓存），供设置页“刷新模型”按钮使用。
    """
    user = auth.get_current_user()
    if not user and not auth.ALLOW_GUEST:
        return jsonify({'error': '请先登录'}), 401

    ai_config = ai_utils.get_ai_config()
    base_url = ai_config.get('base_url', 'https://dashscope.aliyuncs.com/api/v1')
    refresh = (request.args.get('refresh') or '').lower() in ('1', 'true', 'yes')
    models, default_model, source = capabilities.list_models(
        base_url, ai_config.get('api_key', ''), refresh=refresh
    )
    current = ai_config.get('model', default_model)

    return jsonify({
        'models': models,
        'current': current,
        'provider': capabilities.provider_of(base_url),
        'source': source
    })


# ==================== AI 配置管理 ====================
@bp.route('/api/ai-config', methods=['GET'])
def api_get_ai_config():
    """获取当前用户的 AI 配置状态"""
    user = auth.get_current_user()
    if not user:
        return jsonify({'error': '请先登录', 'need_login': True}), 401

    user_config = db.get_user_ai_config(user['id'])
    has_user_config = bool(user_config and user_config.get('api_key', '').strip())
    # 自动迁移全局配置到用户级
    if not has_user_config:
        global_config = db.get_config('ai_config', {}) or {}
        if isinstance(global_config, dict) and global_config.get('api_key', '').strip():
            # 迁移时加密 API Key
            import crypto_utils
            if not crypto_utils.is_encrypted(global_config['api_key']):
                global_config['api_key'] = crypto_utils.encrypt(global_config['api_key'])
            db.set_user_ai_config(user['id'], global_config)
            user_config = global_config
            has_user_config = True
            logger.info(f"用户 {user['id']} 的 AI 配置已从全局迁移到用户级")

    config = ai_utils.get_ai_config(user['id'])

    # 判断配置来源
    config_source = 'user'
    if not has_user_config:
        global_config = db.get_config('ai_config', {}) or {}
        if isinstance(global_config, dict) and global_config.get('api_key', '').strip():
            config_source = 'global'
        elif os.environ.get('AI_API_KEY', '').strip():
            config_source = 'environment'
        else:
            config_source = 'none'

    return jsonify({
        'status': 'success',
        'data': {
            'enabled': config['enabled'],
            'has_key': bool(config.get('api_key', '').strip()),
            'has_user_config': has_user_config,
            'config_source': config_source,
            'key_masked': (config.get('api_key', '')[:3] + '****') if config.get('api_key', '').strip() else '',
            'base_url': config.get('base_url', ''),
            'model': config.get('model', ''),
        }
    })


@bp.route('/api/ai-config', methods=['POST'])
def api_save_ai_config():
    """保存用户的 AI 配置"""
    user = auth.get_current_user()
    if not user:
        return jsonify({'error': '请先登录', 'need_login': True}), 401

    data = request.get_json(silent=True)
    if not data:
        return jsonify({'error': '无效的配置数据'}), 400

    config = db.get_user_ai_config(user['id'])
    if not isinstance(config, dict):
        config = {}
    if 'api_key' in data and data['api_key'].strip():
        # 只有当用户输入了新的 API Key 时才更新并加密
        config['api_key'] = data['api_key'].strip()
        need_encrypt = True
    else:
        need_encrypt = False
    if 'base_url' in data:
        config['base_url'] = data['base_url'].strip()
    if 'model' in data:
        config['model'] = data['model'].strip()
    # api_key 为空视为删除用户配置
    if not config.get('api_key', '').strip():
        config = {}
    else:
        # 只有新输入的 API Key 才需要加密，避免双重加密
        if need_encrypt:
            import crypto_utils
            config['api_key'] = crypto_utils.encrypt(config['api_key'])
    try:
        db.set_user_ai_config(user['id'], config)
        # 阶段五：配置变更后主动失效模型列表缓存
        ttl_invalidate('ai_models_list')
        return jsonify({'status': 'success'})
    except Exception as e:
        logger.error(f"保存 AI 配置失败: {e}", exc_info=True)
        return jsonify({'error': f'保存配置失败: {str(e)}'}), 500


# ==================== 备用供应商与用量（V12 P1-2） ====================
def _mask_key(value):
    return (value[:3] + '****') if (value or '').strip() else ''


@bp.route('/api/ai-fallback', methods=['GET'])
def api_get_ai_fallback():
    """查看备用供应商配置（Key 只回掩码）。"""
    user = auth.get_current_user()
    if not user:
        return jsonify({'error': '请先登录', 'need_login': True}), 401
    import crypto_utils
    config = db.get_config('ai_fallback', {}) or {}
    if not isinstance(config, dict):
        config = {}
    key = config.get('api_key', '')
    if key and crypto_utils.is_encrypted(key):
        key = crypto_utils.decrypt(key)
    base_url = config.get('base_url', '')
    return jsonify({
        'status': 'success',
        'data': {
            'base_url': base_url,
            'model': config.get('model', ''),
            'has_key': bool((key or '').strip()),
            'key_masked': _mask_key(key or ''),
            'provider': capabilities.provider_of(base_url) if base_url else '',
            'chain': [{'role': c['role'], 'provider': c['provider'], 'model': c['model'],
                       'base_url': c['base_url']}
                      for c in capabilities.resolve_chain(ai_utils.get_ai_config(user['id']))],
        }
    })


@bp.route('/api/ai-fallback', methods=['POST'])
def api_save_ai_fallback():
    """保存备用供应商；base_url 留空即清除。api_key 加密入库。"""
    user = auth.get_current_user()
    if not user:
        return jsonify({'error': '请先登录', 'need_login': True}), 401
    data = request.get_json(silent=True) or {}
    base_url = (data.get('base_url') or '').strip()
    if not base_url:
        db.delete_config('ai_fallback')
        return jsonify({'status': 'success', 'message': '备用供应商已清除'})

    import crypto_utils
    config = db.get_config('ai_fallback', {}) or {}
    if not isinstance(config, dict):
        config = {}
    api_key = (data.get('api_key') or '').strip()
    if api_key:
        config['api_key'] = crypto_utils.encrypt(api_key)
    if not (config.get('api_key') or '').strip():
        return jsonify({'error': '首次配置备用供应商需要填写 API Key'}), 400
    config['base_url'] = base_url
    model = (data.get('model') or '').strip()
    config['model'] = model or capabilities.get_provider(base_url).get('default', '')
    db.set_config('ai_fallback', config)
    return jsonify({'status': 'success'})


@bp.route('/api/ai-usage', methods=['GET'])
@bp.route('/api/ai/usage', methods=['GET'])
def api_ai_usage():
    """近 N 天 AI 调用用量：按供应商 / 项目 / 用途三个维度汇总，附月度预算状态。"""
    user = auth.get_current_user()
    if not user:
        return jsonify({'error': '请先登录', 'need_login': True}), 401
    from services.ai import usage as ai_usage
    try:
        days = int(request.args.get('days', 7))
    except (TypeError, ValueError):
        days = 7
    days = max(1, min(365, days))
    data = ai_usage.summary(days)
    data['budget'] = ai_usage.budget_status()
    return jsonify({'status': 'success', 'data': data})


@bp.route('/api/ai/usage/budget', methods=['GET', 'POST'])
def api_ai_usage_budget():
    """月度用量阈值：0 表示不限制；超限只走预警提醒，不阻断调用。"""
    user = auth.get_current_user()
    if not user:
        return jsonify({'error': '请先登录', 'need_login': True}), 401
    from services.ai import usage as ai_usage
    if request.method == 'POST':
        payload = request.get_json(silent=True) or {}
        try:
            ai_usage.save_budget(
                monthly_tokens=payload.get('monthly_tokens'),
                monthly_calls=payload.get('monthly_calls'),
            )
        except (TypeError, ValueError):
            return jsonify({'error': '阈值必须是非负整数'}), 400
    return jsonify({'status': 'success', 'data': {
        'budget': ai_usage.load_budget(),
        'status': ai_usage.budget_status(),
    }})


# ==================== AI 连接测试 ====================
@bp.route('/api/ai-test', methods=['POST'])
def api_ai_test():
    """测试 AI 连接"""
    user = auth.get_current_user()
    if not user and not auth.ALLOW_GUEST:
        return jsonify({'error': '请先登录'}), 401

    ai_config = ai_utils.get_ai_config()
    if not ai_config.get('enabled'):
        return jsonify({'error': 'AI功能未配置，请先设置 API Key'}), 503

    try:
        reply = ai_utils.call_ai(
            [{'role': 'user', 'content': '请回复"连接成功"四个字'}],
            max_tokens=1024,
            temperature=0.1,
            timeout=45,
            feature='settings_test',
        )
        return jsonify({
            'status': 'success',
            'reply': reply.strip(),
            'model': ai_config.get('model', ''),
            'base_url': ai_config.get('base_url', '')
        })
    except Exception as e:
        err_msg = str(e)
        logger.error(f'AI连接测试失败: {e}')
        if '401' in err_msg or '403' in err_msg:
            return jsonify({'error': 'API Key 认证失败（401），请检查 API Key 是否正确，或重新配置'}), 401
        elif '404' in err_msg or 'resource_not_found' in err_msg or 'Permission denied' in err_msg:
            return jsonify({'error': '模型不可用（404）：当前 API Key 无权访问该模型。请在设置里切换到服务商已开通的模型（如 Kimi K3 / K3.1 Pro）后重试'}), 404
        elif '429' in err_msg:
            if '1302' in err_msg or '速率限制' in err_msg:
                return jsonify({'error': '账户请求频率超限（智谱 1302），请等 1 分钟再点“测试连接”'}), 429
            if '1305' in err_msg or '访问量过大' in err_msg:
                return jsonify({'error': '所选模型当前访问量过大（智谱 1305），稍等片刻再点“测试连接”即可；也可先把默认模型切成其它型号再试'}), 429
            if '余额不足' in err_msg or '资源包' in err_msg:
                return jsonify({'error': '账户余额不足（智谱）：该模型需要付费资源包，请充值，或先用免费模型 GLM-4.7 Flash'}), 429
            return jsonify({'error': 'API 限流（429），请稍后重试'}), 429
        elif 'timeout' in err_msg.lower() or '超时' in err_msg:
            return jsonify({'error': '连接超时，请检查网络或 base_url 配置'}), 504
        return jsonify({'error': f'连接失败: {err_msg}'}), 502


# ==================== 注册函数 ====================
def register(app):
    """注册 Blueprint 到 Flask app"""
    app.register_blueprint(bp)
