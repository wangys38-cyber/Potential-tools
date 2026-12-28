"""通用 API 路由 Blueprint — 系统信息、设置、飞书、健康检查、上传、下载、静态资源"""

import os

import sys

import json

import time

import secrets

import logging

import traceback

from functools import wraps



from flask import Blueprint, request, jsonify, make_response, send_file, send_from_directory, redirect, render_template, g, current_app



import auth

from version import APP_VERSION

import db

import feishu_push

import ai_utils

from routes.common import (

    ExcelReader, background_tasks, load_task_meta, save_task_meta, delete_task_meta,

    _CST,

)



logger = logging.getLogger(__name__)



get_ai_config = ai_utils.get_ai_config





# 认证装饰器统一从 auth 模块导入

from auth import login_required, login_required_or_guest





def _is_production_env():

    return bool(os.environ.get('RAILWAY_STATIC_URL') or os.environ.get('PORT'))





def create_api_blueprint(base_dir, static_version):

    """创建通用 API Blueprint



    Args:

        base_dir: 应用根目录（用于访问计数文件、静态资源）

        static_version: 静态资源版本号

    """

    bp = Blueprint('api_routes', __name__)

    static_dir = os.path.join(base_dir, 'static')

    notenb_dist = os.path.join(static_dir, 'noteNB')



    def _read_visit_count():

        """从数据库读取访问次数"""

        try:

            return int(db.get_config('visit_count', 0))

        except Exception:

            return 0



    def _write_visit_count(count):

        """将访问次数写入数据库"""

        try:

            db.set_config('visit_count', count)

        except Exception as e:

            logger.debug('忽略异常: %s', e)



    # ==================== 健康检查 ====================



    @bp.route('/health')

    def health():

        """健康检查端点，供 Railway / 负载均衡使用"""

        # 数据库健康检查

        db_status = {'type': getattr(db, 'DB_TYPE', 'unknown'), 'connected': False}

        try:

            with db.engine.connect() as conn:

                conn.execute(db.text("SELECT 1"))

                db_status['connected'] = True

        except Exception as e:

            db_status['error'] = str(e)

        return jsonify({'status': 'ok', 'version': static_version, 'pid': os.getpid(), 'db': db_status})



    # ==================== 访问计数 ====================



    @bp.route('/api/visit-count')

    def api_visit_count():

        """访问计数：返回当前次数并递增"""

        count = _read_visit_count() + 1

        _write_visit_count(count)

        return jsonify({'count': count})



    # ==================== Favicon ====================



    @bp.route('/favicon.ico')

    def favicon():

        """浏览器默认请求的favicon — 返回工具箱emoji SVG"""

        svg = "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><text y='.9em' font-size='90'>🧰</text></svg>"

        resp = make_response(svg, 200)

        resp.headers['Content-Type'] = 'image/svg+xml'

        resp.headers['Cache-Control'] = 'public, max-age=86400'

        return resp



    # ==================== 系统诊断 ====================



    @bp.route('/api/system/metrics', methods=['GET'])

    @login_required_or_guest

    def api_system_metrics():

        """运行指标聚合：任务成功率、接口 P95、慢接口、重启与通知成败（只读）"""

        from services import observability

        try:
            days = int(request.args.get('days', 7))
        except (TypeError, ValueError):
            days = 7

        return jsonify({'status': 'success', 'data': observability.collect(days)})

    @bp.route('/api/system/alerts', methods=['GET'])
    @login_required_or_guest
    def api_system_alerts():
        """主动预警：规则开关 + 近 N 天发送记录（默认 7 天）"""
        from services import alerts_rules
        try:
            days = int(request.args.get('days', alerts_rules.RUNS_WINDOW_DAYS))
        except (TypeError, ValueError):
            days = alerts_rules.RUNS_WINDOW_DAYS
        days = max(1, min(days, 90))
        events = alerts_rules.recent_events(days)
        return jsonify({
            'status': 'success',
            'data': {
                'rules': list(alerts_rules.rule_settings().values()),
                'events': events[:300],
                'total': len(events),
                'sent': sum(1 for e in events if e.get('state') == 'sent'),
                'failed': sum(1 for e in events if e.get('state') == 'failed'),
                'muted_hours': alerts_rules.SILENCE_HOURS,
                'days': days,
            },
        })

    @bp.route('/api/system/alerts/rules', methods=['POST'])
    @login_required_or_guest
    def api_system_alerts_rules():
        """开关某条预警规则：{"rule_id": "bc_spike", "enabled": false}"""
        from services import alerts_rules
        payload = request.get_json(silent=True) or {}
        rule_id = str(payload.get('rule_id') or '').strip()
        if not rule_id:
            return jsonify({'status': 'error', 'message': '缺少 rule_id'}), 400
        try:
            rules = alerts_rules.set_rule_enabled(rule_id, bool(payload.get('enabled', True)))
        except ValueError as e:
            return jsonify({'status': 'error', 'message': str(e)}), 400
        return jsonify({'status': 'success', 'data': {'rules': list(rules.values())}})

    @bp.route('/api/system/alerts/check', methods=['POST'])
    @login_required_or_guest
    def api_system_alerts_check():
        """手动巡检一次。body 可带 {"dry_run": true} 只看会命中什么。"""
        from services import alerts_rules
        payload = request.get_json(silent=True) or {}
        dry_run = bool(payload.get('dry_run'))
        try:
            result = alerts_rules.scan_and_push(
                dry_run=dry_run,
                base_url=request.host_url or 'http://127.0.0.1:5000')
        except Exception as e:
            logger.error('手动巡检失败: %s', e, exc_info=True)
            return jsonify({'status': 'error', 'message': f'巡检失败: {e}'}), 500
        return jsonify({'status': 'success', 'data': result})

    @bp.route('/api/system-info', methods=['GET'])

    @login_required_or_guest

    def api_system_info():

        """系统诊断信息"""

        import psutil

        p = psutil.Process()

        mem_info = p.memory_info()

        db_status = db.check_db()

        ai_config = get_ai_config()

        upload_dir = current_app.config.get('UPLOAD_FOLDER', '/tmp/toolbox/uploads')

        upload_size = 0

        upload_count = 0

        if os.path.exists(upload_dir):

            for fname in os.listdir(upload_dir):

                fpath = os.path.join(upload_dir, fname)

                if os.path.isfile(fpath):

                    upload_count += 1

                    upload_size += os.path.getsize(fpath)

        return jsonify({

            'status': 'ok',

            'version': APP_VERSION,

            'python': sys.version.split()[0],

            'memory_mb': round(mem_info.rss / 1024 / 1024, 1),

            'cpu_percent': p.cpu_percent(interval=0.1),

            'threads': p.num_threads(),

            'db': db_status,

            'ai': {

                'enabled': ai_config.get('enabled', False),

                'base_url': ai_config.get('base_url', ''),

                'model': ai_config.get('model', ''),

                'has_key': bool(ai_config.get('api_key', '').strip()),

            },

            'uploads': {

                'count': upload_count,

                'size_mb': round(upload_size / 1024 / 1024, 1),

            },

            'uptime': time.time() - p.create_time(),

        })



    # ==================== Debug ====================



    @bp.route('/api/debug')

    @login_required

    def api_debug():

        """诊断端点（需登录，生产环境禁用）"""

        if _is_production_env():

            return jsonify({'error': 'debug endpoint disabled in production'}), 403

        import psutil

        p = psutil.Process()

        mem_info = p.memory_info()

        upload_dir = current_app.config['UPLOAD_FOLDER']

        uploaded_files = []

        total_upload_size = 0

        if os.path.exists(upload_dir):

            for fname in os.listdir(upload_dir):

                fpath = os.path.join(upload_dir, fname)

                if os.path.isfile(fpath):

                    fsize = os.path.getsize(fpath)

                    uploaded_files.append({'name': fname, 'size_kb': round(fsize / 1024, 1)})

                    total_upload_size += fsize

                elif os.path.isdir(fpath):

                    file_count = len(os.listdir(fpath))

                    uploaded_files.append({'name': f'{fname}/', 'files': file_count})

        active_tasks = {

            tid: {'status': t.get('status'), 'age_seconds': round(time.time() - t.get('created_at', time.time()), 0)}

            for tid, t in background_tasks.items()

        }

        return jsonify({

            'status': 'ok',

            'pid': os.getpid(),

            'memory': {

                'rss_mb': round(mem_info.rss / 1024 / 1024, 1),

                'vms_mb': round(mem_info.vms / 1024 / 1024, 1),

            },

            'background_tasks': {

                'total': len(background_tasks),

                'active': active_tasks,

            },

            'uploads': {

                'files': uploaded_files[:20],

                'total_size_mb': round(total_upload_size / 1024 / 1024, 2),

            },

            'config': {

                'upload_folder': upload_dir,

                'pdf_folder': current_app.config['PDF_FOLDER'],

                'is_cloud': bool(os.environ.get('RAILWAY_STATIC_URL') or os.environ.get('PORT')),

            },

            'database': db.check_db(),

        })



    # ==================== 主题设置 ====================



    @bp.route('/api/settings/theme', methods=['POST'])

    @login_required_or_guest

    def api_save_theme():

        """保存用户主题偏好"""

        user = g.user

        data = request.get_json(silent=True) or {}

        theme_mode = data.get('theme_mode', 'auto')

        accent_color = data.get('accent_color', '')

        if user:

            db.set_user_preferences(user['id'], theme=theme_mode,

                                    accent_color=accent_color if accent_color else None)

        return jsonify({'status': 'success', 'theme_mode': theme_mode, 'accent_color': accent_color})



    @bp.route('/api/settings/theme', methods=['GET'])

    def api_get_theme():

        """获取用户主题偏好"""

        user = auth.get_current_user()

        theme_mode = 'auto'

        accent_color = '#8b7cf6'

        if user:

            prefs = db.get_user_preferences(user['id']) or {}

            theme_mode = prefs.get('theme', 'auto')

            accent_color = prefs.get('accent_color', '') or '#8b7cf6'

        return jsonify({'status': 'success', 'theme_mode': theme_mode, 'accent_color': accent_color})



    # ==================== 飞书设置 ====================



    @bp.route('/api/settings/feishu', methods=['GET'])

    def api_get_feishu():

        """获取用户飞书 Webhook 配置"""

        user = auth.get_current_user()

        if not user:

            return jsonify({'status': 'error', 'error': '请先登录'}), 401

        webhook = db.get_feishu_webhook(user['id'])

        secret = db.get_feishu_secret(user['id'])

        return jsonify({'status': 'success', 'webhook': webhook, 'secret': secret, 'configured': bool(webhook)})



    @bp.route('/api/settings/feishu', methods=['POST'])

    def api_set_feishu():

        """保存用户飞书 Webhook 配置"""

        user = auth.get_current_user()

        if not user:

            return jsonify({'status': 'error', 'error': '请先登录'}), 401

        data = request.get_json(silent=True) or {}

        webhook, webhook_err = feishu_push.normalize_webhook(data.get('webhook'))
        if webhook_err:
            return jsonify({'status': 'error', 'error': webhook_err}), 400

        secret = (data.get('secret') or '').strip()

        db.set_feishu_webhook(user['id'], webhook)

        db.set_feishu_secret(user['id'], secret)

        return jsonify({'status': 'success', 'configured': bool(webhook)})



    @bp.route('/api/feishu/test', methods=['POST'])

    def api_feishu_test():

        """测试飞书 Webhook 连接"""

        user = auth.get_current_user()

        if not user:

            return jsonify({'status': 'error', 'error': '请先登录'}), 401

        webhook = db.get_feishu_webhook(user['id'])

        secret = db.get_feishu_secret(user['id'])

        if not webhook:

            return jsonify({'status': 'error', 'error': '请先配置飞书 Webhook'}), 400

        result = feishu_push.send_feishu_text(webhook, '✅ 工具集 v5.0 飞书推送测试成功！', secret=secret)

        if result['ok']:

            return jsonify({'status': 'success', 'message': '测试消息已发送'})

        else:

            return jsonify({'status': 'error', 'error': result.get('error', '发送失败')}), 502



    # ==================== SMTP 邮件配置 ====================



    @bp.route('/api/settings/smtp', methods=['GET'])

    def api_get_smtp():

        user = auth.get_current_user()

        if not user:

            return jsonify({'status': 'error', 'error': '请先登录'}), 401

        cfg = db.get_config('smtp_mail_config') or {}

        from services import mail_transport

        return jsonify({

            'status': 'success',

            'configured': bool(cfg.get('smtp_host') and cfg.get('username')),

            'smtp_host': cfg.get('smtp_host', ''),

            'smtp_port': cfg.get('smtp_port', 587),

            'username': cfg.get('username', ''),

            'from_name': cfg.get('from_name', ''),

            'use_tls': cfg.get('use_tls', True),

            'password_set': bool(cfg.get('password')),

            'outlook_primary': True,

            'outlook_available': mail_transport.outlook_ready()

        })



    @bp.route('/api/settings/smtp', methods=['POST'])

    def api_set_smtp():

        user = auth.get_current_user()

        if not user:

            return jsonify({'status': 'error', 'error': '请先登录'}), 401

        data = request.get_json(silent=True) or {}

        import base64

        cfg = db.get_config('smtp_mail_config') or {}

        cfg['smtp_host'] = (data.get('smtp_host') or '').strip()

        cfg['smtp_port'] = int(data.get('smtp_port') or 587)

        cfg['username'] = (data.get('username') or '').strip()

        cfg['from_name'] = (data.get('from_name') or '').strip()

        cfg['use_tls'] = bool(data.get('use_tls', True))

        new_pw = data.get('password') or ''

        if new_pw:

            cfg['password'] = base64.b64encode(new_pw.encode('utf-8')).decode('utf-8')

        elif not cfg.get('password'):

            cfg['password'] = ''

        if 'outlook_fallback' in cfg:

            # 旧开关已废弃：Outlook 恒为首选通道，清掉历史字段避免误导

            cfg.pop('outlook_fallback', None)

        if bool(cfg['smtp_host']) != bool(cfg['username']):

            return jsonify({'status': 'error', 'error': 'SMTP 服务器和邮箱地址需同时填写（或都留空，仅用本机 Outlook）'}), 400

        db.set_config('smtp_mail_config', cfg)

        return jsonify({'status': 'success', 'configured': True})





    @bp.route('/api/settings/smtp/test', methods=['POST'])

    def api_test_smtp():

        """向当前收件人发一封测试邮件：优先走本机已登录的 Outlook，不可用时才用公共邮箱 SMTP。"""

        user = auth.get_current_user()

        if not user:
            return jsonify({'status': 'error', 'error': '请先登录'}), 401

        from services import mail_transport

        data = request.get_json(silent=True) or {}

        cfg = db.get_config('smtp_mail_config') or {}

        outlook_ok = mail_transport.outlook_ready()

        if not mail_transport.smtp_ready(cfg) and not outlook_ok:
            return jsonify({'status': 'error', 'error': '本机未检测到 Outlook，且公共邮箱 SMTP 未配置完整',
                            'missing': mail_transport.smtp_missing_fields(cfg)}), 400

        to = (data.get('to') or cfg.get('username') or '').strip()

        if not to:
            return jsonify({'status': 'error', 'error': '收件人不能为空'}), 400

        try:

            from email.mime.text import MIMEText

            from email.mime.multipart import MIMEMultipart

            from email.header import Header

            from email.utils import formataddr

            sender_addr = (cfg.get('username') or '').strip()

            from_name = cfg.get('from_name') or sender_addr or 'Potential-tools'

            msg = MIMEMultipart()

            msg['From'] = formataddr((str(Header(from_name, 'utf-8')), sender_addr)) if sender_addr else from_name

            msg['To'] = to

            msg['Subject'] = Header('Potential-tools 邮件发送测试', 'utf-8')

            msg.attach(MIMEText('这是一封邮件发送测试邮件，收到即表示日报/周报可以正常投递。', 'plain', 'utf-8'))

            rcpts = [x.strip() for x in to.split(',') if x.strip()]

            result = mail_transport.send_mail(msg, recipients=rcpts, cfg=cfg)

            if not result['ok']:
                return jsonify({'status': 'error', 'error': result['message']}), 502

            db.add_audit_log(user.get('id'), 'settings.smtp.test', target_type='config',
                             target_id='smtp_mail_config',
                             ip=request.remote_addr or '',
                             user_agent=request.headers.get('User-Agent', ''),
                             details='收件人=%s 通道=%s' % (to, result['channel']))

            return jsonify({'status': 'success', 'message': '测试邮件已发送给 %s（%s）' % (
                to, '本机 Outlook' if result['channel'] == 'outlook' else '公共邮箱 SMTP'),
                'channel': result['channel']})

        except Exception as e:

            return jsonify({'status': 'error', 'error': f'发送失败: {str(e)}'}), 502

    def _connect_smtp(cfg):

        """建立SMTP连接并完成握手，返回server对象或抛出带诊断信息的异常"""

        import smtplib

        import ssl

        import socket

        port = int(cfg.get('smtp_port', 587))

        host = cfg['smtp_host']

        use_tls = cfg.get('use_tls', True)

        # 587端口必须使用STARTTLS，即使用户未勾选也强制启用

        if port == 587:

            use_tls = True



        # 创建SSL上下文（确保兼容性）

        context = ssl.create_default_context()

        # 某些旧服务器可能需要降低安全级别

        try:

            context.set_ciphers('DEFAULT@SECLEVEL=1')

        except Exception as e:

            logger.debug('忽略异常: %s', e)



        server = None

        try:

            if port == 465:

                # 465端口使用SSL直接连接

                server = smtplib.SMTP_SSL(host, port, timeout=20, context=context)

                server.ehlo()

            else:

                # 其他端口使用普通连接，必要时STARTTLS

                server = smtplib.SMTP(host, port, timeout=20)

                server.ehlo()

                if use_tls:

                    if server.has_extn('starttls'):

                        server.starttls(context=context)

                        server.ehlo()

                    else:

                        # 服务器不声明STARTTLS但用户要求加密，尝试强制STARTTLS

                        try:

                            server.starttls(context=context)

                            server.ehlo()

                        except Exception as e:

                            raise Exception(f'服务器不支持STARTTLS加密。请尝试关闭TLS或改用465端口(SSL)。详情: {str(e)}')



            # 检查AUTH支持

            if not server.has_extn('auth'):

                server.quit()

                raise Exception(

                    f'服务器不支持SMTP认证(AUTH扩展)。\n'

                    f'可能原因:\n'

                    f'1. 端口错误：请确认SMTP服务器端口(常见: 465/587)\n'

                    f'2. 加密方式不匹配：465端口用SSL，587端口用STARTTLS\n'

                    f'3. 该邮箱未开启SMTP服务或需要授权码\n'

                    f'服务器地址: {host}:{port}'

                )

            return server

        except (socket.error, OSError) as e:

            if server:

                try:

                    server.close()

                except Exception as e:

                    logger.debug('忽略异常: %s', e)

            err_msg = str(e)

            if 'Connection unexpectedly closed' in err_msg or 'Connection reset' in err_msg:

                raise Exception(

                    f'连接被服务器意外关闭。\n'

                    f'可能原因:\n'

                    f'1. 密码错误（QQ/163邮箱需要授权码，不是登录密码）\n'

                    f'2. 该邮箱未开启SMTP服务\n'

                    f'3. 邮箱账号被锁定或需要验证\n'

                    f'4. 网络或防火墙问题\n'

                    f'服务器: {host}:{port}\n'

                    f'详情: {err_msg}'

                )

            if 'timed out' in err_msg.lower() or 'timeout' in err_msg.lower():

                raise Exception(f'连接SMTP服务器超时。请检查服务器地址和端口是否正确，以及网络是否通畅。服务器: {host}:{port}')

            raise Exception(f'SMTP连接失败: {err_msg}')

        except ssl.SSLError as e:

            if server:

                try:

                    server.close()

                except Exception as e:

                    logger.debug('忽略异常: %s', e)

            raise Exception(

                f'SSL/TLS握手失败。\n'

                f'可能原因:\n'

                f'1. 端口与加密方式不匹配（465用SSL，587用STARTTLS）\n'

                f'2. 服务器证书问题\n'

                f'3. 网络中间人拦截\n'

                f'详情: {str(e)}'

            )



    @bp.route('/api/email/test', methods=['POST'])

    def api_email_test():

        user = auth.get_current_user()

        if not user:

            return jsonify({'status': 'error', 'error': '请先登录'}), 401

        cfg = db.get_config('smtp_mail_config') or {}

        if not cfg.get('smtp_host') or not cfg.get('username'):

            return jsonify({'status': 'error', 'error': '请先配置 SMTP 信息'}), 400

        try:

            import base64

            password = base64.b64decode(cfg.get('password', '')).decode('utf-8') if cfg.get('password') else ''

            server = _connect_smtp(cfg)

            if password:

                server.login(cfg['username'], password)

            server.quit()

            return jsonify({'status': 'success', 'message': 'SMTP 连接测试成功'})

        except Exception as e:

            return jsonify({'status': 'error', 'error': f'连接失败: {str(e)}'}), 502



    @bp.route('/api/email/send', methods=['POST'])

    def api_email_send():

        user = auth.get_current_user()

        if not user:

            return jsonify({'status': 'error', 'error': '请先登录'}), 401

        data = request.get_json(silent=True) or {}

        to = (data.get('to') or '').strip()

        subject = (data.get('subject') or '').strip()

        body = data.get('body') or ''

        is_html = bool(data.get('is_html', False))

        if not to or not subject or not body:

            return jsonify({'status': 'error', 'error': '收件人、主题、正文不能为空'}), 400

        # 语音/口语收件人（姓名、同音字、我）→ 邮件通讯录解析成真实邮箱
        from services import email_contacts as _ec

        _self_name = (user.get('name') or user.get('username') or '') if isinstance(user, dict) else ''

        _resolved_emails, _recips, _rerr = _ec.resolve_to_emails(
            to, self_name=_self_name, self_email=_ec.self_email_hint())

        if _rerr:

            return jsonify({'status': 'error', 'error': _rerr}), 400

        to = ', '.join(_resolved_emails)

        # v13.12.2：抄送支持姓名/邮箱/「通讯录中的所有人」
        _cc_raw = data.get('cc')
        if isinstance(_cc_raw, (list, tuple)):
            _cc_raw = '、'.join(str(x).strip() for x in _cc_raw if str(x).strip())
        _cc_raw = str(_cc_raw or '').strip()
        _cc_emails, _cc_recips, _cc_err = ([], [], '')
        if _cc_raw:
            _cc_emails, _cc_recips, _cc_err = _ec.resolve_cc_emails(_cc_raw)
            if _cc_err:
                return jsonify({'status': 'error', 'error': _cc_err}), 400
            _to_low = {x.lower() for x in _resolved_emails}
            _cc_pairs = [(str(r.get('email') or '').strip(), r) for r in _cc_recips
                         if str(r.get('email') or '').strip().lower() not in _to_low]
            _cc_emails = [e for e, _ in _cc_pairs]
            _cc_recips = [r for _, r in _cc_pairs]

        cfg = db.get_config('smtp_mail_config') or {}

        from services import mail_transport

        if not mail_transport.outlook_ready() and not mail_transport.smtp_ready(cfg):

            return jsonify({'status': 'error', 'error': '没有可用的发信通道：本机未检测到 Outlook，且公共邮箱 SMTP 未配置完整'}), 400

        try:

            from email.mime.text import MIMEText

            from email.mime.multipart import MIMEMultipart

            from email.header import Header

            from email.utils import formataddr

            sender_addr = (cfg.get('username') or '').strip()

            from_name = cfg.get('from_name') or sender_addr or 'Potential-tools'

            msg = MIMEMultipart()

            msg['From'] = formataddr((str(Header(from_name, 'utf-8')), sender_addr)) if sender_addr else from_name

            msg['To'] = to

            if _cc_emails:
                msg['Cc'] = ', '.join(_cc_emails)

            msg['Subject'] = Header(subject, 'utf-8')

            msg.attach(MIMEText(body, 'html' if is_html else 'plain', 'utf-8'))

            rcpts = [x.strip() for x in to.split(',') if x.strip()]
            for _em in _cc_emails:
                if _em.lower() not in {x.lower() for x in rcpts}:
                    rcpts.append(_em)

            result = mail_transport.send_mail(msg, recipients=rcpts, cfg=cfg)

            if not result['ok']:

                return jsonify({'status': 'error', 'error': result['message']}), 502

            try:

                _ec.record_usage_by_emails(_resolved_emails + _cc_emails)

            except Exception as _exc:

                logger.debug('记录邮件通讯录使用次数失败: %s', _exc)

            return jsonify({'status': 'success', 'message': result['message'], 'channel': result['channel'],
                            'resolved_to': [{'name': r.get('name') or '', 'email': r.get('email') or ''} for r in _recips],
                            'resolved_cc': [{'name': r.get('name') or '', 'email': r.get('email') or ''} for r in _cc_recips],
                            'cc': result.get('cc') or ''})

        except Exception as e:

            return jsonify({'status': 'error', 'error': f'发送失败: {str(e)}'}), 502



    # ==================== 用户信息 ====================



    @bp.route('/api/user/profile', methods=['GET'])

    def api_get_user_profile():

        """获取当前用户完整资料"""

        user = auth.get_current_user()

        if not user:

            return jsonify({'status': 'error', 'error': '请先登录'}), 401

        # 从数据库获取完整资料（含新字段）

        profile = db.get_user_profile(user['id'])

        if not profile:

            return jsonify({'status': 'error', 'error': '用户不存在'}), 404

        return jsonify({

            'status': 'success',

            'id': profile.get('id'),

            'name': profile.get('name', ''),

            'nickname': profile.get('nickname', ''),

            'email': profile.get('email', ''),

            'avatar': profile.get('avatar', ''),

            'department': profile.get('department', ''),

            'role': profile.get('role', 'member'),

            'skills': profile.get('skills', []),

            'provider': profile.get('provider', ''),

        })



    @bp.route('/api/user/profile', methods=['POST', 'PUT'])

    def api_update_user_profile():

        """更新用户资料（昵称、头像、部门、角色、技能标签、姓名）"""

        user = auth.get_current_user()

        if not user:

            return jsonify({'status': 'error', 'error': '请先登录'}), 401

        data = request.get_json(silent=True) or {}



        profile_data = {}

        # 姓名

        if 'name' in data and data['name'] is not None:

            name = str(data['name']).strip()

            if len(name) > 50:

                return jsonify({'status': 'error', 'error': '姓名不能超过50个字符'}), 400

            profile_data['name'] = name

        # 昵称

        if 'nickname' in data and data['nickname'] is not None:

            nickname = str(data['nickname']).strip()

            if len(nickname) > 50:

                return jsonify({'status': 'error', 'error': '昵称不能超过50个字符'}), 400

            profile_data['nickname'] = nickname

        # 头像（支持 URL 或 base64）

        if 'avatar' in data and data['avatar'] is not None:

            avatar = str(data['avatar']).strip()

            if avatar:

                if avatar.startswith('data:image/'):

                    if len(avatar) > 700000:

                        return jsonify({'status': 'error', 'error': '头像图片过大，请压缩后再上传'}), 400

                elif not avatar.startswith('http://') and not avatar.startswith('https://'):

                    return jsonify({'status': 'error', 'error': '头像URL格式不正确'}), 400

            profile_data['avatar'] = avatar

        # 部门

        if 'department' in data and data['department'] is not None:

            profile_data['department'] = str(data['department']).strip()[:100]

        # 角色

        if 'role' in data and data['role'] is not None:

            role = str(data['role']).strip()

            if role not in ('admin', 'leader', 'member', 'guest'):

                return jsonify({'status': 'error', 'error': '角色值无效'}), 400

            profile_data['role'] = role

        # 技能标签

        if 'skills' in data and data['skills'] is not None:

            skills = data['skills']

            if isinstance(skills, str):

                try:

                    skills = json.loads(skills)

                except (json.JSONDecodeError, TypeError):

                    skills = []

            if not isinstance(skills, list):

                skills = []

            # 去重并限制长度

            skills = list(dict.fromkeys(str(s).strip() for s in skills if str(s).strip()))[:20]

            profile_data['skills'] = skills



        if not profile_data:

            return jsonify({'status': 'error', 'error': '没有需要更新的字段'}), 400



        # 更新数据库

        try:

            success = db.update_user_profile(user['id'], profile_data)

            if not success:

                return jsonify({'status': 'error', 'error': '更新失败，用户不存在'}), 404

        except Exception as e:

            logger.error(f"更新用户资料失败: {e}")

            return jsonify({'status': 'error', 'error': '更新失败，请重试'}), 500



        # 刷新 session 中的用户资料

        auth._refresh_session_profile(user['id'])

        # 同步更新 session 中的 name / avatar（用于导航栏即时显示）

        try:

            from flask import session as flask_session

            if 'name' in profile_data:

                flask_session['user_name'] = profile_data['name']

            if 'avatar' in profile_data:

                flask_session['user_avatar'] = profile_data['avatar']

            if 'nickname' in profile_data:

                flask_session['user_nickname'] = profile_data['nickname']

            flask_session.modified = True

        except Exception as e:

            logger.debug('忽略异常: %s', e)



        # 返回更新后的完整资料

        updated = db.get_user_profile(user['id']) or {}

        return jsonify({

            'status': 'success',

            'message': '更新成功',

            'name': updated.get('name', ''),

            'nickname': updated.get('nickname', ''),

            'avatar': updated.get('avatar', ''),

            'department': updated.get('department', ''),

            'role': updated.get('role', 'member'),

            'skills': updated.get('skills', []),

        })



    @bp.route('/api/user/avatar', methods=['POST'])

    def api_upload_avatar():

        """上传头像文件，返回头像 URL（base64 data URL）"""

        user = auth.get_current_user()

        if not user:

            return jsonify({'status': 'error', 'error': '请先登录'}), 401

        if 'avatar' not in request.files:

            return jsonify({'status': 'error', 'error': '未找到上传文件'}), 400

        file = request.files['avatar']

        if not file.filename:

            return jsonify({'status': 'error', 'error': '文件名为空'}), 400

        # 读取并转 base64

        try:

            file_data = file.read()

            if len(file_data) > 2 * 1024 * 1024:

                return jsonify({'status': 'error', 'error': '图片不能超过2MB'}), 400

            import base64

            mime = file.mimetype or 'image/png'

            if not mime.startswith('image/'):

                return jsonify({'status': 'error', 'error': '仅支持图片文件'}), 400

            b64 = base64.b64encode(file_data).decode('utf-8')

            data_url = f"data:{mime};base64,{b64}"

            if len(data_url) > 700000:

                return jsonify({'status': 'error', 'error': '头像图片过大，请压缩后再上传'}), 400

            return jsonify({'status': 'success', 'avatar': data_url})

        except Exception as e:

            logger.error(f"头像上传失败: {e}")

            return jsonify({'status': 'error', 'error': '上传失败，请重试'}), 500



    @bp.route('/api/feishu/push', methods=['POST'])

    def api_feishu_push():

        """通用飞书推送接口"""

        user = auth.get_current_user()

        if not user:

            return jsonify({'status': 'error', 'error': '请先登录'}), 401

        webhook = db.get_feishu_webhook(user['id'])

        secret = db.get_feishu_secret(user['id'])

        if not webhook:

            return jsonify({'status': 'error', 'error': '请先在设置中配置飞书 Webhook'}), 400

        data = request.get_json(silent=True) or {}

        msg_type = data.get('type', 'text')

        title = data.get('title', '工具集推送')

        source_url = data.get('url')

        try:

            if msg_type == 'text':

                content = data.get('content', '')

                result = feishu_push.send_feishu_text(webhook, content, secret=secret)

            elif msg_type == 'card':

                content = data.get('content', '')

                result = feishu_push.send_feishu_card(webhook, title, content, header_color='purple', link_url=source_url, secret=secret)

            elif msg_type == 'weekly':

                result = feishu_push.send_weekly_report(

                    webhook, title,

                    summary=data.get('summary', ''),

                    highlights=data.get('highlights', ''),

                    plans=data.get('plans', ''),

                    source_url=source_url,

                    secret=secret

                )

            elif msg_type == 'meeting':

                result = feishu_push.send_meeting_minutes(

                    webhook, title,

                    summary=data.get('summary', ''),

                    decisions=data.get('decisions', ''),

                    todos=data.get('todos', ''),

                    source_url=source_url,

                    secret=secret

                )

            else:

                return jsonify({'status': 'error', 'error': f'不支持的消息类型: {msg_type}'}), 400

            if result['ok']:

                return jsonify({'status': 'success', 'message': '推送成功'})

            else:

                return jsonify({'status': 'error', 'error': result.get('error', '推送失败')}), 502

        except Exception as e:

            logger.error(f'飞书推送异常: {e}')

            return jsonify({'status': 'error', 'error': f'推送异常: {str(e)}'}), 500



    # ==================== 分片上传 ====================



    def _load_chunk_meta(upload_id):

        session = db.get_upload_session(upload_id)

        if not session:

            return None

        filename = session['filename']

        ext = os.path.splitext(filename)[1].lower()

        if ext not in ('.xlsx', '.xls', '.csv'):

            ext = '.xlsx'

        file_path = os.path.join(current_app.config['UPLOAD_FOLDER'], f"excel_{upload_id}{ext}")

        return {

            'upload_id': upload_id,

            'filename': filename,

            'file_path': file_path,

            'ext': ext,

            'total_chunks': session['total_chunks'],

            'chunk_size': session['chunk_size'],

            'file_size': session['file_size'],

            'total_size': session['file_size'],

            'received_chunks': session.get('received_set', set()),

        }



    def _save_chunk_meta(upload_id, meta):

        db.create_upload_session(

            upload_id, meta.get('filename', ''),

            meta.get('total_chunks', 0),

            meta.get('chunk_size', 2 * 1024 * 1024),

            meta.get('total_size', meta.get('file_size', 0))

        )



    def _add_received_chunk(upload_id, chunk_index):

        return db.add_received_chunk(upload_id, chunk_index)



    def _delete_chunk_meta(upload_id):

        db.delete_upload_session(upload_id)



    @bp.route('/api/upload-init', methods=['POST'])

    def api_upload_init():

        """初始化分块上传，返回 upload_id"""

        user = auth.get_current_user()

        if not user:

            return jsonify({'error': '请先登录', 'need_login': True}), 401

        data = request.get_json(silent=True) or {}

        filename = data.get('filename', '')

        total_size = data.get('total_size', 0)

        total_chunks = data.get('total_chunks', 0)

        if not filename or total_chunks == 0:

            return jsonify({'error': '缺少必要参数: filename, total_chunks'}), 400

        filename_lower = filename.lower()

        if not (filename_lower.endswith('.xlsx') or filename_lower.endswith('.xls') or filename_lower.endswith('.csv')):

            return jsonify({'error': '只支持Excel/CSV文件(.xlsx, .xls, .csv)'}), 400

        orig_ext = os.path.splitext(filename)[1].lower()

        if orig_ext not in ('.xlsx', '.xls', '.csv'):

            orig_ext = '.xlsx'

        upload_id = secrets.token_hex(8)

        file_path = os.path.join(current_app.config['UPLOAD_FOLDER'], f"excel_{upload_id}{orig_ext}")

        chunk_uploads = {

            'filename': filename, 'file_path': file_path, 'ext': orig_ext,

            'total_chunks': total_chunks, 'total_size': total_size,

            'received_chunks': set(), 'created_at': time.time()

        }

        _save_chunk_meta(upload_id, chunk_uploads)

        with open(file_path, 'wb') as f:

            if total_size > 0:

                f.truncate(total_size)

        logger.info(f"分块上传初始化: {filename}, upload_id={upload_id}, total_chunks={total_chunks}, total_size={total_size}")

        return jsonify({'status': 'success', 'data': {'upload_id': upload_id}})



    @bp.route('/api/upload-chunk', methods=['POST'])

    def api_upload_chunk():

        """上传单个分块"""

        user = auth.get_current_user()

        if not user:

            return jsonify({'error': '请先登录', 'need_login': True}), 401

        upload_id = request.form.get('upload_id', '')

        chunk_index = request.form.get('chunk_index', '')

        chunk_file = request.files.get('chunk', None)

        if not upload_id:

            return jsonify({'error': '无效的 upload_id'}), 400

        meta = _load_chunk_meta(upload_id)

        if meta is None:

            return jsonify({'error': '无效的 upload_id'}), 400

        if chunk_index == '' or chunk_file is None:

            return jsonify({'error': '缺少 chunk_index 或 chunk'}), 400

        chunk_index = int(chunk_index)

        if chunk_index in meta['received_chunks']:

            return jsonify({'status': 'success', 'data': {'chunk_index': chunk_index, 'duplicate': True, 'received': len(meta['received_chunks']), 'total': meta['total_chunks']}})

        chunk_data = chunk_file.read()

        offset = int(request.form.get('offset', -1))

        if offset < 0:

            return jsonify({'error': '缺少 offset 参数'}), 400

        with open(meta['file_path'], 'r+b') as f:

            f.seek(offset)

            f.write(chunk_data)

        updated_meta = _add_received_chunk(upload_id, chunk_index)

        if updated_meta is None:

            return jsonify({'error': '更新分块元数据失败'}), 500

        logger.info(f"分块上传: upload_id={upload_id}, chunk={chunk_index}/{updated_meta['total_chunks'] - 1}, size={len(chunk_data)}, received={len(updated_meta['received_chunks'])}")

        return jsonify({'status': 'success', 'data': {'chunk_index': chunk_index, 'received': len(updated_meta['received_chunks']), 'total': updated_meta['total_chunks']}})



    @bp.route('/api/upload-complete', methods=['POST'])

    def api_upload_complete():

        """分块上传完成，验证文件并返回 file_id"""

        user = auth.get_current_user()

        if not user:

            return jsonify({'error': '请先登录', 'need_login': True}), 401

        data = request.get_json(silent=True) or {}

        upload_id = data.get('upload_id', '')

        if not upload_id:

            return jsonify({'error': '无效的 upload_id'}), 400

        meta = _load_chunk_meta(upload_id)

        if meta is None:

            return jsonify({'error': '无效的 upload_id'}), 400

        if len(meta['received_chunks']) != meta['total_chunks']:

            missing = sorted(set(range(meta['total_chunks'])) - meta['received_chunks'])

            return jsonify({

                'error': f'分块不完整: 已收到 {len(meta["received_chunks"])}/{meta["total_chunks"]}',

                'missing_chunks': missing,

                'total_chunks': meta['total_chunks'],

                'received_chunks': len(meta['received_chunks'])

            }), 400

        file_path = meta['file_path']

        filename = meta['filename']

        file_id = os.path.basename(file_path).replace('excel_', '').replace(meta['ext'], '')

        try:

            file_size = os.path.getsize(file_path)

            logger.info(f"========== 分块上传完成: {filename} (size={file_size / 1024 / 1024:.2f}MB) ==========")

            is_html = False

            with open(file_path, 'rb') as f:

                header = f.read(200)

            if b'<html' in header.lower() or b'<!doctype' in header.lower():

                is_html = True

            reader = ExcelReader(file_path)

            reader.open()

            sheet_names = reader.get_sheet_names()

            reader.close()

            _delete_chunk_meta(upload_id)

            logger.info(f"上传成功: file_id={file_id}, sheets={sheet_names}, is_html={is_html}")

            return jsonify({

                'status': 'success',

                'data': {

                    'file_id': file_id, 'file_name': filename,

                    'sheet_names': sheet_names,

                    'file_size_mb': round(file_size / 1024 / 1024, 2),

                    'is_html': is_html,

                }

            })

        except Exception as e:

            logger.error(f"分块上传文件分析失败: {traceback.format_exc()}")

            try:

                os.unlink(file_path)

            except Exception as e:

                logger.debug('忽略异常: %s', e)

            _delete_chunk_meta(upload_id)

            return jsonify({'error': str(e)}), 500



    # ==================== 文件下载 ====================



    @bp.route('/download/<filename>')

    def download_file(filename):

        from werkzeug.utils import secure_filename

        safe_name = secure_filename(filename)

        if not safe_name:

            return jsonify({'error': '无效的文件名'}), 400

        if safe_name != filename:

            # 文件名含空格等字符时 secure_filename 会改写它；只要不含路径分隔符/穿越，

            # 就保留原名查找，否则带空格的文件永远下载不了（400）。

            if os.path.basename(filename) == filename and '..' not in filename:

                safe_name = filename

            else:

                return jsonify({'error': '无效的文件名'}), 400

        filepath = os.path.join(current_app.config['UPLOAD_FOLDER'], safe_name)

        if os.path.exists(filepath):

            is_pdf = safe_name.lower().endswith('.pdf')

            return send_file(filepath, as_attachment=not is_pdf)

        filepath = os.path.join(current_app.config['PDF_FOLDER'], safe_name)

        if os.path.exists(filepath):

            is_pdf = safe_name.lower().endswith('.pdf')

            return send_file(filepath, as_attachment=not is_pdf)

        return jsonify({'error': '文件不存在'}), 404



    # ==================== NoteNB 笔记应用路由 ====================



    @bp.route('/noteNB')

    def notenb_redirect():

        return redirect('/noteNB/')



    @bp.route('/noteNB/')

    def notenb_index():

        return render_template('notes.html')



    @bp.route('/noteNB/assets/<path:filename>')

    def notenb_assets(filename):

        notenb_assets_dir = os.path.join(notenb_dist, 'assets')

        return send_from_directory(notenb_assets_dir, filename)



    @bp.route('/noteNB/<path:path>')

    def notenb_catch_all(path):

        file_path = os.path.join(notenb_dist, path)

        if os.path.isfile(file_path):

            return send_file(file_path)

        return notenb_index()



    # ==================== 静态资源路由 ====================



    @bp.route('/assets/<path:filename>')

    def serve_assets(filename):

        assets_dir = os.path.join(base_dir, 'assets')

        return send_from_directory(assets_dir, filename)



    # ==================== Dashboard 研发健康度数据 ====================



    @bp.route('/api/dashboard/stats', methods=['GET'])

    @login_required_or_guest

    def api_dashboard_stats():

        """Dashboard 研发健康度看板数据接口

        返回 bug_trend、mttf、version_progress、personal_efficiency、project_overview

        数据优先从数据库/缓存聚合，无真实数据源的字段返回合理默认值

        """

        # 访问计数（真实数据）

        visit_count = _read_visit_count()



        # Bug 趋势（近7天，占位数据 — 后续可对接 CR 分析结果表）

        bug_trend = {

            'days': ['周一', '周二', '周三', '周四', '周五', '周六', '周日'],

            'values': [12, 8, 15, 6, 10, 3, 5],

            'total': 59,

            'avg': 8.4,

            'peak': 15

        }



        # MTTF 指标（占位数据 — 后续可对接挂测结果表）

        mttf = {

            'value': 128.5,

            'unit': 'h',

            'target': 120,

            'trend': 'up',

            'trend_pct': 12.3,

            'test_cycle': '7×24h 挂测',

            'major_failure': 'Malloc 失败 (3次)',

            'product': 'SR6'

        }



        # 版本进度（占位数据 — 后续可对接项目管理）

        version_progress = {

            'version': 'v5.0.0',

            'milestone': '迭代1',

            'items': [

                {'name': '后端 Blueprint 拆分', 'pct': 100, 'status': 'done'},

                {'name': '前端组件库统一', 'pct': 80, 'status': 'doing'},

                {'name': 'Dashboard 看板', 'pct': 60, 'status': 'doing'},

                {'name': '统一上传/历史组件', 'pct': 100, 'status': 'done'}

            ]

        }



        # 个人效能（占位数据 — 后续可对接 Jira/站会数据）

        personal_efficiency = {

            'today_todos': 3,

            'week_resolved': 7,

            'month_commits': 12,

            'on_time_rate': 89

        }



        # 项目概览

        project_overview = {

            'current_version': 'v5.0.0 (迭代1)',

            'status': '活跃开发中',

            'product_lines': 'E62 / SR5 / SR6 智能手表',

            'milestone': 'SR6 CP2 质量攻坚',

            'repo': 'github.com/wangys38-cyber/Potential-tools',

            'deploy_platform': 'Railway (wangys666.top)',

            'tech_stack': 'Flask + 原生前端 + Blueprint',

            'visit_count': visit_count

        }



        return jsonify({

            'status': 'success',

            'data': {

                'bug_trend': bug_trend,

                'mttf': mttf,

                'version_progress': version_progress,

                'personal_efficiency': personal_efficiency,

                'project_overview': project_overview,

                'generated_at': int(time.time())

            }

        })



    # ==================== 用户活动统计 ====================



    @bp.route('/api/workflows')

    @login_required_or_guest

    def api_workflows():

        """获取可用的工作流定义"""

        workflows = [

            {

                'id': 'cr-to-plan',

                'name': 'CR 分析 → 修复计划',

                'description': '将 CR 问题分析结果导入计划库，自动生成修复排期',

                'steps': [

                    {'tool': 'excel-analysis', 'name': 'CR 问题分析', 'action': '上传 Jira Excel 进行分析'},

                    {'tool': 'plan-generator', 'name': '计划库', 'action': '导入 CR 数据生成修复计划'},

                ],

                'pipeline_key': 'cr_to_plan',

            },

            {

                'id': 'log-to-bug',

                'name': '日志分析 → Bug 趋势',

                'description': '将日志根因分析结果推送到 Bug 趋势看板进行跟踪',

                'steps': [

                    {'tool': 'log-analyzer', 'name': '日志根因分析', 'action': '上传设备日志定位根因'},

                    {'tool': 'bug-trend', 'name': 'Bug 趋势看板', 'action': '查看问题趋势和分布'},

                ],

                'pipeline_key': 'log_to_bug',

            },

            {

                'id': 'meeting-to-plan',

                'name': '会议纪要 → 计划节点',

                'description': '将会议纪要中的待办事项自动流转到项目计划',

                'steps': [

                    {'tool': 'meeting-minutes', 'name': '会议纪要', 'action': '语音转写 + AI 生成纪要'},

                    {'tool': 'plan-generator', 'name': '计划库', 'action': '待办事项自动转入计划节点'},

                ],

                'pipeline_key': 'meeting-minutes_to_plan',

            },

            {

                'id': 'standup-to-weekly',

                'name': '站会 → 周报',

                'description': '站会数据自动汇总到智能周报',

                'steps': [

                    {'tool': 'daily-standup', 'name': '每日站会', 'action': '输入昨日/今日/阻塞'},

                    {'tool': 'weekly-report', 'name': '智能周报', 'action': '自动汇总站会数据生成周报'},

                ],

                'pipeline_key': 'weekly_sources',

            },

            {

                'id': 'cr-to-kg',

                'name': 'CR 分析 → 知识图谱',

                'description': '将 CR 分析数据一键导入研发知识图谱',

                'steps': [

                    {'tool': 'excel-analysis', 'name': 'CR 问题分析', 'action': '上传分析 CR 数据'},

                    {'tool': 'knowledge-graph', 'name': '研发知识图谱', 'action': '一键导入构建知识网络'},

                ],

                'pipeline_key': None,

            },

        ]

        return jsonify({'status': 'success', 'data': workflows})



    @bp.route('/api/search')

    @login_required

    def api_search():

        """全局搜索：跨笔记、用户数据、图表模板"""

        query = request.args.get('q', '').strip()

        if not query:

            return jsonify({'status': 'success', 'data': {'notes': [], 'user_data': [], 'charts': [], 'total': 0}})

        results = db.global_search(g.user['id'], query, limit=20)

        return jsonify({'status': 'success', 'data': results, 'query': query})



    @bp.route('/api/my-activity')

    @login_required

    def api_my_activity():

        """获取当前用户的活动统计"""

        days = int(request.args.get('days', 30))

        days = max(1, min(days, 365))

        stats = db.get_user_activity_stats(g.user['id'], days=days)

        return jsonify({'status': 'success', 'data': stats})



    # ==================== 用户数据导出 ====================



    @bp.route('/api/export-my-data')

    @login_required

    def api_export_my_data():

        """导出用户数据（JSON / CSV）"""

        import json as _json

        import csv as _csv

        import io as _io



        user_id = g.user['id']

        fmt = request.args.get('format', 'json').lower()



        # 收集用户数据

        user_info = db.get_user_by_id(user_id) or {}

        user_data_list = db.get_user_data_list(user_id, limit=1000)

        notes = db.get_notes(user_id, limit=1000) if hasattr(db, 'get_notes') else []

        activity_stats = db.get_user_activity_stats(user_id, days=90)

        ai_config = db.get_user_ai_config(user_id) if hasattr(db, 'get_user_ai_config') else {}

        chart_templates = []

        try:

            with db.engine.connect() as conn:

                rows = conn.execute(

                    db.text("SELECT name, chart_type, config, created_at FROM chart_templates WHERE user_id = :uid"),

                    {'uid': user_id}

                ).fetchall()

                chart_templates = [{'name': r[0], 'chart_type': r[1], 'config': r[2], 'created_at': r[3]} for r in rows]

        except Exception as e:

            logger.debug('忽略异常: %s', e)



        export_data = {

            'user': {

                'id': user_info.get('id'),

                'name': user_info.get('name', ''),

                'email': user_info.get('email', ''),

                'provider': user_info.get('provider', ''),

            },

            'user_data': user_data_list,

            'notes': notes,

            'chart_templates': chart_templates,

            'activity_stats': activity_stats,

            'ai_config': {k: '***' if k == 'api_key' else v for k, v in (ai_config or {}).items()},

            'exported_at': int(time.time()),

        }



        if fmt == 'csv':

            # CSV 格式：将 user_data 和 notes 扁平化

            output = _io.StringIO()

            writer = _csv.writer(output)

            writer.writerow(['类型', '标题', '内容', '创建时间'])

            for item in user_data_list:

                writer.writerow([

                    item.get('data_type', ''),

                    item.get('title', ''),

                    str(item.get('content', ''))[:500],

                    item.get('created_at', ''),

                ])

            for note in notes:

                writer.writerow([

                    'note',

                    note.get('title', ''),

                    str(note.get('content', ''))[:500],

                    note.get('created_at', ''),

                ])

            resp = make_response(output.getvalue())

            resp.headers['Content-Type'] = 'text/csv; charset=utf-8'

            resp.headers['Content-Disposition'] = f'attachment; filename="my-data-{int(time.time())}.csv"'

            return resp



        # 默认 JSON 格式

        resp = make_response(_json.dumps(export_data, ensure_ascii=False, default=str, indent=2))

        resp.headers['Content-Type'] = 'application/json; charset=utf-8'

        resp.headers['Content-Disposition'] = f'attachment; filename="my-data-{int(time.time())}.json"'

        return resp



    return bp

