"genie.agent.history — the model's context, on disk (Q144)."
from __future__ import annotations

import json
from pathlib import Path

__all__ = ["History", "KEEP_RESULTS", "OMITTED", "INTERRUPTED"]

KEEP_RESULTS = 6          #: tool results sent in full per request
OMIT_ABOVE = 200          #: chars — a shorter old result is left as it is
OMITTED = "[older tool output omitted — run it again if you need it]"
INTERRUPTED = ("[interrupted: the run stopped before this action finished; "
               "its result is unknown — run it again if you still need it]")

def _read(path: Path) -> list[dict]:
    messages: list[dict] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue                      # a half-written last line: read again next time
        if isinstance(ev, dict):
            messages.append(ev)
    return messages

def repair(messages: list[dict]) -> list[dict]:
    'Answer every tool call that never got a result (the run was stopped).'
    owed: list[str] = []
    for m in messages:
        if m.get("tool_calls"):
            owed.extend(c.get("id") for c in m["tool_calls"] if c.get("id"))
        elif m.get("role") == "tool" and m.get("tool_call_id") in owed:
            owed.remove(m["tool_call_id"])
    return messages + [{"role": "tool", "tool_call_id": i, "content": INTERRUPTED}
                       for i in owed]

def bounded(messages: list[dict]) -> list[dict]:
    "The request's view of the context: no private keys, old results folded."
    tools = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    old = set(tools[:-KEEP_RESULTS])
    out = []
    for i, m in enumerate(messages):
        m = {k: v for k, v in m.items() if not k.startswith("_")}
        if i in old and len(str(m.get("content") or "")) > OMIT_ABOVE:
            m["content"] = OMITTED
        out.append(m)
    return out

class History:
    "The model's context: what is on disk is what the model has seen."
    def __init__(self, path) -> None:
        self.path = Path(path)
        self.messages: list[dict] = []
        self.load()

    def load(self) -> None:
        self.messages = repair(_read(self.path)) if self.path.is_file() else []

    def append(self, message: dict) -> None:
        self.messages.append(message)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(message, ensure_ascii=False) + "\n")

    def seen(self) -> set[int]:
        'Rows of ``inbox.jsonl`` already delivered as user messages.'
        return {m["_row"] for m in self.messages
                if m.get("role") == "user" and isinstance(m.get("_row"), int)}

    def request(self) -> list[dict]:
        return bounded(self.messages)
