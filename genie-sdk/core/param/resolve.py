'genie.core.param.resolve — parameter resolution (COMSOL-style parameter substitution + evaluation-result validation).'
from __future__ import annotations

import copy
from typing import Union, get_args, get_origin

from pydantic import BaseModel, ValidationError

from .expr import (ExprError, eval_expr,
                   param_name_error, resolve_parameter_table,
                   valid_param_name)
from genie_protocol import SimConfig  # 公开名（__all__ 在册）

__all__ = ["unwrap_annotation", "discriminator_name", "select_union_member",
           "resolve_parameters", "resolve_parameters_detailed",
           "check_raw_param_keys", "validate_resolved", "validate_for_ui"]

def unwrap_annotation(ann) -> tuple[object, tuple | None]:
    'Strip Annotated: return (bare annotation, metadata tuple).'
    meta = getattr(ann, "__metadata__", None)
    if meta is not None:
        ann = ann.__origin__
    return ann, meta

def discriminator_name(meta) -> str | None:
    'The discriminator name of Annotated[Union[...], Field(discriminator=...)].'
    for m in meta or ():
        d = getattr(m, "discriminator", None)
        if isinstance(d, str):
            return d
        d = getattr(d, "discriminator", None)   # Discriminator object form
        if isinstance(d, str):
            return d
    return None

def select_union_member(members, disc_value):
    'Select the Union member by discriminator literal value (each member has type=Literal[...]).'
    for m in members:
        if m in (float, int, str, bool, type(None)):
            continue
        lit = m.model_fields.get("type")
        if lit is None:
            continue
        for a in get_args(unwrap_annotation(lit.annotation)[0]) or ():
            if a == disc_value:
                return m
    return None

def _path_str(path) -> str:
    out = ""
    for seg in path:
        out += f"[{seg}]" if isinstance(seg, int) else (("." + seg) if out else seg)
    return out

def _member_for(nonnone, value):
    if isinstance(value, str):
        if str in nonnone:
            return str
        return next((m for m in nonnone if m in (float, int)), None)
    if isinstance(value, (list, tuple)):
        nested = bool(value) and isinstance(value[0], (list, tuple))
        for m in nonnone:
            args = get_args(m)
            if get_origin(m) in (list, tuple) and args and \
                    (get_origin(args[0]) in (list, tuple)) == nested:
                return m
        return None
    return None

def _resolve_value(ann, value, path, env, expr_at):
    ann, meta = unwrap_annotation(ann)
    origin = get_origin(ann)
    if origin is Union:
        members = get_args(ann)
        disc = discriminator_name(meta)
        if disc is not None and isinstance(value, dict):
            sub = select_union_member(members, value.get(disc))
        else:
            nonnone = [m for m in members if m is not type(None)]
            sub = (nonnone[0] if len(nonnone) == 1
                   else _member_for(nonnone, value))
        return value if sub is None else _resolve_value(
            sub, value, path, env, expr_at)
    if ann in (float, int):
        if not isinstance(value, str):
            return value
        result = _eval_slot(value, path, env, expr_at)
        # Expression arithmetic returns floats. Exact integer counts may enter
        # strict integer slots without rounding fractional or literal inputs.
        return int(result) if ann is int and float(result).is_integer() else result
    if isinstance(ann, type) and issubclass(ann, BaseModel) \
            and isinstance(value, dict):
        for fname, finfo in ann.model_fields.items():
            # ``parameters`` is evaluated wholesale by the topological pass
            if fname != "parameters" and fname in value:
                value[fname] = _resolve_value(
                    finfo.annotation, value[fname], path + [fname],
                    env, expr_at)
        return value
    if origin is tuple and isinstance(value, (list, tuple)):
        # built anew, never rewritten in place: a Python tuple rejects
        # item assignment (list in, list out; tuple in, tuple out)
        args = get_args(ann)
        out = [_resolve_value(args[i] if i < len(args) else float, v,
                              path + [i], env, expr_at)
               for i, v in enumerate(value)]
        return tuple(out) if isinstance(value, tuple) else out
    if origin is list and isinstance(value, list):
        args = get_args(ann)
        return [_resolve_value(args[0] if args else float, v, path + [i],
                               env, expr_at)
                for i, v in enumerate(value)]
    if origin is dict and isinstance(value, dict):
        args = get_args(ann)
        return {k: _resolve_value(args[1] if len(args) == 2 else float, v,
                                  path + [k], env, expr_at)
                for k, v in value.items()}
    return value                      # str/bool/Literal/unknown shapes: untouched

def _eval_slot(expr: str, path, env, expr_at) -> float:
    try:
        v = eval_expr(expr, env)
    except ExprError as e:
        raise ExprError(
            e.kind,
            f"{_path_str(path)}: failed to evaluate expression {expr!r}: "
            f"{e.msg}") from e
    expr_at[tuple(path)] = expr
    return v

def resolve_parameters_detailed(raw: dict, *, for_view=False) -> tuple[dict, dict]:
    'The internal form of resolve_parameters: additionally returns {path-segment tuple: original expression text} (used by the second stage of the two-stage …'
    from genie_protocol._wire import Range2, _CONFIG_OF
    from ..model.draft import PERIODIC_DRAFTS, TIME_DOMAIN_DRAFTS

    out = copy.deepcopy(raw)
    expr_at: dict = {}
    model = out.get("model")
    model = model if isinstance(model, dict) else {}
    raw_params = model.get("parameters")
    if raw_params:
        try:
            table = resolve_parameter_table(raw_params)
        except ExprError as e:
            raise ExprError(
                e.kind, f"parameters table evaluation failed: {e.msg}") from e
        model["parameters"] = dict(table)
        out["model"] = model
    else:
        table = {}
    # solver config: explicit dispatch (no discriminator on the wire
    # union), expressions resolved in place.
    solver = out.get("solver")
    spec = _CONFIG_OF.get(solver)
    if spec is not None and isinstance(out.get("config"), dict):
        out["config"] = _resolve_value(spec, out["config"],
                                       ["config"], table, expr_at)
    _resolve_value(SimConfig, out, [], table, expr_at)
    conf = out.get("config")
    if solver in PERIODIC_DRAFTS and isinstance(conf, dict) and "truncation" in conf:
        # Sweep substitutions can change both the body and the partition.
        # Resolve the authoring fields here, before discarding them on submission.
        orders = _resolve_value(dict[str, int], conf["truncation"],
                                ["config", "truncation"], table, expr_at)
        tol = _resolve_value(float, conf["z_slice_tolerance"],
                             ["config", "z_slice_tolerance"], table, expr_at)
        if "z_range" in conf:
            conf["z_range"] = _resolve_value(Range2, conf["z_range"],
                                             ["config", "z_range"], table, expr_at)
        if for_view:
            conf.update(truncation=orders, z_slice_tolerance=tol)
        else:
            from ..model.periodic import z_cuts
            del conf["truncation"], conf["z_slice_tolerance"]
            conf.update(orders)
            conf["z_cuts"] = z_cuts(model.get("geometry"), tol, conf.pop("z_range", None))
    if solver in TIME_DOMAIN_DRAFTS and expr_at and isinstance(out.get("config"), dict):
        from ..model.defaults import resolve_bands
        resolve_bands(out["config"], expr_at)
    return out, expr_at

def resolve_parameters(raw: dict, *, for_view=False) -> dict:
    'COMSOL-style parameter substitution: topological evaluation of the parameters section → expression-slot evaluation over all numeric fields.'
    return resolve_parameters_detailed(raw, for_view=for_view)[0]

def check_raw_param_keys(data: dict) -> None:
    'Upfront check of parameter key names (intercept before evaluation — an expression with a bad name is not worth evaluating).'
    model = data.get("model")
    params = model.get("parameters") if isinstance(model, dict) else None
    if not params:
        return
    for k in params:
        if not valid_param_name(k):
            # reuse the full wording from expr.param_name_error (single source)
            raise ExprError("syntax", param_name_error(k))

def validate_resolved(resolved: dict, expr_at: dict) -> SimConfig:
    'Model validation of the evaluation result.'
    try:
        return SimConfig.model_validate(resolved)
    except ValidationError as e:
        first = e.errors()[0]
        loc = tuple(first["loc"])
        if loc in expr_at:
            raise ExprError(
                "guard",
                f"{_path_str(loc)}: {first['msg']} "
                f"(result of evaluating expression {expr_at[loc]!r})") from e
        raise

def validate_for_ui(cfg: dict) -> list[dict]:
    'Design-time preflight: returns the error list (empty = passed).'
    if not isinstance(cfg, dict):
        return [{"loc": "", "msg": "cfg must be an object (SimConfig JSON)"}]
    try:
        check_raw_param_keys(cfg)                     # intercept bad names before evaluation
        resolved, expr_at = resolve_parameters_detailed(cfg)
        validate_resolved(resolved, expr_at)
    except ValidationError as e:
        return [{"loc": ".".join(str(x) for x in er["loc"]), "msg": er["msg"]}
                for er in e.errors()]
    except ExprError as e:
        return [{"loc": "", "msg": f"{e.kind}: {e.msg}"}]
    except Exception as e:  # noqa: BLE001 — other resolution failures also come back as red-box semantics
        return [{"loc": "", "msg": f"{getattr(e, 'kind', 'error')}: {e}"}]
    return []
