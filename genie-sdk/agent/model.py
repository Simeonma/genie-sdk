"""genie.agent.model — the brain's LLM, OpenAI-compatible (Q141 M2).

One contract: ``base_url`` + ``api_key`` + ``model`` (the user's own key, by
design). The brain exposes exactly three actions as tools — ``exec`` /
``switch`` / ``deliver`` — so the model's action space is the loop's verb
set, nothing wider.

Two wire facts this client carries (measured 2026-12-08 on
``api.deepseek.com``, thinking-mode models):

- ``reasoning_content`` on an assistant turn **must be sent back** on the
  next request, or the API answers 400;
- a small ``max_tokens`` is eaten by the reasoning and the reply comes back
  empty — so the budget is generous by default.

Transport is injectable (``transport=``) so tests never touch the network.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

from .loop import Deliver, Exec, Read, Switch

__all__ = ["ModelConfig", "ModelError", "ChatModel", "TOOLS", "DEFAULT_MAX_TOKENS"]

DEFAULT_TIMEOUT = 180.0
DEFAULT_MAX_TOKENS = 8192          # thinking eats part of it; see module docstring
_MAX_TOOL_TEXT = 32000             # observation text handed back to the model
_MAX_READ_TEXT = 40000             # a document comes back whole (the manual is ~29 kB)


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
    """The model call or its reply is unusable."""


#: The three actions, as tool schemas. The loop's verb set — not wider.
TOOLS = [
    {"type": "function", "function": {
        "name": "exec",
        "description": "Run Python in the live GENIE Studio session (the same "
                       "session the human sees). Build the model, run checks, read "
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
    {"type": "function", "function": {
        "name": "switch",
        "description": "END THIS SHIFT: hand over to a successor preset with the "
                       "four-field handoff (ROOT / SETTLED / TRIED / NEXT).",
        "parameters": {"type": "object", "properties": {
            "to": {"type": "string", "description": "successor preset id"},
            "handoff": {"type": "string",
                        "description": "ROOT (task verbatim) / SETTLED / TRIED / NEXT"}},
            "required": ["to", "handoff"]}}},
    {"type": "function", "function": {
        "name": "deliver",
        "description": "END THE CAMPAIGN: report the answer to the human.",
        "parameters": {"type": "object", "properties": {
            "report": {"type": "string", "description": "the answer, with evidence"}},
            "required": ["report"]}}},
]

SYSTEM = """\
You work in a live photonic-simulation session (GENIE Studio). Your hands are
the `exec` tool: the `genie` object is already in the session (never import it).
The API manual is a document you can read: `read(path="genie/manual/api.md")` —
the single source of truth; read it before guessing verbs or field names.

## This shift
Preset: {name}
{role}

## How this shift works
{flow}

## The task
{task}

## Handoff from the previous shift
{handoff}

## What this conversation already answered (previous turn)
{previous}

## Closing
A shift ends only through a tool call:
- `switch(to=<preset>, handoff=<ROOT / SETTLED / TRIED / NEXT>)` — hand over;
- `deliver(report=<answer with evidence>)` — the campaign is done.
Never state a number you did not read back from the session. If a run fails,
quote the error and adapt; do not invent results.
"""


class ChatModel:
    """``brain.act(ctx)`` over a chat-completions endpoint with tool calling."""

    def __init__(self, cfg: ModelConfig, *, transport=None,
                 timeout: float = DEFAULT_TIMEOUT,
                 max_tokens: int = DEFAULT_MAX_TOKENS, record=None):
        self.cfg = cfg
        self._transport = transport or self._http
        self._timeout = timeout
        self._max_tokens = max_tokens
        #: called once per call with {shift, at, ms, appended, total, response|error}
        #: — ``appended`` = the messages added since the previous call (a request
        #: is a superset of the last one, so the file replays by concatenation).
        self._record = record
        self._recorded = 0
        self._messages: list[dict] | None = None
        self._shift: int | None = None
        self._pending: list[dict] = []      # tool calls received, not yet acted on
        self._open_call: tuple[str, str] | None = None  # (tool_call_id, kind) whose result we owe
        self._inbox_seen = 0                # human messages already delivered this shift
        self._thought = ""                  # reasoning attached to the next actions
        self._nudges = 0

    # -- the brain interface ------------------------------------------------

    def act(self, ctx) -> Exec | Switch | Deliver:
        if self._shift != ctx["shift"]:     # K2: a new shift gets a fresh session
            self._shift = ctx["shift"]
            resumed = ctx.get("resume")
            if resumed:
                # 续跑：上下文从盘上重建（连 system 都在里面），不重新生成
                self._messages = [dict(m) for m in resumed]
                self._recorded = len(self._messages)
            else:
                self._messages = [{"role": "system", "content": self._system(ctx)}]
                self._recorded = 0
            self._pending, self._open_call, self._nudges = [], None, 0
            self._inbox_seen = 0
        self._feed_inbox(ctx)
        self._feed_last_observation(ctx)

        for _ in range(24):                 # one act() = one action, bounded
            if self._pending:
                action = self._take_call(self._pending.pop(0))
                if action is not None:
                    return action
                continue
            self._request()                 # fills self._pending (and nudge bookkeeping)
            if not self._pending:
                continue                    # the model talked; _request nudges or fails
        raise ModelError("the model kept calling tools without acting")

    # -- internals ----------------------------------------------------------

    def _system(self, ctx) -> str:
        p = ctx["preset"]
        return SYSTEM.format(name=p.name, role=p.role,
                             flow=p.flow or "(the preset gives no flow)",
                             task=ctx["task"],
                             handoff=ctx["handoff"] or "(none — first shift)",
                             previous=ctx.get("previous") or "(nothing yet — new conversation)")

    def _feed_inbox(self, ctx) -> None:
        """The human may speak mid-shift (the panel's input box).

        Never between an assistant ``tool_calls`` message and its ``tool``
        results: the API rejects that sequence (measured 2026-12-08). Messages
        wait until the open call is answered / the batch is drained.
        """
        if self._pending or self._open_call is not None:
            return
        inbox = ctx.get("inbox") or []
        while self._inbox_seen < len(inbox):
            self._messages.append({"role": "user",
                                   "content": "The human says: " + inbox[self._inbox_seen]})
            self._inbox_seen += 1

    def _feed_last_observation(self, ctx) -> None:
        """After the loop ran an ``exec`` / ``read``, hand its result back."""
        if self._open_call is None:
            return
        call_id, kind = self._open_call
        obs = ctx["observations"][-1] if ctx["observations"] else {}
        if kind == "read":
            text = json.dumps({"ok": obs.get("ok"), "error": obs.get("error"),
                               "text": str(obs.get("text") or "")[:_MAX_READ_TEXT]},
                              ensure_ascii=False)
        else:
            text = json.dumps({"ok": obs.get("ok"), "output": _tail(obs.get("output")),
                               "error": obs.get("error")}, ensure_ascii=False)
        self._messages.append({"role": "tool", "tool_call_id": call_id,
                               "content": text})
        self._open_call = None

    def _take_call(self, call: dict):
        name = (call.get("function") or {}).get("name") or ""
        raw = (call.get("function") or {}).get("arguments") or "{}"
        try:
            args = json.loads(raw) if isinstance(raw, str) else dict(raw)
        except ValueError:
            self._tool_error(call, f"arguments are not JSON: {raw[:200]}")
            return None
        try:
            if name == "exec":
                self._open_call = (call.get("id"), "exec")
                return Exec(str(args["code"]), self._thought)
            if name == "read":
                self._open_call = (call.get("id"), "read")
                return Read(str(args["path"]), self._thought)
            if name == "switch":
                return Switch(str(args["to"]), str(args["handoff"]), self._thought)
            if name == "deliver":
                return Deliver(str(args["report"]), self._thought)
        except KeyError as e:
            self._tool_error(call, f"missing argument {e}")
            return None
        self._tool_error(call, f"unknown tool {name!r}; use exec / switch / deliver")
        return None

    def _tool_error(self, call: dict, message: str) -> None:
        self._messages.append({"role": "tool", "tool_call_id": call.get("id"),
                               "content": json.dumps({"ok": False, "error": message})})

    def _request(self) -> None:
        self._record_request()               # write-ahead: the request is on disk first
        t0 = time.time()
        try:
            reply = self._transport(self._messages, TOOLS, self._max_tokens)
        except Exception as e:
            self._record_call(error=f"{type(e).__name__}: {e}", ms=int((time.time() - t0) * 1000))
            raise
        self._record_response(reply, ms=int((time.time() - t0) * 1000))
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
        self._messages.append(assistant)
        if calls:
            self._pending.extend(calls)
            return
        # no action: ask once more, then give up loudly (never loop forever)
        if self._nudges >= 2:
            raise ModelError(f"the model stopped without an action: {str(msg.get('content'))[:300]}")
        self._nudges += 1
        self._messages.append({"role": "user", "content":
                               "You must act with a tool: exec / read / switch / deliver."})

    def _emit(self, ev: dict) -> None:
        if self._record is None:
            return
        ev.setdefault("shift", self._shift)
        ev.setdefault("at", round(time.time(), 3))
        try:
            self._record(ev)
        except Exception:                    # noqa: BLE001 — recording never breaks a run
            pass

    def _record_request(self) -> None:
        """Write-ahead: the exact messages about to be sent (delta since last line)."""
        appended = self._messages[self._recorded:]
        self._recorded = len(self._messages)
        self._emit({"ev": "request", "total": len(self._messages),
                    "appended": appended})

    def _record_response(self, reply, *, ms: int) -> None:
        self._emit({"ev": "response", "ms": ms, "response": reply})

    def _record_call(self, *, error: str, ms: int) -> None:
        self._emit({"ev": "error", "ms": ms, "error": error})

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
                with urllib.request.urlopen(req, timeout=self._timeout) as r:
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


def _tail(text, limit: int = _MAX_TOOL_TEXT) -> str:
    s = str(text or "")
    return s[-limit:]
