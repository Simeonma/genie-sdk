'genie.core.archive — `.gensim` document container primitives.'
from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Iterable

def last_run(runs) -> dict | None:
    'The last **run-kind** entry of a run history (builds / plans are measurements and never bind the model — Q133/Q134).'
    for r in reversed(runs or []):
        if r.get("kind", "run") == "run":
            return r
    return None

def binds_result(runs) -> bool:
    'Does this run history bind a live result to the model? = its last run succeeded and was not voided by ``switch_to_edit`` (Q134).'
    r = last_run(runs)
    return bool(r) and r.get("state") == "done" and not r.get("voided")

__all__ = ["STATE_KEYS", "RUN_STATES", "RUN_KINDS", "LegacyDocumentError",
           "lift_state", "last_run", "binds_result",
           "Writer", "save",
           "inject_result", "read_config",
           "read_state", "result_jobs", "extract_result", "read_recipes",
           "write_recipes", "read_sweeps", "write_sweeps", "inject_analysis",
           "remove_analysis", "analysis_names", "read_analysis",
           "read_structures", "write_structures"]

_CONFIG_MEMBER = "simconfig.json"
_STATE_MEMBER = "state.json"
_RESULT_PREFIX = "results/"
_RESULT_SUFFIX = ".h5"
_RECIPE_MEMBER = "analysis.json"
_LEGACY_RECIPE_MEMBER = "post_analyze.json"
_SWEEPS_MEMBER = "sweeps.json"
_STRUCTURES_MEMBER = "structures.json"
_ANALYSIS_PREFIX = "analysis/"
_ANALYSIS_SUFFIX = ".h5"
#: The retired output member family (loud one-liner on read, no migration).
_LEGACY_ANALYSIS_PREFIX = "post/"
_LEGACY_ANALYSIS_SUFFIX = ".npz"
_COPY_CHUNK = 1 << 20                      # streaming copy chunk size (used when carrying over result members)
# members carried over by streaming (STORED); everything else is re-written
# whole with its original ZipInfo (compression and timestamps kept)
_LARGE_PREFIXES = (_RESULT_PREFIX, _ANALYSIS_PREFIX)

def _json_bytes(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, indent=1).encode("utf-8")

STATE_KEYS = ("format", "allocator", "digest", "runs")
#: v4 reader accepts the v3 shape (``inflight`` list) and lifts it: each
#: id becomes a ``running`` entry (the refresh path asks the gateway once
#: and settles it). Old writers are refused on the way in — one shape.
_RUN_STATES = ("running", "done", "failed", "killed", "canceled")
RUN_KINDS = ("run", "build", "plan")
RUN_STATES = _RUN_STATES

def lift_state(state: dict) -> dict:
    'Any known state.json shape → the v4 dict (``inflight`` ids become ``running`` run entries).'
    if "runs" in state:
        return state
    if "inflight" in state:
        state = dict(state)
        ids = state.pop("inflight")
        if not isinstance(ids, list):
            raise ValueError("state.json 'inflight' must be a list of job ids")
        state["runs"] = [{"job_id": str(j), "kind": "run",
                          "state": "running"} for j in ids]
        return state
    raise ValueError(f"state.json keys must be exactly {sorted(STATE_KEYS)}, "
                     f"got {sorted(state)}")

class LegacyDocumentError(RuntimeError):
    'A document (or one member of it) predates a format 断代 — stated loudly instead of silently treated as absent (Q67: the retired post_analyze.json / …'
def _check_state(state: dict) -> dict:
    state = lift_state(state)
    if set(state) != set(STATE_KEYS):
        raise ValueError(
            f"state.json keys must be exactly {sorted(STATE_KEYS)}, "
            f"got {sorted(state)}")
    if not isinstance(state["runs"], list):
        raise ValueError("state.json 'runs' must be a list")
    for run in state["runs"]:
        if (not isinstance(run, dict)
                or set(run) - {"job_id", "kind", "state", "error", "report",
                               "voided"}
                or not isinstance(run.get("job_id"), str)
                or run.get("state") not in _RUN_STATES
                or run.get("kind", "run") not in RUN_KINDS
                or ("report" in run and not isinstance(run["report"], dict))
                or ("voided" in run and not isinstance(run["voided"], bool))):
            raise ValueError(
                f"state.json run entries must be {{job_id, kind in "
                f"{RUN_KINDS}, state in {_RUN_STATES}, error?, report?}}, "
                f"got {run!r}")
    return state

def _replace(tmp, path):
    # A Windows reader (including /events reading state.json) can briefly
    # hold the destination open without FILE_SHARE_DELETE. Retry just the
    # atomic swap, never the archive writes or a consumed result stream.
    for delay in (0.005, 0.01, 0.02, 0.04, 0.08, 0.16):
        try:
            os.replace(tmp, path)
            return
        except PermissionError as exc:
            if getattr(exc, "winerror", None) not in (5, 32, 33):
                raise
            time.sleep(delay)
    os.replace(tmp, path)

class Writer:
    'Atomically write a whole `.gensim`: persist to temp → rename only on success.'
    def __init__(self, path) -> None:
        self._path = Path(path)
        self._tmp: Path | None = None
        self._zf: zipfile.ZipFile | None = None
        self._result_names: set = set()

    # -- lifecycle ------------------------------------------------------

    def __enter__(self) -> "Writer":
        fd, tmp = tempfile.mkstemp(dir=str(self._path.parent),
                                    prefix=self._path.name + ".",
                                    suffix=".tmp")
        os.close(fd)
        self._tmp = Path(tmp)
        self._zf = zipfile.ZipFile(self._tmp, "w", allowZip64=True)
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        tmp, zf = self._tmp, self._zf
        self._tmp = self._zf = None
        if exc_type is not None:      # failure: clean up temp, leave the original file untouched
            try:
                if zf is not None:
                    zf.close()
            finally:
                tmp.unlink(missing_ok=True)
            return False
        try:
            zf.close()
            _replace(tmp, self._path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        return False

    # -- member writes --------------------------------------------------

    def write_config(self, cfg: dict) -> None:
        'simconfig.json (small member, DEFLATED).'
        self._write_small(_CONFIG_MEMBER, cfg)

    def write_state(self, state: dict) -> None:
        'state.json (small member, DEFLATED).'
        self._write_small(_STATE_MEMBER, _check_state(state))

    def _write_small(self, member: str, obj: dict) -> None:
        self._zf.writestr(member, _json_bytes(obj),
                          compress_type=zipfile.ZIP_DEFLATED)

    def write_recipes(self, recipes: dict) -> None:
        '``analysis.json`` (small member at the document root, DEFLATED) — the named recipe set ``{name: {code, script}}``; content is opaque; written only when there …'
        self._write_small(_RECIPE_MEMBER, recipes)

    def write_sweeps(self, sweeps: dict) -> None:
        '``sweeps.json`` (small member at the document root, DEFLATED) — the named sweep definitions ``{name: {parameters, mode, n_gpu, on_failure}}``; content is …'
        self._write_small(_SWEEPS_MEMBER, sweeps)

    def write_structures(self, structures: dict) -> None:
        '``structures.json`` (small member at the document root, DEFLATED) — the named structure definitions ``{name: {script, inputs}}`` (Q12); content is opaque …'
        self._write_small(_STRUCTURES_MEMBER, structures)

    def _claim_result(self, name: str) -> None:
        if name in self._result_names:
            raise ValueError(
                f"results member {name!r} already written "
                f"(one member per job, no re-inject in one write)")

    def stream_result(self, job_id: str, chunks: Iterable[bytes]) -> None:
        '`results/<job>.h5`: STORED, streamed (written chunk by chunk, no whole-payload buffering).'
        name = _RESULT_PREFIX + job_id + _RESULT_SUFFIX
        self._claim_result(name)
        # Member compression for ZipFile.open(w) = the constructor's ZIP_STORED (the default)
        with self._zf.open(name, "w") as fh:
            for chunk in chunks:
                fh.write(chunk)
        self._result_names.add(name)

    def carry_result(self, source) -> None:
        'Carry over **all** result members + `analysis/*.h5` output members from an existing `.gensim` (regular save: the model changed, the results did not — the …'
        src = Path(source)
        if not src.exists():
            return
        with zipfile.ZipFile(src) as z:
            for name in z.namelist():
                is_result = (name.startswith(_RESULT_PREFIX)
                             and name.endswith(_RESULT_SUFFIX))
                is_analysis = (name.startswith(_ANALYSIS_PREFIX)
                               and name.endswith(_ANALYSIS_SUFFIX))
                if not (is_result or is_analysis):
                    continue
                self._claim_result(name)
                with z.open(name) as r, self._zf.open(name, "w") as w:
                    shutil.copyfileobj(r, w, _COPY_CHUNK)
                self._result_names.add(name)

def save(path, *, simconfig: dict, state: dict,
         carry_result_from=None, result=None, analysis=None,
         sweeps=None, structures=None) -> None:
    'One-step save (a composition shell over Writer; staging = this function called without result arguments).'
    if carry_result_from is not None and result is not None:
        raise ValueError("save: result and carry_result_from are mutually "
                         "exclusive (a usage-shape rule; batch N uses "
                         "repeated stream/inject)")
    with Writer(path) as w:
        w.write_config(simconfig)
        w.write_state(state)
        if analysis:
            w.write_recipes(analysis)
        if sweeps:
            w.write_sweeps(sweeps)
        if structures:
            w.write_structures(structures)
        if carry_result_from is not None:
            w.carry_result(carry_result_from)
        if result is not None:
            job_id, chunks = result
            w.stream_result(job_id, chunks)

# ── reading ───────────────────────────────────────────────────────────

def read_config(path) -> dict:
    'simconfig.json → dict (content is opaque: validation and restoration belong to the caller).'
    with zipfile.ZipFile(path) as z:
        return json.loads(z.read(_CONFIG_MEMBER).decode("utf-8"))

def read_state(path) -> dict:
    'state.json → dict; a key set other than the four keys (e.g. a v1 legacy document) → ValueError.'
    with zipfile.ZipFile(path) as z:
        state = json.loads(z.read(_STATE_MEMBER).decode("utf-8"))
    return _check_state(state)

def result_jobs(path) -> "list[str]":
    'Job ids of all results/ members (returned sorted) — **the entry name is the job binding**.'
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist()
                 if n.startswith(_RESULT_PREFIX) and n.endswith(_RESULT_SUFFIX)]
    return sorted(n[len(_RESULT_PREFIX):-len(_RESULT_SUFFIX)] for n in names)

def read_recipes(path) -> dict:
    '``analysis.json`` → ``{name: {code, script}}``; member absent → ``{}`` (content is opaque, restoration belongs to worker).'
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        if _RECIPE_MEMBER not in names:
            if _LEGACY_RECIPE_MEMBER in names:
                raise LegacyDocumentError(
                    f"document carries the retired "
                    f"{_LEGACY_RECIPE_MEMBER} member (pre-Q67) — analysis "
                    f"recipes are not migrated; their code is still in the "
                    f"file (unzip it), re-import it and save")
            return {}
        return json.loads(z.read(_RECIPE_MEMBER).decode("utf-8"))

def read_sweeps(path) -> dict:
    '``sweeps.json`` → ``{name: {parameters, mode, n_gpu, on_failure}}``; member absent → ``{}`` (content is opaque, restoration belongs to worker).'
    with zipfile.ZipFile(path) as z:
        if _SWEEPS_MEMBER not in z.namelist():
            return {}
        return json.loads(z.read(_SWEEPS_MEMBER).decode("utf-8"))

def read_structures(path) -> dict:
    '``structures.json`` → ``{name: {script, inputs}}`` (Q12); member absent → ``{}`` (content is opaque, restoration belongs to worker).'
    with zipfile.ZipFile(path) as z:
        if _STRUCTURES_MEMBER not in z.namelist():
            return {}
        return json.loads(z.read(_STRUCTURES_MEMBER).decode("utf-8"))

def analysis_names(path) -> "list[str]":
    'Recipe names of all ``analysis/`` output members (sorted) — the name is the key (one output member per name).'
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist()
                 if n.startswith(_ANALYSIS_PREFIX)
                 and n.endswith(_ANALYSIS_SUFFIX)]
    return sorted(n[len(_ANALYSIS_PREFIX):-len(_ANALYSIS_SUFFIX)]
                  for n in names)

def read_analysis(path, name: str) -> bytes:
    "``analysis/<name>.h5`` member → its raw bytes (the ``get`` read path for an analysis object's output; member absent → ValueError with the existing names; the …"
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        member = _ANALYSIS_PREFIX + name + _ANALYSIS_SUFFIX
        if member not in names:
            legacy = _LEGACY_ANALYSIS_PREFIX + name + _LEGACY_ANALYSIS_SUFFIX
            if legacy in names:
                raise LegacyDocumentError(
                    f"analysis output {name!r} is the retired "
                    f"{legacy} member (pre-Q67) — old npz outputs are not "
                    f"back-read by design; re-run the recipe to regenerate "
                    f"it in {_ANALYSIS_PREFIX}<name>.h5")
            existing = ", ".join(analysis_names(path)) or "none"
            raise ValueError(
                f"no analysis output named {name!r} in this .gensim "
                f"(existing: {existing})")
        return z.read(member)

def extract_result(path, dest_dir, job_id=None) -> Path:
    'Extract the result member to ``dest_dir/<job>.h5`` and return the path ("read cache, not external storage": the lifecycle belongs to the caller — delete after …'
    jobs = result_jobs(path)
    if job_id is None:
        if len(jobs) != 1:
            raise ValueError(
                f"expected exactly one results member, got {jobs}; "
                f"pass job_id explicitly")
        job_id = jobs[0]
    dest = Path(dest_dir) / (job_id + _RESULT_SUFFIX)
    with zipfile.ZipFile(path) as z:
        with z.open(_RESULT_PREFIX + job_id + _RESULT_SUFFIX) as r, \
                open(dest, "wb") as w:
            shutil.copyfileobj(r, w, _COPY_CHUNK)
    return dest

# ── atomic member rewrite (temp → copy member by member → rename) ──────

def _rewrite(path, drop, writes, stream) -> None:
    path = Path(path)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent),
                               prefix=path.name + ".", suffix=".tmp")
    os.close(fd)
    try:
        with zipfile.ZipFile(path) as src, \
                zipfile.ZipFile(tmp, "w", allowZip64=True) as dst:
            for info in src.infolist():
                if info.filename in drop:
                    continue
                if info.filename.startswith(stream):
                    with src.open(info) as r, dst.open(info.filename, "w") as w:
                        shutil.copyfileobj(r, w, _COPY_CHUNK)
                else:
                    dst.writestr(info, src.read(info.filename),
                                 compress_type=info.compress_type)
            if writes is not None:
                writes(dst)
        _replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise

def inject_result(path, job_id: str, chunks: Iterable[bytes],
                  state: dict) -> None:
    'Inject **one** `results/<job>.h5` member into an existing `.gensim` + update state — a single atomic step (temp + rename; semantically the model is not …'
    path = Path(path)
    _check_state(state)
    member = _RESULT_PREFIX + job_id + _RESULT_SUFFIX

    def put(dst: zipfile.ZipFile) -> None:
        dst.writestr(_STATE_MEMBER, _json_bytes(state),
                     compress_type=zipfile.ZIP_DEFLATED)
        with dst.open(member, "w") as fh:
            for chunk in chunks:
                fh.write(chunk)

    # analysis/*.h5 rides whole here (original ZipInfo kept), unlike the
    # other three rewrites
    _rewrite(path, {_STATE_MEMBER, member}, put, (_RESULT_PREFIX,))

def inject_analysis(path, name: str, data: bytes) -> None:
    'Inject / replace one ``analysis/<name>.h5`` member in an existing `.gensim` — a single atomic step (temp + rename; state untouched, simconfig and existing …'
    member = _ANALYSIS_PREFIX + name + _ANALYSIS_SUFFIX
    _rewrite(path, {member},
             lambda dst: dst.writestr(member, data,
                                      compress_type=zipfile.ZIP_STORED),
             _LARGE_PREFIXES)

def _rewrite_small(path, member: str, obj) -> None:
    def put(dst: zipfile.ZipFile) -> None:
        dst.writestr(member, _json_bytes(obj),
                     compress_type=zipfile.ZIP_DEFLATED)
    _rewrite(path, {member}, put if obj else None, _LARGE_PREFIXES)

def write_recipes(path, recipes: dict) -> None:
    'Atomically write the recipe set into an existing `.gensim` (**replaces only** the ``analysis.json`` member; the analysis verbs write into the document …'
    _rewrite_small(path, _RECIPE_MEMBER, recipes)

def write_sweeps(path, sweeps: dict) -> None:
    'Atomically write the sweep definitions into an existing `.gensim` (**replaces only** the ``sweeps.json`` member; the param_sweep verbs write into the document …'
    _rewrite_small(path, _SWEEPS_MEMBER, sweeps)

def write_structures(path, structures: dict) -> None:
    'Atomically write the structure definitions into an existing `.gensim` (**replaces only** the ``structures.json`` member; the structure verbs write into the …'
    _rewrite_small(path, _STRUCTURES_MEMBER, structures)

def remove_analysis(path, name: str) -> None:
    'Remove one ``analysis/<name>.h5`` member from an existing `.gensim` — a single atomic step (member absent = no-op).'
    member = _ANALYSIS_PREFIX + name + _ANALYSIS_SUFFIX
    if name not in analysis_names(path):
        return
    _rewrite(path, {member}, None, _LARGE_PREFIXES)
