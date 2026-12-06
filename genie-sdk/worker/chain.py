"""genie.worker.chain — the submission chain: the one machine both
``genie.fdtd.run`` and the sweep driver share (Q10: "a sweep is a batched
submit" is expressed by this shared module — the import graph says it).

Contents (moved verbatim from run.py, zero behavior change):

- batch submission (``submit`` — wire format is always batch-shaped;
  single = batch of 1), validation (the sole validation surface), the
  payload rule (action parameters never written back to the model);
- staging (``stage`` — "submitting invalidates the prior run": whole
   document, no results, the run history becomes this batch; staging counts as
  one save) and the state builder;
- the wait loop: ``as_completed`` (incremental delivery — poll /gw once
  per tick, deliver each job **the moment it reaches a terminal state**;
  the progress job card is refreshed along the way) and ``wait`` (the
  drain-all shell, completion order, reports without judging — failure
  policy belongs to the driver);
- ``cancel`` (cut in-flight jobs).

Silent throughout: zero terminal lines (the five golden rows live here as
constants but are emitted by run's public verb / post's tail hook).
"""
from __future__ import annotations

import json
import os
import time
import zipfile

from genie import ipc
from genie.core import archive
from genie.core.model.draft import digest
from genie.net import (TERMINAL_BAD, TERMINAL_OK, GenieConfigError)
from ..core.param import resolve_parameters, validate_for_ui

__all__ = ["submit", "wait", "as_completed", "cancel", "stage",
           "state_for"]

#: Wait loop tick (seconds) — poll /gw once per second. A fixed constant,
#: not a knob (stays out of the signature); tests patch the module
#: attribute.
_POLL_S = 1.0

#: Document format version (the state.json format field)
_FORMAT = 4

# The five terminal lines (the single copy; the fifth is emitted only when
# the analysis tail fails, zero lines on success)
ROW_SUBMIT_ONE = "submitted job {id}"
ROW_DONE = "done job {id}: result saved"
ROW_FAILED = "failed job {id}: {detail}"
ROW_CANCELED = "canceled job {id}"
ROW_ANALYSIS_FAILED = "analysis failed {name} job {id}: {detail}"


def _normalize(model, cfg_or_cfgs):
    """Argument normalization: None = promote the live model; dict = single;
    list = batch. → (single, [cfg…])."""
    if cfg_or_cfgs is None:
        return True, [model.to_config()]
    if isinstance(cfg_or_cfgs, dict):
        return True, [cfg_or_cfgs]
    return False, list(cfg_or_cfgs)


def _validate(cfgs) -> None:
    """Pre-submit validation (the sole validation surface); failure →
    GenieConfigError (error paths carry per-field details, so users can
    debug without opening a browser)."""
    errs = []
    for cfg in cfgs:
        errs.extend(validate_for_ui(cfg))
    if errs:
        raise GenieConfigError(
            "run.precheck: " + "; ".join(
                f"{e.get('loc') or 'cfg'}: {e.get('msg')}" for e in errs),
            detail=errs)


def _resolve(cfgs):
    """Promotion to what the engine gets: numeric slots holding an
    expression string (``"L*2"``, Q13) are evaluated against the
    parameters table here — one call to ``protocol.resolve``, the only
    implementation. The document keeps the authored form (expressions +
    table); the payload carries the numbers."""
    return [resolve_parameters(cfg) for cfg in cfgs]


def _payload(cfgs, n_gpu, build=False, plan=False):
    """Action parameters go only into the submit payload, never written back
    to the model (the parameter set maps one-to-one onto RunSpec fields:
    n_gpu via run_fdtd, build via build_fdtd, plan via auto_grid — Q35/Q55)."""
    run = {}
    if n_gpu is not None:
        run["n_gpu"] = n_gpu
    if build:
        run["build"] = True
    if plan:
        run["plan"] = True
    if not run:
        return cfgs
    return [{**c, "run": {**(c.get("run") or {}), **run}} for c in cfgs]


def state_for(cfg: dict, allocator, runs=None, staged_digest=None) -> dict:
    """The four-column state document (format / allocator / digest /
    runs). ``runs`` = the document's run history (Q133). Staging passes
    the new batch (submitting invalidates the prior run); a regular save
    passes ``current_runs(doc_path)`` (the history must not evaporate on
    a model save); ``settle_run`` builds the terminal write-back."""
    return {"format": _FORMAT,
            "allocator": allocator,
            "digest": staged_digest or digest(cfg),
            "runs": list(runs)}


def run_entry(job_id: str, state: str = "running", error=None,
              kind: str = "run", report=None) -> dict:
    """One run-history entry (the single shape; archive validates it).
    ``kind``: ``run`` = a simulation (product = results/ member);
    ``build`` / ``plan`` = a measurement of the document (product = the
    digest ``compute`` report, kept on the entry; no results/ member)."""
    e = {"job_id": str(job_id), "kind": kind, "state": state}
    if error:
        e["error"] = str(error)
    if report is not None:
        e["report"] = report
    return e


def settle_run(runs, job_id: str, state: str, error=None, report=None,
              voided=False) -> list:
    """Return a new run history with ``job_id``'s entry written back to
    its terminal state — kind is kept from the staged entry (never
    re-guessed at terminal time), an optional ``report`` (build / plan)
    rides along; an entry absent from the history is appended (never
    lost)."""
    kind = next((r.get("kind", "run") for r in runs
                 if r.get("job_id") == job_id), "run")
    entry = run_entry(job_id, state, error, kind=kind, report=report)
    if voided:
        entry["voided"] = True
    out = [dict(r) for r in runs if r.get("job_id") != job_id]
    out.append(entry)
    return out


def current_runs(doc_path) -> list:
    """The document's run history from disk (missing / unreadable → [])."""
    if not doc_path:
        return []
    try:
        return archive.read_state(doc_path)["runs"]
    except Exception:                       # noqa: BLE001 — no document yet
        return []



def has_live_result(doc_path) -> bool:
    """Result-bound lock state (Q134) — archive.binds_result over the
    document's run history (the one definition)."""
    return archive.binds_result(current_runs(doc_path))


def void_last_run(env, doc_path) -> bool:
    """``genie.switch_to_edit()``: mark the last run voided — one atomic
    document rewrite via ``settle`` (the same writer every terminal
    write-back uses); results/ members stay until the next run replaces
    them. Returns False when there was nothing to void."""
    runs = current_runs(doc_path)
    r = archive.last_run(runs)
    if not r or r.get("voided"):
        return False
    settle(env, doc_path, r["job_id"], r.get("state", "done"),
           r.get("error"), r.get("report"), voided=True)
    return True


def _staged_runs(doc_path, ids, kind: str) -> list:
    """The run history a staging writes. ``run``: the new batch alone
    (submitting invalidates the prior run — its entries go with its
    results). ``build`` / ``plan``: the document's existing **run** entries
    + the new measurement entries (a measurement keeps the results it
    measures, so it keeps their account too; older measurements are not
    history worth keeping — the latest report is the one that matters)."""
    new = [run_entry(j, kind=kind) for j in ids]
    if kind == "run":
        return new
    kept = [r for r in current_runs(doc_path) if r.get("kind", "run") == "run"]
    return kept + new

def stage(env, model, ids, *, doc=None, cfg=None, kind: str = "run") -> str:
    """Staging: writes the whole document, no results (submitting
    invalidates — old analysis outputs vanish with it), the run history
    becomes this batch (each id a ``running`` entry; Q133 — submitting
    invalidates the prior run, the old entries go with its results);
    digest = the staging fingerprint (staging counts as one save — a
    failed job leaves the model not dirty).

    ``doc=None`` = the main document (cfg from the live model, allocator =
    the model's allocator; the recipe set enters from current in-memory
    values). ``doc`` given = a **point document** (cfg required,
    allocator=0 — ``Model.from_config`` resumes from max): it carries its
    **own copy** of the analysis recipes — a `.gensim` owns its analysis,
    the recipes are not a shared document-level thing (Q67)."""
    if cfg is None:
        cfg = model.to_document()
    allocator = model.last_id if doc is None else 0
    recipes = env.analysis
    sweeps = env.sweeps if doc is None else None
    structures = env.structures if doc is None else None
    archive.save(doc if doc is not None else env.doc_path,
                 simconfig=cfg,
                  state=state_for(cfg, allocator, _staged_runs(
                      doc if doc is not None else env.doc_path, ids, kind)),
                  analysis=recipes, sweeps=sweeps,
                  structures=structures,
                  # a measurement (build / plan) keeps the run results — and
                  # with them their run entries (results and account travel together)
                  carry_result_from=(doc if doc is not None else env.doc_path)
                  if kind != "run" else None)
    return cfg


def store_result(env, doc_path, jid, *, run_analysis=True) -> dict:
    """**The one place** where storing a job's results also runs that
    document's analyses — "results stored ⇒ analyses run" lives here, so
    every driver that stores results (single run, sweep point, a future
    PSO driver) inherits the tail for free and cannot forget it.

    Also **the one place** a run's success is written back to the
    document's run history (Q133): the entry for ``jid`` becomes
    ``done`` inside the same atomic inject — callers never hand-build
    state. Injects the result member into ``doc_path``, then runs every
    **complete** recipe of that document (the world = this document: its
    own model, parameters and results). Returns ``{recipe: detail}`` for
    failed recipes — reporting belongs to the caller (a single run emits
    one line per failure, a sweep point records them in its index row)."""
    archive.inject_result(doc_path, jid, env.client().stream_result(jid),
                          settled_state(doc_path, jid, "done"))
    if not run_analysis:
        return {}
    from . import analysis as analysis_mod   # lazy: analysis imports this module
    return analysis_mod.run_all(env, doc_path, jid)


def settled_state(doc_path, jid, state, error=None, report=None,
                 voided=False) -> dict:
    """The document's current state with ``jid``'s run entry settled to
    a terminal state (``done`` / ``failed`` / ``killed`` / ``canceled``).
    Read-modify-write over the on-disk state — the one builder of
    terminal state; success rides ``store_result``'s atomic inject,
    the other terminals ride ``settle``."""
    runs = settle_run(current_runs(doc_path), jid, state, error, report,
                      voided)
    try:
        on_disk = archive.read_state(doc_path)
    except Exception:                       # noqa: BLE001 — no document yet
        on_disk = {}
    return {"format": _FORMAT,
            "allocator": on_disk.get("allocator", 0),
            "digest": on_disk.get("digest", ""),
            "runs": runs}


def settle(env, doc_path, jid, state, error=None, report=None,
           voided=False) -> None:
    """Write a run's **non-success** terminal state — or a measurement's
    (build / plan) success with its report — back into the document's run
    history: one atomic document rewrite, no result member touched. The
    failed-run counterpart of ``store_result``'s write-back, and the one
    place a build/plan report is kept. A missing document is a no-op."""
    if not doc_path or not os.path.isfile(doc_path):
        return
    st = settled_state(doc_path, jid, state, error, report, voided)
    with zipfile.ZipFile(doc_path) as z:
        cfg = json.loads(z.read("simconfig.json").decode("utf-8"))
    archive.save(doc_path, simconfig=cfg, state=st,
                 carry_result_from=doc_path, analysis=env.analysis,
                 sweeps=env.sweeps, structures=env.structures)


def submit(env, model, cfg_or_cfgs=None, *, n_gpu=None, build=False,
           plan=False):

    """Submit and return handles immediately (no staging, no waiting, zero
    terminal text; single = batch of 1, same shape as the public surface).
    Staging is main-document semantics; point documents are the driver's
    own business."""
    single, cfgs = _normalize(model, cfg_or_cfgs)
    _validate(cfgs)
    cfgs = _resolve(cfgs)                                # expression slots → numbers (Q13)
    ids = env.client().submit(_payload(cfgs, n_gpu, build, plan))  # always batch form
    if not isinstance(ids, list):
        ids = [ids]
    env.inflight.update(ids)
    return ids[0] if single else ids


def _progress_row(by_id: dict, kinds: dict | None = None) -> dict:
    """Per-tick rollup for the wait loop (ipc kind=progress).

    行长进度（2026-12-06 站长拍）：一格 = 一个作业的**行真相**——
    state / queue_pos（>0 才带）/ progress / eta_s / error，running 另带
    energy_ratio。digest 对象不再整份入环：1Hz × N 作业曾把 1000 条环
    灌满、since=0 回放 1.3MB（L-98③）；ETA 与能量比两个标量在此提前
    抽出，完整帧仍随 statuses 线与结果 h5 attrs 交付。GUI 按行渲染
    （单跑 = 一行、扫参 = N 行），不再折叠成 n/N。"""
    done = sum(1 for s in by_id.values() if s["state"] in TERMINAL_OK)
    failed = sum(1 for s in by_id.values() if s["state"] in TERMINAL_BAD)
    jobs = {}
    for jid, s in by_id.items():
        item = {"state": s["state"]}
        k = (kinds or {}).get(jid)          # run / build (from the staged run history)
        if k and k != "run":
            item["kind"] = k                # the row says what the job is (Q133)
        for k in ("progress", "eta_s", "error"):
            if s.get(k) is not None:
                item[k] = s[k]
        if s.get("queue_pos"):
            item["queue_pos"] = s["queue_pos"]
        if s.get("queue_reason"):
            item["queue_reason"] = s["queue_reason"]
        dg = s.get("digest")
        comp = (dg.get("compute") or {}) if isinstance(dg, dict) else {}
        if comp.get("energy_ratio") is not None:
            item["energy_ratio"] = comp["energy_ratio"]
        jobs[jid] = item
    return ipc.out(f"{done + failed}/{len(by_id)}",
                   kind=ipc.OUT_KIND_PROGRESS,
                   data={"total": len(by_id), "done": done,
                         "failed": failed, "jobs": jobs})


def as_completed(env, ids, kinds=None):
    """Incremental wait: poll the batch once per tick, deliver each job
    **the moment it reaches a terminal state** (completion order — this is
    what makes an abort-mode driver able to cancel jobs that are still
    alive). Refreshes the progress job card along the way; zero terminal
    text; reports terminal states without judging. Yields
    ``{job_id, state, error?}``; the batch's in-flight ids are cleared
    once the loop drains. ``kinds`` = ``{job_id: run|build}`` for the row
    display (defaults to the main document's staged entries; a driver that
    stages other documents passes its own)."""
    ids = [ids] if isinstance(ids, str) else list(ids)
    if kinds is None:                                   # the staged entries of this batch
        kinds = {r["job_id"]: r.get("kind", "run")
                 for r in current_runs(env.doc_path)}
    seen: dict = {}
    while len(seen) < len(ids):
        by_id = {s["job_id"]: s for s in env.client().job_statuses(ids)}
        env.emit(_progress_row(by_id, kinds))
        for jid in ids:
            if jid in seen:
                continue
            st = by_id[jid]["state"]
            if st in TERMINAL_OK or st in TERMINAL_BAD:
                seen[jid] = by_id[jid]
                yield {"job_id": jid, "state": st,
                       **({"error": by_id[jid]["error"]}
                          if by_id[jid].get("error") else {})}
        if len(seen) < len(ids):
            time.sleep(_POLL_S)
    env.inflight.difference_update(ids)


def wait(env, handles) -> "list[dict]":
    """Wait for a batch of jobs to reach a terminal state, collecting them
    in completion order (= draining ``as_completed``); zero terminal text.
    Reports terminal states without judging — failure policy belongs to the
    driver layer. Returns ``[{job_id, state, error?}]`` (completion
    order)."""
    return list(as_completed(env, handles))


def cancel(env, handles=None) -> None:
    """Cancel in-flight jobs (dialed straight through the gateway; zero
    terminal text). ``handles=None`` = every in-flight job of this f (the
    inflight tracked on the exec surface)."""
    ids = ([handles] if isinstance(handles, str) else list(handles)) \
        if handles is not None else list(env.inflight)
    client = env.client()
    for jid in ids:
        client.cancel(jid)
    env.inflight.difference_update(ids)
