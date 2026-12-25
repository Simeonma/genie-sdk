'genie.worker.sweep — the parameter-sweep driver: the three verbs (``genie.add_param_sweep`` / ``genie.run_param_sweep`` / ``genie.delete_param_sweep``) plus …'
from __future__ import annotations

import re
import shutil
import time
from pathlib import Path

import numpy as np

from genie import ipc
from genie.core import archive
from genie.core.model import Model
from genie.net import (TERMINAL_OK, TERMINAL_FAILED, GenieJobError)
from genie.core.orchestration import expand
from genie.core.orchestration.sweep import (INDEX_VERSION, Sweep,
                                            doc_name, read_index,
                                            write_index)

from . import chain

__all__ = ["run_verb", "validate_name", "WorkerSweep"]

#: A definition name becomes a path component — filesystem-safe
#: characters only (letters / digits / underscore / hyphen).
_NAME_RE = re.compile(r"^[A-Za-z0-9_-]+$")

_ON_FAILURE = ("continue", "abort")

def validate_name(name) -> str:
    'A sweep name is a folder component: letters / digits / ``_`` / ``-``.'
    if not isinstance(name, str) or not _NAME_RE.match(name):
        raise RuntimeError(
            f"param_sweep name {name!r} is invalid — letters / digits / "
            f"'_' / '-' only (it becomes a folder name)")
    return name

def sweep_dir(env, name) -> Path:
    '``<main doc dir>/parameter_sweep_<name>/``.'
    return Path(env.doc_path).parent / f"parameter_sweep_{name}"

def _axis_values(seq) -> list:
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
    'Validate one sweep definition (shape / mode / 512-point rule).'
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

def run_verb(env, model, name, points=None) -> "WorkerSweep":
    'Run one named sweep; blocks until the batch is terminal.'
    d = env.sweeps.get(name)
    if d is None:
        known = f" (known: {sorted(env.sweeps)})" if env.sweeps else ""
        raise RuntimeError(
            f"no param_sweep named {name!r} — add_param_sweep first"
            f"{known}")
    folder = sweep_dir(env, name)
    if points:
        return _run_points(env, name, folder, points, d)

    base = model.run_template()
    spec = expand.SweepSpec(              # axis/zip/512 rules raise here
        parameters=[expand.SweepAxisSpec(name=k, values=v)
                    for k, v in d["parameters"].items()],
        mode=d["mode"])
    cfgs = expand.validate_sweep_config(spec, base)
    n = len(cfgs)

    if folder.exists():
        shutil.rmtree(folder)             # re-run = clear and re-stage
    folder.mkdir(parents=True)
    jids = chain.submit(env, cfgs, n_gpu=d["n_gpu"])
    jid_to_i = {jid: i + 1 for i, jid in enumerate(jids)}
    index = {"version": INDEX_VERSION,
             "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
             "sweep": name, "mode": d["mode"],
             "axes": [[k, len(v), list(v)]
                      for k, v in d["parameters"].items()],
             "points": [{"i": i, "doc": doc_name(i),
                         "parameters": _point_params(cfgs[i - 1], base)}
                        for i in range(1, n + 1)]}
    for i, (cfg, jid) in enumerate(zip(cfgs, jids), start=1):
        _stage_point(env, model, cfg, jid, folder / doc_name(i))
    write_index(folder, index)
    _collect(env, name, d, folder, jids, jid_to_i)
    return WorkerSweep(env, folder)

def _stage_point(env, model, cfg, jid, doc):
    kind = cfg["solver"]
    doc_cfg = {"model": cfg.get("model") or {},
               "solvers": [{"name": kind, "kind": kind, "id": 1,
                            "config": cfg.get("config") or {}}]}
    if kind in ("rcwa", "eigen"):
        # cfg already contains the point's resolved geometry and wire cuts.
        # Keep the declared name and editable controls in the point document.
        doc_cfg["solvers"] = model.to_document()["solvers"][:1]
    chain.stage(env, model, [jid], doc=str(doc), cfg=doc_cfg)

def _point_params(cfg: dict, base: dict) -> dict:
    try:
        return {k: v for k, v in (cfg.get("parameters") or {}).items()
                if (base.get("parameters") or {}).get(k) != v}
    except Exception:                     # noqa: BLE001 — provenance only
        return {}

def _collect(env, name, d, folder, jids, jid_to_i):
    abort_error = None
    done: set = set()
    kinds = {}
    for jid, i in jid_to_i.items():           # each point's kind lives in its own document
        for r in chain.current_runs(folder / doc_name(i)):
            if r["job_id"] == jid:
                kinds[jid] = r.get("kind", "run")
    for out in chain.as_completed(env, jids, kinds):
        jid = out["job_id"]
        i = jid_to_i[jid]
        done.add(jid)
        if out["state"] in TERMINAL_OK:
            errors = chain.store_result(env, str(folder / doc_name(i)), jid)
            if errors:                    # 静默记账 → 终端一行
                env.emit(ipc.out(
                    f"analysis failed for sweep {name} point {i}: "
                    + "; ".join(f"{k}: {v}" for k, v in errors.items())))
        else:
            chain.settle(env, str(folder / doc_name(i)), jid, out["state"],
                         out.get("error"))
        if out["state"] in TERMINAL_FAILED and d["on_failure"] == "abort" \
                and abort_error is None:
            abort_error = GenieJobError(jid, out["state"],
                                        error=out.get("error"))
            chain.cancel(env, [j for j in jids if j not in done])
    if abort_error is not None:
        raise abort_error

def _run_points(env, name, folder, points, d):
    idx = read_index(folder)
    # v3 manifest: points; a v2 index carried the same {i, doc} in jobs
    docs = {int(r["i"]): r["doc"]
            for r in (idx.get("points") or idx.get("jobs") or [])}
    missing = [i for i in points if i not in docs]
    if missing:
        raise RuntimeError(
            f"run_sweep({name!r}, points=…): no point {missing} in this "
            f"sweep (points: {sorted(docs)})")
    cfgs, jids = [], []
    for i in points:
        doc = folder / docs[i]
        pm = Model.from_config(archive.read_config(doc))
        cfgs.append(pm.to_config(next(iter(pm._solvers))))
    jids = chain.submit(env, cfgs, n_gpu=d["n_gpu"])
    jid_to_i = {jid: i for i, jid in zip(points, jids)}
    for i, cfg, jid in zip(points, cfgs, jids):
        _stage_point(env, env.model, cfg, jid, folder / docs[i])
    _collect(env, name, d, folder, jids, jid_to_i)
    return WorkerSweep(env, folder)

class WorkerSweep(Sweep):
    'The handle ``f.run_param_sweep`` returns: the pure read face.'
    def __init__(self, env, dir):
        super().__init__(dir)
        self._env = env
