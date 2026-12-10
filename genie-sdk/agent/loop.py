"""genie.agent.loop — the shift loop (Q141, M1).

A **shift** is one clean model session with one preset. The shift ends with
exactly two verbs: ``Switch`` (hand over to a successor preset, four-field
handoff) or ``Deliver`` (report to the human, the campaign is over). The
brain picks its successor; the loop only checks the allow list.

Long-horizon = everything lives on disk under ``<case>/agent/``::

    task.md                     the requirement (written once)
    handoff.md                  ROOT / SETTLED / TRIED / NEXT, overwritten at each switch
    shifts/0001/preset.md       the preset used, verbatim (provenance)
    shifts/0001/transcript.jsonl
    shifts/0001/close.json      {"verb": "switch"|"deliver", ...}

Kill the process at any point; ``run_case`` resumes from the last close.
The loop knows nothing about Studio: the live session arrives as a facade
with one method, ``exec(code) -> {"ok", "output", "error"}``.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

from .preset import Preset, PresetError, available as _available
from .preset import parse as _parse_preset

__all__ = ["Exec", "Read", "Switch", "Deliver", "ShiftError", "run_case",
           "agent_dir", "shifts", "handoff_text", "read_document"]

#: The installed package directory (``…/genie``) — the manual's home.
PACKAGE_DIR = Path(__file__).resolve().parents[1]
_MAX_READ = 40000                 # chars handed back to the brain (the manual is ~29 kB)


# ── the two closing verbs and the hand ─────────────────────────────────────

@dataclass(frozen=True)
class Exec:
    """The one hand M1 ships: run code in the live Studio session."""
    code: str
    thought: str = ""        # the model's reasoning that led here (for the record)


@dataclass(frozen=True)
class Read:
    """Read a document: the manual (``genie/…``) or a file in the case.

    Knowledge lives in documents (Q6.5); a brain with no way to read one is
    left guessing the API — measured 2026-12-08: 12 execs, most of them
    fumbling. Allowed roots: the installed package (``genie/…``) and the case.
    """
    path: str
    thought: str = ""


@dataclass(frozen=True)
class Switch:
    """Hand this shift over: the successor preset + the four-field handoff."""
    to: str
    handoff: str
    thought: str = ""


@dataclass(frozen=True)
class Deliver:
    """The campaign is over: report to the human."""
    report: str
    thought: str = ""


class ShiftError(RuntimeError):
    """The loop cannot continue (missing preset, broken brain, bad close)."""


# ── case directory ─────────────────────────────────────────────────────────

def agent_dir(root) -> Path:
    """Where one conversation keeps its shifts (``<case>/agent/sessions/<sid>``).

    The caller passes the conversation root; the host owns the layout.
    """
    return Path(root)


def shifts(root) -> list[Path]:
    d = agent_dir(root) / "shifts"
    return sorted((p for p in d.glob("[0-9][0-9][0-9][0-9]") if p.is_dir()), key=lambda p: p.name)


def handoff_text(root) -> str:
    f = agent_dir(root) / "handoff.md"
    return f.read_text(encoding="utf-8").strip() if f.exists() else ""


def _last_close(root) -> dict | None:
    for sd in reversed(shifts(root)):
        f = sd / "close.json"
        if f.exists():
            return json.loads(f.read_text(encoding="utf-8"))
    return None


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def replay_messages(sd: Path) -> list[dict]:
    """One shift's model context, rebuilt from its write-ahead log (model.jsonl).

    A ``request`` line carries the messages **appended since the previous line**
    (the request is a superset of the last one), so the file replays by
    concatenation; a ``call`` line is the same shape from an older writer.
    """
    f = Path(sd) / "model.jsonl"
    if not f.is_file():
        return []
    messages: list[dict] = []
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
    return messages


def _log(fh, ev: str, **fields) -> None:
    fh.write(json.dumps({"ev": ev, "at": round(time.time(), 3), **fields},
                        ensure_ascii=False) + "\n")
    fh.flush()


def read_document(path: str, case_dir) -> dict:
    """Resolve and read one document for the brain.

    ``genie/…`` = inside the installed package (the manual, the presets);
    anything else = relative to the case. Nothing outside those two roots,
    ever — the brain must not become a general file reader.
    """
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


# ── the loop ───────────────────────────────────────────────────────────────

def run_case(root, session, brain, *, task: str | None = None,
             first_preset: str = "explorer", presets=None,
             max_shifts: int | None = None, read_root=None,
             resume: tuple | None = None) -> dict:
    """Run shifts until one delivers (or ``max_shifts`` is reached).

    ``session``: object with ``exec(code) -> dict`` (the live Studio session;
        a fake one in tests).
    ``brain``: object with ``act(ctx) -> Exec | Switch | Deliver``; ``ctx`` is
        built fresh for each shift (``shift``, ``preset``, ``task``,
        ``handoff``, ``observations``) — no previous transcript (K2).
    ``root``: the conversation directory (task / handoff / shifts live here);
        ``read_root``: what ``read`` may open besides ``genie/…`` (the case).
    ``max_shifts``: stop seam (restart tests / human watchdog), not a budget.

    Returns ``{"report", "shifts", "next"}``; ``report`` is the delivered text,
    or ``None`` when the run stopped by ``max_shifts`` (``next`` = pending
    preset).
    """
    case = Path(root)
    adir = agent_dir(case)
    adir.mkdir(parents=True, exist_ok=True)

    task_file = adir / "task.md"
    if task is not None and not task_file.exists():
        _write(task_file, task.rstrip() + "\n")
    elif task is not None:
        # 已有 campaign：这句话是**新一轮的用户消息**，不是改写任务
        with (adir / "inbox.md").open("a", encoding="utf-8") as fh:
            fh.write(task.strip() + "\n")
    elif not task_file.exists():
        raise ShiftError(f"no task: {task_file} does not exist (pass task=...)")
    task_text = task_file.read_text(encoding="utf-8").strip()

    preset_map = presets if presets is not None else _available()

    last = _last_close(case)
    open_shift = None
    for sd in reversed(shifts(case)):
        if (sd / "close.json").is_file():
            break
        open_shift = sd
    # 上次被中断（有班次但没有 close）→ 接着它跑（同一条对话，上下文原样）
    resume_shift, resume_messages = resume if resume else (None, [])
    # 人的一句话**不新开班**（站长 2026-12-10 拍）：交过班、交付过之后用户再说话，
    # 回到最后一次开班的那条会话里继续说，preset 还是那一班的——不然用户每说一句
    # 就被重置回第一班，等于把长程对话拆成一问一答。
    all_shifts = shifts(case)
    tail = all_shifts[-1] if all_shifts else None
    resume_tail = False
    resume_report = ""
    tail_close: dict | None = None
    if tail is not None and (tail / "close.json").is_file():
        try:
            tail_close = json.loads((tail / "close.json").read_text(encoding="utf-8"))
        except ValueError:
            tail_close = None
    # 交班（switch）除外：接班的那一班还没跑，人的话不能把它顶掉。
    if task is not None and tail is not None and (tail_close or {}).get("verb") != "switch":
        resume_report = _last_report(case)   # 关掉的 close 会被删，正文先留一份
        open_shift = tail
        resume_tail = True
        (tail / "close.json").unlink(missing_ok=True)       # 这一班重新开着
    if last and last.get("verb") == "deliver" and not _has_unread(case):
        # 这一轮已交付、也没人再说话：幂等返回（CLI 重跑不空转）
        return {"report": last.get("report"), "shifts": len(shifts(case)),
                "next": None}
    next_preset = (last or {}).get("to") or first_preset

    done = 0
    while True:
        preset = preset_map.get(next_preset)
        if preset is None:
            raise ShiftError(f"unknown preset {next_preset!r} "
                             f"(known: {', '.join(sorted(preset_map))})")
        continuing = bool(open_shift) and (
            resume_tail or resume_shift == int(open_shift.name))
        n = int(open_shift.name) if continuing else len(shifts(case)) + 1
        sd = adir / "shifts" / f"{n:04d}"
        if continuing:
            if not (sd / "preset.md").is_file():
                _write(sd / "preset.md", preset.text)
            else:
                # 续跑用**这一班自己落的快照**：人的话不换班，也就不换 preset。
                try:
                    preset = _parse_preset(
                        (sd / "preset.md").read_text(encoding="utf-8"),
                        source="preset.md")
                except PresetError:
                    pass                     # 快照坏了就用计划里那个，不炸
        else:
            sd.mkdir(parents=True)
            _write(sd / "preset.md", preset.text)           # provenance, verbatim
        open_shift = None                    # 只续这一次；下一班由 brain 决定
        resume_tail = False

        previous = _last_report(case)
        if continuing and not previous:
            # 续的那一班：它的 close 刚被删掉（重新开着），上一轮的交付正文在内存里。
            # 只给这一班；之后由 brain 开的新班只看盘上的 close（否则会把旧报告
            # 当成"上一轮"，2026-12-10 审计实测到过）。
            previous = resume_report
        ctx = {"shift": n, "preset": preset, "task": task_text,
               "handoff": handoff_text(case), "observations": [], "inbox": [],
               "previous": previous,
               "resume": (resume_messages or replay_messages(sd)) if continuing else None}
        seen_file = adir / "inbox.seen"
        seen = int(seen_file.read_text(encoding="utf-8") or 0) if seen_file.is_file() else 0
        mode = "a" if continuing else "w"
        with (sd / "transcript.jsonl").open(mode, encoding="utf-8") as fh:
            if continuing:
                _log(fh, "resume", preset=preset.id)
            else:
                _log(fh, "open", preset=preset.id, handoff=ctx["handoff"])
            while True:
                if (adir / "stop.flag").is_file():
                    _write_close(sd, {"verb": "stopped"})
                    _log(fh, "stopped")
                    return {"report": None, "shifts": n, "next": None, "stopped": True}
                seen = _drain_inbox(case, ctx, seen, seen_file, fh)
                try:
                    action = brain.act(ctx)
                except Exception as e:      # a broken brain ends the campaign loudly
                    raise ShiftError(f"brain failed in shift {n}: {type(e).__name__}: {e}") from e
                if action.thought:
                    _log(fh, "think", text=action.thought[:4000])
                if isinstance(action, Exec):
                    res = _exec(session, action.code)
                    ctx["observations"].append({"code": action.code, **res})
                    _log(fh, "exec", code=action.code, ok=res.get("ok"),
                         output=res.get("output"), error=res.get("error"))
                    continue
                if isinstance(action, Read):
                    res = read_document(action.path, read_root or case)
                    ctx["observations"].append({"path": action.path, **res})
                    _log(fh, "read", path=action.path, ok=res.get("ok"),
                         chars=res.get("chars"), error=res.get("error"))
                    continue
                if isinstance(action, Switch):
                    problem = _switch_problem(action, preset, preset_map)
                    if problem:
                        ctx["observations"].append({"error": problem})
                        _log(fh, "error", error=problem)
                        continue                        # the shift owns the retry
                    _write(adir / "handoff.md", action.handoff.strip() + "\n")
                    _write_close(sd, {"verb": "switch", "to": action.to,
                                      "handoff": action.handoff.strip()})
                    _log(fh, "switch", to=action.to)
                    next_preset = action.to
                    break
                if isinstance(action, Deliver):
                    _write_close(sd, {"verb": "deliver", "report": action.report})
                    _log(fh, "deliver")
                    return {"report": action.report, "shifts": n, "next": None}
                raise ShiftError(f"brain returned {action!r}; expected Exec / Switch / Deliver")
        done += 1
        if max_shifts is not None and done >= max_shifts:
            return {"report": None, "shifts": n, "next": next_preset}


def _has_unread(case) -> bool:
    """有人在上一次交付之后又说了话（inbox 有超出已读偏移的内容）。"""
    f = Path(case) / "inbox.md"
    if not f.is_file():
        return False
    seen_file = Path(case) / "inbox.seen"
    seen = int(seen_file.read_text(encoding="utf-8") or 0) if seen_file.is_file() else 0
    return len(f.read_text(encoding="utf-8")) > seen


def _last_report(case) -> str:
    """上一轮交付的正文（作为新一轮的上下文；没有就是空串）。"""
    for sd in reversed(shifts(case)):
        f = sd / "close.json"
        if f.is_file():
            try:
                body = json.loads(f.read_text(encoding="utf-8"))
            except ValueError:
                continue
            if body.get("verb") == "deliver" and body.get("report"):
                return str(body["report"])[:4000]
    return ""


def _drain_inbox(case, ctx, seen: int, seen_file: Path, fh) -> int:
    """The human's messages (``<case>/agent/inbox.md``) enter the shift here.

    Append-only file, offset kept beside it: every line delivered to the
    brain exactly once, in order — the panel's "say something" writes it.
    """
    f = Path(case) / "inbox.md"
    if not f.is_file():
        return seen
    text = f.read_text(encoding="utf-8")
    if len(text) <= seen:
        return seen
    fresh = text[seen:]
    for line in fresh.splitlines():
        if line.strip():
            ctx["inbox"].append(line.strip())
            _log(fh, "inbox", text=line.strip())
    seen_file.write_text(str(len(text)), encoding="utf-8")
    return len(text)


def _write_close(sd: Path, body: dict) -> None:
    _write(sd / "close.json", json.dumps(body, ensure_ascii=False, indent=1) + "\n")


def _switch_problem(action: Switch, preset: Preset, preset_map: dict) -> str | None:
    if action.to not in preset_map:
        return (f"switch target {action.to!r} is not a preset "
                f"(known: {', '.join(sorted(preset_map))})")
    if preset.allow and action.to not in preset.allow:
        return (f"switch target {action.to!r} is not on this preset's allow list "
                f"({', '.join(preset.allow)})")
    if not action.handoff.strip():
        return "switch needs a handoff (ROOT / SETTLED / TRIED / NEXT)"
    return None


def _exec(session, code: str) -> dict:
    try:
        res = session.exec(code)
    except Exception as e:                    # a broken session is an observation, not a crash
        return {"ok": False, "output": "", "error": f"{type(e).__name__}: {e}"}
    if not isinstance(res, dict):
        return {"ok": False, "output": "", "error": f"session returned {type(res).__name__}"}
    return {"ok": bool(res.get("ok")), "output": res.get("output") or "",
            "error": res.get("error")}
