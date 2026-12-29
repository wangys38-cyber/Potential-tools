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
import threading
import time
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
BASE_URL = os.environ.get('PT_DESKTOP_BASE', 'http://127.0.0.1:5000').rstrip('/')
TOKEN_FILE = 'desktop_token.json'
STATE_FILE = 'desktop_window_state.json'
SIZES = [(360, 520), (440, 640), (560, 780)]
DEFAULT_SIZE = (360, 520)
ICON_PATH = os.path.join(ROOT, 'static', 'desktop', 'agent.ico')
# v13.4.5：WebView2 空闲内存回收节奏（可用环境变量调参，便于测试）
IDLE_TRIM_FIRST_SECONDS = float(os.environ.get('PT_WV_TRIM_FIRST', '20'))     # 页面加载后首次空闲检查
IDLE_TRIM_INTERVAL = float(os.environ.get('PT_WV_TRIM_INTERVAL', '30'))      # 之后每 30 秒复查一次
IDLE_TRIM_MAX_CPU_SECONDS = float(os.environ.get('PT_WV_TRIM_MAX_CPU', '0.5'))  # 周期内窗口树 CPU 增量低于此值视为空闲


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


def _descendant_webview_pids(root_pid):
    """枚举本悬浮窗进程下的 WebView2 进程（浏览器/渲染/工具进程）。纯 ctypes 快照，不拉起子进程。"""
    try:
        import ctypes
        from ctypes import wintypes
        TH32CS_SNAPPROCESS = 0x2

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ('dwSize', wintypes.DWORD),
                ('cntUsage', wintypes.DWORD),
                ('th32ProcessID', wintypes.DWORD),
                ('th32DefaultHeapID', ctypes.c_size_t),
                ('th32ModuleID', wintypes.DWORD),
                ('cntThreads', wintypes.DWORD),
                ('th32ParentProcessID', wintypes.DWORD),
                ('pcPriClassBase', ctypes.c_long),
                ('dwFlags', wintypes.DWORD),
                ('szExeFile', wintypes.WCHAR * 260),
            ]

        k32 = ctypes.windll.kernel32
        k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if not snap or int(snap) == -1:
            return []
        pairs = []
        try:
            pe = PROCESSENTRY32W()
            pe.dwSize = ctypes.sizeof(pe)
            k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
            k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
            if k32.Process32FirstW(snap, ctypes.byref(pe)):
                while True:
                    pairs.append((int(pe.th32ProcessID), int(pe.th32ParentProcessID), pe.szExeFile))
                    if not k32.Process32NextW(snap, ctypes.byref(pe)):
                        break
        finally:
            k32.CloseHandle(snap)
        children = {}
        for pid, ppid, name in pairs:
            children.setdefault(ppid, []).append((pid, name))
        out, stack = [], [int(root_pid)]
        while stack:
            cur = stack.pop()
            for pid, name in children.get(cur, []):
                if 'msedgewebview2' in (name or '').lower():
                    out.append(pid)
                    stack.append(pid)
        return out
    except Exception as e:
        _log('枚举 WebView2 子进程失败: %s' % e)
        return []


def _webview_cpu_seconds(pids):
    """返回这些进程累计 CPU 秒数之和（内核+用户态），失败返回 None。"""
    try:
        import ctypes
        from ctypes import wintypes

        class FILETIME(ctypes.Structure):
            _fields_ = [('lo', wintypes.DWORD), ('hi', wintypes.DWORD)]

        k32 = ctypes.windll.kernel32
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.GetProcessTimes.argtypes = [wintypes.HANDLE, ctypes.POINTER(FILETIME), ctypes.POINTER(FILETIME),
                                        ctypes.POINTER(FILETIME), ctypes.POINTER(FILETIME)]
        total = 0.0
        for pid in pids or []:
            h = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
            if not h:
                continue
            try:
                c, e, k, u = FILETIME(), FILETIME(), FILETIME(), FILETIME()
                if k32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(k), ctypes.byref(u)):
                    total += (((k.hi << 32) | k.lo) + ((u.hi << 32) | u.lo)) / 1e7
            finally:
                k32.CloseHandle(h)
        return total
    except Exception:
        return None


def _trim_process_working_sets(pids):
    """把指定进程的物理常驻页交还系统（EmptyWorkingSet），不丢数据，下次访问自动换入。"""
    trimmed = 0
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        psapi = ctypes.windll.psapi
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        psapi.EmptyWorkingSet.argtypes = [wintypes.HANDLE]
        psapi.EmptyWorkingSet.restype = wintypes.BOOL
        for pid in pids or []:
            h = k32.OpenProcess(0x0400 | 0x0100, False, int(pid))  # QUERY_INFORMATION | SET_QUOTA
            if not h:
                continue
            try:
                if psapi.EmptyWorkingSet(h):
                    trimmed += 1
            finally:
                k32.CloseHandle(h)
    except Exception as e:
        _log('整理 WebView2 内存失败: %s' % e)
    return trimmed


def _start_webview_idle_trimmer(root_pid, stop_event):
    """后台线程：窗口空闲（CPU 几乎没有增长）时回收整棵 WebView2 进程树的工作集；正在对话/说话/播报时不打扰。"""
    def _run():
        debug = os.environ.get('PT_WV_TRIM_DEBUG', '') == '1'
        last_cpu = None
        last_log = 0.0
        wait = IDLE_TRIM_FIRST_SECONDS
        while not stop_event.wait(wait):
            wait = IDLE_TRIM_INTERVAL
            pids = _descendant_webview_pids(root_pid)
            cpu = _webview_cpu_seconds(pids) if pids else None
            if not pids or cpu is None:
                if debug:
                    _log('空闲检查：未找到 WebView2 进程或读不到 CPU（pids=%s）' % pids)
                last_cpu = None
                continue
            if last_cpu is None:  # 第一次采样只做基线，下一周期再看增量
                last_cpu = cpu
                if debug:
                    _log('空闲检查：建立基线 pids=%d cpu=%.2fs' % (len(pids), cpu))
                continue
            delta = max(0.0, cpu - last_cpu)
            last_cpu = cpu
            if debug:
                _log('空闲检查：pids=%d delta=%.2fs' % (len(pids), delta))
            if delta <= IDLE_TRIM_MAX_CPU_SECONDS:
                n = _trim_process_working_sets(pids)
                _trim_own_working_set()
                now = time.time()
                if n and now - last_log >= 600:  # 回收每 30 秒做一次，日志最多每 10 分钟记一条
                    last_log = now
                    _log('空闲内存整理：回收 %d 个 WebView2 进程（CPU 增量 %.2fs）' % (n, delta))

    t = threading.Thread(target=_run, name='wv-idle-trim', daemon=True)
    t.start()
    return t


def _window_state_path():
    return os.path.join(_runtime_dir(), STATE_FILE)


def load_window_state():
    """读取上次窗口位置/大小/置顶状态；无文件或损坏时返回空 dict。"""
    try:
        with open(_window_state_path(), encoding='utf-8') as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_window_state(state):
    try:
        path = _window_state_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as fh:
            json.dump(state, fh, ensure_ascii=False)
        os.replace(tmp, path)
    except Exception as e:
        _log('保存窗口状态失败: %s' % e)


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

    def __init__(self, state=None):
        self._window = None
        state = state or {}
        self._pinned = bool(state.get('pinned', True))
        try:
            idx = int(state.get('size_idx', 0))
        except Exception:
            idx = 0
        self._size_idx = idx if 0 <= idx < len(SIZES) else 0

    def snapshot(self):
        """要记住的界面状态：大小档位 + 是否置顶（不取窗口几何，避免 DPI 缩放导致的尺寸漂移）。"""
        return {'pinned': bool(self._pinned), 'size_idx': int(self._size_idx)}

    def _persist(self):
        st = self.snapshot()
        if st:
            save_window_state(st)

    def copy_text(self, text=''):
        """v13.12.8：悬浮窗内把回答写入系统剪贴板（WebView2 下 navigator.clipboard 可能被拒）。"""
        try:
            import ctypes
            from ctypes import wintypes
            text = str(text or '')
            if not text:
                return False
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
            kernel32.GlobalAlloc.restype = ctypes.c_void_p
            kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
            kernel32.GlobalLock.restype = ctypes.c_void_p
            kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
            user32.OpenClipboard.argtypes = [wintypes.HWND]
            user32.OpenClipboard.restype = wintypes.BOOL
            user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
            user32.SetClipboardData.restype = ctypes.c_void_p
            opened = False
            for _ in range(6):
                if user32.OpenClipboard(None):
                    opened = True
                    break
                time.sleep(0.04)
            if not opened:
                return False
            try:
                user32.EmptyClipboard()
                data = text.encode('utf-16-le') + b'\x00\x00'
                GMEM_MOVEABLE, CF_UNICODETEXT = 0x0002, 13
                h = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
                if not h:
                    return False
                p = kernel32.GlobalLock(h)
                if not p:
                    return False
                ctypes.memmove(p, data, len(data))
                kernel32.GlobalUnlock(h)
                return bool(user32.SetClipboardData(CF_UNICODETEXT, h))
            finally:
                user32.CloseClipboard()
        except Exception as e:
            _log('写入剪贴板失败: %s' % e)
            return False

    def save_export(self, filename='export.bin', b64data=''):
        """v13.12.8：悬浮窗内导出回答/文件，直接保存到用户「下载」文件夹并返回完整路径。"""
        try:
            import base64
            import re
            safe = re.sub(r'[\\/:*?"<>|\r\n]+', '_', os.path.basename(str(filename or 'export.bin'))).strip('.') or 'export.bin'
            folder = os.path.join(os.path.expanduser('~'), 'Downloads')
            os.makedirs(folder, exist_ok=True)
            path = os.path.join(folder, safe)
            raw = base64.b64decode(str(b64data or ''))
            with open(path, 'wb') as fh:
                fh.write(raw)
            return path
        except Exception as e:
            _log('导出文件保存失败: %s' % e)
            return ''

    def toggle_pin(self):
        new_state = not self._pinned
        try:
            hwnd = _top_hwnd_of(self._window)
            if not hwnd or not _set_window_topmost(hwnd, new_state):
                _log('切换置顶失败: 取窗口句柄或设置层级失败')
                return self._pinned
            self._pinned = new_state
            self._persist()
        except Exception as e:
            _log('切换置顶失败: %s' % e)
        return self._pinned

    def cycle_size(self):
        try:
            self._size_idx = (self._size_idx + 1) % len(SIZES)
            w, h = SIZES[self._size_idx]
            self._window.resize(int(w), int(h))
            self._persist()
            return [w, h]
        except Exception as e:
            _log('调整大小失败: %s' % e)
            return None

    def minimize(self):
        try:
            cb = getattr(self, '_hide_cb', None)
            if cb and cb():
                return  # v13.10.0：最小化改为收进系统托盘常驻
            self._window.minimize()
        except Exception as e:
            _log('最小化失败: %s' % e)

    def close(self):
        try:
            self._window.destroy()
        except Exception as e:
            _log('关闭失败: %s' % e)


def _set_window_topmost(hwnd, on_top):
    """v13.4.6：用 Win32 SetWindowPos 切换置顶。

    不能走 pywebview 的 window.on_top：它在 WinForms 里直接改 Form.TopMost，
    而 JS API 回调不在 UI 线程上，跨线程改 WinForms 属性会把 UI 线程锁死（点置顶就卡死）。
    SetWindowPos 带 NOACTIVATE/NOMOVE/NOSIZE，不触发激活与重排，可安全从回调线程调用。
    """
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
                                        ctypes.c_int, ctypes.c_int, wintypes.UINT]
        user32.SetWindowPos.restype = wintypes.BOOL
        after = ctypes.c_void_p(-1 if on_top else -2)  # HWND_TOPMOST / HWND_NOTOPMOST
        flags = 0x0001 | 0x0002 | 0x0010  # SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE
        return bool(user32.SetWindowPos(int(hwnd), after, 0, 0, 0, 0, flags))
    except Exception as e:
        _log('设置窗口置顶失败: %s' % e)
        return False


def _top_hwnd_of(window):
    """取悬浮窗顶层窗口句柄（WebView2 控件的 GA_ROOT 祖先）。"""
    try:
        import ctypes
        from ctypes import wintypes
        ctrl = window.native.webview
        hwnd_ctrl = int(ctrl.Handle.ToInt64())
        user32 = ctypes.windll.user32
        user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        user32.GetAncestor.restype = wintypes.HWND
        return int(user32.GetAncestor(hwnd_ctrl, 2) or 0)
    except Exception:
        return 0


# ==================== v13.10.0 语音助手 3.0：全局快捷键 + 托盘常驻 ====================
DEFAULT_HOTKEY = 'ctrl+alt+space'
_VK_MAP = {
    'space': 0x20, 'enter': 0x0D, 'return': 0x0D, 'tab': 0x09, 'esc': 0x1B, 'escape': 0x1B,
    'backspace': 0x08, 'delete': 0x2E, 'insert': 0x2D, 'home': 0x24, 'end': 0x23,
    'pageup': 0x21, 'pagedown': 0x22, 'left': 0x25, 'up': 0x26, 'right': 0x27, 'down': 0x28,
    '`': 0xC0, '-': 0xBD, '=': 0xBB, '[': 0xDB, ']': 0xDD, '\\': 0xDC, ';': 0xBA,
    "'": 0xDE, ',': 0xBC, '.': 0xBE, '/': 0xBF,
}
_MOD_ALT, _MOD_CONTROL, _MOD_SHIFT, _MOD_WIN, _MOD_NOREPEAT = 0x0001, 0x0002, 0x0004, 0x0008, 0x4000
WM_HOTKEY = 0x0312


def _parse_hotkey(spec):
    """解析 'ctrl+alt+space' 之类的快捷键为 (mods, vk, label)；非法返回 None。"""
    raw = str(spec or '').strip().lower()
    if not raw:
        return None
    parts = [p.strip() for p in raw.replace(' ', '').split('+') if p.strip()]
    if not parts:
        return None
    mods, vk, names = 0, None, []
    for p in parts:
        if p in ('ctrl', 'control'):
            mods |= _MOD_CONTROL; names.append('Ctrl')
        elif p == 'alt':
            mods |= _MOD_ALT; names.append('Alt')
        elif p == 'shift':
            mods |= _MOD_SHIFT; names.append('Shift')
        elif p in ('win', 'meta', 'super'):
            mods |= _MOD_WIN; names.append('Win')
        elif p in _VK_MAP:
            vk = _VK_MAP[p]; names.append(p.capitalize())
        elif len(p) == 1 and p.isalnum():
            vk = ord(p.upper()); names.append(p.upper())
        elif p.startswith('f') and p[1:].isdigit() and 1 <= int(p[1:]) <= 24:
            vk = 0x6F + int(p[1:]); names.append(p.upper())
    if vk is None or mods == 0:
        return None
    return mods | _MOD_NOREPEAT, vk, '+'.join(names)


def _start_hotkey_listener(on_press, spec=None, stop_event=None):
    """后台线程注册系统全局快捷键（RegisterHotKey），按下时回调 on_press()。

    返回实际生效的快捷键文案（如 'Ctrl+Alt+Space'）；注册失败返回 ''。
    """
    parsed = _parse_hotkey(spec or os.environ.get('PT_HOTKEY') or DEFAULT_HOTKEY)
    if not parsed:
        _log('全局快捷键配置非法，忽略：%r' % (spec or os.environ.get('PT_HOTKEY')))
        return ''
    mods, vk, label = parsed
    stop_event = stop_event or threading.Event()
    ready = threading.Event()
    state = {'ok': False}

    def _run():
        try:
            import ctypes
            from ctypes import wintypes
            user32 = ctypes.windll.user32
            user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
            user32.RegisterHotKey.restype = wintypes.BOOL
            user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
            user32.GetMessageW.restype = ctypes.c_int
            user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
            # 线程级注册（hwnd=None）：WM_HOTKEY 投递到本线程消息队列
            if not user32.RegisterHotKey(None, 1, mods, vk):
                _log('全局快捷键 %s 注册失败（可能已被其它程序占用）' % label)
                ready.set()
                return
            state['ok'] = True
            ready.set()
            _log('全局快捷键已注册：%s' % label)
            msg = wintypes.MSG()
            while not stop_event.is_set():
                r = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if r <= 0:
                    break
                if msg.message == WM_HOTKEY:
                    try:
                        on_press()
                    except Exception as e:  # noqa: BLE001
                        _log('快捷键回调异常: %s' % e)
            try:
                user32.UnregisterHotKey(None, 1)
            except Exception:
                pass
        except Exception as e:  # noqa: BLE001
            _log('快捷键监听线程异常: %s' % e)
            ready.set()

    t = threading.Thread(target=_run, name='pt-hotkey', daemon=True)
    t.start()
    ready.wait(2.0)
    return label if state['ok'] else ''


def _show_window(hwnd, window=None, fire_js=True):
    """把悬浮窗从托盘 / 最小化恢复到前台；可选触发网页里的语音回调。"""
    try:
        import ctypes
        user32 = ctypes.windll.user32
        if hwnd:
            user32.ShowWindow(int(hwnd), 9)  # SW_RESTORE
            try:
                user32.SetForegroundWindow(int(hwnd))
            except Exception:
                pass
        elif window is not None:
            try:
                window.show()
            except Exception:
                pass
        if fire_js and window is not None:
            try:
                window.evaluate_js('window.ptOnHotkey && window.ptOnHotkey()')
            except Exception as e:  # noqa: BLE001
                _log('触发网页语音回调失败（窗口已恢复）: %s' % e)
    except Exception as e:  # noqa: BLE001
        _log('恢复窗口失败: %s' % e)


def _hide_window(hwnd):
    try:
        import ctypes
        if hwnd:
            ctypes.windll.user32.ShowWindow(int(hwnd), 0)  # SW_HIDE
            return True
    except Exception as e:  # noqa: BLE001
        _log('隐藏到托盘失败: %s' % e)
    return False


class _TrayController:
    """系统托盘常驻（pystray + Pillow，图标复用 static/desktop/agent.ico）。"""

    def __init__(self, on_show, on_exit, hotkey_label='Ctrl+Alt+Space'):
        self._icon = None
        self._on_show = on_show
        self._on_exit = on_exit
        self._hotkey_label = hotkey_label or 'Ctrl+Alt+Space'
        self._alive = False

    def start(self):
        if self._alive:
            return True
        try:
            import pystray
            from PIL import Image
        except Exception as e:  # noqa: BLE001
            _log('托盘组件不可用（pystray/Pillow 未安装），最小化退回任务栏: %s' % e)
            return False
        try:
            if os.path.exists(ICON_PATH):
                image = Image.open(ICON_PATH)
            else:
                image = Image.new('RGB', (64, 64), (139, 108, 255))
            menu = pystray.Menu(
                pystray.MenuItem('显示悬浮窗', lambda icon, item: self._safe(self._on_show), default=True),
                pystray.MenuItem('退出', lambda icon, item: self._safe(self._on_exit)),
            )
            self._icon = pystray.Icon('PotentialToolsAssistant', image,
                                      f'智能体悬浮窗（{self._hotkey_label} 唤起）', menu)
            self._icon.run_detached()
            self._alive = True
            _log('系统托盘图标已启动')
            return True
        except Exception as e:  # noqa: BLE001
            _log('启动托盘图标失败: %s' % e)
            return False

    def _safe(self, fn):
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            _log('托盘菜单操作异常: %s' % e)

    def stop(self):
        try:
            if self._icon is not None:
                self._icon.stop()
        except Exception:
            pass
        self._alive = False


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
                    allow = args.PermissionKind == CoreWebView2PermissionKind.Microphone
                    try:
                        _cr = getattr(CoreWebView2PermissionKind, 'ClipboardRead', None)
                        if _cr is not None and args.PermissionKind == _cr:
                            allow = True
                    except Exception:
                        pass
                    if allow:
                        args.State = CoreWebView2PermissionState.Allow
                except Exception:
                    pass

            cw.PermissionRequested += _on_permission
            window._pt_perm_handler = _on_permission

            # v13.12.8：接管下载事件，让导出/附件下载在悬浮窗内真正落盘（不再点了没反应）
            try:
                def _on_download(sender, args):
                    try:
                        try:
                            name = os.path.basename(str(args.ResultFilePath or '')) or 'download.bin'
                        except Exception:
                            name = 'download.bin'
                        folder = os.path.join(os.path.expanduser('~'), 'Downloads')
                        os.makedirs(folder, exist_ok=True)
                        args.ResultFilePath = os.path.join(folder, name)
                        args.Handled = True
                        args.Cancel = False
                    except Exception as e:
                        _log('下载事件处理失败: %s' % e)

                cw.DownloadStarting += _on_download
                window._pt_download_handler = _on_download
            except Exception as e:
                _log('注册下载事件跳过: %s' % e)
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
    state = load_window_state()
    try:
        idx = int(state.get('size_idx', 0))
    except Exception:
        idx = 0
    if not (0 <= idx < len(SIZES)):
        idx = 0
    w, h = SIZES[idx]
    x = max(20, sw - w - 36)
    y = max(20, int((sh - h) / 2) - 40)
    pinned = bool(state.get('pinned', True))

    api = FloatingApi({'pinned': pinned, 'size_idx': idx})
    window = webview.create_window(
        '智能体',
        url,
        width=w, height=h, x=x, y=y,
        frameless=True,
        easy_drag=False,
        on_top=pinned,
        resizable=True,
        min_size=(300, 400),
        background_color='#eef2fb',  # v13.4.3 浅色玻璃主题的页面底色，避免启动瞬间闪黑
        js_api=api,
    )
    api._window = window
    trim_stop = threading.Event()
    loaded_once = {'v': False}
    hwnd_cache = {'v': 0}
    hotkey_stop = threading.Event()
    tray_holder = {'tray': None}

    def _safe_destroy():
        try:
            window.destroy()
        except Exception as e:  # noqa: BLE001
            _log('退出窗口失败: %s' % e)

    def _resolve_hwnd():
        if not hwnd_cache['v']:
            hwnd_cache['v'] = _top_hwnd_of(window)
        return hwnd_cache['v']

    def _on_hotkey():
        _show_window(_resolve_hwnd(), window, fire_js=True)

    hotkey_label = _start_hotkey_listener(_on_hotkey, stop_event=hotkey_stop)
    api.hotkey_label = hotkey_label

    tray = _TrayController(
        on_show=lambda: _show_window(_resolve_hwnd(), window, fire_js=True),
        on_exit=_safe_destroy,
        hotkey_label=hotkey_label or DEFAULT_HOTKEY.replace('ctrl', 'Ctrl').replace('alt', 'Alt').replace('space', 'Space'),
    )
    tray_holder['tray'] = tray
    tray.start()

    def _hide_to_tray():
        if not tray._alive:
            return False
        return _hide_window(_resolve_hwnd())

    api._hide_cb = _hide_to_tray

    def _tray_info():
        return {'hotkey': hotkey_label or '', 'default_hotkey': DEFAULT_HOTKEY,
                'tray': bool(tray._alive)}

    api.tray_info = _tray_info

    def _persist_state(*_args):
        try:
            save_window_state(api.snapshot())
        except Exception as e:
            _log('保存窗口状态失败: %s' % e)

    def _on_closing(*_args):
        trim_stop.set()
        hotkey_stop.set()
        try:
            tray.stop()
        except Exception:
            pass
        _persist_state()

    def _on_loaded():
        if loaded_once['v']:
            return
        loaded_once['v'] = True
        _configure_webview(window)
        hwnd_cache['v'] = _top_hwnd_of(window)
        _log('页面已加载: %s' % window.get_current_url())
        # 页面加载完后整理一次自身工作集（pywebview/.NET 启动阶段会留下不少可回收页）
        threading.Timer(6.0, _trim_own_working_set).start()
        # v13.4.5：后台空闲内存回收（覆盖 WebView2 浏览器/渲染/工具进程）
        _start_webview_idle_trimmer(os.getpid(), trim_stop)
        _persist_state()  # 首次运行也落盘一次，确保下次恢复档位/置顶
        if selftest:
            threading.Timer(8.0, lambda: window.destroy()).start()

    window.events.loaded += _on_loaded
    try:
        window.events.closing += _on_closing
    except Exception as e:
        _log('注册窗口事件失败: %s' % e)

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
    trim_stop.set()
    _log('悬浮窗已关闭')
    return 0


if __name__ == '__main__':
    sys.exit(main() or 0)