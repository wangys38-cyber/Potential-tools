# -*- coding: utf-8 -*-
"""平台收尾优化回归：404 语义、导出时间格式、数据源单例加载、归档回溯接口。"""
import datetime
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from app import app
from services import project_status_sync as sync


def _client():
    app.config['TESTING'] = True
    return app.test_client()


def test_unknown_api_returns_404_not_500():
    r = _client().get('/api/definitely-not-a-route-xyz')
    assert r.status_code == 404, r.data[:200]
    body = r.get_json()
    assert body and body.get('status_code') == 404
    assert '服务器内部错误' not in r.data.decode('utf-8')


def test_unknown_page_returns_html_404():
    r = _client().get('/no-such-page-xyz')
    assert r.status_code == 404
    assert r.headers['Content-Type'].startswith('text/html')


def test_export_formats_epoch_created_at(monkeypatch):
    from db import agent_v2

    monkeypatch.setattr(agent_v2, 'get_execution', lambda eid: {
        'id': eid, 'task': 't', 'status': 'completed', 'agent_role': 'general',
        'created_at': 1793887063.3651083, 'total_steps': 0, 'completed_steps': 0,
    })
    monkeypatch.setattr(agent_v2, 'get_steps', lambda eid: [])

    r = _client().get('/api/ai/agent/executions/9002/export')
    assert r.status_code == 200
    text = r.data.decode('utf-8')
    assert '**创建时间**: 20' in text
    assert '1793887063' not in text


def test_data_source_manager_loads_saved_config(monkeypatch):
    from services import data_sources as ds

    tmp = tempfile.mkdtemp(prefix='ds_cfg_')
    cfg = os.path.join(tmp, 'data_sources.json')
    with open(cfg, 'w', encoding='utf-8') as f:
        json.dump({'s1': {'name': 'Jira', 'type': 'jira', 'config': {}, 'enabled': True}}, f)

    monkeypatch.setattr(ds, '_CONFIG_PATH', cfg)
    monkeypatch.setattr(ds.DataSourceManager, '_instance', None)

    manager = ds.DataSourceManager()
    # __new__ 里必须先建 _sources 再读盘，否则配置永远加载不进来
    assert 's1' in manager._sources
    # 再次构造（会重跑 __init__）不能把已加载的配置清空
    again = ds.DataSourceManager()
    assert 's1' in again._sources

    monkeypatch.setattr(ds.DataSourceManager, '_instance', None)


def test_archive_api_lists_and_reads(monkeypatch):
    base = tempfile.mkdtemp(prefix='kb_hist_')
    doc_id = 'project_status_EKSANTOS'
    os.makedirs(os.path.join(base, doc_id))
    for day, text in (('2026-11-04', '第二版'), ('2026-11-05', '第三版')):
        with open(os.path.join(base, doc_id, day + '.md'), 'w', encoding='utf-8') as f:
            f.write(text)
    monkeypatch.setattr(sync, 'ARCHIVE_DIR', base)

    c = _client()
    r = c.get('/knowledge-base/api/archive?doc_id=' + doc_id)
    assert r.status_code == 200
    data = r.get_json()
    assert [v['date'] for v in data['versions']] == ['2026-11-05', '2026-11-04']

    r2 = c.get('/knowledge-base/api/archive/%s/2026-11-05' % doc_id)
    assert r2.status_code == 200
    assert r2.get_json()['content'] == '第三版'

    # 非法日期 / 目录穿越都要被挡掉
    assert c.get('/knowledge-base/api/archive/%s/1999-13-99' % doc_id).status_code == 400
    assert c.get('/knowledge-base/api/archive/%s/../../etc' % doc_id).status_code == 404
    assert c.get('/knowledge-base/api/archive/%s/1999-01-01' % doc_id).status_code == 404
