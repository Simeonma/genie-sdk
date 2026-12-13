'genie.worker.analysis — the analysis machine: the whitelist gate, the execution core, the submit-tail auto-run, and the four verbs (``genie.add_analysis`` / …'
from __future__ import annotations

import ast
import copy
import os

from genie.core import archive
from genie.core import results as core_results

from . import chain
from .recipe import exec_entry, parse_entry, resolve_inputs

__all__ = ["add_verb", "run_verb", "delete_verb",
           "run_all", "run_one", "exec_recipe", "resolve_result",
           "set_code", "set_inputs", "gate_recipe",
           "complete"]

_RECIPE_GENIE_OK = ("get", "dataset")

def resolve_result(env) -> str:
    "The current results = the document's sole results member (always a single copy, no job_id — multiple members = document anomaly with a one-line error)."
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
    'Whitelist gate: attribute references on ``genie`` allow only the read verb ``get`` and the output constructor ``dataset``; any other attribute (including …'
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

def _require_recipe(env, name) -> dict:
    entry = env.analysis.get(name)
    if entry is None:
        raise RuntimeError(
            f"no analysis named {name!r} — add_analysis(name) first")
    return entry

def add_verb(env, name):
    '**Create an empty recipe**: adds a new **empty** analysis entry to the document (no code, no input values — a placeholder; code arrives via ``set(script=…)`` …'
    if not name:
        raise TypeError("add_analysis(name): name is required")
    if name in env.analysis:
        raise RuntimeError(
            f"analysis {name!r} already exists — "
            f"set its code to change it")
    env.analysis[name] = {"script": "", "inputs": {}}
    chain.sync_member(env, archive.write_recipes, env.analysis)

def set_code(env, name, code, source=None):
    "Install the recipe's code (the **whole function text** or an imported file's text), gated."
    entry = _require_recipe(env, name)
    gate_recipe(code, f"analysis {name!r}")
    parsed = parse_entry(code, name, kind="analysis")   # entry contract
    entry["script"] = code
    old = entry.get("inputs") or {}
    entry["inputs"] = {p: old[p] for p in parsed["params"] if p in old}
    chain.sync_member(env, archive.write_recipes, env.analysis)
    return None

def set_inputs(env, name, values: dict):
    "Write input values (the header's parameters)."
    entry = _require_recipe(env, name)
    code = entry.get("script") or ""
    if not code:
        raise RuntimeError(
            f"analysis {name!r} has no code — set its script ("
            f"def {name}(genie, ...)) first")
    params = parse_entry(code, name, kind="analysis")["params"]
    unknown = [k for k in values if k not in params]
    if unknown:
        raise ValueError(
            f"analysis {name!r}: no such input(s) {unknown} — the "
            f"signature declares {params}")
    entry.setdefault("inputs", {}).update(values)
    chain.sync_member(env, archive.write_recipes, env.analysis)
    return None

def run_verb(env, name=None):
    '**Run**: ``run_analysis(name)`` = run one recipe with its stored input values;'
    if name is None:
        ready = [n for n, e in env.analysis.items() if complete(env, n, e)]
        if not ready:
            raise RuntimeError(
                "no complete analysis recipes — add_analysis, set the "
                "code, fill the inputs, then run_analysis(name)")
        jid = resolve_result(env)
        out = {each: run_one(env, env.doc_path, each, env.analysis[each], jid)
               for each in ready}
        chain.sync_member(env, archive.write_recipes, env.analysis)
        return out
    entry = _require_recipe(env, name)
    jid = resolve_result(env)
    out = run_one(env, env.doc_path, name, entry, jid)
    chain.sync_member(env, archive.write_recipes, env.analysis)
    return out

def delete_verb(env, name):
    '**Delete one**: removed from the in-memory registry; synced when the document exists — the recipes member rewritten + the ``analysis/<name>.h5`` output removed …'
    env.analysis.pop(name, None)
    doc = env.doc_path
    if doc and os.path.isfile(doc):
        archive.write_recipes(doc, env.analysis)
        archive.remove_analysis(doc, name)
    return None

def complete(env, name, entry) -> bool:
    'Code present and every declared parameter filled.'
    code = entry.get("script") or ""
    if not code:
        return False
    try:
        params = parse_entry(code, name, kind="analysis")["params"]
    except RuntimeError:
        return False
    inputs = entry.get("inputs") or {}
    return all(inputs.get(p) is not None for p in params)

def run_one(env, doc_path, name, entry, jid):
    'Run one recipe against one document and persist the output; returns the output (Dataset).'
    out, blob = exec_recipe(env, doc_path, name, entry, jid)
    archive.inject_analysis(doc_path, name, blob)
    return out

def run_all(env, doc_path, jid) -> dict:
    'The analysis tail machine (**chain.store_result** calls this the moment a document\'s results are stored — the one place where "results stored ⇒ analyses run" …'
    errors: dict = {}
    for name, entry in env.analysis.items():
        if not complete(env, name, entry):
            continue                      # placeholder / incomplete: skip
        try:
            run_one(env, doc_path, name, entry, jid)
        except Exception as e:            # noqa: BLE001 — recorded, no collective failure
            errors[name] = f"{type(e).__name__}: {e}"
    return errors

def world(env, doc_path):
    "The recipe's world = **the document whose results it reads**."
    live = env.current_ns().get("genie")
    if live is not None and env.doc_path \
            and os.path.normcase(os.path.abspath(str(doc_path))) \
            == os.path.normcase(os.path.abspath(str(env.doc_path))):
        return live
    from .run import bind                 # lazy: run → sweep → this module
    from genie.core.model import Model
    cfg = archive.read_config(doc_path)
    model = Model.from_config(cfg)
    env2 = copy.copy(env)
    env2.model = model
    env2.doc_path = str(doc_path)
    return bind(model, env2)

def exec_recipe(env, doc_path, name, entry, jid) -> "tuple[object, bytes]":
    "Recipe execution core: parse the stored function (input table) → refuse when a parameter is unfilled → build the point's world (its own config + results) → …"
    code = entry.get("script") or ""
    if not code:
        raise RuntimeError(
            f"analysis {name!r} has no code — set its script "
            f"(def {name}(genie, ...)) first")
    parsed = parse_entry(code, name, kind="analysis")
    inputs = entry.get("inputs") or {}
    missing = [p for p in parsed["params"] if inputs.get(p) is None]
    if missing:
        raise RuntimeError(
            f"analysis {name!r} needs input(s) {', '.join(missing)} — "
            f"set('analysis.{name}', {missing[0]}=<value>) first")
    g = world(env, doc_path)
    values = resolve_inputs(g._model,
                            {p: inputs[p] for p in parsed["params"]})
    data = core_results.open_member(doc_path, jid)
    try:
        fn = exec_entry(env, code, name, "analysis",
                        {"genie": g, "d": data})   # d = this document's results
        out = fn(g, **values)
        try:
            ds = core_results.to_dataset(out, name=name)
        except (TypeError, ValueError) as e:
            raise RuntimeError(str(e)) from None
        return ds, core_results.dataset_h5_bytes(name, ds)
    finally:
        data.close()                   # the owned scratch clears with it
