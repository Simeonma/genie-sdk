"genie.agent.model — the agent's LLM, OpenAI-compatible (Q141 M2 → Q144)."
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from ..paths import DEFAULT_PRESET, preset_head
from .history import History

__all__ = ["Exec", "Read", "Preset", "ModelConfig", "ModelError", "ChatModel", "TOOLS",
           "TOOL_BY_NAME", "PRESETS_DIR", "DEFAULT_PRESET",
           "load_preset"]

DEFAULT_TIMEOUT = 180.0
DEFAULT_MAX_TOKENS = 8192          # thinking eats part of it; see module docstring
_MAX_TOOL_TEXT = 32000             # observation text handed back to the model
_MAX_READ_TEXT = 40000             # a document comes back whole (the manual is ~29 kB)
_BAD_CALLS = 8                     # unusable tool calls relayed before a loud failure

@dataclass(frozen=True)
class Exec:
    'Run code in the live Studio session.'
    code: str
    thought: str = ""        # the model's reasoning that led here (for the record)
    call_id: str = ""        # the tool call this answers

@dataclass(frozen=True)
class Read:
    'Read a document: the manual (``genie/…``) or a file in the case.'
    path: str
    thought: str = ""
    call_id: str = ""

@dataclass(frozen=True)
class ModelConfig:
    base_url: str
    api_key: str
    model: str

    @staticmethod
    def from_dict(d: dict) -> "ModelConfig":
        missing = [k for k in ("base_url", "api_key", "model") if not str(d.get(k) or "").strip()]
        if missing:
            raise ModelError(f"model config is missing {', '.join(missing)} "
                             "(fill ~/.genie/model.json or GENIE_MODEL_* env)")
        return ModelConfig(str(d["base_url"]).strip().rstrip("/"),
                           str(d["api_key"]).strip(), str(d["model"]).strip())

class ModelError(RuntimeError):
    'The model call or its reply is unusable.'
#: The two actions, as tool schemas — the **catalog**. A preset mounts a
#: subset of it by name; this is the **only** place a tool is described: the
#: model gets the mounted schemas with every request, so no preset repeats them.
TOOLS = [
    {"type": "function", "function": {
        "name": "exec",
        "description": "Run Python in the live GENIE Studio session (the same "
                       "session the human sees). The `genie` object is already "
                       "there — never import it. Build the model, run checks, read "
                       "results back with genie.get(...). Returns {ok, output, error}.",
        "parameters": {"type": "object", "properties": {
            "code": {"type": "string", "description": "Python code to run"}},
            "required": ["code"]}}},
    {"type": "function", "function": {
        "name": "read",
        "description": "Read a document: `genie/manual/api.md` (the API manual — "
                       "the single source of truth; read it before guessing any "
                       "verb or field) or a file in the case directory.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "e.g. genie/manual/api.md"}},
            "required": ["path"]}}},
]
TOOL_BY_NAME = {t["function"]["name"]: t for t in TOOLS}
#: each catalog tool → the class it becomes and the argument it needs
_ARG_OF = {"exec": (Exec, "code"), "read": (Read, "path")}

#: Where the hand-written presets live (one file each; see ``load_preset``).
PRESETS_DIR = Path(__file__).with_name("presets")

#: The base — how a turn works. Mechanism only, so it lives in code; who the
#: agent is, how it works and which tools it mounts is its preset.
SYSTEM_HEAD = """\
You are talking with the owner of a live simulation session (GENIE Studio). The files of this case are in `{case_dir}`.

- Use the tools for as long as you need.
- When you have the answer, reply in plain text with no tool call — that ends the turn.
- A message from the human may arrive between two of your actions; it is the latest instruction.
"""


@dataclass(frozen=True)
class Preset:
    'One hand-written preset: what it mounts and what it says.'
    id: str
    tools: tuple              #: names of the catalog tools this preset mounts
    body: str                 #: its text, sent after the base

def _read(name: str) -> str:
    f = PRESETS_DIR / name
    try:
        return f.read_text(encoding="utf-8").strip()
    except OSError as e:
        raise ModelError(f"cannot read the agent instructions {f}: {e}") from None

def _head_body(text: str, preset: str) -> tuple[dict, str]:
    if not text.startswith("---\n"):
        return {}, text
    head_text, closed, body = text[4:].partition("\n---\n")
    if not closed:
        raise ModelError(f"preset {preset!r}: its head is not closed by `---`")
    return preset_head(head_text.split("\n")), body.strip()

def load_preset(preset: str | None) -> tuple[Preset, bool]:
    '``(preset, was the asked-for one missing)``.'
    used, missing = preset or DEFAULT_PRESET, False
    if not (PRESETS_DIR / f"{used}.md").is_file():
        used, missing = DEFAULT_PRESET, True
    head, body = _head_body(_read(f"{used}.md"), used)
    names = tuple(n.strip() for n in head.get("tools", "").split(",") if n.strip())
    unknown = [n for n in names if n not in TOOL_BY_NAME]
    if not names:
        raise ModelError(f"preset {used!r} mounts no tools — add `tools: …` to its head")
    if unknown:
        raise ModelError(f"preset {used!r} mounts unknown tool(s) {unknown}; "
                         f"the catalog has {sorted(TOOL_BY_NAME)}")
    return Preset(used, names, body), missing

def _tail(text) -> str:
    return str(text or "")[-_MAX_TOOL_TEXT:]

class ChatModel:
    '``brain.step()``: one model call → one ``Exec`` / ``Read``, or the final reply as plain text (no tool call = the turn is over).'
    def __init__(self, cfg: ModelConfig, *, history: History, transport=None,
                 case_dir=".", preset: str | None = None):
        self.cfg = cfg
        self._transport = transport or self._http
        self.history = history                 # what is on disk is what the model has seen
        mounted, missing = load_preset(preset)
        self.preset = mounted.id               # what this run actually answers with
        self.tools = [TOOL_BY_NAME[n] for n in mounted.tools]   # what the model may call
        self._system = SYSTEM_HEAD.format(case_dir=Path(case_dir).resolve()) \
            + "\n\n" + mounted.body
        if missing:
            self._system += (f"\n\nPreset {preset!r} does not exist; answer this turn "
                             "with the default preset and say so at the top of your reply.")
        self._calls: list[dict] = []      # tool calls received, not yet acted on
        self._thought = ""                # reasoning attached to the next action
        self._content = None              # the reply's text (an answer when no calls)

    # -- what the loop feeds in --------------------------------------------

    def seen(self) -> set[int]:
        return self.history.seen()

    def feed_users(self, rows) -> int:
        '``[(inbox row, text)]`` → user messages (each tagged with its row).'
        for row, text in rows:
            self.history.append({"role": "user", "content": str(text), "_row": row})
        return len(rows)

    def feed_result(self, result: dict) -> None:
        'The result of the last action, answered by ``tool_call_id``.'
        if result["kind"] == "read":
            text = json.dumps({"ok": result.get("ok"), "error": result.get("error"),
                               "text": str(result.get("text") or "")[:_MAX_READ_TEXT]},
                              ensure_ascii=False)
        else:
            text = json.dumps({"ok": result.get("ok"), "output": _tail(result.get("output")),
                               "error": result.get("error")}, ensure_ascii=False)
        self.history.append({"role": "tool", "tool_call_id": result["call_id"],
                             "content": text})

    # -- the brain interface ------------------------------------------------

    @property
    def pending(self) -> bool:
        'A tool call is waiting to be acted on (its result is owed).'
        return bool(self._calls)

    def step(self):
        for _ in range(_BAD_CALLS):
            if not self._calls:
                self._request()
                if not self._calls:
                    return self._reply()
            action = self._take(self._calls.pop(0))
            if action is not None:
                return action
        raise ModelError("the model kept sending unusable tool calls")

    # -- internals ----------------------------------------------------------

    def _reply(self) -> str:
        content = str(self._content or "").strip()
        if not content:
            raise ModelError("the model returned an empty reply "
                             "(max_tokens may be too small for its reasoning)")
        return content

    def _request(self) -> None:
        messages = [{"role": "system", "content": self._system}] \
            + self.history.request()
        reply = self._transport(messages, self.tools, DEFAULT_MAX_TOKENS)
        self._thought, self._content = "", None    # each reply carries its own
        try:
            msg = reply["choices"][0]["message"]
        except (KeyError, IndexError, TypeError):
            raise ModelError(f"unusable model reply: {str(reply)[:400]}") from None
        assistant = {"role": "assistant", "content": msg.get("content")}
        if msg.get("reasoning_content"):          # thinking mode: must be echoed back
            assistant["reasoning_content"] = msg["reasoning_content"]
            self._thought = str(msg["reasoning_content"])
        calls = msg.get("tool_calls") or []
        if calls:
            assistant["tool_calls"] = calls
        self.history.append(assistant)
        self._content = msg.get("content")
        self._calls.extend(calls)

    def _take(self, call: dict):
        name = (call.get("function") or {}).get("name") or ""
        raw = (call.get("function") or {}).get("arguments") or "{}"
        call_id = str(call.get("id") or "")
        try:
            args = json.loads(raw) if isinstance(raw, str) else dict(raw)
        except ValueError:
            self._tool_error(call_id, f"arguments are not JSON: {raw[:200]}")
            return None
        action = _ARG_OF.get(name)
        if action is None:
            self._tool_error(call_id, f"unknown tool {name!r}; use exec / read")
            return None
        cls, field = action
        try:
            return cls(str(args[field]), self._thought, call_id)
        except KeyError as e:
            self._tool_error(call_id, f"missing argument {e}")
            return None

    def _tool_error(self, call_id: str, message: str) -> None:
        self.history.append({"role": "tool", "tool_call_id": call_id,
                             "content": json.dumps({"ok": False, "error": message})})

    # -- HTTP ---------------------------------------------------------------

    def _http(self, messages, tools, max_tokens) -> dict:
        body = json.dumps({"model": self.cfg.model, "messages": messages,
                           "tools": tools, "max_tokens": max_tokens},
                          ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self.cfg.base_url + "/chat/completions",
                                     data=body, method="POST",
                                     headers={"Content-Type": "application/json",
                                              "Authorization": f"Bearer {self.cfg.api_key}"})
        last = ""
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=DEFAULT_TIMEOUT) as r:
                    return json.loads(r.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf-8", "replace")[:500]
                if e.code < 500 and e.code != 429:
                    raise ModelError(f"model endpoint answered HTTP {e.code}: {detail}") from None
                last = f"HTTP {e.code}: {detail}"
            except (urllib.error.URLError, OSError, ValueError) as e:
                last = f"{type(e).__name__}: {e}"
            time.sleep(2 * (attempt + 1))
        raise ModelError(f"model endpoint unreachable after retries ({last})")
