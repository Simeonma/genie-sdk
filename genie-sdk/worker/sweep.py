"""genie.worker.sweep — the parameter-sweep driver: the three verbs
(``genie.add_param_sweep`` / ``genie.run_param_sweep`` /
``genie.delete_param_sweep``) plus the run loop. A sweep point is
**a job** (the same word, the same machine as ``genie.fdtd.run``): the
per-point record ``{parameters, cfg, doc, job_id}`` is an index line's
in-memory mirror — no brand name, no second execution semantics.

The loop is the submit chain, batched (Q10):

1. expand (core/orchestration.expand — per-point errors carry the point
   number) → resolved per-point configs;
2. ``parameter_sweep_<name>/`` — one folder per name (coexisting names);
   re-running a name clears and re-stages it (one current batch per name,
   Q4.2-style);
3. one batch ``chain.submit`` (single POST, the wire format is already
   batch-shaped);
4. stage each point (the same staging machine, doc = the point document:
   allocator=0, inflight=[that job], no recipe member — the authoritative
   recipe copy stays in the main document);
5. collect **as each job finishes** (``chain.as_completed`` — completion
   order): inject the result into the point document → run the same
   analysis tail hook against it (silent failures, recorded as
   ``analysis_errors`` in the index line) → rewrite the index atomically
   (one write per job);
6. return the ``WorkerSweep`` handle.

One exec, blocks until the whole batch is terminal (busy-rejects
everything else; ``genie._cancel`` stays the only out-of-band door — canceled
jobs ride the bad-point path). Zero terminal lines: progress rides the
wait loop's rollup (one card for the whole batch); ``on_failure``
``abort`` cancels the still-live jobs at the first bad point and raises
``GenieJobError`` (the same exception / wording as ``genie.fdtd.run``); the
account stays on disk.

Definitions are data, not code — ``add`` takes the whole definition in
one call (no add/update split: that split exists for analysis because code
arrives by file import); same name overwrites; the document is the
authoritative copy (``sweeps.json`` member).
"""
from __future__ import annotations

import re
import shutil
import time
from pathlib import Path

import numpy as np

from genie.core import archive
from genie.core import results as core_results
from genie.net import TERMINAL_OK, GenieJobError
from genie.core.orchestration import expand
from genie.core.orchestration.sweep import (INDEX_VERSION, Sweep,
                                            doc_name, write_index)

from . import chain

__all__ = ["add_verb", "run_verb", "delete_verb", "validate_name",
           "WorkerSweep"]

#: A definition name becomes a path component — filesystem-safe
#: characters only (letters / digits / underscore / hyphen).
_NAME_RE = re.compile(r"^[A-Za-z0-9_-]+$")

_ON_FAILURE = ("continue", "abort")


def validate_name(name) -> str:
    """A sweep name is a folder component: letters / digits / ``_`` / ``-``.
    One rule, two callers (``add_verb`` and the rename path in ``api``)."""
    if not isinstance(name, str) or not _NAME_RE.match(name):
        raise RuntimeError(
            f"param_sweep name {name!r} is invalid — letters / digits / "
            f"'_' / '-' only (it becomes a folder name)")
    return name


def sweep_dir(env, name) -> Path:
    """``<main doc dir>/parameter_sweep_<name>/``."""
    return Path(env.doc_path).parent / f"parameter_sweep_{name}"


def sync_sweeps(env) -> None:
    """Registry → document (immediate atomic write when the document
    exists; no document = deferred to staging / `_save`)."""
    doc = env.doc_path
    if doc and Path(doc).is_file():
        archive.write_sweeps(doc, env.sweeps)


def _axis_values(seq) -> list:
    """One axis's sequence → plain list (list / tuple / ndarray pass;
    ndarray flattened by ``tolist`` — vector parameter values stay
    nested lists)."""
    if isinstance(seq, np.ndarray):
        seq = seq.tolist()
    if not isinstance(seq, (list, tuple)):
        raise TypeError(
            "param_sweep axis values must be a sequence (list / tuple / "
            f"ndarray), got {type(seq).__name__}")
    if not seq:
        raise ValueError(
            "param_sweep axis values must be non-empty (a single-element "
            "[x] is valid)")
    return list(seq)


def validate_def(parameters, *, mode="product", on_failure="continue"):
    """Validate one sweep definition (shape / mode / 512-point rule).

    Shared by the legacy ``add_verb`` and the Q25 ``set`` path so the
    two entry points cannot drift."""
    if not isinstance(parameters, dict) or not parameters:
        raise TypeError(
            "parameters must be a non-empty {parameter: sequence} dict")
    if mode not in ("product", "zip"):
        raise ValueError(f"mode must be 'product' or 'zip', got {mode!r}")
    if on_failure not in _ON_FAILURE:
        raise ValueError(
            f"on_failure must be one of {_ON_FAILURE}, got "
            f"{on_failure!r}")
    defs = {k: _axis_values(v) for k, v in parameters.items()}
    expand.SweepSpec(                      # early axis / zip / 512 rules
        parameters=[expand.SweepAxisSpec(name=k, values=v)
                    for k, v in defs.items()], mode=mode)
    return defs


def add_verb(env, name, parameters, *, mode="product", n_gpu=None,
             on_failure="continue"):
    """Define a named sweep: ``{name: {parameters, mode, n_gpu,
    on_failure}}``; same name overwrites (a definition is one line of
    data — redefining is editing). The name must be filesystem-safe (it
    becomes a folder name)."""
    validate_name(name)
    defs = validate_def(parameters, mode=mode, on_failure=on_failure)
    env.sweeps[name] = {"parameters": defs,
                        "mode": mode, "n_gpu": n_gpu,
                        "on_failure": on_failure}
    sync_sweeps(env)
    return None


def delete_verb(env, name):
    """Delete a definition (document synced; the folder on disk is
    untouched — the data is yours, delete it yourself). Idempotent:
    unknown names are silent."""
    env.sweeps.pop(name, None)
    sync_sweeps(env)
    return None


def _store_point(env, doc, jid, cfg) -> dict:
    """Store one point's results into its document — **through
    ``chain.store_result``**, the one place where "results stored ⇒
    analyses run" lives (so the per-point tail cannot drift from the
    single-run one). Failures come back as ``{recipe: detail}`` and ride
    the index row's ``analysis_errors`` (zero terminal lines)."""
    return chain.store_result(env, str(doc), jid,
                              state=chain.state_for(cfg, 0, []))


def run_verb(env, model, name) -> "WorkerSweep":
    """Run one named sweep; blocks until the whole batch is terminal.
    Returns the ``WorkerSweep`` handle (``abort`` raises
    ``GenieJobError``; the account stays on disk)."""
    d = env.sweeps.get(name)
    if d is None:
        known = f" (known: {sorted(env.sweeps)})" if env.sweeps else ""
        raise RuntimeError(
            f"no param_sweep named {name!r} — add_param_sweep first"
            f"{known}")
    base = model.to_config()
    spec = expand.SweepSpec(              # axis/zip/512 rules raise here
        parameters=[expand.SweepAxisSpec(name=k, values=v)
                    for k, v in d["parameters"].items()],
        mode=d["mode"])
    cfgs = expand.validate_sweep_config(spec, base)
    n = len(cfgs)

    folder = sweep_dir(env, name)
    if folder.exists():
        shutil.rmtree(folder)             # re-run = clear and re-stage
    folder.mkdir(parents=True)

    jids = chain.submit(env, model, cfgs, n_gpu=d["n_gpu"])
    jid_to_i = {jid: i + 1 for i, jid in enumerate(jids)}
    rows: list = [None] * n
    index = {"version": INDEX_VERSION,
             "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
             "sweep": name, "mode": d["mode"],
             # L-79：轴值入账（第三列）——"R vs theta"不用再回定义重算；
             # 旧 index（两列）读侧照读（Sweep.axis_values 退 None）
             "axes": [[k, len(v), list(v)]
                      for k, v in d["parameters"].items()],
             "jobs": []}
    for i, (cfg, jid) in enumerate(zip(cfgs, jids), start=1):
        # Q38: point documents are slot-shaped (openable like the main
        # document); the point's payload config rides as the single slot.
        kind = cfg.get("solver") or "fdtd"
        doc_cfg = {"model": cfg.get("model") or {},
                   "solvers": [{"name": kind, "kind": kind, "id": 1,
                                "config": cfg.get("config") or {}}]}
        chain.stage(env, model, [jid], doc=str(folder / doc_name(i)),
                    cfg=doc_cfg)
    write_index(folder, index)

    abort_error = None
    done: set = set()
    for out in chain.as_completed(env, jids):
        jid = out["job_id"]
        i = jid_to_i[jid]
        done.add(jid)
        row = {"i": i, "job_id": jid, "doc": doc_name(i),
               "state": out["state"], "ok": out["state"] in TERMINAL_OK,
               "cfg": cfgs[i - 1]}
        if out.get("error"):
            row["error"] = out["error"]
        if row["ok"]:
            doc = folder / doc_name(i)
            errors = _store_point(env, doc, jid, cfgs[i - 1])
            if errors:
                row["analysis_errors"] = errors
        elif d["on_failure"] == "abort" and abort_error is None:
            # first bad point: cut the jobs that are still alive (this is
            # what as_completed makes possible), then keep collecting
            abort_error = GenieJobError(jid, out["state"],
                                        error=out.get("error"))
            chain.cancel(env, [j for j in jids if j not in done])
        rows[i - 1] = row
        index["jobs"] = [r for r in rows if r is not None]
        write_index(folder, index)        # one atomic write per job
    if abort_error is not None:
        raise abort_error
    return WorkerSweep(env, folder)


class WorkerSweep(Sweep):
    """The handle ``f.run_param_sweep`` returns: the pure read face. There
    is **no batch re-run of analyses here** — an analysis belongs to the
    document it lives in (each point document carries its own recipe copy
    and its own output, Q67), so a sweep only **reads** the stored outputs
    (``get_analysis``) and lifts them like monitor results."""

    def __init__(self, env, dir):
        super().__init__(dir)
        self._env = env

