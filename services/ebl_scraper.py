"""Looker Studio EBL 抓取器。

Looker Studio 报表需要 Google 登录，且页面数据在跨域 iframe 中渲染。
抓取使用一个独立的 Chrome profile（data/ebl_browser_profile）：
- 定时任务用 headless 复用该 profile；
- 登录窗口用正常 Chrome 打开同一 profile，用户完成 Google 登录后 cookie 持久化。
"""
import json
import os
import re
import socket
import subprocess
import time
import urllib.request
from datetime import datetime

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROFILE_DIR = os.path.join(BASE_DIR, "data", "ebl_browser_profile")
os.makedirs(PROFILE_DIR, exist_ok=True)

from services.ebl_data import PROJECTS  # noqa: E402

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
            continue
    return False


def _normalize_update_time(raw):
    text = str(raw or "").strip()
    if not text:
        return ""
    for fmt in ("%m/%d/%Y %I:%M:%S %p", "%m/%d/%Y %H:%M:%S", "%m/%d/%Y %I:%M %p", "%m/%d/%Y %H:%M"):
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d %H:%M")
        except Exception:
            continue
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


def _chart_in_page(page):
    """从报表页读取 EBL 图表。

    2026-11 起 Looker Studio 把图表标题留在主页面、固件标签和数值放进子 iframe，
    两者不在同一帧；因此先按同帧旧结构匹配，再把主页面标题与子帧数据拼接解析。
    """
    page_text = _page_text(page)
    chart_frame_texts = []
    for frame in page.frames:
        try:
            text = frame.locator("body").inner_text(timeout=2500) or ""
        except Exception:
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


def _wait_for_chart(page, timeout=45):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _looks_like_login(page):
            return None, "auth_required", ""
        parsed, text = _chart_in_page(page)
        if parsed:
            return parsed, "ok", text
        try:
            page.wait_for_timeout(1000)
        except Exception:
            break
    return None, "parse_failed", ""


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
                parsed, status, text = _wait_for_chart(page, timeout=timeout)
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
                message = "未在报表中找到 EBL 固件对比图"
                return {
                    "status": "parse_failed", "error_type": "parse_failed",
                    "message": message,
                    "duration_sec": round(time.time() - started, 1),
                }
            finally:
                try:
                    context.close()
                except Exception:
                    pass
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
                            continue
                    parsed, status, _text = _wait_for_chart(page, timeout=3)
                    if status == "ok":
                        ok = True
                        message = f"登录成功，已读取 {len(parsed.get('series') or [])} 个固件"
                        break
                    if status == "parse_failed" and not _looks_like_login(page):
                        # 页面还没渲染完 / 报表仍在校验登录，继续等
                        pass
                    time.sleep(2)
            finally:
                try:
                    browser.close()
                except Exception:
                    pass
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
                    proc.kill()
        except Exception:
            pass
    return {"ok": ok, "message": message}
