# -*- coding: utf-8 -*-
"""
Potential-tools 9.0 - Agent 工具注册
将平台内核心功能注册为 Agent 可调用的工具
"""
import logging
from services.agent_engine import Tool, tool_registry
from version import version_label

logger = logging.getLogger(__name__)


# ==================== 邮件 HTML 排版（黑白极简 · Outlook 桌面端可渲染） ====================
# 旧模板用紫色渐变页头 + 白色表头字：Outlook 桌面端（Word 渲染引擎）不支持 linear-gradient，
# 结果是页头一片空白、表格表头一行看不见字。这里改成「纯色深色页头 + 浅灰表头深色字」，
# 全部内联样式（转发不丢样式），去掉渐变与彩色点缀，只保留黑白灰。
_EMAIL_INLINE_STYLES = [
    ('h1', 'margin:0 0 16px; padding-bottom:14px; border-bottom:1px solid #e8e8ed; font-size:24px; line-height:1.3; font-weight:600; color:#1d1d1f;'),
    ('h2', 'margin:30px 0 12px; font-size:19px; line-height:1.35; font-weight:600; color:#1d1d1f;'),
    ('h3', 'margin:22px 0 8px; font-size:16px; line-height:1.4; font-weight:600; color:#1d1d1f;'),
    ('h4', 'margin:18px 0 6px; font-size:15px; line-height:1.45; font-weight:600; color:#1d1d1f;'),
    ('p', 'margin:0 0 12px; line-height:1.75; color:#3a3a3c;'),
    ('ul', 'margin:0 0 14px; padding-left:22px; line-height:1.7; color:#3a3a3c;'),
    ('ol', 'margin:0 0 14px; padding-left:22px; line-height:1.7; color:#3a3a3c;'),
    ('li', 'margin:4px 0; line-height:1.7; color:#3a3a3c;'),
    ('blockquote', 'margin:14px 0 18px; padding:12px 16px; border-left:3px solid #d2d2d7; background-color:#f5f5f7; color:#525252; font-size:14px; line-height:1.65;'),
    ('table', 'border-collapse:collapse; width:100%; margin:12px 0 22px; font-size:13px; line-height:1.55;'),
    ('th', 'background-color:#f5f5f7; color:#1d1d1f; font-weight:600; text-align:left; padding:8px 10px; border:1px solid #e8e8ed; font-size:12.5px; white-space:nowrap;'),
    ('td', 'padding:8px 10px; border:1px solid #e8e8ed; color:#3a3a3c; text-align:left; vertical-align:top;'),
    ('strong', 'color:#1d1d1f; font-weight:600;'),
    ('em', 'color:#3a3a3c; font-style:italic;'),
    ('code', 'background-color:#f0f0f3; padding:2px 5px; border-radius:4px; font-size:12.5px; color:#1d1d1f;'),
    ('pre', 'margin:12px 0 18px; padding:12px 14px; background-color:#f5f5f7; border:1px solid #e8e8ed; border-radius:8px; color:#1d1d1f; font-size:12.5px; line-height:1.6;'),
    ('hr', 'border:0; border-top:1px solid #e8e8ed; margin:22px 0;'),
    ('a', 'color:#1d1d1f; text-decoration:underline;'),
]


def _email_inline_css(html_body):
    """给没有 style 的标签补内联样式（已有 style 的不动；<th> 规则不会误伤 <thead>）"""
    import re as _re
    out = html_body or ''
    for tag, css in _EMAIL_INLINE_STYLES:
        pat = r'<%s(?=[\s>])(?![^>]*style)' % tag
        out = _re.sub(pat, '<%s style="%s"' % (tag, css), out)
    return out


def _email_kind_label(subject):
    """页头小标签：按主题判断邮件类型（项目计划 / 项目日报 / 项目周报 / 项目状态…）。"""
    s = str(subject or '')
    for kw, label in (('项目计划', '项目计划'), ('计划', '项目计划'), ('周报', '项目周报'),
                      ('日报', '项目日报'), ('摘要', '项目状态摘要'), ('状态', '项目状态报告')):
        if kw in s:
            return label
    return '项目通知'


def _email_project_title(ctx_data, body_md):
    """页头大标题：项目显示名（快照 → 正文「项目：xxx」→ 上下文项目 key）。"""
    snap = (ctx_data or {}).get('project_snapshot') or {}
    name = str(snap.get('project_name') or snap.get('name') or '').strip()
    if name:
        return name
    import re as _re
    m = _re.search(r'项目[：:]\s*([^\s（(]+)', body_md or '')
    if m:
        return m.group(1).strip()
    return str((ctx_data or {}).get('project_key') or '').strip()


def _render_agent_email_html(body_md, subject='', ctx_data=None):
    """智能体发信的邮件 HTML：Markdown 正文 + 黑白极简外框（内联样式，Outlook 桌面端可正常显示）。"""
    import html as _html_mod
    from datetime import datetime as _dt
    try:
        import markdown as _md_lib
        html_body = _md_lib.markdown(
            body_md or '', extensions=['tables', 'fenced_code', 'nl2br', 'extra', 'sane_lists'],
            output_format='html5')
    except Exception as exc:
        logger.debug('邮件正文 Markdown 转 HTML 失败，退回纯文本: %s', exc)
        html_body = '<p>%s</p>' % _html_mod.escape(body_md or '').replace('\n', '<br>')
    html_body = _email_inline_css(html_body)
    title = _html_mod.escape(_email_project_title(ctx_data, body_md) or 'Potential Tools')
    kind = _html_mod.escape(_email_kind_label(subject))
    date_text = _dt.now().strftime('%Y-%m-%d %H:%M')
    footer = f'此邮件由 Potential Tools {version_label()} · 智能体自动发送'
    return f'''<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0; padding:0; background-color:#f5f5f7;">
<div style="background-color:#f5f5f7; padding:24px 12px; font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,sans-serif;">
  <div style="max-width:820px; margin:0 auto; background-color:#ffffff; border:1px solid #e8e8ed; border-radius:12px; overflow:hidden;">
    <div style="background-color:#1d1d1f; padding:22px 32px 20px;">
      <div style="font-size:11px; letter-spacing:1.6px; color:#a1a1a6; margin:0 0 6px;">POTENTIAL TOOLS · {kind}</div>
      <div style="font-size:21px; font-weight:600; line-height:1.3; color:#ffffff; margin:0;">{title}</div>
      <div style="font-size:12px; color:#a1a1a6; margin-top:6px;">{date_text}</div>
    </div>
    <div style="padding:28px 32px 30px; color:#3a3a3c; font-size:15px; line-height:1.75;">
{html_body}
    </div>
    <div style="border-top:1px solid #e8e8ed; padding:14px 32px; color:#86868b; font-size:12px; line-height:1.6;">{footer}</div>
  </div>
</div>
</body></html>'''


def _module_failed(module):
    """模块是否 FAIL：快照用 fail 布尔判定，兼容旧结构的 status 文本。"""
    if isinstance(module, dict):
        if module.get('fail') is not None:
            return bool(module.get('fail'))
        return str(module.get('status') or '').upper() == 'FAIL'
    return False


def _sev_key(item):
    """问题严重度归一：blocker / critical / 其它。兼容 B、C 短码与大小写差异。"""
    raw = str((item or {}).get('sev') or (item or {}).get('severity') or '').strip().lower()
    if raw in ('b', 'blk', 'blocker'):
        return 'blocker'
    if raw in ('c', 'crt', 'critical'):
        return 'critical'
    return raw


def _normalize_cr_params(project_key, params):
    """eDart CR Checklist 项目（EKARCEAULT）建单参数规范化，防止建错类型/优先级。
    返回处理后的 params（原地修改并返回）。"""
    if (project_key or '').upper() != 'EKARCEAULT':
        return params
    params['issuetype'] = 'Check List'
    _prio = (params.get('priority') or '').strip().lower()
    _prio_map = {'blocker': '1', 'critical': '1', 'high': '2', 'major': '2',
                 'normal': '3', 'medium': '3', 'low': '4', 'minor': '4', 'trivial': '5'}
    if _prio.isdigit():
        params['priority'] = _prio
    elif _prio in _prio_map:
        params['priority'] = _prio_map[_prio]
    else:
        params['priority'] = '2'  # eDart High=2
    _mod = (params.get('module') or '').strip()
    if not _mod or _mod.lower().startswith('watch'):
        params['module'] = 'Watch - Requirements'
    # 影响版本固定 n/a；该项目无 Team Found/Product Affected 自定义字段，清空避免报错
    params['affects_version'] = 'n/a'
    params['team_found'] = ''
    params['product_affected'] = ''
    return params


def _parse_checklist_rows(text):
    """从识图文本里提取要建的 CR 行（summary 数组），去空去重保序"""
    if not text:
        return []
    rows = []
    try:
        import json as _json
        obj = _json.loads(text)
        def _find(v):
            if isinstance(v, dict):
                for k, x in v.items():
                    if str(k).lower() in ('summary', 'items', 'rows', 'checklist', 'check_list') and isinstance(x, list):
                        return [str(i).strip() for i in x if str(i).strip()]
                    r = _find(x)
                    if r:
                        return r
            return []
        rows = _find(obj)
    except Exception:
        rows = []
    if not rows:
        import re as _re
        m = _re.search(r'"summary"\s*:\s*\[(.*?)\]', text, _re.S)
        if m:
            arr = m.group(1)
            rows = [x.strip().strip('"\'') for x in _re.split(r'\s*,\s*', arr) if x.strip()]
    seen = set()
    out = []
    for r in rows:
        r = r.strip()
        if r and r not in seen:
            seen.add(r)
            out.append(r)
    return out


def _split_desc_str(s):
    """把一个可能是合并/带方括号引号包裹的 description 拆成数组；拆不出则整段作为单条"""
    s = (s or '').strip()
    if not s:
        return []
    import re as _re
    inner = s
    if inner.startswith('[') and inner.endswith(']'):
        inner = inner[1:-1].strip()
    # 以 "', '" 或 '", "' 这类引号+逗号作为分隔（容忍首项前无引号、末项括号收尾）
    parts = _re.split(r"'\s*,\s*'|\"\s*,\s*\"", inner)
    parts = [p.strip().strip("'\"[]").strip() for p in parts]
    parts = [p for p in parts if p]
    return parts if len(parts) > 1 else [s]


def _parse_checklist_descriptions(text):
    """从识图文本里提取 description 数组（与 summary 行按索引对应），尽力而为。
    兼容三种形态：description 为 JSON 数组；description 为带方括号/引号的合并字符串；
    识图把多行内容合并成一段时也能自动拆分回数组。"""
    if not text:
        return []
    try:
        import json as _json
        obj = _json.loads(text)
        def _find(v):
            if isinstance(v, dict):
                for k, x in v.items():
                    if str(k).lower() == 'description':
                        if isinstance(x, list):
                            return [str(i).strip() for i in x if str(i).strip()]
                        if isinstance(x, str) and x.strip():
                            return _split_desc_str(x)
                    r = _find(x)
                    if r:
                        return r
            return []
        return _find(obj)
    except Exception:
        return []


def _parse_pipe_table_rows(text):
    """从纯文本表格里取每行第一列作为标题（跳过表头/分隔线），用于没有 JSON 的表格文本。"""
    if not text or '|' not in text:
        return []
    rows = []
    seen = set()
    for line in str(text).splitlines():
        if '|' not in line:
            continue
        cells = [c.strip() for c in line.split('|')]
        cells = [c for c in cells if c]
        if not cells:
            continue
        first = cells[0]
        if not first or all(ch in '-: ' for ch in first):
            continue
        low = first.lower()
        if any(kw in low for kw in ('节点', '标题', 'summary', '描述', '序号', 'issue', 'id')):
            continue
        if first not in seen:
            seen.add(first)
            rows.append(first)
    return rows


def _extract_cr_rows(params, ctx):
    """解析要创建的 CR 行：优先 AI 给的 summary（list 或 string），否则从识别图片/表格提取"""
    s = params.get('summary')
    if isinstance(s, list):
        rows = [str(x).strip() for x in s if str(x).strip()]
        if rows:
            return rows
    if isinstance(s, str) and s.strip():
        return [s.strip()]
    image_text = str(ctx.data.get('image_text') or '')
    sheet_text = str(ctx.data.get('sheet_text') or '')
    return (_parse_checklist_rows(image_text)
            or _parse_checklist_rows(sheet_text)
            or _parse_pipe_table_rows(image_text)
            or _parse_pipe_table_rows(sheet_text))


def _existing_cr_summaries(client, project_key, issuetype):
    """查询目标项目现有同类型工单的标题集合，用于批量去重"""
    try:
        jql = 'project = %s AND issuetype = "%s"' % (project_key, issuetype)
        issues = client.search(jql, fields=['summary'], page_size=200)
        return {(i.get('fields') or {}).get('summary') or '' for i in issues}
    except Exception:
        return set()


def register_builtin_tools():
    """注册所有内置工具"""

    # ===== 项目助手工具 =====
    def _ensure_snapshot(ctx, params):
        """确保上下文中有项目快照；缺失时自动加载（含 EK 前缀处理）。返回快照或 None"""
        snap = ctx.data.get('project_snapshot')
        if snap:
            return snap
        try:
            from services.project_assistant import load_snapshot
        except Exception:
            return None
        project_key = (params or {}).get('project_key') or ctx.data.get('project_key')
        if not project_key:
            return None
        try:
            from services.pa_snapshot import resolve_project_context
            resolved = resolve_project_context(str(project_key), explicit_key=str(project_key))
            project_key = resolved.get('key') or str(project_key).strip().upper()
        except Exception:
            project_key = str(project_key).strip().upper()
        snap = load_snapshot(project_key)
        if not snap and not project_key.startswith('EK'):
            try_key = 'EK' + project_key
            snap = load_snapshot(try_key)
            if snap:
                project_key = try_key
        if snap:
            ctx.data['project_snapshot'] = snap
            ctx.data['project_key'] = project_key
        return snap

    def _query_project_status(params, ctx):
        """查询项目状态"""
        from services.project_assistant import load_snapshot
        project_key = params.get('project_key', '')
        if not project_key or project_key == 'AUTO_DETECT':
            # 从上下文中获取项目 key
            project_key = ctx.data.get('project_key', '')
        if not project_key:
            try:
                from services.pa_snapshot import list_project_choices
                candidates = list_project_choices()
            except Exception:
                candidates = []
            return {'error': '未指定项目。请先选择项目后再查询，不要默认使用 Santos。',
                    'candidates': candidates, 'available': True}
        snap = load_snapshot(project_key)
        # 如果快照不存在，尝试自动加 EK 前缀（用户常输入 SANTOS 而不是 EKSANTOS）
        if not snap and not project_key.startswith('EK'):
            try_key = 'EK' + project_key
            snap = load_snapshot(try_key)
            if snap:
                project_key = try_key
        if snap:
            ctx.data['project_snapshot'] = snap
            ctx.data['project_key'] = project_key
            # 快照统计数据在 snap['stats'] 中
            st = snap.get('stats', {}) or {}
            # 模块统计直接从 stats 读取
            fail_count = st.get('fail', 0)
            pass_count = st.get('pass', 0)
            bc_unresolved = st.get('bc_unresolved', 0)
            # 未解决 BC 列表
            unresolved_bc_list = snap.get('unresolved_bc', [])
            bc_count = len(unresolved_bc_list) if isinstance(unresolved_bc_list, list) else bc_unresolved
            # 估算风险等级（基于未解决BC数量，与报告生成逻辑一致）
            if bc_count >= 15:
                risk_level = 'High-risk'
            elif bc_count >= 5:
                risk_level = 'Mid-risk'
            else:
                risk_level = 'Low-risk'
            return {
                'project': snap.get('project_name') or snap.get('name') or project_key,
                'total_cr': st.get('total', 0),
                'unresolved': st.get('unresolved', 0),
                'unresolved_bc': bc_count,
                'fail_modules': fail_count,
                'pass_modules': pass_count,
                'risk_level': risk_level
            }
        return {'error': f'项目 {project_key} 的状态快照不存在，请先在「项目助手」页面同步该项目的CR数据'}

    tool_registry.register(Tool(
        name='query_project_status',
        description='查询单个项目的CR状态、未解决问题、模块风险等数据；必须先有明确的项目Key（如 EKSANTOS）。'
                    '只是要列出所有项目时不要用这个，改用 list_projects',
        parameters={
            'type': 'object',
            'properties': {
                'project_key': {'type': 'string', 'description': '项目Key，如 EKSANTOS'}
            },
            'required': ['project_key']
        },
        handler=_query_project_status,
        category='project'
    ))

    # ===== 确定性标签检索工具（杜绝 AI 用严重度统计冒充标签统计） =====
    def _search_by_label(params, ctx):
        from services.project_assistant import load_snapshot, get_label_index, \
            find_labels_in_question, close_labels, _norm_label_key
        snap = _ensure_snapshot(ctx, params)
        if not snap:
            return {'error': '请先查询项目状态（快照不存在）'}
        li = get_label_index(snap)
        if not li:
            return {'error': '快照没有标签数据，请先在项目助手页面同步项目'}
        label = (params.get('label') or '').strip()
        if label:
            # 精确匹配 → 归一化子串匹配 → 未命中给建议
            target = next((lb for lb in li if lb.lower() == label.lower()), None)
            if target is None:
                hits = find_labels_in_question(label, li)
                if len(hits) == 1:
                    target = hits[0]
                elif len(hits) > 1:
                    return {'found': True, 'multi_match': hits,
                            'labels': [{'label': lb, 'total': li[lb]['total'],
                                        'unresolved': li[lb]['unresolved']} for lb in hits]}
            if target is None:
                return {'found': False, 'requested': label,
                        'message': f'未找到标签「{label}」',
                        'suggestions': close_labels(label, li)}
            e = li[target]
            bc_list = snap.get('unresolved_bc', []) or []
            rnorm = _norm_label_key(target)
            hit_bc = [r for r in bc_list
                      if any(_norm_label_key(str(x)) == rnorm
                             for x in (r.get('labels', '') if isinstance(r.get('labels', ''), (list, tuple))
                                       else [r.get('labels', '')]) if str(x).strip())]
            from collections import Counter
            mods = dict(Counter(r.get('module') or '未知' for r in hit_bc).most_common())
            return {
                'found': True, 'label': target,
                'total': e['total'], 'unresolved': e['unresolved'],
                'bc_unresolved': e['bc_unresolved'],
                'unresolved_ids': e.get('unresolved_ids', []),
                'all_ids': e.get('ids', []),
                'module_distribution_unresolved_bc': mods,
            }
        # 未指定标签：列出全部（按总数排序）
        return {'labels': [{'label': lb, 'total': e['total'],
                            'unresolved': e['unresolved'], 'bc_unresolved': e['bc_unresolved']}
                           for lb, e in sorted(li.items(), key=lambda kv: -kv[1]['total'])]}

    tool_registry.register(Tool(
        name='search_by_label',
        description='按标签确定性检索项目问题（标签≠严重度，严禁用严重度统计代替）。'
                    '当用户询问"带XX标签/XX_blocker/打了XX标记"时，必须先调用本工具，'
                    '返回该标签下的问题总数/未解决数/BC数/ID清单/模块分布；标签不存在时如实返回未找到与建议。',
        parameters={
            'type': 'object',
            'properties': {
                'project_key': {'type': 'string', 'description': '项目Key，如 EKSANTOS（缺省取上下文）'},
                'label': {'type': 'string', 'description': '要检索的标签名，如 santos_CF_Blocker；不传则列出全部标签'}
            },
        },
        handler=_search_by_label,
        category='project'
    ))

    # ===== 生成报告工具 =====
    def _generate_report(params, ctx):
        """生成项目状态报告"""
        import traceback
        from services.project_assistant import generate_report_markdown
        snap = _ensure_snapshot(ctx, params)
        if not snap:
            return {'error': '请先查询项目状态'}
        try:
            report = generate_report_markdown(snap)
            ctx.data['last_report'] = report
            return {'format': 'markdown', 'length': len(report), 'report': report, 'preview': report[:500]}
        except Exception as e:
            err_detail = f'{type(e).__name__}: {e}\n{traceback.format_exc()}'
            try:
                with open(r'D:\Potential-tools\data\agent_error.log', 'a', encoding='utf-8') as f:
                    f.write(f'=== generate_report 错误 ===\n{err_detail}\n\n')
            except Exception as e:
                logger.debug('忽略异常: %s', e)
            return {'error': f'生成报告失败: {e}', 'detail': err_detail}

    tool_registry.register(Tool(
        name='generate_report',
        description='基于项目状态数据生成Markdown格式的状态报告',
        parameters={
            'type': 'object',
            'properties': {
                'format': {'type': 'string', 'enum': ['markdown', 'html'], 'default': 'markdown'}
            }
        },
        handler=_generate_report,
        category='project'
    ))

    # ===== 创建 CR 工具（外部写操作，执行前需确认） =====
    def _create_cr(params, ctx):
        """在 eDart/Jira 创建 CR 工单（外部写操作，执行前需用户确认）。
        支持按识别到的 Checklist 多行批量创建：每行一张，自动跳过已建同标题的 CR。"""
        from services.project_assistant import _client
        project_key = (params.get('project_key') or ctx.data.get('project_key') or '').strip()
        if not project_key:
            return {'error': '未指定项目，不能创建 CR。请先选择项目或显式提供 project_key。'}
        try:
            from services.pa_snapshot import resolve_project_context
            resolved = resolve_project_context(project_key, explicit_key=project_key)
            project_key = resolved.get('key') or project_key
        except Exception as e:
            logger.debug('忽略异常: %s', e)
        client, _cfg = _client()
        _normalize_cr_params(project_key, params)

        # ---- 解析要建的行（支持批量）----
        rows = _extract_cr_rows(params, ctx)
        if not rows:
            return {'error': '请提供 CR 标题（summary），例如：XXX 模块蓝牙偶发断连'}

        # 负责人 / 截止日：支持单值，也支持与行对齐的数组（一张 Checklist 里每行负责人不同）
        assignee_param = params.get('assignee')
        duedate_param = params.get('duedate')

        def _row_value(value, i):
            if isinstance(value, list):
                return str(value[i]).strip() if i < len(value) and value[i] is not None else ''
            return str(value or '').strip()

        def _norm_due(value):
            import re as _re
            s = str(value or '').strip()
            if not s:
                return ''
            m = _re.match(r'^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})', s)
            if not m:
                return ''
            return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"

        # 公共字段（EKARCEAULT 已被 _normalize_cr_params 规范化）
        module = (params.get('module') or '').strip()
        affects_version = (params.get('affects_version') or '').strip() or 'n/a'
        issuetype = (params.get('issuetype') or 'Bug')
        priority = (params.get('priority') or '')
        labels = params.get('labels') or None
        severity = (params.get('severity') or '')

        # ---- 去重：跳过已在项目建过同名 summary 的 CR ----
        existing = _existing_cr_summaries(client, project_key, issuetype)
        todo_idx = [i for i, r in enumerate(rows) if r not in existing]
        todo = [rows[i] for i in todo_idx]
        skipped = [r for r in rows if r in existing]
        if not todo:
            return {'created': False, 'count': 0, 'skipped': skipped,
                    'message': '所有行均已存在，无需重复创建'}

        # 描述必须按【原表行号】与 summary 行配对（不能用在去重后 todo 的下标，否则整段错位）。
        # 若识图/AI 把多行内容合并成一段 description，先拆成数组再按行号取。
        descs = _parse_checklist_descriptions(str(ctx.data.get('image_text') or ''))
        dparam = params.get('description')
        dlist = dparam if isinstance(dparam, list) else (_split_desc_str(dparam) if isinstance(dparam, str) and len(rows) > 1 else [])

        extra = {}
        if affects_version:
            extra['versions'] = [{'name': affects_version}]

        created_issues = []
        failed = []
        for i in todo_idx:
            s = rows[i]
            try:
                desc = ''
                for src in (dlist, descs):
                    if i < len(src) and str(src[i]).strip():
                        desc = str(src[i]).strip()
                        break
                if not desc and isinstance(dparam, str) and dparam.strip() and len(todo) == 1:
                    desc = dparam.strip()
                # 每行单独构造 extra_fields：负责人和截止日按原表行号取，
                # 不能挂在循环外，否则整批会串成同一个负责人
                row_extra = dict(extra)
                _assignee = _row_value(assignee_param, i)
                if _assignee:
                    row_extra['assignee'] = {'name': _assignee}
                _due = _norm_due(_row_value(duedate_param, i))
                if _due:
                    row_extra['duedate'] = _due
                created = client.create_issue(
                    project_key=project_key,
                    summary=s,
                    description=desc,
                    severity=severity,
                    module=module,
                    issuetype=issuetype,
                    labels=labels,
                    priority=priority,
                    extra_fields=row_extra,
                )
                if created.get('key'):
                    created_issues.append({'summary': s, 'issue_key': created.get('key')})
                else:
                    failed.append({'summary': s, 'error': '未返回工单 Key'})
            except Exception as e:
                _msg = str(e)
                if 'does not exist' in _msg and 'ser' in _msg:
                    _msg += '（负责人账号在 eDart 不存在，请核对 assignee）'
                failed.append({'summary': s, 'error': _msg})

        return {
            'created': bool(created_issues),
            'count': len(created_issues),
            'issues': created_issues,
            'skipped': skipped,
            'failed': failed,
            'project': project_key,
            'issuetype': issuetype,
            'priority': priority,
            'module': module,
        }

    tool_registry.register(Tool(
        name='create_cr',
        description='在 eDart/Jira 项目创建 CR 工单（外部写操作，执行前需用户确认）。必须显式提供 project_key 或当前项目上下文，不会默认 EKSANTOS。可一次按识别到的 Checklist 多行批量创建：summary 可为字符串或数组，每行创建一张，自动跳过已建同标题工单；assignee/duedate 同样支持数组，按行对齐给每行各自的负责人和截止日。',
        parameters={
            'type': 'object',
            'properties': {
                'summary': {'type': ['string', 'array'], 'items': {'type': 'string'}, 'description': 'CR 标题；可为单条字符串，或识别到的多行数组（批量建单）'},
                'description': {'type': 'string', 'description': 'CR 详细描述（可选；批量时缺省从图片描述数组按行配对）'},
                'project_key': {'type': 'string', 'description': '项目Key；未提供时使用当前项目上下文，缺失则拒绝创建'},
                'assignee': {'type': ['string', 'array'], 'items': {'type': 'string'},
                             'description': '负责人 eDart 账号（邮箱）；批量时可按行给数组，顺序与 summary 对齐，单值则整批同一个人'},
                'duedate': {'type': ['string', 'array'], 'items': {'type': 'string'},
                            'description': '截止日 YYYY-MM-DD；批量时可按行给数组，顺序与 summary 对齐，缺位留空'},
                'severity': {'type': 'string', 'description': '严重级别：Blocker/Critical/Major/Minor/Trivial（可选）'},
                'module': {'type': 'string', 'description': '所属模块（可选，写入组件）'},
                'product_affected': {'type': 'string', 'description': '受影响产品，默认 Santos'},
                'team_found': {'type': 'string', 'description': '发现团队(Team Found)，默认 System Validation Team'},
                'affects_version': {'type': 'string', 'description': '影响版本(Affects Version)，如 V1.101.17.3；缺省自动从项目最新CR拉取'},
                'issuetype': {'type': 'string', 'description': '工单类型，默认 Bug'},
                'priority': {'type': 'string', 'description': '优先级（可选）'},
                'labels': {'type': 'array', 'items': {'type': 'string'}, 'description': '标签（可选）'},
            },
            'required': ['summary'],
        },
        handler=_create_cr,
        category='project',
        requires_confirmation=True,
    ))

    # ===== 图片识别工具（识图，供 Agent 结合图片建 CR 等使用） =====
    def _analyze_image(params, ctx):
        """识别用户附带的图片，提取文字/报错/图表/流程为结构化文本；
        结果写入 ctx.data['image_text']，后续步骤可用 '@image' 占位符引用。"""
        import base64, os
        from services.ai.knowledge_base import analyze_image_with_ai
        ip = (params.get('image_path') or '').strip()
        if not ip or ip == '@attach':
            ip = ctx.data.get('image_path') or ''
        b64 = params.get('image_data') or ctx.data.get('image_data') or ''
        try:
            raw = None
            if b64:
                raw = base64.b64decode(b64)
            elif ip and os.path.isfile(ip):
                with open(ip, 'rb') as f:
                    raw = f.read()
            if raw is None:
                return {'error': '未找到图片：请先上传图片（image_data 或 image_path）'}
            fmt = (params.get('image_format') or '').strip().lstrip('.')
            if not fmt and ip:
                fmt = (os.path.splitext(ip)[1] or '.png').lstrip('.')
            text = analyze_image_with_ai(raw, fmt or 'png')
            ctx.data['image_text'] = text
            return {'recognized': text, 'image_text': text}
        except Exception as e:
            return {'error': f'图片识别失败: {e}'}

    tool_registry.register(Tool(
        name='analyze_image',
        description='识别用户上传的图片，提取其中文字/报错/图表/流程等内容为结构化文本；识别结果写入上下文，后续步骤可用 @image 引用',
        parameters={
            'type': 'object',
            'properties': {
                'image_path': {'type': 'string', 'description': '图片文件路径（上传后自动注入；可写 @attach 引用附件）'},
                'image_data': {'type': 'string', 'description': '图片 base64 数据（可选）'},
                'image_format': {'type': 'string', 'description': '图片格式，如 png/jpg（可选）'},
            },
            'required': [],
        },
        handler=_analyze_image,
        category='general',
        requires_confirmation=False,
    ))

    # ===== 发送邮件工具（需要确认） =====
    def _send_email(params, ctx):
        """发送邮件（使用SMTP配置）"""
        to = params.get('to', '')
        subject = params.get('subject', '')
        body = params.get('body', '')
        # 处理 AUTO_DETECT 占位符
        if not to or to == 'AUTO_DETECT':
            return {'error': '未指定收件人，请在任务中明确收件人姓名或邮箱'}
        # 语音 / 口语收件人（人名、同音字、我/自己）→ 邮件通讯录解析成真实邮箱地址
        from services import email_contacts as _ec
        _self_name = ''
        try:
            _uid = ctx.data.get('user_id')
            if _uid:
                from db import get_user_by_id
                _u = get_user_by_id(_uid) or {}
                _self_name = _u.get('name') or _u.get('username') or ''
        except Exception:
            _self_name = ''
        _resolved_emails, _recips, _resolve_err = _ec.resolve_to_emails(
            to, self_name=_self_name, self_email=_ec.self_email_hint())
        if _resolve_err:
            return {'error': _resolve_err}
        to = ', '.join(_resolved_emails)
        # 抄送：支持邮箱 / 通讯录姓名 / 「通讯录中的所有人」；自动抄送自己由发信层统一兜底
        _cc_emails, _cc_recips = [], []
        _cc_raw = params.get('cc')
        if isinstance(_cc_raw, (list, tuple)):
            _cc_raw = '、'.join(str(x).strip() for x in _cc_raw if str(x).strip())
        _cc_raw = str(_cc_raw or '').strip()
        if _cc_raw and _cc_raw != 'AUTO_DETECT':
            _cc_emails, _cc_recips, _cc_err = _ec.resolve_cc_emails(_cc_raw)
            if _cc_err:
                return {'error': _cc_err}
        _to_low = {e.lower() for e in _resolved_emails}
        _cc_seen, _cc_emails_eff, _cc_recips_eff = set(), [], []
        for _r in _cc_recips:
            _em = str(_r.get('email') or '').strip()
            _low = _em.lower()
            if not _em or _low in _cc_seen or _low in _to_low:
                continue
            _cc_seen.add(_low)
            _cc_emails_eff.append(_em)
            _cc_recips_eff.append(_r)
        _cc_emails = _cc_emails_eff
        _cc_recips = _cc_recips_eff
        # body 为 AUTO_DETECT 或空时，使用上下文中的报告
        if not body or body == 'AUTO_DETECT':
            body = ctx.data.get('last_report', '')
        if not body:
            body = '（无正文内容）'
        # subject 为 AUTO_DETECT 或空时，自动生成主题
        if not subject or subject == 'AUTO_DETECT':
            from datetime import datetime
            project_name = ''
            snap = ctx.data.get('project_snapshot')
            if snap:
                project_name = snap.get('project_name') or snap.get('name') or ''
            today = datetime.now().strftime('%Y-%m-%d')
            if project_name:
                subject = f'{project_name} 项目状态日报 - {today}'
            else:
                subject = f'项目状态日报 - {today}'
        try:
            import smtplib
            import ssl
            from email.mime.text import MIMEText
            from email.mime.multipart import MIMEMultipart
            from db import get_config
            # 从系统配置获取SMTP
            cfg = get_config('smtp_mail_config') or {}
            smtp_host = cfg.get('smtp_host', '')
            smtp_port = int(cfg.get('smtp_port', 587))
            username = cfg.get('username', '')
            # 密码是base64编码保存的，需要解码
            import base64
            password_encoded = cfg.get('password', '')
            password = ''
            if password_encoded:
                try:
                    password = base64.b64decode(password_encoded).decode('utf-8')
                except Exception:
                    password = password_encoded  # 如果解码失败，可能是明文密码
            use_tls = cfg.get('use_tls', True)
            from services import mail_transport
            can_outlook = mail_transport.outlook_ready()
            if not mail_transport.smtp_ready(cfg) and not can_outlook:
                return {'sent': False, 'error': '没有可用的发信通道：本机未检测到 Outlook，且 SMTP 未配置完整'}
            # 构建邮件（优化版：确保转发时格式稳定）
            import markdown as md_lib
            import re as _re_mail
            
            # 构建项目风险评估部分（基于项目快照数据）
            _risk_assessment_md = ''
            _snap = ctx.data.get('project_snapshot')
            if _snap:
                # 从项目快照中提取关键指标
                _total_cr = _snap.get('total_cr', 0) or _snap.get('cr_total', 0) or 0
                _open_cr = _snap.get('open_cr', 0) or _snap.get('unresolved_cr', 0) or 0
                _blocker_count = _snap.get('blocker_count', 0) or _snap.get('blocker', 0) or 0
                _critical_count = _snap.get('critical_count', 0) or _snap.get('critical', 0) or 0
                _fail_modules = _snap.get('fail_modules', 0) or _snap.get('fail_count', 0) or 0
                _pass_modules = _snap.get('pass_modules', 0) or _snap.get('pass_count', 0) or 0
                _total_modules = _fail_modules + _pass_modules
                
                # 风险等级判断逻辑
                _risk_level = '低'
                _risk_color = '#22c55e'
                _risk_desc = '项目整体健康，风险可控'
                _risk_factors = []
                
                # 判断依据1：Blocker数量
                if _blocker_count >= 5:
                    _risk_factors.append(f'存在 {_blocker_count} 个 Blocker 级缺陷，严重阻塞项目进度')
                elif _blocker_count >= 2:
                    _risk_factors.append(f'存在 {_blocker_count} 个 Blocker 级缺陷，需重点关注')
                elif _blocker_count > 0:
                    _risk_factors.append(f'存在 {_blocker_count} 个 Blocker 级缺陷，建议及时处理')
                
                # 判断依据2：Critical数量
                if _critical_count >= 10:
                    _risk_factors.append(f'存在 {_critical_count} 个 Critical 级缺陷，质量风险较高')
                elif _critical_count >= 5:
                    _risk_factors.append(f'存在 {_critical_count} 个 Critical 级缺陷，需持续跟踪')
                
                # 判断依据3：失败模块比例
                if _total_modules > 0:
                    _fail_rate = (_fail_modules / _total_modules) * 100
                    if _fail_rate >= 50:
                        _risk_factors.append(f'{_fail_modules}/{_total_modules} 个模块未通过（{_fail_rate:.0f}%），整体质量堪忧')
                    elif _fail_rate >= 30:
                        _risk_factors.append(f'{_fail_modules}/{_total_modules} 个模块未通过（{_fail_rate:.0f}%），存在一定质量风险')
                
                # 判断依据4：未解决CR占比
                if _total_cr > 0:
                    _open_rate = (_open_cr / _total_cr) * 100
                    if _open_rate >= 50:
                        _risk_factors.append(f'未解决 CR 占比 {_open_rate:.0f}%（{_open_cr}/{_total_cr}），修复压力较大')
                
                # 综合风险等级判断
                if _blocker_count >= 5 or _critical_count >= 10 or (_total_modules > 0 and _fail_modules / _total_modules >= 0.5):
                    _risk_level = '高'
                    _risk_color = '#ef4444'
                    _risk_desc = '项目存在严重风险，需立即采取措施'
                elif _blocker_count >= 2 or _critical_count >= 5 or (_total_modules > 0 and _fail_modules / _total_modules >= 0.3):
                    _risk_level = '中'
                    _risk_color = '#f59e0b'
                    _risk_desc = '项目存在一定风险，需重点关注并及时处理'
                
                # 构建风险评估Markdown
                if _risk_factors:
                    _risk_assessment_md = f'''
## 📊 项目风险综合评估

**风险等级：{_risk_level}** （{_risk_desc}）

### 风险判断依据

'''
                    for i, factor in enumerate(_risk_factors, 1):
                        _risk_assessment_md += f'{i}. {factor}\n'
                    
                    _risk_assessment_md += f'''
### 关键指标概览

| 指标 | 数值 | 状态 |
|------|------|------|
| Bug 总数 | {_total_cr} | - |
| 未解决 CR | {_open_cr} | {"⚠️ 偏高" if _total_cr > 0 and _open_cr / _total_cr >= 0.3 else "✅ 正常"} |
| Blocker 缺陷 | {_blocker_count} | {"🔴 严重" if _blocker_count >= 5 else "🟡 关注" if _blocker_count >= 2 else "✅ 正常"} |
| Critical 缺陷 | {_critical_count} | {"🔴 严重" if _critical_count >= 10 else "🟡 关注" if _critical_count >= 5 else "✅ 正常"} |
| 通过模块 | {_pass_modules}/{_total_modules} | {"✅ 良好" if _total_modules > 0 and _pass_modules / _total_modules >= 0.7 else "🟡 一般" if _total_modules > 0 and _pass_modules / _total_modules >= 0.5 else "🔴 较差"} |

### 综合评估与建议

'''
                    if _risk_level == '高':
                        _risk_assessment_md += '''- **立即行动**：优先解决所有 Blocker 级缺陷，确保关键路径畅通
- **资源倾斜**：增加测试和开发资源，集中处理高优先级问题
- **每日跟进**：建立每日风险跟进机制，及时同步进展和阻塞点
- **风险上报**：将高风险项上报至项目管理层，争取支持和资源
'''
                    elif _risk_level == '中':
                        _risk_assessment_md += '''- **重点关注**：持续跟踪 Blocker 和 Critical 级缺陷的修复进度
- **定期复盘**：每周进行质量复盘，识别趋势和潜在风险
- **优化流程**：分析问题根因，优化开发和测试流程，预防同类问题
- **资源协调**：根据模块风险情况，合理调配测试和开发资源
'''
                    else:
                        _risk_assessment_md += '''- **保持现状**：继续保持良好的质量管控流程
- **持续优化**：关注长尾问题，持续提升产品质量
- **经验沉淀**：总结优秀实践，形成可复用的质量保障机制
- **预防为主**：加强前期设计评审和代码审查，预防问题引入
'''
                    _risk_assessment_md += '\n---\n'
            
            # 将风险评估插入到报告内容之后（如果有风险评估）
            if _risk_assessment_md:
                body = body + '\n' + _risk_assessment_md
            
            # 正文 Markdown → 黑白极简邮件 HTML（内联样式，Outlook 桌面端可渲染；不再用渐变 / 彩色页头）
            html_content = _render_agent_email_html(body, subject=subject, ctx_data=ctx.data)
            # 使用 alternative 同时包含纯文本和HTML版本
            msg = MIMEMultipart('alternative')
            msg['From'] = username or (cfg.get('from_name') or 'Potential Tools')
            msg['To'] = to
            if _cc_emails:
                msg['Cc'] = ', '.join(_cc_emails)
            msg['Subject'] = subject or 'Potential Tools 通知'
            msg.attach(MIMEText(body, 'plain', 'utf-8'))
            msg.attach(MIMEText(html_content, 'html', 'utf-8'))
            # 统一通道：优先本机已登录的 Outlook，不可用时才用公共邮箱 SMTP 兜底
            _rcpts = [x.strip() for x in str(to).split(',') if x.strip()]
            for _em in _cc_emails:
                if _em.lower() not in {x.lower() for x in _rcpts}:
                    _rcpts.append(_em)
            _res = mail_transport.send_mail(msg, recipients=_rcpts, cfg=cfg)
            if _res['ok']:
                try:
                    _ec.record_usage_by_emails(_resolved_emails + _cc_emails)
                except Exception as _exc:
                    logger.debug('记录邮件通讯录使用次数失败: %s', _exc)
                _self_cc = str(_res.get('cc') or '')
                _cc_labels = [
                    ('%s（%s）' % (r.get('name') or '', r.get('email'))) if r.get('name') else str(r.get('email') or '')
                    for r in _cc_recips
                ]
                _cc_all = list(_cc_emails)
                if _self_cc and _self_cc.lower() not in {x.lower() for x in _cc_all} \
                        and _self_cc.lower() not in _to_low:
                    _cc_all.append(_self_cc)
                return {'sent': True, 'to': to,
                        'recipients': [{'name': r.get('name') or '', 'email': r.get('email') or ''} for r in _recips],
                        'cc': _self_cc,
                        'cc_all': ', '.join(_cc_all),
                        'cc_resolved': _cc_labels,
                        'cc_count': len(_cc_emails),
                        'subject': subject,
                        'channel': _res['channel'], 'message': _res.get('message', '')}
            return {'sent': False, 'error': _res['message']}
        except Exception as e:
            err_msg = str(e)
            # 友好的错误提示
            if 'WRONG_VERSION_NUMBER' in err_msg or 'wrong version' in err_msg.lower():
                err_msg = 'SSL/TLS版本不匹配，请检查SMTP端口（465用SSL，587用STARTTLS）和加密设置'
            elif 'authentication' in err_msg.lower() or '535' in err_msg:
                err_msg = '邮箱认证失败，请检查用户名和密码/授权码'
            elif 'timed out' in err_msg.lower() or 'timeout' in err_msg.lower():
                err_msg = '连接SMTP服务器超时，请检查服务器地址和端口'
            return {'sent': False, 'error': f'邮件发送失败: {err_msg}'}

    tool_registry.register(Tool(
        name='send_email',
        description='发送邮件给指定收件人（收件人可以是邮箱地址，也可以是邮件通讯录里的姓名/昵称，系统会自动查通讯录并支持同音字），支持抄送（cc 可填姓名/邮箱；填「通讯录中的所有人」或「所有人」会抄送通讯录全部联系人），支持发送状态报告。邮件一律通过本机已登录的 Outlook 发送（Outlook 没开会自动拉起），发送成功后请在回答里说明「已通过本机 Outlook 发送」',
        parameters={
            'type': 'object',
            'properties': {
                'to': {'type': 'string', 'description': '收件人：邮箱地址，或通讯录里的姓名/昵称（如「张伟」「我」）'},
                'cc': {'type': 'string', 'description': '抄送人（可选）：邮箱地址或通讯录姓名，多个用顿号/逗号分隔；填「通讯录中的所有人」或「所有人」表示抄送通讯录全部联系人'},
                'subject': {'type': 'string', 'description': '邮件主题'},
                'body': {'type': 'string', 'description': '邮件正文，默认为上次生成的报告'}
            },
            'required': ['to']
        },
        handler=_send_email,
        requires_confirmation=True,  # 发送邮件需要用户确认
        category='communication'
    ))

    # ===== 查邮件通讯录（只读） =====
    def _search_email_contacts(params, ctx):
        """按姓名 / 别名 / 拼音查邮件通讯录，返回匹配的邮箱地址。"""
        from services import email_contacts as _ec
        query = str(params.get('query') or '').strip()
        items = _ec.find_contacts(query, limit=8)
        return {
            'query': query,
            'count': len(items),
            'contacts': [{'name': c.get('name') or '', 'email': c.get('email') or '',
                          'aliases': list(c.get('aliases') or [])} for c in items],
        }

    tool_registry.register(Tool(
        name='search_email_contacts',
        description='按姓名 / 别名 / 拼音搜索本地邮件通讯录，返回匹配联系人的邮箱地址；用户用语音说的是人名而不是邮箱时，发邮件前先用它查邮箱',
        parameters={
            'type': 'object',
            'properties': {
                'query': {'type': 'string', 'description': '要查的姓名或昵称（可以是语音转写的同音字）'}
            },
            'required': ['query']
        },
        handler=_search_email_contacts,
        requires_confirmation=False,
        category='communication'
    ))

    # ===== 创建笔记工具 =====
    def _create_note(params, ctx):
        """创建牛马笔记"""
        title = params.get('title', '未命名笔记')
        content = params.get('content', '') or ctx.data.get('last_report', '')
        try:
            import uuid
            from db import notes as notes_db
            note_uid = params.get('note_uid') or str(uuid.uuid4())
            note = notes_db.create_note(
                user_id=1, note_uid=note_uid,
                title=title, content=content,
                category=params.get('category', 'AI生成'),
            )
            return {'created': True, 'id': note.get('note_uid'), 'title': title}
        except Exception as e:
            return {'created': False, 'error': str(e)}

    tool_registry.register(Tool(
        name='create_note',
        description='创建牛马笔记，可将项目状态报告同步到笔记',
        parameters={
            'type': 'object',
            'properties': {
                'title': {'type': 'string', 'description': '笔记标题'},
                'content': {'type': 'string', 'description': '笔记内容，默认为上次生成的报告'}
            }
        },
        handler=_create_note,
        category='notes'
    ))

    # ===== 知识库搜索工具 =====
    def _knowledge_search(params, ctx):
        """在知识库中搜索"""
        query = params.get('query', '')
        if not query:
            return {'error': '未指定搜索关键词'}
        try:
            from services.knowledge_base_service import search as _kb_search
            results = _kb_search(query, top_k=5)
            ctx.data['last_search_results'] = results
            return {'query': query, 'results_count': len(results), 'results': results[:3]}
        except Exception as e:
            return {'error': str(e)}

    tool_registry.register(Tool(
        name='knowledge_search',
        description='在智能知识库中搜索相关文档和信息',
        parameters={
            'type': 'object',
            'properties': {
                'query': {'type': 'string', 'description': '搜索关键词'}
            },
            'required': ['query']
        },
        handler=_knowledge_search,
        category='knowledge'
    ))

    # ===== 列出所有项目工具 =====
    def _list_projects(params, ctx):
        """列出所有已同步的项目"""
        try:
            from services.pa_snapshot import list_snapshot_summaries
            projects = list_snapshot_summaries()
            ctx.data['available_projects'] = projects
            rows = [{
                'key': p.get('key'),
                'name': p.get('name'),
                'health_score': p.get('health_score'),
                'total': p.get('total'),
                'unresolved': p.get('unresolved'),
                'bc_unresolved': p.get('bc_unresolved'),
                'fail_modules': p.get('fail_modules'),
                'age_hours': p.get('age_hours'),
            } for p in projects[:20]]
            return {'count': len(projects), 'projects': rows}
        except Exception as e:
            return {'error': str(e)}

    tool_registry.register(Tool(
        name='list_projects',
        description='列出所有已同步的项目及其健康分与未解决数量；不需要项目Key。'
                    '用户问「有哪些项目」「列出所有项目」「哪个项目最差」时用这个',
        parameters={
            'type': 'object',
            'properties': {}
        },
        handler=_list_projects,
        category='project'
    ))

    # ===== 查询模块健康度详情工具 =====
    def _query_module_status(params, ctx):
        """查询项目的模块健康度详情"""
        snap = _ensure_snapshot(ctx, params)
        if not snap:
            return {'error': '请先查询项目状态'}
        modules = snap.get('modules', [])
        if not modules:
            return {'error': '没有模块数据'}
        # 按状态筛选（模块的判定字段是 fail 布尔，兼容旧结构的 status 文本）
        status_filter = params.get('status', 'all')
        if status_filter == 'fail':
            filtered = [m for m in modules if _module_failed(m)]
        elif status_filter == 'pass':
            filtered = [m for m in modules if not _module_failed(m)]
        else:
            filtered = modules
        # 按未解决BC数量排序
        filtered.sort(key=lambda x: x.get('b', 0) + x.get('c', 0), reverse=True)
        fail_n = len([m for m in modules if _module_failed(m)])
        return {
            'total_modules': len(modules),
            'fail_count': fail_n,
            'pass_count': len(modules) - fail_n,
            'modules': filtered[:15]
        }

    tool_registry.register(Tool(
        name='query_module_status',
        description='查询项目的模块健康度详情，支持按状态筛选',
        parameters={
            'type': 'object',
            'properties': {
                'status': {'type': 'string', 'enum': ['all', 'fail', 'pass'], 'default': 'all', 'description': '筛选模块状态'}
            }
        },
        handler=_query_module_status,
        category='project'
    ))

    # ===== 查询未解决BC列表工具 =====
    def _query_unresolved_bc(params, ctx):
        """查询项目的未解决BC级CR单列表"""
        snap = _ensure_snapshot(ctx, params)
        if not snap:
            return {'error': '请先查询项目状态'}
        unresolved_bc = snap.get('unresolved_bc', [])
        if not unresolved_bc:
            # 尝试从modules中提取
            modules = snap.get('modules', [])
            for m in modules:
                top_list = m.get('top_list', [])
                unresolved_bc.extend(top_list)
        # 按优先级排序（严重度字段为 blocker/critical，兼容旧的 B/C 短码）
        severity = params.get('severity', 'all')
        if severity == 'blocker':
            filtered = [b for b in unresolved_bc if _sev_key(b) == 'blocker']
        elif severity == 'critical':
            filtered = [b for b in unresolved_bc if _sev_key(b) == 'critical']
        else:
            filtered = unresolved_bc
        return {
            'total': len(unresolved_bc),
            'blocker_count': len([b for b in unresolved_bc if _sev_key(b) == 'blocker']),
            'critical_count': len([b for b in unresolved_bc if _sev_key(b) == 'critical']),
            'items': filtered[:20]
        }

    tool_registry.register(Tool(
        name='query_unresolved_bc',
        description='查询项目的未解决BC级（Blocker/Critical）CR单列表',
        parameters={
            'type': 'object',
            'properties': {
                'severity': {'type': 'string', 'enum': ['all', 'blocker', 'critical'], 'default': 'all', 'description': '优先级筛选'}
            }
        },
        handler=_query_unresolved_bc,
        category='project'
    ))

    # ===== CR趋势分析工具 =====
    def _analyze_cr_trend(params, ctx):
        """分析CR趋势数据"""
        snap = _ensure_snapshot(ctx, params)
        if not snap:
            return {'error': '请先查询项目状态'}
        stats = snap.get('stats', {})
        daily = snap.get('daily_stats', []) or []
        if len(daily) < 2:
            return {'error': '没有趋势数据（每日快照不足）'}
        # 与项目助手趋势图口径一致：从当前未解决数倒推每天累计未解决
        n = len(daily)
        current_unresolved = stats.get('unresolved', 0)
        cum = [0] * n
        cum[n - 1] = current_unresolved
        for i in range(n - 2, -1, -1):
            cum[i] = max(0, cum[i + 1] - (daily[i + 1].get('new_count', 0) or 0)
                         + (daily[i + 1].get('resolved_count', 0) or 0))
        # 近7天 vs 前7天均值
        recent = cum[-7:]
        older = cum[-14:-7] if n >= 14 else cum[:7]
        recent_avg = sum(recent) / len(recent) if recent else 0
        older_avg = sum(older) / len(older) if older else 0
        trend_direction = '上升' if recent_avg > older_avg else '下降' if recent_avg < older_avg else '持平'
        change_pct = round((recent_avg - older_avg) / older_avg * 100, 1) if older_avg > 0 else 0
        recent_data = []
        for i in range(max(0, n - 7), n):
            recent_data.append({
                'date': daily[i].get('date', ''),
                'new': daily[i].get('new_count', 0),
                'resolved': daily[i].get('resolved_count', 0),
                'unresolved': cum[i],
            })
        return {
            # 与前端 formatCRTrend 读取的字段保持一致
            'trend': 'up' if trend_direction == '上升' else 'down' if trend_direction == '下降' else 'stable',
            'current': current_unresolved,
            'change_percent': change_pct,
            'avg_7d': round(recent_avg, 1),
            # 保留原有字段（兼容其他调用方）
            'current_unresolved': current_unresolved,
            'trend_direction': trend_direction,
            'change_pct': change_pct,
            '7day_avg': round(recent_avg, 1),
            'data_points': n,
            'recent_data': recent_data
        }


    tool_registry.register(Tool(
        name='analyze_cr_trend',
        description='分析CR数量的趋势变化，包括7天均值、趋势方向、变化百分比',
        parameters={
            'type': 'object',
            'properties': {}
        },
        handler=_analyze_cr_trend,
        category='analysis'
    ))

    # ===== 生成周报工具 =====
    def _generate_weekly_report(params, ctx):
        """生成项目周报"""
        snap = _ensure_snapshot(ctx, params)
        if not snap:
            return {'error': '请先查询项目状态'}
        try:
            from services.project_assistant import generate_weekly_report_markdown
            report = generate_weekly_report_markdown(snap)
            ctx.data['last_report'] = report
            return {'format': 'markdown', 'length': len(report), 'report': report, 'preview': report[:500]}
        except Exception as e:
            return {'error': f'生成周报失败: {e}'}

    tool_registry.register(Tool(
        name='generate_weekly_report',
        description='基于项目状态数据生成周报（包含本周回顾、风险项、下周计划）',
        parameters={
            'type': 'object',
            'properties': {}
        },
        handler=_generate_weekly_report,
        category='report'
    ))

    # ===== 发送飞书通知工具（需要确认） =====
    def _is_placeholder_webhook(url):
        """判断是否 AI 编造的占位 webhook（如 your_webhook_url）或非 https"""
        low = (url or '').lower()
        if not url.startswith('https://'):
            return True
        for bad in ('your_webhook', 'your_webhook_url', 'your-', 'your_', 'example', 'xxx', 'test_webhook'):
            if bad in low:
                return True
        return False

    def _get_account_feishu_webhook(ctx):
        """读取账号级配置的飞书机器人 webhook + 签名密钥（系统「设置-飞书推送」随账号保存）"""
        user_id = (ctx.data or {}).get('user_id', '')
        if not user_id:
            return '', ''
        try:
            from db import config as db_config
            w = db_config.get_feishu_webhook(user_id) or ''
            s = db_config.get_feishu_secret(user_id) or ''
            return w.strip(), s
        except Exception:
            return '', ''

    def _send_feishu_notification(params, ctx):
        """发送飞书通知：优先用传入 webhook_url，否则用账号配置的飞书机器人（设置-飞书推送）"""
        webhook_url = (params.get('webhook_url') or '').strip()
        secret = ''
        if _is_placeholder_webhook(webhook_url):
            # 未提供或占位符 -> 使用账号配置的飞书机器人
            webhook_url, secret = _get_account_feishu_webhook(ctx)
        if not webhook_url:
            return {'error': '未配置飞书机器人Webhook：请提供 webhook_url 参数，或在系统「设置-飞书推送」中填写飞书机器人地址（需 https:// 开头）'}
        if not webhook_url.startswith('https://'):
            return {'error': f'飞书Webhook地址无效（必须 https:// 开头，当前: {webhook_url[:40]}）'}
        title = params.get('title', '项目状态通知')
        content = params.get('content', '') or (ctx.data or {}).get('last_report', '')
        if not content:
            return {'error': '通知内容为空'}
        try:
            from feishu_push import send_feishu_card
            result = send_feishu_card(webhook_url, title, content, header_color='blue',
                                      secret=secret or None)
            if isinstance(result, dict) and result.get('ok'):
                return {'sent': True, 'response': result}
            return {'sent': False, 'error': (result.get('error', '推送失败') if isinstance(result, dict) else str(result))}
        except Exception as e:
            return {'sent': False, 'error': str(e)}

    tool_registry.register(Tool(
        name='send_feishu_notification',
        description='发送飞书机器人通知（未提供 webhook_url 时自动使用系统配置的飞书机器人），高风险操作需确认',
        parameters={
            'type': 'object',
            'properties': {
                'webhook_url': {'type': 'string', 'description': '飞书机器人Webhook地址（可选，缺省使用系统配置的飞书机器人）'},
                'title': {'type': 'string', 'description': '通知标题'},
                'content': {'type': 'string', 'description': '通知内容，默认为上次生成的报告'}
            }
        },
        handler=_send_feishu_notification,
        requires_confirmation=True,
        category='notification'
    ))

    # ===== 搜索笔记工具 =====
    def _search_notes(params, ctx):
        """搜索牛马笔记"""
        query = params.get('query', '')
        if not query:
            return {'error': '未指定搜索关键词'}
        try:
            from db import notes as notes_db
            q = (query or '').lower()
            results = []
            for n in notes_db.get_notes(1):
                hay = ((n.get('title', '') or '') + ' ' + (n.get('content', '') or '')).lower()
                if q in hay:
                    results.append({
                        'id': n.get('note_uid'),
                        'title': n.get('title', ''),
                        'content_preview': (n.get('content', '') or '')[:80],
                    })
            return {'query': query, 'count': len(results), 'results': results[:5]}
        except Exception as e:
            return {'error': str(e)}

    tool_registry.register(Tool(
        name='search_notes',
        description='在牛马笔记中搜索相关内容',
        parameters={
            'type': 'object',
            'properties': {
                'query': {'type': 'string', 'description': '搜索关键词'}
            },
            'required': ['query']
        },
        handler=_search_notes,
        category='notes'
    ))

    # ===== 获取系统状态工具 =====
    def _get_system_status(params, ctx):
        """获取系统运行状态"""
        try:
            import time
            import os
            status = {
                'timestamp': time.time(),
                'time_str': time.strftime('%Y-%m-%d %H:%M:%S'),
                'platform': os.name,
                'python_version': __import__('sys').version,
                'working_directory': os.getcwd()
            }
            # 尝试获取项目数量
            try:
                from services.project_assistant import list_snapshots
                projects = list_snapshots()
                status['synced_projects'] = len(projects)
            except Exception:
                logger.debug("[silent] _get_system_status 忽略异常", exc_info=True)
            return status
        except Exception as e:
            return {'error': str(e)}

    tool_registry.register(Tool(
        name='get_system_status',
        description='获取系统运行状态、时间、已同步项目数量等信息',
        parameters={
            'type': 'object',
            'properties': {}
        },
        handler=_get_system_status,
        category='system'
    ))

    # ===== 风险评估工具 =====
    def _assess_project_risk(params, ctx):
        """评估项目风险等级"""
        snap = _ensure_snapshot(ctx, params)
        if not snap:
            return {'error': '请先查询项目状态'}
        stats = snap.get('stats', {})
        modules = snap.get('modules', [])
        bc_count = stats.get('bc_unresolved', 0)
        fail_count = stats.get('fail', 0)
        total_modules = len(modules)
        fail_rate = fail_count / total_modules * 100 if total_modules > 0 else 0
        # 风险评分
        risk_score = 0
        risk_factors = []
        if bc_count >= 15:
            risk_score += 40
            risk_factors.append(f'未解决BC数量过多（{bc_count}个）')
        elif bc_count >= 5:
            risk_score += 20
            risk_factors.append(f'未解决BC数量较多（{bc_count}个）')
        if fail_rate >= 30:
            risk_score += 30
            risk_factors.append(f'FAIL模块比例过高（{fail_rate:.1f}%）')
        elif fail_rate >= 15:
            risk_score += 15
            risk_factors.append(f'FAIL模块比例较高（{fail_rate:.1f}%）')
        if stats.get('unresolved', 0) > 100:
            risk_score += 20
            risk_factors.append(f'未解决CR总数过多（{stats.get("unresolved", 0)}个）')
        elif stats.get('unresolved', 0) > 50:
            risk_score += 10
            risk_factors.append(f'未解决CR总数较多（{stats.get("unresolved", 0)}个）')
        # 风险等级
        if risk_score >= 60:
            risk_level = '高风险'
            recommendation = '建议立即召开风险评审会议，优先解决Blocker级问题'
        elif risk_score >= 30:
            risk_level = '中风险'
            recommendation = '建议关注高风险模块，制定问题解决计划'
        else:
            risk_level = '低风险'
            recommendation = '项目状态良好，继续保持常规监控'
        return {
            'risk_score': risk_score,
            'risk_level': risk_level,
            'risk_factors': risk_factors,
            'recommendation': recommendation,
            'bc_count': bc_count,
            'fail_count': fail_count,
            'fail_rate': round(fail_rate, 1),
            'unresolved_total': stats.get('unresolved', 0)
        }

    tool_registry.register(Tool(
        name='assess_project_risk',
        description='综合评估项目风险等级，包括风险评分、风险因素、改进建议',
        parameters={
            'type': 'object',
            'properties': {}
        },
        handler=_assess_project_risk,
        category='analysis'
    ))

    # ===== 计划生成 / 计划库（与 /plan-generator 同一份数据） =====
    def _create_plan(params, ctx):
        from routes.plans import parse_text, save_plan
        import re as _re
        uid = (ctx.data or {}).get('user_id')
        if not uid:
            return {'error': '未登录，无法写入计划库'}
        start_date = (params.get('start_date') or '').strip()
        name = (params.get('name') or '').strip()
        nodes = params.get('nodes') if isinstance(params.get('nodes'), list) else []
        # 模型偶尔会给出「节点 1 / 节点 2」这类占位节点，视为没有给出结构
        def _placeholder(n):
            return bool(_re.fullmatch(r'(节点|node|task)\s*\d*', str((n or {}).get('name') or '').strip(), _re.I))
        if nodes and all(_placeholder(n) for n in nodes):
            nodes = []
        text_in = (params.get('text') or '').strip()
        if not text_in:
            # 对话里附带的图片/表格内容会落在 ctx.data，作为兜底输入
            text_in = str((ctx.data or {}).get('sheet_text') or (ctx.data or {}).get('image_text') or '').strip()
        if not nodes and text_in:
            parsed_name, nodes = parse_text(text_in, start_date)
            if parsed_name and name in ('', 'AI 生成计划', 'AI生成计划', '未命名项目', '计划', '排期计划'):
                name = parsed_name
        elif nodes and text_in:
            # 模型给了节点骨架但漏了日期/负责人时，用原文兜底补齐（只填空，不覆盖）
            try:
                parsed_name, parsed_nodes = parse_text(text_in, start_date, use_llm=False)
            except TypeError:
                parsed_name, parsed_nodes = parse_text(text_in, start_date)
            if parsed_name and name in ('', 'AI 生成计划', 'AI生成计划', '未命名项目', '计划', '排期计划'):
                name = parsed_name
            by_name = {str(p.get('name') or '').strip().lower(): p for p in parsed_nodes}
            for n in nodes:
                p = by_name.get(str(n.get('name') or '').strip().lower())
                if not p:
                    continue
                for k in ('duration', 'date', 'owner', 'note'):
                    if not n.get(k) and p.get(k):
                        n[k] = p[k]
                if p.get('isMilestone'):
                    n['isMilestone'] = True
        if not nodes:
            return {'error': '没有可写入的节点：请给出节点列表，或提供一段可解析的计划文本/表格'}
        if len(nodes) > 200:
            nodes = nodes[:200]
        plan = save_plan(uid, {
            'projectName': name or 'AI 生成计划',
            'projectType': params.get('project_type') or '',
            'startDate': start_date or (nodes[0].get('date') or ''),
            'source': params.get('source') or 'agent',
            'nodes': nodes,
        })
        return {
            'plan_id': plan['id'],
            'name': plan['projectName'],
            'node_count': len(plan['nodes']),
            'start_date': plan['startDate'],
            'end_date': (plan['nodes'][-1] or {}).get('date'),
            'milestones': len([n for n in plan['nodes'] if n.get('isMilestone')]),
            'preview': [{'name': n['name'], 'date': n['date'], 'owner': n.get('owner') or ''} for n in plan['nodes'][:12]],
            'url': '/plan-generator',
            'message': f"已生成并保存计划「{plan['projectName']}」，共 {len(plan['nodes'])} 个节点，可到 /plan-generator 继续编辑或补明细",
        }

    tool_registry.register(Tool(
        name='create_plan',
        description='把排期信息生成一份项目计划并写入计划库（与 /plan-generator 页面同一份数据）。'
                    '适合「把这个排期/这张表/这段文字做成计划」这类请求。'
                    'nodes 必须逐条照抄真实节点名、工期、日期、负责人，禁止写成「节点 1/节点 2」这类占位名；'
                    '拿不到结构时把原文放进 text，由服务端解析。'
                    '一次任务只调用一次本工具，返回成功后不要重复调用。',
        parameters={
            'type': 'object',
            'properties': {
                'name': {'type': 'string', 'description': '计划名称，如「Santos MR1 软件计划」'},
                'project_type': {'type': 'string', 'description': '项目类型，可空，如 IOT-watch / TWS / AIW-PIN / AIW-Glasses'},
                'start_date': {'type': 'string', 'description': '首个节点日期 YYYY-MM-DD，可空'},
                'nodes': {
                    'type': 'array',
                    'description': '节点列表，按时间顺序；日期可空，空则按工期顺排',
                    'items': {
                        'type': 'object',
                        'properties': {
                            'name': {'type': 'string'},
                            'duration': {'type': 'number', 'description': '工期，单位周'},
                            'date': {'type': 'string'},
                            'owner': {'type': 'string'},
                            'note': {'type': 'string'},
                            'isMilestone': {'type': 'boolean'},
                        },
                        'required': ['name'],
                    },
                },
                'text': {'type': 'string', 'description': '原始排期文本（截图识别结果、表格粘贴内容等），没有 nodes 时由服务端解析'},
                'source': {'type': 'string', 'description': '来源标记：image / sheet / text / agent'},
            },
            'required': [],
        },
        handler=_create_plan,
        category='project'
    ))

    def _list_plans(params, ctx):
        from routes.plans import list_plans
        uid = (ctx.data or {}).get('user_id')
        if not uid:
            return {'error': '未登录，无法读取计划库'}
        plans = list_plans(uid, limit=int(params.get('limit') or 20))
        return {
            'count': len(plans),
            'plans': [{
                'plan_id': p['id'],
                'name': p['projectName'],
                'project_type': p['projectType'],
                'start_date': p['startDate'],
                'nodes': len(p['nodes']),
                'milestones': len([n for n in p['nodes'] if n.get('isMilestone')]),
                'updated': p['updatedAt'],
                'url': '/plan-generator',
            } for p in plans],
        }

    tool_registry.register(Tool(
        name='list_plans',
        description='列出当前用户计划库里的计划（名称/节点数/起始日期/更新时间）。问「我有哪些计划」「上周排的计划在哪」时用。',
        parameters={
            'type': 'object',
            'properties': {
                'limit': {'type': 'integer', 'description': '返回条数，默认 20'}
            }
        },
        handler=_list_plans,
        category='project'
    ))

    def _get_plan(params, ctx):
        """读取计划库里某份计划的完整内容（v13.3.42）：把「计划库」保存的排期整理成邮件/通知正文。"""
        import re
        import time
        from routes.plans import list_plans, get_plan
        uid = (ctx.data or {}).get('user_id')
        if not uid:
            return {'error': '未登录，无法读取计划库'}
        pid = str(params.get('plan_id') or '').strip()
        plan = get_plan(uid, pid) if pid else None
        if pid and not plan:
            return {'error': '计划库里没有 id=%s 的计划' % pid}
        if plan is None:
            plans = list_plans(uid, limit=100)          # 已按 updated_at 倒序：第一个就是最新的
            if not plans:
                return {'error': '计划库是空的，请先在「计划库」里创建计划'}
            kw = str(params.get('keyword') or '').strip().lower()
            key = str(params.get('project_key') or '').strip().upper()
            if kw and not key:
                # 关键词是项目名（如 Arceau Lite）时先归一成项目 key（EKARCEAULT）
                try:
                    from services import kb_agent
                    key = (kb_agent._intent_hint(kw).get('key') or '').upper()
                except Exception:
                    key = ''
                if not key and kw.upper().startswith('EK'):
                    key = kw.upper()
            if kw or key:
                kw_flat = kw.replace(' ', '')

                def _blob(p):
                    meta = p.get('meta') or {}
                    return ' '.join([str(p.get('projectName') or ''), str(p.get('projectType') or ''),
                                     str(meta.get('projectKey') or ''), str(meta.get('note') or '')]).lower()

                def _name_blob(p):
                    # 不含项目 key：按名称词筛计划时，别让 EKARCEAULT 里的 'arceau' 把所有 ARL 计划都算命中
                    meta = p.get('meta') or {}
                    return ' '.join([str(p.get('projectName') or ''), str(p.get('projectType') or ''),
                                     str(meta.get('note') or '')]).lower()

                # ① 关键词直接命中（计划名 / 项目 key / 备注）优先——「bring up」要能挑到 Bring up 计划
                matched = [p for p in plans
                           if kw and (kw in _blob(p) or (kw_flat and kw_flat in _blob(p).replace(' ', '')))]
                # ② 否则按项目 key 匹配（「Arceau Lite」先归一成 EKARCEAULT）
                if not matched and key:
                    base = [p for p in plans
                            if str((p.get('meta') or {}).get('projectKey') or '').upper() == key]
                    toks = [t for t in re.split(r'[\s/（()），,]+', kw) if len(t) >= 3] if kw else []
                    if toks and base:
                        sub = [p for p in base if any(t in _name_blob(p) for t in toks)]
                        if sub:
                            base = sub
                    matched = base
                if not matched:
                    return {'error': '计划库里没找到匹配「%s」的计划' % (kw or key),
                            'available': ['%s（%s）' % (p.get('projectName') or '',
                                                        (p.get('meta') or {}).get('projectKey') or '-')
                                          for p in plans[:10]]}
                plan = matched[0]          # list_plans 已按 updated_at 倒序 → 第一个就是最新的
            else:
                plan = plans[0]
        nodes = plan.get('nodes') or []
        meta = plan.get('meta') or {}
        dates = [str(n.get('date') or n.get('planDate') or '') for n in nodes
                 if (n.get('date') or n.get('planDate'))]
        upd = plan.get('updatedAt') or 0
        return {
            'plan_id': plan.get('id') or '',
            'name': plan.get('projectName') or '',
            'project_key': meta.get('projectKey') or '',
            'project_type': plan.get('projectType') or '',
            'start_date': plan.get('startDate') or (min(dates) if dates else ''),
            'end_date': max(dates) if dates else '',
            'updated_at': time.strftime('%Y-%m-%d %H:%M', time.localtime(upd)) if upd else '',
            'note': meta.get('note') or '',
            'node_count': len(nodes),
            'milestones': [{'name': n.get('name') or '',
                            'date': n.get('date') or n.get('planDate') or '',
                            'status': n.get('status') or ''}
                           for n in nodes if n.get('isMilestone')],
            'nodes': [{
                'index': n.get('index'),
                'name': n.get('name') or '',
                'category': n.get('category') or '',
                'date': n.get('date') or '',
                'plan_date': n.get('planDate') or '',
                'cwv_date': n.get('cwvDate') or '',
                'owner': n.get('owner') or '',
                'duration': n.get('duration') or 0,
                'is_milestone': bool(n.get('isMilestone')),
                'status': n.get('status') or '',
                'note': str(n.get('note') or '')[:120],
            } for n in nodes[:150]],
            'url': '/plan-generator',
        }

    tool_registry.register(Tool(
        name='get_plan',
        description='读取计划库里某份计划的完整节点（节点名/日期/负责人/里程碑/状态），与「计划库」同一份数据。'
                    '不传 plan_id 时按 keyword（项目名或计划名关键词，如 Arceau Lite / ARL / Feature Dev）或 project_key 找，'
                    '同项目有多份计划时返回最近更新的那份。把项目计划整理成邮件 / 通知发出前先调它。',
        parameters={
            'type': 'object',
            'properties': {
                'plan_id': {'type': 'string', 'description': '计划 id（已知时直接传）'},
                'keyword': {'type': 'string', 'description': '项目名或计划名关键词，如 Arceau Lite / ARL / Bring up'},
                'project_key': {'type': 'string', 'description': '项目 key，如 EKARCEAULT'},
            }
        },
        handler=_get_plan,
        category='project'
    ))

    logger.info(f"Agent内置工具注册完成，共 {len(tool_registry.list_tools())} 个工具")


# 自动注册
register_builtin_tools()
