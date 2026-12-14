# -*- coding: utf-8 -*-
"""稳定性专项：关键词命中、排序、旧快照兜底与空结果渲染。"""
from services import stability


def _issue(**kw):
    base = {
        'issue_id': 'EKSANTOS-1', 'title': '', 'module': 'FW_System',
        'status': 'New', 'severity': 'Major', 'developer': 'dev.user@example.com',
        'create_date': '2026-12-01 10:00:00',
    }
    base.update(kw)
    return base


def test_scan_classifies_categories_and_counts():
    issues = [
        _issue(issue_id='EKSANTOS-1', title='设备夜间自动死机', severity='Blocker'),
        _issue(issue_id='EKSANTOS-2', title='手表反复重启，无法进入桌面'),
        _issue(issue_id='EKSANTOS-3', title='滑动到负一屏出现白屏', status='Verified'),
        _issue(issue_id='EKSANTOS-4', title='睡眠数据同步延迟 5 分钟'),
    ]
    result = stability.scan(issues)

    assert result['total'] == 3
    assert result['unresolved'] == 2
    assert result['by_category'] == {'hang': 1, 'reboot': 1, 'screen': 1, 'crash': 0}
    assert [h['issue_id'] for h in result['items']] == ['EKSANTOS-1', 'EKSANTOS-2', 'EKSANTOS-3']


def test_scan_orders_unresolved_then_severity():
    issues = [
        _issue(issue_id='EKSANTOS-LOW', title='偶现卡死', severity='Minor'),
        _issue(issue_id='EKSANTOS-CRIT', title='冻屏后无法唤醒', severity='Critical'),
        _issue(issue_id='EKSANTOS-BLOCK', title='开机死机', severity='Blocker'),
        _issue(issue_id='EKSANTOS-OLD', title='旧的重启问题', severity='Blocker', status='Closed'),
    ]
    ids = [h['issue_id'] for h in stability.scan(issues)['items']]

    assert ids == ['EKSANTOS-BLOCK', 'EKSANTOS-CRIT', 'EKSANTOS-LOW', 'EKSANTOS-OLD']


def test_scan_matches_english_variants_but_not_unrelated_words():
    hits = stability.scan([
        _issue(issue_id='EKSANTOS-1', title='Device rebooted automatically overnight'),
        _issue(issue_id='EKSANTOS-2', title='Screen freezes when opening camera'),
        _issue(issue_id='EKSANTOS-3', title='App crashes on startup'),
        _issue(issue_id='EKSANTOS-4', title='Restartable download service refactor'),
    ])

    assert {h['issue_id'] for h in hits['items']} == {'EKSANTOS-1', 'EKSANTOS-2', 'EKSANTOS-3'}
    assert 'restartable' not in [h['title'].lower() for h in hits['items']]


def test_scan_ignores_phone_hangup_but_keeps_real_freeze():
    hangup = stability.scan([_issue(title='Watch hangs up the VoIP call immediately')])
    assert hangup['total'] == 0

    real = stability.scan([_issue(title='通话中手表死机，随后挂断')])
    assert real['by_category']['hang'] == 1


def test_scan_ignores_non_stability_titles():
    result = stability.scan([
        _issue(issue_id='EKSANTOS-1', title='表盘字体颜色与设计稿不一致'),
        _issue(issue_id='EKSANTOS-2', title='蓝牙断连后音乐暂停'),
    ])

    assert result['total'] == 0
    assert result['items'] == []


def test_render_no_hits_keeps_section():
    lines = stability.render({'generated_at': '2026-12-03 08:00', 'stability': {
        'total': 0, 'unresolved': 0, 'by_category': {}, 'items': []}})
    text = '\n'.join(lines)

    assert '### 2.1 稳定性问题专项（死机 / 重启 / 冻屏）' in text
    assert '未检索到死机、重启、冻屏类问题' in text


def test_render_lists_only_unresolved_rows():
    snap = {'generated_at': '2026-12-03 08:00', 'stability': stability.scan([
        _issue(issue_id='EKSANTOS-1', title='设备死机', severity='Blocker',
               create_date='2026-11-20 10:00:00'),
        _issue(issue_id='EKSANTOS-2', title='设备重启', status='Closed'),
    ])}
    text = '\n'.join(stability.render(snap))

    assert 'EKSANTOS-1' in text
    assert 'EKSANTOS-2' not in text
    assert '未解决 **1** 条' in text
    assert '| 13 |' in text  # 2026-11-20 → 2026-12-03


def test_render_marks_fallback_when_snapshot_has_no_stability():
    snap = {
        'generated_at': '2026-12-03 08:00',
        'unresolved_bc': [{'id': 'EKSANTOS-9', 'title': '升级后反复重启',
                           'module': 'FW_OTA', 'sev': 'Blocker', 'status': 'New',
                           'developer': 'qa.user@example.com', 'created': '2026-12-02 09:00:00'}],
        'modules': [],
    }
    text = '\n'.join(stability.render(snap))

    assert '本快照未包含全量稳定性扫描结果' in text
    assert 'EKSANTOS-9' in text
