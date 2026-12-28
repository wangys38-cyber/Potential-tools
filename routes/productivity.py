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