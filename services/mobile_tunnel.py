# -*- coding: utf-8 -*-
"""手机远程访问用的公网 HTTPS 隧道（v13.4.1）。

只装在电脑上，手机端不需要装任何 App：
- 用系统自带 OpenSSH 客户端连 localhost.run，反向转发 80 → 本机 127.0.0.1:5000
- localhost.run 自带 HTTPS 终止，给一个 https://xxxx.lhr.life 链接
- 链接在手机浏览器打开即有安全上下文，网页录音 / 语音播报 / 流式回答全部可用
- 无账号会话每次启动链接会变；控制台 /mobile 每次都会展示新二维码
- desired 状态写在 data/mobile_tunnel.json，服务重启后自动把隧道拉起来
"""
import json
import logging
import os
import re
import subprocess
import sys
import threading
import time

logger = logging.getLogger(__name__)
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_FILE = 'mobile_tunnel.json'
_URL_RE = re.compile(r'https://[A-Za-z0-9][A-Za-z0-9.\-]*\.lhr\.life')
_ANSI_RE = re.compile(r'\x1b\[[0-9;]*[A-Za-z]')

_lock = threading.Lock()
_proc = None
_url = ''
_error = ''
_last_lines = []


def runtime_dir():
    env = os.environ.get('DB_DIR', '').strip()
    return env if env else os.path.join(ROOT, 'data')


def _state_path():
    return os.path.join(runtime_dir(), STATE_FILE)


def _ssh_exe():
    if os.name == 'nt':
        cand = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'OpenSSH', 'ssh.exe')
        if os.path.exists(cand):
            return cand
        return 'ssh.exe'
    return 'ssh'


def _known_hosts():
    return os.path.join(runtime_dir(), 'known_hosts_lhr')


def _read_state():
    try:
        with open(_state_path(), 'r', encoding='utf-8') as fh:
            return json.load(fh) or {}
    except Exception:
        return {}


def _save_state(desired):
    try:
        os.makedirs(runtime_dir(), exist_ok=True)
        with open(_state_path(), 'w', encoding='utf-8') as fh:
            json.dump({'desired': bool(desired), 'url': _url or '',
                       'pid': getattr(_proc, 'pid', None),
                       'updated_at': time.time()}, fh)
    except Exception:
        logger.debug('写入隧道状态文件失败', exc_info=True)


def _kill_pid(pid):
    try:
        if not pid:
            return
        if os.name == 'nt':
            subprocess.run(['taskkill', '/PID', str(pid), '/F'],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0), timeout=5)
        else:
            os.kill(int(pid), 9)
    except Exception:
        logger.debug('结束旧隧道进程失败 pid=%s', pid, exc_info=True)


def extract_url(text):
    """从隧道输出里提取公网 HTTPS 地址。"""
    m = _URL_RE.search(_ANSI_RE.sub('', str(text or '')))
    return m.group(0) if m else ''


def _reader(proc):
    global _url, _error, _last_lines, _proc
    try:
        for raw in iter(proc.stdout.readline, b''):
            line = _ANSI_RE.sub('', raw.decode('utf-8', 'ignore')).strip()
            if not line:
                continue
            _last_lines.append(line[:300])
            _last_lines = _last_lines[-20:]
            if not _url:
                u = extract_url(line)
                if u:
                    _url = u
                    _error = ''
                    _save_state(True)
            low = line.lower()
            if not _url and ('permission denied' in low or 'timed out' in low
                             or 'could not resolve' in low or 'connection refused' in low):
                _error = line[:260]
    except Exception as e:
        _error = str(e)[:260]
    finally:
        try:
            proc.wait(timeout=1)
        except Exception:
            logger.debug('等待隧道进程退出超时', exc_info=True)
        if _proc is proc:
            if not _url and not _error:
                tail = _last_lines[-1] if _last_lines else 'ssh 隧道已退出'
                _error = tail[:260]
            # 进程意外退出：清掉 url，下次状态查询能看到不在运行
            _url = ''
            _save_state(False)


def start(port=None, wait_seconds=25):
    """启动隧道并等待公网 URL（同步，最多等 wait_seconds 秒）。"""
    global _proc, _url, _error, _last_lines
    port = int(port or os.environ.get('PORT', 5000))
    with _lock:
        if _proc is not None and _proc.poll() is None:
            # 已经在启动/运行中，直接等结果
            pass
        else:
            exe = _ssh_exe()
            if not exe:
                _error = '未找到 ssh 客户端（Windows 请在“可选功能”里启用 OpenSSH 客户端）'
                return status()
            try:
                os.makedirs(runtime_dir(), exist_ok=True)
            except Exception:
                logger.debug('创建运行目录失败', exc_info=True)
            old = _read_state().get('pid')
            if old and old != getattr(_proc, 'pid', None):
                _kill_pid(old)
            _url = ''
            _error = ''
            _last_lines = []
            cmd = [
                exe, '-T',
                '-o', 'StrictHostKeyChecking=accept-new',
                '-o', 'UserKnownHostsFile=' + _known_hosts(),
                '-o', 'BatchMode=yes',
                '-o', 'ConnectTimeout=15',
                '-o', 'ServerAliveInterval=30',
                '-o', 'ServerAliveCountMax=3',
                '-o', 'ExitOnForwardFailure=yes',
                '-R', '80:127.0.0.1:%d' % port,
                'nokey@localhost.run',
            ]
            flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0
            _proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, cwd=ROOT, creationflags=flags)
            _save_state(True)
            t = threading.Thread(target=_reader, args=(_proc,), daemon=True)
            t.start()
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        if _url:
            return status()
        p = _proc
        if p is None or p.poll() is not None:
            if not _error:
                _error = (_last_lines[-1] if _last_lines else '隧道启动失败（ssh 已退出）')[:260]
            return status()
        time.sleep(0.25)
    return status()


def stop():
    """关闭隧道（同时把 desired 置为 false，服务重启后不再自动拉起）。"""
    global _proc, _url, _error
    with _lock:
        p = _proc
        _proc = None
        _url = ''
        _error = ''
        if p is not None and p.poll() is None:
            try:
                p.terminate()
                p.wait(timeout=5)
            except Exception:
                try:
                    _kill_pid(p.pid)
                except Exception:
                    logger.debug('强杀隧道进程失败', exc_info=True)
    _save_state(False)
    return status()


def status():
    """返回隧道状态（供 /api/mobile/status 展示）。"""
    global _proc, _url, _error
    p = _proc
    running = bool(p is not None and p.poll() is None)
    if p is not None and not running:
        # 进程已退出：清掉，避免一直显示“运行中”
        if _proc is p:
            _proc = None
            _url = ''
    return {
        'running': running,
        'starting': bool(running and not _url),
        'url': _url if running else '',
        'error': '' if (running and _url) else (_error or ''),
    }


def start_if_desired():
    """服务启动时调用：上次开着隧道就自动在后台拉起（不阻塞启动）。"""
    try:
        if not _read_state().get('desired'):
            return
    except Exception:
        return
    threading.Thread(target=lambda: start(wait_seconds=30), daemon=True).start()