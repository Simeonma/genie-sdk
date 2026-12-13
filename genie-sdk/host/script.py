'genie.host.script — the editor document + its file binding.'
from __future__ import annotations

from pathlib import Path

__all__ = ["ScriptState"]

class ScriptState:
    'All state of the editor backend: bound file + buffer text + version number (monotonically increasing on write; the browser uses it to decide "whether to apply …'
    def __init__(self, workspace, filename: str = "script.py"):
        self.path = Path(workspace) / filename
        # 启动默认绑定 case 的 script.py：存在则读入缓冲（初始即干净），
        # 不存在 = 空缓冲（Save 会创建它——绑定关系 GUI 头部明示）。
        self._load()
        self.version = 1 if self._text else 0

    def _load(self) -> None:
        self._text = (self.path.read_text(encoding="utf-8")
                      if self.path.exists() else "")
        self._saved = self._text                 # 上次落盘内容（脏标的对照物）

    def write(self, text: str) -> int:
        '打字防抖 / agent 整份替换：只进缓冲，不碰磁盘。'
        self._text = str(text)
        self.version += 1
        return self.version

    def save(self, text=None, path=None) -> str:
        '显式落盘：text 给定 = 先入缓冲（防抖未 flush 时 Ctrl+S 不写旧 字），缺省 = 落当前缓冲；path 给定 = 另存（目标跟随）。返回落盘 路径。'
        if text is not None:
            self.write(text)
        if path:
            self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(self._text, encoding="utf-8")
        self._saved = self._text
        return str(self.path)

    def read(self, *, focused: bool) -> dict:
        'One backfill tick: focused → hold（焦点纪律不变）；unfocused → 缓冲 + 版本 + 绑定路径 + 脏标（GUI 头部 / agent 读面消费）。'
        state = {"version": self.version, "path": str(self.path),
                 "dirty": self._text != self._saved}
        return {"hold": True, **state} if focused else {"text": self._text, **state}

    def open_as(self, path) -> int:
        'Open / save as（文件侧）：读文件入缓冲 + 目标跟随；文件不存在 = 空缓冲（新文件的起点，显式 Save 落盘）。'
        self.path = Path(path)
        self._load()
        self.version += 1
        return self.version
