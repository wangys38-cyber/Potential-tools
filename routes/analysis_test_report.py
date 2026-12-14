# -*- coding: utf-8 -*-
"""analysis_test_report（V10.0 P4 由 routes/analysis.py 拆分，逻辑未改动）。"""
from routes.analysis_common import *  # noqa: F401,F403
from routes.analysis_common import (  # noqa: F401
    _CST, _analyze_test_report, _build_test_report_html, _call_ai, _call_ai_stream,
)
import logging

logger = logging.getLogger(__name__)


def api_test_report_analyze():
    """上传测试报告Excel，返回sheet列表和文件ID"""
    if 'file' not in request.files:
        return jsonify({'error': '请选择文件'}), 400
    file = request.files['file']
    if file.filename == '':
        return jsonify({'error': '请选择文件'}), 400
    filename_lower = file.filename.lower()
    if not (filename_lower.endswith('.xlsx') or filename_lower.endswith('.xls') or filename_lower.endswith('.csv')):
        return jsonify({'error': '只支持Excel/CSV文件(.xlsx, .xls, .csv)'}), 400
    file.seek(0, 2)
    file_size = file.tell()
    file.seek(0)
    if file_size > 200 * 1024 * 1024:
        return jsonify({'error': f'文件过大({file_size // 1024 // 1024}MB)，最大支持200MB'}), 413
    orig_ext = os.path.splitext(file.filename)[1].lower()
    if orig_ext not in ('.xlsx', '.xls', '.csv'):
        orig_ext = '.xlsx'
    try:
        file_id = hashlib.md5(f"{time.time()}_{file.filename}".encode()).hexdigest()[:16]
        file_path = os.path.join(current_app.config['UPLOAD_FOLDER'], f"test_{file_id}{orig_ext}")
        file.save(file_path)
        reader = ExcelReader(file_path)
        reader.open()
        sheet_names = reader.get_sheet_names()
        reader.close()
        return jsonify({'status': 'success', 'data': {'file_id': file_id, 'file_name': file.filename, 'sheet_names': sheet_names}})
    except Exception as e:
        logger.error(f"测试报告上传失败: {traceback.format_exc()}")
        return jsonify({'error': str(e)}), 500


def api_test_report_analyze_sheet():
    """分析指定sheet的测试报告数据"""
    data = request.get_json(silent=True) or {}
    file_id = data.get('file_id', '')
    sheet_name = data.get('sheet_name', '')
    if not file_id or not sheet_name:
        return jsonify({'error': '缺少参数: file_id, sheet_name'}), 400
    if not validate_file_id(file_id):
        return jsonify({'error': '无效的文件ID'}), 400
    file_path = None
    for ext in ['.xlsx', '.xls', '.csv']:
        candidate = os.path.join(current_app.config['UPLOAD_FOLDER'], f"test_{file_id}{ext}")
        if os.path.exists(candidate):
            file_path = candidate
            break
    if not file_path:
        return jsonify({'error': f'文件不存在: {file_id}'}), 404
    try:
        reader = ExcelReader(file_path)
        reader.open()
        rows = reader.get_sheet_data(sheet_name)
        reader.close()
        if not rows or len(rows) < 2:
            return jsonify({'status': 'done', 'data': {'headers': [], 'summary': {}, 'modules': [], 'developers': [], 'severity': {}, 'status': {}, 'trend': []}})
        headers = [str(c).strip() if c else '' for c in rows[0]]
        data_rows = rows[1:]
        result = _analyze_test_report(headers, data_rows)
        del rows, data_rows
        gc.collect()
        return jsonify({'status': 'done', 'data': result})
    except Exception as e:
        logger.error(f"测试报告分析失败: {traceback.format_exc()}")
        return jsonify({'status': 'error', 'error': str(e)}), 500


def api_test_report_debug():
    """调试接口：返回原始数据前几行"""
    data = request.get_json(silent=True) or {}
    file_id = data.get('file_id', '')
    sheet_name = data.get('sheet_name', '')
    if not file_id or not sheet_name:
        return jsonify({'error': '缺少参数'}), 400
    file_path = None
    for ext in ['.xlsx', '.xls', '.csv']:
        candidate = os.path.join(current_app.config['UPLOAD_FOLDER'], f"test_{file_id}{ext}")
        if os.path.exists(candidate):
            file_path = candidate
            break
    if not file_path:
        return jsonify({'error': '文件不存在'}), 404
    try:
        reader = ExcelReader(file_path)
        reader.open()
        rows = reader.get_sheet_data(sheet_name)
        reader.close()
        return jsonify({'headers': rows[0] if rows else [], 'sample_rows': rows[1:6] if len(rows) > 1 else [], 'total_rows': len(rows) - 1 if rows else 0})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


def api_test_report_pdf():
    """生成测试报告分析PDF"""
    data = request.get_json(silent=True) or {}
    analysis_data = data.get('analysis_data', {})
    watermark = data.get('watermark', '')
    custom_title = data.get('custom_title', '').strip()
    file_name = data.get('file_name', '')
    if not analysis_data:
        return jsonify({'error': '缺少分析数据'}), 400
    try:
        html_content = _build_test_report_html(analysis_data, watermark, file_name, custom_title)
        import tempfile as tf
        with tf.NamedTemporaryFile(delete=False, suffix='.html', mode='w', encoding='utf-8') as f:
            f.write(html_content)
            html_path = f.name
        if custom_title:
            safe_title = re.sub(r'[\\/:*?"<>|]', '_', custom_title)
            pdf_filename = f"{safe_title}_{datetime.now(_CST).strftime('%Y%m%d_%H%M%S')}.pdf"
            download_name = f"{safe_title}.pdf"
        else:
            pdf_filename = f"test_report_{int(time.time())}.pdf"
            download_name = pdf_filename
        pdf_path = os.path.join(current_app.config['PDF_FOLDER'], pdf_filename)
        render_pdf(html_path, pdf_path, margin={'top': '20mm', 'bottom': '20mm', 'left': '15mm', 'right': '15mm'}, extra_wait_ms=2000)
        try:
            os.unlink(html_path)
        except Exception:
            logger.debug("[silent] api_test_report_pdf 忽略异常", exc_info=True)
        return jsonify({'status': 'success', 'filename': pdf_filename, 'download_name': download_name})
    except Exception as e:
        logger.error(f"测试报告PDF生成失败: {traceback.format_exc()}")
        return jsonify({'error': str(e)}), 500


def api_test_report_download(filename):
    from werkzeug.utils import secure_filename
    safe_name = secure_filename(filename)
    if not safe_name or safe_name != filename:
        return jsonify({'error': '无效的文件名'}), 400
    filepath = os.path.join(current_app.config['PDF_FOLDER'], safe_name)
    if os.path.exists(filepath):
        return send_file(filepath, as_attachment=True)
    return jsonify({'error': '文件不存在'}), 404


@login_required_or_guest
def api_test_report_ai_analysis():
    """AI分析测试报告"""
    ai_config = get_ai_config()
    if not ai_config.get('enabled'):
        return jsonify({'error': 'AI功能未配置'}), 503
    data = request.get_json(silent=True) or {}
    analysis = data.get('analysis', {})
    if not analysis:
        return jsonify({'error': '缺少分析数据'}), 400
    summary = analysis.get('summary', {})
    modules = analysis.get('modules', [])
    prompt = f"""你是一位资深测试质量专家，请基于以下测试报告分析数据生成专业的AI分析报告。

## 测试统计
- 总用例数: {summary.get('total', 0)}
- 通过: {summary.get('passed', 0)}
- 失败: {summary.get('failed', 0)}
- 阻塞: {summary.get('blocked', 0)}
- 跳过: {summary.get('skipped', 0)}
- 通过率: {summary.get('pass_rate', 'N/A')}

## 模块统计 (Top 10)
{chr(10).join([f"- {m.get('name', 'N/A')}: {m.get('total', 0)}个用例, 失败{m.get('failed', 0)}个" for m in (modules[:10] if isinstance(modules, list) else [])]) or 'N/A'}

请按以下格式输出分析：
### 📊 总体评估
### 🔍 失败根因分析
### ⚠️ 高风险模块
### 💡 改进建议
请使用简洁专业的中文。"""
    try:
        messages = [{'role': 'user', 'content': prompt}]
        reply = _call_ai(messages, max_tokens=1500, temperature=0.3, timeout=60, feature='test_report')
        return jsonify({'status': 'success', 'analysis': reply})
    except Exception as e:
        logger.error(f'AI测试报告分析失败: {e}')
        return jsonify({'error': f'AI分析失败: {str(e)}'}), 502


@login_required_or_guest
def api_test_report_ai_stream():
    """SSE流式版：AI分析测试报告"""
    ai_config = get_ai_config()
    if not ai_config.get('enabled'):
        return jsonify({'error': 'AI功能未配置'}), 503
    data = request.get_json(silent=True) or {}
    analysis = data.get('analysis', {})
    if not analysis:
        return jsonify({'error': '缺少分析数据'}), 400
    summary = analysis.get('summary', {})
    modules = analysis.get('modules', [])
    prompt = f"""你是一位资深测试质量专家，请基于以下测试报告分析数据生成专业的AI分析报告。

## 测试统计
- 总用例数: {summary.get('total', 0)}
- 通过: {summary.get('passed', 0)}
- 失败: {summary.get('failed', 0)}
- 阻塞: {summary.get('blocked', 0)}
- 跳过: {summary.get('skipped', 0)}
- 通过率: {summary.get('pass_rate', 'N/A')}

## 模块统计 (Top 10)
{chr(10).join([f"- {m.get('name', 'N/A')}: {m.get('total', 0)}个用例, 失败{m.get('failed', 0)}个" for m in (modules[:10] if isinstance(modules, list) else [])]) or 'N/A'}

请按以下格式输出分析：
### 📊 总体评估
### 🔍 失败根因分析
### ⚠️ 高风险模块
### 💡 改进建议
请使用简洁专业的中文。"""
    messages = [{'role': 'user', 'content': prompt}]
    return Response(
        stream_with_context(_call_ai_stream(messages, max_tokens=1500, temperature=0.3, feature='test_report')),
        content_type='text/event-stream',
        headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no', 'Connection': 'keep-alive'}
    )

# ==================== Excel CR 分析 ====================


ROUTES = [
    ('/api/test-report-analyze', 'api_test_report_analyze', api_test_report_analyze, ['POST']),
    ('/api/test-report-analyze-sheet', 'api_test_report_analyze_sheet', api_test_report_analyze_sheet, ['POST']),
    ('/api/test-report-debug', 'api_test_report_debug', api_test_report_debug, ['POST']),
    ('/api/test-report-pdf', 'api_test_report_pdf', api_test_report_pdf, ['POST']),
    ('/api/test-report-download/<filename>', 'api_test_report_download', api_test_report_download, ['GET']),
    ('/api/test-report-ai-analysis', 'api_test_report_ai_analysis', api_test_report_ai_analysis, ['POST']),
    ('/api/test-report-ai-stream', 'api_test_report_ai_stream', api_test_report_ai_stream, ['POST']),
]


def register(bp):
    """把本域路由注册到 blueprint（endpoint 保持原函数名，url_for 不受影响）。"""
    for rule, endpoint, view, methods in ROUTES:
        bp.add_url_rule(rule, endpoint, view, methods=methods)
