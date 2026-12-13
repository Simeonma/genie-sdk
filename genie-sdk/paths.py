'genie.paths — host 与 agent 共用的叶子：状态目录的住所（`GENIE_HOME`）、门牌、预设的缺省与文件头。'
from __future__ import annotations

import json
import os

__all__ = ["home", "plate", "host_state", "cred", "model", "studio_log",
           "library", "read_json", "read_plate", "DEFAULT_PLATE",
           "SESSION_TOKEN_HEADER", "DEFAULT_PRESET", "preset_head"]

_DEFAULT_HOME = os.path.join("~", ".genie")

def home() -> str:
    '状态目录：`GENIE_HOME` 或 `~/.genie`。'
    raw = os.environ.get("GENIE_HOME") or ""
    return os.path.expanduser(raw.strip() or _DEFAULT_HOME)

def plate() -> str:
    'Studio 门牌（`{pid, port, token, workspace?}`），单实例判活靠它。'
    return os.path.join(home(), "studio.json")

def host_state() -> str:
    'host 的跨启动状态（2026-12-01 起只有一件：`workspace`）。'
    return os.path.join(home(), "host.json")

def cred() -> str:
    '云端 token 仓（0600）。'
    return os.path.join(home(), "credentials.json")

def model() -> str:
    '大模型接入配置（`base_url` / `api_key` / `model`，0600；Q141：用户自己的 key）。'
    return os.path.join(home(), "model.json")

def studio_log() -> str:
    '`genie-studio`（无控制台入口）的日志：没有 stdout，启动信息与失败都落这里。'
    return os.path.join(home(), "logs", "studio.log")

def library() -> str:
    '用户自己的 n-k 材料库（`GENIE_HOME/library/`，每份一个 `.yml`）。'
    return os.path.join(home(), "library")

def read_json(path, default=None):
    '盘上的 JSON 文件 → 对象；缺文件 / 读不了 / 不是 JSON → ``default``。'
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default

def read_plate(path) -> dict | None:
    '读门牌；没有牌 / 坏牌 → ``None``。'
    data = read_json(str(path))
    return data if isinstance(data, dict) else None

#: 门牌的缺省路径（import 时的值）
DEFAULT_PLATE = plate()

#: 本地 session token 的头名：host 认它，agent 带它
SESSION_TOKEN_HEADER = "X-Genie-Session-Token"

#: 没有另选预设的对话用这一份（`agent/presets/` 里的同名文件）
DEFAULT_PRESET = "standard"

def preset_head(lines) -> dict:
    '预设文件头里的 ``key: value`` 行 → 表（头框怎么认由读的人定）。'
    head = {}
    for ln in lines:
        key, sep, value = ln.partition(":")
        if sep:
            head[key.strip()] = value.strip()
    return head
