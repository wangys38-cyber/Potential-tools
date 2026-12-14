"""静默异常的统一出口（ROADMAP 13.0 / P1-1）。

分级口径
--------
critical     数据生成、投递、EBL 抓取、快照落盘。出问题必须留下 ``warning``，
             并带上"哪一步、哪个项目、哪个文件"这类可定位的上下文。
best-effort  收尾、清理、可选的页面解析。允许不中断流程，但必须 ``debug`` 留痕，
             不允许出现 ``except Exception: pass``。

守护
----
``tests/test_silent_except_guard.py`` 用 AST 扫描 ``services/``、``routes/`` 与根目录，
宽泛捕获（``except:`` / ``except Exception``）且函数体只有 ``pass`` / ``continue``
的写法会被直接判失败；存量白名单只减不增。
"""

from __future__ import annotations

import logging
from contextlib import contextmanager
from typing import Any, Callable, TypeVar

T = TypeVar("T")

CRITICAL = "warning"
BEST_EFFORT = "debug"

_FALLBACK_LOGGER = logging.getLogger("potential.safe")


def _log(level: str, tag: str, logger: logging.Logger | None, exc_info: bool = True) -> None:
    target = logger or _FALLBACK_LOGGER
    numeric = logging.getLevelName(str(level).upper())
    if not isinstance(numeric, int):
        numeric = logging.DEBUG
    if not target.isEnabledFor(numeric):
        return
    target.log(numeric, "%s 失败，已忽略", tag, exc_info=exc_info)


def swallow(
    fn: Callable[..., T],
    *args: Any,
    tag: str,
    level: str = BEST_EFFORT,
    default: Any = None,
    logger: logging.Logger | None = None,
    **kwargs: Any,
) -> Any:
    """执行 ``fn``，异常时按级别留痕并返回 ``default``。"""
    try:
        return fn(*args, **kwargs)
    except Exception:  # noqa: BLE001 - 这里是唯一的宽泛捕获入口
        _log(level, tag, logger)
        return default


@contextmanager
def log_swallowed(tag: str, level: str = BEST_EFFORT, logger: logging.Logger | None = None):
    """``with log_swallowed("ebl.scroll"):`` —— 块内异常被记录后吞掉。"""
    try:
        yield
    except Exception:  # noqa: BLE001 - 同上
        _log(level, tag, logger)