# -*- coding: utf-8 -*-
"""PDF快转：HTML 文件转 PDF（v13.3.23）回归测试。"""
import io
import os
import time

import app as app_mod
import routes.analysis_excel as ae


def _client():
    a = app_mod.app
    a.config['TESTING'] = True
    c = a.test_client()
    with c.session_transaction() as s:
        tok = 'pdf-html-test-token'
        s['user_id'] = 1
        s['user_name'] = 'smoke'
        s['last_activity'] = time.time()
        s['_csrf_token'] = tok
    return c, {'X-CSRF-Token': tok}


def test_prepare_html_wraps_fragment_and_injects_watermark():
    raw = '<h1>标题</h1><p>正文 A & B</p>'.encode('utf-8')
    out = ae._prepare_html_for_pdf(raw, '机密<水印>')
    assert out.startswith('<!DOCTYPE html>') and '<meta charset="utf-8">' in out
    assert '<h1>标题</h1>' in out and '</body></html>' in out
    # 水印在 </body> 之前，且做了 HTML 转义
    assert out.index('机密&lt;水印&gt;') < out.index('</body>')
    # 没有水印时不插入水印层
    assert 'position:fixed' not in ae._prepare_html_for_pdf(raw, '')


def test_prepare_html_rewrites_legacy_charset_and_detects_gbk():
    gbk = '<html><head><meta http-equiv="Content-Type" content="text/html; charset=gb2312"></head><body>中文内容</body></html>'.encode('gb18030')
    out = ae._prepare_html_for_pdf(gbk)
    assert '中文内容' in out
    assert out.lower().count('charset') == 1 and '<meta charset="utf-8">' in out
    assert 'gb2312' not in out.lower()


def test_upload_html_converts_to_pdf(monkeypatch, tmp_path):
    called = {}

    def fake_render(html_path, pdf_path, **kw):
        called['html'] = open(html_path, encoding='utf-8').read()
        called['kw'] = kw
        with open(pdf_path, 'wb') as f:
            f.write(b'%PDF-1.4 fake')

    monkeypatch.setattr(ae, 'render_pdf', fake_render)
    monkeypatch.setitem(app_mod.app.config, 'PDF_FOLDER', str(tmp_path))
    c, h = _client()
    r = c.post('/upload', headers=h,
               data={'file': (io.BytesIO('<h2>周报</h2><p>内容</p>'.encode('utf-8')), '周报.html'),
                     'watermark': 'CONFIDENTIAL'},
               content_type='multipart/form-data')
    assert r.status_code == 200, r.get_data(as_text=True)
    body = r.get_json()
    assert body['original_name'] == '周报' and body['filename'].endswith('.pdf')
    assert os.path.exists(str(tmp_path / body['filename']))
    assert 'CONFIDENTIAL' in called['html'] and '<h2>周报</h2>' in called['html']
    assert called['kw'].get('extra_wait_ms') == 600


def test_upload_html_rejects_empty_and_other_types(monkeypatch):
    c, h = _client()
    r = c.post('/upload', headers=h, data={'file': (io.BytesIO(b'   '), 'a.htm')},
               content_type='multipart/form-data')
    assert r.status_code == 400 and '空' in r.get_json()['error']
    r = c.post('/upload', headers=h, data={'file': (io.BytesIO(b'hello'), 'a.txt')},
               content_type='multipart/form-data')
    assert r.status_code == 400 and 'HTML' in r.get_json()['error']


def test_md2pdf_page_and_js_accept_html():
    with open('templates/md2pdf.html', encoding='utf-8') as f:
        html = f.read()
    assert '.html,.htm' in html and 'Word/HTML转PDF' in html
    with open('static/js/md2pdf.js', encoding='utf-8') as f:
        js = f.read()
    assert 'wordFileInput.accept=".docx,.html,.htm"' in js
    assert '.endsWith(".html")' in js and '.endsWith(".htm")' in js