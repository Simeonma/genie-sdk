"""genie.host.logfile — 无控制台入口的输出去处（本层唯一一处 open 日志）。

`genie-studio.exe` 装成 Windows 子系统：`sys.stdout` / `sys.stderr` 是 None，
`print` 静默丢弃。Studio 的启动行（端口 / 版本 / workspace / 牌子）和启动
失败原因必须留得下来，所以 GUI 入口（`host/cli.py:studio_main`）把两路输出
接到 `genie.paths.studio_log()`（`~/.genie/logs/studio.log`，追加）。

cli 本身仍然零 `open(`（三禁令之一：cli 只 parse + 调主人 + print），
落盘在这一个模块里。
"""
from __future__ import annotations

import atexit
import os
import sys

__all__ = ["redirect_std_streams"]


def redirect_std_streams(path: str):
    """把 stdout/stderr 接到 `path`（追加、行缓冲），返回日志文件对象。"""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    log = open(path, "a", encoding="utf-8", errors="replace", buffering=1)
    sys.stdout = log
    sys.stderr = log
    atexit.register(log.close)
    return log
