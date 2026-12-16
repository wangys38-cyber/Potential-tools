"""
认证模块 - 飞书OAuth + Google OAuth + 账号密码

设计原则：
1. 用户信息（name/email/avatar/provider）直接存入 session，避免每次请求都查数据库
2. session 持久化（7天有效期），关闭浏览器不丢失
3. 数据库仅在登录/退出时操作，不影响日常请求性能
4. 阶段四安全加固：密码强度校验、登录失败锁定、Session管理、CSRF
"""
import os
import json
import secrets
import logging
import time
import requests
from functools import wraps
from urllib.parse import urlencode
from flask import session, redirect, request, url_for, jsonify, g
import db
import security

logger = logging.getLogger(__name__)

# ==================== 安全加固配置 ====================
MAX_LOGIN_ATTEMPTS = 5          # 连续失败次数阈值
LOGIN_LOCKOUT_SECONDS = 900     # 锁定时长（15分钟）
REMEMBER_ME_DAYS = 7            # 记住登录天数
DEFAULT_SESSION_HOURS = 24      # 默认会话时长（24小时）

# ==================== 配置加载 ====================

_CONFIG_PATH = os.path.join(os.path.dirname(__file__), 'config_oauth.json')
_RUNTIME_DIR = os.environ.get('DB_DIR', '/tmp/toolbox')
_RUNTIME_CONFIG = os.path.join(_RUNTIME_DIR, 'config_oauth.json')


def _load_config():
    """加载OAuth配置，优先运行时目录"""
    for path in [_RUNTIME_CONFIG, _CONFIG_PATH]:
        if os.path.exists(path):
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception as e:
                logger.debug('忽略异常: %s', e)
    return {}


_config = _load_config()


def _idle_timeout_seconds():
    """空闲超时（秒）。

    本地个人工具不再沿用 30 分钟的默认值：改配置前，用户只要半天不动页面，
    回来点任何操作都会直接被踢到登录页，体感就是「老是自动退出登录」。
    优先级：环境变量 PT_SESSION_IDLE_MIN > config_oauth.json 的
    session_idle_minutes > 默认 720 分钟（12 小时）。设为 0 表示不按空闲登出。
    """
    raw = os.environ.get('PT_SESSION_IDLE_MIN')
    if raw is None:
        raw = _config.get('session_idle_minutes', 720)
    try:
        minutes = int(raw)
    except (TypeError, ValueError):
        minutes = 720
    return max(0, minutes) * 60


SESSION_IDLE_TIMEOUT = _idle_timeout_seconds()
MAX_ACTIVE_SESSIONS = 3         # 同账号最大活跃会话数


def _load_session_secret():
    """解析 Session Secret，并保证本地持久化。

    Flask 的 session cookie 由 secret 签名：每次启动换一个随机密钥，浏览器带回的
    cookie 就验签失败，表现为「一重启服务，所有人都被退出登录」。所以：
    环境变量 > config_oauth.json > 持久化文件（data/session_secret）> 临时随机值。
    """
    env_secret = os.environ.get('SESSION_SECRET', '').strip()
    if env_secret:
        return env_secret, 'env'

    cfg_secret = (_config.get('session_secret') or '').strip()
    if cfg_secret and cfg_secret != 'default_secret_change_me':
        return cfg_secret, 'config'

    base_dir = os.environ.get('DB_DIR', '').strip() or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), 'data')
    path = os.path.join(base_dir, 'session_secret.txt')
    try:
        if os.path.exists(path):
            with open(path, 'r', encoding='utf-8') as fh:
                saved = (fh.read() or '').strip()
            if len(saved) >= 32:
                return saved, 'file'
        import secrets as _secrets
        new_secret = _secrets.token_hex(32)
        os.makedirs(base_dir, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            fh.write(new_secret)
        logger.info('SESSION_SECRET 已持久化到 %s，重启后登录态不再失效', path)
        return new_secret, 'file-new'
    except Exception as e:  # 只降级，不阻断启动
        logger.warning('SESSION_SECRET 持久化失败（%s），重启后会话会失效', e)
        import secrets as _secrets
        return _secrets.token_hex(32), 'ephemeral'


SESSION_SECRET, SESSION_SECRET_SOURCE = _load_session_secret()
if SESSION_SECRET_SOURCE == 'ephemeral':
    import warnings
    warnings.warn(
        "SESSION_SECRET 未能持久化！已生成临时随机密钥，重启后所有用户会话将失效。"
        "请设置环境变量 SESSION_SECRET。",
        stacklevel=2
    )
ALLOW_GUEST = os.environ.get('ALLOW_GUEST', 'true').lower() in ('1', 'true', 'yes') or _config.get('allow_guest', True)

# 访客白名单：仅允许访问这些路径（CR分析功能 + 登录/静态资源/健康检查）
GUEST_ALLOWED_PATHS = [
    '/',                    # 首页
    '/login',               # 登录页
    '/excel-analysis',      # CR分析页面
    '/auth/',               # 认证回调（飞书/Google/微信）
    '/api/auth/',           # 账号密码注册/登录API
    '/static/',             # 静态资源
    '/health',              # 健康检查
    '/api/excel-analyze',   # CR分析API（前缀匹配）
    '/api/task-status',     # 分析任务状态
    '/api/upload-init',     # 分片上传-初始化
    '/api/upload-chunk',    # 分片上传-上传块
    '/api/upload-complete', # 分片上传-完成
]


def is_guest_allowed(path):
    """检查访客是否允许访问该路径"""
    if not ALLOW_GUEST:
        return False
    for allowed in GUEST_ALLOWED_PATHS:
        if path == allowed:
            return True
        # 处理带尾部斜杠的前缀路径（如 /api/auth/、/auth/、/static/）
        if allowed.endswith('/'):
            if path.startswith(allowed):
                return True
        else:
            if path.startswith(allowed + '/') or path.startswith(allowed + '?'):
                return True
    return False

FEISHU_APP_ID = os.environ.get('FEISHU_APP_ID', _config.get('feishu', {}).get('app_id', ''))
FEISHU_APP_SECRET = os.environ.get('FEISHU_APP_SECRET', _config.get('feishu', {}).get('app_secret', ''))
FEISHU_REDIRECT_URI = os.environ.get('FEISHU_REDIRECT_URI', _config.get('feishu', {}).get('redirect_uri', ''))

GOOGLE_CLIENT_ID = os.environ.get('GOOGLE_CLIENT_ID', _config.get('google', {}).get('client_id', ''))
GOOGLE_CLIENT_SECRET = os.environ.get('GOOGLE_CLIENT_SECRET', _config.get('google', {}).get('client_secret', ''))
GOOGLE_REDIRECT_URI = os.environ.get('GOOGLE_REDIRECT_URI', _config.get('google', {}).get('redirect_uri', ''))

WECHAT_APP_ID = os.environ.get('WECHAT_APP_ID', _config.get('wechat', {}).get('app_id', ''))
WECHAT_APP_SECRET = os.environ.get('WECHAT_APP_SECRET', _config.get('wechat', {}).get('app_secret', ''))
WECHAT_REDIRECT_URI = os.environ.get('WECHAT_REDIRECT_URI', _config.get('wechat', {}).get('redirect_uri', ''))


# ==================== 核心认证函数 ====================

def is_configured(provider):
    """检查OAuth提供商是否已配置"""
    if provider == 'feishu':
        return bool(FEISHU_APP_ID and FEISHU_APP_SECRET and 'YOUR_' not in FEISHU_APP_ID and 'FROM_ENV' not in FEISHU_APP_ID)
    elif provider == 'google':
        return bool(GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET and 'YOUR_' not in GOOGLE_CLIENT_ID and 'FROM_ENV' not in GOOGLE_CLIENT_ID)
    elif provider == 'wechat':
        return bool(WECHAT_APP_ID and WECHAT_APP_SECRET and 'FROM_ENV' not in WECHAT_APP_ID)
    return False


def get_current_user():
    """
    从 session 获取当前登录用户。
    用户信息在登录时一次性写入 session，后续不再查数据库。
    """
    user_id = session.get('user_id')
    if not user_id:
        return None
    # 直接从 session 读取用户信息（登录时已存入）
    return {
        'id': user_id,
        'name': session.get('user_name', ''),
        'email': session.get('user_email', ''),
        'avatar': session.get('user_avatar', ''),
        'provider': session.get('user_provider', ''),
        'is_admin': session.get('user_is_admin', False),
        'nickname': session.get('user_nickname', ''),
        'department': session.get('user_department', ''),
        'role': session.get('user_role', 'member'),
        'skills': session.get('user_skills', []),
    }


def is_logged_in():
    """检查是否已登录"""
    return session.get('user_id') is not None


def _get_client_ip():
    """获取客户端真实 IP（兼容反向代理）"""
    forwarded = request.headers.get('X-Forwarded-For', '')
    if forwarded:
        return forwarded.split(',')[0].strip()
    return request.remote_addr or ''


def _set_session_user(user_id, name, email, avatar, provider, is_admin=False,
                      nickname='', department='', role='member', skills=None,
                      remember_me=False):
    """将用户信息写入 session（登录成功时调用）

    阶段四安全加固：
    - 生成 session_token 用于活跃会话追踪
    - 同账号最多 MAX_ACTIVE_SESSIONS 个活跃会话，超出踢最早
    - remember_me=True 时会话 7 天，否则 24 小时
    """
    # 生成会话令牌
    session_token = secrets.token_urlsafe(32)
    session.permanent = True

    # 设置会话有效期
    if remember_me:
        expires_at = time.time() + REMEMBER_ME_DAYS * 86400
    else:
        expires_at = time.time() + DEFAULT_SESSION_HOURS * 3600
    # 注：cookie 的实际有效期由 app.config['PERMANENT_SESSION_LIFETIME'] 决定
    # （session.permanent=True 已在上方生效），这里只需记录数据库侧的过期时间。

    session['user_id'] = user_id
    session['user_name'] = name
    session['user_email'] = email
    session['user_avatar'] = avatar
    session['user_provider'] = provider
    session['user_is_admin'] = bool(is_admin)
    session['user_nickname'] = nickname or ''
    session['user_department'] = department or ''
    session['user_role'] = role or 'member'
    session['user_skills'] = skills if isinstance(skills, list) else []
    session['session_token'] = session_token
    session['last_activity'] = time.time()
    session['remember_me'] = bool(remember_me)

    # 记录活跃会话
    ip = _get_client_ip()
    user_agent = request.headers.get('User-Agent', '')
    db.create_user_session(user_id, session_token, ip=ip, user_agent=user_agent, expires_at=expires_at)

    # 超出最大会话数时踢掉最早的
    removed_tokens = db.remove_oldest_sessions(user_id, keep_count=MAX_ACTIVE_SESSIONS)
    if removed_tokens:
        logger.info(f"用户 {user_id} 超出最大会话数，已踢出 {len(removed_tokens)} 个旧会话")

    # 生成 CSRF Token
    security.generate_csrf_token()


def check_session_timeout():
    """检查会话空闲超时

    默认 12 小时（见 _idle_timeout_seconds）；PT_SESSION_IDLE_MIN=0 时不按空闲登出。

    Returns:
        True 表示会话已超时，False 表示正常
    """
    user_id = session.get('user_id')
    if not user_id:
        return False

    # remember_me 用户不强制空闲超时
    if session.get('remember_me'):
        session['last_activity'] = time.time()
        return False

    if SESSION_IDLE_TIMEOUT <= 0:
        session['last_activity'] = time.time()
        return False

    last_activity = session.get('last_activity', 0)
    if last_activity and (time.time() - last_activity) > SESSION_IDLE_TIMEOUT:
        return True

    session['last_activity'] = time.time()
    # 更新数据库会话活跃时间
    token = session.get('session_token')
    if token:
        db.update_session_activity(token)
    return False


def _refresh_session_profile(user_id):
    """从数据库重新加载用户资料到 session（登录后或资料更新后调用）"""
    try:
        profile = db.get_user_profile(user_id)
        if profile:
            session['user_nickname'] = profile.get('nickname') or ''
            session['user_department'] = profile.get('department') or ''
            session['user_role'] = profile.get('role') or 'member'
            session['user_skills'] = profile.get('skills') or []
            session.modified = True
    except Exception as e:
        logger.warning(f"刷新用户资料到 session 失败: {e}")


def login_required(func):
    """严格登录装饰器：未登录返回401，登录用户存入 g.user"""
    @wraps(func)
    def decorated(*args, **kwargs):
        user = get_current_user()
        if not user:
            return jsonify({'error': '请先登录'}), 401
        g.user = user
        return func(*args, **kwargs)
    return decorated


def login_required_or_guest(func):
    """登录或访客装饰器：ALLOW_GUEST=true 时允许访客访问，否则要求登录"""
    @wraps(func)
    def decorated(*args, **kwargs):
        user = get_current_user()
        if not user and not ALLOW_GUEST:
            return jsonify({'error': '请先登录'}), 401
        g.user = user
        return func(*args, **kwargs)
    return decorated


def admin_required(func):
    """管理员权限装饰器：非管理员返回 403，未登录跳转登录页"""
    @wraps(func)
    def wrapper(*args, **kwargs):
        if not is_logged_in():
            if request.path.startswith('/api/'):
                return jsonify({'error': '请先登录'}), 401
            return redirect(url_for('login_page'))
        is_admin = session.get('user_is_admin', False)
        if not is_admin:
            user_id = session.get('user_id')
            if user_id and db.is_admin_user(user_id):
                session['user_is_admin'] = True
                is_admin = True
        if not is_admin:
            return jsonify({'error': '需要管理员权限'}), 403
        return func(*args, **kwargs)
    return wrapper


# ==================== 飞书 OAuth ====================

def feishu_login():
    """发起飞书OAuth登录"""
    if not is_configured('feishu'):
        return jsonify({'error': '飞书登录未配置'}), 503

    state = secrets.token_urlsafe(16)
    session['oauth_state'] = state

    # 保存用户原始请求路径，登录后跳回
    next_url = request.args.get('next') or session.get('next_url') or '/'
    session['next_url'] = next_url

    params = urlencode({
        'app_id': FEISHU_APP_ID,
        'redirect_uri': FEISHU_REDIRECT_URI,
        'state': state,
    })
    auth_url = f"https://open.feishu.cn/open-apis/authen/v1/index?{params}"
    return redirect(auth_url)


def feishu_callback():
    """飞书OAuth回调"""
    code = request.args.get('code')
    state = request.args.get('state', '')

    # 验证state
    if state != session.get('oauth_state'):
        return redirect(url_for('login_page', error='state_mismatch'))
    session.pop('oauth_state', None)

    if not code:
        return redirect(url_for('login_page', error='no_code'))

    try:
        # Step 1: 获取 app_access_token
        token_resp = requests.post(
            'https://open.feishu.cn/open-apis/auth/v3/app_access_token/internal',
            json={'app_id': FEISHU_APP_ID, 'app_secret': FEISHU_APP_SECRET},
            timeout=10
        )
        token_data = token_resp.json()
        app_access_token = token_data.get('app_access_token')
        if not app_access_token:
            logger.error(f"飞书获取app_access_token失败: {token_data}")
            return redirect(url_for('login_page', error='token_failed'))

        # Step 2: 获取用户 access_token
        user_token_resp = requests.post(
            'https://open.feishu.cn/open-apis/authen/v1/oidc/access_token',
            headers={'Authorization': f'Bearer {app_access_token}'},
            json={'grant_type': 'authorization_code', 'code': code},
            timeout=10
        )
        user_token_data = user_token_resp.json().get('data', {})
        access_token = user_token_data.get('access_token')
        if not access_token:
            logger.error(f"飞书获取用户token失败: {user_token_resp.json()}")
            return redirect(url_for('login_page', error='user_token_failed'))

        # Step 3: 获取用户信息
        user_resp = requests.get(
            'https://open.feishu.cn/open-apis/authen/v1/user_info',
            headers={'Authorization': f'Bearer {access_token}'},
            timeout=10
        )
        user_data = user_resp.json().get('data', {})

        name = user_data.get('name', '飞书用户')
        email = user_data.get('email', '')
        avatar = user_data.get('avatar_url', '')
        open_id = user_data.get('open_id', '')

        if not open_id:
            logger.error(f"飞书获取用户信息失败: {user_data}")
            return redirect(url_for('login_page', error='user_info_failed'))

        # 创建或更新用户记录（数据库可能因容器回收而丢失，所以用 try 容错）
        try:
            user_id = db.upsert_user('feishu', open_id, name, email, avatar)
        except Exception as e:
            logger.warning(f"数据库写入用户失败（不影响登录）: {e}")
            # 安全：使用 hashlib 生成确定性 user_id（hash() 受 PYTHONHASHSEED 影响不稳定）
            import hashlib
            user_id = int(hashlib.md5(f"feishu:{open_id}".encode()).hexdigest()[:8], 16)

        # 用户信息写入 session — 后续不再查数据库
        is_admin = db.is_admin_user(user_id)
        _set_session_user(user_id, name, email, avatar, 'feishu', is_admin)
        _refresh_session_profile(user_id)

        logger.info(f"飞书用户登录成功: {name} (ID: {user_id})")
        next_url = session.pop('next_url', None) or '/'
        return redirect(next_url)

    except Exception as e:
        logger.error(f"飞书OAuth回调异常: {e}")
        return redirect(url_for('login_page', error='callback_exception'))


# ==================== Google OAuth ====================

def google_login():
    """发起Google OAuth登录"""
    if not is_configured('google'):
        return jsonify({'error': 'Google登录未配置'}), 503

    state = secrets.token_urlsafe(16)
    session['oauth_state'] = state

    next_url = request.args.get('next') or session.get('next_url') or '/'
    session['next_url'] = next_url

    params = urlencode({
        'client_id': GOOGLE_CLIENT_ID,
        'redirect_uri': GOOGLE_REDIRECT_URI,
        'response_type': 'code',
        'scope': 'openid email profile',
        'state': state,
    })
    auth_url = f"https://accounts.google.com/o/oauth2/v2/auth?{params}"
    return redirect(auth_url)


def google_callback():
    """Google OAuth回调"""
    code = request.args.get('code')
    state = request.args.get('state', '')
    error = request.args.get('error', '')

    if error:
        return redirect(url_for('login_page', error=error))

    if state != session.get('oauth_state'):
        return redirect(url_for('login_page', error='state_mismatch'))
    session.pop('oauth_state', None)

    if not code:
        return redirect(url_for('login_page', error='no_code'))

    try:
        token_resp = requests.post(
            'https://oauth2.googleapis.com/token',
            data={
                'code': code,
                'client_id': GOOGLE_CLIENT_ID,
                'client_secret': GOOGLE_CLIENT_SECRET,
                'redirect_uri': GOOGLE_REDIRECT_URI,
                'grant_type': 'authorization_code'
            },
            timeout=10
        )
        token_data = token_resp.json()
        access_token = token_data.get('access_token')
        if not access_token:
            logger.error(f"Google获取token失败: {token_data}")
            return redirect(url_for('login_page', error='token_failed'))

        user_resp = requests.get(
            'https://www.googleapis.com/oauth2/v2/userinfo',
            headers={'Authorization': f'Bearer {access_token}'},
            timeout=10
        )
        user_data = user_resp.json()

        google_id = user_data.get('id', '')
        name = user_data.get('name', 'Google用户')
        email = user_data.get('email', '')
        avatar = user_data.get('picture', '')

        if not google_id:
            logger.error(f"Google获取用户信息失败: {user_data}")
            return redirect(url_for('login_page', error='user_info_failed'))

        try:
            user_id = db.upsert_user('google', google_id, name, email, avatar)
        except Exception as e:
            logger.warning(f"数据库写入用户失败（不影响登录）: {e}")
            # 安全：使用 hashlib 生成确定性 user_id
            import hashlib
            user_id = int(hashlib.md5(f"google:{google_id}".encode()).hexdigest()[:8], 16)

        is_admin = db.is_admin_user(user_id)
        _set_session_user(user_id, name, email, avatar, 'google', is_admin)
        _refresh_session_profile(user_id)

        logger.info(f"Google用户登录成功: {name} (ID: {user_id})")
        next_url = session.pop('next_url', None) or '/'
        return redirect(next_url)

    except Exception as e:
        logger.error(f"Google OAuth回调异常: {e}")
        return redirect(url_for('login_page', error='callback_exception'))


# ==================== 退出登录 ====================

def logout():
    """退出登录 — 清除所有 session 数据"""
    user = get_current_user()
    if user:
        ip = _get_client_ip()
        db.add_audit_log(user['id'], 'logout', target_type='user', target_id=user['id'],
                         ip=ip, user_agent=request.headers.get('User-Agent', ''),
                         details='用户退出登录')
        # 删除会话记录
        token = session.get('session_token')
        if token:
            db.delete_user_session(token)
        logger.info(f"用户退出登录: {user.get('name')} (ID: {user.get('id')})")
    session.clear()
    return redirect(url_for('login_page'))


# ==================== v9.0 账号密码注册/登录 API ====================

def register():
    """POST /api/auth/register — 账号密码注册

    阶段四安全加固：
    - 密码强度校验（至少8位含字母数字）
    - 用户名/邮箱格式校验
    - 注册时需勾选同意隐私政策
    """
    data = request.get_json(silent=True) or request.form
    username = (data.get('username') or '').strip()
    email = (data.get('email') or '').strip()
    password = data.get('password') or ''
    agree_privacy = data.get('agree_privacy', False)

    # 隐私政策同意校验
    if not agree_privacy:
        return jsonify({'error': '请先阅读并同意隐私政策'}), 400

    # 用户名校验
    valid, msg = security.validate_username(username)
    if not valid:
        return jsonify({'error': msg}), 400

    # 邮箱校验（可选）
    valid, msg = security.validate_email(email)
    if not valid:
        return jsonify({'error': msg}), 400

    # 密码强度校验
    valid, strength, msg = security.validate_password_strength(password)
    if not valid:
        return jsonify({'error': msg, 'strength': strength}), 400

    # 唯一性校验
    if db.get_user_by_username(username):
        return jsonify({'error': '用户名已存在'}), 409
    if email and db.get_user_by_email(email):
        return jsonify({'error': '邮箱已被注册'}), 409

    user_id = db.create_user_with_password(username, email, password)
    if not user_id:
        return jsonify({'error': '注册失败，请重试'}), 500

    # 记录审计日志
    ip = _get_client_ip()
    db.add_audit_log(user_id, 'register', target_type='user', target_id=user_id,
                     ip=ip, user_agent=request.headers.get('User-Agent', ''),
                     details=f'用户注册: {username}')

    logger.info(f"新用户注册成功: {username} (ID: {user_id})")
    return jsonify({
        'status': 'success',
        'user': {'id': user_id, 'name': username, 'email': email}
    }), 201


def login():
    """POST /api/auth/login — 账号密码登录

    阶段四安全加固：
    - 连续5次失败锁定15分钟（按IP+用户ID）
    - 支持 remember_me（7天 vs 24小时）
    - 记录登录审计日志
    """
    data = request.get_json(silent=True) or request.form
    username = (data.get('username') or '').strip()
    password = data.get('password') or ''
    remember_me = bool(data.get('remember_me', False))
    ip = _get_client_ip()

    if not username or not password:
        return jsonify({'error': '用户名和密码不能为空'}), 400

    # 检查是否已被锁定（按IP）
    failed_count = db.count_recent_failed_attempts(ip=ip, window_seconds=LOGIN_LOCKOUT_SECONDS)
    if failed_count >= MAX_LOGIN_ATTEMPTS:
        return jsonify({
            'error': f'登录失败次数过多，请 {LOGIN_LOCKOUT_SECONDS // 60} 分钟后重试',
            'locked': True
        }), 429

    # 检查用户是否存在（用于按用户ID锁定）
    existing_user = db.get_user_by_username(username)
    if not existing_user and '@' in username:
        existing_user = db.get_user_by_email(username)

    if existing_user:
        user_failed = db.count_recent_failed_attempts(user_id=existing_user['id'], window_seconds=LOGIN_LOCKOUT_SECONDS)
        if user_failed >= MAX_LOGIN_ATTEMPTS:
            return jsonify({
                'error': f'账号已被临时锁定，请 {LOGIN_LOCKOUT_SECONDS // 60} 分钟后重试',
                'locked': True
            }), 429

    user = db.verify_user_password(username, password)
    if not user:
        # 记录失败尝试
        user_id = existing_user['id'] if existing_user else None
        db.record_login_attempt(user_id=user_id, ip=ip, success=False)

        # 区分用户不存在和密码错误（不泄露具体信息，但记录审计）
        if not existing_user:
            db.add_audit_log(None, 'login_failed', target_type='user', target_id=username,
                             ip=ip, user_agent=request.headers.get('User-Agent', ''),
                             details=f'用户不存在: {username}')
            return jsonify({'error': '用户名或密码错误'}), 401

        remaining = MAX_LOGIN_ATTEMPTS - failed_count - 1
        db.add_audit_log(existing_user['id'], 'login_failed', target_type='user',
                         target_id=existing_user['id'], ip=ip,
                         user_agent=request.headers.get('User-Agent', ''),
                         details=f'密码错误，剩余尝试次数: {max(0, remaining)}')
        return jsonify({'error': '用户名或密码错误', 'remaining_attempts': max(0, remaining)}), 401

    # 检查用户是否被软删除
    if db.is_user_deleted(user['id']):
        return jsonify({'error': '账号已被注销，如需恢复请联系管理员'}), 403

    # 登录成功
    db.record_login_attempt(user_id=user['id'], ip=ip, success=True)

    # 更新最后登录时间
    try:
        with db.engine.begin() as conn:
            conn.execute(
                db.text("UPDATE users SET last_login = :last_login WHERE id = :id"),
                {'last_login': time.time(), 'id': user['id']}
            )
    except Exception as e:
        logger.debug('忽略异常: %s', e)

    _set_session_user(
        user_id=user['id'],
        name=user.get('name') or user.get('username') or '',
        email=user.get('email') or '',
        avatar=user.get('avatar') or '',
        provider=user.get('provider') or 'local',
        is_admin=bool(user.get('is_admin', 0)),
        remember_me=remember_me,
    )
    _refresh_session_profile(user['id'])

    # 记录登录审计日志
    db.add_audit_log(user['id'], 'login', target_type='user', target_id=user['id'],
                     ip=ip, user_agent=request.headers.get('User-Agent', ''),
                     details=f'用户登录，remember_me={remember_me}')

    logger.info(f"用户登录成功: {user.get('name') or username} (ID: {user['id']})")
    return jsonify({
        'status': 'success',
        'user': {'id': user['id'], 'name': user.get('name') or username, 'email': user.get('email') or ''}
    })


def logout_api():
    """POST /api/auth/logout — API 退出登录"""
    user = get_current_user()
    if user:
        ip = _get_client_ip()
        db.add_audit_log(user['id'], 'logout', target_type='user', target_id=user['id'],
                         ip=ip, user_agent=request.headers.get('User-Agent', ''),
                         details='API退出登录')
        token = session.get('session_token')
        if token:
            db.delete_user_session(token)
        logger.info(f"用户退出登录: {user.get('name')} (ID: {user.get('id')})")
    session.clear()
    return jsonify({'status': 'success'})


def wechat_login():
    """发起微信OAuth登录（网站应用扫码授权）"""
    if not is_configured('wechat'):
        return jsonify({'error': '微信登录未配置'}), 503

    state = secrets.token_urlsafe(16)
    session['oauth_state'] = state

    # 保存用户原始请求路径，登录后跳回
    next_url = request.args.get('next') or session.get('next_url') or '/'
    session['next_url'] = next_url

    from urllib.parse import quote
    auth_url = (
        f"https://open.weixin.qq.com/connect/qrconnect"
        f"?appid={WECHAT_APP_ID}"
        f"&redirect_uri={quote(WECHAT_REDIRECT_URI, safe='')}"
        f"&response_type=code"
        f"&scope=snsapi_login"
        f"&state={state}"
        f"#wechat_redirect"
    )
    return redirect(auth_url)


def wechat_callback():
    """微信OAuth回调"""
    code = request.args.get('code')
    state = request.args.get('state', '')

    # 验证state
    if state != session.get('oauth_state'):
        return redirect(url_for('login_page', error='state_mismatch'))
    session.pop('oauth_state', None)

    if not code:
        return redirect(url_for('login_page', error='no_code'))

    try:
        # Step 1: 用 code 换取 access_token
        token_resp = requests.get(
            'https://api.weixin.qq.com/sns/oauth2/access_token',
            params={
                'appid': WECHAT_APP_ID,
                'secret': WECHAT_APP_SECRET,
                'code': code,
                'grant_type': 'authorization_code',
            },
            timeout=10
        )
        token_data = token_resp.json()
        access_token = token_data.get('access_token')
        openid = token_data.get('openid')
        unionid = token_data.get('unionid', '')

        if not access_token or not openid:
            logger.error(f"微信获取access_token失败: {token_data}")
            return redirect(url_for('login_page', error='token_failed'))

        # Step 2: 用 access_token + openid 获取用户信息
        user_resp = requests.get(
            'https://api.weixin.qq.com/sns/userinfo',
            params={
                'access_token': access_token,
                'openid': openid,
            },
            timeout=10
        )
        # 微信返回可能是 GBK 编码，手动处理
        user_resp.encoding = 'utf-8'
        user_data = user_resp.json()

        nickname = user_data.get('nickname', '微信用户')
        headimgurl = user_data.get('headimgurl', '')
        # sex: 1=男, 2=女, 0=未知
        sex = user_data.get('sex', 0)
        country = user_data.get('country', '')
        province = user_data.get('province', '')
        city = user_data.get('city', '')

        # 优先使用 unionid（跨应用唯一），其次 openid
        provider_uid = unionid or openid

        # 创建或更新用户记录
        try:
            user_id = db.upsert_user('wechat', provider_uid, nickname, '', headimgurl)
        except Exception as e:
            logger.warning(f"数据库写入用户失败（不影响登录）: {e}")
            import hashlib
            user_id = int(hashlib.md5(f"wechat:{provider_uid}".encode()).hexdigest()[:8], 16)

        # 用户信息写入 session
        is_admin = db.is_admin_user(user_id)
        _set_session_user(user_id, nickname, '', headimgurl, 'wechat', is_admin)
        _refresh_session_profile(user_id)

        logger.info(f"微信用户登录成功: {nickname} (ID: {user_id})")
        next_url = session.pop('next_url', None) or '/'
        return redirect(next_url)

    except Exception as e:
        logger.error(f"微信OAuth回调异常: {e}")
        return redirect(url_for('login_page', error='callback_exception'))
