"""Looker Studio EBL 抓取器。

Looker Studio 报表需要 Google 登录，且页面数据在跨域 iframe 中渲染。
抓取使用一个独立的 Chrome profile（data/ebl_browser_profile）：
- 定时任务用 headless 复用该 profile；
- 登录窗口用正常 Chrome 打开同一 profile，用户完成 Google 登录后 cookie 持久化。
"""
import json
import logging
import os
import re
import socket
import subprocess
import time
import urllib.request
from datetime import datetime

from services.ebl_data import PROJECTS  # noqa: E402

logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROFILE_DIR = os.path.join(BASE_DIR, "data", "ebl_browser_profile")
os.makedirs(PROFILE_DIR, exist_ok=True)

CHART_TITLE = "The improvement comparison of each firmware of EBL75th compared to the previous firmware"
FIRMWARE_RE = re.compile(r"^v\d+(?:\.\d+)+$")
NUMBER_RE = re.compile(r"^-?\d+(?:\.\d+)?$")


def _chrome_path():
    candidates = [
        os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"), "Google", "Chrome", "Application", "chrome.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "Application", "chrome.exe"),
    ]
    for path in candidates:
        if path and os.path.exists(path):
            return path
    return ""


def profile_exists():
    try:
        return bool(os.listdir(PROFILE_DIR))
    except Exception:
        return False


def profile_in_use():
    """独立 profile 是否被登录窗口占用；占用时不能再启动 headless 拉取。"""
    key = os.path.abspath(PROFILE_DIR).lower()
    try:
        import psutil
    except Exception:
        return False
    for proc in psutil.process_iter(["name", "cmdline"]):
        try:
            name = (proc.info.get("name") or "").lower()
            if name not in ("chrome.exe", "chrome"):
                continue
            cmdline = " ".join(proc.info.get("cmdline") or []).replace("/", "\\").lower()
            if key in cmdline and "--type=" not in cmdline:
                return True
        except Exception:
            logger.debug("读取进程信息失败，跳过 pid=%s", getattr(proc, "pid", "?"), exc_info=True)
            continue
    return False


def _normalize_update_time(raw):
    text = str(raw or "").strip()
    if not text:
        return ""
    # 页面常在时间后附带 "(Some items on the page have not been updated)" 之类的说明，先剥离
    text = re.sub(r"\s*\(.*$", "", text).strip()
    for fmt in ("%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y %H:%M:%S", "%m/%d/%Y %I:%M %p", "%m/%d/%Y %H:%M"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            continue
    # 兜底：从任意前后缀里抠出 11/25/2026 4:51:50 PM
    match = re.search(r"(\d{1,2}/\d{1,2}/\d{4})\s+(\d{1,2}:\d{2}(?::\d{2})?\s*(?:AM|PM|am|pm)?)", text)
    if match:
        return _normalize_update_time(f"{match.group(1)} {match.group(2)}")
    return text


def parse_report_text(text):
    """从 Looker 报表纯文本中解析固件序列。

    真实页面里图表文本顺序为：轴刻度 → 75th_day → 12 个固件标签 → 12 个值。
    因此先锁定第一段连续固件标签，再读取其后的连续数值；数量必须一致。
    """
    text = str(text or "")
    if CHART_TITLE not in text:
        return None
    section = text.split(CHART_TITLE, 1)[1]
    lines = [line.strip() for line in section.splitlines() if line.strip()]
    start = None
    for i, line in enumerate(lines):
        if FIRMWARE_RE.match(line):
            start = i
            break
    if start is None:
        return None
    labels = []
    i = start
    while i < len(lines) and FIRMWARE_RE.match(lines[i]):
        labels.append(lines[i])
        i += 1
    if len(labels) < 2:
        return None
    values = []
    while i < len(lines) and NUMBER_RE.match(lines[i]) and len(values) < len(labels):
        values.append(float(lines[i]))
        i += 1
    if len(values) != len(labels):
        return None
    series = [
        {"firmware": label, "ebl75_days": round(value, 2), "record_count": None}
        for label, value in zip(labels, values)
    ]
    return {"series": series, "chart_title": CHART_TITLE, "data_updated": _extract_update_time(text)}


def _extract_update_time(text):
    match = re.search(r"Data Last Updated:\s*([^\n]+)", text or "")
    return _normalize_update_time(match.group(1)) if match else ""


def _page_text(page):
    try:
        return page.locator("body").inner_text(timeout=2500) or ""
    except Exception:
        return ""


def _looks_like_login(page):
    try:
        url = (page.url or "").lower()
        title = (page.title() or "").lower()
    except Exception:
        return False
    if "accounts.google.com" in url or "servicelogin" in url:
        return True
    if any(token in title for token in ("sign in", "登录", "choose an account", "选择帐号", "选择账号")):
        return True
    text = _page_text(page).lower()
    login_markers = ("sign in with google", "使用 google 账号登录", "登录以继续", "choose an account", "选择帐号")
    return any(marker in text for marker in login_markers)


def _report_ready(page):
    """报表页是否已经加载出来（用于判断登录是否完成）。

    Atlas 等项目的报表里没有 EBL75th 对比图，之前把“图表解析成功”当作登录成功判据，
    会导致登录窗口一直挂着不关；这里改为“已登录且报表导航/图表标题已渲染”。
    """
    if _looks_like_login(page):
        return False
    text = _page_text(page)
    if not text:
        return False
    markers = ("Share", "主页", "Data Last Updated", "The improvement comparison")
    return sum(1 for marker in markers if marker in text) >= 2


VEGA_LINE_JS = r"""
() => {
  const out = {axis: null, labels: [], lines: []};
  const axisG = [...document.querySelectorAll('g')].find(g => (g.getAttribute('aria-label')||'').startsWith('Y-axis titled'));
  if (axisG) {
    const ticks = [...axisG.querySelectorAll('line')].map(l => {
      const m = (l.getAttribute('transform')||'').match(/translate\([^,]+,\s*([-\d.]+)\)/);
      return m ? parseFloat(m[1]) : null;
    }).filter(v => v !== null);
    out.axis = {label: axisG.getAttribute('aria-label') || '', ticks};
  }
  const xG = [...document.querySelectorAll('g')].find(g => (g.getAttribute('aria-label')||'').startsWith('X-axis for a discrete scale'));
  if (xG) {
    const label = xG.getAttribute('aria-label') || '';
    const i = label.indexOf('values:');
    if (i >= 0) out.labels = label.slice(i + 7).split(',').map(s => s.trim()).filter(Boolean);
  }
  document.querySelectorAll('g').forEach(g => {
    const cls = g.getAttribute('class') || '';
    if (!/^mark-line role-mark line\d+$/.test(cls)) return;
    const p = g.querySelector('path');
    if (!p) return;
    const d = p.getAttribute('d') || '';
    const pts = [...d.matchAll(/[ML]([-\d.]+),([-\d.]+)/g)].map(m => [parseFloat(m[1]), parseFloat(m[2])]);
    out.lines.push({cls, stroke: (p.getAttribute('stroke') || '').toLowerCase(), points: pts});
  });
  return out;
}
"""


def _scroll_report(page, step=600):
    """Looker 图表是懒加载的，逐步下滚能触发下面的图渲染。"""
    try:
        page.evaluate(
            "(step) => { const m = document.querySelector('.mainBlock');"
            " if (m) { m.scrollTop = Math.min(m.scrollHeight, m.scrollTop + step); } }",
            step,
        )
    except Exception:
        logger.debug("报表滚动失败，图表可能未完全加载", exc_info=True)


def _vega_line_chart(page, project):
    """按纵轴刻度反算折线图数值，支持同一个图里有多条系列时只取指定颜色。"""
    hint = (project.get("firmware_hint") or "").lower()
    want_color = (project.get("series_color") or "").lower()
    page_text = _page_text(page)
    for frame in page.frames:
        try:
            info = frame.evaluate(VEGA_LINE_JS)
        except Exception:
            logger.debug("vega 图读取失败，跳过该 frame=%s", getattr(frame, "url", ""), exc_info=True)
            continue
        if not isinstance(info, dict):
            continue
        labels = [str(x) for x in (info.get("labels") or [])]
        lines = [x for x in (info.get("lines") or []) if x.get("points")]
        axis = info.get("axis") or {}
        if len(labels) < 2 or not lines:
            continue
        if hint and not all(hint in label.lower() for label in labels):
            continue
        match = re.search(r"values from (-?[\d.]+) to (-?[\d.]+)", axis.get("label") or "")
        # 同一页还有 EBL50th 的同类折线，纵轴标题不含 75th 的直接跳过
        if "75th" not in (axis.get("label") or ""):
            continue
        ticks = sorted(set(axis.get("ticks") or []))
        if not match or len(ticks) < 2 or ticks[-1] == ticks[0]:
            continue
        low, high = float(match.group(1)), float(match.group(2))
        span = ticks[-1] - ticks[0]
        chosen = next((ln for ln in lines if want_color and ln.get("stroke") == want_color), None)
        if chosen is None:
            chosen = max(lines, key=lambda ln: len(ln["points"]))
        points = chosen.get("points") or []
        if len(points) != len(labels):
            continue
        values = [round(high - ((y - ticks[0]) / span) * (high - low), 2) for _x, y in points]
        return {
            "series": [
                {"firmware": label, "ebl75_days": value, "record_count": None}
                for label, value in zip(labels, values)
            ],
            "chart_title": project.get("chart") or CHART_TITLE,
            "data_updated": _extract_update_time(page_text),
        }
    return None


def _chart_in_page(page, project=None):
    """从报表页读取 EBL 图表。

    2026-11 起 Looker Studio 把图表标题留在主页面、固件标签和数值放进子 iframe，
    两者不在同一帧；因此先按同帧旧结构匹配，再把主页面标题与子帧数据拼接解析。
    """
    if project and project.get("extract") == "vega_line":
        parsed = _vega_line_chart(page, project)
        if parsed:
            return parsed, "vega"
    page_text = _page_text(page)
    chart_frame_texts = []
    for frame in page.frames:
        try:
            text = frame.locator("body").inner_text(timeout=2500) or ""
        except Exception:
            logger.debug("frame 文本读取失败，跳过 frame=%s", getattr(frame, "url", ""), exc_info=True)
            continue
        if CHART_TITLE in text:
            parsed = parse_report_text(text)
            if parsed:
                return parsed, text
        if "75th_day" in text:
            chart_frame_texts.append(text)

    for text in chart_frame_texts:
        parsed = parse_report_text(CHART_TITLE + "\n" + text)
        if parsed:
            if not parsed.get("data_updated"):
                parsed["data_updated"] = _extract_update_time(page_text)
            return parsed, text

    if CHART_TITLE in page_text and chart_frame_texts:
        combined = page_text + "\n" + "\n".join(chart_frame_texts)
        parsed = parse_report_text(combined)
        if parsed:
            return parsed, combined
    return None, ""


def _wait_for_chart(page, timeout=45, project=None):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _looks_like_login(page):
            return None, "auth_required", ""
        parsed, text = _chart_in_page(page, project)
        if parsed:
            return parsed, "ok", text
        _scroll_report(page)
        try:
            page.wait_for_timeout(1000)
        except Exception:
            break
    # 超时也要把页面文本带回，上层据此区分“空页/未登录”和“报表结构不符”
    return None, "parse_failed", _page_text(page)


def _launch_browser(playwright, headless=True):
    kwargs = dict(
        user_data_dir=PROFILE_DIR,
        headless=headless,
        locale="zh-CN",
        viewport={"width": 1440, "height": 1000} if headless else None,
        args=["--no-first-run", "--no-default-browser-check", "--disable-blink-features=AutomationControlled"],
        ignore_default_args=["--enable-automation"],
    )
    if not kwargs["viewport"]:
        kwargs.pop("viewport")
    chrome = _chrome_path()
    if chrome:
        kwargs["channel"] = "chrome"
    try:
        return playwright.chromium.launch_persistent_context(**kwargs)
    except Exception:
        kwargs.pop("channel", None)
        return playwright.chromium.launch_persistent_context(**kwargs)


def fetch_project(project_key, headless=True, timeout=50):
    """抓取指定项目 EBL 数据。返回 status=ok / auth_required / parse_failed / error。"""
    project = PROJECTS.get(project_key)
    if not project:
        return {"status": "error", "error_type": "not_configured", "message": "项目未配置 EBL 数据源"}
    if profile_in_use():
        return {
            "status": "auth_required", "error_type": "auth_required",
            "message": "EBL 登录窗口仍打开，请完成 Google 登录并等待窗口自动关闭后再同步",
            "duration_sec": 0,
        }
    started = time.time()
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        return {"status": "error", "error_type": "source_unavailable", "message": f"Playwright 未安装：{exc}"}

    try:
        with sync_playwright() as p:
            context = _launch_browser(p, headless=headless)
            try:
                page = context.pages[0] if context.pages else context.new_page()
                # Looker Studio 是 SPA，domcontentloaded 常被 Google 资源拖到 60s 以上；
                # 用 commit 先拿到导航结果，再轮询页面内容判断登录或图表，避免直接超时失败。
                try:
                    page.goto(project["report_url"], wait_until="commit", timeout=30000)
                except Exception as exc:
                    if "Timeout" not in type(exc).__name__ and "Timeout" not in str(exc):
                        raise
                page.wait_for_timeout(2500)
                page_url = (page.url or "").lower()
                if page_url.startswith("about:") or "chrome-error" in page_url:
                    return {
                        "status": "error", "error_type": "source_unavailable",
                        "message": "无法打开 Looker Studio 报表页，请检查网络或代理后重试",
                        "duration_sec": round(time.time() - started, 1),
                    }
                if _looks_like_login(page):
                    return {
                        "status": "auth_required", "error_type": "auth_required",
                        "message": "Looker Studio 需要 Google 登录，或登录会话已失效",
                        "duration_sec": round(time.time() - started, 1),
                    }
                parsed, status, text = _wait_for_chart(page, timeout=timeout, project=project)
                if status == "ok":
                    return {
                        "status": "ok",
                        "series": parsed["series"],
                        "chart_title": parsed["chart_title"],
                        "data_updated": parsed.get("data_updated") or "",
                        "duration_sec": round(time.time() - started, 1),
                    }
                if status == "auth_required":
                    return {
                        "status": "auth_required", "error_type": "auth_required",
                        "message": "Looker Studio 跳转到 Google 登录，需用户登录",
                        "duration_sec": round(time.time() - started, 1),
                    }
                if status == "parse_failed" and not text:
                    return {
                        "status": "auth_required", "error_type": "auth_required",
                        "message": "Looker Studio 报表页为空，可能需要 Google 登录或登录会话已失效",
                        "duration_sec": round(time.time() - started, 1),
                    }
                message = "未在报表中找到 EBL75th 逐固件对比图（该报表可能只提供其它 EBL 口径）"
                return {
                    "status": "parse_failed", "error_type": "parse_failed",
                    "message": message,
                    "duration_sec": round(time.time() - started, 1),
                }
            finally:
                try:
                    context.close()
                except Exception:
                    logger.warning("关闭 Looker 浏览器上下文失败，可能残留进程", exc_info=True)
    except Exception as exc:
        return {
            "status": "error", "error_type": "source_unavailable",
            "message": f"打开 Looker Studio 失败：{exc}",
            "duration_sec": round(time.time() - started, 1),
        }


def _free_port():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def _wait_cdp(port, timeout=30):
    deadline = time.time() + timeout
    url = f"http://127.0.0.1:{port}/json/version"
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.4)
    return False


def open_login_window(project_key, timeout_sec=600):
    """用正常 Chrome 打开报表并等待用户登录；成功后 cookie 写入独立 profile。"""
    project = PROJECTS.get(project_key)
    if not project:
        return {"ok": False, "message": "项目未配置 EBL 数据源"}
    chrome = _chrome_path()
    if not chrome:
        return {"ok": False, "message": "未找到本机 Chrome，请安装 Google Chrome 后重试"}

    port = _free_port()
    args = [
        chrome,
        f"--user-data-dir={PROFILE_DIR}",
        f"--remote-debugging-port={port}",
        "--no-first-run",
        "--no-default-browser-check",
        "--start-maximized",
        project["report_url"],
    ]
    try:
        proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as exc:
        return {"ok": False, "message": f"启动 Chrome 失败：{exc}"}

    ok = False
    message = "登录超时，请重新打开登录窗口"
    try:
        if not _wait_cdp(port, timeout=30):
            return {"ok": False, "message": "Chrome 调试端口未就绪，请重试"}
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
            try:
                context = browser.contexts[0] if browser.contexts else browser.new_context()
                deadline = time.time() + timeout_sec
                while time.time() < deadline:
                    try:
                        pages = [p for p in context.pages if not p.is_closed()]
                    except Exception:
                        pages = []
                    if not pages:
                        message = "登录窗口已关闭，未检测到 Google 登录"
                        break
                    page = pages[0]
                    for item in pages:
                        try:
                            if project["report_url"] in (item.url or ""):
                                page = item
                                break
                        except Exception:
                            logger.debug("读取登录窗口页面 URL 失败，跳过", exc_info=True)
                            continue
                    parsed, status, _text = _wait_for_chart(page, timeout=3, project=project)
                    if status == "ok":
                        ok = True
                        message = f"登录成功，已读取 {len(parsed.get('series') or [])} 个固件"
                        break
                    if status == "parse_failed" and _report_ready(page):
                        ok = True
                        message = "登录成功，报表页面已加载"
                        break
                    time.sleep(2)
            finally:
                try:
                    browser.close()
                except Exception:
                    logger.debug("关闭登录浏览器失败", exc_info=True)
    except Exception as exc:
        message = f"等待登录时出错：{exc}"
    finally:
        try:
            if proc.poll() is None:
                time.sleep(2)
                proc.terminate()
                try:
                    proc.wait(timeout=8)
                except Exception:
                    logger.debug("登录 Chrome 未在 8 秒内退出，强制结束", exc_info=True)
                    proc.kill()
        except Exception:
            logger.warning("终止登录 Chrome 进程失败，可能残留 pid=%s", proc.pid, exc_info=True)
    return {"ok": ok, "message": message}
