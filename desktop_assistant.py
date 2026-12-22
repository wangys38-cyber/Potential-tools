"""桌面悬浮窗智能体（Potential-tools）

一个常驻桌面的无边框置顶小窗，内嵌「智能知识库 / 统一智能体」页面：
- 自动确保本地服务（127.0.0.1:5000）已启动
- 每次启动生成本机随机 token，经 /desktop/entry 免密切到本机账号（不挤掉浏览器端会话）
- 支持语音提问、流式回答、边出字边语音播报（网页内已有能力）
- 自绘标题栏：拖动、置顶切换、窗口大小切换、最小化、关闭

运行：D:\\Potential-tools\\venv\\Scripts\\pythonw.exe D:\\Potential-tools\\desktop_assistant.py
调试自检：python desktop_assistant.py --selftest   （打开 6 秒后自动关闭）
"""
import json
import os
import secrets
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
BASE_URL = os.environ.get('PT_DESKTOP_BASE', 'http://127.0.0.1:5000').rstrip('/')
TOKEN_FILE = 'desktop_token.json'
SIZES = [(360, 520), (440, 640), (560, 780)]
DEFAULT_SIZE = (360, 520)
ICON_PATH = os.path.join(ROOT, 'static', 'desktop', 'agent.ico')


def _runtime_dir():
    env = os.environ.get('DB_DIR', '').strip()
    return env if env else os.path.join(ROOT, 'data')


_WV2_ARGS = (
    '--autoplay-policy=no-user-gesture-required '
    # v13.4.2 省内存：纯文本界面不需要 GPU 进程（独立 GPU 进程约 150MB），用进程内软件渲染
    '--disable-gpu --in-process-gpu '
    '--renderer-process-limit=1 --js-flags=--max-old-space-size=64 '
    '--disable-background-networking --disable-component-update --disable-domain-reliability '
    '--disable-sync --disable-breakpad --no-first-run --disable-extensions '
    '--disable-features=msSmartScreenProtection,msWebOOUI,msPdfOOUI,msEdgeTranslate,msEdgeCollections,msEdgeShoppingAssistant '
    '--disk-cache-size=20000000 --media-cache-size=10000000'
)


def _trim_own_working_set():
    """把悬浮窗进程里已释放的堆页还给系统（Windows EmptyWorkingSet + heapmin）。"""
    try:
        import ctypes
        import gc
        from ctypes import wintypes
        gc.collect()
        kernel32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        psapi.EmptyWorkingSet.argtypes = [wintypes.HANDLE]
        psapi.EmptyWorkingSet.restype = wintypes.BOOL
        psapi.EmptyWorkingSet(kernel32.GetCurrentProcess())
        try:
            import msvcrt
            msvcrt.heapmin()
        except Exception:
            pass
    except Exception as e:
        _log('整理悬浮窗内存失败: %s' % e)


def _log(msg):
    try:
        log_dir = os.path.join(ROOT, 'logs')
        os.makedirs(log_dir, exist_ok=True)
        with open(os.path.join(log_dir, 'desktop_assistant.log'), 'a', encoding='utf-8') as fh:
            fh.write('[%s] %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), msg))
    except Exception:
        pass


def _health(timeout=1.5):
    try:
        with urllib.request.urlopen(BASE_URL + '/health', timeout=timeout) as resp:
            if resp.status == 200:
                return json.loads(resp.read().decode('utf-8', 'ignore'))
    except Exception:
        return None
    return None


def _ensure_server(wait_seconds=45):
    """服务没起来就拉起静默启动脚本，并等 /health 可用。"""
    if _health():
        return True
    bat = os.path.join(ROOT, '静默启动.bat')
    try:
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        subprocess.Popen(['cmd', '/c', bat], cwd=ROOT, creationflags=flags,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        _log('服务未运行，已触发静默启动')
    except Exception as e:
        _log('启动服务失败: %s' % e)
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        if _health():
            return True
        time.sleep(1.0)
    return False


def _pick_user_id():
    env_uid = os.environ.get('PT_DESKTOP_USER_ID', '').strip()
    if env_uid.isdigit():
        return int(env_uid)
    db_path = os.path.join(_runtime_dir(), 'users.db')
    try:
        con = sqlite3.connect(db_path)
        try:
            row = con.execute(
                "SELECT id FROM users WHERE COALESCE(is_admin, 0) = 1 AND COALESCE(deleted_at, 0) = 0 ORDER BY id LIMIT 1"
            ).fetchone()
            if row:
                return int(row[0])
            row = con.execute("SELECT id FROM users ORDER BY id LIMIT 1").fetchone()
            if row:
                return int(row[0])
        finally:
            con.close()
    except Exception as e:
        _log('读取用户失败，回退 user_id=1: %s' % e)
    return 1


def write_desktop_token():
    """写入本机随机 token，供 /desktop/entry 校验。原子替换避免读到半截文件。"""
    token = secrets.token_urlsafe(32)
    uid = _pick_user_id()
    path = os.path.join(_runtime_dir(), TOKEN_FILE)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as fh:
        json.dump({'token': token, 'user_id': uid, 'created_at': time.time()}, fh)
    os.replace(tmp, path)
    return token


def _single_instance_lock(name='PotentialTools.DesktopAssistant'):
    """Windows 命名互斥量：重复双击快捷方式时只保留一个悬浮窗，返回句柄（需保持引用）。"""
    try:
        import ctypes
        handle = ctypes.windll.kernel32.CreateMutexW(None, False, name)
        ERROR_ALREADY_EXISTS = 183
        if ctypes.windll.kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
            _log('已有悬浮窗在运行，本次启动退出')
            return None
        return handle
    except Exception as e:
        _log('单实例锁创建失败（继续启动）: %s' % e)
        return True


def _pick_free_port():
    s = socket.socket()
    try:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]
    finally:
        s.close()


def _screen_geometry():
    try:
        import ctypes
        user32 = ctypes.windll.user32
        return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    except Exception:
        return 1920, 1080


class FloatingApi:
    """暴露给网页的窗口控制接口：window.pywebview.api.*"""

    def __init__(self):
        self._window = None
        self._pinned = True
        self._size_idx = 0

    def toggle_pin(self):
        try:
            self._window.on_top = not self._pinned
            self._pinned = not self._pinned
        except Exception as e:
            _log('切换置顶失败: %s' % e)
        return self._pinned

    def cycle_size(self):
        try:
            self._size_idx = (self._size_idx + 1) % len(SIZES)
            w, h = SIZES[self._size_idx]
            self._window.resize(int(w), int(h))
            return [w, h]
        except Exception as e:
            _log('调整大小失败: %s' % e)
            return None

    def minimize(self):
        try:
            self._window.minimize()
        except Exception as e:
            _log('最小化失败: %s' % e)

    def close(self):
        try:
            self._window.destroy()
        except Exception as e:
            _log('关闭失败: %s' % e)


def _apply_window_chrome(window):
    """给无边框窗口设置任务栏图标 + Win11 圆角。"""
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        ctrl = window.native.webview
        hwnd_ctrl = int(ctrl.Handle.ToInt64())
        user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        user32.GetAncestor.restype = wintypes.HWND
        hwnd = user32.GetAncestor(hwnd_ctrl, 2)  # GA_ROOT
        if not hwnd:
            return
        if os.path.exists(ICON_PATH):
            IMAGE_ICON, LR_LOADFROMFILE, WM_SETICON = 1, 0x10, 0x80
            user32.LoadImageW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                          ctypes.c_int, ctypes.c_int, wintypes.UINT]
            user32.LoadImageW.restype = wintypes.HANDLE
            user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user32.SendMessageW.restype = wintypes.LPARAM
            hsmall = user32.LoadImageW(0, ICON_PATH, IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
            hbig = user32.LoadImageW(0, ICON_PATH, IMAGE_ICON, 32, 32, LR_LOADFROMFILE)
            if hsmall:
                user32.SendMessageW(hwnd, WM_SETICON, 0, hsmall)
            if hbig:
                user32.SendMessageW(hwnd, WM_SETICON, 1, hbig)
        try:  # Win11 圆角（旧系统忽略）
            prefer = ctypes.c_int(2)  # DWMWCP_ROUND
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(prefer), 4)
        except Exception:
            pass
        try:  # v13.4.3：强制浅色窗口（玻璃主题），不跟随系统深色模式
            light = ctypes.c_int(0)  # DWMWA_USE_IMMERSIVE_DARK_MODE = 0
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(light), 4)
        except Exception:
            pass
    except Exception as e:
        _log('设置窗口图标/圆角失败: %s' % e)


def _configure_webview(window):
    """在 UI 线程上配置 WebView2：自动放行麦克风权限、去掉默认右键菜单与状态栏、设置图标。"""
    try:
        from System import Action
        ctrl = window.native.webview
    except Exception as e:
        _log('取 WebView2 控件失败: %s' % e)
        return

    def _apply():
        try:
            from Microsoft.Web.WebView2.Core import CoreWebView2PermissionKind, CoreWebView2PermissionState
            cw = ctrl.CoreWebView2

            def _on_permission(sender, args):
                try:
                    if args.PermissionKind == CoreWebView2PermissionKind.Microphone:
                        args.State = CoreWebView2PermissionState.Allow
                except Exception:
                    pass

            cw.PermissionRequested += _on_permission
            window._pt_perm_handler = _on_permission
            try:
                cw.Settings.AreDefaultContextMenusEnabled = False
                cw.Settings.IsStatusBarEnabled = False
            except Exception:
                pass
            try:  # v13.4.2：低内存模式，降低 WebView2 渲染进程的工作集
                from Microsoft.Web.WebView2.Core import CoreWebView2MemoryUsageTargetLevel
                cw.MemoryUsageTargetLevel = CoreWebView2MemoryUsageTargetLevel.Low
            except Exception as e:
                _log('设置 WebView2 低内存模式跳过: %s' % e)
        except Exception as e:
            _log('WebView2 配置失败（麦克风按默认策略）: %s' % e)
        _apply_window_chrome(window)

    try:
        ctrl.Invoke(Action(_apply))
    except Exception as e:
        _log('UI 线程调用失败: %s' % e)
        _apply()


def main():
    selftest = '--selftest' in sys.argv
    os.environ.setdefault('WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS', _WV2_ARGS)
    _log('悬浮窗启动')
    _lock = None
    if not selftest:
        _lock = _single_instance_lock()
        if _lock is None:
            return 0
    try:
        import webview
    except Exception as e:
        _log('导入 pywebview 失败: %s' % e)
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, '缺少桌面窗口组件 pywebview，请运行：\nvenv\\Scripts\\pip install pywebview', '智能体悬浮窗', 0x10)
        except Exception:
            pass
        return 1

    if not _ensure_server():
        _log('服务启动超时，仍尝试打开窗口（窗口内会显示登录/错误页）')
    token = write_desktop_token()
    url = '%s/desktop/entry?token=%s' % (BASE_URL, token)

    sw, sh = _screen_geometry()
    w, h = DEFAULT_SIZE
    x = max(20, sw - w - 36)
    y = max(20, int((sh - h) / 2) - 40)

    api = FloatingApi()
    window = webview.create_window(
        '智能体',
        url,
        width=w, height=h, x=x, y=y,
        frameless=True,
        easy_drag=False,
        on_top=True,
        resizable=True,
        min_size=(300, 400),
        background_color='#eef2fb',  # v13.4.3 浅色玻璃主题的页面底色，避免启动瞬间闪黑
        js_api=api,
    )
    api._window = window

    def _on_loaded():
        _configure_webview(window)
        _log('页面已加载: %s' % window.get_current_url())
        import threading
        # 页面加载完后整理一次工作集（pywebview/.NET 启动阶段会留下不少可回收页）
        threading.Timer(6.0, _trim_own_working_set).start()
        if selftest:
            threading.Timer(8.0, lambda: window.destroy()).start()

    window.events.loaded += _on_loaded

    storage = os.path.join(os.environ.get('LOCALAPPDATA') or os.path.expanduser('~'), 'PotentialTools', 'webview')
    try:
        os.makedirs(storage, exist_ok=True)
        webview.start(gui='edgechromium', debug=False, private_mode=False, storage_path=storage)
    except Exception as e:
        _log('窗口运行异常，尝试默认参数兜底: %s' % e)
        try:
            webview.start()
        except Exception as e2:
            _log('启动窗口失败: %s' % e2)
            return 2
    _log('悬浮窗已关闭')
    return 0


if __name__ == '__main__':
    sys.exit(main() or 0)