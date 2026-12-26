'genie.core.model.draft -- the draft mirrors (the only legal home of the draft (incomplete) state) + the promotion transform + the model fingerprint.'
from __future__ import annotations

import hashlib
import inspect
import json
from typing import Annotated, Any, Optional, Union, get_args, get_origin

from pydantic import BaseModel, ConfigDict, Field, Strict, create_model, field_validator

from genie_protocol import _wire

from ..param.resolve import unwrap_annotation

__all__ = ["DRAFT_OF", "to_wire", "digest"]

class _DraftBase(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)

def _ann_classes(ann: Any) -> set:
    ann, _ = unwrap_annotation(ann)
    origin = get_origin(ann)
    if origin is Union:
        out: set = set()
        for a in get_args(ann):
            out |= _ann_classes(a)
        return out
    if origin is not None:
        out = set()
        for a in get_args(ann):
            if inspect.isclass(a):
                out.add(a)
            else:
                out |= _ann_classes(a)
        return out
    return {ann} if inspect.isclass(ann) else set()

def _wire_classes() -> list:
    out = []
    for name, obj in vars(_wire).items():
        if (name.startswith("_") or not inspect.isclass(obj)
                or not issubclass(obj, BaseModel)):
            continue
        if obj.__module__ != _wire.__name__:
            continue                      # re-exported foreign types are not mirrored
        out.append(obj)
    return out

_WIRE_CLASSES = _wire_classes()
_WIRE_SET = set(_WIRE_CLASSES)

def _deps(cls) -> set:
    out = set()
    for f in cls.model_fields.values():
        out |= {c for c in _ann_classes(f.annotation) if c in _WIRE_SET}
    out.discard(cls)
    return out

def _ordered() -> list:
    done: list = []
    pending = set(_WIRE_CLASSES)
    while pending:
        ready = sorted((c for c in pending if not _deps(c) & pending),
                       key=lambda c: c.__name__)
        if not ready:
            raise RuntimeError("cycle in _wire model graph")
        done.extend(ready)
        pending.difference_update(ready)
    return done

# wire class → draft class (the single registry of mirrors; handle takes named drafts from here)
DRAFT_OF: dict = {}

def _draftify_inner(ann: Any, *, strict=False) -> Any:
    ann, _ = unwrap_annotation(ann)
    if ann in DRAFT_OF:
        return DRAFT_OF[ann]
    if ann in (float, int):
        # COMSOL-style substitution entry: the name lives in genie.parameters, the
        # slot holds the expression. Resolution stays in protocol.resolve.
        # Preserve wire type strictness before the draft can turn True into 1.0.
        if strict:
            ann = Annotated[ann, Strict()]
        return Union[ann, str]
    origin = get_origin(ann)
    if origin is Union:
        # wire 的**元素级** Optional（如 PlaneWaveSpec.size 的 null 槽）必须
        # 保留 None：draft 是残缺态，任何位置的空槽都合法；字段级 Optional
        # 的 None 透传进来也无害（外层 _draftify 再包一层，Union 幂等）。
        args = tuple(_draftify_inner(a, strict=strict) for a in get_args(ann))
        return Union[args] if len(args) > 1 else args[0]
    if origin is list:
        args = get_args(ann)
        return list[_draftify_inner(args[0])] if args else list
    if origin is dict:
        args = get_args(ann)
        return dict[args[0], _draftify_inner(args[1])] if len(args) == 2 else dict
    if origin is tuple:
        args = get_args(ann)
        if args and args[-1] is Ellipsis:
            return tuple[_draftify_inner(args[0]), ...]
        return tuple[tuple(_draftify_inner(a) for a in args)]
    return ann

def _draftify(ann: Any, metadata=()) -> Any:
    return Optional[_draftify_inner(ann, strict=Strict() in metadata)]

for _cls in _ordered():
    _name = (_cls.__name__[:-4] if _cls.__name__.endswith("Spec")
             else _cls.__name__) + "Draft"
    fields = {n: (_draftify(f.annotation, f.metadata), None)
              for n, f in _cls.model_fields.items()}
    # These choices exist only while editing. Submission expands them in defaults.
    if issubclass(_cls, (_wire._TemporalMixin, _wire.FreqMonSpec)):
        fields["use_global"] = (Optional[bool], None)
    if _cls is _wire.SoftSourceSpec:
        fields["polarization"] = (_draftify(Union[list[float], list[list[float]]]), None)
    DRAFT_OF[_cls] = create_model(_name, __base__=_DraftBase, **fields)


TIME_DOMAIN_DRAFTS = {kind: DRAFT_OF[spec] for kind, spec in _wire._CONFIG_OF.items()
                      if issubclass(spec, _wire._TimeDomainConfig)}

def _axis_input(value):
    # Convert arrays before the scalar branch can coerce a size-one vector.
    if hasattr(value, "tolist"):
        value = value.tolist()
    elif isinstance(value, (list, tuple)):
        # A list can also contain NumPy bools and complex scalars with lossy float().
        value = [v.tolist() if hasattr(v, "tolist") else v for v in value]
    return _wire._periodic_axis_input(value)


class _PeriodicDraft(_DraftBase):
    """Keep truncation and z partition inputs until point evaluation."""
    domain: DRAFT_OF[_wire.RcwaDomainSpec] = Field(default_factory=DRAFT_OF[_wire.RcwaDomainSpec])
    truncation: Optional[dict[str, Union[int, str]]] = None
    z_range: _draftify(_wire.Range2) = None
    z_slice_tolerance: Optional[Union[float, str]] = None

    _bounds = field_validator("z_range", mode="before")(_axis_input)

    @field_validator("z_range", "frequency_range", "decay_range", check_fields=False)
    @classmethod
    def _range(cls, v):
        if v is None or any(isinstance(z, str) for z in v):
            return v  # expressions are checked after per-point resolution
        return _wire._check_range(v)

    @field_validator("truncation", mode="before")
    @classmethod
    def _orders(cls, v):
        if v is None:
            return v
        if not isinstance(v, dict) or v.keys() not in ({"n"}, {"n1", "n2"}):
            raise ValueError("truncation requires n or both n1 and n2")
        for key, value in v.items():
            if isinstance(value, str):
                continue
            if isinstance(value, bool) or not isinstance(value, int) or value < (1 if key == "n" else 0):
                raise ValueError("truncation requires integer n >= 1 or n1, n2 >= 0")
        return v

    @field_validator("z_slice_tolerance", mode="before")
    @classmethod
    def _tolerance(cls, v):
        if isinstance(v, bool):
            raise ValueError("z_slice_tolerance must be a positive length")
        return v


class RcwaDraft(_PeriodicDraft):
    wavelength: _draftify(_wire.RcwaConfigSpec.model_fields["wavelength"].annotation) = None
    incidence_theta: _draftify(_wire.RcwaConfigSpec.model_fields["incidence_theta"].annotation) = None
    incidence_phi: _draftify(_wire.RcwaConfigSpec.model_fields["incidence_phi"].annotation) = None

    _axes = field_validator("wavelength", "incidence_theta", "incidence_phi",
                            mode="before")(_axis_input)


class EigenDraft(_PeriodicDraft):
    kx: _draftify(_wire.EigenConfigSpec.model_fields["kx"].annotation) = None
    ky: _draftify(_wire.EigenConfigSpec.model_fields["ky"].annotation) = None
    frequency_range: _draftify(_wire.Range2) = None
    decay_range: _draftify(_wire.Range2) = None
    integration_points: Optional[Union[
        Annotated[int, _wire.EigenConfigSpec.model_fields["integration_points"]], str
    ]] = None

    _axes = field_validator("kx", "ky", "frequency_range", "decay_range",
                            mode="before")(_axis_input)

    @field_validator("kx", "ky")
    @classmethod
    def _nonempty(cls, value):
        if isinstance(value, list) and not value:
            raise ValueError("a k path needs at least one point")
        return value


PERIODIC_DRAFTS = {"rcwa": RcwaDraft, "eigen": EigenDraft}


def to_wire(value: Any) -> Any:
    'Promotion: draft value → wire-format dict (**Nones stripped**, recursive); raw dicts pass through the same recursion (a bare dict assigned per-key into …'
    if isinstance(value, BaseModel):
        out = {}
        for fname in type(value).model_fields:
            v = getattr(value, fname)
            if v is not None:
                out[fname] = to_wire(v)
        return out
    if isinstance(value, dict):
        return {k: to_wire(v) for k, v in value.items()}
    if isinstance(value, list):
        return [to_wire(v) for v in value]
    if isinstance(value, tuple):
        return tuple(to_wire(v) for v in value)
    return value

def digest(wire_dict: dict) -> str:
    'Model fingerprint: promotion output → canonical JSON (``sort_keys`` + fixed separators ``(",", ":")``) → sha256 hex. **Hashes only the model** (the wire dict …'
    payload = json.dumps(wire_dict, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
