'genie.host.logfile — 无控制台入口的输出去处（本层唯一一处 open 日志）。'
from __future__ import annotations

import atexit
import os
import sys

__all__ = ["redirect_std_streams"]

def redirect_std_streams(path: str):
    '把 stdout/stderr 接到 `path`（追加、行缓冲），返回日志文件对象。'
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    log = open(path, "a", encoding="utf-8", errors="replace", buffering=1)
    sys.stdout = log
    sys.stderr = log
    atexit.register(log.close)
    return log
