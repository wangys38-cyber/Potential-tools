from pathlib import Path

import pytest

from services import cr_reminder


def _raw(project='EKSANTOS'):
    return cr_reminder.load_project(project)


def test_overview_counts_match_snapshot():
    data = _raw()
    overview = cr_reminder.build_overview('EKSANTOS')
    raw_items = data.get('unresolved_bc') or []
    assert overview['unresolved_total'] == len(raw_items)
    for severity in ('blocker', 'critical', 'major'):
        assert overview['severity_counts'][severity] == sum(
            1 for item in raw_items if (item.get('sev') or '').lower() == severity
        )
    assert overview['project']['key'] == 'EKSANTOS'
    assert overview['items'][0]['url'].startswith('https://edart.motorola.com/browse/')


def test_directory_replaces_temp_account_with_real_email():
    contacts = Path(__file__).resolve().parents[1] / 'data' / 'cr_reminder_contacts.json'
    if not contacts.exists():
        pytest.skip('缺少 data/cr_reminder_contacts.json（EDART 通讯录导出），跳过真实目录映射校验')
    overview = cr_reminder.build_overview('EKSANTOS')
    lizhe = next(owner for owner in overview['owners'] if owner['email'] == 'lizhe@zhouhaismart.com')
    assert lizhe['bound'] is True
    assert lizhe['email_source'] == 'directory'
    zhangwang = next(owner for owner in overview['owners'] if owner['key'] == 'zhouhaismart_zhangwang_tmp@extlenovo.com')
    assert zhangwang['email'] == 'zhangwang@zhouhaismart.com'
    assert zhangwang['bound'] is True
    assert overview['missing_email_count'] == 0


def test_unmatched_temp_owner_blocks_send(monkeypatch):
    directory = cr_reminder._load_account_directory()
    directory.pop('zhouhaismart_zhangwang_tmp@extlenovo.com', None)
    monkeypatch.setattr(cr_reminder, '_load_account_directory', lambda: directory)
    with pytest.raises(ValueError, match='尚未绑定邮箱'):
        cr_reminder.send_reminders(
            'EKSANTOS', mode='severity', severities=['blocker'], confirm=True, operator='Tester'
        )


def test_custom_selection_and_unknown_id():
    data = _raw()
    ids = [item['id'] for item in (data.get('unresolved_bc') or [])[:2]]
    result = cr_reminder.build_groups('EKSANTOS', mode='custom', cr_ids=ids)
    assert result['total'] == 2
    assert {item['id'] for item in result['items']} == set(ids)
    with pytest.raises(ValueError):
        cr_reminder.build_groups('EKSANTOS', mode='custom', cr_ids=['EKSANTOS-NOT-EXIST'])


def test_binding_override_is_used_by_owner(monkeypatch, tmp_path):
    monkeypatch.setattr(cr_reminder, 'STORE_PATH', tmp_path / 'cr_reminder.json')
    data = _raw()
    first = (data.get('unresolved_bc') or [])[0]
    owner_key = (first.get('developer') or '').strip()
    # 自包含：给该临时账号一条"目录邮箱"，验证人工绑定与之不同时以绑定为准
    monkeypatch.setattr(cr_reminder, '_load_account_directory', lambda: {
        owner_key.strip().lower(): {'email': 'dir@example.com', 'name': 'Dir Owner', 'source_sheet': ''},
    })
    binding = cr_reminder.save_bindings('EKSANTOS', {
        'owners': {owner_key: {'email': 'override@example.com', 'name': 'Override Owner'}},
        'cc': ['pm@example.com'],
    })
    assert binding['owners'][owner_key]['email'] == 'override@example.com'
    items = cr_reminder.get_unresolved_items('EKSANTOS')
    matched = [item for item in items if item['owner_key'] == owner_key]
    assert matched and matched[0]['owner_email'] == 'override@example.com'
    assert matched[0]['owner_name'] == 'Override Owner'


def test_preview_subject_is_per_owner():
    preview = cr_reminder.preview('EKSANTOS', mode='severity', severities=['blocker'])
    assert preview['total'] > 0
    assert preview['recipient_count'] == len(preview['groups'])
    for group in preview['groups']:
        assert group['count'] == sum(group['severity_counts'].values())
        assert f'{group["count"]} 个未解决 CR' in group['subject']
        assert 'Blocker' in group['subject']
    assert preview['sample'] and preview['sample']['text']


def test_send_reminders_uses_one_message_per_owner(monkeypatch, tmp_path):
    monkeypatch.setattr(cr_reminder, 'STORE_PATH', tmp_path / 'cr_reminder.json')
    monkeypatch.setattr(cr_reminder, 'get_bindings', lambda key: {'owners': {}, 'cc': [], 'signature': ''})
    data = _raw()
    owners = {
        (item.get('developer') or '').strip().lower(): {'email': 'owner@example.com', 'name': 'Owner'}
        for item in (data.get('unresolved_bc') or [])
        if (item.get('developer') or '').strip()
    }
    monkeypatch.setattr(cr_reminder, '_load_account_directory', lambda: owners)
    monkeypatch.setattr(cr_reminder, '_load_smtp', lambda: {
        'smtp_host': 'smtp.example.com', 'smtp_port': 2525,
        'username': 'sender@example.com', 'from_name': 'Potential Tools',
    })

    class FakeServer:
        def __init__(self):
            self.sent = []

        def sendmail(self, sender, recipients, message):
            self.sent.append((sender, recipients, message))

        def quit(self):
            return None

    server = FakeServer()
    monkeypatch.setattr(cr_reminder, '_connect_smtp', lambda cfg: server)
    result = cr_reminder.send_reminders(
        'EKSANTOS', mode='severity', severities=['blocker'], confirm=True, operator='Tester'
    )
    assert result['status'] == 'success'
    assert result['sent'] == result['recipient_count']
    assert len(server.sent) == result['recipient_count']
    assert all(recipients for _, recipients, _ in server.sent)
    record = cr_reminder.load_store()['history'][0]
    assert record['cr_count'] == result['total']
    assert record['operator'] == 'Tester'
