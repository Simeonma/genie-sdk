"""genie.host.script — the editor document + its file binding.

**编辑器是编辑器，文件是文件（2026-12-03 站长拍，推翻 M6「打字即存」）**：
打字只进缓冲（本对象内存，与 agent 共享的同一份——它就是"编辑器里
的那份稿"）；磁盘上的 ``script.py`` 只在**显式 Save / Save As / Open**
时被碰。Ctrl+S = Save 的快捷形式，不再是"同一动作的仪式版"。

- 缓冲 = 唯一活稿（host 进程内存）：打字防抖写它、agent ``edit_script``
  写它、刷新/退焦回填读它；host 重启即丢（手动存盘的固有代价）。
- 文件 = 显式检查点：``save(path=None)`` 落盘（带 path = 另存，目标
  跟随）；``open_as`` 读文件入缓冲（目标跟随）。脏标 = 缓冲 ≠ 上次
  落盘内容，供 GUI 头部显示。
- last-writer-wins、焦点不回填（hold）的既有纪律不变。
"""
from __future__ import annotations

from pathlib import Path

__all__ = ["ScriptState"]


class ScriptState:
    """All state of the editor backend: bound file + buffer text + version
    number (monotonically increasing on write; the browser uses it to decide
    "whether to apply this backfill")."""

    def __init__(self, workspace, filename: str = "script.py"):
        self.path = Path(workspace) / filename
        # 启动默认绑定 case 的 script.py：存在则读入缓冲（初始即干净），
        # 不存在 = 空缓冲（Save 会创建它——绑定关系 GUI 头部明示）。
        self._text = (self.path.read_text(encoding="utf-8")
                      if self.path.exists() else "")
        self._saved = self._text                 # 上次落盘内容（脏标的对照物）
        self.version = 1 if self._text else 0

    def write(self, text: str) -> int:
        """打字防抖 / agent 整份替换：只进缓冲，不碰磁盘。"""
        self._text = str(text)
        self.version += 1
        return self.version

    def save(self, text=None, path=None) -> str:
        """显式落盘：text 给定 = 先入缓冲（防抖未 flush 时 Ctrl+S 不写旧
        字），缺省 = 落当前缓冲；path 给定 = 另存（目标跟随）。返回落盘
        路径。"""
        if text is not None:
            self.write(text)
        if path:
            self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(self._text, encoding="utf-8")
        self._saved = self._text
        return str(self.path)

    def read(self, *, focused: bool) -> dict:
        """One backfill tick: focused → hold（焦点纪律不变）；unfocused →
        缓冲 + 版本 + 绑定路径 + 脏标（GUI 头部 / agent 读面消费）。"""
        if focused:
            return {"hold": True, "version": self.version,
                    "path": str(self.path), "dirty": self._text != self._saved}
        return {"text": self._text, "version": self.version,
                "path": str(self.path), "dirty": self._text != self._saved}

    def open_as(self, path) -> int:
        """Open / save as（文件侧）：读文件入缓冲 + 目标跟随；文件不存在
        = 空缓冲（新文件的起点，显式 Save 落盘）。"""
        self.path = Path(path)
        self._text = (self.path.read_text(encoding="utf-8")
                      if self.path.exists() else "")
        self._saved = self._text
        self.version += 1
        return self.version
