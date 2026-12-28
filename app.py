from flask import Flask, request, render_template, redirect, url_for, session, jsonify, make_response, g, Response
import os
from dotenv import load_dotenv
load_dotenv()  # 加载 .env 配置
import sys
import logging
import logging.handlers
import traceback
import time
import hashlib
import secrets
import hmac
import json
from datetime import timedelta
from functools import wraps
from jinja2 import BytecodeCache

# 认证模块
import auth
import db
import rate_limiter
import ttl_cache
import async_tasks
from services.agent_engine import agent_engine, AgentStatus, StepStatus, ExecutionStep
import services.agent_tools  # 触发工具注册
from services.data_sources import data_source_manager, DataSourceType
from services.workspaces import workspace_manager, WorkspaceRole
from services.alerts import alert_manager, trend_predictor, anomaly_detector, milestone_risk_assessor
from services.global_search import global_search
import request_logger
import security
import performance_middleware
import compression_middleware
import system_metrics
import alerting
import backup_scheduler
from routes.pages import create_pages_blueprint

# 共享工具模块（v5.0 从 app.py 拆分）
from routes.api import create_api_blueprint
from routes.tools import create_tools_blueprint
from routes.analysis import create_analysis_blueprint
from routes.sync import create_sync_blueprint
from routes.collab import create_collab_blueprint
from routes.collab_v2 import create_collab_v2_blueprint
from routes.visualization import create_visualization_blueprint
from routes.translator import bp_translator
from routes.notes import create_notes_blueprint
from routes.admin import create_admin_blueprint
from routes.knowledge_graph import bp as kg_bp
from routes.teams import create_teams_blueprint
from routes.versions import create_versions_blueprint
from routes.notifications import create_notifications_blueprint
from routes.ai import bp as ai_bp
from routes.plugins import bp as plugins_bp
from routes.knowledge_base import kb_bp
from routes.scheduler import bp as scheduler_bp
from routes.ebl import bp as ebl_bp
from routes.cr_reminder import bp as cr_reminder_bp
from routes.email_contacts import create_email_contacts_blueprint
from routes.project_assistant import create_project_blueprint

# 性能优化：Whitenoise直接服务静态文件，Flask-Compress启用gzip
from whitenoise import WhiteNoise
from flask_compress import Compress
# 实时语音识别：flask-sock 提供 WebSocket 支持
from flask_sock import Sock

import datetime as _dt

def _get_static_version():
    """静态资源版本号：git commit hash + 静态文件最新修改时间，确保修改静态文件后浏览器重新加载"""
    _base = os.path.abspath(os.path.dirname(__file__))
    # 1. Railway 注入的 git commit
    sha = os.environ.get('RAILWAY_GIT_COMMIT_SHA', '')
    if sha:
        base_ver = sha[:8]
    else:
        # 2. 尝试读取本地 git HEAD
        try:
            import subprocess
            result = subprocess.run(['git', 'rev-parse', '--short', 'HEAD'],
                                  capture_output=True, text=True, timeout=2, cwd=_base)
            if result.returncode == 0 and result.stdout.strip():
                base_ver = result.stdout.strip()
            else:
                base_ver = 'dev'
        except Exception:
            base_ver = 'dev'
    # 3. 加上 static 目录下最新修改文件的时间戳，确保静态文件修改后版本号变化
    try:
        import glob
        static_dir = os.path.join(_base, 'static')
        max_mtime = 0
        for f in glob.glob(os.path.join(static_dir, '**', '*.*'), recursive=True):
            try:
                mtime = os.path.getmtime(f)
                if mtime > max_mtime:
                    max_mtime = mtime
            except Exception:
                logger.warning("[silent] _get_static_version 忽略异常", exc_info=True)
        if max_mtime > 0:
            base_ver += '-' + str(int(max_mtime))
    except Exception:
        logger.warning("[silent] _get_static_version 忽略异常", exc_info=True)
    return base_ver

_STATIC_VERSION = _get_static_version()
_BOOT_TS = time.time()   # 进程启动时刻：启动后 10 分钟内页面响应带一次 Clear-Site-Data

# 应用版本号：唯一来源见 version.py（P4 版本治理）
from version import APP_VERSION
_app_start_time = __import__('time').time()

# 知识库模型（embedding + reranker）预热状态：端口先可用，模型在后台线程加载。
_KB_STATE = {'state': 'loading', 'ready_at': None, 'error': ''}
_BOOT_SECONDS = None

_LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'logs')
try:
    os.makedirs(_LOG_DIR, exist_ok=True)
    _log_handlers = [logging.StreamHandler(),
                     logging.handlers.RotatingFileHandler(
                         os.path.join(_LOG_DIR, 'app.log'), maxBytes=5 * 1024 * 1024,
                         backupCount=3, encoding='utf-8')]
except Exception:  # 无写权限时退回仅控制台，不影响启动
    _log_handlers = [logging.StreamHandler()]

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=_log_handlers
)
logger = logging.getLogger(__name__)

_SINGLE_INSTANCE_HANDLE = None


def _acquire_single_instance(retries=6, delay=1.0):
    """Windows 单实例锁：防止 watchdog 与启动脚本并发拉起多个进程。

    多进程会各自启动调度器，导致日报重复推送、日志重复写入（历史上出现过同一秒
    三份启动日志）。只在 `python app.py` 直接启动时启用，gunicorn 多 worker 不受影响。

    返回：mutex handle（已获得）/ False（已被占用）/ None（非 Windows 或无法判断）。
    """
    global _SINGLE_INSTANCE_HANDLE
    if os.name != 'nt':
        return None
    try:
        import ctypes
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.CreateMutexW(None, False, 'Local\\PotentialToolsApp')
        if not handle:
            return None
        for attempt in range(retries):
            rc = kernel32.WaitForSingleObject(handle, 0)
            if rc in (0x00000000, 0x00000080):   # WAIT_OBJECT_0 / WAIT_ABANDONED
                _SINGLE_INSTANCE_HANDLE = handle
                return handle
            # 旧进程可能仍在退出，短暂等待后重试
            if attempt < retries - 1:
                time.sleep(delay)
        kernel32.CloseHandle(handle)
        return False
    except Exception:
        logger.warning('单实例锁获取失败，按无锁模式启动', exc_info=True)
        return None


# 是否为本机唯一实例：决定后台线程（调度器/告警/备份/预热）是否启动。
# gunicorn 多 worker 时只有第一个 worker 会启动后台服务，其余 worker 只提供 HTTP。
_IS_SOLE_INSTANCE = _acquire_single_instance() is not False

if getattr(sys, 'frozen', False):
    base_dir = sys._MEIPASS
else:
    base_dir = os.path.abspath(os.path.dirname(__file__))

template_dir = os.path.join(base_dir, 'templates')
static_dir = os.path.join(base_dir, 'static')
app = Flask(__name__, template_folder=template_dir, static_folder=static_dir)

# 初始化数据库（确保 Railway/gunicorn 启动时自动创建表）
try:
    db.init_db()
    logger.info("数据库初始化完成")
except Exception as e:
    logger.error(f"数据库初始化失败: {e}")

# 实时语音识别 WebSocket 支持
sock = Sock(app)

# 启用 gzip 压缩（HTML/JSON/CSS/JS 响应自动压缩，减少传输量 60-80%）
Compress(app)  # 静态文件由WhiteNoise在WSGI层处理，不会到达Flask-Compress
app.config['COMPRESS_MIMETYPES'] = [
    'text/html', 'text/css', 'text/xml',
    'application/json', 'application/javascript',
    'application/xml', 'image/svg+xml',
]
app.config['COMPRESS_LEVEL'] = 6
app.config['COMPRESS_MIN_SIZE'] = 500  # 仅压缩大于500B的响应，避免小响应压缩开销

# 生产环境检测（需在 WhiteNoise 配置前定义）
# 注意：不要用「存在 PORT 环境变量」当生产标志——本地 IDE / 代理 / 打包工具经常
# 预设 PORT，一旦误判就会给 cookie 加上 Secure，http 访问时浏览器根本不回传，
# 表现为每次操作都像没登录、反复被踢回登录页。
_is_production = bool(
    os.environ.get('RAILWAY_STATIC_URL')
    or os.environ.get('RAILWAY_ENVIRONMENT')
    or os.environ.get('PT_PROD') == '1'
)

# Whitenoise: 直接服务静态文件，跳过Flask请求处理（性能提升10倍+）
# 静态资源都带 ?v=版本号 做 cache busting，可直接长缓存：
# 开发环境 0 会让每次切页面都重新校验几十个 JS/CSS（304 也要一次往返），
# 这里统一给 1 小时；改文件时 STATIC_VERSION 变化会生成新 URL，立即生效。
app.wsgi_app = WhiteNoise(
    app.wsgi_app,
    root=static_dir,
    prefix='/static/',
    max_age=31536000 if _is_production else 3600,
    # 开发环境打开 autorefresh：WhiteNoise 默认在启动时快照文件大小，
    # 之后直接改 js/css 会拿到「按旧长度截断」的响应（表现为改了不生效、
    # 浏览器报 Invalid or unexpected token），只能靠重启进程绕开。
    autorefresh=not _is_production,
)

# 静态资源 gzip：WhiteNoise 直出不过 Flask-Compress，文本资源原样传输
try:
    from static_gzip import StaticGzipMiddleware
    app.wsgi_app = StaticGzipMiddleware(app.wsgi_app)
except Exception as _e:  # 压缩层异常不应阻塞启动
    logger.warning(f"静态 gzip 中间件未启用: {_e}")

# 生产环境优化：关闭模板自动重载（避免每次请求检查文件修改时间）
app.config['TEMPLATES_AUTO_RELOAD'] = not _is_production
app.config['DEBUG'] = not _is_production
app.secret_key = auth.SESSION_SECRET

# Session 配置 — 确保登录状态持久化、跨页面共享
app.config['SESSION_PERMANENT'] = True
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=7)
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_SECURE'] = _is_production  # 仅 HTTPS 部署时启用
# 会话空闲超时已放宽到 12 小时（auth.SESSION_IDLE_TIMEOUT，可用 PT_SESSION_IDLE_MIN 调整）
logger.info(
    '会话配置: secret来源=%s 空闲超时=%s秒 cookie有效期=7天 secure=%s',
    auth.SESSION_SECRET_SOURCE, auth.SESSION_IDLE_TIMEOUT, app.config['SESSION_COOKIE_SECURE'],
)

# 静态文件缓存 — 生产环境长期缓存（带版本号cache busting），开发环境不缓存
app.config['SEND_FILE_MAX_AGE_DEFAULT'] = 31536000 if _is_production else 0

# Jinja2 字节码缓存 — 避免每次请求重新解析模板文件（解析速度提升5-10倍）
_jinja_cache_dir = '/dev/shm/jinja_cache' if _is_production else os.path.join(base_dir, '.jinja_cache')
os.makedirs(_jinja_cache_dir, exist_ok=True)

class _ShmBytecodeCache(BytecodeCache):
    """基于内存文件系统的Jinja2字节码缓存"""
    def __init__(self, directory):
        self.directory = directory
    def load_bytecode(self, bucket):
        f = os.path.join(self.directory, bucket.key)
        if os.path.exists(f):
            with open(f, 'rb') as fp:
                bucket.load_bytecode(fp)
    def dump_bytecode(self, bucket):
        f = os.path.join(self.directory, bucket.key)
        with open(f, 'wb') as fp:
            bucket.write_bytecode(fp)

app.jinja_env.bytecode_cache = _ShmBytecodeCache(_jinja_cache_dir)

# 阶段五性能优化：注册 API 响应时间统计 + 慢查询日志中间件
performance_middleware.register_performance_middleware(app)

# 性能优化：注册 gzip 响应压缩中间件
# compression_middleware.register_compression_middleware(app) # 禁用，与Flask-Compress冲突

# 配置 - Railway等云平台使用 /tmp 作为可写目录
if os.environ.get('RAILWAY_STATIC_URL') or os.environ.get('PORT'):
    _runtime_dir = '/tmp/toolbox'
else:
    _runtime_dir = base_dir

app.config['UPLOAD_FOLDER'] = os.path.join(_runtime_dir, 'uploads')
app.config['PDF_FOLDER'] = os.path.join(_runtime_dir, 'pdfs')
app.config['AI_CONFIG_FILE'] = os.path.join(_runtime_dir, 'ai_config.json')
app.config['MAX_CONTENT_LENGTH'] = 1024 * 1024 * 1024  # 1GB - 大文件(含截图的Excel/CR CSV)上传限制

os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
os.makedirs(app.config['PDF_FOLDER'], exist_ok=True)

# 注入模板上下文：当前用户信息（仅对模板渲染生效）
@app.context_processor
def inject_user():
    # 快速检查 session，避免无谓的字典构造
    csrf_token = security.generate_csrf_token()
    from version import version_label
    from services import org_profile
    base = dict(VERSION_LABEL=version_label('v'), VERSION_SHORT=version_label(''),
                # 前端只拿到展示所需的最小信息（临时账号前缀），不含域名等敏感配置
                ORG_PROFILE={'tempPrefixes': list(org_profile.temp_prefixes())},
                WATERMARK_BRAND=org_profile.watermark_brand())
    if not session.get('user_id'):
        return dict(base, current_user=None, is_logged_in=False, STATIC_VERSION=_STATIC_VERSION,
                    APP_VERSION=APP_VERSION, csrf_token=csrf_token)
    return dict(
        base,
        current_user={
            'id': session.get('user_id'),
            'name': session.get('user_name', ''),
            'email': session.get('user_email', ''),
            'avatar': session.get('user_avatar', ''),
            'provider': session.get('user_provider', ''),
            'is_admin': session.get('user_is_admin', False),
            'nickname': session.get('user_nickname', ''),
            'department': session.get('user_department', ''),
            'role': session.get('user_role', 'member'),
            'skills': session.get('user_skills', []),
        },
        is_logged_in=True,
        STATIC_VERSION=_STATIC_VERSION,
        APP_VERSION=APP_VERSION,
        csrf_token=csrf_token,
    )


# ==================== 登录拦截 ====================
# 允许无需登录即可访问的路径前缀（按频率排序，命中即返回）
_PUBLIC_EXACT_PATHS = frozenset({'/login', '/health', '/favicon.ico', '/privacy',
                                 '/m', '/m/entry', '/m/gate'})
_PUBLIC_PREFIX_PATHS = (
    '/static/', '/assets/', '/auth/', '/api/merit', '/api/user/preferences',
    '/api/upload-audio', '/api/transcription-status', '/api/ai-models',
    '/api/ai-config', '/api/ai-test', '/api/ai-chat', '/api/test-report-ai-stream',
    '/api/excel-analyze-ai-stream', '/api/generate-minutes-stream',
    '/api/weekly-report-stream', '/api/translate', '/api/translate/stream',
    '/api/notes/sync', '/api/docs', '/api/upload-init', '/api/upload-chunk',
    '/api/upload-complete', '/ws/', '/share/', '/desktop/',
)

@app.before_request
def require_login():
    """P1优化：统一前置中间件（登录+游客+安全+限流+日志，5合1）"""
    path = request.path
    # v13.4.1 公网隧道（手机远程控制）访问闸门：经隧道进来的请求只放行手机极简页及其接口，
    # 其余页面/接口（设置、数据源、管理、邮件、计划库等）一律 404，避免整站暴露在公网。
    try:
        from services import mobile_access as _ma
        if _ma.is_tunnel_request(request.headers) and not _ma.tunnel_path_allowed(path):
            if path.startswith('/api/'):
                return jsonify({'error': 'Not Found'}), 404
            return Response('Not Found', status=404, mimetype='text/plain')
    except Exception:
        logger.debug('[silent] mobile tunnel gate check failed', exc_info=True)
    _maybe_cleanup()
    request_logger.before_request_log()
    is_public = path in _PUBLIC_EXACT_PATHS or any(path.startswith(p) for p in _PUBLIC_PREFIX_PATHS)

    if not is_public and not session.get('user_id') and not auth.ALLOW_GUEST:
        session['next_url'] = path if (path != '/' and not path.startswith('/api/')) else '/'
        if path.startswith('/api/'):
            return jsonify({'error': '请先登录', 'need_login': True}), 401
        return redirect(url_for('login_page'))

    user = auth.get_current_user()
    if user:
        g.user = user
    elif not is_public and not auth.is_guest_allowed(path):
        if path.startswith('/api/'):
            return jsonify({'error': '请先登录', 'need_login': True}), 401
        return redirect('/login')

    if session.get('user_id') and auth.check_session_timeout():
        token = session.get('session_token')
        if token: db.delete_user_session(token)
        uid = session.get('user_id')
        db.add_audit_log(uid, 'session_timeout', target_type='user', target_id=uid,
                         ip=request.remote_addr or '', user_agent=request.headers.get('User-Agent', ''),
                         details='会话空闲超时自动登出')
        session.clear()
        if path.startswith('/api/'):
            return jsonify({'error': '会话已超时，请重新登录', 'need_login': True}), 401
        return redirect(url_for('login_page'))

    csrf_result = security.csrf_protect()
    if csrf_result is not None:
        return csrf_result
    return rate_limiter.check_rate_limit()


# ==================== 定期清理 ====================
_last_cleanup_time = 0
_CLEANUP_INTERVAL = 3600  # 1小时清理一次

def _maybe_cleanup():
    """定期清理过期的后台任务和上传会话"""
    global _last_cleanup_time
    now = time.time()
    if now - _last_cleanup_time < _CLEANUP_INTERVAL:
        return
    _last_cleanup_time = now
    try:
        db.cleanup_old_tasks(max_age_hours=6)
        db.cleanup_old_activity(max_age_days=90)
        # 阶段四安全加固：清理登录尝试（24h）、审计日志（90天）、过期会话、软删除用户（30天）
        db.cleanup_old_login_attempts(max_age_hours=24)
        db.cleanup_old_audit_logs(max_age_days=90)
        db.cleanup_expired_sessions()
        db.purge_expired_deleted_users(grace_days=30)
        logger.info("清理过期任务、活动记录和安全数据完成")
    except Exception as e:
        logger.error(f"清理过期任务失败: {e}")


# ==================== 全局错误处理 ====================
@app.errorhandler(413)
def request_entity_too_large(error):
    """文件超过 MAX_CONTENT_LENGTH 时返回 JSON 而非默认 HTML 页面"""
    return jsonify({'error': f'文件过大，最大支持 {app.config["MAX_CONTENT_LENGTH"] // 1024 // 1024}MB'}), 413

@app.errorhandler(429)
def too_many_requests(error):
    """速率限制触发时返回 JSON"""
    return jsonify({'error': '请求过于频繁，请稍后重试'}), 429

@app.errorhandler(500)
def internal_server_error(error):
    """服务器内部错误返回 JSON 而非默认 HTML 页面"""
    logger.error(f"500错误: {traceback.format_exc()}")
    return jsonify({'error': '服务器内部错误，请稍后重试'}), 500

@app.errorhandler(Exception)
def handle_exception(error):
    """捕获所有未处理异常，返回 JSON（不泄露内部错误详情）

    HTTPException（404/405/400 等）保留原有语义，不能一律包成 500：
    路径写错、方法不允许这类客户端错误被报成"服务器内部错误"会误导排障，
    也会让调用方把不该重试的请求反复重试。
    """
    from werkzeug.exceptions import HTTPException
    if isinstance(error, HTTPException):
        code = error.code or 500
        if code >= 500:
            logger.error(f"未处理异常: {traceback.format_exc()}")
        wants_json = (
            request.path.startswith('/api/')
            or request.accept_mimetypes.best == 'application/json'
        )
        message = {404: '请求的资源不存在', 405: '该路径不支持此请求方法'}.get(code) \
            or error.description or error.name
        if not wants_json and code in (404, 405):
            return (
                '<!DOCTYPE html><html lang="zh-CN"><meta charset="utf-8">'
                '<meta name="color-scheme" content="dark">'
                '<title>%d</title><body style="font-family:system-ui;padding:60px 24px;'
                'background:#0b0d14;color:#eef0f5;min-height:100vh;margin:0">'
                '<h1 style="font-size:28px;margin:0 0 8px;font-weight:600">%d</h1>'
                '<p style="color:#a3a9b8;margin:0">%s</p></body></html>'
                % (code, code, message),
                code,
                {'Content-Type': 'text/html; charset=utf-8'},
            )
        return jsonify({
            'error': message,
            'status_code': code,
        }), code
    logger.error(f"未处理异常: {traceback.format_exc()}")
    # 安全：生产环境不返回详细错误信息，仅记录日志
    return jsonify({'error': '服务器内部错误，请稍后重试'}), 500










@app.after_request
def apply_rate_limit_headers(response):
    """添加限流响应头"""
    return rate_limiter.add_rate_limit_headers(response)


@app.after_request
def log_request_end(response):
    """记录结构化请求日志"""
    return request_logger.after_request_log(response)


@app.after_request
def add_cache_headers(response):
    """为静态资源添加缓存头，减少重复下载，并添加安全响应头"""
    path = request.path
    has_version = request.args.get('v') is not None
    # Service Worker 脚本必须每次导航都回源校验，否则改了逻辑要等 1 小时才生效
    if path == '/static/sw.js':
        response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
        response.headers['Pragma'] = 'no-cache'
    # JS/CSS 文件：带版本号时缓存1年（immutable），否则缓存1小时
    elif path.startswith('/static/') and (path.endswith('.js') or path.endswith('.css')):
        if has_version:
            response.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
        else:
            response.headers['Cache-Control'] = 'public, max-age=3600, must-revalidate'
    # 其他静态文件：带版本号缓存1年，否则缓存1天
    elif path.startswith('/static/') or path.startswith('/assets/'):
        if has_version:
            response.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
        else:
            response.headers['Cache-Control'] = 'public, max-age=86400'
    # API 响应不缓存
    elif path.startswith('/api/'):
        response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    # HTML 页面 — 页面 HTML 里嵌的是「当前会话」的 CSRF token，
    # 任何缓存复用（浏览器 max-age、bfcache、Service Worker）都会让 token 变旧，
    # 表现为 POST 全 403 + 前端反复刷新。这里一律不缓存。
    elif response.headers.get('Content-Type', '').startswith('text/html'):
        response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Vary'] = 'Accept-Encoding'
        # 进程启动后的 10 分钟内，每个页面响应都带一次清缓存指令（含 Service Worker 的
        # Cache Storage）。否则旧 SW 会继续拿旧 HTML（带上一会话的 CSRF token）响应导航，
        # 造成「403 → 刷新 → 还是旧页面 → 再 403」的死循环。窗口过后自动停止，不影响离线能力。
        if time.time() - _BOOT_TS < 600:
            response.headers['Clear-Site-Data'] = '"cache"'
    elif response.headers.get('ETag'):
        response.headers['Vary'] = 'Accept-Encoding'

    # 安全响应头（适用于所有响应）
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'SAMEORIGIN'
    response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
    response.headers['X-XSS-Protection'] = '1; mode=block'
    response.headers['Permissions-Policy'] = 'camera=(), microphone=(), geolocation=()'
    # HSTS — 仅在 HTTPS 环境下生效
    if request.is_secure:
        response.headers['Strict-Transport-Security'] = 'max-age=31536000; includeSubDomains'

    return response


@app.after_request
def record_for_alerting(response):
    """记录请求指标供告警系统使用（错误率、延迟统计）"""
    try:
        start = getattr(g, '_perf_start_time', None)
        if start is not None:
            duration_ms = (time.perf_counter() - start) * 1000
        else:
            duration_ms = 0
        alerting.record_request(response.status_code, duration_ms)
    except Exception:
        logger.warning("[silent] record_for_alerting 忽略异常", exc_info=True)
    return response


# Register Blueprints (v5.0 之前的旧 Blueprint)
try:
    from bp_ai import register as register_ai_bp
    register_ai_bp(app)
except ImportError as e:
    logger.warning(f"bp_ai Blueprint 加载失败: {e}")

try:
    from bp_user import register as register_user_bp
    register_user_bp(app)
except ImportError as e:
    logger.warning(f"bp_user Blueprint 加载失败: {e}")


# 认证装饰器统一从 auth 模块导入（供旧代码引用）
from auth import login_required, login_required_or_guest


# ==================== 认证路由 ====================

@app.route('/login')
def login_page():
    """登录页面"""
    error = request.args.get('error', '')
    return render_template('login.html',
                           error=error,
                           allow_guest=auth.ALLOW_GUEST,
                           wechat_configured=auth.is_configured('wechat'))


# ==================== 桌面悬浮窗（本地免密登录） ====================
# 悬浮窗启动器（desktop_assistant.py）每次启动生成随机 token 写入运行时 data 目录，
# 仅本机进程可读；/desktop/entry?token=... 校验后为本机用户建立免空闲超时的会话。
_DESKTOP_TOKEN_FILE = 'desktop_token.json'


def _desktop_runtime_dir():
    env = os.environ.get('DB_DIR', '').strip()
    if env:
        return env
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data')


@app.route('/desktop/entry')
def desktop_entry():
    """桌面悬浮窗入口：校验本机一次性 token 后直接登录并跳转知识库精简界面"""
    token = request.args.get('token', '') or ''
    path = os.path.join(_desktop_runtime_dir(), _DESKTOP_TOKEN_FILE)
    try:
        with open(path, 'r', encoding='utf-8') as fh:
            info = json.load(fh)
    except Exception:
        info = None
    expected = (info or {}).get('token', '') or ''
    if not token or not expected or not hmac.compare_digest(str(token), str(expected)):
        return redirect(url_for('login_page'))
    try:
        uid = int((info or {}).get('user_id') or 1)
    except (TypeError, ValueError):
        uid = 1
    user = db.get_user_by_id(uid)
    if not user or db.is_user_deleted(uid):
        return redirect(url_for('login_page'))
    session.clear()
    session.permanent = True
    session['user_id'] = user['id']
    session['user_name'] = user.get('name') or user.get('username') or ''
    session['user_email'] = user.get('email') or ''
    session['user_avatar'] = user.get('avatar') or ''
    session['user_provider'] = user.get('provider') or 'local'
    session['user_is_admin'] = bool(user.get('is_admin', 0))
    session['user_nickname'] = user.get('nickname') or ''
    session['user_department'] = user.get('department') or ''
    session['user_role'] = user.get('role') or 'member'
    session['user_skills'] = user.get('skills') if isinstance(user.get('skills'), list) else []
    session['session_token'] = 'desktop-' + secrets.token_urlsafe(16)
    session['last_activity'] = time.time()
    # 记住登录：不受空闲超时约束，也不写入活跃会话表，避免把浏览器端会话挤下线
    session['remember_me'] = True
    security.generate_csrf_token()
    return redirect('/knowledge-base?floating=1')


@app.route('/api/auth/register', methods=['POST'])
def api_auth_register():
    """账号密码注册 API"""
    return auth.register()


@app.route('/api/auth/login', methods=['POST'])
def api_auth_login():
    """账号密码登录 API"""
    return auth.login()


@app.route('/api/auth/logout', methods=['POST'])
def api_auth_logout():
    """退出登录 API"""
    return auth.logout_api()


@app.route('/auth/wechat')
def auth_wechat():
    """发起微信OAuth登录"""
    return auth.wechat_login()


@app.route('/auth/wechat/callback')
def auth_wechat_callback():
    """微信OAuth回调"""
    return auth.wechat_callback()


@app.route('/auth/feishu')
def auth_feishu():
    """发起飞书OAuth登录"""
    return auth.feishu_login()


@app.route('/auth/feishu/callback')
def auth_feishu_callback():
    """飞书OAuth回调"""
    return auth.feishu_callback()


@app.route('/auth/google')
def auth_google():
    """发起Google OAuth登录"""
    return auth.google_login()


@app.route('/auth/google/callback')
def auth_google_callback():
    """Google OAuth回调"""
    return auth.google_callback()


@app.route('/auth/logout')
def auth_logout():
    """退出登录"""
    return auth.logout()


# ==================== 健康检查（供 Railway/K8s 使用） ====================
@app.route('/agent')
def agent_page():
    """AI Agent 2.0 页面"""
    return render_template('agent.html')


@app.route('/data-sources')
def data_sources_page():
    """数据源管理页面"""
    return render_template('data_sources.html', nav_title='数据源管理')


@app.route('/workspaces')
def workspaces_page():
    """团队协作空间页面"""
    return render_template('workspaces.html', nav_title='团队协作空间')


@app.route('/alerts')
def alerts_page():
    """智能预警仪表盘页面"""
    return render_template('alerts.html')


def _edart_health():
    """eDart 请求层计数（P1-2）：请求量、缓存命中率、限流次数。"""
    try:
        from services import edart_cache
        return edart_cache.stats()
    except Exception:
        return {'enabled': False}


@app.route('/health')
def health_check():
    """健康检查端点 — 无需认证，返回应用状态详情"""
    import os, time, psutil
    try:
        db_status = 'ok'
        try:
            if hasattr(db, 'check_db'):
                db.check_db()
            else:
                with db.contextmanager() as conn:
                    conn.execute('SELECT 1').fetchone()
        except Exception:
            db_status = 'error'
        process = psutil.Process(os.getpid())
        mem_info = process.memory_info()
        return jsonify({
            'status': 'ok',
            'service': 'potential-tools',
            'version': APP_VERSION,
            'uptime_seconds': int(time.time() - _app_start_time),
            'database': db_status,
            'memory_mb': round(mem_info.rss / 1024 / 1024, 1),
            'cpu_percent': process.cpu_percent(interval=0.1),
            'cache_entries': len(ttl_cache._cache) if 'ttl_cache' in dir() else 0,
            'components': {
                'knowledge': _KB_STATE.get('state', 'unknown'),
            },
            'edart': _edart_health(),
            'boot_seconds': _BOOT_SECONDS,
            'knowledge_ready_at': _KB_STATE.get('ready_at'),
            'timestamp': int(time.time())
        }), 200
    except Exception as e:
        return jsonify({'status': 'error', 'service': 'potential-tools', 'error': str(e)}), 500


# ==================== 异步任务 API ====================
@app.route('/api/async/status/<task_id>')
def async_task_status(task_id):
    """查询异步任务状态"""
    status = async_tasks.get_task_status(task_id)
    if not status:
        return jsonify({'error': '任务不存在'}), 404
    return jsonify(status)


@app.route('/api/async/result/<task_id>')
def async_task_result(task_id):
    """获取异步任务结果（支持等待 timeout 秒）"""
    timeout = float(request.args.get('timeout', 0))
    try:
        result = async_tasks.get_task_result(task_id, timeout=timeout)
        status = async_tasks.get_task_status(task_id)
        return jsonify({'status': status['status'] if status else 'unknown', 'result': result})
    except Exception as e:
        return jsonify({'status': 'failed', 'error': str(e)}), 500


@app.route('/api/async/stats')
def async_task_stats():
    """获取异步任务队列统计"""
    return jsonify(async_tasks.get_queue_stats())


# ==================== Agent 2.0 API ====================
@app.route('/api/agent/tools')
def agent_list_tools():
    """列出所有可用的Agent工具"""
    from services.agent_engine import tool_registry
    tools = tool_registry.list_tools()
    return jsonify([
        {'name': t.name, 'description': t.description, 'category': t.category,
         'requires_confirmation': t.requires_confirmation, 'parameters': t.parameters}
        for t in tools
    ])


@app.route('/api/agent/run', methods=['POST'])
def agent_run():
    """运行Agent任务（同步执行，返回完整执行结果）；支持附带图片（image_data=base64）"""
    data = request.get_json(force=True, silent=True) or {}
    task = data.get('task', '').strip()
    if not task:
        return jsonify({'error': '请输入任务描述'}), 400

    # 创建执行上下文
    ctx = agent_engine.create_context(task)

    # 附带图片：解码保存到临时文件，注入上下文
    if data.get('image_data'):
        _save_agent_image(ctx, data.get('image_data'), data.get('image_name') or '')

    # 任务规划
    steps = agent_engine.plan(ctx)
    if not steps:
        return jsonify({'error': '无法规划任务，请检查任务描述', 'context': ctx.to_dict()}), 400

    # 带图时，把 analyze_image 步骤强制前置，保证先识别图片
    if ctx.data.get('image_path') and not any(s.tool_name == 'analyze_image' for s in ctx.steps):
        ctx.steps.insert(0, ExecutionStep(
            tool_name='analyze_image',
            tool_input={'image_path': '@attach'},
            reasoning='识别用户附带的图片'
        ))

    # 执行所有步骤
    def on_step(ctx, step):
        pass  # 可以在这里添加进度回调

    ctx = agent_engine.execute_all(ctx, on_step_complete=on_step)

    return jsonify(ctx.to_dict())


@app.route('/api/agent/run_async', methods=['POST'])
def agent_run_async():
    """异步运行Agent任务，返回task_id，用轮询获取结果；支持附带图片"""
    data = request.get_json(force=True, silent=True) or {}
    task = data.get('task', '').strip()
    if not task:
        return jsonify({'error': '请输入任务描述'}), 400

    ctx = agent_engine.create_context(task)
    if data.get('image_data'):
        _save_agent_image(ctx, data.get('image_data'), data.get('image_name') or '')

    def _run_agent(_ctx):
        agent_engine.plan(_ctx)
        if _ctx.data.get('image_path') and not any(s.tool_name == 'analyze_image' for s in _ctx.steps):
            _ctx.steps.insert(0, ExecutionStep(
                tool_name='analyze_image',
                tool_input={'image_path': '@attach'},
                reasoning='识别用户附带的图片'
            ))
        agent_engine.execute_all(_ctx)
        return _ctx.to_dict()

    task_id = async_tasks.submit_task(_run_agent, ctx)
    return jsonify({'task_id': task_id, 'status': 'pending'})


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


@app.route('/api/agent/status/<agent_id>')
def agent_status(agent_id):
    """查询Agent执行状态"""
    ctx = agent_engine.contexts.get(agent_id)
    if not ctx:
        return jsonify({'error': 'Agent不存在'}), 404
    return jsonify(ctx.to_dict())


@app.route('/api/agent/confirm/<agent_id>/<int:step_index>', methods=['POST'])
def agent_confirm_step(agent_id, step_index):
    """用户确认/拒绝某个步骤"""
    data = request.get_json(force=True, silent=True) or {}
    confirmed = data.get('confirmed', True)
    ctx = agent_engine.contexts.get(agent_id)
    if not ctx:
        return jsonify({'error': 'Agent不存在'}), 404

    step = agent_engine.confirm_step(ctx, step_index, confirmed)
    if not step:
        return jsonify({'error': '步骤不存在'}), 404

    # 如果还有后续步骤，继续执行
    if step.status in (StepStatus.COMPLETED.value, StepStatus.SKIPPED.value):
        remaining = ctx.steps[step_index + 1:]
        if remaining and ctx.status == AgentStatus.EXECUTING.value:
            for i in range(step_index + 1, len(ctx.steps)):
                s = agent_engine.execute_step(ctx, i)
                if s.status in (StepStatus.NEEDS_CONFIRMATION.value, StepStatus.FAILED.value):
                    break
            if all(s.status == StepStatus.COMPLETED.value for s in ctx.steps):
                ctx.status = AgentStatus.COMPLETED.value
                ctx.completed_at = __import__('time').time()

    return jsonify(ctx.to_dict())


# ==================== Agent 记忆 API ====================
@app.route('/api/agent/memory', methods=['GET'])
def agent_list_memory():
    """获取用户的所有记忆"""
    from services.agent_memory import load_memories
    memory_type = request.args.get('type')
    memories = load_memories()
    if memory_type:
        memories = [m for m in memories if m['type'] == memory_type]
    return jsonify({'status': 'success', 'data': memories})


@app.route('/api/agent/memory', methods=['POST'])
def agent_add_memory():
    """添加一条记忆"""
    from services.agent_memory import add_memory
    data = request.get_json(force=True, silent=True) or {}
    content = data.get('content', '').strip()
    if not content:
        return jsonify({'error': '记忆内容不能为空'}), 400
    memory_type = data.get('type', 'other')
    title = data.get('title')
    metadata = data.get('metadata', {})
    memory = add_memory(content, memory_type, title, metadata=metadata)
    return jsonify({'status': 'success', 'data': memory})


@app.route('/api/agent/memory/<memory_id>', methods=['DELETE'])
def agent_delete_memory(memory_id):
    """删除一条记忆"""
    from services.agent_memory import delete_memory
    success = delete_memory(memory_id)
    if success:
        return jsonify({'status': 'success'})
    return jsonify({'error': '记忆不存在'}), 404


@app.route('/api/agent/memory/search', methods=['GET'])
def agent_search_memory():
    """搜索记忆"""
    from services.agent_memory import search_memories
    query = request.args.get('q', '').strip()
    memory_type = request.args.get('type')
    limit = int(request.args.get('limit', 10))
    if not query:
        return jsonify({'error': '搜索关键词不能为空'}), 400
    results = search_memories(query, memory_type, limit=limit)
    return jsonify({'status': 'success', 'data': results})


# ==================== Agent 免确认设置 API ====================
@app.route('/api/agent/skip-confirmation', methods=['GET'])
def agent_get_skip_confirmation():
    """获取跳过确认的工具列表"""
    from services.agent_memory import get_skip_confirmation_tools
    tools = get_skip_confirmation_tools()
    return jsonify({'status': 'success', 'data': tools})


@app.route('/api/agent/skip-confirmation', methods=['POST'])
def agent_set_skip_confirmation():
    """设置某个工具是否跳过确认"""
    from services.agent_memory import set_skip_confirmation
    data = request.get_json(force=True, silent=True) or {}
    tool_name = data.get('tool_name', '').strip()
    skip = data.get('skip', True)
    if not tool_name:
        return jsonify({'error': '工具名称不能为空'}), 400
    set_skip_confirmation(tool_name, skip)
    return jsonify({'status': 'success', 'tool': tool_name, 'skip': skip})


# ==================== 数据源管理 API ====================
@app.route('/api/data-sources')
def list_data_sources():
    """列出所有数据源"""
    type_filter = request.args.get('type')
    sources = data_source_manager.list_sources(type_filter)
    return jsonify([s.to_dict() for s in sources])


@app.route('/api/data-sources', methods=['POST'])
def add_data_source():
    """添加数据源"""
    data = request.get_json(force=True, silent=True) or {}
    name = data.get('name', '').strip()
    ds_type = data.get('type', 'generic')
    config = data.get('config', {})
    sync_interval = int(data.get('sync_interval_minutes', 60))

    if not name:
        return jsonify({'error': '请输入数据源名称'}), 400

    src = data_source_manager.add_source(name, ds_type, config, sync_interval)
    return jsonify(src.to_dict()), 201


@app.route('/api/data-sources/<source_id>', methods=['PUT'])
def update_data_source(source_id):
    """更新数据源"""
    data = request.get_json(force=True, silent=True) or {}
    src = data_source_manager.update_source(source_id, **data)
    if not src:
        return jsonify({'error': '数据源不存在'}), 404
    return jsonify(src.to_dict())


@app.route('/api/data-sources/<source_id>', methods=['DELETE'])
def delete_data_source(source_id):
    """删除数据源"""
    success = data_source_manager.delete_source(source_id)
    if not success:
        return jsonify({'error': '数据源不存在'}), 404
    return jsonify({'success': True})


@app.route('/api/data-sources/<source_id>/test', methods=['POST'])
def test_data_source(source_id):
    """测试数据源连接"""
    result = data_source_manager.test_connection(source_id)
    return jsonify(result)


@app.route('/api/data-sources/<source_id>/sync', methods=['POST'])
def sync_data_source(source_id):
    """同步数据源"""
    result = data_source_manager.sync_source(source_id)
    return jsonify(result)


@app.route('/api/data-sources/stats')
def data_sources_stats():
    """获取数据源统计"""
    return jsonify(data_source_manager.get_sync_stats())


@app.route('/api/data-sources/types')
def data_source_types():
    """获取支持的数据源类型"""
    return jsonify([
        {'type': 'jira', 'name': 'Jira / eDart', 'icon': '🐛', 'description': '缺陷跟踪系统，自动拉取CR'},
        {'type': 'git', 'name': 'Git', 'icon': '📦', 'description': '代码仓库，关联提交与CR'},
        {'type': 'cicd', 'name': 'CI/CD', 'icon': '🔄', 'description': '持续集成，构建状态监控'},
        {'type': 'generic', 'name': '通用', 'icon': '🔧', 'description': '通用数据源配置'}
    ])


# ==================== 团队协作空间 API ====================
@app.route('/api/workspaces')
def list_workspaces():
    """列出工作空间"""
    user_id = request.args.get('user_id')
    workspaces = workspace_manager.list_workspaces(user_id)
    return jsonify([w.to_dict() for w in workspaces])


@app.route('/api/workspaces', methods=['POST'])
def create_workspace():
    """创建工作空间"""
    data = request.get_json(force=True, silent=True) or {}
    name = data.get('name', '').strip()
    if not name:
        return jsonify({'error': '请输入工作空间名称'}), 400
    # 从session获取当前用户
    user_id = session.get('user_id', 'anonymous')
    username = session.get('username', '匿名用户')
    ws = workspace_manager.create_workspace(name, user_id, username, data.get('description', ''))
    return jsonify(ws.to_dict()), 201


@app.route('/api/workspaces/<workspace_id>/members', methods=['POST'])
def add_workspace_member(workspace_id):
    """添加工作空间成员"""
    data = request.get_json(force=True, silent=True) or {}
    success = workspace_manager.add_member(
        workspace_id,
        data.get('user_id', ''),
        data.get('username', ''),
        data.get('role', WorkspaceRole.VIEWER.value)
    )
    if not success:
        return jsonify({'error': '添加失败，成员可能已存在'}), 400
    return jsonify({'success': True})


@app.route('/api/workspaces/<workspace_id>/members/<user_id>', methods=['PUT'])
def update_workspace_member(workspace_id, user_id):
    """更新成员角色"""
    data = request.get_json(force=True, silent=True) or {}
    success = workspace_manager.update_member_role(workspace_id, user_id, data.get('role', 'viewer'))
    if not success:
        return jsonify({'error': '成员不存在'}), 404
    return jsonify({'success': True})


@app.route('/api/workspaces/<workspace_id>/members/<user_id>', methods=['DELETE'])
def remove_workspace_member(workspace_id, user_id):
    """移除成员"""
    success = workspace_manager.remove_member(workspace_id, user_id)
    if not success:
        return jsonify({'error': '成员不存在'}), 404
    return jsonify({'success': True})


@app.route('/api/workspaces/<workspace_id>/comments')
def list_workspace_comments(workspace_id):
    """列出评论"""
    target_type = request.args.get('target_type')
    target_id = request.args.get('target_id')
    comments = workspace_manager.list_comments(workspace_id, target_type, target_id)
    return jsonify([c.to_dict() for c in comments])


@app.route('/api/workspaces/<workspace_id>/comments', methods=['POST'])
def add_workspace_comment(workspace_id):
    """添加评论"""
    data = request.get_json(force=True, silent=True) or {}
    user_id = session.get('user_id', 'anonymous')
    username = session.get('username', '匿名用户')
    comment = workspace_manager.add_comment(
        workspace_id,
        data.get('target_type', ''),
        data.get('target_id', ''),
        user_id,
        username,
        data.get('content', '')
    )
    return jsonify(comment.to_dict()), 201


@app.route('/api/workspaces/<workspace_id>/comments/<comment_id>/resolve', methods=['POST'])
def resolve_workspace_comment(workspace_id, comment_id):
    """标记评论已解决"""
    data = request.get_json(force=True, silent=True) or {}
    success = workspace_manager.resolve_comment(comment_id, data.get('resolved', True))
    if not success:
        return jsonify({'error': '评论不存在'}), 404
    return jsonify({'success': True})


# ==================== 智能预警 API ====================
@app.route('/api/alerts')
def list_alerts():
    """列出预警"""
    project_key = request.args.get('project_key')
    status = request.args.get('status')
    severity = request.args.get('severity')
    alerts = alert_manager.list_alerts(project_key, status, severity)
    return jsonify([a.to_dict() for a in alerts[:50]])  # 最多返回50条


@app.route('/api/alerts/stats')
def alerts_stats():
    """获取预警统计"""
    return jsonify(alert_manager.get_alert_stats())


@app.route('/api/alerts/<alert_id>/acknowledge', methods=['POST'])
def acknowledge_alert(alert_id):
    """确认预警"""
    success = alert_manager.acknowledge_alert(alert_id)
    if not success:
        return jsonify({'error': '预警不存在'}), 404
    return jsonify({'success': True})


@app.route('/api/alerts/<alert_id>/resolve', methods=['POST'])
def resolve_alert(alert_id):
    """解决预警"""
    success = alert_manager.resolve_alert(alert_id)
    if not success:
        return jsonify({'error': '预警不存在'}), 404
    return jsonify({'success': True})


@app.route('/api/alerts/predict-trend', methods=['POST'])
def predict_trend():
    """趋势预测"""
    data = request.get_json(force=True, silent=True) or {}
    values = data.get('values', [])
    steps = int(data.get('steps', 3))
    if not values:
        return jsonify({'error': '请提供数据序列'}), 400
    points = [(i, v) for i, v in enumerate(values)]
    regression = trend_predictor.linear_regression(points)
    predictions = trend_predictor.predict_next(values, steps)
    return jsonify({'regression': regression, 'predictions': predictions, 'input_values': values})


@app.route('/api/alerts/detect-anomaly', methods=['POST'])
def detect_anomaly():
    """异常检测"""
    data = request.get_json(force=True, silent=True) or {}
    values = data.get('values', [])
    threshold = float(data.get('threshold', 2.0))
    if not values:
        return jsonify({'error': '请提供数据序列'}), 400
    anomalies = anomaly_detector.detect(values, threshold)
    return jsonify({'anomalies': anomalies, 'total': len(values), 'anomaly_count': len(anomalies)})


@app.route('/api/alerts/assess-milestone', methods=['POST'])
def assess_milestone():
    """过点风险评估"""
    data = request.get_json(force=True, silent=True) or {}
    result = milestone_risk_assessor.assess(
        unresolved_bc=int(data.get('unresolved_bc', 0)),
        blocker_count=int(data.get('blocker_count', 0)),
        critical_count=int(data.get('critical_count', 0)),
        days_to_milestone=int(data.get('days_to_milestone', 7)),
        daily_fix_rate=float(data.get('daily_fix_rate', 5.0))
    )
    return jsonify(result)


@app.route('/api/alerts/rules')
def list_alert_rules():
    """列出预警规则"""
    return jsonify([r.to_dict() for r in alert_manager.list_rules()])


@app.route('/api/alerts/rules', methods=['POST'])
def create_alert_rule():
    """创建预警规则"""
    data = request.get_json(force=True, silent=True) or {}
    name = data.get('name', '').strip()
    if not name:
        return jsonify({'error': '请输入规则名称'}), 400
    rule = alert_manager.add_rule(name, data.get('type', 'custom'), data.get('condition', {}), data.get('severity', 'warning'))
    return jsonify(rule.to_dict()), 201


# ==================== 全局搜索 API ====================
@app.route('/api/search')
def global_search_api():
    """全局搜索（跨工具）"""
    query = request.args.get('q', '').strip()
    sources = request.args.get('sources')
    source_list = sources.split(',') if sources else None
    limit = int(request.args.get('limit', 20))

    if not query:
        return jsonify({'query': '', 'total': 0, 'results': [], 'by_source': {}})

    result = global_search.search(query, source_list, limit)
    return jsonify(result)


@app.route('/api/search/suggestions')
def search_suggestions():
    """获取搜索建议"""
    query = request.args.get('q', '').strip()
    suggestions = global_search.get_search_suggestions(query)
    return jsonify({'query': query, 'suggestions': suggestions})


# ==================== 开放 API（v1） ====================
@app.route('/api/v1/health')
def open_api_health():
    """开放API健康检查"""
    return jsonify({
        'service': 'Potential Tools API',
        'version': APP_VERSION,
        'status': 'ok',
        'endpoints': {
            'projects': '/api/v1/projects',
            'alerts': '/api/v1/alerts',
            'search': '/api/v1/search',
            'agent': '/api/v1/agent/run'
        }
    })


@app.route('/api/v1/projects')
def open_api_projects():
    """开放API：项目列表"""
    # 返回已缓存的项目列表
    projects = []
    try:
        from services.project_assistant import _snap_path
        data_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'data', 'project_cache')
        if os.path.exists(data_dir):
            for filename in os.listdir(data_dir):
                if filename.endswith('.json'):
                    projects.append({'project_key': filename.replace('.json', ''), 'has_cache': True})
    except Exception:
        logger.warning("[silent] open_api_projects 忽略异常", exc_info=True)
    return jsonify({'projects': projects, 'total': len(projects)})


@app.route('/api/v1/search')
def open_api_search():
    """开放API：全局搜索"""
    query = request.args.get('q', '').strip()
    if not query:
        return jsonify({'error': '请提供搜索关键词 q'}), 400
    result = global_search.search(query, limit=10)
    return jsonify(result)


# ==================== Pipeline 临时数据存储（替代 localStorage，突破 5MB 限制）====================
import time as _time
import uuid as _uuid
_PIPELINE_STORE = {}  # {id: {data, expire_at}}
_PIPELINE_TTL = 600  # 10分钟过期

def _cleanup_pipeline():
    """清理过期的临时数据"""
    now = _time.time()
    expired = [k for k, v in _PIPELINE_STORE.items() if v['expire_at'] < now]
    for k in expired:
        del _PIPELINE_STORE[k]

@app.route('/api/pipeline/store', methods=['POST'])
def pipeline_store():
    """存储临时数据，返回 ID。用于跨页面大数据传递（替代 localStorage）"""
    _cleanup_pipeline()
    data = request.get_json(force=True, silent=True)
    if not data:
        return jsonify({'error': '无效数据'}), 400
    pid = _uuid.uuid4().hex[:16]
    _PIPELINE_STORE[pid] = {
        'data': data,
        'expire_at': _time.time() + _PIPELINE_TTL
    }
    return jsonify({'id': pid, 'expires_in': _PIPELINE_TTL})

@app.route('/api/pipeline/get/<pid>')
def pipeline_get(pid):
    """获取临时数据（一次性，获取后删除）"""
    _cleanup_pipeline()
    item = _PIPELINE_STORE.pop(pid, None)
    if not item:
        return jsonify({'error': '数据不存在或已过期'}), 404
    return jsonify(item['data'])


# ==================== 隐私政策页 ====================
@app.route('/privacy')
def privacy_page():
    """隐私政策页面 — 公开访问"""
    return render_template('privacy.html', nav_title='隐私政策')


# ==================== 协作：共享页面 ====================
@app.route('/share/<share_code>')
def share_page(share_code):
    """共享工作空间页面"""
    import db as _db
    ws = _db.get_workspace_by_code(share_code)
    if not ws:
        return render_template('share_expired.html'), 404
    return render_template('share.html', share_code=share_code, workspace=ws,
                           nav_title=ws.get('title', '共享工作空间'))


# ==================== 模板渲染缓存 + ETag ====================
# 内存缓存已渲染的模板，配合ETag实现304 Not Modified
# 静态模板（不含current_user）全量缓存；含current_user的按用户缓存
_template_cache = {}  # P0待修复：无界缓存
from collections import OrderedDict
_TEMPLATE_CACHE_MAX = 500
_TEMPLATE_CACHE_TTL = 3600
_template_cache = OrderedDict()
def _tc_get(key):
    e = _template_cache.get(key)
    if e is None: return None
    ct, mt, etag, html = e
    if time.time() - ct > _TEMPLATE_CACHE_TTL:
        del _template_cache[key]; return None
    _template_cache.move_to_end(key)
    return (mt, etag, html)
def _tc_set(key, mtime, etag, html):
    if key in _template_cache: _template_cache.move_to_end(key)
    _template_cache[key] = (time.time(), mtime, etag, html)
    while len(_template_cache) > _TEMPLATE_CACHE_MAX:
        _template_cache.popitem(last=False)

# 曾经把 excel_analysis / md2pdf / plan_generator 当「不含动态用户信息」做全局缓存，
# 但三个模板都 include 了 _navbar.html，导航里的登录态（登录按钮 / 用户名 / 通知）随人而变：
# 谁先访问谁的那份 HTML 就被全站复用 —— 访客先访问，之后登录用户进来看到的是「未登录」导航。
# 现统一改为按用户缓存（cache_key 带 uid），两个身份各存一份。
_STATIC_TEMPLATES = frozenset()

# 页面 HTML 会被缓存复用，但 CSRF token 与当前会话绑定 —— 直接缓存整段 HTML
# 会把「第一个访问者」的 token 发给所有人，POST 全部 403（前端还会触发刷新循环）。
# 因此入缓存前把 token 换成占位符，每次响应时再注入当前会话的 token。
_CSRF_PLACEHOLDER = '__PT_CSRF_TOKEN__'


def _cached_render_response(html, etag):
    """返回缓存页面：把占位符换成当前会话的 CSRF token（同时确保 session 里有 token）。"""
    if _CSRF_PLACEHOLDER in html:
        html = html.replace(_CSRF_PLACEHOLDER, security.generate_csrf_token())
    resp = make_response(html)
    resp.headers['ETag'] = etag
    # 页面 HTML 里带的是「当前会话」的 CSRF token，任何形式的复用（浏览器缓存、
    # bfcache、Service Worker 缓存）都会让 token 变旧 → POST 全 403 → 前端刷新死循环。
    # 所以 HTML 一律不缓存；服务端已有 ttl_cache，重复渲染并不慢。
    resp.headers['Cache-Control'] = 'no-store, must-revalidate'
    resp.headers['Pragma'] = 'no-cache'
    return resp


def _get_template_mtime(template_name):
    """获取模板文件的修改时间，用于缓存失效检测"""
    try:
        tpl_path = os.path.join(app.template_folder, template_name)
        if os.path.isfile(tpl_path):
            return int(os.path.getmtime(tpl_path))
    except Exception:
        logger.warning("[silent] _get_template_mtime 忽略异常", exc_info=True)
    return 0

def cached_render(template_name, **context):
    """渲染模板并缓存结果，支持ETag/304。
    
    - 静态模板：全局缓存，首次渲染后后续请求直接返回304或缓存内容
    - 动态模板：按用户缓存，同一用户重复访问直接返回304
    - 模板文件修改后自动失效缓存
    """
    if template_name in _STATIC_TEMPLATES:
        cache_key = template_name
    else:
        uid = session.get('user_id', 0)
        cache_key = f'{template_name}:{uid}'

    mtime = _get_template_mtime(template_name)
    cached = _tc_get(cache_key)
    if cached is not None:
        cached_mtime, etag, html = cached
        # 模板文件未修改且缓存存在 — 使用缓存（CSRF token 每次现注入）
        if cached_mtime == mtime:
            return _cached_render_response(html, etag)
        # 模板文件已修改 — 清除旧缓存，重新渲染

    # 首次渲染或缓存失效后重新渲染
    html = render_template(template_name, **context)
    token = security.get_csrf_token()
    if token:
        html = html.replace(token, _CSRF_PLACEHOLDER)
    etag = hashlib.md5(html.encode('utf-8')).hexdigest()[:16]
    _tc_set(cache_key, mtime, etag, html)

    return _cached_render_response(html, etag)


# ==================== v5.0 Blueprint 注册 ====================
# 页面路由（15个简单模板渲染路由）
app.register_blueprint(create_pages_blueprint(cached_render))

# 通用 API（系统信息、设置、飞书、健康检查、分片上传、下载、静态资源）
app.register_blueprint(create_api_blueprint(base_dir, _STATIC_VERSION))

# 工具类（会议纪要、周报、OCR、MD2PDF、音频转写、Jira搜索、实时ASR）
app.register_blueprint(create_tools_blueprint(sock=sock))

# 数据分析（测试报告、Excel CR分析、Excel智能整理、PDF生成）
app.register_blueprint(create_analysis_blueprint())

# 云端同步
app.register_blueprint(create_sync_blueprint())

# 计划库（截图 / 表格 / 文本 → 计划，服务端存储）
from routes.plans import create_plans_blueprint  # noqa: E402
app.register_blueprint(create_plans_blueprint())

# 行动项看板 / 每日早报 / 邮件即指令（v13.7.0）
from routes.actions import actions_bp  # noqa: E402
app.register_blueprint(actions_bp)

# CR 审批助手 / 一页纸高管汇报 / 中英双语邮件（v13.8.0）
from routes.productivity import productivity_bp  # noqa: E402
app.register_blueprint(productivity_bp)

# 手机控制入口（v13.4.1）：/m 手机极简页、/mobile 控制台（二维码 + HTTPS 隧道）
from routes.mobile import create_mobile_blueprint  # noqa: E402
app.register_blueprint(create_mobile_blueprint(cached_render))

# 协作功能（v5.3）
app.register_blueprint(create_collab_blueprint())

# 协作功能深化（v7.0）
app.register_blueprint(create_collab_v2_blueprint())

# 数据可视化增强（v8.0）
app.register_blueprint(create_visualization_blueprint())

# IT 技术文档翻译器（v9.0）
app.register_blueprint(bp_translator)

# 牛马笔记全面重构（v8.0）
app.register_blueprint(create_notes_blueprint())

# v9.1 用户管理平台
app.register_blueprint(create_admin_blueprint())

# 研发知识图谱（v10.0）
app.register_blueprint(kg_bp)

# 团队管理与数据共享（v11.0）
app.register_blueprint(create_teams_blueprint())

# 文档版本历史（v12.0）
app.register_blueprint(create_versions_blueprint())

# 通知系统（v12.0）
app.register_blueprint(create_notifications_blueprint())

# v8.0 AI 原生
app.register_blueprint(ai_bp)
app.register_blueprint(plugins_bp)
app.register_blueprint(kb_bp)
app.register_blueprint(create_project_blueprint())

# HLD 生成器
try:
    from routes.hld_generator import bp_hld
    app.register_blueprint(bp_hld)
except ImportError as e:
    logger.warning(f"HLD Blueprint 加载失败: {e}")

app.register_blueprint(scheduler_bp)
app.register_blueprint(ebl_bp)
app.register_blueprint(cr_reminder_bp)
app.register_blueprint(create_email_contacts_blueprint())

logger.info(f"Blueprint 注册完成，应用版本 v{APP_VERSION}")
logger.info(f"静态资源版本: {_STATIC_VERSION}, 生产环境: {_is_production}")


# ==================== 启动后台服务（系统指标采集 + 告警巡检） ====================
# 只有唯一实例才启动后台线程：多进程/多 worker 各自启动会让定时任务重复执行
if _IS_SOLE_INSTANCE:
    try:
        system_metrics.start_collector()
        alerting.start_alerting()
        backup_scheduler.start_scheduler()
        # 插电时阻止 Windows 空闲待机，避免定时任务在睡眠期间错过触发窗口
        try:
            from services.keep_awake import start_keep_awake
            start_keep_awake()
        except Exception as e:
            logger.warning(f'防待机守护启动失败: {e}')
        # v8.0: 启动 AI Agent 调度器
        try:
            from services.ai.agent import start_agent_scheduler
            start_agent_scheduler()
            logger.info('AI Agent 调度器已启动')
        except Exception as e:
            logger.warning(f'AI Agent 调度器启动失败: {e}')
        # v8.0: 启动报告推送调度器
        try:
            from services.ai.report_pusher import start_report_scheduler
            start_report_scheduler()
            logger.info('报告推送调度器已启动')
        except Exception as e:
            logger.warning(f'报告推送调度器启动失败: {e}')
        logger.info('系统指标采集、告警巡检和自动备份服务已启动')
    except Exception as e:
        logger.warning(f'后台服务启动失败: {e}')
else:
    logger.info('已有实例持有后台服务，本进程跳过后台线程（避免定时任务重复执行）')


# ==================== 插件初始化 ====================
try:
    from core.plugin import get_plugin_loader
    loader = get_plugin_loader()
    loader.init_app(app)
    loader.load_all_plugins()   # 插件数量由 loader 内部记录，避免启动日志重复
    loader.register_routes(app)
except Exception as e:
    logger.warning(f"插件加载失败: {e}")


# ==================== 应用入口 ====================

# ========== Three.js 3D 可视化路由 ==========
@app.route('/3d/scatter')
def scatter_3d():
    """3D散点图可视化"""
    return render_template('3d_scatter.html')

@app.route('/3d/network')
def network_3d():
    """3D关系图谱可视化"""
    return render_template('3d_network.html')
@app.route('/scheduler')
def scheduler_page():
    return render_template('scheduler.html', nav_title='定时任务管理')

# ==================== Excel 周报自动生成 ====================
@app.route('/api/excel-weekly/config', methods=['GET', 'POST'])
def excel_weekly_config():
    """Excel 周报配置"""
    from services.excel_weekly_report import load_config, save_config
    if request.method == 'GET':
        return jsonify(load_config())
    else:
        data = request.get_json(force=True, silent=True) or {}
        config = load_config()
        config.update(data)
        save_config(config)
        return jsonify({'success': True, 'config': config})


@app.route('/api/excel-weekly/generate', methods=['POST'])
def excel_weekly_generate():
    """生成 Excel 周报"""
    from services.excel_weekly_report import generate_weekly_report, get_week_label
    data = request.get_json(force=True, silent=True) or {}
    project_key = data.get('project_key')
    excel_path = data.get('excel_path')
    week_label = data.get('week_label') or get_week_label()
    cf_eta = data.get('cf_eta')
    next_milestone = data.get('next_milestone')

    result = generate_weekly_report(project_key=project_key, excel_path=excel_path,
                                     week_label=week_label, cf_eta=cf_eta,
                                     next_milestone=next_milestone)
    return jsonify(result)


@app.route('/api/excel-weekly/preview')
def excel_weekly_preview():
    """预览周报内容"""
    from services.excel_weekly_report import generate_weekly_report, get_week_label
    project_key = request.args.get('project_key', 'EKSANTOS')
    week_label = request.args.get('week_label') or get_week_label()
    cf_eta = request.args.get('cf_eta')
    next_milestone = request.args.get('next_milestone')

    result = generate_weekly_report(project_key=project_key, week_label=week_label,
                                     cf_eta=cf_eta, next_milestone=next_milestone)
    return jsonify(result)


@app.route('/excel-weekly')
def excel_weekly_page():
    """Excel 周报页面"""
    return render_template('excel_weekly.html', nav_title='Excel 周报自动生成')

def _watchdog_alive():
    """检查 watchdog.ps1 是否在运行（用于应用侧反向守护）。"""
    try:
        import psutil
        for proc in psutil.process_iter(['cmdline']):
            try:
                cmdline = proc.info.get('cmdline') or []
                if any('watchdog.ps1' in str(part).lower() for part in cmdline):
                    return True
            except Exception:
                logger.warning("[silent] _watchdog_alive 忽略异常", exc_info=True)
                continue
    except Exception:
        return True  # 无法检测时不做干预，避免误拉起
    return False


def _start_watchdog_guard():
    """应用侧反向守护：watchdog 被结束后 60 秒内重新拉起。

    watchdog 负责监控 app.py，这里监控 watchdog，两者互保；
    任一侧被单独结束都能在 1-4 分钟内恢复，不必人工执行计划任务。
    """
    def _loop():
        import subprocess
        ps = r'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe'
        script = os.path.join(base_dir, 'scripts', 'watchdog.ps1')
        last_spawn = 0.0
        while True:
            time.sleep(60)
            if not os.path.exists(script) or _watchdog_alive():
                continue
            now = time.time()
            if now - last_spawn < 180:
                continue
            last_spawn = now
            try:
                subprocess.Popen(
                    [ps, '-NoProfile', '-ExecutionPolicy', 'Bypass', '-WindowStyle', 'Hidden',
                     '-File', script],
                    cwd=base_dir,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                )
                logger.warning('watchdog 未运行，已由应用侧重新拉起')
            except Exception as e:
                logger.warning(f'拉起 watchdog 失败: {e}')

    try:
        import threading
        threading.Thread(target=_loop, daemon=True).start()
        logger.info('watchdog 互保线程已启动')
    except Exception as e:
        logger.warning(f'watchdog 互保线程启动失败: {e}')


if __name__ == '__main__':
    if not _IS_SOLE_INSTANCE:
        logger.warning('检测到已有运行中的 Potential-tools 实例，本次启动退出（避免定时任务重复执行）')
        raise SystemExit(0)
    port = int(os.environ.get('PORT', 5000))
    async_tasks.init_workers(count=4)
    logger.info(f"异步任务框架已启动，4个工作线程")
    logger.info(f"启动 Potential-tools v{APP_VERSION}，端口: {port}")

    # 后台预热知识库模型（embedding + reranker），避免首次问答长时间加载超时
    def _warmup_kb():
        try:
            import threading as _th
            def _do():
                global _KB_STATE
                try:
                    import time as _t
                    _t.sleep(1)
                    from services.ai.knowledge_base import get_knowledge_base
                    # 先连上集合并读一遍（首屏要的就是这份数据）；v13.4.2：启动不再预加载 embedding/reranker
                    # （ONNX embedding 常驻约 420MB），首次提问时按需加载（实测约 1.5s），空闲时几乎不占内存
                    kb = get_knowledge_base(1)
                    kb.list_documents()
                    _KB_STATE['state'] = 'ready'
                    _KB_STATE['ready_at'] = int(_t.time())
                    logger.info("知识库就绪（模型按需加载，不常驻占内存）")
                    # 启动阶段导入的一堆模块留下的空闲堆页还给系统，进一步压低空闲工作集
                    try:
                        import gc as _gc
                        from services.ai.knowledge_base import trim_working_set as _trim_ws
                        _gc.collect()
                        _trim_ws()
                    except Exception as _te:
                        logger.debug(f"启动后整理内存跳过: {_te}")
                    # 统一智能体的意图预判（_intent_hint）首次调用要加载趋势/稳定性/进度/EBL 规则模块（冷 3s），顺手预热
                    try:
                        from services import kb_agent as _kb_agent
                        _kb_agent._intent_hint('预热')
                    except Exception as _ie:
                        logger.debug(f"智能体意图预判预热失败(可忽略): {_ie}")
                    # v13.4.2：启动时不再预加载语音识别模型（SenseVoice 常驻约 300MB）。
                    # 点击麦克风时由 /knowledge-base/api/speech-warm 后台预热，不用语音就完全不占这份内存。
                    logger.info("语音识别模型改为按需加载（点麦克风时预热）")
                except Exception as e:
                    _KB_STATE['state'] = 'error'
                    _KB_STATE['error'] = str(e)
                    logger.warning(f"知识库预热失败(可忽略): {e}")
            _th.Thread(target=_do, daemon=True).start()
        except Exception:
            logger.warning("[silent] _warmup_kb 忽略异常", exc_info=True)
    _warmup_kb()
    _start_watchdog_guard()

    # v13.11.0：启动 6 秒后后台预热今日总控台（顺带把 Outlook 已发送/收件箱索引拉进 5 分钟缓存），
    # 用户第一次打开 /today 或问「今日总控台」不再等 10 秒
    try:
        def _warm_today():
            try:
                from services import today_cockpit
                ok = today_cockpit.warm_today_cache(user_id=1)
                logger.info("今日总控台预热完成: %s", 'ok' if ok else 'skipped')
            except Exception as _we:
                logger.debug("今日总控台预热跳过: %s", _we)
        import threading as _wth
        _wt = _wth.Timer(6.0, _warm_today)
        _wt.daemon = True
        _wt.start()
    except Exception as _te:
        logger.debug(f"今日总控台预热启动失败(可忽略): {_te}")

    # v13.12.0：启动 20 秒后后台预热邮箱项目情报（Outlook 在运行时才扫描；不在时快速跳过）
    try:
        def _warm_mail_intel():
            try:
                from services import mail_intel
                ok = mail_intel.warm_mail_intel()
                logger.info("邮箱项目情报预热完成: %s", 'ok' if ok else 'skipped')
            except Exception as _me:
                logger.debug("邮箱项目情报预热跳过: %s", _me)
        import threading as _mail_warm_threading
        _mt = _mail_warm_threading.Timer(20.0, _warm_mail_intel)
        _mt.daemon = True
        _mt.start()
    except Exception as _mte:
        logger.debug(f"邮箱项目情报预热启动失败(可忽略): {_mte}")

    # 启动项目状态定时自动刷新（每天 12:00 / 18:00 / 00:00）
    try:
        from services.pa_scheduler import start_scheduler
        start_scheduler()
    except Exception as e:
        logger.warning(f'项目状态自动刷新启动失败(可忽略): {e}')

    # 启动定时任务调度器（日报/周报/预警等，驱动 data/scheduler/tasks.json）
    # 必须随服务自动启动，否则日报只能靠手动触发
    try:
        from services import scheduler as sched
        sched.start_scheduler()
    except Exception as e:
        logger.warning(f'定时任务调度器启动失败(可忽略): {e}')

    # 数据源每日拉取（链接源 / 项目 CR，每天早上执行一次）
    try:
        from services import kb_sources
        kb_sources.start_scheduler()
    except Exception as e:
        logger.warning(f'数据源定时拉取启动失败(可忽略): {e}')

    # 系统主动预警（日报漏发 / 快照过期 / BC 突增 / Gate 逾期 / 投递连续失败）
    # 只提醒不补发；同一条 6 小时内不重复推
    try:
        from services import alerts_rules
        alerts_rules.start_loop(base_url=os.environ.get('PT_BASE_URL', 'http://127.0.0.1:5000'))
    except Exception as e:
        logger.warning(f'系统预警巡检启动失败(可忽略): {e}')

    # 手机控制（v13.4.1）：上次开着公网隧道的话，服务重启后自动在后台重新拉起
    try:
        from services import mobile_tunnel as _mt
        _mt.start_if_desired()
    except Exception as e:
        logger.warning(f'手机公网隧道恢复失败(可忽略): {e}')

    # Windows 虚拟环境下 Werkzeug reloader 子进程会丢失 venv 的 site-packages（导致 playwright 等依赖找不到），
    # 因此本地开发保留 debug 错误页但关闭自动重载；生产环境用 WSGI 服务器
    # 局域网共享：默认关闭 Werkzeug 调试器（debug 模式下调试控制台对同网段可见，
    # 属于明显攻击面）。需要排查问题时显式设置 PT_DEBUG=1。
    _debug = os.environ.get('PT_DEBUG') == '1' and not _is_production
    _BOOT_SECONDS = round(time.time() - _app_start_time, 1)
    logger.info(f'启动完成，端口 {port} 即将监听，用时 {_BOOT_SECONDS}s；知识库模型后台预热中')
    app.run(host='0.0.0.0', port=port, debug=_debug, use_reloader=False)
