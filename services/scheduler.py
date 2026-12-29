"""
V10.0 自动化定时任务调度器（P2 无人值守可靠性）
支持定时生成日报/周报、自动发送邮件
- 失败分类 + 指数退避重试（最多 2 次），配置/鉴权类错误不重试
- 日报/周报推送幂等（同一天同一通道不重复）
- 最终失败告警（飞书/邮件：错误摘要 + 最近成功时间 + 连续失败次数）
- 数据新鲜度门禁（快照超过 26h 先刷新，失败降级并在正文标注数据时间）
- 启动补发仍受 CATCHUP_GRACE_SECONDS 宽限窗口约束，不做全量补发
"""
import json
import logging
import os
import time
import threading
from datetime import datetime, timedelta

from services import scheduler_reliability as reliability

logger = logging.getLogger(__name__)

# 定时任务配置文件路径
SCHEDULER_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "scheduler")
os.makedirs(SCHEDULER_DIR, exist_ok=True)
TASKS_FILE = os.path.join(SCHEDULER_DIR, "tasks.json")
LOGS_FILE = os.path.join(SCHEDULER_DIR, "logs.json")
# 每期报告产物（邮件 HTML / 飞书文本）落盘，供“只补发通知、不重跑任务”使用
ARTIFACT_DIR = os.path.join(SCHEDULER_DIR, "artifacts")

# 任务类型
TASK_TYPE_DAILY_REPORT = "daily_report"
TASK_TYPE_WEEKLY_REPORT = "weekly_report"
TASK_TYPE_AGING_REPORT = "aging_report"
TASK_TYPE_ALERT_CHECK = "alert_check"
TASK_TYPE_DATA_REFRESH = "data_refresh"
# V9.3 新增任务类型
TASK_TYPE_CR_TIMEOUT = "cr_timeout_alert"          # CR超时提醒
TASK_TYPE_BLOCKER_ALERT = "blocker_alert"          # Blocker预警
TASK_TYPE_FAIL_MODULE = "fail_module_check"         # FAIL模块巡检
TASK_TYPE_MILESTONE = "milestone_tracking"         # 里程碑跟踪
TASK_TYPE_COMPETITOR = "competitor_analysis"       # 竞品分析
# V9.4 新增任务类型
TASK_TYPE_EXCEL_WEEKLY = "excel_weekly_report"     # Excel周报自动生成
# V10.0 新增任务类型
TASK_TYPE_WORKFLOW = "workflow_execution"           # 工作流执行
# EBL 数据同步
TASK_TYPE_EBL_SYNC = "ebl_sync"                     # 拉取指定项目的 EBL 数据
TASK_TYPE_MORNING_BRIEF = "morning_brief"           # 每日早报/会前简报（v13.7.0）
TASK_TYPE_TODAY_COCKPIT = "today_cockpit"           # 今日工作汇报（总控台一屏汇总，v13.11.0）
TASK_TYPE_MAIL_COMMAND = "mail_command_poll"        # 邮件即指令：扫收件箱 #指令 并回信（v13.7.0）


# 执行频率
FREQ_DAILY = "daily"
FREQ_WEEKLY = "weekly"
FREQ_HOURLY = "hourly"
FREQ_INTERVAL = "interval"

# 到点后的执行宽限窗口（秒）：只有在计划时间后该窗口内才执行。
# 超过窗口仍未执行，说明服务器刚启动或长时间关停，视为错过本次计划，
# 不自动补发（避免"服务器一打开就发送"），直接推进到下一个周期。
# 错过的这份由用户在界面上手动补发。
CATCHUP_GRACE_SECONDS = 180

# 数据新鲜度门禁（小时）：日报/周报生成前，快照年龄超过该值就先强制刷新一次。
# 取 26 小时：覆盖"每天 07:00 生成、快照每日刷新一次"的节奏，
# 又不会因为一次刷新失败就把日报彻底卡死。
SNAPSHOT_MAX_AGE_HOURS = 26


def _dns_ready(host, port=None):
    """DNS 是否能解析 host。开机后网络未就绪时 getaddrinfo 会直接失败。"""
    import socket
    if not host:
        return False
    try:
        socket.getaddrinfo(host, port or 0, proto=socket.IPPROTO_TCP)
        return True
    except Exception:
        return False


def _wait_dns(host, wait_seconds=45, step=5):
    """等到 host 可解析为止，最多等 wait_seconds；返回是否可解析。

    定时任务常在开机后几分钟内触发，那时网卡/DNS 还没起来，
    直接发送会拿到 [Errno 11001] getaddrinfo failed。先等一下比直接失败划算。
    """
    if _dns_ready(host):
        return True
    waited = 0
    while waited < wait_seconds:
        time.sleep(step)
        waited += step
        if _dns_ready(host):
            print(f"[Scheduler] 网络恢复（等待 {waited}s 后 {host} 可解析）")
            return True
    return False


# 投递重试：DNS/连接类瞬时错误最多再试 2 次
DELIVERY_ATTEMPTS = 3
DELIVERY_RETRY_DELAYS = (8, 20)
TRANSIENT_HINTS = (
    'getaddrinfo', '11001', 'gaierror', 'name or service not known',
    'timed out', 'timeout', '超时', 'connection', 'temporarily',
    'network', 'unreachable', 'reset by peer',
)


def _is_transient(err_text):
    low = str(err_text or '').lower()
    return any(h in low for h in TRANSIENT_HINTS)


def _send_scheduler_email(to_emails, subject, html_content, inline_images=None, cc_emails=None):
    """发送定时任务邮件（使用系统SMTP配置）。

    inline_images: [(content_id, bytes, subtype)]，用于把折线图以 CID 内嵌，
    避免 Outlook 桌面端不渲染内联 SVG。
    cc_emails: 可选抄送列表；v13.12.2 起用于「把日报发给丰华并抄送通讯录所有人」等临时发信。
    配置缺失/鉴权失败立即返回；DNS、连接、超时类错误自动重试。
    """
    try:
        import sys
        import os
        import base64
        # 添加项目根目录到路径
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        from db.config import get_config

        # 获取SMTP配置
        cfg = get_config('smtp_mail_config') or {}
        smtp_host = cfg.get('smtp_host', '')
        smtp_port = int(cfg.get('smtp_port', 587))
        username = cfg.get('username', '')
        # 密码是base64编码的，需要解码
        password = base64.b64decode(cfg.get('password', '')).decode('utf-8') if cfg.get('password') else ''
        use_tls = cfg.get('use_tls', True)
        from_name = cfg.get('from_name', 'Potential Tools') or 'Potential Tools'

        from services import mail_transport
        if not mail_transport.outlook_ready():
            return False, "本机未检测到经典 Outlook（邮件只走本机 Outlook），请先安装并登录 Outlook"

        import smtplib
        import ssl
        from email.mime.text import MIMEText
        from email.mime.image import MIMEImage
        from email.mime.multipart import MIMEMultipart
        from email.utils import formataddr
        from email.header import Header
        
        # 构建邮件
        html_part = MIMEText(html_content, 'html', 'utf-8')
        if inline_images:
            # 标准结构：alternative(plain, related(html + 内嵌图片))。
            # related 的根必须是 HTML，不能让客户端把 alternative 当根后找不到 CID 资源。
            related = MIMEMultipart('related')
            related.attach(html_part)
            for content_id, data, subtype in inline_images:
                image = MIMEImage(data, _subtype=subtype)
                image.add_header('Content-ID', f'<{content_id}>')
                image.add_header('Content-Disposition', 'inline', filename=f'{content_id}.{subtype}')
                image.add_header('X-Attachment-Id', content_id)
                related.attach(image)
            msg = MIMEMultipart('alternative')
            msg.attach(MIMEText('请使用支持 HTML 的邮件客户端查看本报告。', 'plain', 'utf-8'))
            msg.attach(related)
        else:
            msg = MIMEMultipart('alternative')
            msg.attach(html_part)
        msg['Subject'] = Header(subject, 'utf-8')
        msg['From'] = formataddr((str(Header(from_name, 'utf-8')), username)) if username else from_name
        msg['To'] = ', '.join(to_emails) if isinstance(to_emails, list) else to_emails
        _cc_list = []
        for _em in (cc_emails or []):
            _s = str(_em or '').strip()
            if _s and _s.lower() not in {x.lower() for x in _cc_list}:
                _cc_list.append(_s)
        if _cc_list:
            msg['Cc'] = ', '.join(_cc_list)
        recipients = list(to_emails) if isinstance(to_emails, list) else [to_emails]
        for _em in _cc_list:
            if _em.lower() not in {str(x).lower() for x in recipients}:
                recipients.append(_em)

        # 唯一通道：本机已登录的 Outlook（所有邮件入口统一走 mail_transport）
        outlook_err = ""
        ok, omsg = mail_transport.send_via_outlook(msg, cfg)
        if ok:
            return True, omsg
        outlook_err = omsg
        logger.warning('本机 Outlook 发送失败: %s', omsg)
        return False, f"邮件发送失败: 本机 Outlook 未发出（{outlook_err}）"
    except Exception as e:
        return False, f"邮件发送失败: {str(e)}"


def _project_display_name(project_key):
    """对外展示用项目名：优先快照里的 project_name（如 EKSANTOS → Santos），拿不到再退回 Key。"""
    key = (project_key or '').strip()
    if not key:
        return ''
    try:
        from services import project_assistant as pa
        snap = pa.load_snapshot(key)
        name = ((snap or {}).get('project_name') or '').strip()
        if name:
            return name
    except Exception:
        logger.debug("读取项目显示名失败，退回 key=%s", key, exc_info=True)
    return key


def _tag_action_table(html_body):
    """给行动表加 class，供邮件移动端隐藏次要列；其他表不受影响。"""
    import re
    def _one(m):
        block = m.group(0)
        if ('后续行动' in block) or ('Follow-up Action' in block):
            return block.replace('<table', '<table class="action-table"', 1)
        return block
    return re.sub(r'<table.*?</table>', _one, html_body or '', flags=re.S)


FEISHU_TEXT_LIMIT = 18000


def _report_md_to_feishu_text(md, limit=FEISHU_TEXT_LIMIT):
    """把日报/周报 Markdown 转成飞书纯文本，内容与邮件正文保持一致。

    飞书机器人 text 消息不渲染 Markdown，也不支持表格，因此这里把标题符号、
    粗体标记和表格竖线去掉，保证信息量不丢、读起来不出现一堆 `**` 和 `|`。
    折线图在邮件里是内联图片，文本渠道放不下，直接剥掉 SVG。
    """
    import re
    import html as _html
    if not md:
        return ""
    text = str(md)
    text = re.sub(r'<svg\b[\s\S]*?</svg>', '', text, flags=re.I)
    text = re.sub(r'<style\b[\s\S]*?</style>', '', text, flags=re.I)
    text = re.sub(r'<sub\b[^>]*>([\s\S]*?)</sub>', r'\n\1', text, flags=re.I)
    text = re.sub(r'<br\s*/?>', '\n', text, flags=re.I)
    text = re.sub(r'<[^>]+>', '', text)
    text = _html.unescape(text)

    out = []
    for line in text.splitlines():
        s = line.rstrip()
        if not s.strip():
            out.append('')
            continue
        if re.match(r'^\|[\s\-:|]+\|$', s.strip()):
            continue
        if s.lstrip().startswith('|') and s.rstrip().endswith('|'):
            cells = [c.strip() for c in s.strip().strip('|').split('|')]
            out.append('｜'.join(cells))
            continue
        s = re.sub(r'^\s{0,3}#{1,6}\s*', '', s)
        s = re.sub(r'^\s{0,3}>\s?', '', s)
        s = re.sub(r'\*\*(.+?)\*\*', r'\1', s)
        s = re.sub(r'(?<![\w*])\*([^*\n]+)\*(?![\w*])', r'\1', s)
        s = re.sub(r'`([^`]*)`', r'\1', s)
        out.append(s)

    merged = []
    for line in out:
        if not line.strip():
            if merged and merged[-1] == '':
                continue
            if not merged:
                continue
        merged.append(line)
    result = '\n'.join(merged).strip()
    if limit and len(result) > limit:
        result = result[:limit].rstrip() + '\n\n…（内容过长，完整版请查看邮件）'
    return result


def _replace_svg_chart_with_png(html_body, png_bytes, content_id='bug-trend-chart'):
    """把报告里的内联 SVG 折线图替换为 CID 图片；无图时原样返回。"""
    import re
    if not html_body or not png_bytes:
        return html_body, False
    pattern = re.compile(
        r'<svg\b[^>]*\baria-label="(?:Bug 每日新增[^"]*|Bug Daily New vs Resolved[^"]*)"[^>]*>.*?</svg>',
        re.S,
    )
    replacement = (
        f'<img src="cid:{content_id}" width="720" height="240" alt="Bug 每日新增 vs 已解决（仅 Bug）" '
        'style="display:block;width:100%;max-width:720px;height:auto;margin:18px 0 4px;border:0;">'
    )
    updated, count = pattern.subn(replacement, html_body, count=1)
    return updated, count > 0


def _wrap_report_email(html_body, report_type, project_key, generated_at):
    """把报告 HTML 包成邮件外框；排版口径与牛马笔记日报保持一致。"""
    html_body = _tag_action_table(html_body)
    _ts = generated_at.strftime('%Y-%m-%d %H:%M')
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<style>
  body {{ margin:0; padding:0; background:#f5f5f7; }}
  .report-content h1:first-child {{ margin-top:0; font-size:28px; line-height:1.2; color:#1d1d1f; border-bottom:1px solid #e8e8ed; padding-bottom:14px; margin-bottom:18px; }}
  .report-content h1 {{ font-size:24px; line-height:1.25; color:#1d1d1f; margin:34px 0 12px; }}
  .report-content h2:first-child {{ margin-top:0; font-size:28px; line-height:1.2; color:#1d1d1f; border-bottom:1px solid #e8e8ed; padding-bottom:14px; margin-bottom:18px; }}
  .report-content h2 {{ font-size:22px; line-height:1.3; color:#1d1d1f; margin:34px 0 12px; }}
  .report-content h3 {{ font-size:19px; line-height:1.3; color:#1d1d1f; margin:30px 0 10px; }}
  .report-content h4 {{ font-size:16px; line-height:1.4; color:#1d1d1f; margin:20px 0 8px; }}
  .report-content p {{ margin:0 0 14px; line-height:1.75; color:#3a3a3c; }}
  .report-content ul, .report-content ol {{ margin:0 0 16px; padding-left:22px; line-height:1.75; }}
  .report-content li {{ margin:6px 0; }}
  .report-content table {{ width:100%; border-collapse:collapse; margin:16px 0 22px; font-size:13px; line-height:1.55; font-variant-numeric:tabular-nums; }}
  .report-content th {{ background:#f5f5f7; color:#1d1d1f; padding:7px 9px; text-align:left; border:1px solid #e8e8ed; font-weight:600; font-size:12.5px; white-space:nowrap; }}
  .report-content td {{ padding:8px 9px; border:1px solid #e8e8ed; vertical-align:top; overflow-wrap:break-word; word-break:normal; }}
  .report-content tr:nth-child(even) td {{ background:#fbfbfd; }}
  .report-content strong {{ color:#1d1d1f; font-weight:600; }}
  .report-content hr {{ border:0; border-top:1px solid #e8e8ed; margin:26px 0; }}
  .report-content blockquote {{ border-left:2px solid #d2d2d7; padding:14px 18px; color:#525252; background:#f5f5f7; margin:18px 0 20px; font-size:16px; line-height:1.65; }}
  .report-content blockquote p {{ margin:0; }}
  .report-content blockquote strong {{ font-size:19px; line-height:1.4; }}
  .report-content code {{ background:#f0f0f3; padding:2px 5px; border-radius:4px; font-size:12.5px; }}
  .report-content span.nb-nowrap {{ white-space:nowrap; }}
  .report-content td:nth-child(4) {{ white-space:nowrap; }}
  @media only screen and (max-width:600px) {{
    .email-shell {{ padding:12px 8px !important; }}
    .email-body {{ padding:22px 18px 30px !important; }}
    .report-content h1:first-child {{ font-size:23px !important; }}
    .report-content h2:first-child {{ font-size:23px !important; }}
    .report-content h3 {{ font-size:17px !important; }}
    .report-content table {{ font-size:11.5px !important; table-layout:fixed !important; width:100% !important; }}
    .report-content th {{ white-space:normal !important; padding:5px 4px !important; }}
    .report-content td {{ padding:5px 4px !important; overflow-wrap:anywhere !important; word-break:break-word !important; }}
    .report-content td:nth-child(4), .report-content span.nb-nowrap {{ white-space:normal !important; }}
    /* 行动表 8 列在 390px 下只保留优先级 / 行动 / Owner / 截止日 / 状态 */
    .report-content table.action-table th:nth-child(5),
    .report-content table.action-table td:nth-child(5),
    .report-content table.action-table th:nth-child(6),
    .report-content table.action-table td:nth-child(6),
    .report-content table.action-table th:nth-child(8),
    .report-content table.action-table td:nth-child(8) {{ display:none !important; }}
    .report-content table.action-table th:nth-child(1) {{ width:12% !important; }}
    .report-content table.action-table td:nth-child(1) {{ width:12% !important; }}
    .report-content table.action-table th:nth-child(2) {{ width:44% !important; }}
    .report-content table.action-table td:nth-child(2) {{ width:44% !important; }}
    .report-content table.action-table th:nth-child(3) {{ width:16% !important; }}
    .report-content table.action-table td:nth-child(3) {{ width:16% !important; }}
    .report-content table.action-table th:nth-child(4) {{ width:18% !important; }}
    .report-content table.action-table td:nth-child(4) {{ width:18% !important; }}
    .report-content table.action-table th:nth-child(7) {{ width:10% !important; }}
    .report-content table.action-table td:nth-child(7) {{ width:10% !important; }}
  }}
</style></head>
<body>
<div class="email-shell" style="font-family:'Segoe UI Variable Text','Segoe UI',-apple-system,BlinkMacSystemFont,Arial,sans-serif; max-width:860px; margin:0 auto; padding:24px 16px; background:#f5f5f7;">
  <div style="background:#1d1d1f; color:#ffffff; padding:20px 32px; border-radius:12px 12px 0 0;">
    <div style="font-size:13px; color:#a3a9b8; margin:0 0 4px;">{report_type} · Potential Tools</div>
    <div style="font-size:20px; font-weight:600; line-height:1.3;">{project_key}</div>
    <div style="font-size:12px; color:#a1a1a6; margin-top:6px;">{_ts}</div>
  </div>
  <div class="email-body" style="background:#ffffff; padding:32px 40px 44px; border-radius:0 0 12px 12px; border:1px solid #e8e8ed; border-top:0; color:#3a3a3c; font-size:15px; line-height:1.75;">
    <div class="report-content">
{html_body}
    </div>
  </div>
  <div style="text-align:center; color:#86868b; font-size:12px; margin-top:16px;">此邮件由 Potential Tools 定时任务系统自动发送</div>
</div>
</body></html>"""


_REPORT_TYPE_CN = {
    TASK_TYPE_DAILY_REPORT: "项目日报",
    TASK_TYPE_WEEKLY_REPORT: "项目周报",
    TASK_TYPE_MORNING_BRIEF: "每日早报",
    TASK_TYPE_TODAY_COCKPIT: "今日工作汇报",
}


def _render_report_email_html(report_content, task_type, project_key, project_label, generated_at=None):
    """报告 Markdown → 邮件 HTML（含折线图内嵌 PNG）。

    定时任务与智能体「发送日报 / 周报」共用同一口径，保证两条入口发出去的是同一份报告。
    返回 (html_email, inline_images)，inline_images 形如 [(content_id, bytes, 'png')]。
    """
    generated_at = generated_at or datetime.now()
    report_type = _REPORT_TYPE_CN.get(task_type, task_type)
    try:
        import markdown as _md
        # 保留所有 HTML 标签（包括 img、svg、style 等）
        html_body = _md.markdown(
            report_content or "",
            extensions=['tables', 'fenced_code', 'nl2br', 'extra', 'sane_lists'],
            extension_configs={
                'extra': {},
                'tables': {},
                'fenced_code': {},
                'nl2br': {},
                'sane_lists': {},
            },
            output_format='html5',
        )
    except Exception as md_err:
        logger.warning('报告 Markdown 转 HTML 失败，退回纯文本: %s', md_err)
        import re as _re
        html_body = _re.sub(r'[#*`>-]', '', report_content or '')
        html_body = html_body.replace('\n', '<br>')
    inline_images = None
    if task_type in (TASK_TYPE_DAILY_REPORT, TASK_TYPE_WEEKLY_REPORT) and '<svg' in html_body:
        try:
            from services import pa_report as _par
            chart_png = _par.generate_bug_trend_png(project_key)
            html_body, chart_replaced = _replace_svg_chart_with_png(html_body, chart_png)
            if chart_replaced:
                inline_images = [('bug-trend-chart', chart_png, 'png')]
        except Exception as chart_err:
            logger.warning('报告图表转 PNG 失败，邮件保留原 SVG: %s', chart_err)
    html_email = _wrap_report_email(html_body, report_type, project_label, generated_at)
    return html_email, inline_images


def find_report_task(project_key, report_type=TASK_TYPE_DAILY_REPORT, owner_id=None):
    """找与项目 + 报告类型对应的定时任务（用于取任务名 / 默认收件人）。"""
    try:
        tasks = _load_tasks()
    except Exception:
        return None
    pkey = str(project_key or "").strip().upper()
    cands = [t for t in tasks
             if t.get("type") == report_type
             and str(t.get("project_key") or "").strip().upper() == pkey]
    if owner_id is not None:
        mine = [t for t in cands if _task_owner(t) == int(owner_id)]
        if mine:
            cands = mine
    if not cands:
        return None
    enabled = [t for t in cands if t.get("enabled", True)]
    return (enabled or cands)[0]


def build_report_email(project_key, report_type=TASK_TYPE_DAILY_REPORT, generated_at=None, refresh=False):
    """按定时任务同口径现场生成一份日报 / 周报邮件（只生成，不写笔记、不发信、不占幂等）。

    与 _execute_task_once 的 daily_report / weekly_report 分支同源：
    generate_daily_report / generate_weekly_report → Markdown → HTML → 图表内嵌 PNG → 邮件外框。
    默认复用现有快照（不触发 eDart 全量刷新，保证智能体交互响应速度；
    快照过期时报告生成器自己会标注「数据待核验」），只有快照不存在或 refresh=True 才走刷新门禁。
    """
    from services import project_assistant as pa
    generated_at = generated_at or datetime.now()
    project_key = str(project_key or "").strip()
    if report_type not in _REPORT_TYPE_CN:
        report_type = TASK_TYPE_DAILY_REPORT
    if not project_key:
        return {"ok": False, "error": "未指定项目"}
    try:
        snap = None
        snap_err = None
        try:
            snap = pa.load_snapshot(project_key)
        except Exception as exc:
            logger.debug('读取快照失败 %s: %s', project_key, exc)
        if refresh or not snap:
            snap, _fresh_state, _snap_age, snap_err = _ensure_fresh_snapshot(
                project_key, max_age_hours=(1 if refresh else None))
        try:
            snap_age = pa.snapshot_age_hours(snap) if snap else None
        except Exception:
            snap_age = None
        label = ((snap or {}).get("project_name") or "").strip() \
            or _project_display_name(project_key) or project_key
        if report_type == TASK_TYPE_DAILY_REPORT:
            import inspect as _inspect
            _kw = {'snap': snap}
            try:
                _params = _inspect.signature(pa.generate_daily_report).parameters
                if 'include_mail_intel' in _params:
                    _kw['include_mail_intel'] = True
                if 'email_view' in _params:
                    _kw['email_view'] = True
            except Exception:
                pass
            report_md, err = pa.generate_daily_report(project_key, **_kw)
        else:
            report_md, err = pa.generate_weekly_report(project_key, snap=snap)
        if err:
            return {"ok": False, "error": str(err)}
        if not (report_md or "").strip():
            return {"ok": False, "error": "报告内容为空"}
        html_email, inline_images = _render_report_email_html(
            report_md, report_type, project_key, label, generated_at)
        type_cn = _REPORT_TYPE_CN[report_type]
        subject = f"【{type_cn}】{label} - {generated_at.strftime('%Y-%m-%d')}"
        if report_type == TASK_TYPE_DAILY_REPORT:
            try:
                from services import pa_report as _par
                subject = _par.extract_daily_email_subject(
                    report_md, label, generated_at.strftime('%Y-%m-%d'))
            except Exception as _sub_err:
                logger.debug('日报邮件主题提炼失败：%s', _sub_err)
        return {
            "ok": True,
            "project_key": project_key,
            "project_label": label,
            "report_type": report_type,
            "report_type_cn": type_cn,
            "subject": subject,
            "markdown": report_md,
            "html": html_email,
            "inline_images": inline_images,
            "snapshot_generated_at": (snap or {}).get("generated_at"),
            "snapshot_age_hours": snap_age,
            "snapshot_error": (str(snap_err)[:200] if snap_err else None),
        }
    except Exception as exc:
        logger.warning('生成报告邮件失败 %s/%s: %s', project_key, report_type, exc, exc_info=True)
        return {"ok": False, "error": str(exc)}


def _bringup_notification_summary(project_name):
    """读取 bring up 计划并生成飞书通知用的精简摘要。"""
    try:
        from services.plan_schedule import get_plan_detail
        detail = get_plan_detail(project_name, keyword="bring up")
        if not detail:
            return None
        nodes = [n for n in (detail.get("nodes") or []) if isinstance(n, dict)]
        if not nodes:
            return None
        counts = {"done": 0, "in-progress": 0, "pending": 0, "delayed": 0}
        active_names = []
        for node in nodes:
            status = str(node.get("status") or "").strip().lower()
            if status in ("done", "completed", "closed"):
                counts["done"] += 1
            elif status in ("in-progress", "in progress", "doing"):
                counts["in-progress"] += 1
                if node.get("name"):
                    active_names.append(str(node["name"]))
            elif status in ("delayed", "delay", "overdue"):
                counts["delayed"] += 1
            else:
                counts["pending"] += 1
        return {
            "bringup_plan_name": detail.get("plan_name", ""),
            "bringup_total": len(nodes),
            "bringup_done": counts["done"],
            "bringup_in_progress": counts["in-progress"],
            "bringup_pending": counts["pending"],
            "bringup_delayed": counts["delayed"],
            "bringup_in_progress_names": active_names[:3],
        }
    except Exception as e:
        logger.warning("bring up 通知摘要生成失败: %s", e)
        return None


def _send_feishu_notification(title, content, webhook_url=None, secret=None):
    """发送飞书机器人通知。

    webhook_url / secret 由定时任务单独配置时优先使用；任务未单独配置时
    回退到定时任务默认机器人，保持旧任务兼容。
    """
    try:
        import sys
        import os
        import json
        import time
        import hmac
        import hashlib
        import base64
        import urllib.request
        
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        from db.config import get_config
        
        # 任务级机器人优先；未单独配置时回退到定时任务默认机器人
        task_webhook = (webhook_url or "").strip()
        if task_webhook:
            final_webhook = task_webhook
            final_secret = (secret or "").strip()
        else:
            cfg = get_config('feishu_bot_config') or {}
            final_webhook = (cfg.get('webhook_url') or '').strip()
            final_secret = (cfg.get('secret') or '').strip()

        if not final_webhook:
            return False, "未配置飞书Webhook"
        
        # 计算签名（如果配置了secret）
        timestamp = int(time.time())
        message = {
            "msg_type": "text",
            "content": {
                "text": f"{title}\n\n{content}"
            }
        }
        
        if final_secret:
            string_to_sign = f"{timestamp}\n{final_secret}"
            hmac_code = hmac.new(string_to_sign.encode('utf-8'), digestmod=hashlib.sha256).digest()
            sign = base64.b64encode(hmac_code).decode('utf-8')
            message["timestamp"] = str(timestamp)
            message["sign"] = sign
        
        # 发送请求
        data = json.dumps(message).encode('utf-8')
        req = urllib.request.Request(
            final_webhook,
            data=data,
            headers={'Content-Type': 'application/json'},
            method='POST'
        )

        from urllib.parse import urlparse
        _host = urlparse(final_webhook).hostname or ""
        _wait_dns(_host, wait_seconds=30)

        _last_err = ""
        for _i in range(DELIVERY_ATTEMPTS):
            if _i:
                time.sleep(DELIVERY_RETRY_DELAYS[min(_i - 1, len(DELIVERY_RETRY_DELAYS) - 1)])
                _wait_dns(_host, wait_seconds=20)
            try:
                with urllib.request.urlopen(req, timeout=10) as response:
                    result = json.loads(response.read().decode('utf-8'))
                if result.get('StatusCode') == 0 or result.get('code') == 0:
                    return True, "飞书通知发送成功"
                # 业务码错误（签名/关键词不匹配）重试没有意义
                return False, f"飞书通知失败: {result.get('msg', '未知错误')}"
            except Exception as send_err:
                _last_err = str(send_err)
                if not _is_transient(_last_err):
                    break
                logger.warning('飞书通知第 %d 次失败（瞬时错误，准备重试）: %s', _i + 1, _last_err)
        return False, f"飞书通知失败: {_last_err}"

    except Exception as e:
        return False, f"飞书通知失败: {str(e)}"


_FILE_LOCK = threading.RLock()


def _atomic_write_json(path, obj):
    """原子写 JSON：先写同目录临时文件，再 os.replace 换过去。

    tasks.json / logs.json 会被调度器线程和 HTTP 请求线程同时写。原来是直接
    open(path,'w') 之后 dump，两个写入者交错时会把文件写成
    `[...] {...}` 这种既不是数组也不是对象的残片，下一次读取 json.load 抛异常、
    返回空列表，任务就从界面上整片消失了。
    """
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


DEFAULT_OWNER_ID = 1
_OWNER_MIGRATION_DONE = False


def _task_owner(task):
    """任务的归属用户；历史任务没有该字段时视为 1 号账号。"""
    try:
        return int(task.get('owner_id') or DEFAULT_OWNER_ID)
    except (TypeError, ValueError):
        return DEFAULT_OWNER_ID


def _is_admin(user):
    return bool(user and (user.get('role') == 'admin' or user.get('is_admin')))


def can_manage(task, user):
    """当前用户能否管理该任务：本人或管理员。"""
    if not task or not user:
        return False
    if _is_admin(user):
        return True
    return _task_owner(task) == user.get('id')


def _migrate_task_owners():
    """给历史任务补 owner_id=1（只在进程内做一次）。"""
    global _OWNER_MIGRATION_DONE
    if _OWNER_MIGRATION_DONE:
        return
    _OWNER_MIGRATION_DONE = True
    try:
        tasks = _load_tasks()
        changed = 0
        for task in tasks:
            if not task.get('owner_id'):
                task['owner_id'] = DEFAULT_OWNER_ID
                changed += 1
        if changed:
            _save_tasks(tasks)
            print(f"[Scheduler] 已为 {changed} 个任务补齐 owner_id")
    except Exception as e:
        print(f"[Scheduler] 任务归属迁移失败: {e}")


def _load_tasks():
    """加载所有定时任务"""
    if not os.path.exists(TASKS_FILE):
        return []
    try:
        with _FILE_LOCK, open(TASKS_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return []


def _save_tasks(tasks):
    """保存定时任务"""
    with _FILE_LOCK:
        _atomic_write_json(TASKS_FILE, tasks)


def _load_logs():
    """加载执行日志"""
    if not os.path.exists(LOGS_FILE):
        return []
    try:
        with _FILE_LOCK, open(LOGS_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return []


def _save_log(log_entry):
    """保存执行日志（最多保留100条）"""
    with _FILE_LOCK:
        logs = _load_logs()
        logs.insert(0, log_entry)
        logs = logs[:100]
        _atomic_write_json(LOGS_FILE, logs)


def _artifact_stamp(started_at):
    """把 started_at 转成文件名，避免冒号/空格。"""
    return (started_at or "").replace("-", "").replace(":", "").replace(" ", "_") \
        or datetime.now().strftime("%Y%m%d_%H%M%S")


def _save_artifact(task_id, started_at, kind, content):
    """保存本期通知产物（kind: email_html / feishu_text），返回绝对路径。"""
    if not content:
        return None
    try:
        folder = os.path.join(ARTIFACT_DIR, str(task_id))
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"{_artifact_stamp(started_at)}.{kind}")
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        # 每个任务只保留最近 10 期同类产物，避免磁盘无上限增长
        files = sorted(
            (f for f in os.listdir(folder) if f.endswith("." + kind)),
            key=lambda x: os.path.getmtime(os.path.join(folder, x)),
            reverse=True,
        )
        for old in files[10:]:
            try:
                os.remove(os.path.join(folder, old))
            except OSError:
                pass
        return path
    except Exception as e:
        print(f"[Scheduler] 保存通知产物失败: {e}")
        return None


def get_latest_run(task_id, statuses=("success",)):
    """返回某任务最近一条可补发的执行记录（产物已生成）。"""
    for log in _load_logs():
        if log.get("task_id") == task_id and log.get("status") in statuses:
            return log
    return None


def record_resend(task_id, started_at, channel, ok, message):
    """把补发结果写回对应执行记录，保留最近 5 次。"""
    with _FILE_LOCK:
        logs = _load_logs()
        for log in logs:
            if log.get("task_id") == task_id and log.get("started_at") == started_at:
                history = log.setdefault("resend_history", [])
                history.append({
                    "channel": channel,
                    "ok": bool(ok),
                    "message": (message or "")[:200],
                    "at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                })
                log["resend_history"] = history[-5:]
                break
        _atomic_write_json(LOGS_FILE, logs)


def create_task(task_type, project_key, freq, time_str="18:00", weekday=4,
                 interval_minutes=60, email_recipients=None, enabled=True, name="",
                 feishu_notify=False, feishu_webhook="", feishu_secret="",
                 owner_id=DEFAULT_OWNER_ID, delivery_blocked=None):
    """创建定时任务"""
    with _FILE_LOCK:
        return _create_task_locked(task_type, project_key, freq, time_str, weekday,
                                   interval_minutes, email_recipients, enabled, name,
                                   feishu_notify, feishu_webhook, feishu_secret,
                                   owner_id, delivery_blocked)


def _create_task_locked(task_type, project_key, freq, time_str, weekday,
                        interval_minutes, email_recipients, enabled, name,
                        feishu_notify, feishu_webhook="", feishu_secret="",
                        owner_id=DEFAULT_OWNER_ID, delivery_blocked=None):
    tasks = _load_tasks()
    task_id = f"task_{int(time.time() * 1000)}"
    
    task = {
        "id": task_id,
        "owner_id": int(owner_id or DEFAULT_OWNER_ID),
        "name": name or f"{task_type}_{project_key}",
        "type": task_type,
        "project_key": project_key,
        "freq": freq,
        "time": time_str,  # HH:MM格式，如"18:00"
        "weekday": weekday,  # 0=周一, 6=周日，仅weekly有效
        "interval_minutes": interval_minutes,  # 仅interval有效
        "email_recipients": email_recipients or [],
        "feishu_notify": feishu_notify,
        # 定时任务专属飞书机器人；留空则使用定时任务默认机器人
        "feishu_webhook": (feishu_webhook or "").strip(),
        "feishu_secret": (feishu_secret or "").strip(),
        "enabled": enabled,
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "last_run": None,
        "next_run": None,
        "run_count": 0,
        "success_count": 0,
        "fail_count": 0,
        # 保存时用户选择"仍要保存"而缺失的通知渠道，执行时便于定位
        "delivery_blocked": delivery_blocked or None,
    }
    
    # 计算下次执行时间
    task["next_run"] = _calculate_next_run(task)
    
    tasks.append(task)
    _save_tasks(tasks)
    return task


def update_task(task_id, **kwargs):
    """更新定时任务"""
    with _FILE_LOCK:
        tasks = _load_tasks()
        for task in tasks:
            if task["id"] == task_id:
                for key, value in kwargs.items():
                    if key in task or key in ("feishu_webhook", "feishu_secret", "delivery_blocked"):
                        task[key] = value
                task["next_run"] = _calculate_next_run(task)
                _save_tasks(tasks)
                return task
        return None


def delete_task(task_id):
    """删除定时任务。返回是否真的删掉了一条，id 不存在时返回 False"""
    with _FILE_LOCK:
        tasks = _load_tasks()
        kept = [t for t in tasks if t["id"] != task_id]
        if len(kept) == len(tasks):
            return False
        _save_tasks(kept)
        return True


def get_task(task_id):
    """获取单个定时任务"""
    tasks = _load_tasks()
    for task in tasks:
        if task["id"] == task_id:
            return task
    return None


def get_all_tasks():
    """获取所有定时任务"""
    return _load_tasks()


def list_tasks(user=None):
    """按归属过滤任务：管理员看全部，普通用户只看自己的。"""
    tasks = _load_tasks()
    if user is None or _is_admin(user):
        return tasks
    uid = user.get('id')
    return [t for t in tasks if _task_owner(t) == uid]


def get_task_logs(task_id=None, limit=20):
    """获取执行日志"""
    logs = _load_logs()
    if task_id:
        logs = [log for log in logs if log.get("task_id") == task_id]
    return logs[:limit]


def _calculate_next_run(task):
    """计算任务下次执行时间"""
    now = datetime.now()
    
    if task["freq"] == FREQ_DAILY:
        # 每天固定时间执行
        hour, minute = map(int, task["time"].split(":"))
        next_run = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if next_run <= now:
            next_run += timedelta(days=1)
        return next_run.strftime("%Y-%m-%d %H:%M:%S")
    
    elif task["freq"] == FREQ_WEEKLY:
        # 每周固定星期几固定时间执行
        hour, minute = map(int, task["time"].split(":"))
        next_run = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        days_ahead = task["weekday"] - now.weekday()
        if days_ahead <= 0:
            days_ahead += 7
        next_run += timedelta(days=days_ahead)
        return next_run.strftime("%Y-%m-%d %H:%M:%S")
    
    elif task["freq"] == FREQ_HOURLY:
        # 每小时执行
        next_run = now + timedelta(hours=1)
        return next_run.strftime("%Y-%m-%d %H:%M:%S")
    
    elif task["freq"] == FREQ_INTERVAL:
        # 按间隔执行
        next_run = now + timedelta(minutes=task["interval_minutes"])
        return next_run.strftime("%Y-%m-%d %H:%M:%S")
    
    return None


def _ensure_fresh_snapshot(project_key, max_age_hours=None):
    """数据新鲜度门禁：快照太旧就先拉一次；拉失败则降级复用旧快照并标注。

    返回 (snap, state, age_hours, error)，state ∈ fresh / refreshed / degraded。
    degraded 时 error 为刷新失败的真实原因，必须写进执行日志，否则「用了旧数据」
    这件事在日志里只剩一句提示、无从追查。
    """
    from services import project_assistant as pa

    limit = SNAPSHOT_MAX_AGE_HOURS if max_age_hours is None else max_age_hours
    snap = pa.load_snapshot(project_key)
    age = pa.snapshot_age_hours(snap) if snap else None
    if snap and age is not None and age <= limit:
        return snap, 'fresh', age, None
    try:
        fresh = pa.build_project_snapshot(project_key, force=True)
        if not fresh:
            raise RuntimeError('数据刷新返回空快照')
        return fresh, 'refreshed', pa.snapshot_age_hours(fresh), None
    except Exception as e:
        if snap:
            print(f"[Scheduler] 数据刷新失败，降级使用旧快照（{age}h）: {e}")
            return snap, 'degraded', age, str(e)
        raise


def _execute_task_once(task):
    """执行一次定时任务（不含日志落盘与统计结算），供重试包装器调用。"""
    from services import project_assistant as pa
    
    result = {
        "task_id": task["id"],
        "task_name": task["name"],
        "task_type": task["type"],
        "project_key": task["project_key"],
        "started_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "status": "running",
        "message": "",
    }
    
    try:
        if task["type"] == TASK_TYPE_DAILY_REPORT:
            # 数据新鲜度门禁：快照太旧先刷新，刷新失败则降级并标注
            snap, fresh_state, snap_age, snap_err = _ensure_fresh_snapshot(task["project_key"])
            result["freshness"] = fresh_state
            result["snapshot_age_hours"] = snap_age
            result["snapshot_generated_at"] = (snap or {}).get("generated_at")
            if fresh_state == "degraded":
                result["snapshot_error"] = (snap_err or "")[:300]
                result["message"] += (
                    f"⚠️ 数据刷新失败（{(snap_err or '未知原因')[:80]}），"
                    f"使用 {snap_age}h 前的旧快照；")
            # 生成日报（复用刚刚校验过的快照，避免重复读盘）
            report, err = pa.generate_daily_report(task["project_key"], snap=snap, include_mail_intel=True)
            if err:
                raise Exception(err)
            # 飞书通知摘要：CR 指标 + bring up 计划进展
            _snap_stats = (snap or {}).get("stats", {}) or {}
            result["total_crs"] = _snap_stats.get("total", 0)
            result["bc_unresolved"] = _snap_stats.get("bc_unresolved", 0)
            result["fail_modules"] = _snap_stats.get("fail", 0)
            _bringup = _bringup_notification_summary(
                (snap or {}).get("project_name") or task["project_key"]
            )
            if _bringup:
                result.update(_bringup)
            # 保存到笔记（直接复用已生成的日报，避免二次生成）
            note, err = pa.save_daily_report_to_notes(task["project_key"], report=report, snap=snap)
            if err:
                raise Exception(err)
            result["message"] += f"日报已生成并保存: {note.get('title', '')}"
            
        elif task["type"] == TASK_TYPE_WEEKLY_REPORT:
            # 数据新鲜度门禁（与日报同口径）
            snap, fresh_state, snap_age, snap_err = _ensure_fresh_snapshot(task["project_key"])
            result["freshness"] = fresh_state
            result["snapshot_age_hours"] = snap_age
            result["snapshot_generated_at"] = (snap or {}).get("generated_at")
            if fresh_state == "degraded":
                result["snapshot_error"] = (snap_err or "")[:300]
                result["message"] += (
                    f"⚠️ 数据刷新失败（{(snap_err or '未知原因')[:80]}），"
                    f"使用 {snap_age}h 前的旧快照；")
            # 生成周报（复用刚刚校验过的快照，避免重复读盘）
            report, err = pa.generate_weekly_report(task["project_key"], snap=snap)
            if err:
                raise Exception(err)
            # 保存到笔记（直接复用已生成的周报，避免二次生成）
            note, err = pa.save_weekly_report_to_notes(task["project_key"], report=report, snap=snap)
            if err:
                raise Exception(err)
            result["message"] += f"周报已生成并保存: {note.get('title', '')}"
            
        elif task["type"] == TASK_TYPE_AGING_REPORT:
            # 生成老化报告
            report, err = pa.generate_aging_report(task["project_key"])
            if err:
                raise Exception(err)
            result["message"] = "老化预警报告已生成"
            
        elif task["type"] == TASK_TYPE_ALERT_CHECK:
            # 预警检查
            alert_result = pa.check_project_alerts(task["project_key"])
            critical_count = alert_result.get("critical_count", 0)
            warning_count = alert_result.get("warning_count", 0)
            result["message"] = f"预警检查完成: {critical_count}个严重, {warning_count}个警告"
            
        elif task["type"] == TASK_TYPE_DATA_REFRESH:
            # 数据刷新（触发重新拉取CR数据）
            from services import project_assistant as pa
            try:
                # force=True 强制拉取最新数据，不使用缓存
                snap = pa.build_project_snapshot(task["project_key"], force=True)
                if not snap:
                    raise Exception("拉取数据失败")
                stats = snap.get("stats", {})
                total_crs = stats.get("total", 0)
                result["message"] = f"项目助手中的数据已刷新（CR总数 {total_crs} 条）"
                result["total_crs"] = total_crs
                result["bc_unresolved"] = stats.get("bc_unresolved", 0)
                result["fail_modules"] = stats.get("fail", 0)
            except Exception as e:
                raise Exception(f"拉取数据失败: {str(e)}")

        elif task["type"] == TASK_TYPE_EBL_SYNC:
            # 拉取指定项目的 EBL 数据并写入 EBL 数据页 / 日报共用快照
            from services import ebl_data
            sync_result = ebl_data.sync_project(task["project_key"])
            status = sync_result.get("status")
            if status == "ok":
                result["message"] = sync_result.get("message") or "EBL 数据已同步"
                result["ebl_status"] = "ok"
                result["ebl_series_count"] = len((sync_result.get("series") or []))
            elif status == "auth_required":
                result["ebl_status"] = "auth_required"
                raise Exception(
                    "EBL 拉取被 Google 登录拦截，请在 EBL 数据页打开登录窗口完成登录后重试"
                )
            elif status == "running":
                result["ebl_status"] = "running"
                raise Exception("已有 EBL 同步任务正在执行，本次跳过")
            else:
                result["ebl_status"] = status or "error"
                raise Exception(sync_result.get("message") or "EBL 数据拉取失败")
        
        elif task["type"] == TASK_TYPE_CR_TIMEOUT:
            # CR超时提醒
            from services import project_assistant as pa
            snap = pa.load_snapshot(task["project_key"])
            if not snap:
                raise Exception("项目状态尚未生成")
            
            timeout_days = task.get("config", {}).get("timeout_days", 7)
            timeout_crs = []
            for m in snap.get("modules", []):
                for it in m.get("top_list", []):
                    if it.get("status") not in ["Resolved", "Closed"]:
                        timeout_crs.append({
                            "id": it.get("id", ""),
                            "title": it.get("title", ""),
                            "sev": it.get("sev", ""),
                            "module": m.get("module", ""),
                        })
            
            lines = []
            lines.append("# CR超时提醒")
            lines.append("")
            lines.append(f"**项目**: {snap.get('project_name', '')}")
            lines.append(f"**超时阈值**: {timeout_days}天")
            lines.append(f"**超时CR数量**: {len(timeout_crs)}")
            lines.append("")
            lines.append("## 超时CR列表")
            lines.append("")
            lines.append("| ID | 标题 | 严重程度 | 模块 |")
            lines.append("|------|------|----------|------|")
            for cr in timeout_crs[:20]:
                lines.append(f"| {cr['id']} | {cr['title'][:50]} | {cr['sev']} | {cr['module']} |")
            lines.append("")
            result["report_content"] = "\n".join(lines)
            result["message"] = f"CR超时提醒：共{len(timeout_crs)}条"
            result["timeout_count"] = len(timeout_crs)
            result["timeout_list"] = timeout_crs[:10]  # 前10条

        elif task["type"] == TASK_TYPE_BLOCKER_ALERT:
            # Blocker预警
            from services import project_assistant as pa
            snap = pa.load_snapshot(task["project_key"])
            if not snap:
                raise Exception("项目状态尚未生成")
            
            blocker_count = 0
            blocker_list = []
            for m in snap.get("modules", []):
                for it in m.get("top_list", []):
                    if it.get("status") not in ["Resolved", "Closed"] and it.get("sev") == "blocker":
                        blocker_count += 1
                        blocker_list.append(it)
            
            threshold = task.get("config", {}).get("threshold", 5)
            
            if blocker_count >= threshold:
                lines = []
                lines.append("# Blocker预警")
                lines.append("")
                lines.append(f"**项目**: {snap.get('project_name', '')}")
                lines.append(f"**Blocker数量**: {blocker_count}")
                lines.append(f"**预警阈值**: {threshold}")
                lines.append("")
                lines.append("| ID | 标题 | 模块 |")
                lines.append("|------|------|------|")
                for cr in blocker_list[:10]:
                    lines.append(f"| {cr.get('id','')} | {cr.get('title','')[:50]} | |")
                lines.append("")
                result["report_content"] = "\n".join(lines)
                result["message"] = f"Blocker预警：{blocker_count}个Blocker（超过阈值{threshold}）"
            else:
                result["message"] = f"Blocker数量{blocker_count}，未超过阈值{threshold}"

        elif task["type"] == TASK_TYPE_FAIL_MODULE:
            # FAIL模块巡检
            from services import project_assistant as pa
            snap = pa.load_snapshot(task["project_key"])
            if not snap:
                raise Exception("项目状态尚未生成")
            
            fail_modules = [m for m in snap.get("modules", []) if m.get("fail")]
            
            lines = []
            lines.append("# FAIL模块巡检报告")
            lines.append("")
            lines.append(f"**项目**: {snap.get('project_name', '')}")
            lines.append(f"**FAIL模块数量**: {len(fail_modules)}")
            lines.append("")
            lines.append("| 排名 | 模块 | 未解决BC | Blocker | Critical |")
            lines.append("|------|------|----------|---------|----------|")
            for i, m in enumerate(fail_modules[:10], 1):
                lines.append(f"| {i} | {m.get('module','')} | {m.get('bc',0)} | {m.get('b',0)} | {m.get('c',0)} |")
            lines.append("")
            result["report_content"] = "\n".join(lines)
            result["message"] = f"FAIL模块巡检：{len(fail_modules)}个FAIL模块"
            result["fail_count"] = len(fail_modules)
            result["fail_modules"] = fail_modules[:10]  # 前10个

        elif task["type"] == TASK_TYPE_MILESTONE:
            # 里程碑跟踪
            from services import project_assistant as pa
            snap = pa.load_snapshot(task["project_key"])
            if not snap:
                raise Exception("项目状态尚未生成")
            
            stats = snap.get("stats", {})
            lines = []
            lines.append("# 里程碑进度跟踪")
            lines.append("")
            lines.append(f"**项目**: {snap.get('project_name', '')}")
            lines.append("")
            lines.append("## 当前进度概览")
            lines.append("")
            lines.append(f"- CR总数: {stats.get('total', 0)}")
            lines.append(f"- 未解决: {stats.get('unresolved', 0)}")
            lines.append(f"- 未解决BC: {stats.get('bc_unresolved', 0)}")
            lines.append(f"- FAIL模块: {stats.get('fail', 0)}")
            lines.append(f"- PASS模块: {stats.get('pass', 0)}")
            lines.append("")
            result["report_content"] = "\n".join(lines)
            result["message"] = "里程碑跟踪完成"

        elif task["type"] == TASK_TYPE_COMPETITOR:
            # 竞品分析（调用AI生成）
            from services.ai.factory import get_ai_service
            from services.ai.base import ChatMessage
            
            ai = get_ai_service()
            if not ai:
                result["message"] = "AI服务未配置，无法生成竞品分析"
                result["report_content"] = "AI服务未配置"
            else:
                prompt = """请为我生成一份IOT行业竞品分析周报，内容包括：

1. **IOT行业当前最火热的3-5款产品**：
   - 产品名称和公司
   - 核心规格参数（芯片、传感器、连接方式、电池续航等）
   - 为什么这么火（用户评价、市场反响、创新点）

2. **竞品动态分析**：
   - 最近一周有哪些竞品发布了新产品或重要更新
   - 价格变动情况
   - 用户反馈和痛点

3. **值得学习的地方**：
   - 这些热门产品有哪些设计/功能/营销上的亮点
   - 我们可以借鉴的地方

请用专业、简洁的中文输出，结构清晰，数据具体。"""
                
                try:
                    # ChatMessage对象格式
                    messages = [
                        ChatMessage(role="user", content=prompt)
                    ]
                    response = ai.chat(messages, temperature=0.7, max_tokens=3000)
                    # AIResponse对象，取content字段
                    content = response.content if hasattr(response, 'content') else str(response)
                    result["report_content"] = content
                    result["message"] = f"竞品分析周报已生成（{len(content)}字）"
                except Exception as e:
                    result["message"] = f"生成竞品分析失败: {str(e)}"
                    result["report_content"] = f"生成失败: {str(e)}"

        elif task["type"] == TASK_TYPE_EXCEL_WEEKLY:
            # Excel周报自动生成
            from services.excel_weekly_report import generate_weekly_report, get_week_label
            config = task.get("config", {})
            excel_path = config.get("excel_path", "")
            week_label = get_week_label()

            if not excel_path:
                raise Exception("未配置Excel文件路径")

            gen_result = generate_weekly_report(
                project_key=task["project_key"],
                excel_path=excel_path,
                week_label=week_label
            )
            if not gen_result.get("success"):
                raise Exception(gen_result.get("error", "生成失败"))

            result["message"] = f"Excel周报已生成: {week_label}，写入 {excel_path}"
            result["week_label"] = week_label
            result["excel_path"] = excel_path
            cr_data = gen_result.get("cr_data", {})
            result["total_crs"] = cr_data.get("total", 0)
            result["bc_unresolved"] = cr_data.get("bc_count", 0)
            result["fail_modules"] = cr_data.get("fail_modules", 0)

        elif task["type"] == TASK_TYPE_WORKFLOW:
            # 工作流执行
            from services.workflow_engine import WorkflowEngine
            from db import agent_v2
            config = task.get("config", {})
            workflow_id = config.get("workflow_id")

            if not workflow_id:
                raise Exception("未配置工作流ID")

            workflow = agent_v2.get_workflow(workflow_id)
            if not workflow:
                raise Exception(f"工作流不存在: {workflow_id}")

            # 创建运行记录
            user_id = task.get("user_id", 1)
            run_id = agent_v2.create_workflow_run(workflow_id, user_id, trigger_type='scheduled')

            # 执行工作流
            engine = WorkflowEngine()
            engine.load_workflow(workflow.get('nodes', []), workflow.get('edges', []))
            wf_result = engine.execute()

            # 更新运行记录
            agent_v2.update_workflow_run(
                run_id,
                status='completed' if wf_result.get('success') else 'failed',
                logs=wf_result.get('logs', []),
                result_data=wf_result
            )

            if not wf_result.get('success'):
                raise Exception(f"工作流执行失败: {wf_result.get('error', '未知错误')}")

            result["message"] = f"工作流已执行: {workflow.get('name', '')}"
            result["workflow_id"] = workflow_id
            result["run_id"] = run_id
            result["executed_nodes"] = wf_result.get("executed_nodes", 0)
            result["total_nodes"] = wf_result.get("total_nodes", 0)

        elif task["type"] == TASK_TYPE_MORNING_BRIEF:
            # 每日早报：计划库到期/逾期节点 + 行动项 + 项目快照（纯规则、秒级）
            from services import morning_brief as mb
            uid = task.get("owner_id") or task.get("user_id") or 1
            brief = mb.build_brief(user_id=uid)
            result["report_content"] = brief["markdown"]
            c = brief["counts"]
            result["message"] = (
                f"早报已生成：{c['milestones']} 个里程碑节点（逾期 {c['milestones_overdue']}），"
                f"行动项逾期 {c['actions_overdue']} / 3 天内到期 {c['actions_due_soon']}")
            result["brief_counts"] = c

        elif task["type"] == TASK_TYPE_TODAY_COCKPIT:
            # 今日工作汇报（v13.11.0）：总控台 6 块并行聚合（强制刷新，避免推送缓存里的旧数据）
            from services import today_cockpit as _tc
            uid = task.get("owner_id") or task.get("user_id") or 1
            today = _tc.build_today(user_id=uid, refresh=True)
            result["report_content"] = today["markdown"]
            s = today.get("summary") or {}
            pm = s.get("primary_milestone") or {}
            result["message"] = (
                f"今日工作汇报已生成：主里程碑 {pm.get('scope', '')} · {pm.get('name', '未排期')}"
                f"（剩余 {pm.get('days_left', '—')} 天，{pm.get('risk_label', '—')}），"
                f"待回复 {s.get('followups_waiting', 0) if s.get('followups_waiting') is not None else '—'} 封，"
                f"今日风险 红 {s.get('risk_red', 0)} / 黄 {s.get('risk_yellow', 0)}")
            result["today_counts"] = s

        elif task["type"] == TASK_TYPE_MAIL_COMMAND:
            # 邮件即指令：扫收件箱未读 #指令 邮件 → 统一智能体 → 回信
            from services import mail_command as mc
            poll = mc.poll_once()
            if not poll.get("ok"):
                raise Exception(poll.get("error") or "邮件指令轮询失败")
            result["message"] = (
                f"邮件指令轮询完成：检查未读 {poll.get('checked', 0)} 封，"
                f"处理 {poll.get('processed', 0)} 封")
            result["mail_command"] = {
                "checked": poll.get("checked", 0),
                "processed": poll.get("processed", 0),
                "results": poll.get("results", []),
            }

        # 对外展示统一用项目显示名（Santos），内部 key 继续用于幂等 / JQL / 缓存
        project_label = _project_display_name(task["project_key"]) or task["project_key"]

        # 报告 Markdown 原文（飞书正文与邮件正文同源，保证两个渠道内容一致）
        report_md = ""

        # 如果配置了邮件收件人，发送邮件
        if task.get("email_recipients") and len(task["email_recipients"]) > 0:
            try:
                # 构建邮件内容
                type_names = {
                    "daily_report": "项目日报",
                    "weekly_report": "项目周报",
                    "morning_brief": "每日早报",
                    "today_cockpit": "今日工作汇报",
                    "aging_report": "老化预警报告",
                    "alert_check": "智能预警检查",
                    "data_refresh": "数据刷新",
                    "ebl_sync": "EBL 数据同步",
                }
                report_type = type_names.get(task["type"], task["type"])
                subject = (f"【{report_type}】{project_label} - {datetime.now().strftime('%Y-%m-%d')}"
                           if project_label else
                           f"【{report_type}】{datetime.now().strftime('%Y-%m-%d')}")
                
                # 尝试获取报告内容
                report_content = ""
                # 优先使用任务执行时生成的报告内容
                if result.get("report_content"):
                    report_content = result["report_content"]
                else:
                    try:
                        if task["type"] == "daily_report":
                            from services import project_assistant as pa
                            import inspect as _inspect
                            _kw = {'include_mail_intel': True}
                            try:
                                if 'email_view' in _inspect.signature(pa.generate_daily_report).parameters:
                                    _kw['email_view'] = True
                            except Exception:
                                pass
                            report, err = pa.generate_daily_report(task["project_key"], **_kw)
                            if report:
                                report_content = report if isinstance(report, str) else str(report)
                        elif task["type"] == "weekly_report":
                            from services import project_assistant as pa
                            report, err = pa.generate_weekly_report(task["project_key"])
                            if report:
                                report_content = report if isinstance(report, str) else str(report)
                    except Exception as report_err:
                        report_content = f"<p>报告生成详情请查看系统。</p><p>错误: {report_err}</p>"
                
                if not report_content:
                    report_content = f"<h2>{report_type}</h2><p>项目: {project_label}</p><p>生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</p>"
                if task["type"] == "daily_report":
                    try:
                        from services import pa_report as _par
                        subject = _par.extract_daily_email_subject(
                            report_content, project_label, datetime.now().strftime('%Y-%m-%d'))
                    except Exception as _sub_err:
                        logger.debug('日报邮件主题提炼失败：%s', _sub_err)
                
                # 报告 Markdown → 邮件 HTML（含折线图内嵌 PNG）：与智能体发日报共用同一口径
                report_md = report_content
                html_email, inline_images = _render_report_email_html(
                    report_md, task["type"], task["project_key"], project_label, datetime.now()
                )
                # 落盘本期邮件 HTML，配置补齐后可以只补发、不重跑任务
                artifact_path = _save_artifact(
                    task["id"], result.get("started_at"), "email_html", html_email)
                if artifact_path:
                    result.setdefault("artifacts", {})["email_html"] = artifact_path
                deliveries = result.setdefault("deliveries", {})

                # 发送邮件（日报/周报按"同一天同一类型"幂等，避免重复发送）
                idem_key = None
                skip_send = False
                if task["type"] in (TASK_TYPE_DAILY_REPORT, TASK_TYPE_WEEKLY_REPORT, TASK_TYPE_TODAY_COCKPIT):
                    idem_key = reliability.daily_key(task["type"], task["project_key"], channel="email")
                    if reliability.is_claimed(idem_key):
                        skip_send = True
                        result["email_deduped"] = True
                        result["message"] += "，今日该报告已发送过，跳过重复邮件"
                        deliveries["email"] = {"state": "skipped", "reason": "deduped"}
                if not skip_send:
                    success, msg = _send_scheduler_email(
                        task["email_recipients"], subject, html_email,
                        inline_images=inline_images
                    )
                    if success:
                        result["email_sent"] = True
                        result["message"] += f"，邮件已发送给: {', '.join(task['email_recipients'])}"
                        deliveries["email"] = {"state": "ok"}
                        if idem_key:
                            reliability.claim(idem_key, task["id"], "email")
                    else:
                        result["message"] += f"，{msg}"
                        deliveries["email"] = {"state": "failed", "reason": msg}
            except Exception as email_err:
                result["message"] += f"，邮件发送失败: {str(email_err)}"
                result.setdefault("deliveries", {})["email"] = {
                    "state": "failed", "reason": str(email_err)[:200]}
        
        # 发送飞书通知（如果任务配置了飞书通知）
        if task.get("feishu_notify", False):
            try:
                # 构建详细的飞书通知内容
                feishu_lines = []
                feishu_lines.append(f"📊 {task.get('name', task['type'])}")
                feishu_lines.append("")
                
                # 根据任务类型添加详细内容
                if task["type"] == "cr_timeout_alert":
                    feishu_lines.append(f"⚠️ CR超时提醒")
                    feishu_lines.append(f"项目: {project_label}")
                    feishu_lines.append(f"超时CR数量: {result.get('timeout_count', '未知')}")
                    if result.get('timeout_list'):
                        feishu_lines.append("")
                        feishu_lines.append("前5条超时CR:")
                        for i, cr in enumerate(result['timeout_list'][:5], 1):
                            feishu_lines.append(f"  {i}. {cr.get('id', '')} - {cr.get('title', '')[:30]}")
                
                elif task["type"] == "blocker_alert":
                    feishu_lines.append(f"🚨 Blocker预警")
                    feishu_lines.append(f"项目: {project_label}")
                    feishu_lines.append(f"Blocker数量: {result.get('blocker_count', '未知')}")
                    feishu_lines.append(f"阈值: {result.get('threshold', '未知')}")
                
                elif task["type"] == "fail_module_check":
                    feishu_lines.append(f"🔍 FAIL模块巡检")
                    feishu_lines.append(f"项目: {project_label}")
                    feishu_lines.append(f"FAIL模块数量: {result.get('fail_count', '未知')}")
                    if result.get('fail_modules'):
                        feishu_lines.append("")
                        feishu_lines.append("前5个FAIL模块:")
                        for i, m in enumerate(result['fail_modules'][:5], 1):
                            feishu_lines.append(f"  {i}. {m.get('module', '')} - BC:{m.get('bc', 0)}")
                
                elif task["type"] in ("daily_report", "weekly_report"):
                    # 日报/周报的飞书正文稍后直接用报告全文替换，这里不再拼摘要，
                    # 否则飞书看到简化版、邮件看到完整版，两边内容对不上。
                    pass
                
                else:
                    feishu_lines.append(result.get("message", "任务执行完成"))
                
                feishu_content = "\n".join(feishu_lines)
                if task["type"] in ("daily_report", "weekly_report"):
                    # 与邮件同源：飞书正文就是邮件里那份完整报告（纯文本化）
                    body = _report_md_to_feishu_text(report_md)
                    if not body:
                        try:
                            from services import project_assistant as _pa
                            if task["type"] == "daily_report":
                                _rep, _err = _pa.generate_daily_report(task["project_key"], include_mail_intel=True)
                            else:
                                _rep, _err = _pa.generate_weekly_report(task["project_key"])
                            body = _report_md_to_feishu_text(_rep or "")
                        except Exception as _gen_err:
                            logger.warning('飞书正文生成失败，回退摘要: %s', _gen_err)
                    if body:
                        feishu_content = body
                feishu_path = _save_artifact(
                    task["id"], result.get("started_at"), "feishu_text", feishu_content)
                if feishu_path:
                    result.setdefault("artifacts", {})["feishu_text"] = feishu_path
                feishu_delivery = result.setdefault("deliveries", {})

                feishu_idem = None
                feishu_skip = False
                if task["type"] in (TASK_TYPE_DAILY_REPORT, TASK_TYPE_WEEKLY_REPORT):
                    feishu_idem = reliability.daily_key(task["type"], task["project_key"], channel="feishu")
                    if reliability.is_claimed(feishu_idem):
                        feishu_skip = True
                        result["feishu_deduped"] = True
                        result["message"] += "，今日该报告已推送过飞书，跳过重复通知"
                        feishu_delivery["feishu"] = {"state": "skipped", "reason": "deduped"}
                if not feishu_skip:
                    feishu_success, feishu_msg = _send_feishu_notification(
                        f"【定时任务通知】{task.get('name', task['type'])}",
                        feishu_content,
                        webhook_url=task.get("feishu_webhook", ""),
                        secret=task.get("feishu_secret", ""),
                    )
                    if feishu_success:
                        result["message"] += "，飞书通知已发送"
                        feishu_delivery["feishu"] = {"state": "ok"}
                        if feishu_idem:
                            reliability.claim(feishu_idem, task["id"], "feishu")
                    else:
                        result["message"] += f"，{feishu_msg}"
                        feishu_delivery["feishu"] = {"state": "failed", "reason": feishu_msg}
            except Exception as feishu_err:
                result["message"] += f"，飞书通知失败: {str(feishu_err)}"
                result.setdefault("deliveries", {})["feishu"] = {
                    "state": "failed", "reason": str(feishu_err)[:200]}
        
        result["status"] = "success"
        # 产物（日报/巡检结果）已生成，但邮件/飞书因未配置或发送失败没送达时，
        # 仍算执行成功，只是标记 partial，页面显示“部分成功”，避免误以为通知已发。
        _msg = result.get("message", "")
        if any(k in _msg for k in (
            "SMTP未配置", "SMTP密码未配置", "未配置飞书Webhook",
            "邮件发送失败", "飞书通知失败",
        )):
            result["partial"] = True
        result["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        
    except Exception as e:
        result["status"] = "failed"
        result["error"] = str(e)
        result["error_type"] = type(e).__name__
        result["message"] = f"执行失败: {str(e)}"
        result["finished_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    return result


def _alert_failure(task, result, consecutive_failures, last_success):
    """最终失败时的告警：飞书 + 邮件（有收件人时），并记录发送结果。"""
    import html as _html

    subject = reliability.failure_alert_subject(task, result)
    text = reliability.failure_alert_text(task, result, consecutive_failures, last_success)
    channels = []

    try:
        ok, msg = _send_feishu_notification(
            subject,
            text,
            webhook_url=task.get("feishu_webhook", ""),
            secret=task.get("feishu_secret", ""),
        )
        channels.append("feishu:" + ("ok" if ok else msg))
    except Exception as e:
        channels.append(f"feishu:error {e}")

    recipients = task.get("email_recipients") or []
    if recipients:
        try:
            body = ('<pre style="font-family:Consolas,monospace;white-space:pre-wrap;'
                    'font-size:13px;line-height:1.6">%s</pre>' % _html.escape(text))
            ok, msg = _send_scheduler_email(recipients, subject, body)
            channels.append("email:" + ("ok" if ok else msg))
        except Exception as e:
            channels.append(f"email:error {e}")

    result["alert_channels"] = channels
    result["alerted_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if not any(c.endswith(":ok") for c in channels):
        print(f"[Scheduler] 失败告警未送达: {channels}")


_running_lock = threading.Lock()
_running_tasks = set()


def _execute_task(task):
    """并发互斥：同一任务同时只跑一个实例。

    一次日报要先拉一遍 eDart 全量（几分钟到十几分钟）。用户连点、或调度器到点
    与手动触发撞在一起时，两个线程会同时去拉同一个项目，互相拖慢，最后双双超时。
    这里在入口占位，重复触发直接跳过。
    """
    tid = task.get("id")
    with _running_lock:
        if tid in _running_tasks:
            print(f"[Scheduler] 任务已在执行中，跳过重复触发: {task.get('name', tid)}")
            return None
        _running_tasks.add(tid)
    try:
        return _execute_task_unlocked(task)
    finally:
        with _running_lock:
            _running_tasks.discard(tid)


def _execute_task_unlocked(task):
    """执行定时任务：带指数退避重试、失败告警、日志与统计结算。

    重试只作用于任务执行体本身。日报/周报的邮件与飞书推送发生在执行体
    成功之后的末尾，执行体抛错时会整段跳过，因此重试不会产生重复发送；
    发送侧另有幂等键兜底。
    """
    result = None
    retry_history = []
    max_attempts = reliability.MAX_RETRIES + 1

    for attempt in range(max_attempts):
        result = _execute_task_once(task)
        result["attempts"] = attempt + 1
        if result.get("status") == "success":
            break

        # EBL 被 Google 登录拦截时重试没有意义，直接进入失败告警，等用户登录后手动重跑
        if result.get("ebl_status") == "auth_required":
            result["failure_category"] = "auth_required"
            break

        err_text = result.get("error") or result.get("message") or ""
        category = reliability.classify_failure(err_text)
        result["failure_category"] = category
        retry_history.append({
            "attempt": attempt + 1,
            "category": category,
            "error": str(err_text)[:300],
        })

        if category != "retryable" or attempt >= reliability.MAX_RETRIES:
            break

        delay = reliability.retry_delay(attempt)
        print(f"[Scheduler] {task.get('name')} 第 {attempt + 1} 次失败（{category}），{delay}s 后重试")
        result["status"] = "retrying"
        if delay > 0:
            time.sleep(delay)

    result["retry_history"] = retry_history

    # 最终失败：连续失败次数与最近成功时间从任务档案取（本任务上一次结算后的值）
    consecutive = int(task.get("consecutive_fail_count", 0) or 0) + 1
    last_success = task.get("last_success_at")
    if result.get("status") != "success":
        try:
            _alert_failure(task, result, consecutive, last_success)
        except Exception as e:
            result["message"] += f"，失败告警异常: {e}"

    _save_log(result)

    # 更新任务统计（读-改-写整段持锁，避免和调度器/其它请求交错）
    with _FILE_LOCK:
        tasks = _load_tasks()
        for t in tasks:
            if t["id"] == task["id"]:
                t["last_run"] = result["started_at"]
                t["run_count"] = t.get("run_count", 0) + 1
                if result.get("status") == "success":
                    t["success_count"] = t.get("success_count", 0) + 1
                    t["consecutive_fail_count"] = 0
                    t["last_success_at"] = result.get("finished_at") or result["started_at"]
                    t["last_product_at"] = result.get("finished_at") or result["started_at"]
                else:
                    t["fail_count"] = t.get("fail_count", 0) + 1
                    t["consecutive_fail_count"] = t.get("consecutive_fail_count", 0) + 1
                    t["last_error"] = (result.get("error") or result.get("message") or "")[:300]
                if result.get("snapshot_age_hours") is not None:
                    t["snapshot_age_hours"] = result["snapshot_age_hours"]
                t["next_run"] = _calculate_next_run(t)
                break
        _save_tasks(tasks)

    return result


# 调度器后台线程
_scheduler_running = False
_scheduler_thread = None

def _scheduler_loop():
    """调度器主循环，每分钟检查一次"""
    global _scheduler_running
    while _scheduler_running:
        try:
            now = datetime.now()
            now_str = now.strftime("%Y-%m-%d %H:%M:%S")
            
            tasks = _load_tasks()
            for task in tasks:
                if not task.get("enabled", True):
                    continue
                if not task.get("next_run"):
                    continue
                
                # 检查是否到了执行时间。
                # 到点后的宽限窗口内才执行；过期太久（服务器刚启动/长时间关停）
                # 说明已错过规定时间，不做自动补发，只把 next_run 推进到下一个周期。
                # 错过的那份由用户在界面上手动补发。
                next_run = datetime.strptime(task["next_run"], "%Y-%m-%d %H:%M:%S")
                overdue_seconds = (now - next_run).total_seconds()
                if overdue_seconds < 0:
                    continue

                # 先推进 next_run（写回），避免重复触发
                with _FILE_LOCK:
                    tasks_update = _load_tasks()
                    for t in tasks_update:
                        if t["id"] == task["id"]:
                            t["next_run"] = _calculate_next_run(t)
                            break
                    _save_tasks(tasks_update)

                if overdue_seconds > CATCHUP_GRACE_SECONDS:
                    # 错过规定时间太久了，不补发，等下一个周期
                    print(f"[Scheduler] 跳过过期任务（超出宽限 {int(overdue_seconds)}s）: {task.get('name', task.get('id'))}")
                    continue

                # 执行任务（在新线程中执行，避免阻塞调度器）
                exec_thread = threading.Thread(target=_execute_task, args=(task,))
                exec_thread.daemon = True
                exec_thread.start()
        
        except Exception as e:
            print(f"[Scheduler] Error: {e}")

        # 每轮顺便补发一次失败的投递（网络恢复后不需要人工点补发）
        try:
            _auto_resend_pending()
        except Exception as e:
            print(f"[Scheduler] 自动补发异常: {e}")

        # 知识库模型闲时释放：ONNX embedding 常驻约 420MB + SenseVoice 约 300MB，闲着就还内存
        try:
            from services.ai import knowledge_base as _kb
            _kb.release_idle_models()
        except Exception as e:
            print(f"[Scheduler] 知识库模型释放异常: {e}")
        try:
            from services import speech as _speech
            _speech.release_idle()
        except Exception as e:
            print(f"[Scheduler] 语音识别模型释放异常: {e}")

        # 每分钟检查一次
        time.sleep(60)


def start_scheduler():
    """启动调度器"""
    global _scheduler_running, _scheduler_thread
    if _scheduler_running:
        return False
    
    _scheduler_running = True
    _scheduler_thread = threading.Thread(target=_scheduler_loop)
    _scheduler_thread.daemon = True
    _scheduler_thread.start()
    print("[Scheduler] 定时任务调度器已启动")
    return True


def stop_scheduler():
    """停止调度器"""
    global _scheduler_running
    _scheduler_running = False
    print("[Scheduler] 定时任务调度器已停止")
    return True


def get_task_health(user=None):
    """任务健康看板数据：成功率 / 连续失败 / 最近产物时间 / 数据新鲜度。"""
    from services import project_assistant as pa

    tasks = list_tasks(user) if user is not None else _load_tasks()
    logs = _load_logs()
    for t in tasks:
        try:
            snap = pa.load_snapshot(t.get("project_key"))
            t["snapshot_age_hours"] = pa.snapshot_age_hours(snap) if snap else None
        except Exception:
            t["snapshot_age_hours"] = None
    return reliability.health_summary(tasks, logs, stale_hours=SNAPSHOT_MAX_AGE_HOURS)


def get_scheduler_status():
    """获取调度器状态"""
    # 计算今日执行次数
    today_str = datetime.now().strftime("%Y-%m-%d")
    logs = _load_logs()
    today_runs = sum(1 for log in logs if log.get("started_at", "").startswith(today_str))
    
    return {
        "running": _scheduler_running,
        "total_tasks": len(_load_tasks()),
        "enabled_tasks": len([t for t in _load_tasks() if t.get("enabled", True)]),
        "today_runs": today_runs,
    }


def run_task_now(task_id):
    """立即执行指定任务"""
    task = get_task(task_id)
    if not task:
        return None, "任务不存在"

    with _running_lock:
        if task_id in _running_tasks:
            return task, "该任务正在执行中，请等本次完成后再看结果"

    # 在新线程中执行
    exec_thread = threading.Thread(target=_execute_task, args=(task,))
    exec_thread.daemon = True
    exec_thread.start()

    return task, "任务已触发执行"


_resend_lock = threading.Lock()
_last_resend = {}


def resend_notifications(task_id, channels=None):
    """只补发通知：读取最近一次成功执行的产物重发，不重跑任务、不新增笔记。

    返回 (results, error)；results 形如 {"email": {"ok": bool, "message": str}}。
    """
    task = get_task(task_id)
    if not task:
        return None, "任务不存在"

    wanted = [c for c in (channels or ["email", "feishu"]) if c in ("email", "feishu")]
    if not wanted:
        return None, "未指定要补发的通道"

    run = get_latest_run(task_id)
    if not run:
        return None, "没有可补发的执行记录：需要先成功执行一次，产物生成后才有内容可发"

    artifacts = run.get("artifacts") or {}
    started_at = run.get("started_at") or ""
    results = {}

    for channel in wanted:
        cooldown_key = (task_id, started_at, channel)
        now = time.time()
        with _resend_lock:
            if now - _last_resend.get(cooldown_key, 0) < 60:
                results[channel] = {"ok": False, "message": "刚刚已补发过，请 1 分钟后再试"}
                continue

        try:
            if channel == "email":
                recipients = task.get("email_recipients") or []
                if not recipients:
                    results[channel] = {"ok": False, "message": "任务没有配置收件人"}
                    continue
                path = artifacts.get("email_html")
                if not path or not os.path.exists(path):
                    results[channel] = {"ok": False, "message": "该期没有可用的邮件正文，请重新执行一次任务"}
                    continue
                with open(path, "r", encoding="utf-8") as f:
                    html_body = f.read()
                subject = f"【补发】{task.get('name') or task.get('type', '定时任务')}"
                ok, msg = _send_scheduler_email(recipients, subject, html_body)
                results[channel] = {"ok": ok, "message": "已补发" if ok else msg}
            else:
                if not task.get("feishu_notify"):
                    results[channel] = {"ok": False, "message": "任务未启用飞书通知"}
                    continue
                path = artifacts.get("feishu_text")
                if not path or not os.path.exists(path):
                    results[channel] = {"ok": False, "message": "该期没有可用的飞书内容，请重新执行一次任务"}
                    continue
                with open(path, "r", encoding="utf-8") as f:
                    text = f.read()
                ok, msg = _send_feishu_notification(
                    f"【补发】{task.get('name') or task.get('type', '定时任务')}",
                    text,
                    webhook_url=task.get("feishu_webhook", ""),
                    secret=task.get("feishu_secret", ""),
                )
                results[channel] = {"ok": ok, "message": "已补发" if ok else msg}
        except Exception as e:
            results[channel] = {"ok": False, "message": f"补发失败: {e}"}

        if results.get(channel, {}).get("ok"):
            with _resend_lock:
                _last_resend[cooldown_key] = now
        record_resend(task_id, started_at, channel,
                      results.get(channel, {}).get("ok", False),
                      results.get(channel, {}).get("message", ""))

    return results, None


# ------------------------------------------------------------------ 自动补发
# 开机后 1~3 分钟内触发日报时，DNS 还没就绪，邮件/飞书会整批失败。
# 报告、笔记都已经生成好了，重跑任务要再拉一次 eDART（十几分钟），
# 所以这里用落盘产物自动补发：3 / 12 / 30 分钟后各试一次。
AUTO_RESEND_DELAYS_MIN = (3, 12, 30)


def _update_log_delivery(task_id, started_at, channel, patch, message_suffix=None):
    """把某次执行记录的投递状态写回 logs.json。"""
    with _FILE_LOCK:
        logs = _load_logs()
        for lg in logs:
            if lg.get("task_id") == task_id and lg.get("started_at") == started_at:
                d = lg.setdefault("deliveries", {}).setdefault(channel, {})
                d.update(patch)
                lg["partial"] = any(
                    (v or {}).get("state") == "failed"
                    for v in (lg.get("deliveries") or {}).values())
                if message_suffix:
                    lg["message"] = (lg.get("message") or "") + message_suffix
                _atomic_write_json(LOGS_FILE, logs)
                return True
    return False


def _delivery_subject(task, started):
    """补发邮件主题：与首次发送保持一致，失败时退回任务名。"""
    report_cn = {"daily_report": "项目日报", "weekly_report": "项目周报"}.get(
        task.get("type"), "")
    if report_cn:
        label = _project_display_name(task.get("project_key")) or task.get("project_key", "")
        return f"【{report_cn}】{label} - {started.strftime('%Y-%m-%d')}"
    return f"【{task.get('name') or task.get('type', '定时任务')}】{started.strftime('%Y-%m-%d')}"


def _auto_resend_pending(now=None):
    """自动补发 24 小时内失败的投递，返回本次处理记录列表。"""
    now = now or datetime.now()
    cutoff = now - timedelta(hours=24)
    handled = []
    for lg in _load_logs()[:30]:
        if lg.get("status") != "success":
            continue
        task_id = lg.get("task_id")
        started_at = lg.get("started_at") or ""
        try:
            started = datetime.strptime(started_at, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if started < cutoff:
            continue
        deliveries = lg.get("deliveries") or {}
        artifacts = lg.get("artifacts") or {}
        for channel in ("email", "feishu"):
            d = deliveries.get(channel) or {}
            if d.get("state") != "failed":
                continue
            tries = int(d.get("auto_retry") or 0)
            if tries >= len(AUTO_RESEND_DELAYS_MIN):
                continue
            if now < started + timedelta(minutes=AUTO_RESEND_DELAYS_MIN[tries]):
                continue
            task = get_task(task_id)
            if not task:
                continue
            try:
                if channel == "email":
                    path = artifacts.get("email_html")
                    recipients = task.get("email_recipients") or []
                    if not path or not os.path.exists(path) or not recipients:
                        _update_log_delivery(task_id, started_at, channel, {
                            "auto_retry": len(AUTO_RESEND_DELAYS_MIN),
                            "reason": "缺少邮件产物或收件人，停止自动补发"})
                        continue
                    with open(path, "r", encoding="utf-8") as f:
                        body = f.read()
                    ok, msg = _send_scheduler_email(
                        recipients, _delivery_subject(task, started), body)
                else:
                    if not task.get("feishu_notify"):
                        _update_log_delivery(task_id, started_at, channel, {
                            "auto_retry": len(AUTO_RESEND_DELAYS_MIN),
                            "reason": "任务未启用飞书通知"})
                        continue
                    path = artifacts.get("feishu_text")
                    if not path or not os.path.exists(path):
                        _update_log_delivery(task_id, started_at, channel, {
                            "auto_retry": len(AUTO_RESEND_DELAYS_MIN),
                            "reason": "缺少飞书产物，停止自动补发"})
                        continue
                    with open(path, "r", encoding="utf-8") as f:
                        text = f.read()
                    ok, msg = _send_feishu_notification(
                        f"【定时任务通知】{task.get('name') or task.get('type')}", text,
                        webhook_url=task.get("feishu_webhook", ""),
                        secret=task.get("feishu_secret", ""))
            except Exception as e:
                ok, msg = False, f"自动补发异常: {e}"

            if ok:
                _stamp = now.strftime("%H:%M")
                _update_log_delivery(task_id, started_at, channel, {
                    "state": "ok", "auto_retry": tries,
                    "auto_resend_at": now.strftime("%Y-%m-%d %H:%M:%S"),
                    "reason": "自动补发成功"},
                    message_suffix=f"，{channel} 已于 {_stamp} 自动补发成功")
                # 补发成功后占住幂等键，避免同一天再被重复推送
                key = reliability.daily_key(task.get("type"), task.get("project_key"),
                                            channel=channel, day=started.strftime("%Y-%m-%d"))
                try:
                    reliability.claim(key, task_id, channel)
                except Exception as e:
                    logger.debug('补发后占位幂等键失败: %s', e)
                record_resend(task_id, started_at, channel, True, "自动补发成功")
            else:
                _update_log_delivery(task_id, started_at, channel, {
                    "auto_retry": tries + 1,
                    "last_auto_try": now.strftime("%Y-%m-%d %H:%M:%S"),
                    "reason": msg})
                record_resend(task_id, started_at, channel, False, msg)
            handled.append((task_id, channel, ok, msg))
            print(f"[Scheduler] 自动补发 {task_id}/{channel}: {'成功' if ok else msg}")
    return handled


def get_execution_stats(days=30):
    """获取执行统计数据（按日期分组，用于折线图）"""
    from collections import defaultdict
    from datetime import datetime, timedelta
    
    logs = _load_logs()
    
    # 按日期和任务类型统计
    daily_stats = defaultdict(lambda: {"total": 0, "success": 0, "failed": 0, "daily_report": 0, "weekly_report": 0})
    
    # 生成最近N天的日期
    today = datetime.now().date()
    date_list = []
    for i in range(days-1, -1, -1):
        d = today - timedelta(days=i)
        date_list.append(d.strftime("%Y-%m-%d"))
        daily_stats[d.strftime("%Y-%m-%d")]  # 初始化
    
    # 统计日志
    for log in logs:
        started_at = log.get("started_at", "")
        if started_at:
            try:
                log_date = started_at.split(" ")[0]
                if log_date in daily_stats:
                    daily_stats[log_date]["total"] += 1
                    if log.get("status") == "success":
                        daily_stats[log_date]["success"] += 1
                    else:
                        daily_stats[log_date]["failed"] += 1
                    
                    task_type = log.get("task_type", "")
                    if task_type == "daily_report":
                        daily_stats[log_date]["daily_report"] += 1
                    elif task_type == "weekly_report":
                        daily_stats[log_date]["weekly_report"] += 1
            except Exception:
                logger.debug("统计日志行失败，跳过 log_id=%s", log.get("id") or log.get("log_id"), exc_info=True)

    # 按日期排序
    sorted_dates = sorted(daily_stats.keys())
    
    return {
        "dates": sorted_dates,
        "total": [daily_stats[d]["total"] for d in sorted_dates],
        "success": [daily_stats[d]["success"] for d in sorted_dates],
        "failed": [daily_stats[d]["failed"] for d in sorted_dates],
        "daily_report": [daily_stats[d]["daily_report"] for d in sorted_dates],
        "weekly_report": [daily_stats[d]["weekly_report"] for d in sorted_dates],
    }


# 模块加载时补齐历史任务归属（幂等，只写一次文件）
_migrate_task_owners()

