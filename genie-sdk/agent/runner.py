"""genie.agent.runner — ``genie agent``: run a campaign (Q141 M2).

Thin on purpose: build the brain (``ChatModel`` over the user's endpoint),
give the loop the live Studio session as its one hand, run until the shift
delivers, print what happened. All long-horizon state is the case directory
(``loop.run_case``); this module keeps none.
"""
from __future__ import annotations

import sys

from . import run_code
from .loop import ShiftError, run_case
from .model import ChatModel, ModelConfig, ModelError

__all__ = ["StudioSession", "main"]


class StudioSession:
    """The loop's ``exec`` facade over the **live** Studio session.

    ``run_code`` blocks to the run's terminal state and returns
    ``{ok, output, error}`` — exactly what ``loop`` asks of a session.
    """

    def __init__(self, *, plate_path: str | None = None):
        self._plate = plate_path
        self.calls = 0

    def exec(self, code: str) -> dict:
        self.calls += 1
        return run_code(code, plate_path=self._plate)


class _Told:
    """Prints what is happening (the transcript keeps the full record)."""

    def __init__(self, session, brain, log):
        self.session, self.brain, self._log = session, brain, log
        self.shift = 0

    def act(self, ctx):
        if ctx["shift"] != self.shift:
            self.shift = ctx["shift"]
            self._log(f"shift {ctx['shift']:04d} [{ctx['preset'].id}]"
                      + (f"  handoff: {ctx['handoff']}" if ctx["handoff"] else ""))
        action = self.brain.act(ctx)
        name = type(action).__name__.lower()
        if name == "exec":
            first = str(action.code).strip().splitlines()[0][:100] if str(action.code).strip() else ""
            self._log(f"  exec  {first}")
        elif name == "read":
            self._log(f"  read  {action.path}")
        elif name == "switch":
            self._log(f"  switch -> {action.to}: {action.handoff}")
        elif name == "deliver":
            self._log("  deliver")
        return action


def main(case: str, *, task: str | None = None, model_cfg: dict,
         first_preset: str = "explorer", session: str | None = None,
         max_shifts: int | None = None, plate_path: str | None = None,
         log=print) -> int:
    """Entry for the ``genie agent`` verb. Returns a process exit code."""
    try:
        cfg = ModelConfig.from_dict(model_cfg)
    except ModelError as e:
        log(f"genie agent: {e}")
        return 2
    root, sid = _session_root(case, session)
    root.mkdir(parents=True, exist_ok=True)
    live = StudioSession(plate_path=plate_path)
    brain = ChatModel(cfg, record=_recorder(root))
    resume_shift, resume_messages = _replay(root)
    try:
        out = run_case(root, live, _Told(live, brain, log), task=task,
                       first_preset=first_preset, max_shifts=max_shifts,
                       read_root=case, resume=(resume_shift, resume_messages))
    except (ShiftError, ModelError) as e:
        log(f"genie agent: {e}")
        _close_open_shift(root, str(e))
        _clear_run_json(root)
        return 1
    _clear_run_json(root)
    if out["report"] is None:
        log(f"genie agent: stopped after {out['shifts']} shift(s); "
            f"next preset {out['next']!r} — run again in this directory to continue")
        return 0
    log("")
    log(out["report"])
    return 0


def _replay(root):
    """The last shift's context, rebuilt from its ``model.jsonl`` (write-ahead log).

    Returns ``(shift, messages)`` — ``shift`` is the shift the log belongs to, or
    ``(None, [])`` when this conversation has no model log yet. An unanswered
    trailing ``request`` is harmless: its messages are in the rebuilt list, and
    the model will simply be asked again.
    """
    import json
    from pathlib import Path

    sd = None
    for p in sorted((Path(root) / "shifts").glob("[0-9][0-9][0-9][0-9]"),
                    key=lambda x: x.name):
        sd = p
    if sd is None:
        return None, []
    f = sd / "model.jsonl"
    if not f.is_file():
        return None, []
    messages = []
    for line in f.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            ev = json.loads(line)
        except ValueError:
            continue
        if ev.get("ev") not in ("request", "call"):
            continue
        appended = ev.get("appended") or []
        if appended and appended[0].get("role") == "system":
            messages = list(appended)        # a shift always starts with system
        else:
            messages.extend(appended)
    if not messages:
        return None, []
    return int(sd.name), messages


def _recorder(root):
    """Every model call, verbatim, into ``<conversation>/shifts/NNNN/model.jsonl``.

    This is the mechanism (not a patch): the only place the model is called is
    ``ChatModel._request``, and it calls this recorder — nothing can bypass it.
    """
    import json
    import time
    from pathlib import Path

    def record(ev: dict) -> None:
        sd = Path(root) / "shifts" / f"{int(ev.get('shift') or 1):04d}"
        sd.mkdir(parents=True, exist_ok=True)
        line = dict(ev)
        line.setdefault("at", round(time.time(), 3))
        with (sd / "model.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line, ensure_ascii=False) + "\n")

    return record


def _session_root(case, session):
    """``(<case>/agent/sessions/<sid>, sid)`` — the conversation this run drives."""
    from pathlib import Path
    case = Path(case)
    sid = session or _current_sid(case) or "1"
    return case / "agent" / "sessions" / sid, sid


def _current_sid(case) -> str | None:
    import json
    from pathlib import Path
    f = Path(case) / "agent" / "current.json"
    try:
        return str(json.loads(f.read_text(encoding="utf-8")).get("session") or "") or None
    except (OSError, ValueError):
        return None


def _close_open_shift(case: str, error: str) -> None:
    """An open shift that dies writes a close (verb="error") — the panel shows it;
    a shift must never look "still running" because its process is gone."""
    import json
    from pathlib import Path
    shifts = sorted((p for p in (Path(case) / "shifts").glob("[0-9][0-9][0-9][0-9]")
                     if p.is_dir()), key=lambda p: p.name)
    if not shifts:
        return
    f = shifts[-1] / "close.json"
    if f.is_file():
        return
    f.write_text(json.dumps({"verb": "error", "error": error[:2000]},
                            ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def _clear_run_json(case: str) -> None:
    """This process owns ``<case>/agent/run.json`` while it runs; drop it on the
    way out so a delivered campaign never looks alive (the host also checks done)."""
    import json
    import os
    from pathlib import Path
    f = Path(case) / "run.json"
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return
    # 这轮跑完了就该消失：pid 比对在 Windows venv 下并不可靠（实测常不相等），
    # 直接删——同一 case 不会有两个 run（host 在 spawn 前已经挡住）。
    f.unlink(missing_ok=True)


if __name__ == "__main__":                  # pragma: no cover — the entry is `genie agent`
    sys.exit(2)
