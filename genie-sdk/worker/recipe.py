'genie.worker.recipe — the recipe-code contract shared by two families.'
from __future__ import annotations

import ast
import textwrap

__all__ = ["live_model", "parse_entry", "compose_script", "resolve_inputs",
           "exec_entry"]

def live_model(env):
    'The model the **running exec** is building into.'
    return env.current_ns()["genie"]._model

def exec_entry(env, code: str, name: str, kind: str, extra=None):
    "Run a stored ``def <name>(genie, …)`` in a shallow copy of the running namespace (plus the ``extra`` bindings) and return the function."
    ns = dict(env.current_ns())
    ns.update(extra or {})
    exec(compile(code, f"<genie-{kind}:{name}>", "exec"), ns)
    fn = ns.get(name)
    if not callable(fn):
        raise RuntimeError(
            f"{kind} {name!r}: exec did not yield a callable {name!r}")
    return fn

def parse_entry(code: str, name: str, *, kind: str = "structure") -> dict:
    'The stored function → ``{params, body}``: parameter names after ``genie`` (positional + keyword-only) and the **body text** (source span of the function body …'
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        raise RuntimeError(
            f"{kind} {name!r}: script does not parse ({e})") from e
    fn = next((n for n in tree.body
               if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
               and n.name == name), None)
    if fn is None:
        raise RuntimeError(
            f"{kind} {name!r}: the script defines no function "
            f"def {name}(genie, ...) — the entry point name must equal "
            f"the {kind} name")
    pos = [a.arg for a in fn.args.args]
    if not pos or pos[0] != "genie":
        got = pos[0] if pos else "(none)"
        raise RuntimeError(
            f"{kind} {name!r}: the entry function's first parameter "
            f"must be named 'genie' — got {got!r}")
    params = [p for p in pos if p != "genie"] \
        + [a.arg for a in fn.args.kwonlyargs]
    lines = code.splitlines()
    first, last = fn.body[0].lineno, fn.body[-1].end_lineno
    seg = lines[first - 1:last]
    indents = [len(l) - len(l.lstrip()) for l in seg if l.strip()]
    cut = min(indents) if indents else 0
    body = "\n".join(l[cut:] if l.strip() else "" for l in seg).rstrip()
    if body.strip() == "pass":
        body = ""
    return {"params": params, "body": body}

def compose_script(name: str, params: "list[str]", body: str) -> str:
    '``def <name>(genie, params…):`` + indented body (the one composition implementation — header follows the parameter list).'
    sig = ", ".join(["genie"] + list(params))
    text = (body or "").rstrip()
    if not text.strip():
        text = "pass"
    return f"def {name}({sig}):\n" + textwrap.indent(text, "    ") + "\n"

def resolve_inputs(model, values: dict) -> dict:
    "String inputs are **expressions**: evaluated against the model's parameter table before the call (numbers / bool / list / dict pass through)."
    from genie.core.param.expr import (ExprError, eval_expr,
                                       resolve_parameter_table)
    raw = dict(getattr(model, "parameters", None) or {})
    try:
        table = resolve_parameter_table(raw)
    except ExprError:                   # broken parameter table: numbers still work
        table = {k: v for k, v in raw.items()
                 if isinstance(v, (int, float)) and not isinstance(v, bool)}
    out = {}
    for k, v in values.items():
        if isinstance(v, str) and v.strip():
            try:
                out[k] = eval_expr(v, table)
            except ExprError:
                out[k] = v
        else:
            out[k] = v
    return out
