"""邮件通讯录 Blueprint — 本地发邮件 / 语音说姓名直接找到邮箱地址。

存储：runtime `data/email_contacts.json`（由 services.email_contacts 统一管理）。
接口（均需登录，全局 CSRF 校验）：
  GET    /api/email/contacts                列出 / 搜索联系人，同时返回「本人邮箱」与 Outlook 可用状态
  POST   /api/email/contacts                新增联系人 {name, email, aliases[], note, is_self, favorite}
  PUT    /api/email/contacts/<cid>          修改联系人
  DELETE /api/email/contacts/<cid>          删除联系人
  POST   /api/email/contacts/import         批量导入 {text: "张伟, zhangwei@x.com\\n李四 ..."} 或 {contacts:[...]}
  POST   /api/email/contacts/import-outlook 从本机 Outlook 联系人文件夹导入
  POST   /api/email/contacts/resolve        解析口语收件人 {"text": "张威"} → 匹配到的联系人
"""
from flask import Blueprint, request, jsonify, session
import logging

from services import email_contacts as ec

logger = logging.getLogger(__name__)


def _parse_aliases(raw):
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    return [x.strip() for x in str(raw or '').replace('，', ',').replace('、', ',').split(',') if x.strip()]


def _need_login():
    return not session.get('user_id')


def create_email_contacts_blueprint():
    bp = Blueprint('email_contacts', __name__)

    @bp.route('/api/email/contacts', methods=['GET'])
    def api_list_contacts():
        if _need_login():
            return jsonify({'status': 'error', 'error': '请先登录'}), 401
        try:
            q = (request.args.get('q') or '').strip()
            items = ec.find_contacts(q) if q else ec.list_contacts()
            outlook_ok = False
            try:
                from services import outlook_mail
                outlook_ok = bool(outlook_mail.available())
            except Exception:
                outlook_ok = False
            return jsonify({'status': 'success', 'contacts': items, 'count': len(items),
                            'self_email': ec.self_email_hint(), 'outlook_available': outlook_ok})
        except Exception as exc:
            logger.exception('读取邮件通讯录失败')
            return jsonify({'status': 'error', 'error': str(exc)}), 500

    @bp.route('/api/email/contacts', methods=['POST'])
    def api_add_contact():
        if _need_login():
            return jsonify({'status': 'error', 'error': '请先登录'}), 401
        data = request.get_json(silent=True) or {}
        try:
            item = ec.add_contact(
                data.get('name'), data.get('email'),
                aliases=_parse_aliases(data.get('aliases')),
                note=data.get('note') or '',
                is_self=bool(data.get('is_self')),
                favorite=bool(data.get('favorite')),
            )
            return jsonify({'status': 'success', 'contact': item})
        except ValueError as exc:
            return jsonify({'status': 'error', 'error': str(exc)}), 400
        except Exception as exc:
            logger.exception('新增邮件联系人失败')
            return jsonify({'status': 'error', 'error': str(exc)}), 500

    @bp.route('/api/email/contacts/<cid>', methods=['PUT', 'PATCH'])
    def api_update_contact(cid):
        if _need_login():
            return jsonify({'status': 'error', 'error': '请先登录'}), 401
        data = request.get_json(silent=True) or {}
        fields = {}
        if 'name' in data:
            fields['name'] = data.get('name')
        if 'email' in data:
            fields['email'] = data.get('email')
        if 'aliases' in data:
            fields['aliases'] = _parse_aliases(data.get('aliases'))
        if 'note' in data:
            fields['note'] = data.get('note') or ''
        if 'is_self' in data:
            fields['is_self'] = bool(data.get('is_self'))
        if 'favorite' in data:
            fields['favorite'] = bool(data.get('favorite'))
        try:
            item = ec.update_contact(cid, **fields)
            if not item:
                return jsonify({'status': 'error', 'error': '联系人不存在'}), 404
            return jsonify({'status': 'success', 'contact': item})
        except ValueError as exc:
            return jsonify({'status': 'error', 'error': str(exc)}), 400
        except Exception as exc:
            logger.exception('修改邮件联系人失败')
            return jsonify({'status': 'error', 'error': str(exc)}), 500

    @bp.route('/api/email/contacts/<cid>', methods=['DELETE'])
    def api_delete_contact(cid):
        if _need_login():
            return jsonify({'status': 'error', 'error': '请先登录'}), 401
        try:
            ok = ec.delete_contact(cid)
            if not ok:
                return jsonify({'status': 'error', 'error': '联系人不存在'}), 404
            return jsonify({'status': 'success'})
        except Exception as exc:
            logger.exception('删除邮件联系人失败')
            return jsonify({'status': 'error', 'error': str(exc)}), 500

    @bp.route('/api/email/contacts/import', methods=['POST'])
    def api_import_contacts():
        if _need_login():
            return jsonify({'status': 'error', 'error': '请先登录'}), 401
        data = request.get_json(silent=True) or {}
        try:
            if data.get('contacts'):
                stats = ec.import_contacts(data.get('contacts') or [])
            else:
                stats = ec.import_from_text(str(data.get('text') or ''))
            return jsonify({'status': 'success', 'added': stats.get('added', 0),
                            'updated': stats.get('updated', 0), 'skipped': stats.get('skipped', 0),
                            'count': len(ec.list_contacts())})
        except Exception as exc:
            logger.exception('批量导入邮件通讯录失败')
            return jsonify({'status': 'error', 'error': str(exc)}), 500

    @bp.route('/api/email/contacts/import-outlook', methods=['POST'])
    def api_import_outlook():
        if _need_login():
            return jsonify({'status': 'error', 'error': '请先登录'}), 401
        try:
            stats = ec.import_from_outlook(limit=800)
            if not stats.get('ok'):
                return jsonify({'status': 'error', 'error': stats.get('error') or '读取本机 Outlook 联系人失败',
                                'added': 0, 'skipped': 0}), 400
            return jsonify({'status': 'success', 'added': stats.get('added', 0),
                            'updated': stats.get('updated', 0), 'skipped': stats.get('skipped', 0),
                            'read': stats.get('read', 0), 'count': len(ec.list_contacts())})
        except Exception as exc:
            logger.exception('从 Outlook 导入联系人失败')
            return jsonify({'status': 'error', 'error': str(exc)}), 500

    @bp.route('/api/email/contacts/resolve', methods=['POST'])
    def api_resolve_contacts():
        if _need_login():
            return jsonify({'status': 'error', 'error': '请先登录'}), 401
        data = request.get_json(silent=True) or {}
        text = str(data.get('text') or '').strip()
        if not text:
            return jsonify({'status': 'error', 'error': '请输入要解析的收件人'}), 400
        self_name = (session.get('user_name') or session.get('username') or '').strip()
        try:
            hit = ec.recipient_from_text(text, self_name=self_name, self_email=ec.self_email_hint())
            if hit.get('status') == 'ok':
                names = list(hit.get('names') or [])
                emails = list(hit.get('emails') or [])
                return jsonify({'status': 'success', 'matched': True,
                                'recipients': [
                                    {'name': names[i] if i < len(names) else '', 'email': e}
                                    for i, e in enumerate(emails)
                                ]})
            return jsonify({'status': 'success', 'matched': False, 'reason': hit.get('status'),
                            'token': hit.get('token') or text,
                            'candidates': hit.get('candidates') or [],
                            'message': hit.get('message') or ''})
        except Exception as exc:
            logger.exception('解析邮件收件人失败')
            return jsonify({'status': 'error', 'error': str(exc)}), 500

    return bp