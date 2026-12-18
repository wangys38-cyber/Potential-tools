# -*- coding: utf-8 -*-
"""analysis_excel（V10.0 P4 由 routes/analysis.py 拆分，逻辑未改动）。"""
from routes.analysis_common import *  # noqa: F401,F403
from routes.analysis_common import (  # noqa: F401
    _CST, _ai_organize_excel, _analyze_issue_sheet, _analyze_issue_sheet_fast, _build_cr_analysis_report_html, _build_excel_report_html, _build_excel_selected_report_html, _build_excel_structured_report_html, _call_ai, _call_ai_stream, _categorize_headers, _detect_issue_columns, _get_cached_cr_result, _local_organize_excel, _log_mem, _normalize_mermaid, _prepare_excel_summary, _set_cached_cr_result,
)
from html import escape as _html_escape
import logging

logger = logging.getLogger(__name__)


def api_excel_analyze():
    """上传Excel文件，返回sheet列表"""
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
        return jsonify({'error': f'文件过大({file_size // 1024 // 1024}MB)，云端最大支持200MB。超大文件建议使用分片上传'}), 413
    orig_ext = os.path.splitext(file.filename)[1].lower()
    if orig_ext not in ('.xlsx', '.xls', '.csv'):
        orig_ext = '.xlsx'
    try:
        file_id = hashlib.md5(f"{time.time()}_{file.filename}".encode()).hexdigest()[:16]
        file_path = os.path.join(current_app.config['UPLOAD_FOLDER'], f"excel_{file_id}{orig_ext}")
        file.save(file_path)
        logger.info(f"========== 收到问题分析文件: {file.filename} ==========")
        reader = ExcelReader(file_path)
        reader.open()
        sheet_names = reader.get_sheet_names()
        reader.close()
        return jsonify({'status': 'success', 'data': {'file_id': file_id, 'file_name': file.filename, 'sheet_names': sheet_names}})
    except Exception as e:
        logger.error(f"文件上传失败: {traceback.format_exc()}")
        return jsonify({'error': str(e)}), 500


def api_excel_analyze_fields():
    """轻量级字段映射接口：同步执行（仅需读取表头）"""
    data = request.get_json(silent=True) or {}
    file_id = data.get('file_id', '')
    sheet_name = data.get('sheet_name', '')
    logger.info(f"excel-analyze-fields 请求: file_id={file_id}, sheet_name={sheet_name}")
    if not file_id or not sheet_name:
        return jsonify({'error': '缺少参数: file_id, sheet_name'}), 400
    if not validate_file_id(file_id):
        return jsonify({'error': '无效的文件ID'}), 400
    file_path = None
    for ext in ['.xlsx', '.xls', '.csv']:
        candidate = os.path.join(current_app.config['UPLOAD_FOLDER'], f"excel_{file_id}{ext}")
        if os.path.exists(candidate):
            file_path = candidate
            break
    if not file_path:
        return jsonify({'error': f'文件不存在: {file_id}'}), 404
    try:
        reader = ExcelReader(file_path)
        reader.open()
        if reader._is_html:
            headers, first_data_row, data_row_count = reader._parse_html_headers_only()
            reader.close()
            if not headers:
                return jsonify({'status': 'done', 'data': {'headers': [], 'detected_columns': {}, 'detected_fields_count': 0, 'current_sheet': sheet_name, 'summary': {'total_issues': 0}, 'sample_data': []}})
            headers = [str(c).strip() if c else '' for c in headers]
            col_map = _detect_issue_columns(headers)
            raw_detected = {'issue_id': col_map.get('id', -1), 'title': col_map.get('title', -1), 'module': col_map.get('module', -1), 'severity': col_map.get('severity', -1), 'status': col_map.get('status', -1), 'developer': col_map.get('developer', -1), 'create_date': col_map.get('created_date', -1), 'resolve_date': col_map.get('resolved_date', -1), 'fixed_date': col_map.get('closed_date', -1), 'fixed_version': col_map.get('fix_version', -1), 'labels': col_map.get('labels', -1)}
            detected_columns = {k: v for k, v in raw_detected.items() if v >= 0}
            sample_data = [first_data_row] if first_data_row else []
            total_issues = data_row_count
            logger.info(f"字段映射完成(轻量级): detected_columns={detected_columns}, total_issues≈{total_issues}")
            result = {'headers': headers, 'detected_columns': detected_columns, 'detected_fields_count': len(detected_columns), 'current_sheet': sheet_name, 'summary': {'total_issues': total_issues}, 'sample_data': sample_data}
            gc.collect()
            return jsonify({'status': 'done', 'data': result})
        else:
            # v6.0 优化：只读表头 + 流式统计行数，不加载全部数据
            try:
                from excel_analyzers import _read_excel_headers_only
                headers = _read_excel_headers_only(file_path, sheet_name)
            except Exception:
                headers = None

            if not headers:
                # 回退到原方法
                rows = reader.get_sheet_data(sheet_name)
                reader.close()
                if not rows or len(rows) < 1:
                    return jsonify({'status': 'done', 'data': {'headers': [], 'detected_columns': {}, 'detected_fields_count': 0, 'current_sheet': sheet_name, 'summary': {'total_issues': 0}, 'sample_data': []}})
                headers = [str(c).strip() if c else '' for c in rows[0]]
                col_map = _detect_issue_columns(headers)
                raw_detected = {'issue_id': col_map.get('id', -1), 'title': col_map.get('title', -1), 'module': col_map.get('module', -1), 'severity': col_map.get('severity', -1), 'status': col_map.get('status', -1), 'developer': col_map.get('developer', -1), 'create_date': col_map.get('created_date', -1), 'resolve_date': col_map.get('resolved_date', -1), 'fixed_date': col_map.get('closed_date', -1), 'fixed_version': col_map.get('fix_version', -1), 'labels': col_map.get('labels', -1)}
                detected_columns = {k: v for k, v in raw_detected.items() if v >= 0}
                data_rows = rows[1:]
                total_issues = sum(1 for row in data_rows if any(str(c).strip() for c in row))
                sample_data = data_rows[:3] if data_rows else []
                logger.info(f"字段映射完成(回退): detected_columns={detected_columns}, total_issues={total_issues}")
                result = {'headers': headers, 'detected_columns': detected_columns, 'detected_fields_count': len(detected_columns), 'current_sheet': sheet_name, 'summary': {'total_issues': total_issues}, 'sample_data': sample_data}
                del rows, data_rows
                gc.collect()
                return jsonify({'status': 'done', 'data': result})

            reader.close()
            headers = [str(c).strip() if c else '' for c in headers]
            col_map = _detect_issue_columns(headers)
            raw_detected = {'issue_id': col_map.get('id', -1), 'title': col_map.get('title', -1), 'module': col_map.get('module', -1), 'severity': col_map.get('severity', -1), 'status': col_map.get('status', -1), 'developer': col_map.get('developer', -1), 'create_date': col_map.get('created_date', -1), 'resolve_date': col_map.get('resolved_date', -1), 'fixed_date': col_map.get('closed_date', -1), 'fixed_version': col_map.get('fix_version', -1), 'labels': col_map.get('labels', -1)}
            detected_columns = {k: v for k, v in raw_detected.items() if v >= 0}

            # 流式统计行数 + 取前3行示例
            total_issues = 0
            sample_data = []
            try:
                from openpyxl import load_workbook
                wb = load_workbook(file_path, read_only=True, data_only=True)
                if sheet_name not in wb.sheetnames:
                    sheet_name = wb.sheetnames[0]
                ws = wb[sheet_name]
                for i, row in enumerate(ws.iter_rows(values_only=True)):
                    if i == 0:
                        continue  # 跳过表头
                    row_vals = [str(c).strip() if c is not None else '' for c in row]
                    if any(row_vals):
                        total_issues += 1
                        if len(sample_data) < 3:
                            sample_data.append(row_vals)
                wb.close()
            except Exception as e:
                logger.warning(f"流式统计行数失败，使用估算值: {e}")
                total_issues = 0

            logger.info(f"字段映射完成(优化): detected_columns={detected_columns}, total_issues={total_issues}")
            result = {'headers': headers, 'detected_columns': detected_columns, 'detected_fields_count': len(detected_columns), 'current_sheet': sheet_name, 'summary': {'total_issues': total_issues}, 'sample_data': sample_data}
            gc.collect()
            return jsonify({'status': 'done', 'data': result})
    except Exception as e:
        logger.error(f"字段映射失败: {traceback.format_exc()}")
        return jsonify({'status': 'error', 'error': str(e)}), 500

# v8.0 性能优化：流式预览端点 — 返回表头 + 前N行 + 总行数，不全量加载


def api_excel_analyze_preview():
    """流式预览：前端先渲染前 100 行与总行数，后台继续全量分析。
    参数: file_id, sheet_name, rows(默认100, 1-500)
    """
    data = request.get_json(silent=True) or {}
    file_id = data.get('file_id', '')
    sheet_name = data.get('sheet_name', '')
    try:
        nrows = int(data.get('rows', 100))
    except (TypeError, ValueError):
        nrows = 100
    nrows = max(1, min(nrows, 500))
    if not file_id or not sheet_name:
        return jsonify({'error': '缺少参数: file_id, sheet_name'}), 400
    if not validate_file_id(file_id):
        return jsonify({'error': '无效的文件ID'}), 400

    file_path = None
    for ext in ['.xlsx', '.xls', '.csv']:
        candidate = os.path.join(current_app.config['UPLOAD_FOLDER'], f"excel_{file_id}{ext}")
        if os.path.exists(candidate):
            file_path = candidate
            break
    if not file_path:
        return jsonify({'error': f'文件不存在: {file_id}'}), 404

    try:
        from excel_analyzers import _stream_excel_preview
        preview = _stream_excel_preview(file_path, sheet_name, max_rows=nrows)
        logger.info(
            f"excel-analyze-preview: file_id={file_id}, sheet={sheet_name}, "
            f"total_rows={preview['total_rows']}, mode={preview['read_mode']}, "
            f"elapsed={preview['elapsed_sec']}s"
        )
        return jsonify({'status': 'success', 'data': preview})
    except Exception as e:
        logger.error(f"流式预览失败: {traceback.format_exc()}")
        return jsonify({'status': 'error', 'error': str(e)}), 500


def api_task_status():
    """查询后台任务状态"""
    data = request.get_json(silent=True) or {}
    task_id = data.get('task_id', '')
    if not task_id:
        return jsonify({'error': '无效的 task_id'}), 400
    task = background_tasks.get(task_id)
    if task is None:
        task = load_task_meta(task_id)
        if task is None:
            return jsonify({'status': 'error', 'error': '任务不存在或已过期，请重新上传文件'}), 400
    if task['status'] == 'processing':
        created_at = task.get('created_at', 0)
        if created_at and (time.time() - created_at) > 900:
            task['status'] = 'error'
            task['error'] = '分析超时（超过15分钟），可能是文件过大或格式异常，请尝试减少数据量或转换为 .xlsx 格式'
            save_task_meta(task_id, task)
    resp = {'status': task['status']}
    if task['status'] == 'processing':
        resp['progress'] = task.get('progress', 0)
        resp['progress_msg'] = task.get('progress_msg', '正在分析...')
    elif task['status'] == 'done':
        resp['data'] = task['result']
    elif task['status'] == 'error':
        resp['error'] = task['error']
    return jsonify(resp)

# 阶段五性能优化：分页获取 Bug 列表（支持虚拟滚动，避免一次性返回大量数据）


def api_excel_analyze_bugs():
    """分页获取分析结果中的 Bug 列表，支持虚拟滚动。
    参数: task_id, page (从0开始), page_size (默认100)
    """
    data = request.get_json(silent=True) or {}
    task_id = data.get('task_id', '')
    page = max(0, int(data.get('page', 0)))
    page_size = min(500, max(10, int(data.get('page_size', 100))))

    if not task_id:
        return jsonify({'error': '无效的 task_id'}), 400

    task = background_tasks.get(task_id)
    if task is None:
        task = load_task_meta(task_id)
    if task is None or task.get('status') != 'done':
        return jsonify({'error': '任务未完成或不存在'}), 400

    result = task.get('result') or {}
    # 兼容不同的结果结构
    bugs = result.get('bugs') or result.get('issues') or result.get('bug_list') or []
    total = len(bugs)
    start = page * page_size
    end = start + page_size
    page_bugs = bugs[start:end]

    return jsonify({
        'status': 'success',
        'data': {
            'bugs': page_bugs,
            'total': total,
            'page': page,
            'page_size': page_size,
            'has_more': end < total,
        }
    })


def api_task_cancel():
    """取消正在进行的分析任务

    v6.0 新增：支持取消异步分析任务
    """
    data = request.get_json(silent=True) or {}
    task_id = data.get('task_id', '')
    if not task_id:
        return jsonify({'error': '无效的 task_id'}), 400

    task_info = background_tasks.get(task_id)
    if not task_info:
        task_info = load_task_meta(task_id)
        if not task_info:
            return jsonify({'status': 'error', 'error': '任务不存在或已过期'}), 404

    current_status = task_info.get('status', 'unknown')
    if current_status in ('done', 'error', 'cancelled'):
        return jsonify({
            'status': 'success',
            'message': f'任务已处于 {current_status} 状态，无需取消',
            'task_status': current_status
        })

    # 标记取消
    task_info['cancelled'] = True
    task_info['status'] = 'cancelled'
    task_info['error'] = '用户取消了分析任务'
    task_info['completed_at'] = time.time()
    background_tasks[task_id] = task_info
    save_task_meta(task_id, task_info)

    logger.info(f"任务 {task_id} 被用户取消")
    return jsonify({
        'status': 'success',
        'message': '取消请求已发送',
        'task_status': 'cancelled'
    })


def api_excel_analyze_sheet():
    """完整分析接口：启动后台分析，立即返回 task_id"""
    data = request.get_json(silent=True) or {}
    file_id = data.get('file_id', '')
    sheet_name = data.get('sheet_name', '')
    logger.info(f"excel-analyze-sheet 请求: file_id={file_id}, sheet_name={sheet_name}")
    if not file_id or not sheet_name:
        return jsonify({'error': f'缺少参数: file_id={repr(file_id)}, sheet_name={repr(sheet_name)}'}), 400
    if not validate_file_id(file_id):
        return jsonify({'error': '无效的文件ID'}), 400
    file_path = None
    for ext in ['.xlsx', '.xls', '.csv']:
        candidate = os.path.join(current_app.config['UPLOAD_FOLDER'], f"excel_{file_id}{ext}")
        if os.path.exists(candidate):
            file_path = candidate
            break
    if not file_path:
        return jsonify({'error': f'文件不存在: {file_id}'}), 404

    # 阶段五：检查缓存 — 同一文件+sheet 已分析过则直接返回缓存结果
    cached_result = _get_cached_cr_result(file_id, sheet_name)
    if cached_result is not None:
        cached_task_id = hashlib.md5(f"cached_{file_id}_{sheet_name}".encode()).hexdigest()[:16]
        background_tasks[cached_task_id] = {
            'status': 'done',
            'result': cached_result,
            'error': None,
            'created_at': time.time(),
            'completed_at': time.time(),
            'progress': 100,
            'progress_msg': '分析完成（缓存）',
            'from_cache': True,
        }
        logger.info(f"CR 分析命中缓存: file_id={file_id}, sheet={sheet_name}")
        return jsonify({'status': 'success', 'data': {'task_id': cached_task_id, 'from_cache': True}})

    task_id = hashlib.md5(f"sheet_{file_id}_{sheet_name}_{time.time()}".encode()).hexdigest()[:16]
    task_data = {'status': 'processing', 'result': None, 'error': None, 'created_at': time.time()}
    background_tasks[task_id] = task_data
    save_task_meta(task_id, task_data)

    def _do_full_analysis():
        try:
            # 检查是否已取消
            task_meta = background_tasks.get(task_id)
            if task_meta and task_meta.get('cancelled'):
                background_tasks[task_id]['status'] = 'cancelled'
                background_tasks[task_id]['error'] = '任务已取消'
                save_task_meta(task_id, background_tasks[task_id])
                return

            gc.collect()
            _log_mem("开始分析前")
            t0 = time.time()
            file_size = os.path.getsize(file_path) if os.path.exists(file_path) else 0
            use_fast = file_size > 10 * 1024 * 1024
            logger.info(f"分析模式: {'fast(pandas)' if use_fast else 'standard(openpyxl)'}, 文件大小: {file_size/1024/1024:.1f}MB")
            if use_fast:
                def progress_cb(percent, message):
                    # 检查取消
                    task_meta = background_tasks.get(task_id)
                    if task_meta and task_meta.get('cancelled'):
                        return
                    background_tasks[task_id]['progress'] = percent
                    background_tasks[task_id]['progress_msg'] = message
                    save_task_meta(task_id, background_tasks[task_id])
                result = _analyze_issue_sheet_fast(file_path, sheet_name, progress_cb=progress_cb)
            else:
                result = _analyze_issue_sheet(file_path, sheet_name)

            # 再次检查取消
            task_meta = background_tasks.get(task_id)
            if task_meta and task_meta.get('cancelled'):
                background_tasks[task_id]['status'] = 'cancelled'
                background_tasks[task_id]['error'] = '任务已取消'
                save_task_meta(task_id, background_tasks[task_id])
                return

            elapsed = time.time() - t0
            _log_mem(f"分析完成，耗时 {elapsed:.1f}s")
            gc.collect()
            background_tasks[task_id]['result'] = result
            background_tasks[task_id]['status'] = 'done'
            background_tasks[task_id]['progress'] = 100
            background_tasks[task_id]['progress_msg'] = '分析完成'
            background_tasks[task_id]['completed_at'] = time.time()
            save_task_meta(task_id, background_tasks[task_id])
            # 阶段五：缓存分析结果，避免重复分析同一文件
            _set_cached_cr_result(file_id, sheet_name, result)
        except Exception as e:
            error_detail = str(e) if str(e) else f'{type(e).__name__} (无详细错误信息)'
            logger.error(f"分析失败: {traceback.format_exc()}")
            background_tasks[task_id]['error'] = error_detail
            background_tasks[task_id]['status'] = 'error'
            background_tasks[task_id]['completed_at'] = time.time()
            save_task_meta(task_id, background_tasks[task_id])

    thread = threading.Thread(target=_do_full_analysis, daemon=True)
    thread.start()
    return jsonify({'status': 'success', 'data': {'task_id': task_id}})

# ==================== MD2PDF / 旧Excel工具 ====================


def api_preview():
    data = request.json or {}
    markdown_content = data.get('content', '')
    watermark = data.get('watermark', '')
    if not markdown_content:
        return jsonify({'html': ''})
    try:
        import markdown
        import re as _re
        # Mermaid 关键字列表（用于检测普通代码块中的 Mermaid 代码）
        MERMAID_KEYWORDS = r'(?:stateDiagram|graph|flowchart|sequenceDiagram|classDiagram|erDiagram|gantt|journey|pie|requirementDiagram|mindmap|timeline|zenuml|C4Context|C4Container|C4Component|C4Dynamic|gitGraph|architecture)'
        
        def is_mermaid_code(code):
            """检测代码内容是否为 Mermaid 图表"""
            code_stripped = code.strip()
            return bool(_re.match(r'^\s*' + MERMAID_KEYWORDS, code_stripped, _re.IGNORECASE))
        
        # 1. 转换标准的 ```mermaid 代码块
        def mermaid_replacer(match):
            code = _normalize_mermaid(match.group(1).strip())
            return f'<div class="mermaid">{code}</div>'
        markdown_content, count_standard = _re.subn(
            r'```mermaid\s*\n(.*?)```',
            mermaid_replacer,
            markdown_content,
            flags=_re.DOTALL | _re.IGNORECASE
        )
        
        # 2. 转换普通代码块 ``` 中的 Mermaid 代码
        def plain_mermaid_replacer(match):
            code = match.group(1).strip()
            if is_mermaid_code(code):
                return f'<div class="mermaid">{_normalize_mermaid(code)}</div>'
            return match.group(0)
        markdown_content, count_plain = _re.subn(
            r'```\s*\n(.*?)```',
            plain_mermaid_replacer,
            markdown_content,
            flags=_re.DOTALL
        )
        
        has_mermaid = (count_standard + count_plain) > 0
        
        html_content = markdown.markdown(markdown_content, extensions=['extra', 'codehilite', 'tables', 'fenced_code'])
        
        # 再次扫描HTML内容，把以Mermaid关键字开头的<pre><code>转换为<div class="mermaid">
        MERMAID_KEYWORDS_HTML = r'(?:stateDiagram|graph|flowchart|sequenceDiagram|classDiagram|erDiagram|gantt|journey|pie|requirementDiagram|mindmap|timeline|zenuml|C4Context|C4Container|C4Component|C4Dynamic|gitGraph|architecture)'
        def html_code_block_replacer_preview(match):
            code = match.group(1).strip()
            if _re.match(r'^\s*' + MERMAID_KEYWORDS_HTML, code, _re.IGNORECASE):
                return f'<div class="mermaid">{_normalize_mermaid(code)}</div>'
            return match.group(0)
        html_content, count_html = _re.subn(
            r'<pre><code[^>]*>(.*?)</code></pre>',
            html_code_block_replacer_preview,
            html_content,
            flags=_re.DOTALL
        )
        if count_html > 0:
            has_mermaid = True
        
        if watermark:
            html_content += f'''<div style="position:fixed;top:0;left:0;width:100%;height:100%;pointer-events:none;z-index:9999;opacity:0.035;font-size:70px;font-weight:600;color:#0071e3;text-align:center;display:flex;align-items:center;justify-content:center;transform:rotate(-15deg);">{watermark}</div>'''
        return jsonify({'html': html_content, 'has_mermaid': has_mermaid})
    except Exception as e:
        logger.error(f"预览失败: {traceback.format_exc()}")
        return jsonify({'html': '', 'error': str(e)}), 500


def api_convert():
    data = request.json or {}
    markdown_content = data.get('content', '')
    watermark = data.get('watermark', '')
    filename = data.get('filename', '')
    if not markdown_content:
        return jsonify({'error': '内容不能为空'}), 400
    try:
        import markdown
        import tempfile as tf
        import re as _re
        # Mermaid 关键字列表
        MERMAID_KEYWORDS = r'(?:stateDiagram|graph|flowchart|sequenceDiagram|classDiagram|erDiagram|gantt|journey|pie|requirementDiagram|mindmap|timeline|zenuml|C4Context|C4Container|C4Component|C4Dynamic|gitGraph|architecture)'
        
        def is_mermaid_code(code):
            return bool(_re.match(r'^\s*' + MERMAID_KEYWORDS, code.strip(), _re.IGNORECASE))
        
        # 1. 转换标准的 ```mermaid 代码块
        def mermaid_replacer(match):
            code = _normalize_mermaid(match.group(1).strip())
            return f'<div class="mermaid">{code}</div>'
        markdown_content, count_standard = _re.subn(
            r'```mermaid\s*\n(.*?)```',
            mermaid_replacer,
            markdown_content,
            flags=_re.DOTALL | _re.IGNORECASE
        )
        
        # 2. 转换普通代码块中的 Mermaid 代码
        def plain_mermaid_replacer(match):
            code = match.group(1).strip()
            if is_mermaid_code(code):
                return f'<div class="mermaid">{_normalize_mermaid(code)}</div>'
            return match.group(0)
        markdown_content, count_plain = _re.subn(
            r'```\s*\n(.*?)```',
            plain_mermaid_replacer,
            markdown_content,
            flags=_re.DOTALL
        )
        
        has_mermaid = (count_standard + count_plain) > 0
        
        html_content = markdown.markdown(markdown_content, extensions=['extra', 'codehilite', 'tables', 'fenced_code'])
        
        # 再次扫描HTML内容，把以Mermaid关键字开头的<pre><code>转换为<div class="mermaid">
        MERMAID_KEYWORDS_HTML = r'(?:stateDiagram|graph|flowchart|sequenceDiagram|classDiagram|erDiagram|gantt|journey|pie|requirementDiagram|mindmap|timeline|zenuml|C4Context|C4Container|C4Component|C4Dynamic|gitGraph|architecture)'
        def html_code_block_replacer(match):
            code = match.group(1).strip()
            if _re.match(r'^\s*' + MERMAID_KEYWORDS_HTML, code, _re.IGNORECASE):
                return f'<div class="mermaid">{_normalize_mermaid(code)}</div>'
            return match.group(0)
        html_content, count_html = _re.subn(
            r'<pre><code[^>]*>(.*?)</code></pre>',
            html_code_block_replacer,
            html_content,
            flags=_re.DOTALL
        )
        if count_html > 0:
            has_mermaid = True
        
        watermark_html = ''
        if watermark:
            watermark_html = f'''<div style="position:fixed;top:0;left:0;width:100%;height:100%;pointer-events:none;z-index:9999;opacity:0.035;font-size:70px;font-weight:600;color:#0071e3;text-align:center;display:flex;align-items:center;justify-content:center;transform:rotate(-15deg);">{watermark}</div>'''
        # Mermaid 脚本（内联本地mermaid.js，避免CDN加载问题）
        mermaid_script = ''
        wait_selector = None
        extra_wait = 0
        if has_mermaid:
            # 读取本地mermaid.js文件内容并内联
            mermaid_js_path = os.path.join(current_app.static_folder, 'vendor', 'mermaid.min.js')
            mermaid_js_content = ''
            try:
                with open(mermaid_js_path, 'r', encoding='utf-8') as f:
                    mermaid_js_content = f.read()
            except Exception as e:
                logger.warning(f"读取本地mermaid.js失败，使用CDN: {e}")
                mermaid_js_content = ''
            
            # 公共的Mermaid渲染JavaScript代码
            mermaid_js_code = '''
            <script>
                (function() {
                    var maxWait = 15000;
                    var startTime = Date.now();
                    function markDone() { document.body.setAttribute('data-mermaid-done', 'true'); }
                    function convertMermaidText() {
                        var keywords = ['stateDiagram', 'graph', 'flowchart', 'sequenceDiagram', 'classDiagram', 'erDiagram', 'gantt', 'journey', 'pie', 'requirementDiagram', 'mindmap', 'timeline', 'zenuml', 'C4Context', 'C4Container', 'C4Component', 'C4Dynamic', 'gitGraph', 'architecture'];
                        var paragraphs = document.querySelectorAll('p');
                        paragraphs.forEach(function(p) {
                            var text = p.textContent.trim();
                            for (var i = 0; i < keywords.length; i++) {
                                if (text.indexOf(keywords[i]) === 0) {
                                    var div = document.createElement('div');
                                    div.className = 'mermaid';
                                    div.textContent = text;
                                    p.parentNode.replaceChild(div, p);
                                    break;
                                }
                            }
                        });
                        var codeBlocks = document.querySelectorAll('pre code');
                        codeBlocks.forEach(function(code) {
                            var text = code.textContent.trim();
                            for (var i = 0; i < keywords.length; i++) {
                                if (text.indexOf(keywords[i]) === 0) {
                                    var div = document.createElement('div');
                                    div.className = 'mermaid';
                                    div.textContent = text;
                                    var pre = code.parentNode;
                                    pre.parentNode.replaceChild(div, pre);
                                    break;
                                }
                            }
                        });
                    }
                    function renderMermaid() {
                        if (!window.mermaid) {
                            if (Date.now() - startTime > maxWait) { markDone(); return; }
                            setTimeout(renderMermaid, 200); return;
                        }
                        try {
                            convertMermaidText();
                            mermaid.initialize({ startOnLoad: false, theme: 'default', securityLevel: 'loose',
                                flowchart: { useMaxWidth: true, htmlLabels: true },
                                sequence: { useMaxWidth: true }, gantt: { useMaxWidth: true } });
                            if (document.querySelectorAll('.mermaid').length === 0) { markDone(); return; }
                            mermaid.run({ querySelector: '.mermaid' }).then(function() {
                                setTimeout(markDone, 1000);
                            }).catch(function(e) { console.error('Mermaid error:', e); markDone(); });
                        } catch(e) { console.error('Mermaid init error:', e); markDone(); }
                    }
                    if (document.readyState === 'complete') { renderMermaid(); }
                    else { window.addEventListener('load', renderMermaid); }
                })();
            </script>
            <style>
                .mermaid { text-align: center; margin: 20px 0; page-break-inside: avoid; }
                .mermaid svg { max-width: 100% !important; height: auto !important; }
            </style>
            '''
            
            if mermaid_js_content:
                mermaid_script = '<script>' + mermaid_js_content + '</script>' + mermaid_js_code
            else:
                mermaid_script = '<script src="https://cdn.jsdelivr.net/npm/mermaid@10/dist/mermaid.min.js"></script>' + mermaid_js_code
            wait_selector = 'body[data-mermaid-done="true"]'
            extra_wait = 5000
        with tf.NamedTemporaryFile(delete=False, suffix='.html', mode='w', encoding='utf-8') as f:
            f.write(f'''<!DOCTYPE html><html><head><meta charset="utf-8"><style>{MD2PDF_PREVIEW_CSS}</style>{mermaid_script}</head><body>{html_content}{watermark_html}</body></html>''')
            html_path = f.name
        if filename:
            safe_filename = re.sub(r'[^\w\s-]', '', filename).strip() or 'document'
            pdf_filename = f"{safe_filename}_{int(time.time())}.pdf"
        else:
            pdf_filename = f"md2pdf_{int(time.time())}.pdf"
        pdf_path = os.path.join(current_app.config['PDF_FOLDER'], pdf_filename)
        task_id = hashlib.md5(f"convert_{time.time()}".encode()).hexdigest()[:16]
        task_data = {'status': 'processing', 'result': None, 'error': None, 'created_at': time.time()}
        background_tasks[task_id] = task_data
        save_task_meta(task_id, task_data)

        def _do_convert_pdf():
            try:
                render_pdf(html_path, pdf_path, wait_selector=wait_selector, extra_wait_ms=extra_wait)
                background_tasks[task_id]['result'] = {'filename': pdf_filename}
                background_tasks[task_id]['status'] = 'done'
                save_task_meta(task_id, background_tasks[task_id])
            except Exception as e:
                error_detail = str(e) if str(e) else f'{type(e).__name__}'
                logger.error(f"PDF转换失败: {traceback.format_exc()}")
                background_tasks[task_id]['error'] = error_detail
                background_tasks[task_id]['status'] = 'error'
                save_task_meta(task_id, background_tasks[task_id])

        thread = threading.Thread(target=_do_convert_pdf, daemon=True)
        thread.start()
        return jsonify({'status': 'success', 'data': {'task_id': task_id}})
    except Exception as e:
        logger.error(f"PDF生成失败: {traceback.format_exc()}")
        return jsonify({'error': str(e)}), 500


def _decode_html_bytes(raw):
    """HTML 字节 → 文本：优先按文件里声明的 charset，其次 utf-8 / gb18030。"""
    head = raw[:4096].decode('ascii', errors='ignore')
    m = re.search(r'charset\s*=\s*["\']?\s*([\w-]+)', head, re.IGNORECASE)
    cands = [m.group(1)] if m else []
    cands += ['utf-8-sig', 'utf-8', 'gb18030', 'big5']
    for enc in cands:
        try:
            return raw.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode('utf-8', errors='replace')


def _prepare_html_for_pdf(raw, watermark=''):
    """把上传的 HTML 整理成可打印文档：统一 utf-8 声明、补水印、补 <html>/<head> 外壳。"""
    text = _decode_html_bytes(raw)
    # 声明成 utf-8 的文件里，旧的 gb2312/gbk 声明会让 Chromium 按错编码渲染 → 统一改写为 utf-8
    text = re.sub(r'<meta[^>]+charset\s*=\s*["\']?[\w-]+[^>]*>', '<meta charset="utf-8">',
                  text, flags=re.IGNORECASE)
    low = text.lower()
    if '<html' not in low:
        text = '<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>' + text + '</body></html>'
    elif 'charset' not in text[:4096].lower():
        if re.search(r'<head[^>]*>', text, flags=re.IGNORECASE):
            text = re.sub(r'(<head[^>]*>)', r'\1<meta charset="utf-8">', text, count=1, flags=re.IGNORECASE)
        else:
            text = re.sub(r'(<html[^>]*>)', r'\1<head><meta charset="utf-8"></head>', text,
                          count=1, flags=re.IGNORECASE)
    if watermark:
        wm = ('<div style="position:fixed;top:0;left:0;width:100%;height:100%;pointer-events:none;z-index:9999;'
              'opacity:0.035;font-size:70px;font-weight:600;color:#0071e3;text-align:center;display:flex;'
              'align-items:center;justify-content:center;transform:rotate(-15deg);">'
              + _html_escape(str(watermark)) + '</div>')
        if re.search(r'</body\s*>', text, flags=re.IGNORECASE):
            text = re.sub(r'</body\s*>', lambda m: wm + m.group(0), text, count=1, flags=re.IGNORECASE)
        else:
            text += wm
    return text


def api_upload():
    if 'file' not in request.files:
        return jsonify({'error': '请选择文件'}), 400
    file = request.files['file']
    if file.filename == '':
        return jsonify({'error': '请选择文件'}), 400
    watermark = request.form.get('watermark', '')
    orig_name = os.path.splitext(file.filename)[0]
    fname_lower = file.filename.lower()
    is_html = fname_lower.endswith('.html') or fname_lower.endswith('.htm')
    if not (fname_lower.endswith('.docx') or is_html):
        return jsonify({'error': '只支持Word文件(.docx)或HTML文件(.html/.htm)'}), 400
    if is_html:
        try:
            raw = file.read()
            if not raw or not raw.strip():
                return jsonify({'error': 'HTML 文件内容为空'}), 400
            if len(raw) > 20 * 1024 * 1024:
                return jsonify({'error': 'HTML 文件过大（最大 20MB）'}), 400
            html_text = _prepare_html_for_pdf(raw, watermark)
            import tempfile as tf
            with tf.NamedTemporaryFile(delete=False, suffix='.html', mode='w', encoding='utf-8') as f:
                f.write(html_text)
                html_path = f.name
            safe_name = re.sub(r'[^\w\u4e00-\u9fff\s-]', '', orig_name).strip() or 'html'
            pdf_filename = f"{safe_name}_{int(time.time())}.pdf"
            pdf_path = os.path.join(current_app.config['PDF_FOLDER'], pdf_filename)
            try:
                render_pdf(html_path, pdf_path, extra_wait_ms=600)
            finally:
                try:
                    os.remove(html_path)
                except OSError:
                    logger.warning("[silent] html转pdf 清理临时文件忽略异常", exc_info=True)
            return jsonify({'filename': pdf_filename, 'original_name': orig_name})
        except Exception as e:
            logger.error(f"HTML转PDF失败: {traceback.format_exc()}")
            return jsonify({'error': f'HTML转PDF失败: {str(e)}'}), 500
    try:
        file_id = hashlib.md5(f"{time.time()}_{file.filename}".encode()).hexdigest()[:16]
        file_path = os.path.join(current_app.config['UPLOAD_FOLDER'], f"word_{file_id}.docx")
        file.save(file_path)
        from docx2pdf import convert
        pdf_filename = f"{orig_name}.pdf"
        pdf_path = os.path.join(current_app.config['PDF_FOLDER'], pdf_filename)
        convert(file_path, pdf_path)
        return jsonify({'filename': pdf_filename, 'original_name': orig_name})
    except ImportError:
        try:
            from docx import Document
            doc = Document(file_path)
            html_content = ''
            for para in doc.paragraphs:
                html_content += f'<p>{para.text}</p>'
            for table in doc.tables:
                html_content += '<table border="1">'
                for row in table.rows:
                    html_content += '<tr>'
                    for cell in row.cells:
                        html_content += f'<td>{cell.text}</td>'
                    html_content += '</tr>'
                html_content += '</table>'
            watermark_html = ''
            if watermark:
                watermark_html = f'''<div style="position:fixed;top:0;left:0;width:100%;height:100%;pointer-events:none;z-index:9999;opacity:0.035;font-size:70px;font-weight:600;color:#0071e3;text-align:center;display:flex;align-items:center;justify-content:center;transform:rotate(-15deg);">{watermark}</div>'''
            import tempfile as tf
            with tf.NamedTemporaryFile(delete=False, suffix='.html', mode='w', encoding='utf-8') as f:
                f.write(f'''<!DOCTYPE html><html><head><meta charset="utf-8"><style>body {{ font-family: -apple-system, "Segoe UI", Roboto, "PingFang SC", "Microsoft YaHei", sans-serif; padding: 40px; line-height: 1.8; }} table {{ border-collapse: collapse; width: 100%; margin: 1em 0; }} td {{ border: 1px solid #ddd; padding: 8px 12px; }}</style></head><body>{html_content}{watermark_html}</body></html>''')
                html_path = f.name
            pdf_filename = f"{orig_name}.pdf"
            pdf_path = os.path.join(current_app.config['PDF_FOLDER'], pdf_filename)
            render_pdf(html_path, pdf_path)
            return jsonify({'filename': pdf_filename, 'original_name': orig_name})
        except Exception as e2:
            logger.error(f"Word转PDF失败: {traceback.format_exc()}")
            return jsonify({'error': f'Word转PDF失败: {str(e2)}'}), 500
    except Exception as e:
        logger.error(f"Word上传失败: {traceback.format_exc()}")
        return jsonify({'error': str(e)}), 500


def api_excel_parse():
    if 'file' not in request.files:
        return jsonify({'error': '请选择文件'}), 400
    file = request.files['file']
    if file.filename == '':
        return jsonify({'error': '请选择文件'}), 400
    filename_lower = file.filename.lower()
    if not (filename_lower.endswith('.xlsx') or filename_lower.endswith('.xls') or filename_lower.endswith('.csv')):
        return jsonify({'error': '只支持Excel/CSV文件(.xlsx, .xls, .csv)'}), 400
    try:
        file_id = hashlib.md5(f"{time.time()}_{file.filename}".encode()).hexdigest()[:16]
        orig_ext = os.path.splitext(file.filename)[1].lower()
        file_path = os.path.join(current_app.config['UPLOAD_FOLDER'], f"excel_parse_{file_id}{orig_ext}")
        file.save(file_path)
        reader = ExcelReader(file_path)
        reader.open()
        sheet_names = reader.get_sheet_names()
        sheets_data = []
        for sheet_name in sheet_names:
            try:
                rows = reader.get_sheet_data(sheet_name)
                if not rows:
                    sheets_data.append({'name': sheet_name, 'row_count': 0, 'column_count': 0, 'headers': [], 'data_preview': [], 'rows': [], 'summary': '空工作表', 'categories': {}})
                    continue
                headers = [str(c).strip() if c else '' for c in rows[0]]
                data_rows = rows[1:] if len(rows) > 1 else []
                col_count = len(headers)
                row_count = len(data_rows)
                data_preview = []
                for row in data_rows[:5]:
                    cells = [str(c).strip() if c else '' for c in row]
                    while len(cells) < col_count:
                        cells.append('')
                    data_preview.append(cells[:col_count])
                all_rows = []
                for row in data_rows:
                    cells = [str(c).strip() if c else '' for c in row]
                    while len(cells) < col_count:
                        cells.append('')
                    all_rows.append(cells[:col_count])
                categories = _categorize_headers(headers)
                summary_parts = []
                if row_count > 0:
                    summary_parts.append(f'{row_count}行数据')
                non_empty_headers = [h for h in headers if h]
                if non_empty_headers:
                    summary_parts.append(f'{len(non_empty_headers)}列字段')
                date_cols = [h for h in headers if any(kw in h.lower() for kw in ['date', '日期', '时间', 'created', 'updated', 'resolved'])]
                if date_cols:
                    summary_parts.append('含时间字段')
                numeric_count = 0
                for col_idx in range(min(col_count, 20)):
                    for row in data_rows[:10]:
                        cells = [str(c).strip() if c else '' for c in row]
                        if col_idx < len(cells) and cells[col_idx]:
                            try:
                                float(cells[col_idx].replace(',', ''))
                                numeric_count += 1
                                break
                            except (ValueError, IndexError):
                                pass
                if numeric_count > col_count * 0.3:
                    summary_parts.append('数值型数据')
                status_cols = [h for h in headers if any(kw in h.lower() for kw in ['status', '状态', 'type', '类型', 'category', '分类'])]
                if status_cols:
                    summary_parts.append('含状态字段')
                summary = ' · '.join(summary_parts) if summary_parts else f'{row_count}行 x {col_count}列'
                max_cols = min(col_count, 100)
                sheets_data.append({'name': sheet_name, 'row_count': row_count, 'column_count': max_cols, 'headers': headers[:max_cols], 'data_preview': [row[:max_cols] for row in data_preview], 'rows': [row[:max_cols] for row in all_rows], 'summary': summary, 'categories': categories})
            except Exception as e:
                logger.warning(f"解析sheet {sheet_name} 失败: {e}")
                sheets_data.append({'name': sheet_name, 'row_count': 0, 'column_count': 0, 'headers': [], 'data_preview': [], 'summary': f'解析失败: {str(e)}', 'categories': {}})
        reader.close()
        return jsonify({'status': 'success', 'data': {'file_name': file.filename, 'total_sheets': len(sheet_names), 'sheets': sheets_data}})
    except Exception as e:
        logger.error(f"Excel解析失败: {traceback.format_exc()}")
        return jsonify({'error': str(e)}), 500


def api_excel_organize():
    data = request.get_json(silent=True)
    if data is None:
        return jsonify({'error': '请求数据格式错误'}), 400
    structured_data = data.get('structured_data', {})
    user_request = data.get('user_request', '')
    selected_sheets = data.get('selected_sheets', [])
    if not structured_data or not user_request:
        return jsonify({'error': '缺少必要参数'}), 400
    try:
        ai_config = get_ai_config()
        sheets = structured_data.get('sheets', [])
        if selected_sheets:
            sheets = [s for s in sheets if s.get('name') in selected_sheets]
        if not sheets:
            return jsonify({'error': '没有选中的工作表数据'}), 400
        data_summary = _prepare_excel_summary(structured_data, sheets)
        if ai_config.get('enabled'):
            organized = _ai_organize_excel(data_summary, user_request, ai_config)
        else:
            organized = _local_organize_excel(data_summary, user_request)
        return jsonify({'status': 'success', 'data': organized})
    except Exception as e:
        logger.error(f"Excel整理失败: {traceback.format_exc()}")
        return jsonify({'error': str(e)}), 500


def api_excel_organize_pdf():
    data = request.get_json(silent=True)
    if data is None:
        return jsonify({'error': '请求数据格式错误'}), 400
    organized_data = data.get('organized_data', {})
    watermark = data.get('watermark', '')
    if not organized_data:
        return jsonify({'error': '缺少整理后的数据'}), 400
    try:
        sections = organized_data.get('sections', [])
        summary = organized_data.get('summary', '')
        user_request = organized_data.get('user_request', '')
        html_content = _build_excel_report_html(sections, summary, user_request, watermark)
        import tempfile as tf
        with tf.NamedTemporaryFile(delete=False, suffix='.html', mode='w', encoding='utf-8') as f:
            f.write(html_content)
            html_path = f.name
        pdf_filename = f"excel_report_{int(time.time())}.pdf"
        pdf_path = os.path.join(current_app.config['PDF_FOLDER'], pdf_filename)
        render_pdf(html_path, pdf_path, margin={'top': '20mm', 'bottom': '20mm', 'left': '15mm', 'right': '15mm'}, extra_wait_ms=1000)
        try:
            os.unlink(html_path)
        except Exception:
            logger.warning("[silent] api_excel_organize_pdf 忽略异常", exc_info=True)
        return jsonify({'status': 'success', 'filename': pdf_filename})
    except Exception as e:
        logger.error(f"Excel PDF生成失败: {traceback.format_exc()}")
        return jsonify({'error': str(e)}), 500


def api_excel_pdf():
    data = request.get_json(silent=True)
    if data is None:
        return jsonify({'error': '请求数据格式错误'}), 400
    structured_data = data.get('structured_data', {})
    selected_sheets = data.get('selected_sheets', [])
    watermark = data.get('watermark', '')
    custom_title = data.get('custom_title', '').strip()
    if not structured_data:
        return jsonify({'error': '缺少结构化数据'}), 400
    try:
        html_content = _build_excel_structured_report_html(structured_data, selected_sheets, watermark, custom_title)
        import tempfile as tf
        with tf.NamedTemporaryFile(delete=False, suffix='.html', mode='w', encoding='utf-8') as f:
            f.write(html_content)
            html_path = f.name
        if custom_title:
            safe_title = re.sub(r'[\\/:*?"<>|]', '_', custom_title)
            pdf_filename = f"{safe_title}_{int(time.time())}.pdf"
            download_name = f"{safe_title}.pdf"
        else:
            pdf_filename = f"excel_pdf_{int(time.time())}.pdf"
            download_name = pdf_filename
        pdf_path = os.path.join(current_app.config['PDF_FOLDER'], pdf_filename)
        render_pdf(html_path, pdf_path, margin={'top': '20mm', 'bottom': '20mm', 'left': '15mm', 'right': '15mm'}, extra_wait_ms=1500)
        try:
            os.unlink(html_path)
        except Exception:
            logger.warning("[silent] api_excel_pdf 忽略异常", exc_info=True)
        return jsonify({'status': 'success', 'filename': pdf_filename, 'download_name': download_name})
    except Exception as e:
        logger.error(f"Excel PDF生成失败: {traceback.format_exc()}")
        return jsonify({'error': str(e)}), 500


def api_excel_select_pdf():
    data = request.get_json(silent=True)
    if data is None:
        return jsonify({'error': '请求数据格式错误'}), 400
    structured_data = data.get('structured_data', {})
    selected_data = data.get('selected_data', {})
    selected_columns = data.get('selected_columns', {})
    watermark = data.get('watermark', '')
    custom_title = data.get('custom_title', '').strip()
    if not selected_data:
        return jsonify({'error': '缺少选中数据'}), 400
    try:
        html_content = _build_excel_selected_report_html(structured_data, selected_data, selected_columns, watermark, custom_title)
        import tempfile as tf
        with tf.NamedTemporaryFile(delete=False, suffix='.html', mode='w', encoding='utf-8') as f:
            f.write(html_content)
            html_path = f.name
        if custom_title:
            safe_title = re.sub(r'[\\/:*?"<>|]', '_', custom_title)
            pdf_filename = f"{safe_title}_{int(time.time())}.pdf"
            download_name = f"{safe_title}.pdf"
        else:
            pdf_filename = f"excel_select_pdf_{int(time.time())}.pdf"
            download_name = pdf_filename
        pdf_path = os.path.join(current_app.config['PDF_FOLDER'], pdf_filename)
        render_pdf(html_path, pdf_path, margin={'top': '20mm', 'bottom': '20mm', 'left': '15mm', 'right': '15mm'}, extra_wait_ms=1500)
        try:
            os.unlink(html_path)
        except Exception:
            logger.warning("[silent] api_excel_select_pdf 忽略异常", exc_info=True)
        return jsonify({'status': 'success', 'filename': pdf_filename, 'download_name': download_name})
    except Exception as e:
        logger.error(f"Excel select PDF生成失败: {traceback.format_exc()}")
        return jsonify({'error': str(e)}), 500

# ==================== Excel AI 分析 ====================


@login_required_or_guest
def api_excel_analyze_ai():
    """v3.0: AI 增强 CR 问题分析"""
    ai_config = get_ai_config()
    if not ai_config.get('enabled'):
        return jsonify({'error': 'AI功能未配置，请在设置页面配置 API Key'}), 503
    data = request.get_json(silent=True) or {}
    analysis = data.get('analysis', {})
    if not analysis:
        return jsonify({'error': '缺少分析数据'}), 400
    summary = analysis.get('summary', {})
    module_stats = analysis.get('module_stats', {})
    dev_stats = analysis.get('dev_stats', {})
    daily_stats = analysis.get('daily_stats', [])

    # 模块统计
    modules_list = []
    if isinstance(module_stats, dict):
        for mod, stats in module_stats.items():
            if isinstance(stats, dict):
                total = stats.get('total', 0)
                resolved = stats.get('resolved', 0)
                unresolved = stats.get('unresolved', 0)
                rate = f"{(resolved/total*100):.1f}%" if total > 0 else "N/A"
                modules_list.append({'name': mod, 'total': total, 'resolved': resolved, 'unresolved': unresolved, 'rate': rate})
    modules_list.sort(key=lambda x: x['total'], reverse=True)
    modules_text = ''
    for m in modules_list[:10]:
        modules_text += f"- {m['name']}: {m['total']}个问题 (已解决{m['resolved']}, 未解决{m['unresolved']}, 解决率{m['rate']})\n"

    # 研发统计
    devs_list = []
    if isinstance(dev_stats, dict):
        for dev, stats in dev_stats.items():
            if isinstance(stats, dict):
                total = stats.get('total', 0)
                resolved = stats.get('resolved', 0)
                unresolved = stats.get('unresolved', 0)
                rate = (resolved/total*100) if total > 0 else 0
                devs_list.append({'name': dev, 'total': total, 'resolved': resolved, 'unresolved': unresolved, 'rate': rate})
    devs_list.sort(key=lambda x: x['total'], reverse=True)
    devs_text = ''
    for d in devs_list[:10]:
        efficiency = "高效" if d['rate'] >= 80 else ("中等" if d['rate'] >= 50 else "待提升")
        devs_text += f"- {d['name']}: {d['total']}个问题 (已解决{d['resolved']}, 未解决{d['unresolved']}, 解决率{d['rate']:.1f}%, 效率:{efficiency})\n"

    devs_by_rate = sorted(devs_list, key=lambda x: x['rate'], reverse=True)
    high_eff = [d['name'] for d in devs_by_rate[:3] if d['total'] >= 3]
    low_eff = [d['name'] for d in devs_by_rate[-3:] if d['total'] >= 3]

    # 负责人Top
    dev_top_text = ''
    for d in devs_list[:5]:
        dev_top_text += f"{d['name']} {d['total']}、"
    dev_top_text = dev_top_text.rstrip('、')

    # 重灾模块
    modules_by_unresolved = sorted(modules_list, key=lambda x: x['unresolved'], reverse=True)
    hot_modules_text = ''
    for m in modules_by_unresolved[:5]:
        hot_modules_text += f"{m['name']} {m['unresolved']}、"
    hot_modules_text = hot_modules_text.rstrip('、')

    # Blocker统计
    blocker_total = summary.get('blocker_total', 0)
    blocker_unresolved = summary.get('blocker_unresolved', 0)
    blocker_unresolved_rate = summary.get('blocker_unresolved_rate', 0)

    # 状态分布
    blocker_unresolved_status = summary.get('blocker_unresolved_status_dist', {})
    status_text = ''
    if isinstance(blocker_unresolved_status, dict) and blocker_unresolved_status:
        for status, count in sorted(blocker_unresolved_status.items(), key=lambda x: x[1], reverse=True):
            status_text += f"{status} {count} / "
        status_text = status_text.rstrip(' / ')

    prompt = f"""你是一位资深智能硬件质量管理专家，请基于以下CR问题分析数据生成专业分析报告。

## 整体概览
- 总问题数: {summary.get('total_issues', 0)}
- 已解决: {summary.get('total_resolved', 0)}
- 未解决: {summary.get('total_unresolved', 0)}
- 解决率: {summary.get('resolution_rate', 'N/A')}%

## Blocker 重点关注
- Blocker 总计: {blocker_total}
- Blocker 未关闭: {blocker_unresolved}（占比 {blocker_unresolved_rate}%）
- 未关闭状态分布: {status_text or '无数据'}

## 重灾模块（按未解决数 Top5）
{hot_modules_text or '无数据'}

## 负责人 Top（按问题数 Top5）
{dev_top_text or '无数据'}

## 模块问题分布 (Top 10)
{modules_text or '无数据'}

## 研发人员效率 (Top 10)
{devs_text or '无数据'}
高效研发: {', '.join(high_eff) if high_eff else '无'}
待提升研发: {', '.join(low_eff) if low_eff else '无'}

请输出：整体质量评估、Blocker深度分析、模块问题分析、研发效率分析、高风险影响评估、具体改进建议。必须基于真实数据，引用具体数字，禁止说数据不足。"""
    try:
        messages = [{'role': 'user', 'content': prompt}]
        reply = _call_ai(messages, max_tokens=1500, temperature=0.3, timeout=60, feature='excel_analysis')
        return jsonify({'status': 'success', 'analysis': reply})
    except Exception as e:
        err_msg = str(e)
        logger.error(f'AI CR分析失败: {e}')
        if '401' in err_msg or '403' in err_msg:
            return jsonify({'error': 'AI API Key 认证失败（401），请在设置页面检查 API Key 是否正确配置'}), 401
        elif '429' in err_msg:
            return jsonify({'error': 'AI API 限流（429），请稍后重试'}), 429
        return jsonify({'error': f'AI分析失败: {err_msg}'}), 502


@login_required_or_guest
def api_excel_analyze_ai_stream():
    """SSE 流式版：AI 增强 CR 问题分析"""
    ai_config = get_ai_config()
    if not ai_config.get('enabled'):
        return jsonify({'error': 'AI功能未配置，请在设置页面配置 API Key'}), 503
    data = request.get_json(silent=True) or {}
    analysis = data.get('analysis', {})
    if not analysis:
        return jsonify({'error': '缺少分析数据'}), 400
    summary = analysis.get('summary', {})
    module_stats = analysis.get('module_stats', {})
    dev_stats = analysis.get('dev_stats', {})
    daily_stats = analysis.get('daily_stats', [])

    # 模块统计：转列表按问题数排序取Top10
    modules_list = []
    if isinstance(module_stats, dict):
        for mod, stats in module_stats.items():
            if isinstance(stats, dict):
                total = stats.get('total', 0)
                resolved = stats.get('resolved', 0)
                unresolved = stats.get('unresolved', 0)
                rate = f"{(resolved/total*100):.1f}%" if total > 0 else "N/A"
                modules_list.append({'name': mod, 'total': total, 'resolved': resolved, 'unresolved': unresolved, 'rate': rate})
    modules_list.sort(key=lambda x: x['total'], reverse=True)
    modules_text = ''
    for m in modules_list[:10]:
        modules_text += f"- {m['name']}: {m['total']}个问题 (已解决{m['resolved']}, 未解决{m['unresolved']}, 解决率{m['rate']})\n"

    # 研发统计：转列表按问题数排序取Top10，计算效率
    devs_list = []
    if isinstance(dev_stats, dict):
        for dev, stats in dev_stats.items():
            if isinstance(stats, dict):
                total = stats.get('total', 0)
                resolved = stats.get('resolved', 0)
                unresolved = stats.get('unresolved', 0)
                rate = (resolved/total*100) if total > 0 else 0
                devs_list.append({'name': dev, 'total': total, 'resolved': resolved, 'unresolved': unresolved, 'rate': rate})
    devs_list.sort(key=lambda x: x['total'], reverse=True)
    devs_text = ''
    for d in devs_list[:10]:
        efficiency = "高效" if d['rate'] >= 80 else ("中等" if d['rate'] >= 50 else "待提升")
        devs_text += f"- {d['name']}: {d['total']}个问题 (已解决{d['resolved']}, 未解决{d['unresolved']}, 解决率{d['rate']:.1f}%, 效率:{efficiency})\n"

    # 研发效率排名
    devs_by_rate = sorted(devs_list, key=lambda x: x['rate'], reverse=True)
    high_eff = [d['name'] for d in devs_by_rate[:3] if d['total'] >= 3]
    low_eff = [d['name'] for d in devs_by_rate[-3:] if d['total'] >= 3]

    # 负责人Top（按问题数排序）
    dev_top_text = ''
    for d in devs_list[:5]:
        dev_top_text += f"{d['name']} {d['total']}、"
    dev_top_text = dev_top_text.rstrip('、')

    # 重灾模块（按未解决数排序Top5）
    modules_by_unresolved = sorted(modules_list, key=lambda x: x['unresolved'], reverse=True)
    hot_modules_text = ''
    for m in modules_by_unresolved[:5]:
        hot_modules_text += f"{m['name']} {m['unresolved']}、"
    hot_modules_text = hot_modules_text.rstrip('、')

    # Blocker统计
    blocker_total = summary.get('blocker_total', 0)
    blocker_unresolved = summary.get('blocker_unresolved', 0)
    blocker_unresolved_rate = summary.get('blocker_unresolved_rate', 0)

    # 未关闭状态分布
    unresolved_status = summary.get('unresolved_status_dist', {})
    blocker_unresolved_status = summary.get('blocker_unresolved_status_dist', {})
    status_text = ''
    if isinstance(blocker_unresolved_status, dict) and blocker_unresolved_status:
        for status, count in sorted(blocker_unresolved_status.items(), key=lambda x: x[1], reverse=True):
            status_text += f"{status} {count} / "
        status_text = status_text.rstrip(' / ')
    elif isinstance(unresolved_status, dict) and unresolved_status:
        for status, count in sorted(unresolved_status.items(), key=lambda x: x[1], reverse=True)[:6]:
            status_text += f"{status} {count} / "
        status_text = status_text.rstrip(' / ')

    # 每日趋势（最近14天）
    daily_text = ''
    if isinstance(daily_stats, list) and len(daily_stats) > 0:
        recent = daily_stats[-14:]
        daily_text = f"最近{len(recent)}天趋势:\n"
        for d in recent:
            daily_text += f"- {d.get('date','')}: 新增{d.get('new_count',0)}, 解决{d.get('resolved_count',0)}\n"

    prompt = f"""你是一位资深智能硬件质量管理专家，请基于以下CR问题分析数据生成专业、有深度的分析报告。

## 一、整体概览
- 总问题数: {summary.get('total_issues', 0)}
- 已解决: {summary.get('total_resolved', 0)}
- 未解决: {summary.get('total_unresolved', 0)}
- 解决率: {summary.get('resolution_rate', 'N/A')}%

## 二、Blocker 重点关注
- Blocker 总计: {blocker_total}
- Blocker 未关闭: {blocker_unresolved}（占比 {blocker_unresolved_rate}%）
- 未关闭状态分布: {status_text or '无数据'}

## 三、重灾模块（按未解决数排序 Top5）
{hot_modules_text or '无数据'}

## 四、负责人 Top（按问题数排序 Top5）
{dev_top_text or '无数据'}

## 五、模块问题分布 (Top 10，按问题数排序)
{modules_text or '无数据'}

## 六、研发人员效率分析 (Top 10，按问题数排序)
{devs_text or '无数据'}

**研发效率排名:**
- 高效研发(解决率≥80%且问题数≥3): {', '.join(high_eff) if high_eff else '无'}
- 待提升研发(解决率低且问题数≥3): {', '.join(low_eff) if low_eff else '无'}

## 七、每日趋势
{daily_text or '无数据'}

---

请按以下结构输出深度分析，**必须基于上述真实数据，禁止编造数据或说数据缺失**：

### 📊 一、整体质量评估
基于总问题数、解决率、Blocker占比，评估当前项目整体质量状态。

### 🔥 二、Blocker 深度分析
- Blocker未关闭数量和占比意味着什么风险？
- 未关闭状态分布（New/Reopened等）反映了什么问题？
- 哪些模块的Blocker最集中？需要优先投入哪些资源？

### 📦 三、模块问题分析
- 重灾模块有哪些？未解决问题集中在哪些模块？
- 模块之间是否存在关联性问题？
- 哪些模块需要重点关注和资源倾斜？

### 👥 四、研发效率分析
- 负责人Top的问题分布是否均衡？是否存在某些研发负担过重？
- 高效研发有哪些值得总结的经验？
- 待提升研发可能的原因是什么？有哪些改进建议？

### ⚠️ 五、高风险与影响评估
- Blocker未关闭对版本发布、用户体验、稳定性的影响？
- 如果不及时解决，可能导致什么后果？

### 💡 六、具体改进建议
给出可执行的改进措施，包括：
- 模块层面：哪些模块需要重点投入资源？
- 研发层面：如何优化问题分配和提升解决效率？
- 流程层面：是否需要优化问题跟踪、验证、回归流程？
- 优先级：接下来一周应该优先解决哪些Blocker？

要求：
1. 所有分析必须基于上面提供的真实数据，引用具体数字
2. 禁止使用"数据不足"、"无法判断"等推脱性表述
3. 语言专业、简洁，避免空话套话
4. 重点突出Blocker风险、模块问题和研发效率"""
    messages = [{'role': 'user', 'content': prompt}]
    return Response(
        stream_with_context(_call_ai_stream(messages, max_tokens=2500, temperature=0.3, feature='excel_analysis')),
        content_type='text/event-stream',
        headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no', 'Connection': 'keep-alive'}
    )


def api_excel_analyze_pdf():
    data = request.get_json(silent=True)
    if data is None:
        return jsonify({'error': '请求数据格式错误'}), 400
    analysis_data = data.get('analysis_data', {})
    watermark = data.get('watermark', '')
    custom_title = data.get('custom_title', '').strip()
    file_name = data.get('file_name', '')
    ai_analysis = data.get('ai_analysis', '')
    all_issues = data.get('all_issues', [])
    if not analysis_data:
        return jsonify({'error': '缺少分析数据'}), 400
    try:
        html_content = _build_cr_analysis_report_html(analysis_data, watermark, file_name, custom_title, ai_analysis, all_issues)
        import tempfile as tf
        with tf.NamedTemporaryFile(delete=False, suffix='.html', mode='w', encoding='utf-8') as f:
            f.write(html_content)
            html_path = f.name
        if custom_title:
            safe_title = re.sub(r'[\\/:*?"<>|]', '_', custom_title)
            pdf_filename = f"{safe_title}_{datetime.now(_CST).strftime('%Y%m%d_%H%M%S')}.pdf"
            download_name = f"{safe_title}.pdf"
        else:
            pdf_filename = f"cr_analysis_{int(time.time())}.pdf"
            download_name = pdf_filename
        pdf_path = os.path.join(current_app.config['PDF_FOLDER'], pdf_filename)
        render_pdf(html_path, pdf_path, margin={'top': '20mm', 'bottom': '20mm', 'left': '15mm', 'right': '15mm'}, extra_wait_ms=3000, wait_selector='canvas')
        try:
            os.unlink(html_path)
        except Exception:
            logger.warning("[silent] api_excel_analyze_pdf 忽略异常", exc_info=True)
        return jsonify({'status': 'success', 'filename': pdf_filename, 'download_name': download_name})
    except Exception as e:
        logger.error(f"CR分析PDF生成失败: {traceback.format_exc()}")
        return jsonify({'error': str(e)}), 500

# ==================== v7.0 Bug 根因自动归类 ====================


ROUTES = [
    ('/api/excel-analyze', 'api_excel_analyze', api_excel_analyze, ['POST']),
    ('/api/excel-analyze-fields', 'api_excel_analyze_fields', api_excel_analyze_fields, ['POST']),
    ('/api/excel-analyze-preview', 'api_excel_analyze_preview', api_excel_analyze_preview, ['POST']),
    ('/api/task-status', 'api_task_status', api_task_status, ['POST']),
    ('/api/excel-analyze-bugs', 'api_excel_analyze_bugs', api_excel_analyze_bugs, ['POST']),
    ('/api/task-cancel', 'api_task_cancel', api_task_cancel, ['POST']),
    ('/api/excel-analyze-sheet', 'api_excel_analyze_sheet', api_excel_analyze_sheet, ['POST']),
    ('/preview', 'api_preview', api_preview, ['POST']),
    ('/convert', 'api_convert', api_convert, ['POST']),
    ('/upload', 'api_upload', api_upload, ['POST']),
    ('/excel-parse', 'api_excel_parse', api_excel_parse, ['POST']),
    ('/excel-organize', 'api_excel_organize', api_excel_organize, ['POST']),
    ('/excel-organize-pdf', 'api_excel_organize_pdf', api_excel_organize_pdf, ['POST']),
    ('/excel-pdf', 'api_excel_pdf', api_excel_pdf, ['POST']),
    ('/excel-select-pdf', 'api_excel_select_pdf', api_excel_select_pdf, ['POST']),
    ('/api/excel-analyze-ai', 'api_excel_analyze_ai', api_excel_analyze_ai, ['POST']),
    ('/api/excel-analyze-ai-stream', 'api_excel_analyze_ai_stream', api_excel_analyze_ai_stream, ['POST']),
    ('/api/excel-analyze-pdf', 'api_excel_analyze_pdf', api_excel_analyze_pdf, ['POST']),
]


def register(bp):
    """把本域路由注册到 blueprint（endpoint 保持原函数名，url_for 不受影响）。"""
    for rule, endpoint, view, methods in ROUTES:
        bp.add_url_rule(rule, endpoint, view, methods=methods)
