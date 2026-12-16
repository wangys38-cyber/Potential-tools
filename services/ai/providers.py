"""
AI 提供商实现
支持 OpenAI 兼容 API（OpenAI、Doubao、DeepSeek、本地 Ollama 等）
"""
import json
import re
import time
import logging
import requests
from typing import List, Dict, Optional, Generator, Any
from .base import AIServiceBase, AIResponse, ChatMessage, AIError
from .capabilities import temperature_for, free_model_ids

logger = logging.getLogger(__name__)

_TEMP_FIX_RE = re.compile(r'only\s+([0-9]+(?:\.[0-9]+)?)\s+is\s+allowed', re.I)

# 免费档最常见的失败不是「挂了」，而是每分钟请求数被卡住：等几秒通常就好。
# 余额/欠费类的 429 重试没有意义，直接抛给用户。
_QUOTA_HINTS = ('余额', '欠费', 'insufficient', 'quota exceeded', 'exceeded your current quota')
_RETRY_WAITS = (2, 4)


def _is_quota_exhausted(text):
    low = (text or '').lower()
    return any(hint in low for hint in _QUOTA_HINTS)


def _allowed_temperature(current, err_text):
    """部分模型（Kimi K2.6 等）只允许固定 temperature，从 400 错误里解析后重试。"""
    if 'invalid temperature' not in (err_text or '').lower():
        return None
    match = _TEMP_FIX_RE.search(err_text or '')
    return float(match.group(1)) if match else 1.0


class OpenAICompatibleProvider(AIServiceBase):
    """OpenAI 兼容 API 提供商（支持 OpenAI/Doubao/DeepSeek/本地模型等）"""

    def __init__(self, config: Dict[str, Any]):
        super().__init__(config)
        self.base_url = config.get('base_url', 'https://api.openai.com/v1')
        self.api_key = config.get('api_key', '')
        self.provider_name = config.get('provider_name', 'openai')

    def _get_headers(self) -> Dict[str, str]:
        return {
            'Authorization': f'Bearer {self.api_key}',
            'Content-Type': 'application/json',
        }

    def chat(self, messages: List[ChatMessage], **kwargs) -> AIResponse:
        """非流式聊天"""
        start_time = time.time()
        url = f"{self.base_url}/chat/completions"

        model = self.resolve_model(kwargs.get('model'))
        payload = {
            'model': model,
            'messages': self._build_messages(messages),
            'temperature': temperature_for(
                self.base_url, model, kwargs.get('temperature', self.temperature)),
            'max_tokens': kwargs.get('max_tokens', self.max_tokens),
            'stream': False,
        }

        try:
            grew_budget = False
            # 免费档在高峰期会单独过载（GLM-4.7 Flash 报 1305 时 GLM-4 Flash 往往还活着），
            # 同供应商内换一个免费型号继续，比直接告诉用户「稍后再试」有用。
            candidates = [model]
            if model in free_model_ids(self.base_url):
                candidates += [m for m in free_model_ids(self.base_url) if m != model][:2]

            resp = None
            for c_index, c_model in enumerate(candidates):
                payload['model'] = c_model
                grew_budget = False
                for attempt in range(3):
                    resp = requests.post(
                        url,
                        headers=self._get_headers(),
                        json=payload,
                        timeout=self.timeout,
                    )
                    if resp.status_code == 400 and attempt == 0:
                        fixed = _allowed_temperature(payload['temperature'], resp.text)
                        if fixed is not None and fixed != payload['temperature']:
                            logger.warning('模型要求 temperature=%s，自动调整后重试', fixed)
                            payload['temperature'] = fixed
                            continue
                    if (resp.status_code == 429 and attempt < len(_RETRY_WAITS)
                            and not _is_quota_exhausted(resp.text)):
                        wait = _RETRY_WAITS[attempt]
                        logger.warning('模型 429 限流，%s 秒后重试（第 %s 次）', wait, attempt + 1)
                        time.sleep(wait)
                        continue
                    if resp.status_code == 200 and not grew_budget and payload['max_tokens'] < 4096:
                        # 思考型模型（Kimi K3 等）会先输出 reasoning_content，
                        # 预算太小时正文还没开始就被截断（finish_reason=length），自动放大后重试一次
                        body = resp.json()
                        choice0 = (body.get('choices') or [{}])[0]
                        msg0 = choice0.get('message') or {}
                        if not (msg0.get('content') or '').strip() and choice0.get('finish_reason') == 'length':
                            payload['max_tokens'] = min(payload['max_tokens'] * 4, 16384)
                            grew_budget = True
                            logger.warning('模型正文被思考过程占满，max_tokens 放大到 %s 后重试', payload['max_tokens'])
                            continue
                    break
                if (resp is not None and resp.status_code == 429
                        and not _is_quota_exhausted(resp.text) and c_index < len(candidates) - 1):
                    logger.warning('免费档 %s 过载，切同供应商免费型号 %s 再试',
                                   c_model, candidates[c_index + 1])
                    continue
                break

            resp.raise_for_status()
            data = resp.json()

            choice = data['choices'][0]
            usage = data.get('usage', {})

            return AIResponse(
                content=choice['message']['content'],
                model=data.get('model', self.model),
                provider=self.provider_name,
                tokens_used=usage.get('total_tokens', 0),
                prompt_tokens=usage.get('prompt_tokens', 0),
                completion_tokens=usage.get('completion_tokens', 0),
                latency_ms=self._measure_latency(start_time),
            )
        except requests.exceptions.HTTPError as e:
            error_msg = f"HTTP {e.response.status_code}: {e.response.text[:200]}"
            logger.error(f"AI 调用失败: {error_msg}")
            raise AIError(error_msg, code=f"http_{e.response.status_code}", provider=self.provider_name)
        except requests.exceptions.RequestException as e:
            logger.error(f"AI 网络错误: {e}")
            raise AIError(f"网络错误: {str(e)}", code="network_error", provider=self.provider_name)
        except (KeyError, IndexError, json.JSONDecodeError) as e:
            logger.error(f"AI 响应解析错误: {e}")
            raise AIError(f"响应解析错误: {str(e)}", code="parse_error", provider=self.provider_name)

    def chat_stream(self, messages: List[ChatMessage], **kwargs) -> Generator[str, None, None]:
        """流式聊天"""
        url = f"{self.base_url}/chat/completions"

        model = self.resolve_model(kwargs.get('model'))
        payload = {
            'model': model,
            'messages': self._build_messages(messages),
            'temperature': temperature_for(
                self.base_url, model, kwargs.get('temperature', self.temperature)),
            'max_tokens': kwargs.get('max_tokens', self.max_tokens),
            'stream': True,
        }

        try:
            candidates = [model]
            if model in free_model_ids(self.base_url):
                candidates += [m for m in free_model_ids(self.base_url) if m != model][:2]

            resp = None
            for c_index, c_model in enumerate(candidates):
                payload['model'] = c_model
                for attempt in range(len(_RETRY_WAITS) + 1):
                    resp = requests.post(
                        url,
                        headers=self._get_headers(),
                        json=payload,
                        timeout=self.timeout,
                        stream=True,
                    )
                    if resp.status_code == 400 and attempt == 0:
                        fixed = _allowed_temperature(payload['temperature'], resp.text)
                        if fixed is not None and fixed != payload['temperature']:
                            logger.warning('流式：模型要求 temperature=%s，自动调整后重试', fixed)
                            payload['temperature'] = fixed
                            resp.close()
                            continue
                    if (resp.status_code == 429 and attempt < len(_RETRY_WAITS)
                            and not _is_quota_exhausted(resp.text)):
                        wait = _RETRY_WAITS[attempt]
                        logger.warning('流式：模型 429 限流，%s 秒后重试（第 %s 次）', wait, attempt + 1)
                        resp.close()
                        time.sleep(wait)
                        continue
                    break
                if (resp is not None and resp.status_code == 429
                        and not _is_quota_exhausted(resp.text) and c_index < len(candidates) - 1):
                    logger.warning('流式：免费档 %s 过载，切同供应商免费型号 %s 再试',
                                   c_model, candidates[c_index + 1])
                    resp.close()
                    continue
                break
            resp.raise_for_status()

            for line in resp.iter_lines():
                if line:
                    line = line.decode('utf-8')
                    if line.startswith('data: '):
                        data = line[6:]
                        if data == '[DONE]':
                            break
                        try:
                            chunk = json.loads(data)
                            delta = chunk['choices'][0].get('delta', {})
                            content = delta.get('content', '')
                            if content:
                                yield content
                        except (json.JSONDecodeError, KeyError, IndexError):
                            continue
        except requests.exceptions.RequestException as e:
            logger.error(f"AI 流式调用失败: {e}")
            raise AIError(f"流式请求错误: {str(e)}", code="stream_error", provider=self.provider_name)

    def embed(self, text: str) -> List[float]:
        """文本向量化"""
        url = f"{self.base_url}/embeddings"
        payload = {
            'model': kwargs.get('model', 'text-embedding-ada-002'),
            'input': text,
        }

        try:
            resp = requests.post(
                url,
                headers=self._get_headers(),
                json=payload,
                timeout=self.timeout,
            )
            resp.raise_for_status()
            data = resp.json()
            return data['data'][0]['embedding']
        except Exception as e:
            logger.error(f"Embedding 失败: {e}")
            raise AIError(f"向量化失败: {str(e)}", code="embed_error", provider=self.provider_name)


class DoubaoProvider(OpenAICompatibleProvider):
    """豆包（字节跳动）提供商"""

    def __init__(self, config: Dict[str, Any]):
        config['base_url'] = config.get('base_url', 'https://ark.cn-beijing.volces.com/api/v3')
        config['provider_name'] = 'doubao'
        super().__init__(config)


class DeepSeekProvider(OpenAICompatibleProvider):
    """DeepSeek 提供商"""

    def __init__(self, config: Dict[str, Any]):
        config['base_url'] = config.get('base_url', 'https://api.deepseek.com/v1')
        config['provider_name'] = 'deepseek'
        super().__init__(config)


class OllamaProvider(OpenAICompatibleProvider):
    """本地 Ollama 提供商"""

    def __init__(self, config: Dict[str, Any]):
        config['base_url'] = config.get('base_url', 'http://localhost:11434/v1')
        config['api_key'] = config.get('api_key', 'ollama')
        config['provider_name'] = 'ollama'
        super().__init__(config)

    def validate_config(self) -> bool:
        """Ollama 不需要 API Key"""
        return True


# 提供商注册表
PROVIDER_REGISTRY = {
    'openai': OpenAICompatibleProvider,
    'doubao': DoubaoProvider,
    'deepseek': DeepSeekProvider,
    'ollama': OllamaProvider,
}


def get_provider_class(provider: str) -> type:
    """获取提供商类"""
    return PROVIDER_REGISTRY.get(provider.lower(), OpenAICompatibleProvider)
