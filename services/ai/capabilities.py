"""AI 能力注册表：服务商别名、温度约束、视觉模型与动态模型发现。

设计目标：供应商是可替换的。模型清单、别名迁移、temperature 上限都集中在
本模块，不再散落在 ai_utils / bp_ai / settings.js 三处各写一份。
"""
import os
import threading
import time

import requests

# 动态发现缓存：base_url -> (expire_at, models, default_model)
_MODEL_CACHE = {}
_MODEL_CACHE_TTL = 3600
_MODEL_LOCK = threading.Lock()
_DISCOVER_TIMEOUT = 6

# 静态兜底清单（服务商 /models 不可用、断网、或未配置 Key 时使用）
PROVIDERS = {
    'moonshot': {
        'label': '月之暗面（Kimi）',
        'match': ('moonshot',),
        'aliases': {
            'kimi-k2.6': 'kimi-k3',
            'kimi-k2.7-code-highspeed': 'kimi-k3',
        },
        # 该系列只接受 temperature=1，传其它值直接 400
        'temperature': 1.0,
        'vision': 'kimi-k3.1-pro',
        'default': 'kimi-k3.1-pro',
        'models': [
            {'id': 'kimi-k3.1-pro', 'name': 'Kimi K3.1 Pro', 'desc': '最新旗舰，1M 上下文，原生多模态'},
            {'id': 'kimi-k3', 'name': 'Kimi K3', 'desc': '旗舰模型，长程编程与知识工作'},
        ],
    },
    'dashscope': {
        'label': '通义千问（阿里云）',
        'match': ('dashscope', 'aliyuncs.com'),
        'aliases': {},
        'temperature': None,
        'vision': 'qwen-vl-plus',
        'default': 'qwen3.8-flash',
        'models': [
            {'id': 'qwen4-max', 'name': '通义千问 4 Max', 'desc': '新一代旗舰多模态，1M 上下文'},
            {'id': 'qwen3.8-max', 'name': '通义千问 3.8 Max', 'desc': '旗舰推理，编程与长程 Agent'},
            {'id': 'qwen3.8-flash', 'name': '通义千问 3.8 Flash', 'desc': '快速响应，1M 上下文'},
            {'id': 'qwen3.7-plus', 'name': '通义千问 3.7 Plus', 'desc': '均衡质量与速度'},
        ],
    },
    'volces': {
        'label': '豆包（火山引擎）',
        'match': ('volces.com', 'ark.cn-beijing'),
        'aliases': {},
        'temperature': None,
        'vision': 'doubao-seed-2-1-turbo-260628',
        'default': 'doubao-seed-2-1-turbo-260628',
        'models': [
            {'id': 'doubao-seed-2-1-pro-260915', 'name': 'Doubao Seed 2.1 Pro', 'desc': '旗舰全能，Agent 复杂任务，1024K 上下文'},
            {'id': 'doubao-seed-2-1-turbo-260628', 'name': 'Doubao Seed 2.1 Turbo', 'desc': '旗舰高速版，兼顾速度与能力'},
            {'id': 'doubao-seed-evolving', 'name': 'Doubao Seed Evolving', 'desc': 'Coding & Agent 周级迭代模型，1024K 上下文'},
            {'id': 'doubao-seed-2-0-lite-260215', 'name': 'Doubao Seed 2.0 Lite', 'desc': '均衡成本，高频企业场景'},
        ],
    },
    'deepseek': {
        'label': 'DeepSeek',
        'match': ('deepseek.com',),
        'aliases': {},
        'temperature': None,
        'vision': '',
        'default': 'deepseek-v4-flash',
        'models': [
            {'id': 'deepseek-v4-pro', 'name': 'DeepSeek V4 Pro', 'desc': '旗舰推理，复杂逻辑与 Agent'},
            {'id': 'deepseek-v4-flash', 'name': 'DeepSeek V4 Flash', 'desc': '主力模型，性能与成本均衡'},
        ],
    },
    'xiaomi': {
        'label': '小米 MiMo',
        'match': ('xiaomi.com', 'xiaomimimo.com'),
        'aliases': {},
        'temperature': None,
        'vision': '',
        'default': 'mimo-v2.6-flash',
        'models': [
            {'id': 'mimo-v2.6-pro', 'name': 'MiMo V2.6 Pro', 'desc': '旗舰全模态，1M 上下文'},
            {'id': 'mimo-v2.6-flash', 'name': 'MiMo V2.6 Flash', 'desc': '高频调用，均衡成本'},
            {'id': 'mimo-v2.6-pro-ultraspeed', 'name': 'MiMo V2.6 Pro UltraSpeed', 'desc': '旗舰超高速版，20x 输出速度'},
        ],
    },
    'openai': {
        'label': 'OpenAI',
        'match': ('openai.com',),
        'aliases': {},
        'temperature': None,
        'vision': '',
        'default': 'gpt-5.2',
        'models': [
            {'id': 'gpt-5.4', 'name': 'GPT-5.4', 'desc': '旗舰模型，编程与 Agent'},
            {'id': 'gpt-5.4-pro', 'name': 'GPT-5.4 Pro', 'desc': '最强推理，复杂任务'},
            {'id': 'gpt-5.2', 'name': 'GPT-5.2', 'desc': '上一代旗舰，稳定可用'},
            {'id': 'gpt-5-mini', 'name': 'GPT-5 Mini', 'desc': '轻量快速，成本低'},
        ],
    },
    'bigmodel': {
        'label': '智谱清言（GLM）',
        'match': ('bigmodel.cn', 'zhipu'),
        'aliases': {},
        'temperature': None,
        'vision': 'glm-4.6v-flash',
        # 免费档里 GLM-4 Flash 最稳（非思考型、2 秒级响应），GLM-4.7 Flash 高峰常报 1305
        'default': 'glm-4-flash',
        'models': [
            {'id': 'glm-4-flash', 'name': 'GLM-4 Flash（免费·轻量）', 'desc': '免费且稳定，响应最快', 'free': True},
            {'id': 'glm-4.7-flash', 'name': 'GLM-4.7 Flash（免费）', 'desc': '免费主力，200K 上下文，编程强，高峰易过载', 'free': True},
            {'id': 'glm-4.6v-flash', 'name': 'GLM-4.6V Flash（免费·视觉）', 'desc': '免费读图，截图与图表理解', 'free': True},
            {'id': 'glm-4.5-flash', 'name': 'GLM-4.5 Flash（免费·较慢）', 'desc': '免费，思考型，冷启动可能超过 60 秒', 'free': True},
            {'id': 'glm-5.3', 'name': 'GLM-5.3（付费）', 'desc': '最新旗舰，编程提升 50%，超长上下文'},
            {'id': 'glm-4.7', 'name': 'GLM-4.7（付费）', 'desc': '上一代旗舰，200K 上下文'},
            {'id': 'glm-4.7-flashx', 'name': 'GLM-4.7 FlashX（付费）', 'desc': '高速版，低价快速'},
        ],
    },
    'hunyuan': {
        'label': '腾讯混元',
        'match': ('hunyuan', 'tencent'),
        'aliases': {},
        'temperature': None,
        'vision': '',
        'default': 'hy4-flash',
        'models': [
            {'id': 'hy4', 'name': 'Hunyuan Hy4', 'desc': '旗舰模型，1M 上下文，视觉理解'},
            {'id': 'hy4-flash', 'name': 'Hunyuan Hy4 Flash', 'desc': '日常主力，极致性价比'},
            {'id': 'hy3', 'name': 'Hunyuan Hy3', 'desc': '上一代，256K 上下文'},
        ],
    },
    'generic': {
        'label': 'OpenAI 兼容',
        'match': (),
        'aliases': {},
        'temperature': None,
        'vision': '',
        'default': 'gpt-4o-mini',
        'models': [
            {'id': 'gpt-4o-mini', 'name': 'GPT-4o Mini（兼容）', 'desc': 'OpenAI 兼容格式'},
            {'id': 'gpt-3.5-turbo', 'name': 'GPT-3.5 Turbo（兼容）', 'desc': 'OpenAI 兼容格式'},
        ],
    },
}


def provider_of(base_url):
    """根据 base_url 识别服务商 key，认不出返回 generic。"""
    url = (base_url or '').lower()
    for key, info in PROVIDERS.items():
        if key == 'generic':
            continue
        if any(token in url for token in info.get('match', ())):
            return key
    return 'generic'


def get_provider(base_url):
    return PROVIDERS[provider_of(base_url)]


def resolve_alias(base_url_or_provider, model):
    """把已下线/改名的模型 ID 迁移到当前可用 ID。"""
    provider = (base_url_or_provider
                if base_url_or_provider in PROVIDERS
                else provider_of(base_url_or_provider))
    aliases = PROVIDERS.get(provider, {}).get('aliases') or {}
    return aliases.get((model or '').strip(), model)


def temperature_for(base_url_or_provider, model, requested):
    """返回实际应发送的 temperature。

    服务商声明了固定温度（如 Kimi 只接受 1）时直接使用，不再靠 400 试错；
    否则沿用调用方传入值。
    """
    provider = (base_url_or_provider
                if base_url_or_provider in PROVIDERS
                else provider_of(base_url_or_provider))
    fixed = PROVIDERS.get(provider, {}).get('temperature')
    if fixed is None:
        return requested
    return float(fixed)


def vision_model_for(base_url_or_provider):
    provider = (base_url_or_provider
                if base_url_or_provider in PROVIDERS
                else provider_of(base_url_or_provider))
    return PROVIDERS.get(provider, {}).get('vision') or ''


def free_model_ids(base_url_or_provider):
    """该供应商声明过的免费模型 ID（按清单顺序，越靠前越稳）。"""
    provider = (base_url_or_provider
                if base_url_or_provider in PROVIDERS
                else provider_of(base_url_or_provider))
    return [m['id'] for m in PROVIDERS.get(provider, {}).get('models') or [] if m.get('free')]


def _normalize(payload):
    """把 /models 的多种返回格式归一成 [{id,name,desc}]。"""
    rows = payload.get('data') if isinstance(payload, dict) else None
    if rows is None and isinstance(payload, dict):
        rows = payload.get('models')
    if not isinstance(rows, list):
        return []
    models = []
    for item in rows:
        if isinstance(item, str):
            model_id = item
        elif isinstance(item, dict):
            model_id = item.get('id') or item.get('model') or item.get('name')
        else:
            continue
        if not model_id:
            continue
        models.append({'id': model_id, 'name': model_id, 'desc': '服务商返回'})
    return models


def discover_models(base_url, api_key, refresh=False):
    """向 OpenAI 兼容的 GET /models 拉取真实模型清单，失败返回 []。

    1 小时缓存；refresh=True 强制重新请求。超时 6 秒，不阻塞页面。
    """
    base_url = (base_url or '').rstrip('/')
    if not base_url or not api_key:
        return []
    cache_key = base_url
    now = time.time()
    if not refresh:
        with _MODEL_LOCK:
            cached = _MODEL_CACHE.get(cache_key)
            if cached and cached[0] > now:
                return cached[1]

    try:
        response = requests.get(
            f'{base_url}/models',
            headers={'Authorization': f'Bearer {api_key}'},
            timeout=_DISCOVER_TIMEOUT,
        )
        if response.status_code != 200:
            return []
        models = _normalize(response.json())
    except Exception:
        return []

    if models:
        with _MODEL_LOCK:
            _MODEL_CACHE[cache_key] = (now + _MODEL_CACHE_TTL, models)
    return models


def list_models(base_url, api_key='', refresh=False):
    """返回 (models, default_model, source)，source 为 dynamic 或 static。

    服务商能返回真实清单时用真实清单，但静态清单里的免费模型仍要补进来：
    免费档往往不出现在 /models 里（或只给个裸 ID），而用户最需要的就是它们。
    """
    static_models = list(get_provider(base_url).get('models') or [])
    default_model = get_provider(base_url).get('default') or (
        static_models[0]['id'] if static_models else '')
    dynamic = discover_models(base_url, api_key, refresh=refresh)
    if dynamic:
        meta = {m['id']: m for m in static_models}
        merged = []
        seen = set()
        for item in dynamic:
            known = meta.get(item['id'])
            row = dict(item)
            if known:
                row['name'] = known.get('name') or row['name']
                row['desc'] = known.get('desc') or row['desc']
                if known.get('free'):
                    row['free'] = True
            merged.append(row)
            seen.add(item['id'])
        # 静态清单里的免费模型即使服务商没返回，也保留可选（官方长期免费档）
        for item in static_models:
            if item.get('free') and item['id'] not in seen:
                merged.append(dict(item))
                seen.add(item['id'])
        ids = {m['id'] for m in merged}
        return merged, (default_model if default_model in ids else merged[0]['id']), 'dynamic'
    return static_models, default_model, 'static'


def _fallback_source():
    """备用供应商配置：设置页 ai_fallback 优先，环境变量兜底。"""
    config = {}
    try:
        import db
        raw = db.get_config('ai_fallback', {}) or {}
        if isinstance(raw, dict):
            config = dict(raw)
    except Exception:
        config = {}
    for key, env in (('base_url', 'AI_FALLBACK_BASE_URL'),
                     ('api_key', 'AI_FALLBACK_KEY'),
                     ('model', 'AI_FALLBACK_MODEL')):
        value = (os.environ.get(env) or '').strip()
        if value and not (config.get(key) or '').strip():
            config[key] = value
    return config


def resolve_chain(config=None):
    """返回主 + 备用供应商链（长度为 1 或 2），供调用方按顺序降级。

    每项包含 role / base_url / api_key / model / provider。
    主备相同时不重复追加。
    """
    config = config or {}
    primary = {
        'role': 'primary',
        'base_url': (config.get('base_url') or '').strip(),
        'api_key': (config.get('api_key') or '').strip(),
        'model': (config.get('model') or '').strip(),
    }
    primary['model'] = resolve_alias(primary['base_url'], primary['model']) or primary['model']
    primary['provider'] = provider_of(primary['base_url'])
    chain = [primary]

    fallback = _fallback_source()
    base_url = (fallback.get('base_url') or '').strip()
    api_key = (fallback.get('api_key') or '').strip()
    if not base_url or not api_key:
        return chain
    model = (fallback.get('model') or '').strip() or get_provider(base_url).get('default') or ''
    model = resolve_alias(base_url, model) or model
    if (base_url, model) == (primary['base_url'], primary['model']):
        return chain
    chain.append({
        'role': 'fallback',
        'base_url': base_url,
        'api_key': api_key,
        'model': model,
        'provider': provider_of(base_url),
    })
    return chain
