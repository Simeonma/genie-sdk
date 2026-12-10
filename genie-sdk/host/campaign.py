"""genie.host.campaign — the agent session store: projection + the human's verbs.

Layout (2026-12-08, 站长拍板：workspace 下可以有**多条对话**)::

    <case>/agent/current.json            {"session": "<sid>"} — the panel shows this one
    <case>/agent/sessions/<sid>/         task.md / inbox.md / handoff.md / shifts/NNNN/…
    <case>/agent/sessions/<sid>/meta.json {"created": "..."}

A **campaign is the session of one conversation**: it can hold many turns; one
turn ends with ``deliver`` and the human keeps talking. The shift machine
(`genie agent`) writes the files; this module projects them and turns the
human's actions (new conversation / say / stop / select) into files.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

__all__ = ["campaign", "sessions", "current", "select", "new_session",
           "start", "say", "stop", "running", "any_running",
           "rename_session", "delete_session"]

MAX_ACTIONS = 400
_CAP = {"code": 400, "output": 600, "error": 600, "text": 3000, "handoff": 400,
        "report": 4000, "path": 200}
_FEED_KEYS = ("ev", "code", "path", "ok", "output", "error", "to", "handoff",
              "text", "at", "preset", "report")


def _clip(key: str, value):
    if not isinstance(value, str):
        return value
    cap = _CAP.get(key, 200)
    return value if len(value) <= cap else value[:cap] + "…"


def _clip_close(close: dict, verb: str) -> dict:
    if verb == "switch":
        return {"to": close.get("to"), "handoff": _clip("handoff", close.get("handoff"))}
    if verb == "error":
        return {"error": _clip("error", close.get("error") or "")}
    return {"report": _clip("report", close.get("report") or "")}


def _adir(workspace) -> Path:
    return Path(workspace) / "agent"


def _sdir(workspace) -> Path:
    return _adir(workspace) / "sessions"


def _pid_alive(pid) -> bool:
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if os.name == "nt":                     # pythonw / detached: os.kill(pid, 0) lies
        from .app import pid_alive
        return pid_alive(pid)
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _run_file(workspace, sid) -> Path:
    return _sdir(workspace) / sid / "run.json"


def running(workspace, sid=None) -> dict | None:
    """The session's running child (``None`` when there is none alive)."""
    adir = _adir(workspace)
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
    if not _pid_alive(data.get("pid")):
        return None
    return data


def any_running(workspace) -> bool:
    """Is any conversation in this case running right now?

    The window-close guard asks this (2026-12-09): closing the app kills the
    engine, so a running turn would be cut short — worth one confirmation.
    """
    return any(running(workspace, d.name) is not None
               for d in _sdir(workspace).glob("*") if d.is_dir())


def current(workspace) -> str | None:
    """Which conversation the panel shows (``agent/current.json``)."""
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


def new_session(workspace) -> str:
    sid = _next_id(workspace)
    d = _sdir(workspace) / sid
    d.mkdir(parents=True, exist_ok=True)
    (d / "meta.json").write_text(json.dumps({"created": _now()}), encoding="utf-8")
    select(workspace, sid)
    return sid


def _meta(workspace, sid) -> dict:
    f = _sdir(workspace) / sid / "meta.json"
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def rename_session(workspace, sid: str, title: str) -> dict:
    """Give a conversation a name of its own (``meta.json``); the task stays."""
    d = _sdir(workspace) / sid
    if not d.is_dir():
        return {"ok": False, "error": f"no such session: {sid}"}
    meta = _meta(workspace, sid)
    title = str(title or "").strip()[:80]
    if title:
        meta["title"] = title
    else:
        meta.pop("title", None)                  # empty = back to the task's first line
    (d / "meta.json").write_text(json.dumps(meta, ensure_ascii=False),
                                 encoding="utf-8")
    return {"ok": True, "session": sid, "title": title}


def delete_session(workspace, sid: str) -> dict:
    """Remove one conversation's records. The design (model/files) is untouched."""
    if running(workspace, sid):
        return {"ok": False, "error": "this conversation is running — stop it first"}
    d = _sdir(workspace) / sid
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


def _spawn(workspace, sid, task, preset, popen) -> dict:
    """One child process = the same `genie agent` CLI (a turn; no new script)."""
    d = _sdir(workspace) / sid
    d.mkdir(parents=True, exist_ok=True)
    (d / "stop.flag").unlink(missing_ok=True)
    argv = [sys.executable, "-X", "utf8", "-c",
            "import sys; from genie.host.cli import main; "
            "raise SystemExit(main(sys.argv[1:]))",
            "agent", "--case", str(Path(workspace).resolve()),
            "--session", sid, "--preset", preset]
    if task:
        argv.append(task)
    log = d / "run.log"
    spawn = popen or subprocess.Popen
    with log.open("ab") as fh:
        fh.write(f"\n=== start task={str(task or '')[:120]!r} preset={preset}\n".encode("utf-8"))
        proc = spawn(argv, stdout=fh, stderr=subprocess.STDOUT,
                     cwd=str(Path(workspace).resolve()), close_fds=True)
    (d / "run.json").write_text(json.dumps(
        {"pid": proc.pid, "started": _now(), "preset": preset,
         "task": task or ""}, ensure_ascii=False, indent=1), encoding="utf-8")
    return {"ok": True, "pid": proc.pid, "session": sid}


def start(workspace, task: str, *, preset: str = "explorer", popen=None) -> dict:
    """Start a **new conversation** in ``workspace`` (its first turn)."""
    task = str(task or "").strip()
    if not task:
        return {"ok": False, "error": "the task is empty"}
    sid = new_session(workspace)
    return _spawn(workspace, sid, task, preset, popen)


def say(workspace, text: str, *, preset: str = "explorer", popen=None) -> dict:
    """The human speaks — one entry for every case of "message sent".

    No conversation yet → start one. A turn is running → the loop reads the
    line between actions (steer). The last turn delivered → a new turn starts
    with the previous answer as context. (The host decides; the panel has one
    button.)
    """
    text = str(text or "").strip()
    if not text:
        return {"ok": False, "error": "the message is empty"}
    sid = current(workspace)
    if sid is None:
        return start(workspace, text, preset=preset, popen=popen)
    d = _sdir(workspace) / sid
    if not (d / "task.md").is_file():           # 空会话：这条就是它的第一条（任务）
        res = _spawn(workspace, sid, text, preset, popen)
        res["spawned"] = True
        return res
    with (d / "inbox.md").open("a", encoding="utf-8") as fh:
        fh.write(text + "\n")
    if running(workspace, sid):
        return {"ok": True, "spawned": False, "session": sid}
    res = _spawn(workspace, sid, None, preset, popen)
    res["spawned"] = True
    return res


def stop(workspace, sid: str | None = None) -> dict:
    """Ask the loop to stop after the current action (it closes the turn)."""
    sid = sid or current(workspace)
    if not sid:
        return {"ok": False, "error": "no conversation in this case"}
    d = _sdir(workspace) / sid
    d.mkdir(parents=True, exist_ok=True)
    (d / "stop.flag").write_text("stop\n", encoding="utf-8")
    return {"ok": True}


def _now() -> str:
    import time
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _session_dir(workspace, sid) -> Path:
    return _sdir(workspace) / sid


def _project(workspace, sid) -> dict:
    adir = _session_dir(workspace, sid)
    task_file = adir / "task.md"
    out: dict = {
        "session": sid,
        "exists": adir.is_dir(),
        "task": task_file.read_text(encoding="utf-8").strip() if task_file.is_file() else "",
        "handoff": (adir / "handoff.md").read_text(encoding="utf-8").strip()
        if (adir / "handoff.md").is_file() else "",
        "shifts": [],
        "done": False,
        "report": None,
        "running": bool(running(workspace, sid)),
    }
    last_verb = None
    for sd in sorted((p for p in (adir / "shifts").glob("[0-9][0-9][0-9][0-9]")
                      if p.is_dir()), key=lambda p: p.name):
        shift: dict = {"n": int(sd.name), "preset": None, "actions": [], "close": None}
        tr = sd / "transcript.jsonl"
        if tr.is_file():
            for line in tr.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    continue
                if ev.get("ev") == "open" and not shift["preset"]:
                    shift["preset"] = ev.get("preset")
                if ev.get("ev") == "resume":
                    # 续班（Q142：人的一句话续同一班）是记账，不是给用户看的动作；
                    # 面板上它不该变成一张空卡片。
                    shift["preset"] = shift["preset"] or ev.get("preset")
                    continue
                shift["actions"].append({k: _clip(k, v) for k, v in ev.items()
                                         if k in _FEED_KEYS})
        cl = sd / "close.json"
        if cl.is_file():
            try:
                shift["close"] = json.loads(cl.read_text(encoding="utf-8"))
            except ValueError:
                shift["close"] = None
            if shift["close"]:
                verb = shift["close"].get("verb")
                if verb:
                    extra = _clip_close(shift["close"], verb)
                    hit = next((a for a in shift["actions"] if a.get("ev") == verb), None)
                    if hit is None:
                        shift["actions"].append({"ev": verb, **extra})
                    else:
                        # the transcript line carries only the verb; the close file
                        # carries the payload (report / handoff) — merge, never duplicate
                        hit.update({k: v for k, v in extra.items() if k not in hit})
                last_verb = verb
                if verb == "deliver":
                    out["report"] = _clip("report", shift["close"].get("report") or "")
        out["shifts"].append(shift)
    last_shift = out["shifts"][-1] if out["shifts"] else None
    out["done"] = bool(last_shift and last_shift.get("close")
                        and last_shift["close"].get("verb") == "deliver")
    feed = [(s["n"], a) for s in out["shifts"] for a in s["actions"]]
    out["feed"] = [{"shift": n, **a} for n, a in feed[-MAX_ACTIONS:]]
    out["running"] = bool(out["running"]) and not out["done"]
    out["current"] = (out["feed"][-1]["shift"] if out["feed"] else None)
    out["live_preset"] = next((s["preset"] for s in reversed(out["shifts"])
                               if s["close"] is None), None)
    return out


def campaign(workspace, sid: str | None = None) -> dict:
    """The panel's view of one conversation (default: ``current``)."""
    sid = sid or current(workspace)
    if sid is None:
        return {"exists": False, "sessions": sessions(workspace), "session": None}
    out = _project(workspace, sid)
    out["sessions"] = sessions(workspace)
    return out


def sessions(workspace) -> list[dict]:
    """Every conversation in this case, newest first (panel's left rail)."""
    out = []
    for d in _sdir(workspace).glob("*"):
        if not d.is_dir():
            continue
        sid = d.name
        task_file = d / "task.md"
        task = task_file.read_text(encoding="utf-8").strip() if task_file.is_file() else ""
        proj = _project(workspace, sid)
        last_at = max((a.get("at") or 0 for a in proj["feed"]), default=0)
        if not last_at:                      # empty conversation: sort by creation
            meta = d / "meta.json"
            try:
                last_at = (meta.stat().st_mtime if meta.is_file() else d.stat().st_mtime)
            except OSError:
                last_at = 0
        last = proj["shifts"][-1] if proj["shifts"] else None
        bad = bool(last and last.get("close")
                   and last["close"].get("verb") == "error")
        named = str(_meta(workspace, sid).get("title") or "")
        out.append({"id": sid, "error": bad,
                    "title": named or (task.splitlines()[0][:80] if task else ""),
                    "task": task, "running": proj["running"], "done": proj["done"],
                    "updated": last_at, "shifts": len(proj["shifts"])})
    out.sort(key=lambda s: (s["updated"], len(s["id"])), reverse=True)
    return out
