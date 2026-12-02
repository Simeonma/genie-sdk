"""genie.worker.recipe — the recipe-code contract shared by two families.

Both structures (Q12) and analyses (Q67) are stored in the document as
**real functions**: ``def <name>(genie, p1, …):`` + a body. The header is
the input table (one row per parameter, values keyed by parameter name);
the GUI shows the rows and edits the body / whole text. One parse /
compose / input-resolution implementation lives here — no second parser.

Inputs are values; a string input is an **expression** resolved against
the model's parameter table right before the call (the same resolver the
model slots use). A string that does not evaluate is kept as a literal
(material names, labels); downstream arithmetic surfaces it.
"""
from __future__ import annotations

import ast
import textwrap

__all__ = ["live_model", "parse_entry", "compose_script", "resolve_inputs"]


def live_model(env):
    """The model the **running exec** is building into.

    exec.py injects ``genie`` into the ns on every exec: mid-``fresh`` it
    points at the new model the script is still building (env.model is the
    old one until the swap); when idle it is bound to env.model. Every
    structure/analysis step against "the model" must go through it.
    """
    return env.current_ns()["genie"]._model


def parse_entry(code: str, name: str, *, kind: str = "structure") -> dict:
    """The stored function → ``{params, body}``: parameter names after
    ``genie`` (positional + keyword-only) and the **body text** (source
    span of the function body, common indent stripped; ``pass`` ⇒ empty).
    ``def <name>(genie, …)`` is the entry contract — a script without it is
    a one-line error (no silent guessing)."""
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
    """``def <name>(genie, params…):`` + indented body (the one
    composition implementation — header follows the parameter list)."""
    sig = ", ".join(["genie"] + list(params))
    text = (body or "").rstrip()
    if not text.strip():
        text = "pass"
    return f"def {name}({sig}):\n" + textwrap.indent(text, "    ") + "\n"


def resolve_inputs(model, values: dict) -> dict:
    """String inputs are **expressions**: evaluated against the model's
    parameter table before the call (numbers / bool / list / dict pass
    through). A string that fails to evaluate stays a literal (material
    names, labels); a mistyped expression surfaces through downstream
    arithmetic. The evaluator is the model slots' one
    (``core.param.expr``) — no second evaluator here. ``model`` is the
    world the recipe runs in (live model for a fresh run, the point
    document's own model during a sweep)."""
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
