"""eDart / Jira 请求层缓存与计数（ROADMAP 13.0 / P1-2）。

一轮日报会连着查快照、CR 明细、SPM 统计、Check List，JQL 有大量重复；
2026-12-13 实测同一轮触发 2 次 429。这里按「归一化 JQL + fields + 分页大小」做
短 TTL 内存缓存，并把请求量、命中率、限流次数暴露给 ``/health``。

约束（对应 roadmap 风险页）：
- TTL 上限 300 秒，超过按 300 处理，避免读到明显过期的数据；
- 写操作（建单、改单、评论）后按 base_url 主动失效，不等 TTL；
- 缓存只在进程内，多进程部署各自一份，互不影响正确性。
"""

from __future__ import annotations

import hashlib
import os
import threading
import time
from typing import Any, Dict, Tuple

DEFAULT_TTL = 120.0
MAX_TTL = 300.0


def _ttl_from_env() -> float:
    raw = os.getenv("EDART_CACHE_TTL", "")
    try:
        value = float(raw) if raw else DEFAULT_TTL
    except (TypeError, ValueError):
        value = DEFAULT_TTL
    if value <= 0:
        return 0.0
    return min(value, MAX_TTL)


def normalize_jql(jql: Any) -> str:
    """只压缩空白，不改大小写——JQL 的字段名和运算符是大小写敏感的。"""
    return " ".join(str(jql or "").split())


def cache_key(base_url: str, jql: Any, fields, page_size: int) -> str:
    signature = "\x1f".join(
        [
            normalize_jql(jql),
            ",".join(sorted(str(f) for f in (fields or []))),
            str(page_size),
        ]
    )
    digest = hashlib.sha1(signature.encode("utf-8")).hexdigest()
    return f"{(base_url or '').rstrip('/')}|{digest}"


class TTLCache:
    """带 TTL 与容量上限的线程安全缓存。"""

    def __init__(self, ttl: float = DEFAULT_TTL, maxsize: int = 256):
        self.ttl = min(float(ttl), MAX_TTL) if ttl else 0.0
        self.maxsize = max(1, int(maxsize))
        self._data: Dict[str, Tuple[float, Any]] = {}
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return self.ttl > 0

    def lookup(self, key: str) -> Tuple[bool, Any]:
        if not self.enabled:
            return False, None
        now = time.time()
        with self._lock:
            entry = self._data.get(key)
            if not entry:
                return False, None
            expire_at, value = entry
            if expire_at <= now:
                self._data.pop(key, None)
                return False, None
            return True, value

    def store(self, key: str, value: Any) -> None:
        if not self.enabled:
            return
        now = time.time()
        with self._lock:
            if len(self._data) >= self.maxsize:
                # 先清过期，仍满则丢弃最早过期的一个
                expired = [k for k, (exp, _) in self._data.items() if exp <= now]
                for k in expired:
                    self._data.pop(k, None)
                if len(self._data) >= self.maxsize:
                    oldest = min(self._data.items(), key=lambda kv: kv[1][0])[0]
                    self._data.pop(oldest, None)
            self._data[key] = (now + self.ttl, value)

    def invalidate_base(self, base_url: str) -> int:
        prefix = f"{(base_url or '').rstrip('/')}|"
        with self._lock:
            keys = [k for k in self._data if k.startswith(prefix)]
            for k in keys:
                self._data.pop(k, None)
        return len(keys)

    def clear(self) -> int:
        with self._lock:
            count = len(self._data)
            self._data.clear()
        return count

    def size(self) -> int:
        now = time.time()
        with self._lock:
            alive = sum(1 for exp, _ in self._data.values() if exp > now)
        return alive


_CACHE = TTLCache(ttl=_ttl_from_env())
_COUNTERS = {"http": 0, "hit": 0, "miss": 0, "throttle": 0}
_COUNT_LOCK = threading.Lock()


def cache() -> TTLCache:
    return _CACHE


def bump(name: str, delta: int = 1) -> None:
    with _COUNT_LOCK:
        _COUNTERS[name] = _COUNTERS.get(name, 0) + delta


def lookup(key: str) -> Tuple[bool, Any]:
    hit, value = _CACHE.lookup(key)
    bump("hit" if hit else "miss")
    return hit, value


def store(key: str, value: Any) -> None:
    _CACHE.store(key, value)


def invalidate(base_url: str) -> int:
    return _CACHE.invalidate_base(base_url)


def stats() -> Dict[str, Any]:
    with _COUNT_LOCK:
        counters = dict(_COUNTERS)
    hits, misses = counters.get("hit", 0), counters.get("miss", 0)
    lookups = hits + misses
    return {
        "enabled": _CACHE.enabled,
        "ttl_seconds": int(_CACHE.ttl),
        "entries": _CACHE.size(),
        "http_requests": counters.get("http", 0),
        "cache_hits": hits,
        "cache_misses": misses,
        "hit_rate": round(hits / lookups, 3) if lookups else 0.0,
        "throttle_total": counters.get("throttle", 0),
    }


def reset() -> None:
    """测试用：清空缓存与计数。"""
    _CACHE.clear()
    with _COUNT_LOCK:
        for key in _COUNTERS:
            _COUNTERS[key] = 0


# ---------------------------------------------------------------- 字段映射缓存
# 自定义字段 id（Severity / Closed Date）在实例里几乎不变，但 discover_fields()
# 每次冷启动要为每个同名字段各发一次 jql=cf[xxx] is not EMPTY 探测——这是
# 一轮日报里最容易被 429 打中的请求。落盘缓存 7 天，命中时探测请求归零。

FIELD_CACHE_TTL = 7 * 24 * 3600
_FIELD_CACHE_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "edart_field_map.json"
)
_FIELD_KEYS = ("severity", "closed_date")


def _field_cache_path() -> str:
    return os.getenv("EDART_FIELD_CACHE_FILE", _FIELD_CACHE_FILE)


def _read_field_cache() -> Dict[str, Any]:
    import json

    path = _field_cache_path()
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def load_field_map(base_url: str) -> Dict[str, str]:
    """返回仍在有效期内、且只含自定义字段 id 的映射；无效则返回空 dict。"""
    base = (base_url or "").rstrip("/")
    entry = _read_field_cache().get(base) or {}
    saved_at = float(entry.get("saved_at") or 0)
    if not saved_at or time.time() - saved_at > FIELD_CACHE_TTL:
        return {}
    values = entry.get("fields") or {}
    if not isinstance(values, dict):
        return {}
    return {k: v for k, v in values.items() if k in _FIELD_KEYS and v}


def save_field_map(base_url: str, fmap: Dict[str, str]) -> None:
    base = (base_url or "").rstrip("/")
    payload = {k: v for k, v in (fmap or {}).items() if k in _FIELD_KEYS and v}
    if not payload:
        return
    cache = _read_field_cache()
    cache[base] = {"saved_at": time.time(), "fields": payload}
    path = _field_cache_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            import json

            json.dump(cache, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError as exc:  # 落盘失败不影响主流程
        import logging

        logging.getLogger(__name__).debug("[silent] 字段映射缓存写入失败：%s", exc)


def clear_field_map(base_url: str = "") -> int:
    cache = _read_field_cache()
    if base_url:
        removed = 1 if cache.pop((base_url or "").rstrip("/"), None) else 0
    else:
        removed = len(cache)
        cache.clear()
    path = _field_cache_path()
    try:
        import json

        with open(path, "w", encoding="utf-8") as fh:
            json.dump(cache, fh, ensure_ascii=False, indent=2)
    except OSError:
        pass
    return removed