"""genie.worker.analysis — the analysis machine: the whitelist gate, the
execution core, the submit-tail auto-run, and the four verbs
(``genie.add_analysis`` / ``set('analysis.X', script=…/call=…)`` /
``genie.run_analysis`` / ``genie.remove('analysis.X')``).

One machine, three consumers: the submit-tail hook (single run), the
sweep driver (per point), and ``sw.run_analysis`` (batch re-run over a
sweep).

Output contract (Q67, 2026-12-03): a recipe returns a ``genie.dataset(...)``
or a **monitor result unchanged** — bare dicts / npz are retired. The
output is written into the document as ``analysis/<name>.h5`` in the
``genie-results-h5/3`` layout (fields + dims + coords + units — the same
container monitor results carry, so the read face and the plot face have
exactly one shape).

The recipe environment: ``ns`` = shallow copy of the session namespace with
``d`` injected (the document's results as a SimData, a **global variable**);
the document's code is the authoritative copy and overrides same-named
in-session functions.
"""
from __future__ import annotations

import ast
import os
from pathlib import Path

from genie import ipc
from genie.core import archive
from genie.core import results as core_results

from .chain import ROW_ANALYSIS_FAILED

__all__ = ["add_verb", "update_verb", "run_verb", "delete_verb",
           "auto_run", "run_one", "exec_recipe", "resolve_result",
           "sync_analysis", "gate_recipe", "UNSET"]

#: Sentinel for ``genie.run_analysis`` (distinguishes "no argument" from an
#: explicit ``call=None`` — an unset slot, not a value).
UNSET = object()

#: Recipe contract whitelist: inside recipe code ``genie`` may only read
#: results via ``genie.get`` (the one read verb — config fields and result
#: members alike, Q54) and build its output via ``genie.dataset`` (a pure,
#: model-free constructor — Q67); everything else (run / solvers / the model
#: collections / document commands) is refused outright.
#: ``f`` is refused entirely — the handle was renamed (Q15) and any
#: surviving ``f`` reference is a stale pre-rename recipe.
_RECIPE_GENIE_OK = ("get", "dataset")


def resolve_result(env) -> str:
    """The current results = the document's sole results member (always a
    single copy, no job_id — multiple members = document anomaly with a
    one-line error). A missing results member is stated in one clear line
    (zero-state guard: no talk of state, no terminal-state words)."""
    doc = env.doc_path
    jobs = archive.result_jobs(doc) if doc and os.path.isfile(doc) else []
    if not jobs:
        raise RuntimeError(
            "no results in this .gensim — never succeeded or "
            "invalidated by a newer batch")
    if len(jobs) > 1:
        raise RuntimeError(
            f"multiple results members ({', '.join(jobs)}) in this "
            f".gensim — v2 holds exactly one (the current run)")
    return jobs[0]


def gate_recipe(code: str, where: str) -> None:
    """Whitelist gate: attribute references on ``genie`` allow only the
    read verb ``get`` and the output constructor ``dataset``; any other
    attribute (including solver handles like ``genie.fdtd``) / bare
    ``genie`` / **the retired ``f`` handle** → RuntimeError with a
    one-line message (update refuses to install it, run refuses to execute
    it). ``f`` is judged only as an **attribute base** (the retired handle
    ``f.get_result(…)``); a local variable named ``f`` is a normal value —
    the old blanket identifier ban produced false positives on
    ``f = np.array(…)``.
    """
    allowed = ", ".join("genie." + a for a in _RECIPE_GENIE_OK)
    tree = ast.parse(code)
    ok_ids = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) \
                and node.value.id == "f":
            raise RuntimeError(
                f"{where}: 'f.get…' is not allowed in an analysis recipe — "
                f"the handle is called 'genie' (Q15); a stale stored recipe "
                f"must be re-imported (and a local variable named 'f' is "
                f"fine as a value, just not as an object)")
        if isinstance(node, ast.Attribute):
            base = node.value
            if isinstance(base, ast.Name) and base.id == "genie":
                if node.attr not in _RECIPE_GENIE_OK:
                    raise RuntimeError(
                        f"{where}: genie.{node.attr} is not allowed in an "
                        f"analysis recipe — recipes may only read results / "
                        f"build output ({allowed}); keep recipe files pure "
                        f"(read results + post-process)")
                ok_ids.add(id(base))
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == "genie" \
                and isinstance(node.ctx, ast.Load) and id(node) not in ok_ids:
            raise RuntimeError(
                f"{where}: bare 'genie' is not allowed in an analysis "
                f"recipe — recipes may only read results / build output "
                f"({allowed})")


def _require_recipe(env, name) -> None:
    if name not in env.analysis:
        raise RuntimeError(
            f"no analysis named {name!r} — add_analysis(name) first")


def sync_analysis(env) -> None:
    """Registry → document (immediate atomic write when the document
    exists; no document = deferred to staging / `_save`)."""
    doc = env.doc_path
    if doc and os.path.isfile(doc):
        archive.write_recipes(doc, env.analysis)


def add_verb(env, name):
    """**Create an empty recipe**: adds a new **empty** analysis entry
    to the document (no code, no call line — a placeholder; code comes in
    via ``update``, the call line is recorded by ``run``). Same name
    already exists → one-line error."""
    if not name:
        raise TypeError("add_analysis(name): name is required")
    if name in env.analysis:
        raise RuntimeError(
            f"analysis {name!r} already exists — "
            f"update its code to change it")
    env.analysis[name] = {"code": "", "script": ""}
    sync_analysis(env)


def set_call(env, name, call):
    """Store the call expression of an analysis recipe (gated)."""
    if name not in env.analysis:
        raise RuntimeError(f"analysis {name!r} does not exist — add it first")
    gate_recipe(call, f"analysis {name!r} call")
    env.analysis[name]["script"] = call
    sync_analysis(env)


def set_code(env, name, code, source=None):
    """The ``set`` surface: write an analysis recipe's code **with the same
    whitelist gate** as ``update_verb`` (inline source text or an imported
    file's text)."""
    if name not in env.analysis:
        raise RuntimeError(
            f"analysis {name!r} does not exist — add it first")
    gate_recipe(code, f"analysis {name!r}")
    env.analysis[name]["code"] = code      # "script" is the CALL line
    sync_analysis(env)
    return None


def update_verb(env, name, script_location):
    """**Import code**: writes the **entire content** of the py file at
    ``script_location`` into that recipe's code slot in the document (the
    authoritative copy — later local edits do nothing without update).
    **The whitelist gate runs here** (``genie`` may only read results via
    ``genie.get`` / build output via ``genie.dataset``, everything else
    refused). Requires the recipe to already exist (add first); persists to
    the document immediately; does not run."""
    _require_recipe(env, name)
    try:
        code = Path(script_location).read_text(encoding="utf-8")
    except OSError as e:
        raise RuntimeError(
            f"cannot read recipe file {str(script_location)!r}: "
            f"{e}") from e
    gate_recipe(code, f"recipe file {str(script_location)!r}")
    env.analysis[name]["code"] = code
    sync_analysis(env)
    return None


def run_verb(env, name=None, script=UNSET):
    """**Call and compute**: ``run_analysis(name, script)`` — script = **a
    direct call to the function** (e.g. ``calc_q(a=1e-6)``, an expression;
    the return value becomes the recipe's output: a ``genie.dataset(...)``
    or a monitor result → ``analysis/<name>.h5``) and it is **recorded into
    the document** (reused by the next ``run(name)`` and by the submit-tail
    auto-run); ``run(name)`` = re-run with the stored call line; ``run()`` =
    run all **complete** recipes → ``{name: output}`` (incomplete ones
    silently skipped — placeholder semantics). Environment: ``d`` = the
    current results (an SDK-injected global, usable directly inside the
    function body) + **the document's code is the authoritative copy**
    (exec overrides same-named in-session (live) functions). Exceptions
    propagate (the exec error line)."""
    if name is None:
        if script is not UNSET:
            raise TypeError("run_analysis: script requires a name")
        complete = {k: v for k, v in env.analysis.items()
                    if v["code"] and v["script"]}
        if not complete:
            raise RuntimeError(
                "no complete analysis recipes — add_analysis, import the "
                "code, then run_analysis(name, call)")
        jid = resolve_result(env)
        out = {each: run_one(env, env.doc_path, each, entry, jid)
               for each, entry in complete.items()}
        sync_analysis(env)
        return out
    _require_recipe(env, name)
    entry = env.analysis[name]
    if script is not UNSET:
        if not isinstance(script, str):
            raise TypeError("run_analysis: script must be str")
        gate_recipe(script, f"analysis script {name!r}")
        entry["script"] = script          # record the call line (recorded
        sync_analysis(env)                # before running — kept even on failure, for the auto-run / re-runs)
    if not entry["code"]:
        raise RuntimeError(
            f"analysis {name!r} has no code — import its code first")
    if not entry["script"]:
        raise RuntimeError(
            f"analysis {name!r} has no call script — "
            f"run_analysis(name, script) first")
    jid = resolve_result(env)
    out = run_one(env, env.doc_path, name, entry, jid)
    sync_analysis(env)
    return out


def delete_verb(env, name):
    """**Delete one**: removed from the in-memory registry; synced when
    the document exists — the recipes member rewritten + the
    ``analysis/<name>.h5`` output removed (otherwise the `_save` carry-over
    would drag the orphan output along again). Idempotent: unknown names are
    silent."""
    env.analysis.pop(name, None)
    doc = env.doc_path
    if doc and os.path.isfile(doc):
        archive.write_recipes(doc, env.analysis)
        archive.remove_analysis(doc, name)
    return None


def run_one(env, doc_path, name, entry, jid):
    """Run one recipe against one document and persist the output; returns
    the output (Dataset)."""
    out, blob = exec_recipe(env, doc_path, name, entry, jid)
    archive.inject_analysis(doc_path, name, blob)
    return out


def auto_run(env, jid, doc_path=None) -> None:
    """Submit-tail auto-run (the single-run hook point): runs each
    **complete** recipe in turn (code + script both present — empty
    placeholders from add are silently skipped); a single failure emits one
    line ``analysis failed {name} job {id}: …``, the rest still run, and
    submit still returns normally (kernel success is success — the strong
    form of no collective failure); success emits zero lines.
    ``doc_path=None`` = the main document."""
    doc = env.doc_path if doc_path is None else doc_path
    for name, entry in env.analysis.items():
        if not (entry["code"] and entry["script"]):
            continue                      # placeholder / incomplete: skip
        try:
            run_one(env, doc, name, entry, jid)
        except Exception as e:            # noqa: BLE001 — one line, no collective failure
            env.emit(ipc.out(ROW_ANALYSIS_FAILED.format(
                name=name, id=jid,
                detail=f"{type(e).__name__}: {e}")))


def exec_recipe(env, doc_path, name, entry, jid) -> "tuple[object, bytes]":
    """Recipe execution core: ns = shallow copy of the session namespace +
    ``d`` injected (the document's results as a SimData, a **global
    variable** — usable directly inside the function body) → **exec the
    document's code** (the authoritative copy, overriding same-named
    in-session (live) functions) → **eval the call line** (a direct call
    expression whose return value is the output) → coerce to the one
    container (``Dataset``; bare dicts / npz are retired, Q67) → /3 bytes.
    Exceptions propagate as-is; the ns is discarded after use (copied yes,
    merged back no)."""
    def run(data):
        ns = dict(env.current_ns())   # shallow copy: seeded with live session constants
        ns["d"] = data                # d = this document's results (injected as a global)
        exec(compile(entry["code"],
                     f"<genie-analysis-code:{name}>", "exec"), ns)
        out = eval(compile(entry["script"],
                           f"<genie-analysis-run:{name}>", "eval"), ns)
        try:
            ds = core_results.to_dataset(out, name=name)
        except (TypeError, ValueError) as e:
            raise RuntimeError(str(e)) from None
        return ds, core_results.dataset_h5_bytes(name, ds)

    data = core_results.open_member(doc_path, jid)
    try:
        return run(data)
    finally:
        data.close()                  # the owned scratch clears with it
