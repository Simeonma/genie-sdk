"genie.core.orchestration.expand — the SweepSpec expander (the sweep driver's pure piece; never sent over the wire)."
from __future__ import annotations

import copy
import itertools
import math
from typing import Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from ..param import ExprError, valid_param_name
from ..param import resolve_parameters_detailed, validate_resolved

__all__ = ["SweepSpec", "SweepAxisSpec", "SweepExpandError",
           "expand_sweep", "validate_sweep_config"]

MAX_SWEEP_POINTS = 512           # cap on expanded sweep points (SDK-local constant)
MAX_SWEEP_AXES = 32              # cap on sweep parameter axes

class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

class SweepAxisSpec(_StrictModel):
    'A single-parameter sweep axis (**addressed by parameter name**).'
    name: str = Field(min_length=1, max_length=64)
    values: Optional[list[Union[float, int, str, list[float]]]] = None
    linspace: Optional[tuple[float, float, int]] = None
    logspace: Optional[tuple[float, float, int]] = None

    @field_validator("name", mode="after")
    @classmethod
    def _check_name(cls, v):
        if not valid_param_name(v):
            raise ValueError(
                f"axis name {v!r} is invalid: must be a parameter name "
                f"(identifier, <= 64 chars) that exists in the base "
                f"config's parameters keys")
        return v

    @model_validator(mode="after")
    def _check(self):
        given = [x for x in (self.values, self.linspace, self.logspace)
                 if x is not None]
        if len(given) != 1:
            raise ValueError(
                "exactly one of values / linspace / logspace must be "
                f"given (got {len(given)})")
        for name in ("linspace", "logspace"):
            sp = getattr(self, name)
            if sp is None:
                continue
            start, stop, n = sp
            if not (math.isfinite(start) and math.isfinite(stop)):
                raise ValueError(
                    f"{name} start/stop must be finite, got {sp[:2]!r}")
            if n < 2:
                raise ValueError(f"{name}.n must be an integer >= 2, got {n}")
            if start == stop:
                raise ValueError(
                    f"{name} start==stop=={start} is rejected "
                    f"(use values=[x] for a single-value axis)")
        if self.values is not None and len(self.values) == 0:
            raise ValueError(
                "values must be non-empty (a single-element list [x] is "
                "valid)")
        return self

    def value_list(self) -> list:
        "This axis's sequence of values (values as-is; linspace/logspace expanded by formula)."
        if self.values is not None:
            return list(self.values)
        start, stop, n = self.linspace if self.linspace else self.logspace
        if self.linspace is not None:
            return [start + i * (stop - start) / (n - 1)
                    for i in range(n)]
        vals = []
        for i in range(n):
            try:
                vals.append(10 ** (start + i * (stop - start) / (n - 1)))
            except OverflowError:   # 10**400 raises OverflowError directly
                raise ValueError(
                    f"logspace [{start}, {stop}] produces values out of "
                    f"float range (10^x overflow) — narrow the range"
                ) from None
        if not all(math.isfinite(x) for x in vals):
            raise ValueError(
                f"logspace [{start}, {stop}] produces non-finite values "
                f"(10^x overflow) — narrow the range")
        return vals

class SweepSpec(_StrictModel):
    'The top-level parameter sweep **definition** (purely local values).'
    parameters: list[SweepAxisSpec] = Field(min_length=1,
                                            max_length=MAX_SWEEP_AXES)
    mode: Literal["product", "zip"] = "product"

    @model_validator(mode="after")
    def _check(self):
        lens = [len(a.value_list()) for a in self.parameters]
        if self.mode == "zip":
            if len(set(lens)) != 1:
                raise ValueError(
                    f"zip mode requires all axes to have equal lengths, "
                    f"got {lens}")
            n_points = lens[0] if lens else 0
        else:
            n_points = 1
            for L in lens:
                n_points *= L
        if n_points > MAX_SWEEP_POINTS:
            raise ValueError(
                f"expanded point count {n_points} exceeds the limit "
                f"{MAX_SWEEP_POINTS} (axis lengths {lens}; reduce the "
                f"number of points)")
        return self

class SweepExpandError(ValueError):
    'Expansion-time error (axis name not in the parameter table / per-point resolution validation failed).'
def expand_sweep(base: dict, sweep: SweepSpec) -> list[dict]:
    "Expand: each point = deepcopy(base) + each axis's value written into parameters[name]."
    axes = [(a.name, a.value_list()) for a in sweep.parameters]
    if sweep.mode == "zip":
        combos = zip(*(vals for _, vals in axes))
    else:
        combos = itertools.product(*(vals for _, vals in axes))
    out = []
    for combo in combos:
        point = copy.deepcopy(base)
        model = point.get("model")
        model = model if isinstance(model, dict) else {}
        params = model.setdefault("parameters", {})
        point["model"] = model
        for (name, _), value in zip(axes, combo):
            params[name] = copy.deepcopy(value)
        out.append(point)
    return out

def _check_axis_names(sweep: SweepSpec, base: dict) -> None:
    model = base.get("model")
    known = (model.get("parameters") if isinstance(model, dict)
             else base.get("parameters")) or {}
    if not isinstance(known, dict):
        # A malformed base such as parameters=5 would otherwise raise a
        # bare TypeError at sorted(known), escaping the SweepExpandError
        # error contract (expand_sweep's setdefault would crash the same
        # way — this guard is the earliest gate).
        raise SweepExpandError(
            f"base config 'parameters' must be a mapping of parameter "
            f"names, got {type(known).__name__}")
    available = sorted(known)
    for a in sweep.parameters:
        if a.name not in known:
            raise SweepExpandError(
                f"axis name {a.name!r} not in base config parameters"
                + (f" (available: {available})" if available
                   else " (base config has no parameters section)"))

def _first_validation_msg(e: ValidationError) -> str:
    first = e.errors()[0]
    loc = ".".join(str(x) for x in first["loc"])
    return f"{loc}: {first['msg']}"

def validate_sweep_config(sweep: SweepSpec, base: dict) -> list[dict]:
    'Submission-side validation: axis-name checks + expansion + per-point evaluation/resolution + two-stage validation.'
    _check_axis_names(sweep, base)
    axis_names = [a.name for a in sweep.parameters]
    points = expand_sweep(base, sweep)
    resolved_points: list[dict] = []
    for i, point in enumerate(points, start=1):
        try:
            resolved, expr_at = resolve_parameters_detailed(point)
            validate_resolved(resolved, expr_at)
        except (ExprError, ValidationError) as e:
            msg = (f"{getattr(e, 'msg', '')}" if isinstance(e, ExprError)
                   else _first_validation_msg(e))
            raise SweepExpandError(
                f"point {i} of {len(points)} (axes {axis_names}) is "
                f"invalid: {msg}; the first {i - 1} points were valid"
            ) from e
        resolved_points.append(resolved)
    return resolved_points
