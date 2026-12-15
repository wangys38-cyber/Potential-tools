"""
API 速率限制器 — 滑动窗口算法

设计：
1. 基于内存的滑动窗口计数，无需 Redis 依赖
2. 区分已登录用户（高配额）和访客（低配额）
3. 按 IP + user_id 组合键限流
4. 自动清理过期窗口，防止内存泄漏
5. 返回标准 429 状态码 + Retry-After 头
"""
import time
import threading
import logging
from collections import defaultdict, deque
from flask import request, jsonify, g, make_response

logger = logging.getLogger(__name__)

# ==================== 配置 ====================

# 限流配额：每分钟最大请求数
RATE_LIMITS = {
    'authenticated': 300,   # 已登录用户：300 次/分钟（一页首屏常并发 20~40 个请求）
    'guest': 150,           # 访客：150 次/分钟
    'ai_api': 20,           # AI 相关 API：20 次/分钟（成本控制）
    'page': 600,            # 页面导航单独计桶：正常浏览不该被 API 配额挤掉
}

# AI 相关 API 路径前缀（更严格限流）
AI_API_PREFIXES = (
    '/api/translate',
    '/api/excel-analyze-ai',
    '/api/test-report-ai',
    '/api/jira-search',
    '/api/generate-minutes',
    '/api/weekly-report',
    '/api/ai-chat',
    '/hld/api/generate',
    '/hld/api/preview',
)

# 不限流的路径前缀
EXEMPT_PREFIXES = (
    '/static/',
    '/health',
    '/favicon.ico',
    '/manifest.json',
    '/sw.js',
    '/api/frontend-metrics',  # 页面卸载时上报，属遥测，不能被限流反向打死页面
    # 后台任务轮询：几分钟的长任务每 1.5 秒查一次，光轮询就能吃掉访客 60 次/分钟配额，
    # 把同页面的其它请求打成 429（表现为「点查询进度条一闪就报频繁」）。只读无副作用，放行。
    '/api/task-status',
)

_WINDOW_SIZE = 60  # 滑动窗口大小（秒）
_CLEANUP_INTERVAL = 300  # 清理间隔（5分钟）
_MAX_KEYS = 10000  # 最大键数，防止内存爆炸

# ==================== 滑动窗口限流器 ====================

class SlidingWindowLimiter:
    """线程安全的滑动窗口速率限制器"""

    def __init__(self, window_size=_WINDOW_SIZE):
        self._window = window_size
        self._buckets = defaultdict(deque)  # key -> deque of timestamps
        self._lock = threading.Lock()
        self._last_cleanup = time.time()
        self._key_count = 0

    def _cleanup(self, now):
        """定期清理过期的窗口数据"""
        if now - self._last_cleanup < _CLEANUP_INTERVAL:
            return
        self._last_cleanup = now
        expired_keys = []
        for key, timestamps in self._buckets.items():
            # 移除过期时间戳
            while timestamps and timestamps[0] <= now - self._window:
                timestamps.popleft()
            if not timestamps:
                expired_keys.append(key)
        for key in expired_keys:
            del self._buckets[key]
        self._key_count = len(self._buckets)
        if expired_keys:
            logger.debug(f"限流器清理: 移除 {len(expired_keys)} 个过期键, 剩余 {self._key_count}")

    def check(self, key, limit):
        """检查是否允许请求

        Returns:
            (allowed: bool, remaining: int, retry_after: int)
        """
        now = time.time()
        with self._lock:
            self._cleanup(now)

            # 防止键数爆炸
            if self._key_count >= _MAX_KEYS and key not in self._buckets:
                logger.warning(f"限流器键数达到上限 {_MAX_KEYS}，拒绝新键")
                return False, 0, self._window

            bucket = self._buckets[key]

            # 移除窗口外的旧时间戳
            while bucket and bucket[0] <= now - self._window:
                bucket.popleft()

            current_count = len(bucket)
            if current_count >= limit:
                # 计算重试等待时间
                oldest = bucket[0] if bucket else now
                retry_after = max(1, int(self._window - (now - oldest)) + 1)
                return False, 0, retry_after

            # 记录本次请求
            bucket.append(now)
            return True, limit - current_count - 1, 0


# 全局实例
_limiter = SlidingWindowLimiter()


def _get_client_ip():
    """获取客户端真实 IP（支持代理）"""
    if request.headers.get('X-Forwarded-For'):
        return request.headers['X-Forwarded-For'].split(',')[0].strip()
    if request.headers.get('X-Real-IP'):
        return request.headers['X-Real-IP'].strip()
    return request.remote_addr or 'unknown'


def _get_rate_limit_key():
    """获取限流键：已登录用 user_id，未登录用 IP"""
    user = getattr(g, 'user', None)
    if user and user.get('id'):
        return f"u:{user['id']}"
    return f"ip:{_get_client_ip()}"


def _is_page_navigation():
    """页面导航（GET HTML）与 API 分开计桶。

    原因：一页首屏会并发 20~40 个 API/字体/图标请求，若和导航共用一个窗口，
    连开三四个页面就会 429，前端表现为「点一下闪走」「进度条一闪就结束」。
    """
    if request.method not in ('GET', 'HEAD'):
        return False
    path = request.path
    if path.startswith('/api/') or path.startswith('/ws/') or path.startswith('/hld/api/'):
        return False
    accept = request.headers.get('Accept', '')
    return 'text/html' in accept or path in ('/', '') or not accept


def _get_rate_limit():
    """根据请求路径和用户状态获取限流配额"""
    path = request.path
    if _is_page_navigation():
        return RATE_LIMITS['page']
    # AI API 更严格限流
    if any(path.startswith(prefix) for prefix in AI_API_PREFIXES):
        return RATE_LIMITS['ai_api']
    # 已登录用户
    user = getattr(g, 'user', None)
    if user and user.get('id'):
        return RATE_LIMITS['authenticated']
    # 访客
    return RATE_LIMITS['guest']


def _rate_limit_bucket_key(base_key):
    """页面导航使用独立桶，避免与 API 配额互相挤占。"""
    return base_key + ':page' if _is_page_navigation() else base_key


def check_rate_limit():
    """检查速率限制

    在 before_request 中调用，返回 None 表示通过，返回 response 表示被限流。

    用法:
        result = check_rate_limit()
        if result:
            return result
    """
    path = request.path

    # 豁免路径直接放行
    if any(path.startswith(prefix) for prefix in EXEMPT_PREFIXES):
        return None

    key = _rate_limit_bucket_key(_get_rate_limit_key())
    limit = _get_rate_limit()

    allowed, remaining, retry_after = _limiter.check(key, limit)

    if not allowed:
        logger.warning(f"速率限制触发: key={key}, path={path}, limit={limit}/min")
        # 页面请求被限流时返回可读 HTML（而不是让浏览器显示裸 JSON）
        accept = request.headers.get('Accept', '')
        if not path.startswith('/api/') and 'text/html' in accept:
            html = (
                '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
                '<meta name="color-scheme" content="dark"><title>请求过于频繁</title>'
                '<meta http-equiv="refresh" content="%d">'
                '<style>body{margin:0;min-height:100vh;display:flex;align-items:center;'
                'justify-content:center;background:#0b0d14;color:#eef0f5;'
                'font-family:-apple-system,"Segoe UI",system-ui,sans-serif}'
                '.b{text-align:center}h1{font-size:20px;font-weight:600;margin:0 0 10px}'
                'p{color:#8a8f98;font-size:13px;margin:0 0 6px}'
                'a{color:#eef0f5;font-size:13px;text-decoration:none;'
                'border:1px solid #2a2f3a;padding:7px 14px;border-radius:8px;'
                'display:inline-block;margin-top:14px}</style></head>'
                '<body><div class="b"><h1>请求过于频繁</h1>'
                '<p>%d 秒后自动重试，也可以手动刷新。</p>'
                '<a href="%s">返回</a></div></body></html>'
            ) % (max(1, retry_after), max(1, retry_after), path)
            resp = make_response(html, 429)
            resp.headers['Content-Type'] = 'text/html; charset=utf-8'
        else:
            resp = jsonify({
                'error': '请求过于频繁，请稍后重试',
                'retry_after': retry_after,
            })
            resp.status_code = 429
        resp.headers['Retry-After'] = str(retry_after)
        resp.headers['X-RateLimit-Limit'] = str(limit)
        resp.headers['X-RateLimit-Remaining'] = '0'
        return resp

    # 在 g 中存储剩余配额，after_request 时写入响应头
    g.rate_limit_limit = limit
    g.rate_limit_remaining = remaining

    return None


def add_rate_limit_headers(response):
    """在 after_request 中添加限流响应头"""
    if hasattr(g, 'rate_limit_limit'):
        response.headers['X-RateLimit-Limit'] = str(g.rate_limit_limit)
        response.headers['X-RateLimit-Remaining'] = str(g.rate_limit_remaining)
    return response
