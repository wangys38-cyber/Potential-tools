# -*- coding: utf-8 -*-
"""项目状态助手路由 Blueprint。

- GET  /api/project/list              列出可访问项目（datalist 自动补全）
- POST /api/project/load              输入项目 -> 后台拉取+分析生成状态快照（轮询 /api/task-status）
- GET  /api/project/snapshot/<key>    读取已缓存快照
- POST /api/project/chat              基于快照多轮对话（SSE 流式）
"""
import os
import json
import time
import hashlib
import logging
import re
import queue
import threading
import traceback

from flask import Blueprint, request, jsonify, Response, current_app

from auth import login_required_or_guest, get_current_user
from routes.common import background_tasks, save_task_meta
from services import project_assistant as pa
from services import jira_client as jc
from services import cr_rca as rca
from services import mm_insights
from services.health_score import health_score as compute_health_score
from services.data_quality import check_snapshot

logger = logging.getLogger(__name__)


def create_project_blueprint():
    bp = Blueprint('project_assistant', __name__)

    # ---------------- 项目列表 ----------------
    @bp.route('/api/project/list', methods=['GET'])
    @login_required_or_guest
    def project_list():
        force = request.args.get('force', '0') == '1'
        try:
            projects = pa.list_projects(force=force)
            return jsonify({'status': 'success', 'data': projects})
        except jc.JiraError as e:
            return jsonify({'status': 'error', 'error': str(e)}), 200
        except Exception as e:
            logger.error('获取项目列表失败: %s', traceback.format_exc())
            return jsonify({'status': 'error',
                            'error': f'{type(e).__name__}: {e}'}), 200

    # ---------------- 风险决策卡：四问（最大风险 / 为什么 / 谁处理 / 是否影响交付） ----------------
    @bp.route('/api/project/risk-brief', methods=['GET'])
    @login_required_or_guest
    def project_risk_brief():
        """只读本地快照 + 台账，不请求 Jira、不调 LLM，几十毫秒返回。

        口径收敛在 services/risk_brief.build，日报与页面读同一份结论。
        """
        key = (request.args.get('project_key') or '').strip().upper()
        if not key:
            return jsonify({'status': 'error', 'error': '缺少 project_key'}), 200
        try:
            from services import risk_brief
            card = risk_brief.build(key)
            return jsonify({'status': 'success', 'data': card})
        except Exception as e:
            logger.error('风险决策卡失败: %s', traceback.format_exc())
            return jsonify({'status': 'error',
                            'error': f'{type(e).__name__}: {e}'}), 200

    # ---------------- 阶段门禁（Gate）：准入项 + 证据 + 签核 ----------------
    @bp.route('/api/project/gates', methods=['GET'])
    @login_required_or_guest
    def project_gates():
        """只读快照 + 依赖台账 + 签核记录，判断当前阶段能不能过。"""
        key = (request.args.get('project_key') or '').strip().upper()
        if not key:
            return jsonify({'status': 'error', 'error': '缺少 project_key'}), 200
        phase = (request.args.get('phase') or '').strip() or None
        try:
            from services import gates
            return jsonify({'status': 'success', 'data': gates.evaluate(key, phase=phase)})
        except Exception as e:
            logger.error('阶段门禁失败: %s', traceback.format_exc())
            return jsonify({'status': 'error',
                            'error': f'{type(e).__name__}: {e}'}), 200

    @bp.route('/api/project/gates/sign', methods=['POST'])
    @login_required_or_guest
    def project_gates_sign():
        """签核一项准入。met 必须带依据；waived 表示签字放行。"""
        body = request.get_json(silent=True) or {}
        key = (body.get('project_key') or '').strip().upper()
        phase = (body.get('phase') or '').strip()
        item_key = (body.get('item_key') or '').strip()
        if not (key and phase and item_key):
            return jsonify({'status': 'error',
                            'error': 'project_key / phase / item_key 必填'}), 200
        try:
            user = get_current_user() or {}
            signed_by = (user.get('name') or user.get('username')
                         or user.get('email') or '项目组')
        except Exception:
            signed_by = '项目组'
        try:
            from services import gates
            row = gates.sign(
                key, phase, item_key,
                status=body.get('status') or 'met',
                signed_by=signed_by,
                evidence_text=body.get('evidence_text') or '',
                evidence_ref=body.get('evidence_ref') or '',
                note=body.get('note') or '',
            )
            return jsonify({'status': 'success',
                            'data': {'signoff': row,
                                     'evaluate': gates.evaluate(key, phase=phase)}})
        except ValueError as e:
            return jsonify({'status': 'error', 'error': str(e)}), 200
        except Exception as e:
            logger.error('阶段门禁签核失败: %s', traceback.format_exc())
            return jsonify({'status': 'error',
                            'error': f'{type(e).__name__}: {e}'}), 200

    # ---------------- 转型成效：Outcome Before Activity ----------------
    @bp.route('/api/project/outcome', methods=['GET'])
    @login_required_or_guest
    def project_outcome():
        """按周汇总「AI 帮交付做了什么」：提前量、闭环率、替代工时、签核次数。"""
        key = (request.args.get('project_key') or '').strip().upper()
        try:
            weeks = int(request.args.get('weeks') or 8)
        except Exception:
            weeks = 8
        try:
            from services import outcome
            return jsonify({'status': 'success',
                            'data': outcome.weekly(key or None, weeks=weeks)})
        except Exception as e:
            logger.error('转型成效统计失败: %s', traceback.format_exc())
            return jsonify({'status': 'error',
                            'error': f'{type(e).__name__}: {e}'}), 200

    # ---------------- 已生成快照的项目概览（只读本地缓存，不访问 Jira） ----------------
    overview_cache = {'ts': 0.0, 'payload': None}

    @bp.route('/api/project/overview', methods=['GET'])
    @login_required_or_guest
    def project_overview():
        """列出 data/project_cache 下已生成快照的项目摘要。

        只读磁盘，不请求 Jira，毫秒级返回；供项目助手与多项目监控在
        用户尚未发起查询时展示真实状态，而不是一个空表单。
        """
        force = request.args.get('force') == '1'
        now = time.time()
        if not force and overview_cache['payload'] and now - overview_cache['ts'] < 30:
            return jsonify(overview_cache['payload'])

        # 口径收敛在 services/pa_snapshot.list_snapshot_summaries，
        # Agent 的 list_projects 工具读同一份，避免两处各算一遍健康分
        projects = pa.list_snapshot_summaries()

        # 多项目监控同时带出 EBL 续航：只读本地快照，未配置数据源的项目也会返回状态
        try:
            from services import ebl_data
            for item in projects:
                key = str(item.get('key') or '').strip().upper()
                if key:
                    item['ebl'] = ebl_data.summary_for(key)
        except Exception as e:
            logger.warning('多项目监控附加 EBL 数据失败: %s', e)

        # 组合视图增值字段：下一个 Gate / Checklist / 承诺（只读本地快照与台账）
        collisions = []
        try:
            from services import portfolio
            for item in projects:
                item.update(portfolio.extras(item.get('key')))
            rows = portfolio.build(projects)
            collisions = portfolio.collisions(rows)
            sev_by_key = {r['key']: r['severity'] for r in rows}
            score_by_key = {r['key']: r['health_score'] for r in rows}
            for item in projects:
                key = item.get('key') or ''
                item['severity'] = sev_by_key.get(key, '')
                item['health_score'] = score_by_key.get(key, item.get('health_score'))
        except Exception as e:
            logger.warning('组合字段计算失败（已降级）: %s', e)

        payload = {'status': 'success',
                   'data': {'projects': projects, 'count': len(projects),
                            'collisions': collisions}}
        overview_cache.update({'ts': now, 'payload': payload})
        return jsonify(payload)

    # ---------------- 值班台派生洞察：趋势预判 + 软件计划达成 ----------------
    @bp.route('/api/project/insights', methods=['GET'])
    @login_required_or_guest
    def project_insights():
        """趋势来自本地快照历史；计划来自当前用户在计划生成器里保存的项目计划。

        overview 是全局缓存，不能混入 per-user 的计划，因此单独返回。
        """
        try:
            summaries = pa.list_snapshot_summaries()
            trends = mm_insights.compute_trends(summaries)
            plans = {}
            coverage = None
            user = get_current_user()
            if user:
                try:
                    from routes.plans import list_plans
                    plans, coverage = mm_insights.build_plan_dashboard(
                        list_plans(user['id']), summaries)
                except Exception:
                    logger.warning('读取项目计划失败', exc_info=True)
            else:
                plans, coverage = mm_insights.build_plan_dashboard([], summaries)
            return jsonify({'status': 'success',
                            'data': {'trends': trends, 'plans': plans,
                                     'coverage': coverage,
                                     'plan_count': len(plans),
                                     'project_count': len(summaries)}})
        except Exception as e:
            logger.error('读取值班台洞察失败: %s', traceback.format_exc())
            return jsonify({'status': 'error', 'error': f'{type(e).__name__}: {e}'}), 200

    # ---------------- 行动台账（只读） ----------------
    @bp.route('/api/project/action-ledger', methods=['GET'])
    @login_required_or_guest
    def project_action_ledger():
        project_key = (request.args.get('project_key') or '').strip()
        if not project_key:
            return jsonify({'status': 'error', 'error': '缺少 project_key'}), 400
        try:
            from db import report_actions
            resolved = pa.resolve_project_context(project_key, explicit_key=project_key)
            key = resolved.get('key') or project_key.upper()
            data = report_actions.ledger_summary(key)
            # 承诺闭环：兑现率与升级清单（口径见 services/commitment.py）
            try:
                from services import commitment as commitment_svc
                data['commitment'] = commitment_svc.summary(key)
            except Exception:
                data['commitment'] = None
            data['project_key'] = key
            return jsonify({'status': 'success', 'data': data})
        except Exception as e:
            logger.error('读取行动台账失败: %s', traceback.format_exc())
            return jsonify({'status': 'error', 'error': f'{type(e).__name__}: {e}'}), 200

    # ---------------- 组合周报（只读快照，输出 markdown） ----------------
    @bp.route('/api/portfolio/weekly', methods=['GET'])
    @login_required_or_guest
    def portfolio_weekly():
        try:
            from services import portfolio
            projects = pa.list_snapshot_summaries()
            wanted = [p.strip().upper() for p in (request.args.get('projects') or '').split(',') if p.strip()]
            if wanted:
                projects = [p for p in projects if str(p.get('key') or '').upper() in wanted]
            for item in projects:
                item.update(portfolio.extras(item.get('key')))
            md = portfolio.weekly_markdown(projects)
            return jsonify({'status': 'success', 'data': {'markdown': md,
                                                          'count': len(projects)}})
        except Exception as e:
            logger.error('组合周报失败: %s', traceback.format_exc())
            return jsonify({'status': 'error', 'error': f'{type(e).__name__}: {e}'}), 200

    # ---------------- 外部依赖台账（人工维护，Gate 滑期的因果来源） ----------------
    @bp.route('/api/project/dependencies', methods=['GET'])
    @login_required_or_guest
    def project_dependencies():
        project_key = (request.args.get('project_key') or '').strip()
        if not project_key:
            return jsonify({'status': 'error', 'error': '缺少 project_key'}), 400
        try:
            from services import dependencies as dep_svc
            resolved = pa.resolve_project_context(project_key, explicit_key=project_key)
            key = resolved.get('key') or project_key.upper()
            summary = dep_svc.summary(key)
            summary['project_key'] = key
            return jsonify({'status': 'success', 'data': summary})
        except Exception as e:
            logger.error('读取外部依赖失败: %s', traceback.format_exc())
            return jsonify({'status': 'error', 'error': f'{type(e).__name__}: {e}'}), 200

    @bp.route('/api/project/dependencies', methods=['POST'])
    @login_required_or_guest
    def project_dependencies_save():
        payload = request.get_json(silent=True) or {}
        project_key = str(payload.get('project_key') or '').strip()
        if not project_key:
            return jsonify({'status': 'error', 'error': '缺少 project_key'}), 400
        try:
            from db import dependencies as db_dep
            row = db_dep.upsert(project_key, payload)
            return jsonify({'status': 'success', 'data': row})
        except Exception as e:
            logger.error('保存外部依赖失败: %s', traceback.format_exc())
            return jsonify({'status': 'error', 'error': f'{type(e).__name__}: {e}'}), 200

    @bp.route('/api/project/dependencies/<int:item_id>', methods=['DELETE'])
    @login_required_or_guest
    def project_dependencies_delete(item_id):
        try:
            from db import dependencies as db_dep
            project_key = (request.args.get('project_key') or '').strip() or None
            removed = db_dep.delete_item(item_id, project_key)
            return jsonify({'status': 'success', 'data': {'removed': removed}})
        except Exception as e:
            logger.error('删除外部依赖失败: %s', traceback.format_exc())
            return jsonify({'status': 'error', 'error': f'{type(e).__name__}: {e}'}), 200

    # ---------------- 加载 / 生成项目状态（后台任务） ----------------
    @bp.route('/api/project/load', methods=['POST'])
    @login_required_or_guest
    def project_load():
        data = request.get_json(silent=True) or {}
        project_text = (data.get('project') or data.get('project_key') or '').strip()
        force = bool(data.get('force'))
        if not project_text:
            return jsonify({'status': 'error', 'error': '请输入 Project Key 或项目名称'}), 400

        task_id = hashlib.md5(f'pa_{time.time()}'.encode()).hexdigest()[:16]
        task = {'status': 'processing', 'result': None, 'error': None,
                'created_at': time.time(), 'progress': 2,
                'progress_msg': '正在准备...'}
        background_tasks[task_id] = task
        save_task_meta(task_id, task)

        def _set(pct, msg):
            t = background_tasks.get(task_id)
            if t:
                t['progress'] = max(t.get('progress', 0), int(pct))
                t['progress_msg'] = msg
                save_task_meta(task_id, t)

        def _fail(msg):
            logger.error('项目状态生成失败: %s', msg)
            t = background_tasks.get(task_id)
            if t:
                t.update({'status': 'error', 'error': msg,
                          'completed_at': time.time()})
                save_task_meta(task_id, t)

        def _do():
            try:
                snap = pa.build_project_snapshot(project_text,
                                                 on_progress=_set, force=force)
                result = {
                    'project_key': snap['project_key'],
                    'project_name': snap.get('project_name', ''),
                    'total': snap.get('total'),
                    'stats': snap.get('stats'),
                    'generated_at': snap.get('generated_at'),
                    'cached': bool(snap.get('_cached', False)),
                }
                t = background_tasks.get(task_id)
                t.update({'status': 'done', 'result': result, 'progress': 100,
                          'progress_msg': '项目状态生成完成',
                          'completed_at': time.time()})
                save_task_meta(task_id, t)
            except jc.JiraError as e:
                _fail(str(e))
            except Exception as e:
                logger.error('项目状态任务异常: %s', traceback.format_exc())
                err_msg = str(e)
                # 优化超时错误提示
                if 'ReadTimeout' in err_msg or 'read timeout' in err_msg or 'ConnectTimeout' in err_msg or 'connect timeout' in err_msg:
                    _fail('连接 eDart/Jira 超时，服务器响应较慢。请检查网络连接，或稍后重试。如果项目数据量较大，可能需要更长时间，请耐心等待。')
                elif 'ConnectionResetError' in err_msg or '远程主机强迫关闭' in err_msg or 'Connection broken' in err_msg or 'ChunkedEncodingError' in err_msg:
                    _fail('eDart/Jira 服务器主动断开了连接，可能是单次请求数据量过大或服务器负载较高。请稍后重试，或尝试使用缓存数据。')
                elif 'ConnectionError' in err_msg or 'Failed to establish' in err_msg:
                    _fail('无法连接到 eDart/Jira 服务器，请检查网络连接和站点地址配置是否正确。')
                elif '401' in err_msg or 'Unauthorized' in err_msg or '403' in err_msg or 'Forbidden' in err_msg:
                    _fail('eDart/Jira 认证失败，请检查 Token 是否正确，或是否有权限访问该项目。')
                elif '404' in err_msg or 'Not Found' in err_msg:
                    _fail('未找到该项目或资源，请检查 Project Key 是否正确。')
                else:
                    _fail(f'请求失败：{err_msg}')

        threading.Thread(target=_do, daemon=True).start()
        return jsonify({'status': 'success', 'data': {'task_id': task_id}})

    # ---------------- 项目工作台聚合（v11.0） ----------------
    @bp.route('/api/project/<path:project_key>/workspace', methods=['GET'])
    @login_required_or_guest
    def project_workspace(project_key):
        """单个项目的只读工作台：项目头、健康、计划、Next 3、证据。

        只聚合已有快照/计划/行动台账，不在这里另算健康分或计划达成。
        """
        try:
            from services.project_workspace import build_workspace
            user = get_current_user()
            payload = build_workspace(project_key, user_id=user['id'] if user else None)
            if not payload:
                from services import pa_snapshot
                return jsonify({'status': 'error',
                                'error': '未找到项目 %s，请从项目列表选择' % project_key,
                                'projects': pa_snapshot.list_project_choices()}), 404
            return jsonify({'status': 'success', 'data': payload})
        except Exception as e:
            logger.error('读取项目工作台失败: %s', traceback.format_exc())
            return jsonify({'status': 'error', 'error': f'{type(e).__name__}: {e}'}), 200

    # ---------------- 读取快照 ----------------
    @bp.route('/api/project/snapshot/<path:project_key>', methods=['GET'])
    @login_required_or_guest
    def project_snapshot(project_key):
        snap = pa.load_snapshot(project_key)
        if not snap:
            return jsonify({'status': 'error',
                            'error': '该项目还没有生成状态，请先点击「生成项目状态」'}), 404
        snap.pop('_cached', None)
        snap['age_hours'] = pa.snapshot_age_hours(snap)
        return jsonify({'status': 'success', 'data': snap})

    # ---------------- 数据质量门（V12 P1-3） ----------------
    @bp.route('/api/report/quality', methods=['GET'])
    @login_required_or_guest
    def report_quality():
        """报告生成前的非阻断体检：新鲜度、口径勾稽、关键字段缺失率。"""
        project_key = (request.args.get('project_key') or '').strip()
        if not project_key:
            return jsonify({'status': 'error', 'error': '缺少 project_key'}), 400
        snap = pa.load_snapshot(project_key)
        if not snap:
            return jsonify({'status': 'error', 'error': '该项目还没有生成状态'}), 404
        return jsonify({'status': 'success', 'data': check_snapshot(snap)})

    # ---------------- 单个模块的未解决 CR 明细（模块榜抽屉） ----------------
    @bp.route('/api/project/module-crs/<path:project_key>', methods=['GET'])
    @login_required_or_guest
    def project_module_crs(project_key):
        """点模块名 -> 该模块未解决 CR 明细。

        scope=bc（默认，与模块榜同口径）| all（该模块全部未解决）。
        返回里带 eDART 单条链接与按模块的 JQL 深链，前端不自己拼 URL。
        """
        module = (request.args.get('module') or '').strip()
        scope = (request.args.get('scope') or 'bc').strip().lower()
        if scope not in ('bc', 'all'):
            return jsonify({'status': 'error', 'error': 'scope 只能是 bc 或 all'}), 400
        try:
            payload, err = pa.module_cr_rows(project_key, module, scope)
            if err:
                return jsonify({'status': 'error', 'error': err}), 404
            return jsonify({'status': 'success', 'data': payload})
        except Exception as e:
            logger.error('模块 CR 明细查询失败: %s', traceback.format_exc())
            return jsonify({'status': 'error',
                            'error': f'{type(e).__name__}: {e}'}), 200

    # ---------------- 多项目同时监控 ----------------
    @bp.route('/api/project/multi-monitor', methods=['POST'])
    @login_required_or_guest
    def multi_monitor():
        data = request.get_json(silent=True) or {}
        projects_text = (data.get('projects') or data.get('project_keys') or '').strip()
        force = bool(data.get('force'))

        if not projects_text:
            return jsonify({'status': 'error', 'error': '请输入至少一个 Project Key'}), 400

        # 解析多个项目Key（支持逗号、空格、分号分隔）
        project_keys = []
        for p in re.split(r'[,，;；\s]+', projects_text):
            p = p.strip()
            if p and p not in project_keys:
                project_keys.append(p)

        if not project_keys:
            return jsonify({'status': 'error', 'error': '未解析到有效的 Project Key'}), 400

        task_id = hashlib.md5(f'multi_{time.time()}'.encode()).hexdigest()[:16]
        task = {'status': 'processing', 'result': None, 'error': None,
                'created_at': time.time(), 'progress': 0,
                'progress_msg': f'正在加载 {len(project_keys)} 个项目...'}
        background_tasks[task_id] = task
        save_task_meta(task_id, task)

        def _set(pct, msg):
            t = background_tasks.get(task_id)
            if t:
                t['progress'] = max(t.get('progress', 0), int(pct))
                t['progress_msg'] = msg
                save_task_meta(task_id, t)

        def _fail(msg):
            t = background_tasks.get(task_id)
            if t:
                t.update({'status': 'error', 'error': msg, 'completed_at': time.time()})
                save_task_meta(task_id, t)

        def _do():
            try:
                results = []
                errors = []
                total = len(project_keys)
                completed = [0]
                lock = threading.Lock()

                def _load_one(proj_key):
                    try:
                        snap = pa.build_project_snapshot(proj_key, on_progress=lambda p, m: None, force=force)
                        stats = snap.get('stats', {})
                        total_count = snap.get('total', 0)
                        unresolved = stats.get('unresolved', 0)
                        # 修复字段名：使用正确的字段名
                        bc_count = stats.get('bc_unresolved', stats.get('bc_count', 0))
                        fail_modules = stats.get('fail', stats.get('fail_modules', 0))
                        pass_modules = stats.get('pass', stats.get('pass_modules', 0))
                        total_modules = fail_modules + pass_modules

                        # 健康分与 blocker 数统一走 services/health_score.py。
                        # 旧实现在 snap['crs'] 里数 blocker，而快照从来没有 crs 字段，
                        # blocker 恒为 0，同一项目在多项目监控页会比详情页高 15 分。
                        health_score, score_detail = compute_health_score(snap)
                        blocker_count = score_detail['blocker_count']
                        # 旧快照没有 unresolved_severity_counts，回退到 summary 的 critical 统计
                        sev_counts = snap.get('unresolved_severity_counts') or {}
                        if 'critical' in sev_counts:
                            critical_count = sev_counts.get('critical', 0)
                        else:
                            summ = snap.get('summary') or {}
                            critical_count = max(0, int(summ.get('critical_total', 0) or 0)
                                                 - int(summ.get('critical_resolved', 0) or 0))

                        # 健康状态
                        if health_score >= 80:
                            health_status = 'good'
                        elif health_score >= 60:
                            health_status = 'warning'
                        else:
                            health_status = 'danger'

                        result = {
                            'project_key': snap['project_key'],
                            'project_name': snap.get('project_name', ''),                            'total': total_count,
                            'unresolved': unresolved,
                            'resolved': total_count - unresolved,
                            'resolve_rate': round((total_count - unresolved) / total_count * 100, 1) if total_count > 0 else 0,
                            'bc_count': bc_count,
                            'blocker_count': blocker_count,
                            'critical_count': critical_count,
                            'fail_modules': fail_modules,
                            'pass_modules': pass_modules,
                            'total_modules': total_modules,
                            'pass_rate': round(pass_modules / total_modules * 100, 1) if total_modules > 0 else 0,
                            'health_score': health_score,
                            'health_status': health_status,
                            'generated_at': snap.get('generated_at'),
                            'cached': bool(snap.get('_cached', False)),
                        }
                        try:
                            from services import ebl_data as _ebl
                            result['ebl'] = _ebl.summary_for(snap['project_key'])
                        except Exception:
                            result['ebl'] = {}
                        with lock:
                            results.append(result)
                            completed[0] += 1
                            _set(int((completed[0] / total) * 90), f'已加载 [{completed[0]}/{total}] {proj_key}')
                    except Exception as e:
                        with lock:
                            errors.append({'project_key': proj_key, 'error': str(e)})
                            completed[0] += 1
                            _set(int((completed[0] / total) * 90), f'加载失败 [{completed[0]}/{total}] {proj_key}')
                        logger.error(f'多项目监控 - 加载 {proj_key} 失败: {e}')

                # 并发加载（最多5个线程）
                from concurrent.futures import ThreadPoolExecutor
                max_workers = min(5, total)
                with ThreadPoolExecutor(max_workers=max_workers) as executor:
                    futures = [executor.submit(_load_one, pk) for pk in project_keys]
                    for f in futures:
                        f.result()

                _set(95, '正在聚合数据...')

                # 聚合统计
                total_projects = len(results)
                total_cr = sum(r['total'] for r in results)
                total_unresolved = sum(r['unresolved'] for r in results)
                total_bc = sum(r['bc_count'] for r in results)
                total_blocker = sum(r['blocker_count'] for r in results)
                avg_health = round(sum(r['health_score'] for r in results) / total_projects, 1) if total_projects > 0 else 0

                # 按健康度排序（风险高的排前面）
                results.sort(key=lambda x: x['health_score'])

                # 风险项目
                danger_projects = [r for r in results if r['health_status'] == 'danger']
                warning_projects = [r for r in results if r['health_status'] == 'warning']
                good_projects = [r for r in results if r['health_status'] == 'good']

                result_data = {
                    'projects': results,
                    'errors': errors,
                    'summary': {
                        'total_projects': total_projects,
                        'success_count': len(results),
                        'fail_count': len(errors),
                        'total_cr': total_cr,
                        'total_unresolved': total_unresolved,
                        'total_bc': total_bc,
                        'total_blocker': total_blocker,
                        'avg_health': avg_health,
                        'danger_count': len(danger_projects),
                        'warning_count': len(warning_projects),
                        'good_count': len(good_projects),
                    }
                }

                t = background_tasks.get(task_id)
                t.update({'status': 'done', 'result': result_data, 'progress': 100,
                          'progress_msg': f'已加载 {len(results)}/{total_projects} 个项目',
                          'completed_at': time.time()})
                save_task_meta(task_id, t)

            except Exception as e:
                logger.error('多项目监控任务异常: %s', traceback.format_exc())
                _fail(f'请求失败：{str(e)}')

        threading.Thread(target=_do, daemon=True).start()
        return jsonify({'status': 'success', 'data': {'task_id': task_id}})

    # ---------------- CR 单根因分析（RCA） ----------------
    RCA_INTENT = re.compile(
        r'根因|日志|为什么|崩溃|重启|卡死|闪退|黑屏|无响应|不响应|死机|复位|重置|'
        r'分析|rca|crash|reboot|root ?cause|tombstone|trace|异常|起不来|打不开', re.I)

    def _bundle_meta(b):
        i = b['issue']
        ev = b.get('evidence') or {}
        return {
            'type': 'meta', 'issue_key': i.get('key'), 'summary': i.get('summary'),
            'status': i.get('status'), 'severity': i.get('severity'),
            'components': i.get('components'), 'assignee': i.get('assignee'),
            'url': i.get('url'), 'counts': ev.get('counts', {}),
            'boot_reasons': ev.get('boot_reasons', []),
            'report_meta': ev.get('report_meta', {}),
            'files': (ev.get('files') or [])[:50],
            'downloaded': [a.get('filename') for a in b.get('log_attachments', [])],
            'download_errors': b.get('download_errors', []),
            'embedded_logs': b.get('embedded_logs', []),
            'downloaded_kb': round(b.get('downloaded_bytes', 0) / 1024),
            'fetched_at': b.get('fetched_at'), 'cached': bool(b.get('_cached')),
        }

    def _rca_sse_response(issue_key, question, history, force=False):
        def sse(obj):
            return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"

        def generate():
            q = queue.Queue()

            def work():
                try:
                    def onp(stage, msg):
                        q.put(('progress', stage, msg))
                    bundle = rca.fetch_issue_bundle(
                        issue_key, on_progress=onp, force=bool(force))
                    q.put(('bundle', bundle))
                except Exception as e:
                    logger.error('RCA 拉取失败: %s', traceback.format_exc())
                    q.put(('error', f'{type(e).__name__}: {e}'))

            threading.Thread(target=work, daemon=True).start()
            bundle = None
            while True:
                item = q.get()
                if item[0] == 'progress':
                    yield sse({'type': 'progress', 'stage': item[1], 'message': item[2]})
                elif item[0] == 'error':
                    yield sse({'type': 'error', 'message': item[1]})
                    return
                else:
                    bundle = item[1]
                    break
            yield sse(_bundle_meta(bundle))
            got = False
            try:
                for text in rca.analyze_stream(bundle, history, question):
                    if text:
                        got = True
                        yield sse({'type': 'token', 'content': text})
                if not got:
                    yield sse({'type': 'token',
                               'content': '（模型未返回内容，请检查 AI 配置或稍后重试）'})
                yield sse({'type': 'done', 'issue_key': bundle['issue'].get('key')})
            except Exception as e:
                logger.error('RCA 分析失败: %s', traceback.format_exc())
                yield sse({'type': 'error', 'message': f'{type(e).__name__}: {e}'})

        return Response(generate(), mimetype='text/event-stream',
                        headers={'Cache-Control': 'no-cache, no-transform',
                                 'X-Accel-Buffering': 'no',
                                 'Connection': 'keep-alive'})

    @bp.route('/api/cr/rca/analyze', methods=['POST'])
    @login_required_or_guest
    def cr_rca_analyze():
        data = request.get_json(silent=True) or {}
        question = (data.get('question') or '').strip()
        history = data.get('history') or []
        force = bool(data.get('force'))
        raw_key = (data.get('issue_key') or '').strip()
        keys = rca.extract_issue_keys(raw_key) or rca.extract_issue_keys(question)
        if not keys:
            return jsonify({'status': 'error',
                            'error': '请提供有效的 CR 单号，如 EKSANTOS-9047'}), 400
        return _rca_sse_response(keys[0], question, history, force)

    @bp.route('/api/cr/rca/bundle/<path:issue_key>', methods=['GET'])
    @login_required_or_guest
    def cr_rca_bundle(issue_key):
        b = rca.load_cached_bundle(issue_key)
        if not b:
            return jsonify({'status': 'error',
                            'error': '该单尚未分析，暂无缓存证据'}), 404
        meta = _bundle_meta(b)
        meta['status_code'] = 'success'
        return jsonify({'status': 'success', 'data': meta})

    # ---------------- 多轮对话（SSE） ----------------
    @bp.route('/api/project/chat', methods=['POST'])
    @login_required_or_guest
    def project_chat():
        data = request.get_json(silent=True) or {}
        key = (data.get('project_key') or '').strip()
        question = (data.get('question') or '').strip()
        history = data.get('history') or []
        rca_keys = rca.extract_issue_keys(question or '')
        if rca_keys and RCA_INTENT.search(question or ''):
            return _rca_sse_response(rca_keys[0], question, history)
        if not key:
            return jsonify({'status': 'error', 'error': '缺少 project_key'}), 400
        if not question:
            return jsonify({'status': 'error', 'error': '问题不能为空'}), 400
        snap = pa.load_snapshot(key)
        if not snap:
            return jsonify({'status': 'error',
                            'error': '该项目还没有生成状态，请先生成'}), 404

        # v11.0：把工作台的计划 / Next 3 / 新鲜度带进只读问答，回答可直接引用证据。
        try:
            from services.project_workspace import build_ai_context, build_workspace
            user = get_current_user()
            workspace = build_workspace(key, user_id=user['id'] if user else None)
            if workspace:
                snap = dict(snap)
                snap['workspace_context'] = build_ai_context(workspace)
        except Exception:
            logger.warning('构造项目工作台问答上下文失败: %s', traceback.format_exc())

        def sse(obj):
            return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"

        def generate():
            try:
                got = False
                for text in pa.answer_stream(snap, history, question):
                    if text:
                        got = True
                        yield sse({'type': 'token', 'content': text})
                if not got:
                    yield sse({'type': 'token',
                               'content': '（模型未返回内容，请检查 AI 配置或稍后重试）'})
                yield sse({'type': 'done'})
            except Exception as e:
                logger.error('项目助手对话失败: %s', traceback.format_exc())
                yield sse({'type': 'error',
                           'message': f'{type(e).__name__}: {e}'})

        return Response(generate(), mimetype='text/event-stream',
                        headers={'Cache-Control': 'no-cache, no-transform',
                                 'X-Accel-Buffering': 'no',
                                 'Connection': 'keep-alive'})

    # ---------------- 自动刷新状态 ----------------
    @bp.route('/api/project/auto-refresh/status', methods=['GET'])
    @login_required_or_guest
    def auto_refresh_status():
        try:
            from services.pa_scheduler import get_status
            return jsonify({'status': 'success', 'data': get_status()})
        except Exception as e:
            return jsonify({'status': 'error', 'error': str(e)}), 500


    # ---------------- 生成项目日报 ----------------
    @bp.route('/api/project/daily-report', methods=['POST'])
    @login_required_or_guest
    def generate_daily_report():
        """生成项目日报并保存到牛马笔记"""
        data = request.get_json(silent=True) or {}
        project_key = (data.get('project') or data.get('project_key') or '').strip()
        reporter = (data.get('reporter') or '').strip()
        
        if not project_key:
            return jsonify({'status': 'error', 'error': '请输入 Project Key'}), 400
        
        try:
            # 获取用户ID
            user_id = 1
            try:
                from flask import session
                user_id = session.get('user_id', 1)
            except Exception:
                logger.debug("[silent] generate_daily_report 忽略异常", exc_info=True)
            
            note, err = pa.save_daily_report_to_notes(project_key, reporter, user_id)
            if err:
                return jsonify({'status': 'error', 'error': err}), 200
            
            return jsonify({
                'status': 'success',
                'data': {
                    'note_id': note.get('note_uid') if note else '',
                    'title': note.get('title') if note else '',
                    'message': '项目日报已生成并保存到牛马笔记'
                }
            })
        except Exception as e:
            logger.error('生成项目日报失败: %s', traceback.format_exc())
            return jsonify({'status': 'error', 'error': f'生成日报失败: {e}'}), 200

    @bp.route('/api/project/weekly-report', methods=['POST'])
    @login_required_or_guest
    def generate_weekly_report_api():
        data = request.get_json(silent=True) or {}
        project_key = (data.get('project') or data.get('project_key') or '').strip()
        reporter = (data.get('reporter') or '').strip()
        if not project_key:
            return jsonify({'status': 'error', 'error': '请输入 Project Key'}), 400
        try:
            user_id = 1
            try:
                from flask import session
                user_id = session.get('user_id', 1)
            except Exception:
                logger.debug("[silent] generate_weekly_report_api 忽略异常", exc_info=True)
            note, err = pa.save_weekly_report_to_notes(project_key, reporter, user_id)
            if err:
                return jsonify({'status': 'error', 'error': err}), 200
            return jsonify({
                'status': 'success',
                'data': {
                    'note_id': note.get('note_uid') if note else '',
                    'title': note.get('title') if note else '',
                    'message': '项目周报已生成并保存到牛马笔记'
                }
            })
        except Exception as e:
            logger.error('生成项目周报失败: %s', traceback.format_exc())
            return jsonify({'status': 'error', 'error': f'生成周报失败: {e}'}), 200

    @bp.route('/api/project/aging-analysis', methods=['POST'])
    @login_required_or_guest
    def aging_analysis_api():
        data = request.get_json(silent=True) or {}
        project_key = (data.get('project') or data.get('project_key') or '').strip()
        if not project_key:
            return jsonify({'status': 'error', 'error': '请输入 Project Key'}), 400
        try:
            result, err = pa.analyze_issue_aging(project_key)
            if err:
                return jsonify({'status': 'error', 'error': err}), 200
            return jsonify({'status': 'success', 'data': result})
        except Exception as e:
            logger.error('问题老化分析失败: %s', traceback.format_exc())
            return jsonify({'status': 'error', 'error': f'老化分析失败: {e}'}), 200

    # ==================== 开发阶段配置 ====================
    @bp.route('/api/project/dev-stage/<project_key>', methods=['GET'])
    @login_required_or_guest
    def get_dev_stage(project_key):
        """获取项目的开发阶段配置"""
        try:
            stage = pa.get_project_dev_stage(project_key)
            return jsonify({'status': 'success', 'data': {'stage': stage}})
        except Exception as e:
            logger.error('获取开发阶段失败: %s', traceback.format_exc())
            return jsonify({'status': 'error', 'error': str(e)}), 200

    @bp.route('/api/project/dev-stage', methods=['POST'])
    @login_required_or_guest
    def save_dev_stage():
        """保存项目的开发阶段配置"""
        data = request.get_json(silent=True) or {}
        project_key = (data.get('project') or data.get('project_key') or '').strip()
        stage = (data.get('stage') or '').strip()
        if not project_key:
            return jsonify({'status': 'error', 'error': '请输入 Project Key'}), 400
        if not stage:
            return jsonify({'status': 'error', 'error': '请选择开发阶段'}), 400
        try:
            pa.save_project_dev_stage(project_key, stage)
            return jsonify({'status': 'success', 'data': {'stage': stage, 'message': '开发阶段已保存'}})
        except Exception as e:
            logger.error('保存开发阶段失败: %s', traceback.format_exc())
            return jsonify({'status': 'error', 'error': str(e)}), 200

    @bp.route('/api/project/aging-report', methods=['POST'])
    @login_required_or_guest
    def aging_report_api():
        data = request.get_json(silent=True) or {}
        project_key = (data.get('project') or data.get('project_key') or '').strip()
        if not project_key:
            return jsonify({'status': 'error', 'error': '请输入 Project Key'}), 400
        try:
            report, err = pa.generate_aging_report(project_key)
            if err:
                return jsonify({'status': 'error', 'error': err}), 200
            return jsonify({'status': 'success', 'data': {'report': report}})
        except Exception as e:
            logger.error('生成老化报告失败: %s', traceback.format_exc())
            return jsonify({'status': 'error', 'error': f'生成报告失败: {e}'}), 200

    @bp.route('/api/project/cache-info', methods=['POST'])
    @login_required_or_guest
    def cache_info_api():
        data = request.get_json(silent=True) or {}
        project_key = (data.get('project') or data.get('project_key') or '').strip()
        if not project_key:
            return jsonify({'status': 'error', 'error': '请输入 Project Key'}), 400
        try:
            info = pa.get_cache_info(project_key)
            return jsonify({'status': 'success', 'data': info})
        except Exception as e:
            return jsonify({'status': 'error', 'error': str(e)}), 200

    @bp.route('/api/project/clear-cache', methods=['POST'])
    @login_required_or_guest
    def clear_cache_api():
        data = request.get_json(silent=True) or {}
        project_key = (data.get('project') or data.get('project_key') or '').strip()
        try:
            pa.clear_cache(project_key or None)
            return jsonify({'status': 'success', 'message': '缓存已清除'})
        except Exception as e:
            return jsonify({'status': 'error', 'error': str(e)}), 200

    @bp.route('/api/project/compare', methods=['POST'])
    @login_required_or_guest
    def compare_projects_api():
        data = request.get_json(silent=True) or {}
        project_keys = data.get('projects') or data.get('project_keys') or []
        if not project_keys or len(project_keys) < 2:
            return jsonify({'status': 'error', 'error': '请输入至少2个项目Key'}), 400
        try:
            results = pa.compare_projects(project_keys)
            return jsonify({'status': 'success', 'data': {'projects': results}})
        except Exception as e:
            logger.error('多项目对比失败: %s', traceback.format_exc())
            return jsonify({'status': 'error', 'error': f'对比失败: {e}'}), 200

    @bp.route('/api/project/alerts', methods=['POST'])
    @login_required_or_guest
    def project_alerts_api():
        data = request.get_json(silent=True) or {}
        project_key = (data.get('project') or data.get('project_key') or '').strip()
        if not project_key:
            return jsonify({'status': 'error', 'error': '请输入 Project Key'}), 400
        try:
            result = pa.check_project_alerts(project_key)
            return jsonify({'status': 'success', 'data': result})
        except Exception as e:
            logger.error('预警检查失败: %s', traceback.format_exc())
            return jsonify({'status': 'error', 'error': f'预警检查失败: {e}'}), 200

    @bp.route('/api/project/history', methods=['GET'])
    @login_required_or_guest
    def project_history_api():
        """快照历史列表（P3）：可用日期 + 每天的健康度。"""
        project_key = (request.args.get('project_key') or request.args.get('project') or '').strip()
        if not project_key:
            return jsonify({'status': 'error', 'error': '请输入 Project Key'}), 400
        try:
            from services import snapshot_history as sh
            from services.health_score import health_snapshot
            items = sh.list_history(project_key)
            for it in items:
                snap = sh.load_day(project_key, it['day']) or {}
                it['metrics'] = health_snapshot(snap) if snap else None
                it.pop('path', None)
            return jsonify({'status': 'success', 'data': {'project_key': project_key,
                                                          'retention_days': sh.RETENTION_DAYS,
                                                          'history': items}})
        except Exception as e:
            logger.error('历史快照查询失败: %s', traceback.format_exc())
            return jsonify({'status': 'error', 'error': f'历史查询失败: {e}'}), 200

    @bp.route('/api/project/history/day', methods=['GET'])
    @login_required_or_guest
    def project_history_day_api():
        """还原某天快照指标（验收：任取历史某天可还原当天指标与健康度）。"""
        project_key = (request.args.get('project_key') or '').strip()
        day = (request.args.get('day') or '').strip()
        if not project_key or not day:
            return jsonify({'status': 'error', 'error': '需要 project_key 与 day'}), 400
        try:
            from services import snapshot_history as sh
            from services.health_score import health_snapshot
            snap = sh.load_day(project_key, day)
            if not snap:
                return jsonify({'status': 'error', 'error': f'{project_key} 在 {day} 没有归档'}), 404
            return jsonify({'status': 'success', 'data': {
                'project_key': project_key, 'day': day,
                'generated_at': snap.get('generated_at', ''),
                'metrics': health_snapshot(snap),
            }})
        except Exception as e:
            logger.error('历史快照还原失败: %s', traceback.format_exc())
            return jsonify({'status': 'error', 'error': f'历史还原失败: {e}'}), 200

    @bp.route('/api/project/history/compare', methods=['GET'])
    @login_required_or_guest
    def project_history_compare_api():
        """当前 vs 上周同日对比（P3）。"""
        project_key = (request.args.get('project_key') or '').strip()
        day = (request.args.get('day') or '').strip() or None
        if not project_key:
            return jsonify({'status': 'error', 'error': '请输入 Project Key'}), 400
        try:
            from services import snapshot_history as sh
            result = sh.compare_with_last_week(project_key, today=day)
            return jsonify({'status': 'success', 'data': result})
        except Exception as e:
            logger.error('周对比失败: %s', traceback.format_exc())
            return jsonify({'status': 'error', 'error': f'周对比失败: {e}'}), 200

    return bp
