# -*- coding: utf-8 -*-
"""部署环境信息（组织域名、临时账号前缀、水印品牌）。

这些值属于具体部署方的信息，不应写进代码仓库。代码只保留通用默认值，
真实值放在 `config/org_profile.json`（已被 .gitignore 排除），
也可用环境变量 `ORG_PROFILE_PATH` 指向别处的配置文件。

配置示例：
{
  "email_domains": ["example.com"],
  "temp_account_prefixes": ["ext_"],
  "watermark_brand": "CONFIDENTIAL"
}
"""
import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

_DEFAULTS = {
    'email_domains': (),
    'temp_account_prefixes': (),
    'watermark_brand': 'CONFIDENTIAL',
}

_NEVER_MATCH = re.compile(r'(?!)')
_cache = None


def _config_path():
    override = os.environ.get('ORG_PROFILE_PATH')
    if override:
        return Path(override)
    return ROOT / 'config' / 'org_profile.json'


def profile():
    """读取一次并缓存；文件缺失或损坏时退回通用默认值。"""
    global _cache
    if _cache is not None:
        return _cache

    data = dict(_DEFAULTS)
    try:
        with _config_path().open('r', encoding='utf-8') as fh:
            loaded = json.load(fh)
    except (OSError, ValueError):
        loaded = None

    if isinstance(loaded, dict):
        for key, default in _DEFAULTS.items():
            value = loaded.get(key)
            if isinstance(value, list):
                items = tuple(str(v).strip() for v in value if str(v).strip())
                data[key] = items or default
            elif isinstance(value, str) and value.strip():
                data[key] = value.strip()
            else:
                data[key] = default

    _cache = data
    return _cache


def reload():
    """配置改动后（测试或热更新）丢弃缓存。"""
    global _cache
    _cache = None


def email_domains():
    return tuple(profile()['email_domains'])


def temp_prefixes():
    return tuple(profile()['temp_account_prefixes'])


def watermark_brand():
    return profile()['watermark_brand']


def managed_temp_regex():
    """匹配「托管临时账号」邮箱，如 <prefix><name>@<domain>。

    未配置时返回永不匹配的正则，调用方无需做空判断。
    """
    prefixes = temp_prefixes()
    domains = email_domains()
    if not prefixes or not domains:
        return _NEVER_MATCH
    pre = '|'.join(re.escape(p) for p in prefixes)
    dom = '|'.join(re.escape(d) for d in domains)
    return re.compile(r'^(?:%s).*@(?:%s)$' % (pre, dom), re.I)


def short_account(raw):
    """邮箱/域账号取人名部分：去域名、去临时账号前缀、去 _tmp 后缀。"""
    name = str(raw or '').split('@')[0].strip()
    for prefix in temp_prefixes():
        if name.startswith(prefix):
            name = name[len(prefix):]
            break
    if name.lower().endswith('_tmp'):
        name = name[:-4]
    return name or ''


def internal_domain_patterns():
    """给密钥扫描用的内部域名正则（不含通用占位）。"""
    domains = email_domains()
    if not domains:
        return None
    alts = '|'.join(re.escape(d) for d in domains)
    return re.compile(r'@(?:%s)\b' % alts, re.I)