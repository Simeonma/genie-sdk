'Safe evaluation of COMSOL-style global parameters — AST whitelist walk, zero eval/exec.'
from __future__ import annotations

from genie_protocol._paramname import (
    PARAM_NAME_RULE, param_name_error,
    valid_param_name,
)

import ast
import math
import unicodedata
from collections.abc import Mapping

__all__ = ["ExprError", "eval_expr", "resolve_parameter_table",
           "valid_param_name", "param_name_error"]

# 参数名契约（什么是一个合法参数名 = 线格式契约，两边必须同意）住在
# genie_protocol._paramname——这里只进口，不另立实现。

# Call whitelist: name → (implementation, min argument count, max argument count)
_CALLS = {
    "abs": (abs, 1, 1),
    "min": (min, 1, 2),
    "max": (max, 1, 2),
    "sqrt": (math.sqrt, 1, 1),
}

_BIN_OPS = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
    ast.Mod: lambda a, b: a % b,
    ast.Pow: lambda a, b: a ** b,
}

_UNARY_OPS = {
    ast.UAdd: lambda a: a,
    ast.USub: lambda a: -a,
}

# Unit registry: a single constant, name → SI scale.
# Semantics = pure numeric conversion ``a[unit] = a × _UNITS[unit]``, no
# dimension checking; µm/µs are Unicode micrometer/microsecond aliases
# (same values as um/us, 1e-6).
_UNITS = {
    # length
    "pm": 1e-12,
    "nm": 1e-9,
    "um": 1e-6,
    "µm": 1e-6,
    "mm": 1e-3,
    "cm": 1e-2,
    "m": 1.0,
    # time
    "fs": 1e-15,
    "ps": 1e-12,
    "ns": 1e-9,
    "us": 1e-6,
    "µs": 1e-6,
    "ms": 1e-3,
    "s": 1.0,
    # frequency
    "Hz": 1.0,
    "kHz": 1e3,
    "MHz": 1e6,
    "GHz": 1e9,
    "THz": 1e12,
    "PHz": 1e15,
}
# Python identifiers are NFKC-normalized (µ U+00B5 → μ U+03BC) — keys are
# unified into the normalized form, so `1[µm]` hits the alias whether the
# source typed MICRO SIGN or GREEK MU.
_UNITS = {unicodedata.normalize("NFKC", k): v for k, v in _UNITS.items()}

# Built-in constants (SI) — usable in every expression slot without being
# declared in the parameters section: `2*pi/a`, `c0/f`. Two rules:
#   - **a parameter of the same name wins** (a document that already defines
#     `pi` in its table keeps its own value; nothing migrates);
#   - they are values, not units: no dimension checking, so `a/c0` is seconds
#     only when `a` is metres.
# eta0 = sqrt(mu0/eps0) stays derivable — never a second copy here.
_CONSTANTS = {
    "pi": math.pi,                     # ratio
    "c0": 299792458.0,                 # speed of light in vacuum, m/s
    "eps0": 8.8541878128e-12,          # vacuum permittivity, F/m
    "mu0": 1.25663706212e-6,           # vacuum permeability, H/m
}

class ExprError(ValueError):
    'Expression / parameters-section error (curated for HTTP 422).'
    def __init__(self, kind: str, msg: str):
        super().__init__(msg)
        self.kind = kind
        self.msg = msg

def _check_finite(v: float, ctx: str) -> float:
    if not math.isfinite(v):
        raise ExprError("math", f"{ctx} produced a non-finite result ({v!r})")
    return v

def _unit_name(slice_node: ast.AST) -> str | None:
    if isinstance(slice_node, ast.Name):
        return unicodedata.normalize("NFKC", slice_node.id)
    if isinstance(slice_node, ast.Constant) and isinstance(slice_node.value, str):
        return unicodedata.normalize("NFKC", slice_node.value)
    return None

def _apply_bin(op, a: float, b: float, ctx: str) -> float:
    try:
        v = op(a, b)
    except ZeroDivisionError:
        raise ExprError(
            "math", f"{ctx} division/modulo by zero ({a!r} and {b!r})") from None
    except OverflowError:
        raise ExprError(
            "math", f"{ctx} overflow ({a!r} and {b!r})") from None
    if isinstance(v, complex):
        # Python returns complex for a negative base with a fractional
        # exponent ((-8)**(1/3)) — this evaluator produces real numbers
        # only, so a complex result is the math kind.
        raise ExprError(
            "math", f"{ctx} produced a complex result ({v!r}) — negative "
            "base with fractional exponent is not supported")
    return _check_finite(v, ctx)

def eval_expr(expr: str, env: dict[str, float] | None = None) -> float:
    'Whitelist evaluation: expr → float. env = the table of referencable parameter names (empty by default).'
    env = env or {}
    if not isinstance(expr, str) or not expr.strip():
        raise ExprError("syntax", "expression is empty or whitespace-only")
    try:
        tree = ast.parse(expr, mode="eval")
    except (SyntaxError, ValueError) as e:  # ValueError: NUL bytes and the like
        raise ExprError(
            "syntax", f"expression syntax error: {expr!r} ({e})") from e
    # Deeply nested expressions blow up with RecursionError inside the node
    # recursion — ExprError is the only error surface (callers survive via
    # `except ExprError`), so it is uniformly folded into the syntax kind.
    try:
        return _EVAL[type(tree)](tree, env)
    except RecursionError:
        raise ExprError("syntax", "expression too deeply nested") from None

def _ev_expression(node: ast.Expression, env: dict) -> float:
    return _EVAL[type(node.body)](node.body, env)

def _ev_constant(node: ast.Constant, env: dict) -> float:
    v = node.value
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ExprError(
            "nonatomic", f"constant must be numeric, got {v!r} "
            f"({type(v).__name__})")
    try:
        fv = float(v)
    except OverflowError:   # thousand-digit integer literals beyond the float domain
        raise ExprError(
            "math", f"constant {v!r} out of float range") from None
    # 1e400 is already an inf constant in the AST
    return _check_finite(fv, "constant")

def _ev_name(node: ast.Name, env: dict) -> float:
    if node.id in env:                      # a parameter wins over a built-in
        return float(env[node.id])
    if node.id in _CONSTANTS:
        return _CONSTANTS[node.id]
    raise ExprError(
        "unknown_name",
        f"unknown name {node.id!r} (available: "
        f"{sorted(set(env) | set(_CONSTANTS))})")

def _ev_binop(node: ast.BinOp, env: dict) -> float:
    op_t = type(node.op)
    if op_t not in _BIN_OPS:
        raise ExprError("illegal_node", f"unsupported operator {op_t.__name__}")
    return _apply_bin(_BIN_OPS[op_t],
                      _EVAL[type(node.left)](node.left, env),
                      _EVAL[type(node.right)](node.right, env),
                      f"{op_t.__name__} operation")

def _ev_unaryop(node: ast.UnaryOp, env: dict) -> float:
    op_t = type(node.op)
    if op_t not in _UNARY_OPS:
        raise ExprError(
            "illegal_node", f"unsupported unary operator {op_t.__name__}")
    return _check_finite(
        _UNARY_OPS[op_t](_EVAL[type(node.operand)](node.operand, env)),
        "unary operation")

def _ev_call(node: ast.Call, env: dict) -> float:
    if not isinstance(node.func, ast.Name):
        raise ExprError(
            "illegal_node",
            f"unsupported function form {type(node.func).__name__} "
            f"(only direct calls to abs/min/max/sqrt are allowed)")
    name = node.func.id
    if name not in _CALLS:
        raise ExprError(
            "illegal_node",
            f"unsupported function {name!r} (whitelist: {sorted(_CALLS)})")
    if node.keywords:
        raise ExprError(
            "nonatomic", "function calls do not accept keyword arguments")
    fn, lo, hi = _CALLS[name]
    n = len(node.args)
    if not (lo <= n <= hi):
        raise ExprError(
            "nonatomic",
            f"{name} got {n} arguments (expected {lo}"
            + (f"~{hi}" if hi > lo else "") + " numeric arguments)")
    args = [_EVAL[type(a)](a, env) for a in node.args]
    try:
        if name == "sqrt" and args[0] < 0:
            raise ExprError("math", f"sqrt of a negative number ({args[0]!r})")
        # min / max (lo != hi) take the whole argument list
        return _check_finite(fn(args) if lo != hi else fn(args[0]), name)
    except (OverflowError, ValueError) as e:
        raise ExprError("math", f"{name} numeric error: {e}") from e

def _ev_subscript(node: ast.Subscript, env: dict) -> float:
    name = _unit_name(node.slice)
    if name is None:
        raise ExprError(
            "illegal_node",
            "unsupported node Subscript (only primary[unit] unit "
            "suffixes with a registered unit identifier are "
            "allowed)")
    if name not in _UNITS:
        raise ExprError(
            "unknown_unit",
            f"unknown unit {name!r} (registered: {sorted(_UNITS)})")
    return _check_finite(_EVAL[type(node.value)](node.value, env) * _UNITS[name],
                         f"unit {name!r}")

class _EvalTable(dict):
    # ``_EVAL[type(node)](node, env)`` is the only walker: one lookup, no
    # wrapper frame, so each nesting level costs exactly one stack frame
    def __missing__(self, node_type):
        raise ExprError(
            "illegal_node",
            f"unsupported node {node_type.__name__} (whitelist: "
            "Constant/Name/BinOp(+-*/%**)/UnaryOp(+-)/"
            "Call(abs,min,max,sqrt)/primary[unit] unit suffix)")

_EVAL = _EvalTable({ast.Expression: _ev_expression,
                    ast.Constant: _ev_constant, ast.Name: _ev_name,
                    ast.BinOp: _ev_binop, ast.UnaryOp: _ev_unaryop,
                    ast.Call: _ev_call, ast.Subscript: _ev_subscript})

def resolve_parameter_table(params: dict) -> dict[str, float]:
    'Top-level topological evaluation of the parameters section: {name: number | expression string} → {name: float}.'
    for k in params:
        if not valid_param_name(k):
            raise ExprError(
                "syntax",
                f"parameter name {k!r} is invalid: {PARAM_NAME_RULE}")
    resolved: dict[str, float] = {}
    visiting: list[str] = []

    def get(name: str) -> float:
        if name in resolved:
            return resolved[name]
        if name in visiting:
            chain = visiting[visiting.index(name):] + [name]
            raise ExprError(
                "cycle", "parameter cycle: " + " -> ".join(chain))
        raw = params[name]
        if isinstance(raw, str):
            visiting.append(name)
            try:
                v = eval_expr(raw, _lazy_env)
            finally:
                visiting.pop()
        elif isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise ExprError(
                "nonatomic",
                f"parameter {name!r} value must be a number or an "
                f"expression string, got {raw!r}")
        else:
            v = float(raw)
        if not math.isfinite(v):
            raise ExprError(
                "math",
                f"parameter {name!r} resolved to a non-finite value "
                f"({v!r})")
        resolved[name] = v
        return v

    class _LazyEnv(Mapping):
        def __getitem__(self, key):
            if key in params:
                return get(key)
            raise KeyError(key)

        def __contains__(self, key):
            return key in params

        def __iter__(self):
            return iter(params)

        def __len__(self):
            return len(params)

    _lazy_env = _LazyEnv()
    try:
        for name in params:
            get(name)
    except RecursionError:   # thousand-deep parameter reference chains likewise fold into the error surface
        raise ExprError(
            "cycle", "parameter reference chain too deep (possible very "
            "long reference chain)") from None
    return resolved
