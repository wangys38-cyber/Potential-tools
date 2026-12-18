# -*- coding: utf-8 -*-
"""通知渠道配置检查（V12 P0-3）。

目标：任务保存前就能回答“这封日报到底能不能发出去”，而不是等到执行时
才在日志里留下一条“成功但没发”。

约定：
- 邮件渠道只在任务配置了收件人时才要求 SMTP；
- 飞书渠道只看任务级 webhook 或全局 feishu_bot_config；
- 检查结果里的 missing 用前端可识别的短标识：smtp / feishu。
"""
from db.config import get_config


def _smtp_config():
    return get_config('smtp_mail_config') or {}


def email_status():
    """返回 SMTP 是否可用、缺了哪些字段；以及本机 Outlook 兜底是否可用。

    configured 仍只代表公共邮箱 SMTP 完整（保持旧语义）；
    outlook_ready 表示「SMTP 不可用时能改用本机 Outlook 发」。
    """
    cfg = _smtp_config()
    missing = []
    if not (cfg.get('smtp_host') or '').strip():
        missing.append('smtp_host')
    if not (cfg.get('username') or '').strip():
        missing.append('username')
    if not (cfg.get('password') or '').strip():
        missing.append('password')
    outlook_ready = False
    try:
        from services import mail_transport
        outlook_ready = mail_transport.outlook_fallback_enabled(cfg)
    except Exception:
        outlook_ready = False
    return {
        'channel': 'email',
        'configured': not missing,
        'missing': missing,
        'outlook_ready': outlook_ready,
    }


def feishu_status(task=None):
    """任务级 webhook 优先，其次全局机器人。"""
    task = task or {}
    if (task.get('feishu_webhook') or '').strip():
        return {'channel': 'feishu', 'configured': True, 'source': 'task', 'missing': []}
    cfg = get_config('feishu_bot_config') or {}
    if (cfg.get('webhook_url') or '').strip():
        return {'channel': 'feishu', 'configured': True, 'source': 'global', 'missing': []}
    return {'channel': 'feishu', 'configured': False, 'source': 'none',
            'missing': ['feishu_webhook']}


def check_task_delivery(task):
    """任务保存/执行前的投递能力检查。

    返回 ok、missing（smtp/feishu）、以及两个渠道的明细。
    """
    task = task or {}
    email = email_status()
    feishu = feishu_status(task)

    email_needed = bool(task.get('email_recipients'))
    missing = []
    # 公共邮箱 SMTP 完整，或本机 Outlook 兜底可用，都算能发邮件
    if email_needed and not (email.get('configured') or email.get('outlook_ready')):
        missing.append('smtp')
    if task.get('feishu_notify') and not feishu['configured']:
        missing.append('feishu')

    return {
        'ok': not missing,
        'missing': missing,
        'email_needed': email_needed,
        'email': email,
        'feishu': feishu,
    }
