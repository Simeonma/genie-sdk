'genie.worker.chain — the submission chain: the one machine both ``genie.fdtd.run`` and the sweep driver share (Q10: "a sweep is a batched submit" is expressed …'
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

__all__ = ["submit", "as_completed", "cancel", "stage",
           "state_for", "sync_member"]

#: Wait loop tick (seconds) — poll /gw once per second. A fixed constant,
#: not a knob (stays out of the signature); tests patch the module
#: attribute.
_POLL_S = 1.0

#: Document format version (the state.json format field)
_FORMAT = 4

# The five single-run lifecycle messages. Analysis only reports failures.
ROW_SUBMIT_ONE = "submitted job {id}"
ROW_DONE = "done job {id}: result saved"
ROW_FAILED = "failed job {id}: {detail}"
ROW_CANCELED = "canceled job {id}"
ROW_ANALYSIS_FAILED = "analysis failed {name} job {id}: {detail}"

def _validate(cfgs) -> None:
    errs = []
    for cfg in cfgs:
        errs.extend(validate_for_ui(cfg))
    if errs:
        raise GenieConfigError(
            "run.precheck: " + "; ".join(
                f"{e.get('loc') or 'cfg'}: {e.get('msg')}" for e in errs),
            detail=errs)

def _payload(cfgs, n_gpu, build=False, plan=False):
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

def state_for(cfg: dict, allocator, runs=None) -> dict:
    'The four-column state document (format / allocator / digest / runs).'
    return {"format": _FORMAT,
            "allocator": allocator,
            "digest": digest(cfg),
            "runs": list(runs)}

def run_entry(job_id: str, state: str = "running", error=None,
              kind: str = "run", report=None) -> dict:
    'One run-history entry (the single shape; archive validates it).'
    e = {"job_id": str(job_id), "kind": kind, "state": state}
    if error:
        e["error"] = str(error)
    if report is not None:
        e["report"] = report
    return e

def current_runs(doc_path) -> list:
    "The document's run history from disk (missing / unreadable → [])."
    if not doc_path:
        return []
    try:
        return archive.read_state(doc_path)["runs"]
    except Exception:                       # noqa: BLE001 — no document yet
        return []

def has_live_result(doc_path) -> bool:
    "Result-bound lock state (Q134) — archive.binds_result over the document's run history (the one definition)."
    return archive.binds_result(current_runs(doc_path))

def void_last_run(env, doc_path) -> bool:
    '``genie.switch_to_edit()``: mark the last run voided — one atomic document rewrite via ``settle`` (the same writer every terminal write-back uses); results/ …'
    runs = current_runs(doc_path)
    r = archive.last_run(runs)
    if not r or r.get("voided"):
        return False
    settle(env, doc_path, r["job_id"], r.get("state", "done"),
           r.get("error"), r.get("report"), voided=True)
    return True

def sync_member(env, write, registry) -> None:
    'Registry → document: the member is rewritten at once when the document exists (no document = deferred to staging / ``save``).'
    doc = env.doc_path
    if doc and os.path.isfile(doc):
        write(doc, registry)

def _staged_runs(doc_path, ids, kind: str) -> list:
    new = [run_entry(j, kind=kind) for j in ids]
    if kind == "run":
        return new
    kept = [r for r in current_runs(doc_path) if r.get("kind", "run") == "run"]
    return kept + new

def stage(env, model, ids, *, doc=None, cfg=None, kind: str = "run") -> str:
    'Staging: writes the whole document, no results (submitting invalidates — old analysis outputs vanish with it), the run history becomes this batch (each id a …'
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

def store_result(env, doc_path, jid, *, report=None) -> dict:
    '**The one place** where storing a job\'s results also runs that document\'s analyses — "results stored ⇒ analyses run" lives here, so every driver that stores …'
    archive.inject_result(doc_path, jid, env.client().stream_result(jid),
                          settled_state(doc_path, jid, "done", report=report))
    from . import analysis as analysis_mod   # lazy: analysis imports this module
    return analysis_mod.run_all(env, doc_path, jid)

def settled_state(doc_path, jid, state, error=None, report=None,
                  voided=False) -> dict:
    "The document's current state with ``jid``'s run entry settled to a terminal state (``done`` / ``failed`` / ``killed`` / ``canceled``); the entry's kind is kept from the staged entry."
    runs = current_runs(doc_path)
    kind = next((r.get("kind", "run") for r in runs
                 if r.get("job_id") == jid), "run")
    entry = run_entry(jid, state, error, kind=kind, report=report)
    if voided:
        entry["voided"] = True
    runs = [dict(r) for r in runs if r.get("job_id") != jid] + [entry]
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
    "Write a run's **non-success** terminal state — or a measurement's (build / plan) success with its report — back into the document's run history: one atomic …"
    if not doc_path or not os.path.isfile(doc_path):
        return
    st = settled_state(doc_path, jid, state, error, report, voided)
    with zipfile.ZipFile(doc_path) as z:
        cfg = json.loads(z.read("simconfig.json").decode("utf-8"))
    archive.save(doc_path, simconfig=cfg, state=st,
                 carry_result_from=doc_path, analysis=env.analysis,
                 sweeps=env.sweeps, structures=env.structures)

def submit(env, cfg_or_cfgs, *, n_gpu=None, build=False, plan=False):
    'Submit and return handles immediately (no staging, no waiting, zero terminal text; single = batch of 1, same shape as the public surface).'
    single = isinstance(cfg_or_cfgs, dict)
    cfgs = [cfg_or_cfgs] if single else list(cfg_or_cfgs)
    cfgs = _payload(cfgs, n_gpu, build, plan)
    _validate(cfgs)
    cfgs = [resolve_parameters(cfg) for cfg in cfgs]
    ids = env.client().submit(cfgs)  # always batch form
    return ids[0] if single else ids

def _compute(status: dict) -> dict:
    report = status.get("digest")
    compute = report.get("compute") if isinstance(report, dict) else None
    return compute if isinstance(compute, dict) else {}

def _progress_row(by_id: dict, kinds: dict | None = None) -> dict:
    done = sum(1 for s in by_id.values() if s["state"] in TERMINAL_OK)
    failed = sum(1 for s in by_id.values() if s["state"] in TERMINAL_BAD)
    jobs = {}
    for jid, s in by_id.items():
        item = {"state": s["state"]}
        k = (kinds or {}).get(jid)          # run / build (from the staged run history)
        if k and k != "run":
            item["kind"] = k
        for k in ("progress", "eta_s", "error"):
            if s.get(k) is not None:
                item[k] = s[k]
        if s.get("queue_pos"):
            item["queue_pos"] = s["queue_pos"]
        if s.get("queue_reason"):
            item["queue_reason"] = s["queue_reason"]
        comp = _compute(s)
        if comp.get("energy_ratio") is not None:
            item["energy_ratio"] = comp["energy_ratio"]
        jobs[jid] = item
    return ipc.out(f"{done + failed}/{len(by_id)}",
                   kind=ipc.OUT_KIND_PROGRESS,
                   data={"total": len(by_id), "done": done,
                         "failed": failed, "jobs": jobs})

def as_completed(env, ids, kinds=None):
    'Incremental wait: poll the batch once per tick, deliver each job **the moment it reaches a terminal state** (completion order — this is what makes an …'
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
                compute = _compute(by_id[jid])
                messages = compute.get("source_reference_warnings")
                if isinstance(messages, list):
                    for message in messages:
                        if isinstance(message, str) and message.strip():
                            env.emit(ipc.out(f"warning for job {jid}: {message}"))
                harmonics = compute.get("harmonics")
                yield {"job_id": jid, "state": st,
                       **({"harmonics": harmonics} if harmonics else {}),
                       **({"error": by_id[jid]["error"]}
                          if by_id[jid].get("error") else {})}
        if len(seen) < len(ids):
            time.sleep(_POLL_S)

def cancel(env, handles) -> None:
    'Cancel in-flight jobs (dialed straight through the gateway; zero terminal text).'
    ids = [handles] if isinstance(handles, str) else list(handles)
    client = env.client()
    for jid in ids:
        client.cancel(jid)
