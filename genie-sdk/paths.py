"""genie.paths — 本机 Genie 状态目录的**唯一住所**（`GENIE_HOME`）。

一处事实：Studio 牌子、host 工作区、云端凭据三个文件都住在同一个 home 下；
home 默认 `~/.genie`，`GENIE_HOME` 环境变量可整体搬家（2026-12-01 站长拍：
开发树与仿真树同机并行，各自一套牌子 / workspace / 凭据，互不抢）。

只给路径，不读写——读写在各自的模块（host/app.py、host/cred.py、agent）。
这几个值**不缓存**：`home()` 每次读环境变量，测试与嵌入式调用可按需切换。
"""
from __future__ import annotations

import os

__all__ = ["home", "plate", "host_state", "cred", "model", "studio_log",
           "library"]

_DEFAULT_HOME = os.path.join("~", ".genie")


def home() -> str:
    """状态目录：`GENIE_HOME` 或 `~/.genie`。"""
    raw = os.environ.get("GENIE_HOME") or ""
    return os.path.expanduser(raw.strip() or _DEFAULT_HOME)


def plate() -> str:
    """Studio 门牌（`{pid, port, token, workspace?}`），单实例判活靠它。"""
    return os.path.join(home(), "studio.json")


def host_state() -> str:
    """host 的跨启动状态（2026-12-01 起只有一件：`workspace`）。"""
    return os.path.join(home(), "host.json")


def cred() -> str:
    """云端 token 仓（0600）。"""
    return os.path.join(home(), "credentials.json")


def model() -> str:
    """大模型接入配置（`base_url` / `api_key` / `model`，0600；Q141：用户自己的 key）。

    与云 token 分开住：一个是网关身份，一个是模型身份，清一个不该带走另一个。"""
    return os.path.join(home(), "model.json")


def studio_log() -> str:
    """`genie-studio`（无控制台入口）的日志：没有 stdout，启动信息与失败都落这里。"""
    return os.path.join(home(), "logs", "studio.log")


def library() -> str:
    """用户自己的 n-k 材料库（`GENIE_HOME/library/`，每份一个 `.yml`）。

    与随包内置库（`resources/materials/`，只读）合并成一个库：同名时
    用户库优先（用户的测量数据遮蔽内置版本）。Studio 的 Manage library
    只增删这里，包内库永不被写。"""
    return os.path.join(home(), "library")
