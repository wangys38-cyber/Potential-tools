"""数据分析路由 Blueprint — 测试报告分析、Excel CR分析、Excel智能整理、PDF生成

包含：
- 测试报告分析（/api/test-report-*）
- Excel CR问题分析（/api/excel-analyze*）
- Excel智能整理与PDF导出（/excel-*, /preview, /convert, /upload）
- AI增强分析（/api/excel-analyze-ai*）
"""
import os
import re
import gc
import json
import time
import hashlib
import logging
import traceback
import threading
from datetime import datetime
from functools import wraps
from html import escape as _html_escape
from collections import OrderedDict

from flask import Blueprint, request, jsonify, Response, stream_with_context, send_file, g, current_app

import auth
import ai_utils
from services.ai import cr_enhancer as cr_ai_enhancer
from services.ai.factory import get_ai_service
from routes.common import (
    ExcelReader, validate_file_id, render_pdf, MD2PDF_PREVIEW_CSS, _normalize_mermaid,
    background_tasks, load_task_meta, save_task_meta, _CST,
)
from report_builders import _build_cr_analysis_report_html

logger = logging.getLogger(__name__)

# 阶段五性能优化：CR 分析结果缓存（按 file_id + sheet_name，TTL 1 小时）
_cr_result_cache = {}
_CR_CACHE_TTL = 3600

def _get_cached_cr_result(file_id, sheet_name):
    """获取缓存的 CR 分析结果"""
    key = f'{file_id}:{sheet_name}'
    entry = _cr_result_cache.get(key)
    if entry and (time.time() - entry['time']) < _CR_CACHE_TTL:
        return entry['result']
    if entry:
        del _cr_result_cache[key]
    return None

def _set_cached_cr_result(file_id, sheet_name, result):
    """缓存 CR 分析结果"""
    key = f'{file_id}:{sheet_name}'
    _cr_result_cache[key] = {'result': result, 'time': time.time()}
    # 清理过期缓存（防止内存泄漏）
    now = time.time()
    expired = [k for k, v in _cr_result_cache.items() if (now - v['time']) > _CR_CACHE_TTL]
    for k in expired:
        del _cr_result_cache[k]

get_ai_config = ai_utils.get_ai_config
_call_ai = ai_utils.call_ai
_call_ai_stream = ai_utils.call_ai_stream

# Excel 分析器导入
from excel_analyzers import (
    _analyze_issue_sheet, _analyze_issue_sheet_fast, _detect_issue_columns,
    _log_mem,
)

# 分析结果缓存 — 带 TTL 和大小上限的安全缓存
_CACHE_TTL = 600       # 缓存存活时间（秒），10 分钟
_CACHE_MAXSIZE = 50    # 最大缓存条目数


class TTLCache:
    """线程安全的 TTL 缓存

    - 每个条目有独立 TTL，过期自动失效
    - 超过 maxsize 时按 LRU 策略淘汰最旧条目
    - 后台线程定期清理过期条目
    """

    def __init__(self, maxsize=50, ttl=600):
        self._data = OrderedDict()
        self._lock = threading.Lock()
        self._maxsize = maxsize
        self._ttl = ttl
        # 启动后台清理线程
        self._cleaner = threading.Thread(target=self._cleanup_loop, daemon=True)
        self._cleaner.start()

    def get(self, key, default=None):
        with self._lock:
            entry = self._data.get(key)
            if entry is None:
                return default
            ts, value = entry
            if time.time() - ts > self._ttl:
                del self._data[key]
                return default
            # LRU: 移到末尾
            self._data.move_to_end(key)
            return value

    def set(self, key, value):
        with self._lock:
            if key in self._data:
                self._data.move_to_end(key)
            self._data[key] = (time.time(), value)
            # 淘汰最旧条目
            while len(self._data) > self._maxsize:
                self._data.popitem(last=False)

    def delete(self, key):
        with self._lock:
            self._data.pop(key, None)

    def clear(self):
        with self._lock:
            self._data.clear()

    def __len__(self):
        with self._lock:
            return len(self._data)

    def _cleanup_loop(self):
        """每 60 秒清理一次过期条目"""
        while True:
            try:
                time.sleep(60)
                now = time.time()
                with self._lock:
                    expired = [k for k, (ts, _) in self._data.items()
                               if now - ts > self._ttl]
                    for k in expired:
                        del self._data[k]
                    if expired:
                        logger.debug(f"TTLCache 清理了 {len(expired)} 个过期条目")
            except Exception as e:
                logger.error(f"TTLCache 清理线程异常: {e}")


_analysis_cache = TTLCache(maxsize=_CACHE_MAXSIZE, ttl=_CACHE_TTL)


def _escape_html(text):
    """HTML转义辅助函数"""
    if text is None:
        return ''
    return _html_escape(str(text))


# 认证装饰器统一从 auth 模块导入
from auth import login_required, login_required_or_guest




# ==================== 辅助函数（模块级） ====================

def _analyze_test_report(headers, data_rows):
    """分析测试报告数据"""
    col_map = {}
    for i, h in enumerate(headers):
        h_lower = h.lower()
        if any(kw in h_lower for kw in ['模块', 'module', 'component']):
            col_map['module'] = i
        elif any(kw in h_lower for kw in ['状态', 'status', 'result']):
            col_map['status'] = i
        elif any(kw in h_lower for kw in ['用例', 'case', '名称', 'title', 'name']):
            col_map['name'] = i
        elif any(kw in h_lower for kw in ['优先级', 'priority', '严重', 'severity']):
            col_map['priority'] = i
        elif any(kw in h_lower for kw in ['执行人', 'tester', 'owner']):
            col_map['tester'] = i
        elif any(kw in h_lower for kw in ['日期', 'date', '时间', 'time']):
            col_map['date'] = i

    total = len(data_rows)
    passed = failed = blocked = skipped = 0
    module_stats = {}
    status_stats = {}

    for row in data_rows:
        status = ''
        if 'status' in col_map and col_map['status'] < len(row):
            status = str(row[col_map['status']]).strip().lower()
        module = '未分类'
        if 'module' in col_map and col_map['module'] < len(row):
            module = str(row[col_map['module']]).strip() or '未分类'

        if any(kw in status for kw in ['pass', '通过', '成功', 'ok']):
            passed += 1
        elif any(kw in status for kw in ['fail', '失败', 'error', '错误']):
            failed += 1
        elif any(kw in status for kw in ['block', '阻塞', 'blocked']):
            blocked += 1
        elif any(kw in status for kw in ['skip', '跳过', '未执行']):
            skipped += 1
        else:
            passed += 1

        if module not in module_stats:
            module_stats[module] = {'name': module, 'total': 0, 'passed': 0, 'failed': 0, 'blocked': 0, 'skipped': 0}
        module_stats[module]['total'] += 1
        if any(kw in status for kw in ['pass', '通过', '成功', 'ok']):
            module_stats[module]['passed'] += 1
        elif any(kw in status for kw in ['fail', '失败', 'error', '错误']):
            module_stats[module]['failed'] += 1
        elif any(kw in status for kw in ['block', '阻塞', 'blocked']):
            module_stats[module]['blocked'] += 1
        elif any(kw in status for kw in ['skip', '跳过', '未执行']):
            module_stats[module]['skipped'] += 1

        if status:
            status_stats[status] = status_stats.get(status, 0) + 1

    pass_rate = f"{(passed / total * 100):.1f}%" if total > 0 else 'N/A'
    modules_sorted = sorted(module_stats.values(), key=lambda x: x['failed'], reverse=True)

    return {
        'headers': headers,
        'summary': {'total': total, 'passed': passed, 'failed': failed, 'blocked': blocked, 'skipped': skipped, 'pass_rate': pass_rate},
        'modules': modules_sorted[:20],
        'status': status_stats,
        'trend': [],
    }


def _build_test_report_html(analysis_data, watermark, file_name, custom_title=''):
    """构建测试报告HTML"""
    summary = analysis_data.get('summary', {})
    modules = analysis_data.get('modules', [])
    title = _escape_html(custom_title) if custom_title else '📊 测试报告分析'
    now = datetime.now(_CST).strftime('%Y-%m-%d %H:%M:%S')

    watermark_html = ''
    if watermark:
        watermark_html = f'''<div style="position:fixed;top:0;left:0;width:100%;height:100%;pointer-events:none;z-index:9999;opacity:0.035;font-size:70px;font-weight:600;color:#0071e3;text-align:center;display:flex;align-items:center;justify-content:center;transform:rotate(-15deg);">{_escape_html(watermark)}</div>'''

    modules_rows = ''
    for m in modules[:30]:
        modules_rows += f'''<tr><td>{_escape_html(m.get('name', ''))}</td><td>{m.get('total', 0)}</td><td>{m.get('passed', 0)}</td><td style="color:#e74c3c;">{m.get('failed', 0)}</td><td>{m.get('blocked', 0)}</td><td>{m.get('skipped', 0)}</td></tr>'''

    return f'''<!DOCTYPE html><html><head><meta charset="utf-8"><style>
body {{ font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; padding: 40px; color: #1d1d1f; }}
h1 {{ font-size: 24px; font-weight: 700; text-align: center; margin-bottom: 8px; }}
.meta {{ text-align: center; color: #6e6e73; font-size: 12px; margin-bottom: 24px; }}
.summary-box {{ display: flex; justify-content: center; gap: 24px; margin-bottom: 32px; flex-wrap: wrap; }}
.stat-card {{ background: #f5f5f7; border-radius: 12px; padding: 16px 24px; text-align: center; min-width: 100px; }}
.stat-num {{ font-size: 28px; font-weight: 700; }}
.stat-label {{ font-size: 12px; color: #6e6e73; margin-top: 4px; }}
table {{ width: 100%; border-collapse: collapse; margin: 16px 0; font-size: 13px; }}
th {{ background: #1d1d1f; color: white; padding: 10px 12px; text-align: left; }}
td {{ border: 1px solid #e5e5ea; padding: 8px 12px; }}
h2 {{ font-size: 18px; margin-top: 32px; border-bottom: 2px solid #0071e3; padding-bottom: 8px; }}
</style></head><body>
{watermark_html}
<h1>{title}</h1>
<div class="meta">文件: {_escape_html(file_name)} | 生成时间: {now}</div>
<div class="summary-box">
<div class="stat-card"><div class="stat-num">{summary.get('total', 0)}</div><div class="stat-label">总用例</div></div>
<div class="stat-card"><div class="stat-num" style="color:#34c759;">{summary.get('passed', 0)}</div><div class="stat-label">通过</div></div>
<div class="stat-card"><div class="stat-num" style="color:#e74c3c;">{summary.get('failed', 0)}</div><div class="stat-label">失败</div></div>
<div class="stat-card"><div class="stat-num" style="color:#ff9500;">{summary.get('blocked', 0)}</div><div class="stat-label">阻塞</div></div>
<div class="stat-card"><div class="stat-num" style="color:#8e8e93;">{summary.get('skipped', 0)}</div><div class="stat-label">跳过</div></div>
<div class="stat-card"><div class="stat-num">{summary.get('pass_rate', 'N/A')}</div><div class="stat-label">通过率</div></div>
</div>
<h2>📋 模块统计</h2>
<table><thead><tr><th>模块</th><th>总数</th><th>通过</th><th>失败</th><th>阻塞</th><th>跳过</th></tr></thead><tbody>{modules_rows}</tbody></table>
</body></html>'''


def _categorize_headers(headers):
    """将表头分类"""
    categories = {}
    category_rules = {
        '基本信息': ['id', 'key', '编号', '名称', 'name', 'title', '标题', 'summary', '描述', 'description'],
        '状态信息': ['status', '状态', 'state', 'resolved', '解决', 'closed', '关闭'],
        '时间信息': ['date', '日期', '时间', 'created', 'updated', 'resolved', 'due'],
        '人员信息': ['assignee', 'developer', '负责人', '研发', 'reporter', '报告人', 'creator', '创建人'],
        '优先级': ['priority', '优先级', 'severity', '严重性', 'criticality'],
        '模块/组件': ['component', 'module', '模块', '组件', 'project', '项目'],
        '版本信息': ['version', '版本', 'fix version', 'affected version'],
        '数值指标': ['count', 'total', '金额', 'cost', 'price', 'rate', '比率', 'percentage'],
    }
    for header in headers:
        h_lower = header.lower().strip()
        if not h_lower:
            continue
        for category, keywords in category_rules.items():
            if any(kw in h_lower for kw in keywords):
                if category not in categories:
                    categories[category] = []
                categories[category].append({'name': header})
                break
    return categories


def _prepare_excel_summary(structured_data, sheets):
    """准备Excel数据摘要"""
    summary = {'file_name': structured_data.get('file_name', ''), 'sheets': []}
    for sheet in sheets:
        sheet_info = {'name': sheet.get('name', ''), 'row_count': sheet.get('row_count', 0), 'column_count': sheet.get('column_count', 0), 'headers': sheet.get('headers', []), 'data_preview': sheet.get('data_preview', [])[:10]}
        summary['sheets'].append(sheet_info)
    return summary


def _ai_organize_excel(data_summary, user_request, ai_config):
    """使用AI整理Excel数据"""
    try:
        import requests as req
        sheets_text = ''
        for s in data_summary.get('sheets', []):
            headers_str = ', '.join(s.get('headers', [])[:20])
            preview_str = ''
            for row in s.get('data_preview', [])[:3]:
                preview_str += ' | '.join([str(c)[:30] for c in row[:10]]) + '\n'
            sheets_text += f"\n工作表「{s['name']}」({s['row_count']}行x{s['column_count']}列):\n列: {headers_str}\n数据预览:\n{preview_str}"
        prompt = f"""你是一个数据分析师。请根据用户需求整理以下Excel数据。

文件: {data_summary.get('file_name', '')}
{sheets_text}

用户需求: {user_request}

请以JSON格式返回:
{{"summary": "数据总览总结（2-3句话）", "sections": [{{"title": "章节标题", "content": "详细内容，使用HTML格式", "table": [["表头1", "表头2"], ["数据1", "数据2"]]}}]}}

要求: 根据用户需求提取关键信息，使用HTML格式化输出，表格数据以二维数组形式提供，内容要简洁明了"""
        response = req.post(
            f"{ai_config.get('base_url', 'https://dashscope.aliyuncs.com/api/v1')}/services/aigc/text-generation/generation",
            headers={'Authorization': f'Bearer {ai_config.get("api_key", "")}', 'Content-Type': 'application/json'},
            json={'model': ai_config.get('model', 'qwen3.8-flash'), 'input': {'messages': [{'role': 'system', 'content': '你是一个专业的数据分析师。'}, {'role': 'user', 'content': prompt}]}, 'parameters': {'result_format': 'message', 'max_tokens': 2000}},
            timeout=30
        )
        if response.status_code == 200:
            result = response.json()
            output_text = result.get('output', {}).get('choices', [{}])[0].get('message', {}).get('content', '')
            try:
                json_str = output_text
                if '```json' in json_str:
                    json_str = json_str.split('```json')[1].split('```')[0]
                elif '```' in json_str:
                    json_str = json_str.split('```')[1].split('```')[0]
                json_str = json_str.strip()
                parsed = json.loads(json_str)
                return _build_organized_result(parsed)
            except (json.JSONDecodeError, IndexError):
                return _build_text_result(output_text, user_request)
        else:
            logger.warning(f"AI请求失败: {response.status_code}")
            return _local_organize_excel(data_summary, user_request)
    except Exception as e:
        logger.warning(f"AI整理失败，使用本地整理: {e}")
        return _local_organize_excel(data_summary, user_request)


def _local_organize_excel(data_summary, user_request):
    """本地整理Excel数据"""
    sheets = data_summary.get('sheets', [])
    sections = []
    summary_text = f"文件「{data_summary.get('file_name', '')}」共包含 {len(sheets)} 个工作表。"
    for sheet in sheets:
        headers = sheet.get('headers', [])
        data_preview = sheet.get('data_preview', [])
        row_count = sheet.get('row_count', 0)
        table_data = [headers[:10]]
        for row in data_preview[:10]:
            table_data.append([str(c)[:50] for c in row[:10]])
        numeric_cols = []
        for col_idx in range(min(len(headers), 10)):
            numeric_count = 0
            for row in data_preview:
                if col_idx < len(row) and row[col_idx]:
                    try:
                        float(str(row[col_idx]).replace(',', ''))
                        numeric_count += 1
                    except ValueError:
                        pass
            if numeric_count > len(data_preview) * 0.3:
                numeric_cols.append(headers[col_idx])
        section_content = f"<p>工作表「{sheet.get('name', '')}」包含 <strong>{row_count}</strong> 行数据，<strong>{len(headers)}</strong> 列字段。</p>"
        if numeric_cols:
            section_content += f"<p>主要数值字段: {', '.join(numeric_cols)}</p>"
        section_content += "<h4>数据预览</h4>"
        sections.append({'title': f"📋 {sheet.get('name', '')} ({row_count}行)", 'content': section_content, 'table': table_data})
    sections.insert(0, {'title': '📊 数据总览', 'content': f"<p>{summary_text}</p><p><strong>用户需求:</strong> {user_request}</p><p>请查看以下各工作表的详细数据预览。</p>", 'table': []})
    return {'summary': summary_text, 'sections': sections}


def _build_organized_result(parsed):
    """构建整理后的结果"""
    sections = parsed.get('sections', [])
    html_sections = []
    for section in sections:
        content = section.get('content', '')
        table = section.get('table', [])
        if table and len(table) > 1:
            headers = table[0] if table else []
            rows = table[1:] if len(table) > 1 else []
            table_html = '<table style="width:100%;border-collapse:collapse;margin:12px 0;font-size:13px;"><thead><tr>'
            for h in headers:
                table_html += f'<th style="background:#1d1d1f;color:white;padding:10px 12px;text-align:left;font-weight:600;font-size:12px;">{h}</th>'
            table_html += '</tr></thead><tbody>'
            for row in rows:
                table_html += '<tr>'
                for cell in row:
                    table_html += f'<td style="padding:8px 12px;border-bottom:1px solid #e5e5ea;">{cell}</td>'
                table_html += '</tr>'
            table_html += '</tbody></table>'
            content += table_html
        html_sections.append({'title': section.get('title', ''), 'content': content, 'table': table})
    return {'summary': parsed.get('summary', ''), 'sections': html_sections}


def _build_text_result(text, user_request):
    """从纯文本构建结果"""
    sections = [{'title': '📊 AI分析结果', 'content': text.replace('\n', '<br>'), 'table': []}]
    return {'summary': f'根据需求「{user_request}」生成的分析结果', 'sections': sections}


def _build_excel_report_html(sections, summary, user_request, watermark):
    """构建Excel报告HTML"""
    sections_html = ''
    for section in sections:
        title = section.get('title', '')
        content = section.get('content', '')
        sections_html += f'''<div style="margin-bottom:32px;"><h2 style="font-size:18px;font-weight:700;margin-bottom:16px;color:#1d1d1f;border-bottom:2px solid #0071e3;padding-bottom:8px;">{title}</h2><div style="font-size:13px;line-height:1.8;color:#3c3c43;">{content}</div></div>'''
    watermark_html = ''
    if watermark:
        watermark_html = f'''<div style="position:fixed;top:0;left:0;width:100%;height:100%;pointer-events:none;z-index:9999;opacity:0.035;font-size:70px;font-weight:600;color:#0071e3;text-align:center;display:flex;align-items:center;justify-content:center;transform:rotate(-15deg);">{watermark}</div>'''
    return f'''<!DOCTYPE html><html><head><meta charset="utf-8"><style>
body {{ font-family: -apple-system, "SF Pro Display", "PingFang SC", "Microsoft YaHei", "Segoe UI", Roboto, sans-serif; padding: 40px; line-height: 1.6; max-width: 900px; margin: 0 auto; }}
h1 {{ font-size: 24px; font-weight: 700; margin-bottom: 8px; color: #1d1d1f; }}
table {{ border-collapse: collapse; width: 100%; margin: 1em 0; font-size: 13px; }}
th {{ background: #1d1d1f; color: white; padding: 10px 12px; text-align: left; font-weight: 600; font-size: 12px; }}
td {{ border: 1px solid #e5e5ea; padding: 8px 12px; }}
tr:nth-child(even) td {{ background: #f5f5f7; }}
.header {{ text-align: center; margin-bottom: 32px; padding-bottom: 20px; border-bottom: 1px solid #e5e5ea; }}
.summary-box {{ background: linear-gradient(135deg, #f0f7ff, #e8f1ff); border: 1px solid #bae0ff; border-radius: 12px; padding: 16px 20px; margin-bottom: 24px; font-size: 13px; color: #3c3c43; }}
.user-request {{ font-size: 12px; color: #6e6e73; margin-top: 8px; font-style: italic; }}
</style></head><body>
{watermark_html}
<div class="header"><h1>📊 数据分析报告</h1></div>
<div class="summary-box"><strong>📋 分析摘要:</strong> {summary}{f'<div class="user-request">💡 需求: {user_request}</div>' if user_request else ''}</div>
{sections_html}
</body></html>'''


def _build_excel_structured_report_html(structured_data, selected_sheets, watermark, custom_title=''):
    """构建结构化数据报告HTML"""
    watermark_html = ''
    if watermark:
        watermark_items = ''.join([f'<div style="position:absolute;left:{x}px;top:{y}px;transform:rotate(-30deg);font-size:12px;font-weight:400;color:#0071e3;white-space:nowrap;">{_escape_html(watermark)}</div>' for x in range(80, 1200, 200) for y in range(150, 1000, 200)])
        watermark_html = f'''<div style="position:fixed;top:0;left:0;width:100%;height:100%;pointer-events:none;z-index:9999;opacity:0.08;overflow:hidden;">{watermark_items}</div>'''
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    title = _escape_html(custom_title) if custom_title else '📊 数据分析报告'
    sheets_data = structured_data.get('sheets', []) if isinstance(structured_data, dict) else []
    sheet_map = {}
    max_cols = 0
    for sheet in sheets_data:
        if isinstance(sheet, dict):
            name = sheet.get('name', '')
            if name:
                sheet_map[name] = sheet
                col_count = len(sheet.get('headers', []))
                if col_count > max_cols:
                    max_cols = col_count
    use_landscape = max_cols > 15
    page_size = 'A4 landscape' if use_landscape else 'A4'
    sheets_to_show = selected_sheets if selected_sheets else list(sheet_map.keys())
    sheets_html = ''
    for sheet_name in sheets_to_show:
        sheet_data = sheet_map.get(sheet_name, {})
        if not sheet_data:
            continue
        headers = sheet_data.get('headers', [])
        rows = sheet_data.get('rows', [])
        if not headers:
            continue
        if not rows:
            rows = sheet_data.get('data_preview', [])
        if not rows:
            continue
        num_cols = len(headers)
        aligned_headers = [_escape_html(h) for h in headers]
        if num_cols > 50:
            font_size, padding = '6px', '2px 3px'
        elif num_cols > 30:
            font_size, padding = '8px', '3px 4px'
        elif num_cols > 15:
            font_size, padding = '9px', '4px 5px'
        else:
            font_size, padding = '10px', '5px 8px'
        header_html = ''.join([f'<th style="padding:{padding};font-size:{font_size};">{h}</th>' for h in aligned_headers])
        rows_html = ''
        display_rows = rows[:50]
        for row in display_rows:
            aligned_row = list(row[:num_cols]) + [''] * max(0, num_cols - len(row))
            cells = ''.join([f'<td style="border:1px solid #e5e5ea;padding:{padding};font-size:{font_size};">{_escape_html(cell)}</td>' for cell in aligned_row])
            rows_html += f'<tr>{cells}</tr>'
        total_rows = len(rows)
        sheets_html += f'''<div style="margin-bottom:20px;break-inside:avoid;"><h2 style="font-size:14px;font-weight:600;margin-bottom:10px;color:#1d1d1f;padding:6px 10px;background:#f5f5f7;border-radius:6px;border-left:3px solid #0071e3;">📋 {_escape_html(sheet_name)} ({num_cols}列)</h2><div style="overflow-x:auto;border:1px solid #e5e5ea;border-radius:6px;"><table style="border-collapse:collapse;width:100%;"><thead><tr style="background:#1d1d1f;color:white;">{header_html}</tr></thead><tbody>{rows_html}</tbody></table></div>{f'<p style="font-size:9px;color:#6e6e73;margin-top:4px;text-align:right;">共 {total_rows} 行数据，仅显示前50行</p>' if total_rows > 50 else ''}</div>'''
    if not sheets_html:
        sheets_html = '<p style="text-align:center;color:#6e6e73;padding:40px;">暂无数据</p>'
    return f'''<!DOCTYPE html><html><head><meta charset="utf-8"><style>
@page {{ size: {page_size}; margin: 10mm 8mm; }}
body {{ font-family: -apple-system, "SF Pro Display", "PingFang SC", "Microsoft YaHei", "Segoe UI", Roboto, sans-serif; padding: 5px; line-height: 1.3; max-width: 100%; margin: 0 auto; color: #1d1d1f; }}
table {{ border-collapse: collapse; width: 100%; margin: 0; }}
th {{ background: #1d1d1f; color: white; text-align: left; font-weight: 600; }}
td {{ border: 1px solid #e5e5ea; }}
h1 {{ font-size: 20px; font-weight: 700; margin: 0 0 6px 0; color: #1d1d1f; }}
h2 {{ font-size: 14px; font-weight: 600; margin-bottom: 10px; }}
.header-box {{ text-align:center; margin-bottom:16px; padding-bottom:12px; border-bottom:2px solid #e5e5ea; }}
.meta-info {{ font-size: 9px; color:#6e6e73; margin-top:4px; }}
</style></head><body>
{watermark_html}
<div class="header-box"><h1>{title}</h1><div class="meta-info">生成时间: {now}</div></div>
{sheets_html}
</body></html>'''


def _build_excel_selected_report_html(structured_data, selected_data, selected_columns, watermark, custom_title=''):
    """构建选中数据报告HTML"""
    watermark_html = ''
    if watermark:
        watermark_items = ''.join([f'<div style="position:absolute;left:{x}px;top:{y}px;transform:rotate(-30deg);font-size:12px;font-weight:400;color:#0071e3;white-space:nowrap;">{_escape_html(watermark)}</div>' for x in range(80, 1200, 200) for y in range(150, 1000, 200)])
        watermark_html = f'''<div style="position:fixed;top:0;left:0;width:100%;height:100%;pointer-events:none;z-index:9999;opacity:0.08;overflow:hidden;">{watermark_items}</div>'''
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    title = _escape_html(custom_title) if custom_title else '📊 数据分析报告'
    sheets_data = structured_data.get('sheets', []) if isinstance(structured_data, dict) else []
    sheet_map = {}
    for sheet in sheets_data:
        if isinstance(sheet, dict):
            name = sheet.get('name', '')
            if name:
                sheet_map[name] = sheet
    max_cols = 0
    for sheet_name, row_indices in selected_data.items():
        col_indices = selected_columns.get(sheet_name, [])
        if len(col_indices) > max_cols:
            max_cols = len(col_indices)
    use_landscape = max_cols > 15
    page_size = 'A4 landscape' if use_landscape else 'A4'
    tables_html = ''
    for sheet_name, row_indices in selected_data.items():
        sheet_data = sheet_map.get(sheet_name, {})
        if not sheet_data:
            continue
        headers = sheet_data.get('headers', [])
        rows = sheet_data.get('rows', [])
        if not rows:
            rows = sheet_data.get('data_preview', [])
        if not headers or not rows:
            continue
        col_indices = selected_columns.get(sheet_name, list(range(len(headers))))
        filtered_headers = [_escape_html(headers[i]) if i < len(headers) else '' for i in col_indices]
        num_filtered_cols = len(filtered_headers)
        filtered_rows = []
        for row_idx in row_indices:
            if row_idx < len(rows):
                row = rows[row_idx]
                filtered_row = [_escape_html(row[i]) if i < len(row) else '' for i in col_indices]
                filtered_row = filtered_row[:num_filtered_cols] + [''] * max(0, num_filtered_cols - len(filtered_row))
                filtered_rows.append(filtered_row)
        if not filtered_rows:
            continue
        if num_filtered_cols > 50:
            font_size, padding = '6px', '2px 3px'
        elif num_filtered_cols > 30:
            font_size, padding = '8px', '3px 4px'
        elif num_filtered_cols > 15:
            font_size, padding = '9px', '4px 5px'
        else:
            font_size, padding = '10px', '5px 8px'
        header_html = ''.join([f'<th style="padding:{padding};font-size:{font_size};">{h}</th>' for h in filtered_headers])
        rows_html = ''
        display_rows = filtered_rows[:50]
        for row in display_rows:
            cells = ''.join([f'<td style="border:1px solid #e5e5ea;padding:{padding};font-size:{font_size};">{c}</td>' for c in row])
            rows_html += f'<tr>{cells}</tr>'
        total_filtered = len(filtered_rows)
        tables_html += f'''<div style="margin-bottom:20px;break-inside:avoid;"><h2 style="font-size:14px;font-weight:600;margin-bottom:10px;color:#1d1d1f;padding:6px 10px;background:#f5f5f7;border-radius:6px;border-left:3px solid #0071e3;">📋 {_escape_html(sheet_name)} ({num_filtered_cols}列)</h2><div style="overflow-x:auto;border:1px solid #e5e5ea;border-radius:6px;"><table style="border-collapse:collapse;width:100%;"><thead><tr style="background:#1d1d1f;color:white;">{header_html}</tr></thead><tbody>{rows_html}</tbody></table></div>{f'<p style="font-size:9px;color:#6e6e73;margin-top:4px;text-align:right;">共 {total_filtered} 行数据，仅显示前50行</p>' if total_filtered > 50 else ''}</div>'''
    if not tables_html:
        tables_html = '<p style="text-align:center;color:#6e6e73;padding:40px;">暂无选中数据</p>'
    return f'''<!DOCTYPE html><html><head><meta charset="utf-8"><style>
@page {{ size: {page_size}; margin: 10mm 8mm; }}
body {{ font-family: -apple-system, "SF Pro Display", "PingFang SC", "Microsoft YaHei", "Segoe UI", Roboto, sans-serif; padding: 5px; line-height: 1.3; max-width: 100%; margin: 0 auto; color: #1d1d1f; }}
table {{ border-collapse: collapse; width: 100%; margin: 0; }}
th {{ background: #1d1d1f; color: white; text-align: left; font-weight: 600; }}
td {{ border: 1px solid #e5e5ea; }}
h1 {{ font-size: 20px; font-weight: 700; margin: 0 0 6px 0; color: #1d1d1f; }}
h2 {{ font-size: 14px; font-weight: 600; margin-bottom: 10px; }}
.header-box {{ text-align:center; margin-bottom:16px; padding-bottom:12px; border-bottom:2px solid #e5e5ea; }}
.meta-info {{ font-size: 9px; color:#6e6e73; margin-top:4px; }}
</style></head><body>
{watermark_html}
<div class="header-box"><h1>{title}</h1><div class="meta-info">生成时间: {now}</div></div>
{tables_html}
</body></html>'''
