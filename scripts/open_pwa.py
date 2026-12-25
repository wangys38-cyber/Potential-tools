#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""桌面「工具集 — Potential Tools」图标启动器。

以前这个桌面图标是 Chrome 网页应用快捷方式，只会直接打开 http://127.0.0.1:5000，
服务没在跑时只会显示"无法访问此网站"。改为用 pythonw 静默执行本脚本：
  1. /health 探活；服务没在运行就调用「静默启动.bat」拉起 app.py；
  2. 等 /health 就绪（冷启动约 20~30 秒，最多等 120 秒）；
  3. 用 Chrome 应用模式打开工具集页面。
"""
import json
import os
import subprocess
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE_URL = 'http://127.0.0.1:5000'
CHROME_PROXY = r'C:\Program Files\Google\Chrome\Application\chrome_proxy.exe'
APP_ID = 'dpckklemgligkjpihmopkkknllapmclp'
WAIT_SECONDS = 120


def _health(timeout=1.5):
    try:
        with urllib.request.urlopen(BASE_URL + '/health', timeout=timeout) as resp:
            if resp.status == 200:
                return json.loads(resp.read().decode('utf-8', 'ignore'))
    except Exception:
        return None
    return None


def ensure_server(wait_seconds=WAIT_SECONDS):
    """服务未运行则触发静默启动，并等待 /health 可用。"""
    if _health():
        return True
    bat = os.path.join(ROOT, '静默启动.bat')
    try:
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        subprocess.Popen(['cmd', '/c', bat], cwd=ROOT, creationflags=flags,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        if _health():
            return True
        time.sleep(0.5)
    return False


def open_app():
    """用 Chrome 应用窗口模式打开工具集页面。"""
    if not os.path.exists(CHROME_PROXY):
        return False
    try:
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        subprocess.Popen(
            [CHROME_PROXY, '--profile-directory=Default', '--app-id=' + APP_ID],
            cwd=os.path.dirname(CHROME_PROXY), creationflags=flags,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        return True
    except Exception:
        return False


def show_app_window(wait_seconds=12):
    """Chrome 恢复上次窗口状态时可能把应用窗口开成最小化，这里主动还原并置前。"""
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        found = []

        def _cb(hwnd, _lparam):
            try:
                if not user32.IsWindowVisible(hwnd):
                    return True
                n = user32.GetWindowTextLengthW(hwnd)
                if n <= 0:
                    return True
                buf = ctypes.create_unicode_buffer(n + 1)
                user32.GetWindowTextW(hwnd, buf, n + 1)
                title = buf.value
                if '工具集' in title or 'Potential Tools' in title:
                    found.append(int(hwnd))
            except Exception:
                pass
            return True

        cb = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(_cb)
        deadline = time.time() + wait_seconds
        while time.time() < deadline:
            found.clear()
            user32.EnumWindows(cb, 0)
            if found:
                break
            time.sleep(0.3)
        if not found:
            return False
        hwnd = found[0]
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:
        return False


if __name__ == '__main__':
    ensure_server()
    open_app()
    show_app_window()