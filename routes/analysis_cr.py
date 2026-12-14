# -*- coding: utf-8 -*-
"""analysis_cr（V10.0 P4 由 routes/analysis.py 拆分，逻辑未改动）。"""
from routes.analysis_common import *  # noqa: F401,F403
from routes.analysis_common import (  # noqa: F401
    _call_ai,
)


@login_required_or_guest
def api_cr_root_cause_classify():
    """AI 对未解决 Bug 进行根因自动归类"""
    ai_config = get_ai_config()
    if not ai_config.get('enabled'):
        return jsonify({'error': 'AI功能未配置，请在设置页面配置 API Key'}), 503
    data = request.get_json(silent=True) or {}
    issues = data.get('issues', [])
    if not issues:
        return jsonify({'error': '缺少问题数据'}), 400

    # 筛选未解决 Bug
    unresolved = []
    for issue in issues:
        status = (issue.get('status') or '').lower()
        if not any(k in status for k in ('resolved', 'closed', 'done', '已解决', '已关闭')):
            unresolved.append(issue)
    if not unresolved:
        return jsonify({'status': 'success', 'categories': [], 'total': 0, 'message': '没有未解决的 Bug'})

    # 限制发送数量，避免 prompt 过长
    max_send = min(len(unresolved), 80)
    sample = unresolved[:max_send]
    issues_text = ''
    for idx, issue in enumerate(sample, 1):
        key = issue.get('key') or issue.get('id') or f'BUG-{idx}'
        summary = (issue.get('summary') or issue.get('标题') or '')[:120]
        module = issue.get('module') or issue.get('模块') or ''
        severity = issue.get('severity') or issue.get('严重性') or ''
        issues_text += f"{idx}. [{key}] {summary} (模块:{module}, 严重度:{severity})\n"

    categories_def = """根因类别定义：
- code_defect: 代码缺陷（逻辑错误、空指针、边界条件、并发问题等编码层面问题）
- requirement_change: 需求变更（需求不明确、需求频繁变更、需求理解偏差）
- environment: 环境问题（测试环境、设备环境、操作系统、网络、依赖版本不兼容）
- test_missing: 测试遗漏（测试用例覆盖不足、回归测试缺失、场景未覆盖）
- third_party: 第三方依赖（SDK、库、驱动、硬件、外部服务问题）
- design_flaw: 设计缺陷（架构设计、接口设计、数据结构设计不合理）
- documentation: 文档/配置问题（文档缺失、配置错误、参数设置问题）
- other: 其他"""

    prompt = f"""你是一位资深智能硬件质量分析专家。请对以下未解决 Bug 进行根因归类。

{categories_def}

## 待归类 Bug 列表（共 {len(sample)} 条）：
{issues_text}

请以严格 JSON 格式返回，不要包含任何其他文字或 markdown 代码块标记。格式如下：
{{
  "categories": [
{{
  "category": "code_defect",
  "category_name": "代码缺陷",
  "count": 5,
  "percentage": 25.0,
  "typical_issues": ["BUG-1 标题摘要", "BUG-2 标题摘要"],
  "description": "该类根因的共性描述"
}}
  ]
}}

要求：
1. 每个 Bug 必须归入且仅归入一个类别
2. percentage 为该类别占未解决 Bug 总数的百分比，保留1位小数
3. typical_issues 列出该类别下 2-3 个典型 Bug 的 key+标题摘要
4. 只返回有 Bug 的类别，按 count 降序排列
5. 必须是合法 JSON，不要有注释或多余文字"""

    try:
        messages = [{'role': 'user', 'content': prompt}]
        reply = _call_ai(messages, max_tokens=2000, temperature=0.2, timeout=90, feature='cr_analysis')
        # 尝试解析 JSON
        reply_clean = reply.strip()
        if reply_clean.startswith('```'):
            reply_clean = reply_clean.replace('```json', '').replace('```', '').strip()
        # 找到第一个 { 和最后一个 }
        start = reply_clean.find('{')
        end = reply_clean.rfind('}')
        if start >= 0 and end > start:
            reply_clean = reply_clean[start:end + 1]
        result = json.loads(reply_clean)
        categories = result.get('categories', [])
        # 补全百分比计算（基于实际未解决总数）
        for cat in categories:
            cat['percentage'] = round(cat.get('count', 0) / len(unresolved) * 100, 1)
        return jsonify({
            'status': 'success',
            'categories': categories,
            'total': len(unresolved),
            'analyzed': len(sample)
        })
    except json.JSONDecodeError as je:
        logger.error(f'根因归类 JSON 解析失败: {je}, reply: {reply[:500]}')
        return jsonify({'error': 'AI 返回格式解析失败，请重试'}), 502
    except Exception as e:
        logger.error(f'根因归类失败: {e}')
        return jsonify({'error': f'根因归类失败: {str(e)}'}), 502

# ==================== v7.0 智能修复建议增强 ====================


@login_required_or_guest
def api_cr_smart_fix_suggestions():
    """针对高风险模块或高频 Bug 类型生成具体修复建议"""
    ai_config = get_ai_config()
    if not ai_config.get('enabled'):
        return jsonify({'error': 'AI功能未配置，请在设置页面配置 API Key'}), 503
    data = request.get_json(silent=True) or {}
    target_type = data.get('target_type', 'module')  # module 或 bug_type
    target_name = data.get('target_name', '')
    issues = data.get('issues', [])
    module_stats = data.get('module_stats', {})

    if not issues:
        return jsonify({'error': '缺少问题数据'}), 400

    # 构建目标相关的 Bug 列表
    target_issues = []
    if target_type == 'module' and target_name:
        for issue in issues:
            mod = issue.get('module') or issue.get('模块') or ''
            if mod == target_name:
                target_issues.append(issue)
    else:
        target_issues = issues[:30]

    if not target_issues:
        return jsonify({'error': f'未找到 {target_name} 相关的 Bug'}), 404

    max_send = min(len(target_issues), 30)
    issues_text = ''
    for idx, issue in enumerate(target_issues[:max_send], 1):
        key = issue.get('key') or issue.get('id') or f'BUG-{idx}'
        summary = (issue.get('summary') or '')[:100]
        severity = issue.get('severity') or ''
        status = issue.get('status') or ''
        assignee = issue.get('assignee') or issue.get('研发') or ''
        issues_text += f"{idx}. [{key}] {summary} (严重度:{severity}, 状态:{status}, 研发:{assignee})\n"

    # 模块统计信息
    mod_info = ''
    if target_type == 'module' and target_name and isinstance(module_stats, dict):
        stats = module_stats.get(target_name, {})
        if stats:
            mod_info = f"\n模块统计：总数{stats.get('total',0)}，未解决{stats.get('unresolved',0)}，已解决{stats.get('resolved',0)}"

    prompt = f"""你是一位资深智能硬件研发技术专家。请针对以下{('模块「' + target_name + '」') if target_type == 'module' else '高频 Bug 类型'}生成具体、可执行的修复建议。

{mod_info}

## 相关 Bug 列表（共 {len(target_issues)} 条，展示前 {max_send} 条）：
{issues_text}

请以严格 JSON 格式返回，不要包含任何其他文字或 markdown 代码块标记。格式如下：
{{
  "summary": "对该模块/Bug类型问题的整体分析（2-3句话）",
  "suggestions": [
{{
  "title": "建议标题",
  "priority": "高",
  "estimated_time": "2-3人天",
  "resources": "需要的资源（如：后端研发1人、测试1人）",
  "solution": "具体的修复方案描述",
  "reference": "参考方案或技术要点"
}}
  ],
  "risk_assessment": "如果不修复的风险评估"
}}

要求：
1. priority 只能是"高"、"中"、"低"
2. estimated_time 给出具体的人天估算
3. solution 必须具体可执行，不要泛泛而谈
4. suggestions 数量 3-5 条，按 priority 降序
5. 必须是合法 JSON"""

    try:
        messages = [{'role': 'user', 'content': prompt}]
        reply = _call_ai(messages, max_tokens=2000, temperature=0.3, timeout=90, feature='cr_analysis')
        reply_clean = reply.strip()
        if reply_clean.startswith('```'):
            reply_clean = reply_clean.replace('```json', '').replace('```', '').strip()
        start = reply_clean.find('{')
        end = reply_clean.rfind('}')
        if start >= 0 and end > start:
            reply_clean = reply_clean[start:end + 1]
        result = json.loads(reply_clean)
        return jsonify({'status': 'success', 'data': result})
    except json.JSONDecodeError as je:
        logger.error(f'修复建议 JSON 解析失败: {je}, reply: {reply[:500]}')
        return jsonify({'error': 'AI 返回格式解析失败，请重试'}), 502
    except Exception as e:
        err_msg = str(e)
        logger.error(f'修复建议生成失败: {e}')
        if '401' in err_msg or '403' in err_msg:
            return jsonify({'error': 'AI API Key 认证失败（401），请在设置页面检查 API Key 是否正确配置'}), 401
        elif '429' in err_msg:
            return jsonify({'error': 'AI API 限流（429），请稍后重试'}), 429
        elif 'timeout' in err_msg.lower() or '超时' in err_msg:
            return jsonify({'error': 'AI 服务超时，请稍后重试'}), 504
        return jsonify({'error': f'修复建议生成失败: {err_msg}'}), 502


# ==================== v8.0 CR AI 增强 ====================


@login_required_or_guest
def api_cr_ai_predict():
    """AI 趋势预测：基于历史每日数据预测未来 Bug 趋势"""
    data = request.get_json(silent=True) or {}
    daily_data = data.get('daily_data', [])
    days_ahead = data.get('days_ahead', 7)

    if not daily_data:
        return jsonify({'error': '缺少每日趋势数据'}), 400

    try:
        result = cr_ai_enhancer.predict_bug_trend(daily_data, days_ahead)
        # 如果 AI 可用，添加解释
        ai_config = get_ai_config()
        if ai_config.get('enabled') and result.get('status') == 'success':
            try:
                service = get_ai_service()
                if service:
                    result['explanation'] = cr_ai_enhancer.explain_prediction(result, service)
            except Exception as e:
                logger.warning(f'预测解释失败: {e}')
        return jsonify(result)
    except Exception as e:
        logger.error(f'趋势预测失败: {e}')
        return jsonify({'error': f'预测失败: {str(e)}'}), 500


@login_required_or_guest
def api_cr_ai_enhanced_root_cause():
    """增强根因分析：多维度归因 + AI 深度分析"""
    ai_config = get_ai_config()
    if not ai_config.get('enabled'):
        return jsonify({'error': 'AI功能未配置'}), 503

    data = request.get_json(silent=True) or {}
    issues = data.get('issues', [])
    if not issues:
        return jsonify({'error': '缺少问题数据'}), 400

    try:
        service = get_ai_service()
        if not service:
            return jsonify({'error': 'AI 服务初始化失败'}), 503
        result = cr_ai_enhancer.enhanced_root_cause_analysis(issues, service)
        return jsonify(result)
    except Exception as e:
        logger.error(f'增强根因分析失败: {e}')
        return jsonify({'error': f'分析失败: {str(e)}'}), 500


@login_required_or_guest
def api_cr_ai_improvement_plan():
    """生成系统性改进计划"""
    ai_config = get_ai_config()
    if not ai_config.get('enabled'):
        return jsonify({'error': 'AI功能未配置'}), 503

    data = request.get_json(silent=True) or {}
    analysis_result = data.get('analysis_result')
    if not analysis_result:
        # 如果没有传入分析结果，尝试用 issues 重新分析
        issues = data.get('issues', [])
        if not issues:
            return jsonify({'error': '缺少分析结果或问题数据'}), 400
        try:
            service = get_ai_service()
            analysis_result = cr_ai_enhancer.enhanced_root_cause_analysis(issues, service)
        except Exception as e:
            return jsonify({'error': f'分析失败: {str(e)}'}), 500

    try:
        service = get_ai_service()
        if not service:
            return jsonify({'error': 'AI 服务初始化失败'}), 503
        result = cr_ai_enhancer.generate_improvement_plan(analysis_result, service)
        return jsonify(result)
    except Exception as e:
        logger.error(f'改进计划生成失败: {e}')
        return jsonify({'error': f'生成失败: {str(e)}'}), 500


@login_required_or_guest
def api_cr_ai_full_analysis():
    """一键 AI 全量分析：归因 + 预测 + 建议"""
    ai_config = get_ai_config()
    if not ai_config.get('enabled'):
        return jsonify({'error': 'AI功能未配置'}), 503

    data = request.get_json(silent=True) or {}
    issues = data.get('issues', [])
    daily_data = data.get('daily_data', [])

    if not issues:
        return jsonify({'error': '缺少问题数据'}), 400

    try:
        service = get_ai_service()
        if not service:
            return jsonify({'error': 'AI 服务初始化失败'}), 503
        result = cr_ai_enhancer.full_ai_analysis(issues, daily_data, service)
        return jsonify(result)
    except Exception as e:
        logger.error(f'全量分析失败: {e}')
        return jsonify({'error': f'分析失败: {str(e)}'}), 500


def _status_note_chart_path(user_id):
    # CR 趋势图固定存储路径（供牛马笔记一键复制图表）
    import os as _os
    assets_dir = _os.path.join(current_app.root_path, 'data', 'note_assets')
    _os.makedirs(assets_dir, exist_ok=True)
    return _os.path.join(assets_dir, f'cr_trend_{user_id}.png')


@login_required_or_guest
def api_cr_sync_status_note():
    # 逐模块生成 CR 项目状态总结(pass/fail + FAIL模块Top5)，同步到牛马笔记；可选附带趋势图
    import os as _os
    import base64 as _b64
    from flask import session
    from services.cr_status_summary import sync_to_notes
    data = request.get_json(silent=True) or {}
    issues = data.get('issues') or []
    if not issues:
        return jsonify({'status': 'error', 'error': '请先完成 CR 分析'}), 400
    project_name = (data.get('project_name') or 'Santos').strip() or 'Santos'
    date_str = (data.get('date') or '').strip() or None
    user_id = session.get('user_id') or 1
    chart_saved = False
    try:
        stats, note, created = sync_to_notes(
            issues, user_id, project_name=project_name, date_str=date_str
        )
        # 附带趋势图（前端 canvas dataURL）
        trend_image = data.get('trend_image') or ''
        if trend_image.startswith('data:image'):
            try:
                b64part = trend_image.split(',', 1)[1]
                raw = _b64.b64decode(b64part)
                with open(_status_note_chart_path(user_id), 'wb') as imgf:
                    imgf.write(raw)
                chart_saved = True
            except Exception as imge:
                logger.warning(f'保存CR趋势图失败: {imge}')
        return jsonify({
            'status': 'success',
            'created': created,
            'chart_saved': chart_saved,
            'message': (
                f"已{'创建' if created else '更新'}牛马笔记：{stats['fail']} 个 FAIL / "
                f"{stats['pass']} 个 PASS，未解决BC {stats['bc_unresolved']} 个"
                + ("（含趋势图）" if chart_saved else "")
            ),
            'stats': stats,
        })
    except Exception as e:
        logger.error(f'同步CR状态总结到笔记失败: {e}')
        return jsonify({'status': 'error', 'error': f'同步失败: {str(e)}'}), 500


@login_required_or_guest
def api_cr_status_note_chart():
    # 返回当前用户最近一次同步的 CR 趋势图 PNG
    import os as _os
    from flask import session, send_file
    user_id = session.get('user_id') or 1
    path = _status_note_chart_path(user_id)
    if not _os.path.exists(path):
        return jsonify({'status': 'error', 'error': '该笔记暂无关联趋势图'}), 404
    return send_file(path, mimetype='image/png', max_age=0)

# ==================== eDart / Jira REST 数据源 ====================


ROUTES = [
    ('/api/cr/root-cause-classify', 'api_cr_root_cause_classify', api_cr_root_cause_classify, ['POST']),
    ('/api/cr/smart-fix-suggestions', 'api_cr_smart_fix_suggestions', api_cr_smart_fix_suggestions, ['POST']),
    ('/api/cr/ai/predict', 'api_cr_ai_predict', api_cr_ai_predict, ['POST']),
    ('/api/cr/ai/enhanced-root-cause', 'api_cr_ai_enhanced_root_cause', api_cr_ai_enhanced_root_cause, ['POST']),
    ('/api/cr/ai/improvement-plan', 'api_cr_ai_improvement_plan', api_cr_ai_improvement_plan, ['POST']),
    ('/api/cr/ai/full-analysis', 'api_cr_ai_full_analysis', api_cr_ai_full_analysis, ['POST']),
    ('/api/cr/sync-status-note', 'api_cr_sync_status_note', api_cr_sync_status_note, ['POST']),
    ('/api/cr/status-note-chart', 'api_cr_status_note_chart', api_cr_status_note_chart, ['GET']),
]


def register(bp):
    """把本域路由注册到 blueprint（endpoint 保持原函数名，url_for 不受影响）。"""
    for rule, endpoint, view, methods in ROUTES:
        bp.add_url_rule(rule, endpoint, view, methods=methods)
