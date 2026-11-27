# -*- coding: utf-8 -*-
"""插电运行时阻止 Windows 自动进入待机。

定时任务依赖 Python 进程持续运行；Windows 在空闲 30 分钟后进入
Modern Standby 会挂起进程，导致 07:00 的日报任务错过触发窗口。

这里只在交流供电（插电）时持有 ES_SYSTEM_REQUIRED，允许屏幕关闭，
但阻止系统空闲睡眠；拔电后自动释放，避免消耗电池。
"""
import ctypes
import logging
import platform
import threading

logger = logging.getLogger(__name__)

_ES_CONTINUOUS = 0x80000000
_ES_SYSTEM_REQUIRED = 0x00000001

_thread = None
_stop_event = threading.Event()
_last_active = None


class _SystemPowerStatus(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_byte),
        ("BatteryFlag", ctypes.c_byte),
        ("BatteryLifePercent", ctypes.c_byte),
        ("SystemStatusFlag", ctypes.c_byte),
        ("BatteryLifeTime", ctypes.c_ulong),
        ("BatteryFullLifeTime", ctypes.c_ulong),
    ]


def _is_on_ac_power():
    """返回 True=插电，False=电池，None=读取失败。"""
    try:
        status = _SystemPowerStatus()
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
            return None
        return status.ACLineStatus == 1
    except Exception:
        return None


def _apply_state(active):
    try:
        flags = _ES_CONTINUOUS | (_ES_SYSTEM_REQUIRED if active else 0)
        result = ctypes.windll.kernel32.SetThreadExecutionState(flags)
        if not result:
            logger.warning("SetThreadExecutionState 调用失败，防待机未生效")
        return bool(result)
    except Exception as exc:
        logger.warning("设置防待机状态失败: %s", exc)
        return False


def _loop():
    global _last_active
    while not _stop_event.is_set():
        active = _is_on_ac_power() is True
        if active != _last_active:
            if _apply_state(active):
                if active:
                    logger.info("检测到交流供电，已启用防待机守护（允许关屏，不阻止定时任务）")
                else:
                    logger.info("当前未使用交流供电，已释放防待机守护")
            _last_active = active
        elif active:
            # 每 30 秒重申一次，避免电源策略或系统更新重置状态
            _apply_state(True)
        _stop_event.wait(30)


def start_keep_awake():
    """启动守护线程；仅 Windows 生效，重复调用不会创建多个线程。"""
    global _thread
    if platform.system() != "Windows":
        return None
    if _thread is not None and _thread.is_alive():
        return _thread
    _stop_event.clear()
    _thread = threading.Thread(target=_loop, name="keep-awake", daemon=True)
    _thread.start()
    logger.info("防待机守护线程已启动")
    return _thread
