'genie.agent.chat — one conversation, one agent, many turns (Q144).'
from __future__ import annotations

import json
import time
from pathlib import Path

from .model import Exec, Read

__all__ = ["run_turn", "read_document", "rows", "fresh_inbox", "append_row",
           "MAX_ACTIONS", "PACKAGE_DIR"]

#: Where the installed package lives (``…/genie``) — the manual's home.
PACKAGE_DIR = Path(__file__).resolve().parents[1]
_MAX_READ = 40000                 # chars handed back to the model (the manual is ~29 kB)
_MAX_THOUGHT = 4000               # chars of reasoning kept per action
#: One turn's action budget. Beyond it the turn stops with an error row —
#: a model that never answers must not run forever.
MAX_ACTIONS = 80

def append_row(file, ev: str, **fields) -> None:
    'One JSON line, written whole (one ``write`` call): other readers see either the whole row or not yet the row.'
    line = json.dumps({"ev": ev, "at": round(time.time(), 3), **fields},
                      ensure_ascii=False) + "\n"
    file = Path(file)
    file.parent.mkdir(parents=True, exist_ok=True)
    with file.open("ab") as fh:
        fh.write(line.encode("utf-8"))

def rows(path) -> list[dict]:
    'Every parseable row of an event file (a half-written last line is skipped — it will be whole next time).'
    path = Path(path)
    if not path.is_file():
        return []
    out: list[dict] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            out.append(row)
    return out

def fresh_inbox(home, seen) -> list[tuple[int, str]]:
    "``[(row number, text)]`` of the human's messages not yet delivered."
    out = []
    for i, row in enumerate(rows(Path(home) / "inbox.jsonl")):
        if row.get("ev") != "user":
            continue
        text = str(row.get("text") or "").strip()
        if text and i not in seen:
            out.append((i, text))
    return out

def read_document(path: str, case_dir) -> dict:
    'Resolve and read one document for the model.'
    rel = str(path or "").strip().replace("\\", "/")
    if not rel:
        return {"ok": False, "text": "", "error": "empty path"}
    if rel.startswith("genie/"):
        root = PACKAGE_DIR
        rel = rel[len("genie/"):]
    else:
        root = Path(case_dir)
    f = (root / rel).resolve()
    try:
        f.relative_to(Path(root).resolve())
    except ValueError:
        return {"ok": False, "text": "",
                "error": f"{path!r} is outside the readable roots (genie/… or the case)"}
    if not f.is_file():
        return {"ok": False, "text": "", "error": f"no such document: {path}"}
    try:
        text = f.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        return {"ok": False, "text": "", "error": f"cannot read {path}: {e}"}
    return {"ok": True, "text": text[:_MAX_READ], "error": None,
            "chars": len(text)}

def _exec(session, code: str) -> dict:
    try:
        res = session.exec(code)
    except Exception as e:                    # a broken session is an observation, not a crash
        return {"ok": False, "output": "", "error": f"{type(e).__name__}: {e}"}
    if not isinstance(res, dict):
        return {"ok": False, "output": "", "error": f"session returned {type(res).__name__}"}
    return {"ok": bool(res.get("ok")), "output": res.get("output") or "",
            "error": res.get("error")}

def run_turn(home, session, brain, *, read_root=None) -> dict:
    "Answer the conversation's new messages; return how the turn ended."
    home = Path(home)
    tr = home / "transcript.jsonl"
    if not fresh_inbox(home, brain.seen()) and not brain.pending:
        return {"status": "idle"}
    actions, owed = 0, False
    try:
        while True:
            if owed:
                brain.feed_result(result)    # a tool call is always answered first
                owed = False
            if actions >= MAX_ACTIONS:
                append_row(tr, "error", error=(
                    f"this turn used {MAX_ACTIONS} actions without answering — stopped; "
                    f"send a message to continue"))
                return {"status": "limit"}
            if (home / "stop.flag").is_file():
                (home / "stop.flag").unlink(missing_ok=True)
                append_row(tr, "stopped")
                return {"status": "stopped", "actions": actions}
            brain.feed_users(fresh_inbox(home, brain.seen()))   # the human may cut in
            out = brain.step()
            if isinstance(out, str):                             # the answer
                append_row(tr, "reply", text=out)
                if not fresh_inbox(home, brain.seen()):
                    return {"status": "reply", "text": out, "actions": actions}
                continue               # something arrived meanwhile: answer that too
            if out.thought:
                append_row(tr, "think", text=out.thought[:_MAX_THOUGHT])
            if isinstance(out, Exec):
                result = {"kind": "exec", "call_id": out.call_id,
                          "code": out.code, **_exec(session, out.code)}
                append_row(tr, "exec", code=out.code,
                           **{k: result[k] for k in ("ok", "output", "error")})
            elif isinstance(out, Read):
                res = read_document(out.path, read_root if read_root is not None else home)
                result = {"kind": "read", "call_id": out.call_id, **res}
                append_row(tr, "read", path=out.path, ok=res["ok"],
                           chars=res.get("chars"), error=res["error"])
            else:
                raise TypeError(f"brain returned {out!r}; expected Exec / Read / str")
            actions, owed = actions + 1, True
    except Exception as e:                  # noqa: BLE001 — a failed turn is a row, not a crash
        append_row(tr, "error", error=f"{type(e).__name__}: {e}")
        return {"status": "error", "error": f"{type(e).__name__}: {e}"}
