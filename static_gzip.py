"""静态资源 gzip 中间件。

WhiteNoise 在 WSGI 层直接回源静态文件，Flask-Compress 的 after_request 完全
不参与，因此 /static 下的 JS/CSS 一直是裸传输（vendor/mermaid.min.js 3.2MB、
components.js 59KB 都是原样下发）。这里在 WhiteNoise 外面包一层，只对文本类
静态响应做 gzip，并且始终基于磁盘最新内容，不存在预压缩 .gz 过期的问题。

只处理 /static/ 前缀、GET 请求、文本类型、大小在 [1KB, 8MB] 的响应；
其余请求（图片、字体、大文件）直接透传，不额外占用内存。
"""
import gzip
import logging

logger = logging.getLogger(__name__)

_COMPRESSIBLE = (
    'text/',
    'application/javascript',
    'application/x-javascript',
    'application/json',
    'image/svg+xml',
    'application/xml',
    'application/manifest+json',
)

MIN_SIZE = 1024
MAX_SIZE = 8 * 1024 * 1024


def _compressible(content_type):
    if not content_type:
        return False
    ct = content_type.lower()
    return any(ct.startswith(t) for t in _COMPRESSIBLE)


class StaticGzipMiddleware:
    def __init__(self, wsgi_app, min_size=MIN_SIZE, max_size=MAX_SIZE):
        self.app = wsgi_app
        self.min_size = min_size
        self.max_size = max_size

    def __call__(self, environ, start_response):
        path = environ.get('PATH_INFO', '')
        method = environ.get('REQUEST_METHOD', 'GET')
        accept = (environ.get('HTTP_ACCEPT_ENCODING') or '').lower()
        if (not path.startswith('/static/') or method not in ('GET', 'HEAD')
                or 'gzip' not in accept):
            return self.app(environ, start_response)

        state = {}

        def _start(status, headers, exc_info=None):
            hmap = {k.lower(): v for k, v in headers}
            ctype = hmap.get('content-type', '')
            try:
                clen = int(hmap.get('content-length') or 0)
            except (TypeError, ValueError):
                clen = 0
            ok = (not hmap.get('content-encoding')
                  and _compressible(ctype)
                  and (clen == 0 or self.min_size <= clen <= self.max_size))
            if not ok:
                state['passthrough'] = True
                start_response(status, headers, exc_info)
                return lambda data: None
            state.update(status=status, headers=headers, exc_info=exc_info)
            return lambda data: None

        iterable = self.app(environ, _start)

        # 不该压缩的直接透传（含 wsgi.file_wrapper，避免把二进制读进内存）
        if state.get('passthrough'):
            return iterable

        try:
            body = b''.join(iterable)
        finally:
            close = getattr(iterable, 'close', None)
            if close:
                close()

        status = state.get('status', '200 OK')
        headers = list(state.get('headers') or [])
        exc_info = state.get('exc_info')

        gz = None
        if self.min_size <= len(body) <= self.max_size:
            try:
                candidate = gzip.compress(body, 6)
                if len(candidate) < len(body):
                    gz = candidate
            except Exception as e:  # 压缩失败就退化为原样返回
                logger.warning('静态 gzip 失败 %s: %s', path, e)

        if gz is None:
            start_response(status, headers, exc_info)
            return [body]

        out = []
        has_vary = False
        for k, v in headers:
            kl = k.lower()
            if kl in ('content-length', 'content-encoding'):
                continue
            if kl == 'vary':
                has_vary = True
                if 'accept-encoding' not in v.lower():
                    v = v + ', Accept-Encoding'
            out.append((k, v))
        if not has_vary:
            out.append(('Vary', 'Accept-Encoding'))
        out.append(('Content-Encoding', 'gzip'))
        out.append(('Content-Length', str(len(gz))))
        start_response(status, out, exc_info)
        return [gz]