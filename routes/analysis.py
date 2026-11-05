# -*- coding: utf-8 -*-
"""数据分析路由入口（V10.0 P4 按域拆分）。

处理函数已迁到 analysis_test_report / analysis_excel / analysis_cr / analysis_edart，
共享导入与辅助函数在 analysis_common；本文件只建 blueprint 并注册各域路由。
对外仍暴露 create_analysis_blueprint 与原有辅助名，旧调用方无需改动。
"""
from flask import Blueprint

from routes.analysis_common import *  # noqa: F401,F403
from routes.analysis_common import (  # noqa: F401
    _CACHE_MAXSIZE, _CACHE_TTL, _CR_CACHE_TTL, _CST, _ai_organize_excel, _analysis_cache, _analyze_issue_sheet, _analyze_issue_sheet_fast, _analyze_test_report, _build_cr_analysis_report_html, _build_excel_report_html, _build_excel_selected_report_html, _build_excel_structured_report_html, _build_organized_result, _build_test_report_html, _build_text_result, _call_ai, _call_ai_stream, _categorize_headers, _cr_result_cache, _detect_issue_columns, _escape_html, _get_cached_cr_result, _html_escape, _local_organize_excel, _log_mem, _normalize_mermaid, _prepare_excel_summary, _set_cached_cr_result,
)
from routes import (analysis_test_report, analysis_excel,
                    analysis_cr, analysis_edart)


def create_analysis_blueprint():
    """创建数据分析路由 Blueprint"""
    bp = Blueprint('analysis', __name__)
    analysis_test_report.register(bp)
    analysis_excel.register(bp)
    analysis_cr.register(bp)
    analysis_edart.register(bp)
    return bp
