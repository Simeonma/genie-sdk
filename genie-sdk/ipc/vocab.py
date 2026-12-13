'genie.ipc.vocab — the words and constructors of the host↔worker pipe (their one and only home).'
from __future__ import annotations

__all__ = [
    # words
    "OP_EXEC", "EV_READY", "EV_OUT", "EV_CFG", "EV_DONE",
    "OUT_KIND_ERROR", "OUT_KIND_PROGRESS",
    "OUT_KIND_MATFIT", "OUT_KIND_MATLIB", "OUT_KIND_DATASET",
    "OUT_KINDS",
    # constructors (one per message)
    "exec", "ready", "out", "cfg", "done",
]

# ── words (the one and only home)────────────────────────────────────────────────

OP_EXEC = "exec"

EV_READY = "ready"
EV_OUT = "out"
EV_CFG = "cfg"
EV_DONE = "done"

OUT_KIND_ERROR = "error"     # red error line; the text is the payload
# Rollup of the current batch (emitter = the worker/run wait loop,
# consumer = cards):
# data = {total, done, failed, jobs: {job_id: {state, progress?,
#         digest?}}} — progress is optional (display only, never decides
# terminal state); digest = P1-21 job narration snapshot (genie-digest/1,
# contract in the optics repo docs/DIGEST.md; statuses carry it, SDK
# passes it through untouched); a single run is a batch of length 1
OUT_KIND_PROGRESS = "progress"
OUT_KIND_MATFIT = "matfit"
# Material-library name list (emitter = f.material_library; consumer = the
# GUI's material dialog picker). Data = {materials: [{name, source}, ...]}.
OUT_KIND_MATLIB = "matlib"
# Plot data (emitter = f._plot_data, the internal GUI bridge; consumer =
# the Visualize panel). Data = {rid, ok, view? | error? | needs_output?,
# outputs?} — ``view`` is one JSON-safe 1-D/2-D slice of a /3 Dataset
# (core.results.dataset_view); ``rid`` correlates the reply with the plot
# that asked. Never a terminal line (text is empty).
OUT_KIND_DATASET = "dataset"
OUT_KINDS = frozenset({OUT_KIND_ERROR, OUT_KIND_PROGRESS,
                       OUT_KIND_MATFIT, OUT_KIND_MATLIB, OUT_KIND_DATASET})

# ── op (host → worker; built by session)──────────────────────────────

def exec(id, code, *, fresh=False, echo=True):
    'The one and only write channel.'
    return {"op": OP_EXEC, "id": int(id), "code": str(code),
            "fresh": bool(fresh), "echo": bool(echo)}

# ── ev (worker → host; built by worker)────────────────────────────────

def ready():
    "Worker-ready signal (consumed by the session's spawn wait)."
    return {"ev": EV_READY}

def out(text, kind=None, data=None):
    'Terminal-ring entry.'
    if kind is None and data is not None:
        raise ValueError("out: data requires a structured kind")
    if kind is not None and kind not in OUT_KINDS:
        raise ValueError(f"out: unknown kind {kind!r} "
                         f"(frozen set: {sorted(OUT_KINDS)})")
    m = {"ev": EV_OUT, "text": str(text)}
    if kind is not None:
        m["kind"] = kind
        if data is not None:
            m["data"] = data
    return m

def cfg(snapshot, resolved=None):
    'Model projection (a SimConfig-shaped dict, sent up the pipe unchanged; snapshot fields only, no meta fields).'
    m = {"ev": EV_CFG, "cfg": snapshot}
    if resolved is not None:
        m["resolved"] = resolved
    return m

def done(id, ok, err=None):
    'Exec completion signal (busy released);'
    m = {"ev": EV_DONE, "id": int(id), "ok": bool(ok)}
    if err is not None:
        m["err"] = str(err)
    return m
