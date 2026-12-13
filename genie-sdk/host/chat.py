"genie.host.chat — the Agent panel's conversation store: projection + the human's verbs (Q144, Q145)."
from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from itertools import takewhile
from pathlib import Path

from genie import paths

__all__ = ["chat", "sessions", "current", "select", "new_session", "accept",
           "say", "stop", "running", "any_running", "rename_session",
           "delete_session", "presets", "set_preset"]

MAX_FEED = 400                       #: rows the panel gets (the newest)
MAX_MESSAGE = 8000                   #: chars per human message
_CAP = {"code": 400, "output": 600, "error": 600, "text": 3000, "reply": 8000,
        "path": 200}
#: one spawn at a time: ``running()`` then ``Popen`` must not interleave
_SPAWN_LOCK = threading.Lock()
#: The agent's presets ship with the package, one self-contained file each
#: (head: name / description / tools).
_PRESETS_DIR = Path(__file__).resolve().parents[1] / "agent" / "presets"

def _clip(key: str, value):
    if not isinstance(value, str):
        return value
    cap = _CAP.get(key, 200)
    return value if len(value) <= cap else value[:cap] + "…"

def _adir(workspace) -> Path:
    return Path(workspace) / "agent"

def _sdir(workspace) -> Path:
    return _adir(workspace) / "sessions"

def _home(workspace, sid) -> Path:
    return _sdir(workspace) / str(sid)

def _run_file(workspace, sid) -> Path:
    return _home(workspace, sid) / "run.json"

def running(workspace, sid=None) -> dict | None:
    "The conversation's running child (``None`` when there is none alive)."
    sid = sid if sid is not None else current(workspace)
    if not sid:
        return None
    f = _run_file(workspace, sid)
    if not f.is_file():
        return None
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except ValueError:
        return None
    from .app import pid_alive                 # lazy: app imports this module at load
    return data if pid_alive(data.get("pid")) else None

def any_running(workspace) -> bool:
    'Is any conversation in this case running right now?'
    return any(running(workspace, d.name) is not None
               for d in _sdir(workspace).glob("*") if d.is_dir())

def current(workspace) -> str | None:
    'Which conversation the panel shows (``agent/current.json``).'
    f = _adir(workspace) / "current.json"
    sid = None
    if f.is_file():
        try:
            sid = str(json.loads(f.read_text(encoding="utf-8")).get("session") or "")
        except ValueError:
            sid = None
    if sid and (_sdir(workspace) / sid).is_dir():
        return sid
    ids = sorted((p.name for p in _sdir(workspace).glob("*") if p.is_dir()),
                 key=lambda x: (len(x), x))
    return ids[-1] if ids else None

def select(workspace, sid: str) -> dict:
    if not (_sdir(workspace) / sid).is_dir():
        return {"ok": False, "error": f"no such session: {sid}"}
    adir = _adir(workspace)
    adir.mkdir(parents=True, exist_ok=True)
    (adir / "current.json").write_text(json.dumps({"session": sid}),
                                       encoding="utf-8")
    return {"ok": True, "session": sid}

def _next_id(workspace) -> str:
    nums = [int(p.name) for p in _sdir(workspace).glob("*")
            if p.is_dir() and p.name.isdigit()]
    return str(max(nums) + 1 if nums else 1)

def _head(text: str) -> dict:
    lines = text.split("\n")
    if lines[0].strip() != "---":
        return {}
    return paths.preset_head(takewhile(lambda ln: ln.strip() != "---", lines[1:]))

def presets() -> list[dict]:
    '``[{id, name, description}]`` of the shipped presets — the default first.'
    out = []
    for f in sorted(_PRESETS_DIR.glob("*.md")):
        if f.stem.startswith("_"):
            continue
        head = _head(f.read_text(encoding="utf-8"))
        out.append({"id": f.stem, "name": head.get("name") or f.stem,
                    "description": head.get("description", "")})
    out.sort(key=lambda p: p["id"] != paths.DEFAULT_PRESET)
    return out

def _known(preset: str) -> bool:
    return any(p["id"] == preset for p in presets())

def new_session(workspace, preset: str | None = None) -> str:
    'Start an empty conversation;'
    if preset and not _known(preset):
        raise ValueError(f"unknown preset: {preset}")
    sid = _next_id(workspace)
    d = _home(workspace, sid)
    d.mkdir(parents=True, exist_ok=True)
    meta = {"created": _now()}
    if preset:
        meta["preset"] = preset
    (d / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    select(workspace, sid)
    return sid

def _meta(workspace, sid) -> dict:
    return paths.read_json(_home(workspace, sid) / "meta.json", {})

def _write_meta(workspace, sid, meta: dict) -> None:
    (_home(workspace, sid) / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False), encoding="utf-8")

def set_preset(workspace, sid: str, preset: str) -> dict:
    'Which instructions this conversation answers with — changeable at any time: the child reads it on every turn, so it applies to the next one.'
    if not _home(workspace, sid).is_dir():
        return {"ok": False, "error": f"no such session: {sid}"}
    if not _known(preset):
        return {"ok": False, "error": f"unknown preset: {preset}"}
    meta = _meta(workspace, sid)
    if preset == paths.DEFAULT_PRESET:
        meta.pop("preset", None)          # the default is not written down
    else:
        meta["preset"] = preset
    _write_meta(workspace, sid, meta)
    return {"ok": True, "session": sid, "preset": preset}

def rename_session(workspace, sid: str, title: str) -> dict:
    'Give a conversation a name of its own (``meta.json``).'
    d = _home(workspace, sid)
    if not d.is_dir():
        return {"ok": False, "error": f"no such session: {sid}"}
    meta = _meta(workspace, sid)
    title = str(title or "").strip()[:80]
    if title:
        meta["title"] = title
    else:
        meta.pop("title", None)                  # empty = back to the first message
    _write_meta(workspace, sid, meta)
    return {"ok": True, "session": sid, "title": title}

def delete_session(workspace, sid: str) -> dict:
    "Remove one conversation's records."
    if running(workspace, sid):
        return {"ok": False, "error": "this conversation is running — stop it first"}
    d = _home(workspace, sid)
    if not d.is_dir():
        return {"ok": False, "error": f"no such session: {sid}"}
    import shutil
    shutil.rmtree(d)
    if (_adir(workspace) / "current.json").is_file():
        sid_now = current(workspace)             # validates + falls back
        if sid_now:
            select(workspace, sid_now)
        else:
            (_adir(workspace) / "current.json").unlink(missing_ok=True)
    return {"ok": True, "session": sid}

# ── the human's two verbs: say / stop ──────────────────────────────────────

def _problem(text: str) -> str | None:
    if not text:
        return "the message is empty"
    if len(text) > MAX_MESSAGE:
        return f"the message is too long ({len(text)} chars; at most {MAX_MESSAGE})"
    return None

def accept(workspace, sid, text: str) -> dict:
    'Write one message of the human into the conversation (``inbox.jsonl``).'
    text = str(text or "").strip()
    problem = _problem(text)
    if problem:
        return {"ok": False, "error": problem}
    d = _home(workspace, sid)
    d.mkdir(parents=True, exist_ok=True)
    with (d / "inbox.jsonl").open("ab") as fh:
        fh.write((json.dumps({"ev": "user", "text": text,
                              "at": round(time.time(), 3)},
                             ensure_ascii=False) + "\n").encode("utf-8"))
    return {"ok": True}

def _spawn(workspace, sid, popen) -> dict:
    d = _home(workspace, sid)
    d.mkdir(parents=True, exist_ok=True)
    (d / "stop.flag").unlink(missing_ok=True)
    argv = [sys.executable, "-X", "utf8", "-c",
            "import sys; from genie.host.cli import main; "
            "raise SystemExit(main(sys.argv[1:]))",
            "agent", "--case", str(Path(workspace).resolve()), "--session", sid]
    log = d / "run.log"
    spawn = popen or subprocess.Popen
    with log.open("ab") as fh:
        fh.write(f"\n=== turn start {time.strftime('%Y-%m-%dT%H:%M:%S')}\n".encode("utf-8"))
        proc = spawn(argv, stdout=fh, stderr=subprocess.STDOUT,
                     cwd=str(Path(workspace).resolve()), close_fds=True)
    (d / "run.json").write_text(json.dumps(
        {"pid": proc.pid, "started": _now()}, ensure_ascii=False, indent=1),
        encoding="utf-8")
    return {"ok": True, "pid": proc.pid, "session": sid, "spawned": True}

def say(workspace, text: str, *, popen=None) -> dict:
    'The human speaks — one entry for every "message sent".'
    text = str(text or "").strip()
    problem = _problem(text)             # before a conversation is created for it
    if problem:
        return {"ok": False, "error": problem}
    with _SPAWN_LOCK:
        sid = current(workspace)
        if sid is None:
            sid = new_session(workspace)
        accept(workspace, sid, text)
        if running(workspace, sid):
            return {"ok": True, "spawned": False, "session": sid}
        return _spawn(workspace, sid, popen)

def stop(workspace, sid: str | None = None) -> dict:
    'Ask the turn to stop after the current action (it writes the row).'
    sid = sid or current(workspace)
    if not sid:
        return {"ok": False, "error": "no conversation in this case"}
    d = _home(workspace, sid)
    d.mkdir(parents=True, exist_ok=True)
    (d / "stop.flag").write_text("stop\n", encoding="utf-8")
    return {"ok": True}

def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")

# ── projection (read-only) ─────────────────────────────────────────────────

def _rows(path: Path, tag: str) -> list[dict]:
    if not path.is_file():
        return []
    out = []
    for n, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines()):
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue                      # half-written: whole on the next poll
        if isinstance(row, dict):
            out.append({"key": f"{tag}{n}", **row})
    return out

def _item(row: dict) -> dict:
    kind = row.get("ev")
    item = {"key": row["key"], "ev": kind, "at": row.get("at")}
    if kind in ("user", "think", "reply"):
        item["text"] = _clip("reply" if kind == "reply" else "text",
                             row.get("text") or "")
    elif kind != "stopped":                   # exec / read / error
        for k in ("code", "path", "output", "error"):
            if row.get(k) is not None:
                item[k] = _clip(k, row[k])
        for k in ("ok", "chars"):
            if k in row:
                item[k] = row[k]
    return item

def _title(meta: dict, inbox: list) -> str:
    named = str(meta.get("title") or "")
    if named:
        return named
    return next((str(r["text"]).strip().splitlines()[0][:80] for r in inbox
                  if r.get("ev") == "user" and str(r.get("text") or "").strip()), "")

def _project(workspace, sid) -> dict:
    home = _home(workspace, sid)
    inbox = _rows(home / "inbox.jsonl", "u")
    agent = _rows(home / "transcript.jsonl", "t")
    # Two event files, merged by time; a tie keeps the human's row first
    feed = sorted(inbox + agent, key=lambda r: r.get("at") or 0)
    meta = _meta(workspace, sid)
    return {"session": sid, "exists": home.is_dir(), "title": _title(meta, inbox),
            "preset": str(meta.get("preset") or paths.DEFAULT_PRESET),
            "feed": [_item(row) for row in feed[-MAX_FEED:]],
            "error": bool(agent and agent[-1].get("ev") == "error"),
            "updated": max((r.get("at") or 0) for r in feed) if feed else 0,
            "running": running(workspace, sid) is not None}

def chat(workspace, sid: str | None = None) -> dict:
    "The panel's view of one conversation (default: ``current``), with the preset list the picker offers (one read path for the panel, Q145)."
    sid = sid if sid is not None else current(workspace)
    if sid is None:
        return {"exists": False, "session": None, "preset": paths.DEFAULT_PRESET,
                "presets": presets(), "sessions": sessions(workspace)}
    out = _project(workspace, sid)
    out["sessions"] = sessions(workspace)
    out["presets"] = presets()
    return out

def _born(d: Path) -> float:
    meta = d / "meta.json"
    try:
        return meta.stat().st_mtime if meta.is_file() else d.stat().st_mtime
    except OSError:
        return 0

def sessions(workspace) -> list[dict]:
    "Every conversation in this case, newest first (panel's left rail)."
    out = []
    for d in _sdir(workspace).glob("*"):
        if not d.is_dir():
            continue
        proj = _project(workspace, d.name)
        out.append({"id": d.name, "title": proj["title"],
                    "running": proj["running"], "error": proj["error"],
                    "updated": proj["updated"] or _born(d)})   # empty conversation: by creation
    out.sort(key=lambda s: (s["updated"], len(s["id"])), reverse=True)
    return out
