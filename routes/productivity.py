# -*- coding: utf-8 -*-
"""v13.8.0 高级生产力路由：CR 审批助手 / 一页纸高管汇报 / 中英双语邮件。"""
from __future__ import annotations

import logging
import os

from flask import Blueprint, g, jsonify, render_template, request, session

logger = logging.getLogger(__name__)

productivity_bp = Blueprint('productivity', __name__)


def _uid() -> int:
    return int(getattr(g, 'user_id', None) or session.get('user_id') or 1)


# ==================== 页面 ====================

@productivity_bp.route('/cr-approval')
def cr_approval_page():
    return render_template('cr_approval.html', nav_title='CR 审批助手')


@productivity_bp.route('/one-pager')
def one_pager_page():
    return render_template('one_pager.html', nav_title='一页纸汇报',
                           project=(request.args.get('project') or '').strip())


@productivity_bp.route('/bilingual-mail')
def bilingual_mail_page():
    return render_template('bilingual_mail.html', nav_title='中英双语邮件')


# ==================== CR 审批助手 API ====================

@productivity_bp.route('/api/cr-approval', methods=['GET', 'POST'])
def api_cr_approval():
    from services import cr_approval
    if request.method == 'POST':
        data = request.get_json(silent=True, force=True) or {}
        raw = data.get('ids') or data.get('text') or ''
    else:
        raw = request.args.get('ids') or request.args.get('text') or ''
    if isinstance(raw, (list, tuple)):
        ids = [str(x).upper() for x in raw if str(x).strip()]
    else:
        ids = cr_approval.extract_ids(raw)
    try:
        result = cr_approval.build_approval(ids)
        return jsonify({'status': 'success', **result})
    except Exception as exc:
        logger.warning('CR 审批助手失败: %s', exc, exc_info=True)
        return jsonify({'status': 'error', 'error': str(exc)}), 500


# ==================== 一页纸高管汇报 API ====================

@productivity_bp.route('/api/one-pager', methods=['GET', 'POST'])
def api_one_pager():
    from services import one_pager
    if request.method == 'POST':
        data = request.get_json(silent=True, force=True) or {}
        project = (data.get('project') or '').strip()
        want_ppt = bool(data.get('pptx', True))
    else:
        project = (request.args.get('project') or '').strip()
        want_ppt = str(request.args.get('pptx') or '').lower() in ('1', 'true', 'yes')
    try:
        result = one_pager.build_one_pager(project=project, user_id=_uid())
        resp = {
            'status': 'success',
            'date': result['date'],
            'scope': result['scope'],
            'project': result.get('project') or {},
            'markdown': result['markdown'],
            'progress': result.get('progress') or [],
            'risks': result.get('risks') or [],
            'decisions': result.get('decisions') or [],
            'plan_changes': result.get('plan_changes') or [],
            'pptx_url': '',
        }
        if want_ppt:
            path = one_pager.generate_pptx(result)
            fname = os.path.basename(path)
            resp['pptx_url'] = f'/static/generated/{fname}'
            resp['pptx_name'] = fname
        return jsonify(resp)
    except Exception as exc:
        logger.warning('生成一页纸汇报失败: %s', exc, exc_info=True)
        return jsonify({'status': 'error', 'error': str(exc)}), 500


# ==================== 中英双语邮件 API ====================

@productivity_bp.route('/milestone-ready')
def milestone_ready_page():
    return render_template('milestone_ready.html', nav_title='里程碑就绪度',
                           project=(request.args.get('project') or '').strip(),
                           milestone=(request.args.get('milestone') or '').strip())


@productivity_bp.route('/inbox-brief')
def inbox_brief_page():
    return render_template('inbox_brief.html', nav_title='收件箱简报')


@productivity_bp.route('/plan-notice')
def plan_notice_page():
    return render_template('plan_notice.html', nav_title='计划变更通知',
                           plan_id=(request.args.get('plan_id') or '').strip())


@productivity_bp.route('/follow-ups')
def follow_ups_page():
    return render_template('follow_ups.html', nav_title='等待回复雷达')


@productivity_bp.route('/risk-radar')
def risk_radar_page():
    return render_template('risk_radar.html', nav_title='风险雷达')


@productivity_bp.route('/api/risk-radar', methods=['GET', 'POST'])
def api_risk_radar():
    from services import risk_radar
    try:
        result = risk_radar.build_risk_radar(user_id=_uid())
        return jsonify({'status': 'success', **result})
    except Exception as exc:
        logger.warning('风险雷达生成失败: %s', exc, exc_info=True)
        return jsonify({'status': 'error', 'error': str(exc)}), 500


@productivity_bp.route('/api/risk-radar/weekly', methods=['GET', 'POST'])
def api_risk_radar_weekly():
    """v13.11.0 本周风险走势 / 周度复盘（近 7 天，可传 days 看 14 天）。"""
    from services import risk_radar
    data = {}
    if request.method == 'POST':
        data = request.get_json(silent=True, force=True) or {}
    else:
        data = request.args
    try:
        days = int(data.get('days') or 7)
    except (TypeError, ValueError):
        days = 7
    try:
        result = risk_radar.weekly_review(user_id=_uid(), days=days)
        return jsonify({'status': 'success', **result})
    except Exception as exc:
        logger.warning('周度风险复盘失败: %s', exc, exc_info=True)
        return jsonify({'status': 'error', 'error': str(exc)}), 500


@productivity_bp.route('/today')
def today_page():
    return render_template('today.html', nav_title='今日总控台')


@productivity_bp.route('/api/today', methods=['GET', 'POST'])
def api_today():
    from services import today_cockpit
    if request.method == 'POST':
        data = request.get_json(silent=True, force=True) or {}
    else:
        data = request.args
    refresh = str(data.get('refresh') or '').lower() in ('1', 'true', 'yes', 'on')
    try:
        result = today_cockpit.build_today(user_id=_uid(), refresh=refresh)
        return jsonify({'status': 'success', **result})
    except Exception as exc:
        logger.warning('今日总控台生成失败: %s', exc, exc_info=True)
        return jsonify({'status': 'error', 'error': str(exc)}), 500


@productivity_bp.route('/api/follow-ups', methods=['GET', 'POST'])
def api_follow_ups():
    from services import follow_up
    if request.method == 'POST':
        data = request.get_json(silent=True, force=True) or {}
    else:
        data = request.args
    try:
        min_days = data.get('min_days', 2)
        days = data.get('days', 14)
        who = (data.get('who') or '').strip()
        refresh = str(data.get('refresh') or '').lower() in ('1', 'true', 'yes', 'on')
        result = follow_up.build_followups(user_id=_uid(), min_days=min_days, days=days,
                                           who=who, refresh=refresh)
        return jsonify({'status': 'success', **result})
    except Exception as exc:
        logger.warning('等待回复雷达失败: %s', exc, exc_info=True)
        return jsonify({'status': 'error', 'error': str(exc)}), 500


@productivity_bp.route('/api/milestone-ready', methods=['GET', 'POST'])
def api_milestone_ready():
    from services import milestone_ready
    if request.method == 'POST':
        data = request.get_json(silent=True, force=True) or {}
        project = (data.get('project') or '').strip()
        milestone = (data.get('milestone') or '').strip()
    else:
        project = (request.args.get('project') or '').strip()
        milestone = (request.args.get('milestone') or '').strip()
    try:
        result = milestone_ready.build_readiness(project=project, user_id=_uid(), milestone=milestone)
        return jsonify({'status': 'success', **result})
    except Exception as exc:
        logger.warning('里程碑就绪度生成失败: %s', exc, exc_info=True)
        return jsonify({'status': 'error', 'error': str(exc)}), 500


@productivity_bp.route('/api/inbox-brief', methods=['GET', 'POST'])
def api_inbox_brief():
    from services import inbox_brief
    if request.method == 'POST':
        data = request.get_json(silent=True, force=True) or {}
        limit = data.get('limit') or 20
    else:
        limit = request.args.get('limit') or 20
    try:
        result = inbox_brief.build_inbox_brief(user_id=_uid(), limit=limit)
        return jsonify({'status': 'success', **result})
    except Exception as exc:
        logger.warning('收件箱简报失败: %s', exc, exc_info=True)
        return jsonify({'status': 'error', 'error': str(exc)}), 500


@productivity_bp.route('/api/inbox-brief/to-action', methods=['POST'])
def api_inbox_to_action():
    """把一封未读邮件转成行动项（用户点击才执行，不会自动操作收件箱）。"""
    from services import action_items, inbox_brief
    data = request.get_json(silent=True, force=True) or {}
    subject = (data.get('subject') or '').strip()
    if not subject:
        return jsonify({'status': 'error', 'error': '缺少邮件主题'}), 400
    try:
        who = (data.get('who') or data.get('sender_name') or data.get('sender') or '').strip()
        project = (data.get('project') or '').strip()
        notes = (data.get('snippet') or '').strip()
        if data.get('received_time'):
            notes = f"来自邮件（{data['received_time']}）：{notes}"
        item = action_items.add_item(
            _uid(), inbox_brief.to_action_title({'subject': subject}),
            owner=who, project=project, due_date=(data.get('deadline') or ''),
            notes=notes, source='inbox')
        if not item:
            return jsonify({'status': 'error', 'error': '创建行动项失败'}), 400
        return jsonify({'status': 'success', 'item': item})
    except Exception as exc:
        logger.warning('邮件转行动项失败: %s', exc, exc_info=True)
        return jsonify({'status': 'error', 'error': str(exc)}), 500


@productivity_bp.route('/api/inbox-brief/read', methods=['POST'])
def api_inbox_mark_read():
    """用户手动点击「标记已读」才调用；失败返回明确原因。"""
    data = request.get_json(silent=True, force=True) or {}
    entry_id = (data.get('entry_id') or '').strip()
    if not entry_id:
        return jsonify({'status': 'error', 'error': '缺少邮件 entry_id'}), 400
    try:
        from services import outlook_mail
        ok = outlook_mail.mark_mail_read(entry_id)
        if not ok:
            return jsonify({'status': 'error', 'error': 'Outlook 不可用或邮件已移动，未能标记已读'}), 400
        return jsonify({'status': 'success'})
    except Exception as exc:
        logger.warning('标记邮件已读失败: %s', exc, exc_info=True)
        return jsonify({'status': 'error', 'error': str(exc)}), 500


@productivity_bp.route('/api/mail-bilingual', methods=['POST'])
def api_mail_bilingual():
    from services import mail_bilingual
    data = request.get_json(silent=True, force=True) or {}
    points = (data.get('points') or '').strip()
    if not points:
        return jsonify({'status': 'error', 'error': '请先填写中文要点'}), 400
    tone = (data.get('tone') or '').strip() or mail_bilingual.detect_tone(points)
    try:
        result = mail_bilingual.generate_bilingual_mail(
            points, tone=tone,
            recipient=(data.get('recipient') or '').strip(),
            sender=(data.get('sender') or '').strip(),
            subject=(data.get('subject') or '').strip(),
            use_llm=bool(data.get('use_llm', True)))
        return jsonify({'status': 'success', **result,
                        'markdown': mail_bilingual.format_markdown(result),
                        'tones': {k: v['label'] for k, v in mail_bilingual.TONES.items()},
                        'glossary_all': mail_bilingual.GLOSSARY})
    except Exception as exc:
        logger.warning('双语邮件生成失败: %s', exc, exc_info=True)
        return jsonify({'status': 'error', 'error': str(exc)}), 500