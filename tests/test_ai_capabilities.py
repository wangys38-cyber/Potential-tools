# -*- coding: utf-8 -*-
"""P1-1 AI 能力注册表：别名、温度约束、动态发现与回退。"""
import pytest

from services.ai import capabilities


@pytest.fixture(autouse=True)
def _clear_model_cache():
    with capabilities._MODEL_LOCK:
        capabilities._MODEL_CACHE.clear()
    yield
    with capabilities._MODEL_LOCK:
        capabilities._MODEL_CACHE.clear()


def test_provider_detection():
    assert capabilities.provider_of("https://api.moonshot.cn/v1") == "moonshot"
    assert capabilities.provider_of("https://dashscope.aliyuncs.com/api/v1") == "dashscope"
    assert capabilities.provider_of("https://ark.cn-beijing.volces.com/api/v3") == "volces"
    assert capabilities.provider_of("https://example.com/v1") == "generic"


def test_retired_moonshot_alias_migrates():
    assert capabilities.resolve_alias("https://api.moonshot.cn/v1", "kimi-k2.6") == "kimi-k3"
    assert capabilities.resolve_alias("https://api.moonshot.cn/v1", "kimi-k3.1-pro") == "kimi-k3.1-pro"
    assert capabilities.resolve_alias("moonshot", "kimi-k2.7-code-highspeed") == "kimi-k3"


def test_moonshot_temperature_is_fixed():
    assert capabilities.temperature_for("https://api.moonshot.cn/v1", "kimi-k3", 0.1) == 1.0
    assert capabilities.temperature_for("moonshot", "kimi-k3.1-pro", 0.7) == 1.0
    # 其它供应商不干预
    assert capabilities.temperature_for("https://dashscope.aliyuncs.com/api/v1", "qwen3.8-flash", 0.3) == 0.3


def test_vision_model_available_for_moonshot():
    assert capabilities.vision_model_for("https://api.moonshot.cn/v1") == "kimi-k3.1-pro"


def test_discover_models_swallows_network_error(monkeypatch):
    def boom(*args, **kwargs):
        raise TimeoutError("timeout")

    monkeypatch.setattr(capabilities.requests, "get", boom)
    assert capabilities.discover_models("https://api.moonshot.cn/v1", "sk-x") == []


def test_list_models_falls_back_to_static(monkeypatch):
    monkeypatch.setattr(capabilities, "discover_models", lambda *a, **k: [])
    models, default, source = capabilities.list_models("https://api.moonshot.cn/v1", "sk-x")

    assert source == "static"
    assert any(m["id"] == "kimi-k3.1-pro" for m in models)
    assert default == "kimi-k3.1-pro"


def test_list_models_prefers_dynamic(monkeypatch):
    monkeypatch.setattr(
        capabilities,
        "discover_models",
        lambda *a, **k: [{"id": "kimi-k4", "name": "kimi-k4", "desc": "服务商返回"}],
    )
    models, default, source = capabilities.list_models("https://api.moonshot.cn/v1", "sk-x")

    assert source == "dynamic"
    assert [m["id"] for m in models] == ["kimi-k4"]
    assert default == "kimi-k4"


def test_discover_models_normalizes_and_caches(monkeypatch):
    calls = []

    class Resp:
        status_code = 200

        def json(self):
            return {"data": [{"id": "m1"}, {"id": "m2", "name": "M2"}]}

    def fake_get(*args, **kwargs):
        calls.append(args[0])
        return Resp()

    monkeypatch.setattr(capabilities.requests, "get", fake_get)
    with capabilities._MODEL_LOCK:
        capabilities._MODEL_CACHE.clear()

    first = capabilities.discover_models("https://api.moonshot.cn/v1", "sk-x")
    second = capabilities.discover_models("https://api.moonshot.cn/v1", "sk-x")

    assert [m["id"] for m in first] == ["m1", "m2"]
    assert second == first
    assert len(calls) == 1
