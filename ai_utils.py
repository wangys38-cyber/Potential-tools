"""
AI 工具函数共享模块
从 app.py 提取，供 app.py 和 bp_ai.py 共同使用
"""
import os
import json
import time
import logging
import requests
import crypto_utils

logger = logging.getLogger(__name__)


def get_ai_config(user_id=None):
    """获取 AI 配置 — 优先读取用户级配置，其次全局配置，最后环境变量

    API Key 在数据库中加密存储，读取时自动解密
    """
    import auth
    import db

    # 0. 未指定 user_id 时，尝试从 session 获取当前用户
    if user_id is None:
        try:
            user = auth.get_current_user()
            if user and user.get('id'):
                user_id = user['id']
        except Exception as e:
            logger.debug('忽略异常: %s', e)
    # 1. 优先读取用户级配置
    if user_id:
        user_config = db.get_user_ai_config(user_id)
        if user_config and user_config.get('api_key', '').strip():
            # 解密存储的 API Key
            user_config['api_key'] = crypto_utils.decrypt(user_config['api_key'])
            config = user_config
        else:
            config = db.get_config('ai_config', {}) or {}
            # 全局配置也需解密
            if isinstance(config, dict) and config.get('api_key'):
                config['api_key'] = crypto_utils.decrypt(config['api_key'])
    else:
        config = db.get_config('ai_config', {}) or {}
        if isinstance(config, dict) and config.get('api_key'):
            config['api_key'] = crypto_utils.decrypt(config['api_key'])
    if not isinstance(config, dict):
        config = {}
    # 2. 环境变量覆盖（最高优先级，仅在环境变量非空时生效）
    env_api_key = os.environ.get('AI_API_KEY', '').strip()
    env_base_url = os.environ.get('AI_BASE_URL', '').strip()
    env_model = os.environ.get('AI_MODEL', '').strip()
    if env_api_key:
        config['api_key'] = env_api_key
    if env_base_url:
        config['base_url'] = env_base_url
    if env_model:
        config['model'] = env_model
    # 设置默认值（仅在未配置时）
    if not config.get('base_url'):
        config['base_url'] = 'https://dashscope.aliyuncs.com/api/v1'
    if not config.get('model'):
        config['model'] = 'qwen3.8-flash'
    config['enabled'] = bool(config.get('api_key', '').strip())
    return config


# 各服务商可用的视觉（多模态）模型。OCR / 识图不能用纯文本模型，
# 也不该写死某一家的模型 id —— 换服务商时会直接报「模型不存在」。
VISION_MODELS_BY_PROVIDER = {
    'dashscope': 'qwen-vl-plus',
    'bigmodel': 'glm-4.6v-flash',
    'zhipu': 'glm-4.6v-flash',
    'volces': 'doubao-seed-2-1-turbo-260628',
    'ark.cn': 'doubao-seed-2-1-turbo-260628',
}


def resolve_vision_models(config=None):
    """按服务商给出视觉模型候选：显式配置 > 服务商默认 > 当前文本模型（兜底）。

    config 可传 get_ai_config() 的返回值，省略时自动读取。
    """
    if config is None:
        config = get_ai_config()
    base_url = (config.get('base_url') or '').lower()
    configured = (config.get('vision_model') or '').strip()
    provider_default = ''
    for key, model in VISION_MODELS_BY_PROVIDER.items():
        if key in base_url:
            provider_default = model
            break
    candidates = []
    for model in (configured, provider_default):
        if model and model not in candidates:
            candidates.append(model)
    # 认不出服务商时（通用 OpenAI 兼容网关）才用当前模型兜底；
    # 已知服务商下文本模型接不了图片输入，混进候选只会多一次必然失败的请求。
    if not provider_default:
        current = (config.get('model') or '').strip()
        if current and current not in candidates:
            candidates.append(current)
    return candidates or ['qwen-vl-plus']


def is_quota_limited(status, body):
    """服务商限流/额度瞬时不足（智谱 1113、标准 429）。"""
    return status == 429 or '1113' in (body or '') or '余额不足' in (body or '')


def is_model_missing(status, body):
    """服务商报「模型不存在」的常见形态（智谱 1211 / OpenAI invalid model）。"""
    text = (body or '').lower()
    return ('1211' in (body or '')
            or '模型不存在' in (body or '')
            or 'model not found' in text
            or 'invalid model' in text
            or 'does not exist' in text)


def call_ai(messages, model=None, max_tokens=2000, temperature=0.7, timeout=60):
    """统一的 AI 文本生成调用（非流式），支持 DashScope 和 OpenAI 兼容格式"""
    ai_config = get_ai_config()
    if not ai_config.get('enabled'):
        raise ValueError('AI功能未配置')

    base_url = ai_config.get('base_url', 'https://dashscope.aliyuncs.com/api/v1')
    api_key = ai_config.get('api_key', '')
    use_model = model or ai_config.get('model', 'qwen3.8-flash')
    is_openai = 'dashscope' not in base_url

    if is_openai:
        # OpenAI 兼容格式（火山引擎/豆包等）
        # 免费模型高峰期会返回 1305（访问量过大），退避重试几次再放弃
        for attempt in range(3):
            response = requests.post(
                f"{base_url.rstrip('/')}/chat/completions",
                headers={
                    'Authorization': f'Bearer {api_key}',
                    'Content-Type': 'application/json'
                },
                json={
                    'model': use_model,
                    'messages': messages,
                    'max_tokens': max_tokens,
                    'temperature': temperature
                },
                timeout=timeout
            )
            if response.status_code == 200:
                result = response.json()
                choice = (result.get('choices') or [{}])[0]
                msg = choice.get('message', {}) or {}
                content = (msg.get('content') or '').strip()
                if not content:
                    # 思考型模型（如 glm-4.7-flash）会先输出 reasoning_content，
                    # max_tokens 太小时正文还没开始就被截断 —— 自动放大预算重试一次。
                    if choice.get('finish_reason') == 'length' and msg.get('reasoning_content'):
                        if attempt < 2 and max_tokens < 1024:
                            max_tokens = 1024
                            time.sleep(0.5)
                            continue
                        raise RuntimeError('模型思考内容已占满 max_tokens，未产出正文；请调大 max_tokens 或换用非思考型模型')
                    content = (msg.get('reasoning_content') or '').strip()
                return content
            if response.status_code == 429 and '1305' in response.text and attempt < 2:
                time.sleep(3 if attempt == 0 else 6)
                continue
            raise RuntimeError(f'AI服务返回错误({response.status_code}): {response.text[:300]}')
    else:
        # DashScope 格式（阿里云百炼）
        response = requests.post(
            f"{base_url}/services/aigc/text-generation/generation",
            headers={
                'Authorization': f'Bearer {api_key}',
                'Content-Type': 'application/json'
            },
            json={
                'model': use_model,
                'input': {'messages': messages},
                'parameters': {
                    'result_format': 'message',
                    'max_tokens': max_tokens,
                    'temperature': temperature
                }
            },
            timeout=timeout
        )
        if response.status_code == 200:
            result = response.json()
            return result.get('output', {}).get('choices', [{}])[0].get('message', {}).get('content', '')
        else:
            raise RuntimeError(f'AI服务返回错误({response.status_code}): {response.text[:300]}')


def call_ai_stream(messages, model=None, max_tokens=2000, temperature=0.7):
    """统一的 AI 文本生成调用（流式 SSE 生成器），支持 DashScope 和 OpenAI 兼容格式

    生成 SSE 格式数据：
        data: {"output": {"choices": [{"message": {"content": "..."}}]}}\\n\\n
    或错误：
        data: {"error": "..."}\\n\\n
    """
    ai_config = get_ai_config()
    if not ai_config.get('enabled'):
        yield 'data: {"error": "AI功能未配置"}\n\n'
        return

    base_url = ai_config.get('base_url', 'https://dashscope.aliyuncs.com/api/v1')
    api_key = ai_config.get('api_key', '')
    use_model = model or ai_config.get('model', 'qwen3.8-flash')
    is_openai = 'dashscope' not in base_url

    if is_openai:
        # OpenAI 兼容格式流式
        response = requests.post(
            f"{base_url.rstrip('/')}/chat/completions",
            headers={
                'Authorization': f'Bearer {api_key}',
                'Content-Type': 'application/json'
            },
            json={
                'model': use_model,
                'messages': messages,
                'max_tokens': max_tokens,
                'temperature': temperature,
                'stream': True
            },
            stream=True,
            timeout=120
        )
        if response.status_code != 200:
            err_text = response.text[:200] if hasattr(response, 'text') else ''
            yield f'data: {json.dumps({"error": f"AI服务错误({response.status_code}): {err_text}"})}\n\n'
            return
        for line in response.iter_lines():
            if not line:
                continue
            line_str = line.decode('utf-8') if isinstance(line, bytes) else line
            if not line_str.startswith('data:'):
                continue
            json_str = line_str[5:].strip()
            if json_str == '[DONE]':
                break
            try:
                data = json.loads(json_str)
                choices = data.get('choices', [])
                if choices:
                    delta = choices[0].get('delta', {})
                    content = delta.get('content', '')
                    if content:
                        normalized = {'output': {'choices': [{'message': {'content': content}}]}}
                        yield f'data: {json.dumps(normalized, ensure_ascii=False)}\n\n'
            except json.JSONDecodeError:
                continue
    else:
        # DashScope 格式流式
        response = requests.post(
            f"{base_url}/services/aigc/text-generation/generation",
            headers={
                'Authorization': f'Bearer {api_key}',
                'Content-Type': 'application/json',
                'X-DashScope-SSE': 'enable'
            },
            json={
                'model': use_model,
                'input': {'messages': messages},
                'parameters': {
                    'result_format': 'message',
                    'max_tokens': max_tokens,
                    'temperature': temperature,
                    'incremental_output': True
                }
            },
            stream=True,
            timeout=120
        )
        if response.status_code != 200:
            yield f'data: {json.dumps({"error": f"AI服务错误({response.status_code})"})}\n\n'
            return
        for line in response.iter_lines():
            if not line:
                continue
            line_str = line.decode('utf-8') if isinstance(line, bytes) else line
            if line_str.startswith('data:'):
                yield line_str + '\n\n'
            elif line_str.startswith('{'):
                yield f'data: {line_str}\n\n'
