'genie_protocol._wire — the single source of truth for the SimConfig wire format (all pydantic models).'
from __future__ import annotations

import math
import os
import re

# Monitor name whitelist: ASCII [\w\-]{1,64} — the name is an h5
# group name and the address segment of the result key t@<name>.<field>;
# dots/spaces would create parsing ambiguity.
_MONITOR_NAME_RE = re.compile(r"[\w\-]{1,64}", re.ASCII)
from typing import Annotated, Literal, Optional, Union

from pydantic import (
    BaseModel,
    ConfigDict,
    ValidationInfo,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

from ._paramname import param_name_error, valid_param_name

def _walk_finite(v, path: str) -> None:
    if v is None or isinstance(v, (bool, str)):
        return
    if isinstance(v, float):
        if not math.isfinite(v):
            raise ValueError(f"{path} must be finite (got {v!r})")
    elif isinstance(v, (tuple, list)):
        for x in v:
            _walk_finite(x, path)
    elif isinstance(v, dict):
        for x in v.values():
            _walk_finite(x, path)

# The only exemption to the full isfinite walk: the (nan, nan) sentinel
# pair of vertices (_ser_vertices_json serializes it as [null,null]).
_NAN_OK_FIELDS = frozenset({"vertices"})

class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def _reject_nonfinite(self):
        for name in type(self).model_fields:
            if name in _NAN_OK_FIELDS:
                continue
            _walk_finite(getattr(self, name), name)
        return self

# ---------------------------------------------------------------------------
# Wire-format constants (resource guard thresholds stay in the kernel
# serve layer)
# ---------------------------------------------------------------------------

def _env_int(name: str, default: int) -> int:
    try:
        v = int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default
    return v if v >= 1 else default

# Cap on GPU cards per job. fdtd serve demand.MAX_RANKS imports the same
# value — the cap has a single source, and one change takes effect on
# both sides. The default compute is a single node with
# 8×V100-SXM2-32GB and a job may be scheduled a whole node; cross-node
# is beyond this constant's scope.
MAX_GPU_PER_RUN = 8

FACES = ("x_min", "x_max", "y_min", "y_max", "z_min", "z_max")
BC_KINDS = ("pec", "pmc", "periodic", "pml", "bloch")

_FIELD_SET = ("Ex", "Ey", "Ez", "Hx", "Hy", "Hz", "all")
_COMPONENTS = ("Ex", "Ey", "Ez", "Hx", "Hy", "Hz")
_INDEX_FIELD_SET = ("eps", "mu", "both")

def _check_mon_field(v):
    if isinstance(v, str):
        if v not in _FIELD_SET:
            raise ValueError(f"field {v!r} not in {_FIELD_SET}")
        return v
    if not v:
        raise ValueError(
            "field: an empty list selects no components — pass 'all' or "
            "a non-empty subset of (Ex, Ey, Ez, Hx, Hy, Hz)")
    seen = set()
    for item in v:
        if item not in _COMPONENTS:
            raise ValueError(
                f"field: {item!r} is not a field component — a list "
                f"selects a subset of {_COMPONENTS}; 'all' is a str-only "
                "value, not a list member")
        if item in seen:
            raise ValueError(f"field: duplicate component {item!r}")
        seen.add(item)
    return list(v)

# ---------------------------------------------------------------------------
# Basic types
# ---------------------------------------------------------------------------

Range2 = tuple[float, float]
Vec3 = tuple[float, float, float]
OptVec3 = tuple[Optional[float], Optional[float], Optional[float]]
# Value shapes of the material eps family (protocol 2.0.1a16, P2-5):
# a float base (iso, same value on all three axes) + OPTIONAL per-axis
# diagonal named keys (``eps_xx`` / ``eps_yy`` / ``eps_zz`` — a key that
# is absent/None falls back to the base). The positional 3-element
# diagonal and the 3×3 full tensor are GONE from the wire: a rotated
# diagonal goes through a named ``matrix_frame`` attribute (a15), and an
# off-diagonal tensor is not expressible at all — the illegal shape does
# not exist at the type level, so no shape guard is needed. Pole
# parameters (PoleSpec) are pure scalars: iso (no axis) | axis-mounted
# ('x'|'y'|'z').

def _check_range(v: tuple[float, float]) -> tuple[float, float]:
    lo, hi = float(v[0]), float(v[1])
    if not (hi > lo) or not (math.isfinite(lo) and math.isfinite(hi)):
        raise ValueError(
            f"range [{lo}, {hi}] is invalid (expected: lo < hi and both "
            f"finite)")
    return (lo, hi)

def _check_finite_pos(v):
    if v is None:
        return v
    if not (math.isfinite(v) and v > 0):
        raise ValueError(
            f"must be finite and positive, got {v!r}")
    return v

def _check_finite_real(v):
    if v is None:
        return v
    if not math.isfinite(v):
        raise ValueError(
            f"must be finite (any sign), got {v!r}")
    return v

def _check_hex_color(v):
    if v is None:
        return v
    s = str(v).strip()
    if s.startswith("#"):
        s = s[1:]
    if len(s) != 6 or any(c not in "0123456789abcdefABCDEF" for c in s):
        raise ValueError(f"color must be '#RRGGBB' or 'RRGGBB', got {v!r}")
    return "#" + s.upper()

def _check_pos(v):
    if v is None:
        return v
    if not v > 0:
        raise ValueError(f"must be > 0, got {v!r}")
    return v

def _check_num(v):
    if v is None:
        return v
    if len(v) != 3:
        raise ValueError(
            f"num must be (a0, a1, a2) — the coefficients of 1, s, s²; "
            f"got {v!r}")
    if v[0] == 0.0 and v[1] == 0.0 and v[2] == 0.0:
        raise ValueError(
            "num is identically zero — a pole with no numerator has no "
            "dispersion at all (a0 alone is the lorentz strength, a1 adds "
            "one zero, a2 is the instantaneous term)")
    return (float(v[0]), float(v[1]), float(v[2]))

def _check_den(v):
    if v is None:
        return v
    if len(v) != 2:
        raise ValueError(
            f"den must be (b0, b1) — the denominator s² + b1·s + b0; "
            f"got {v!r}")
    b0, b1 = float(v[0]), float(v[1])
    if b0 < 0.0:
        raise ValueError(
            f"den b0 = ω₀² must be >= 0 (b0 = 0 is the Drude limit), "
            f"got {b0!r}")
    if b1 < 0.0:
        raise ValueError(
            f"den b1 = γ must be >= 0, got {b1!r} — negative damping is "
            f"not a gain channel and is hard-rejected by the kernel's "
            f"ade_coeffs; gain is a negative numerator strength (a0 < 0)")
    if b0 == 0.0 and b1 == 0.0:
        raise ValueError(
            "den (0, 0) is a bare s² — no restoring force and no damping "
            "(infinite DC gain, unstable)")
    return (b0, b1)

def _req(ok, msg):
    if not ok:
        raise ValueError(msg)

def _no_dups(names, template):
    if len(names) != len(set(names)):
        raise ValueError(template.format(
            dups=sorted({n for n in names if names.count(n) > 1})))

def _slots_positive(head, tail=""):
    def check(v):
        if v is not None:
            bad = [s for s in v if s is not None and not s > 0.0]
            if bad:
                raise ValueError(f"{head} got non-positive values {bad}{tail}")
        return v
    return check

class _BoxVocab(_StrictModel):
    center: Vec3
    size: Vec3

    def lo(self, axis: str) -> float:
        return getattr(self, "center")["xyz".index(axis)] \
            - getattr(self, "size")["xyz".index(axis)] / 2.0

    def hi(self, axis: str) -> float:
        return getattr(self, "center")["xyz".index(axis)] \
            + getattr(self, "size")["xyz".index(axis)] / 2.0

    def axis_range(self, axis: str) -> tuple[float, float]:
        return (self.lo(axis), self.hi(axis))

    _size_positive = field_validator("size", mode="after")(_slots_positive(
        "size slots must be positive lengths,",
        " — a zero-width box is not a physical object (monitors/sources "
        "use a null slot for that; domains and geometry boxes do not)"))

def _window_pair_check(center, size):
    if center is None and size is None:
        return
    if (center is None) != (size is None):
        raise ValueError(
            "center and size come as a pair — one without the other is "
            "half a window, not a placement")
    for i, a in enumerate("xyz"):
        c = center[i]
        s = size[i]
        if (c is None) != (s is None):
            raise ValueError(
                f"slot {a!r}: center and size come as a pair — one "
                f"without the other is half a window")
        if s is not None and not s > 0.0:
            raise ValueError(
                f"slot {a!r}: size must be a positive length, got {s!r}")



# ---------------------------------------------------------------------------
# Domain / Mesh
# ---------------------------------------------------------------------------

class BoundarySpec(_StrictModel):
    kind: Literal["pec", "pmc", "periodic", "pml", "bloch"]
    # pml
    layers: Optional[int] = Field(default=None, ge=2)
    kappa_max: Optional[float] = Field(default=None, ge=1.0)
    order: Optional[int] = Field(default=None, ge=1)

    reflection: Optional[float] = Field(default=None, gt=0.0, lt=1.0)
    # bloch
    k: Optional[Vec3] = None
    from_source: bool = False

    @model_validator(mode="after")
    def _check(self):
        if self.kind == "pml" and None in (
                self.layers, self.order, self.kappa_max, self.reflection):
            raise ValueError("PML requires layers, order, kappa_max and reflection")
        if self.kind == "bloch" and self.k is None and not self.from_source:
            raise ValueError(
                "bloch boundary requires k (3-tuple, SI) or "
                "from_source=true")
        return self

# ---------------------------------------------------------------------------
# Domain / Mesh
# ---------------------------------------------------------------------------

class _Identified:
    id: Optional[int] = None

class SpacingSegmentSpec(_StrictModel):
    '非均匀基准网格的**一段**（Q31，2.0.1a18）：区间 [lo, hi] 内 用间距 ``d`` 落格，段边界两侧由 ``growth_rate`` 渐变过渡 （1.0 = 硬跳；几何与 refine zone 同一渐变语义）。段表 = 段的 有序列表，**无缝覆盖该轴全域**（守卫住 …'
    lo: float
    hi: float                          # lo < hi 在 _check_spacing 判（域可负坐标）
    d: float = Field(gt=0)
    growth_rate: float = Field(ge=1.0)

def _check_spacing(axis: str, segments, rng) -> None:
    lo, hi = rng
    for i, s in enumerate(segments):
        if not s.lo < s.hi:
            raise ValueError(
                f"domain.{axis}_spacing[{i}]: lo must be < hi, got "
                f"({s.lo:.6g}, {s.hi:.6g}) — an inverted segment")
        if i and segments[i - 1].hi != s.lo:
            raise ValueError(
                f"domain.{axis}_spacing[{i}]: must tile the axis with no "
                f"gaps/overlaps — previous segment ends at "
                f"{segments[i - 1].hi:.6g}, this one starts at {s.lo:.6g}")
    if segments[0].lo != lo or segments[-1].hi != hi:
        raise ValueError(
            f"domain.{axis}_spacing must cover the whole axis "
            f"[{lo:.6g}, {hi:.6g}] — the table spans "
            f"[{segments[0].lo:.6g}, {segments[-1].hi:.6g}] (holes carry "
            f"no meaning; give a coarse segment for empty regions)")

class DomainSpec(_BoxVocab):
    'fdtd 域 = 仿真世界的**全部标定**（Q30，2.0.1a17；Q31 a18）：三轴 范围 + 时间/CFL/边界 + **基础网格**。基准每轴二选一（Q31）：'
    dx: Optional[float] = Field(default=None, gt=0)
    dy: Optional[float] = Field(default=None, gt=0)
    dz: Optional[float] = Field(default=None, gt=0)
    x_spacing: Optional[list[SpacingSegmentSpec]] = None
    y_spacing: Optional[list[SpacingSegmentSpec]] = None
    z_spacing: Optional[list[SpacingSegmentSpec]] = None
    total_time: float = Field(gt=0)
    cfl: float = Field(gt=0, le=1)
    boundary: dict[str, BoundarySpec]
    auto_shutoff: float = Field(ge=0, le=1)

    @model_validator(mode="after")
    def _check_faces(self, info: ValidationInfo):
        for face in self.boundary:
            if face not in FACES:
                raise ValueError(
                    f"unknown face {face!r} (expected one of: {FACES})")
        if set(self.boundary) != set(FACES):
            raise ValueError("domain requires all six boundary faces")
        for a in "xyz":
            d = getattr(self, f"d{a}")
            segs = getattr(self, f"{a}_spacing")
            if d is None and segs is None and not (info.context or {}).get("plan"):
                raise ValueError(
                    f"domain: axis {a!r} has no base grid — give d{a} or {a}_spacing")
            if d is not None and segs is not None:
                raise ValueError(f"domain: d{a} and {a}_spacing are mutually exclusive")
            if segs is not None:
                if not segs:
                    raise ValueError(
                        f"domain.{a}_spacing: empty table — give at least "
                        f"one segment (or drop the key and use d{a})")
                _check_spacing(a, segs, self.axis_range(a))
        return self

class _NamedMesh(_Identified):
    name: str = Field(min_length=1)
    enabled: Optional[bool] = None
    factor_x: Optional[int] = Field(default=None, ge=1)
    factor_y: Optional[int] = Field(default=None, ge=1)
    factor_z: Optional[int] = Field(default=None, ge=1)
    dx: Optional[float] = Field(default=None, gt=0)
    dy: Optional[float] = Field(default=None, gt=0)
    dz: Optional[float] = Field(default=None, gt=0)
    growth_rate: float = Field(ge=1.0)

def _check_factor_or_d(mesh):
    # A missing window marks the inactive normal of a MODE section.
    for a in ("x", "y", "z"):
        factor = getattr(mesh, f"factor_{a}")
        spacing = getattr(mesh, f"d{a}")
        if factor is None and spacing is None:
            if isinstance(mesh, ModeMeshSpec) and mesh.window(a) is None:
                continue
            raise ValueError(f"mesh {mesh.name!r}: give factor_{a} or d{a}")
        if factor is not None and spacing is not None:
            raise ValueError(
                f"mesh {mesh.name!r}: axis {a!r} has both factor_{a}="
                f"{factor} and d{a} — a factor and an absolute spacing "
                f"are two truths for one axis, give exactly one")

class MeshSpec(_BoxVocab, _NamedMesh):
    'fdtd mesh = **带名加密区对象**（Q30，2.0.1a17 断代）：一个 box 区间（三轴 range）+ 该区间自己的间距定义——**每轴二选一**：'

    @model_validator(mode="after")
    def _check(self):
        _check_factor_or_d(self)
        return self

# ---------------------------------------------------------------------------
# Materials
# ---------------------------------------------------------------------------

class PoleSpec(_StrictModel):
    'Dispersion pole = one rational scalar function mounted on ONE axis::'
    kind: Literal["lorentz", "drude", "rational"]
    omega_0: Optional[float] = None   # rad/s (lorentz; >0)
    omega_p: Optional[float] = None   # rad/s (drude; >0)
    gamma: Optional[float] = None     # rad/s (lorentz/drude; negative damping is
                                      #   not a gain channel — hard-rejected by
                                      #   ade_coeffs; gain goes via a0/ωp² < 0 =
                                      #   negative strength)
    delta_eps: Optional[float] = None
    num: Optional[Vec3] = None        # rational only: (a0, a1, a2) — 1, s, s²
    den: Optional[Range2] = None      # rational only: (b0, b1) — s² + b1·s + b0
    axis: Optional[Literal["x", "y", "z"]] = None   # None = iso (all three axes)

    _v = field_validator("omega_0", "omega_p", mode="after")(_check_pos)
    _n = field_validator("num", mode="after")(_check_num)
    _q = field_validator("den", mode="after")(_check_den)

    @model_validator(mode="after")
    def _check(self):
        if (self.kind == "lorentz") != (self.delta_eps is not None):
            raise ValueError("lorentz requires delta_eps, drude takes omega_p and rational takes num/den only")
        if self.kind == "rational":
            if self.num is None or self.den is None:
                raise ValueError(
                    "rational pole requires num=(a0, a1, a2) and "
                    "den=(b0, b1)")
            for name in ("omega_0", "omega_p", "gamma"):
                if getattr(self, name) is not None:
                    raise ValueError(
                        f"rational pole takes num/den only — {name} belongs "
                        f"to the lorentz/drude forms (b0=ω₀², b1=γ are the "
                        f"denominator coefficients)")

        else:
            if self.num is not None or self.den is not None:
                raise ValueError(
                    f"{self.kind} pole is the rational special case — use "
                    f"kind='rational' with num/den instead of mixing the "
                    f"two forms")
            if self.gamma is None:
                raise ValueError("pole requires gamma")
            if self.kind == "lorentz":
                if self.omega_0 is None:
                    raise ValueError(
                        "lorentz pole requires omega_0 > 0 (use drude for "
                        "omega_0=0)")
                if self.omega_p is not None:
                    raise ValueError(
                        "lorentz pole takes omega_0 (+delta_eps), not "
                        "omega_p — the strength is ωp²=Δε·ω₀²")
            else:  # drude
                if self.omega_p is None:
                    raise ValueError("drude pole requires omega_p > 0")
                if self.omega_0 is not None:
                    raise ValueError(
                        "drude pole takes omega_p, not omega_0 (kind="
                        "'lorentz' is the ω₀>0 form)")
        return self

class ConstMatSpec(_Identified, _StrictModel):
    'Constant material (protocol a16 shape).'
    type: Literal["const"] = "const"
    name: str = Field(min_length=1)
    eps: float
    eps_xx: Optional[float] = None   # axis override; None = eps base
    eps_yy: Optional[float] = None
    eps_zz: Optional[float] = None
    mu: float
    mu_xx: Optional[float] = None
    mu_yy: Optional[float] = None
    mu_zz: Optional[float] = None
    color: Optional[str] = None
    enabled: Optional[bool] = None
    owner: Optional[str] = None

    _v = field_validator(
        "eps", "eps_xx", "eps_yy", "eps_zz",
        "mu", "mu_xx", "mu_yy", "mu_zz", mode="after")(_check_finite_pos)
    _vc = field_validator("color", mode="after")(_check_hex_color)

class LorentzMatSpec(_Identified, _StrictModel):
    "Lorentz/Drude dispersive material. eps_inf/mu_inf follow the same a16 shape semantics as ConstMatSpec's eps/mu (scalar iso base + optional per-axis named keys …"
    type: Literal["lorentz"] = "lorentz"
    name: str = Field(min_length=1)
    eps_inf: float
    eps_inf_xx: Optional[float] = None   # axis override; None = base
    eps_inf_yy: Optional[float] = None
    eps_inf_zz: Optional[float] = None
    mu_inf: float
    mu_inf_xx: Optional[float] = None
    mu_inf_yy: Optional[float] = None
    mu_inf_zz: Optional[float] = None
    poles: list[PoleSpec] = Field(default_factory=list)
    mu_poles: list[PoleSpec] = Field(default_factory=list)
    color: Optional[str] = None
    enabled: Optional[bool] = None
    owner: Optional[str] = None

    _v = field_validator(
        "eps_inf", "eps_inf_xx", "eps_inf_yy", "eps_inf_zz",
        "mu_inf", "mu_inf_xx", "mu_inf_yy", "mu_inf_zz",
        mode="after")(_check_finite_real)
    _vc = field_validator("color", mode="after")(_check_hex_color)


MaterialSpec = Annotated[
    Union[ConstMatSpec, LorentzMatSpec],
    Field(discriminator="type"),
]

def _check_matrix_frame(v):
    if v is None:
        return v
    if len(v) != 3 or any(len(row) != 3 for row in v):
        raise ValueError(
            "matrix_frame must be 3x3 (row-major nested "
            "list[list[float]], material frame -> lab)")
    return v

class MatrixFrameSpec(_Identified, _StrictModel):
    'One named material frame: **material frame -> lab**, a real 3×3 U.'
    type: Literal["matrix_frame"] = "matrix_frame"
    name: str = Field(min_length=1)
    matrix_frame: list[list[float]]

    _matrix_frame_guard = field_validator(
        "matrix_frame", mode="after")(_check_matrix_frame)

AttributeSpec = Annotated[
    Union[MatrixFrameSpec],
    Field(discriminator="type"),
]

class _NamedGeo(_Identified):
    name: str = Field(min_length=1)
    attribute: Optional[str] = None
    enabled: Optional[bool] = None
    owner: Optional[str] = None
    material: str = Field(min_length=1)
    priority: int
    rotation: Vec3

class BoxSpec(_BoxVocab, _NamedGeo):
    type: Literal["box"] = "box"

class SphereSpec(_StrictModel, _NamedGeo):
    type: Literal["sphere"] = "sphere"
    center: Vec3
    radius: float = Field(gt=0)

class CylinderSpec(_StrictModel, _NamedGeo):
    type: Literal["cylinder"] = "cylinder"
    center: Vec3
    radius: float = Field(gt=0)
    height: float = Field(gt=0)

class NgonZSpec(_StrictModel, _NamedGeo):
    'Regular n-gon (extruded along z).'
    type: Literal["ngon_z"] = "ngon_z"
    center: Vec3
    n_sides: int = Field(ge=3)
    circumradius: float = Field(gt=0)
    height: float = Field(gt=0)

def norm_vertices_pairs(vertices):
    'vertices sentinel normalization (shared by polygon_z / polygon_swept): a JSON [null, null] pair → (nan, nan); coordinates must be finite.'
    out = []
    for x, y in vertices:
        if x is None and y is None:          # JSON sentinel → kernel sentinel
            out.append((float("nan"), float("nan")))
        elif x is None or y is None:
            raise ValueError(
                "vertices sentinel must be a complete [null, null] pair "
                "(a single-sided null is invalid)")
        elif not (math.isfinite(x) and math.isfinite(y)):
            raise ValueError(
                "vertices coordinates must be finite (use [null, null] "
                "pairs as sentinels)")
        else:
            out.append((float(x), float(y)))
    return out

def _ser_vertices_json(verts):
    return [
        [None, None]
        if isinstance(x, float) and math.isnan(x)
        and isinstance(y, float) and math.isnan(y)
        else [x, y]
        for (x, y) in verts
    ]

class PolygonZSpec(_StrictModel, _NamedGeo):
    'Arbitrary polygon (extruded along z).'
    type: Literal["polygon_z"] = "polygon_z"
    vertices: list[tuple[Optional[float], Optional[float]]] = Field(min_length=3)
    z_range: Range2
                                           # + z 区间中点（见 BoxSpec 前约定）

    @field_serializer("vertices")
    def _ser_vertices_json_(self, verts):
        # (nan, nan) kernel sentinel → JSON [null, null] (closing the
        # sentinel's JSON round trip; NaN literals would be rejected by
        # the runner's second validation)
        return _ser_vertices_json(verts)

    _v = field_validator("z_range", mode="after")(_check_range)

    @model_validator(mode="after")
    def _norm_vertices(self):
        object.__setattr__(
            self, "vertices", norm_vertices_pairs(self.vertices))
        return self

class EllipseZSpec(_StrictModel, _NamedGeo):
    'Ellipse (extruded along z).'
    type: Literal["ellipse_z"] = "ellipse_z"
    center: Vec3
    rx: float = Field(gt=0)
    ry: float = Field(gt=0)
    height: float = Field(gt=0)

class RingZSpec(_StrictModel, _NamedGeo):
    'Ring (extruded along z). inner_radius=0 is legal (a solid disk); inner < outer (same semantics as local _build_structures — an inverted ring silently …'
    type: Literal["ring_z"] = "ring_z"
    center: Vec3
    inner_radius: float = Field(ge=0)
    outer_radius: float = Field(gt=0)
    height: float = Field(gt=0)

    @model_validator(mode="after")
    def _check_radii(self):
        if self.inner_radius >= self.outer_radius:
            raise ValueError(
                "inner_radius must be < outer_radius (0 = solid disk)")
        return self

GeometrySpec = Annotated[
    Union[BoxSpec, SphereSpec, CylinderSpec, NgonZSpec, PolygonZSpec,
          EllipseZSpec, RingZSpec],
    Field(discriminator="type"),
]

# ---------------------------------------------------------------------------
# Source
# ---------------------------------------------------------------------------

class _TemporalMixin(_Identified, _StrictModel):
    freq_center: float = Field(gt=0)
    freq_bw: float = Field(gt=0)
    delay: float
    phase: float
    center: Vec3
    enabled: Optional[bool] = None
    # The four item classes require names, unique within their class;
    # this is a generational break: configs without a name are rejected
    # across the board.
    name: str = Field(min_length=1)

class SoftSourceSpec(_TemporalMixin):
    type: Literal["soft_source"] = "soft_source"
    amplitude: float
    polarization: list[list[float]]
    kind: Literal["electric", "magnetic"]

    @field_validator("polarization")
    @classmethod
    def _check_pol(cls, v):
        if len(v) != 3 or any(len(p) != 2 for p in v):
            raise ValueError("polarization requires three [re, im] pairs")
        if not any(x for pair in v for x in pair):
            raise ValueError("polarization must be non-zero")
        return v

class _PowerSource(_TemporalMixin):
    """Peak cycle-averaged incident power through the source plane, in watts."""
    power: float = Field(gt=0, allow_inf_nan=False)


class PlaneWaveSpec(_PowerSource):
    """Plane wave in one homogeneous, isotropic reference medium.

    When reference_index is unset, use the actual material on a uniform
    isotropic source plane and vacuum with a warning on other planes.
    An explicit index n selects a nondispersive medium with relative
    permittivity n² and relative permeability 1, leaving the model intact.
    """
    type: Literal["plane_wave"] = "plane_wave"
    reference_index: Optional[float] = Field(default=None, gt=0, allow_inf_nan=False, strict=True)
    direction: Literal["+", "-"]
    theta: float = Field(ge=0, le=180)
    phi: float = Field(ge=0, lt=360)
    psi: float = Field(ge=0, lt=360)
    # The three slots are the global (x,y,z) transverse window; null =
    # a non-transverse-window slot; propagation axis = the exactly one
    # null slot when both transverse lengths are given. Explicit 0/negative = 422 (a zero-width
    # transverse window is not a physical object — omit the slot instead;
    # soft-source/monitor "0 = point" semantics do NOT apply here).
    size: Optional[tuple[Optional[float], Optional[float], Optional[float]]] = None
    propagation_axis: Literal["x", "y", "z"]

    _size_positive = field_validator("size", mode="after")(_slots_positive(
        "plane-wave size slots must be positive lengths or null "
        "(the propagation slot takes null);"))

    @model_validator(mode="after")
    def _check_axis(self):
        _check_plane(self.size, self.propagation_axis)
        return self

class GaussianBeamSpec(PlaneWaveSpec):
    """Gaussian beam formed from propagating components at the centre frequency.

    In the same reference medium as a plane wave, radius (m) truncates the target
    field envelope at 3σ. Its nominal 1/e² intensity radius is √2·radius/3.
    Diffraction can change the actual spot. The size field limits the
    injection window and may clip the projected fields.
    """
    type: Literal["gaussian_beam"] = "gaussian_beam"
    radius: float = Field(gt=0)

class ModeSelectionSpec(_StrictModel):
    'Which mode a ``mode`` source injects (nested in the source).'
    n_modes: int = Field(ge=1)
    index: int = Field(ge=0)
    neff_target: Optional[float] = Field(default=None, gt=0.0)

    @model_validator(mode="after")
    def _check(self):
        if self.index >= self.n_modes:
            raise ValueError(
                f"mode_selection.index={self.index} is out of range: it "
                f"picks one of the n_modes={self.n_modes} solved modes "
                f"(0 <= index < n_modes)")
        return self

# 摆放三句话的守卫（口径 = 内核 _grid.solve_grid，响亮不猜）。
def _check_rotation(axis, angle, normal, tail):
    if axis is not None:
        _req(axis in ("x", "y", "z"),
             f"rotate_axis must be one of 'x'/'y'/'z'; got {axis!r}")
        _req(axis != normal,
             f"rotate_axis={axis!r} is the propagation axis (法线) — "
             f"绕它转是面内自转：面没换、横轴互搅、网格碎掉；旋转轴必须"
             f"是两根横向轴之一{tail}")
    _req(angle == 0.0 or axis is not None,
         "rotate_axis is required when rotate_angle != 0 — 不静默"
         "猜旋转方向；交货面的两根横向轴选一根")
    _req(math.isfinite(angle) and -90.0 < angle < 90.0,
         f"rotate_angle must be finite and |angle| < 90: at 90° the "
         f"solve plane contains the propagation axis, so a mode on it "
         f"carries no flux; got {angle!r}")

class ModeSourceSpec(_PowerSource):
    "Mode source (TFSF): the engine solves the cross-section's eigenmode on the source plane and injects that six-component field."
    type: Literal["mode"] = "mode"
    size: Optional[tuple[Optional[float], Optional[float],
                         Optional[float]]] = None
    propagation_axis: Literal["x", "y", "z"]
    mode_selection: ModeSelectionSpec
    boundary: dict[str, BoundarySpec]
    rotate_axis: Optional[str] = None
    rotate_angle: float
    rotate_radius: float

    @model_validator(mode="after")
    def _check(self):
        _check_plane(self.size, self.propagation_axis)
        _check_section(self.boundary, self.propagation_axis)
        _check_rotation(self.rotate_axis, self.rotate_angle,
                        self.propagation_axis,
                        f"（给定 propagation_axis={self.propagation_axis!r} "
                        f"时是另外两根）")
        return self

SourceSpec = Annotated[
    Union[SoftSourceSpec, PlaneWaveSpec, GaussianBeamSpec, ModeSourceSpec],
    Field(discriminator="type"),
]

# ---------------------------------------------------------------------------
# Monitor
# ---------------------------------------------------------------------------

def _check_window(v):
    if v is not None:
        _check_range(v)
    return v

class DownSampleSpec(_StrictModel):
    time_window: Optional[Range2] = None
    stride: int = Field(ge=1)

    _win = field_validator("time_window", mode="after")(_check_window)

class ApodizeSpec(_StrictModel):
    side: Optional[Literal["start", "stop", "both"]] = None
    time_window: Optional[Range2] = None
    width: Optional[float] = Field(default=None, gt=0)

    _win = field_validator("time_window", mode="after")(_check_window)

class _NamedProbe(_Identified, _StrictModel):
    # Monitor name whitelist [\w\-]{1,64} (re.ASCII — same as the
    # filename whitelist). The name becomes an h5 group name and the
    # address segment of t@<name>.<field> result keys — dots or spaces
    # would make key parsing ambiguous (the field of "a.b" would be
    # swallowed by monitor "a"'s prefix).
    name: str = Field(min_length=1)
    enabled: Optional[bool] = None

    @field_validator("name", mode="after")
    @classmethod
    def _name_ok(cls, v):
        if not _MONITOR_NAME_RE.fullmatch(v):
            kind = "port" if cls is PortSpec else "monitor"
            raise ValueError(
                f"{kind} name {v!r} is invalid: use letters/digits/"
                "underscore/hyphen only, 1-64 chars (ASCII) — the name "
                "becomes an h5 group and a t@<name>.<field> result key; "
                "dots or spaces would make that address ambiguous")
        return v

    center: Vec3
    # null spans the axis, zero samples a local cell.
    size: tuple[Optional[float], Optional[float], Optional[float]]

class _MonitorMixin(_NamedProbe):
    field: Union[str, list[str]]

class TimeMonSpec(_MonitorMixin):
    type: Literal["time"] = "time"
    field: Union[str, list[str]]
    # down_sample belongs to time only: time-domain gating for freq is
    # apodize's job, and index has no time axis. A freq monitor
    # carrying down_sample would pass validation then hit
    # AttributeError at kernel build time (translate calling a method
    # the builder does not have), and an index monitor carrying it
    # would be silently dropped by translate; both are validation-time
    # 422 here.
    down_sample: Optional[DownSampleSpec] = None

    _f = field_validator("field", mode="after")(_check_mon_field)

def _check_plane(size, axis):
    if size is not None and (size["xyz".index(axis)] or 0) > 0:
        raise ValueError("propagation_axis conflicts with source size")

def _check_section(boundary, axis):
    edges = {f for f in FACES if f[0] != axis}
    if set(boundary) != edges:
        raise ValueError(f"boundary requires four cross-section edges {sorted(edges)}")
    for face, b in boundary.items():
        if b.kind == "bloch" and b.from_source:
            raise ValueError(f"boundary {face}: bloch needs an explicit k")

class PortExcitationSpec(_StrictModel):
    """A single incident mode. A one-point measurement still uses a pulse."""
    index: int = Field(ge=0)
    power: float = Field(gt=0, allow_inf_nan=False)
    phase: float
    delay: float
    freq_center: float = Field(gt=0)
    freq_bw: float = Field(gt=0)
    freq_n: int = Field(ge=1)

    @model_validator(mode="after")
    def _check(self):
        _req(self.freq_n % 2 == 1, "port freq_n must be odd to include the center frequency")
        _req(self.freq_center - self.freq_bw / 2 > 0,
             "port excitation requires a strictly positive lower frequency")
        return self


class PortSpec(_NamedProbe):
    """Straight modal port. Direction points into the device."""
    direction: Literal["+", "-"]
    n_modes: int = Field(ge=1)
    n_ref: Optional[float] = Field(default=None, gt=0)
    boundary: dict[str, BoundarySpec]
    excitation: Optional[PortExcitationSpec] = None

    @model_validator(mode="after")
    def _check(self):
        _req(self.size.count(0) == 1 and all(x is None or x >= 0 for x in self.size),
             "port size requires one zero normal axis and positive or null transverse spans")
        _check_section(self.boundary, "xyz"[self.size.index(0)])
        _req(all(b.kind != "pml" for b in self.boundary.values()),
             "port mode boundary cannot use PML")
        if self.excitation is not None:
            _req(self.excitation.index < self.n_modes,
                 "port excitation.index must be less than n_modes (zero-based)")
        return self


class ModeExpansionSpec(_StrictModel):
    'Mode-expansion profile attached to a freq monitor (a14).'
    n_modes: int = Field(ge=1)
    n_ref: Optional[float] = Field(default=None, gt=0.0)
    boundary: dict[str, BoundarySpec]
    rotate_axis: Optional[str] = None
    rotate_angle: float
    rotate_radius: float
    freq: Literal['center', 'all']

class FreqMonSpec(_MonitorMixin):
    type: Literal["freq"] = "freq"
    freq_center: float = Field(gt=0)          # Hz
    freq_bw: float = Field(ge=0)
    freq_n: int = Field(ge=1)
    apodize: Optional[ApodizeSpec] = None
    field: Union[str, list[str]]
    #: optional mode-expansion profile (a14); requires the full field
    #: set ('all' — a subset list cannot feed the six Yee components)
    mode_expansion: Optional[ModeExpansionSpec] = None

    _f = field_validator("field", mode="after")(_check_mon_field)

    @model_validator(mode="after")
    def _fr_band(self):
        if (self.freq_bw == 0) != (self.freq_n == 1):
            raise ValueError("zero bandwidth requires one point, positive bandwidth at least two")
        lower = self.freq_center - self.freq_bw / 2
        if self.mode_expansion is not None:
            if self.mode_expansion.freq == "all" and lower <= 0:
                raise ValueError(
                    f"monitor {self.name!r} with mode_expansion.freq='all' requires "
                    f"freq_center - freq_bw/2 > 0 Hz (got {lower} Hz)")
            if self.mode_expansion.freq == "center" and self.freq_n % 2 == 0:
                raise ValueError("center expansion requires an odd freq_n")
            if self.size.count(0) != 1:
                raise ValueError("mode expansion requires one plane with a single zero size")
            axis = "xyz"[self.size.index(0)]
            _check_section(self.mode_expansion.boundary, axis)
            _check_rotation(self.mode_expansion.rotate_axis, self.mode_expansion.rotate_angle, axis, "")
        if lower < 0:
            raise ValueError(
                f"freq_center - freq_bw/2 must be >= 0 "
                f"(got center={self.freq_center}, bw={self.freq_bw})")
        return self

    @model_validator(mode='after')
    def _mode_expansion_needs_all_fields(self):
        if self.mode_expansion is not None and self.field != 'all':
            raise ValueError(
                "freq.mode_expansion requires field='all' (the six Yee "
                "components are the projection input); got "
                f"field={self.field!r}")
        return self

class IndexMonSpec(_MonitorMixin):
    type: Literal["index"] = "index"

    field: str

    @field_validator("field", mode="after")
    @classmethod
    def _f(cls, v):
        if v not in _INDEX_FIELD_SET:
            raise ValueError(f"field {v!r} not in {_INDEX_FIELD_SET}")
        return v

MonitorSpec = Annotated[
    Union[TimeMonSpec, FreqMonSpec, IndexMonSpec],
    Field(discriminator="type"),
]

# ---------------------------------------------------------------------------
# Run and the top-level config
# ---------------------------------------------------------------------------

# run node: **the only time definition = domain.total_time** (SI
# seconds, gt=0 required, see DomainSpec) — the job advances until the
# mesh's time capacity; the step count is a post-build derived quantity
# (a read-only surface in summary/results). The run node itself keeps
# only service fields: n_gpu = optional cap (ge=1, le=MAX_GPU_PER_RUN
# (currently 8); cross-repo contract: how many cards to grant is
# decided by the gateway; does not fit → 422, no free cards → queue).

class RunSpec(_StrictModel):
    n_gpu: Optional[Annotated[int, Field(ge=1, le=MAX_GPU_PER_RUN)]] = None  # optional cap
    build: bool = False
    plan: bool = False

# ── 求解器选择面 ───────────────────────────────────────────────────
#
# `solver` 是**开放集合**而不是 Literal：求解器是插件，写死枚举等于每加一个
# 算法升一次协议版本。"声明了但本机没装"属**部署事实**，由使用方按能力集拒绝
# （内核 400 + available 清单），不归协议——协议只判形状。
#
# 图案只约束"像不像一个标识"（小写开头 + 小写/数字/下划线，≤32）：长度下限
# 之类是口味不是形状，不拦（DISCIPLINE §4 输入校验口径）。
_SOLVER_NAME = r"^[a-z][a-z0-9_]{0,31}$"

class ModelSpec(_StrictModel):
    '结构段（Q17 嵌套户型）：materials / geometry / attributes / parameters——全求解器共享的一份结构（= SDK 的 genie 本体 = 内核 GenSim 场景）。材料外键、属性外键/重名、重名守卫、参数名图案都随字段 搬进这里。'
    materials: list[MaterialSpec] = Field(default_factory=list)
    geometry: list[GeometrySpec] = Field(default_factory=list)
    attributes: Optional[list[AttributeSpec]] = None
    # Global parameters node: keys = identifiers
    # (^[A-Za-z_][A-Za-z0-9_]*$, <=64 chars), values = numbers or
    # expression strings referencing the other parameters (environment =
    # the other parameters, topologically evaluated at the top level;
    # the resolver lives in the SDK, genie.core.param).
    parameters: Optional[dict[str, Union[float, int, str]]] = None

    @field_validator("parameters", mode="after")
    @classmethod
    def _check_param_names(cls, v):
        if v is None:
            return v
        for k in v:
            if not valid_param_name(k):
                # The error wording reuses the same implementation as
                # expr.param_name_error (constructive single source, not
                # coincidental hand-copying). The sweep expander's
                # per-point validation still reaches this guard via
                # validate_resolved; do not delete.
                raise ValueError(param_name_error(k))
        return v

    @model_validator(mode="after")
    def _check(self):
        # Duplicate-material-name guard: the material name is the
        # identity referenced by geometry.material — a duplicate means
        # "the later shadows the earlier", and the first material
        # silently fails at solve time.
        _no_dups([m.name for m in self.materials],
                 "duplicate material names: {dups} — material names are "
                 "what geometry references; a duplicate silently shadows "
                 "the earlier definition (rename one of them)")
        seen = {}
        for i, g in enumerate(self.geometry):
            if g.name in seen:
                raise ValueError(
                    f"duplicate geometry name: {g.name!r} (objects "
                    f"{seen[g.name]} and {i}) — names identify objects in "
                    f"the tree/3D view and must be unique")
            seen[g.name] = i
        # Materials referenced by geometry must exist (build-time guard).
        known = {m.name for m in self.materials}
        for g in self.geometry:
            if g.material not in known:
                raise ValueError(
                    f"geometry references undefined material "
                    f"{g.material!r} (expected a name from materials[]: "
                    f"{sorted(known) if known else 'none defined'})")
        # Attributes are named objects referenced by geometry (same pattern
        # as materials): unique names, and every reference must resolve.
        anames = [a.name for a in (self.attributes or [])]
        _no_dups(anames,
                 "duplicate attribute names: {dups} — attribute names are "
                 "what geometry references; a duplicate silently shadows "
                 "the earlier definition (rename one of them)")
        known_attr = set(anames)
        for g in self.geometry:
            ref = g.attribute
            if ref is not None and ref not in known_attr:
                raise ValueError(
                    f"geometry references undefined attribute {ref!r} "
                    f"(expected a name from attributes[]: "
                    f"{sorted(known_attr) if known_attr else 'none defined'})")
        return self

def _axis_base(domain, a):
    segs = getattr(domain, f"{a}_spacing")
    if segs is not None:
        return ("table", segs)
    return ("uniform", getattr(domain, f"d{a}"))

def spacing_equal(a: float, b: float) -> bool:
    """Allow a few rounding steps from unit conversions at any length scale."""
    return math.isclose(a, b, rel_tol=4 * math.ulp(1.0), abs_tol=0.0)

def _no_coarser(who, a, d, base, rng, base_desc, hint=""):
    kind, bv = base
    if kind == "uniform":
        limit = bv
    else:
        covered = [s.d for s in bv if s.lo < rng[1] and rng[0] < s.hi]
        limit = min(covered) if covered else None
    if limit is None or d <= limit or spacing_equal(d, limit):
        return
    if kind == "uniform":
        what = (f"{base_desc} d{a}={limit:.6g} — a mesh refines its box, "
                f"it cannot coarsen it{hint}")
    else:
        what = (f"the finest covered base segment ({limit:.6g}) — a mesh "
                f"refines, it cannot coarsen any segment it covers")
    raise ValueError(f"{who}: d{a}={d:.6g} is coarser than {what}")

class _TimeDomainConfig(_StrictModel):
    """Shared 3D time-domain inputs. Each solver owns its discretization."""
    domain: DomainSpec
    mesh: list[MeshSpec] = Field(default_factory=list)
    source: list[SourceSpec] = Field(default_factory=list)
    monitor: list[MonitorSpec] = Field(default_factory=list)
    port: list[PortSpec] = Field(default_factory=list)

    def with_spacing_tables(self, tables):
        """Replace all base axes and validate local steps against the new grid."""
        data = self.model_dump()
        for a in "xyz":
            data["domain"][f"d{a}"] = None
            data["domain"][f"{a}_spacing"] = tables[a]
        return type(self).model_validate(data)

    @model_validator(mode="after")
    def _check(self):
        # Mesh names unique across the whole list (names are addresses —
        # fdtd.<name>; a duplicate would give the address two answers).
        _no_dups([m.name for m in self.mesh],
                 "duplicate mesh names: {dups} (mesh names must be unique "
                 "within the solver — they are addresses)")
        for m in self.mesh:
            for a in ("x", "y", "z"):
                d = getattr(m, f"d{a}")
                if d is not None:
                    _no_coarser(f"mesh {m.name!r}", a, d,
                                _axis_base(self.domain, a), m.axis_range(a),
                                "the domain base",
                                " (use factor or a spacing <= the base)")
        # Monitor names unique across the whole list (a cross-type
        # duplicate would give the reader two answers).
        _no_dups([m.name for m in self.monitor],
                 "duplicate monitor names: {dups} (monitor names must be "
                 "globally unique across all monitor types)")
        if self.port:
            _req(not self.source, "port excitation and ordinary sources are mutually exclusive")
            _req(all(m.name != "ports" for m in self.monitor),
                 "monitor name 'ports' is reserved for port results")
            _req(sum(p.excitation is not None for p in self.port) == 1,
                 "exactly one port must have an excitation")
            _no_dups([p.name for p in self.port], "duplicate port names: {dups}")
            taken = {m.name for m in (*self.monitor, *self.mesh)}
            for p in self.port:
                _req(p.name not in taken, f"port name {p.name!r} conflicts with a monitor or mesh")
        else:
            _req(self.source, "A time-domain solver requires at least one source or an excited port")
        # periodic/bloch must be paired on the same axis (mixing the two
        # on the same axis is legal — same translation-symmetry family).
        b = self.domain.boundary
        for f_lo, f_hi in (("x_min", "x_max"), ("y_min", "y_max"),
                           ("z_min", "z_max")):
            for a, other in ((f_lo, f_hi), (f_hi, f_lo)):
                if a in b and b[a].kind in ("periodic", "bloch"):
                    _req(other in b and b[other].kind in ("periodic", "bloch"),
                         f"boundary {a}={b[a].kind} must be paired with "
                         f"the opposite face {other} set to "
                         f"periodic/bloch (same-axis pairs only)")
        return self

class FdtdConfigSpec(_TimeDomainConfig):
    """Finite-difference time-domain solver on a Yee grid."""
    ppw: Optional[int] = Field(default=None, strict=True, gt=0,
                               description="Target cells per material wavelength for automatic meshing.")


class DgtdConfigSpec(_TimeDomainConfig):
    """Discontinuous Galerkin elements. Domain pitches refer to element sizes."""
    element: Literal["hex", "tet"]
    degree: int = Field(strict=True, ge=1, le=6)
    flux: Literal["upwind", "central"]
    precision: Literal["single", "double"]

    @model_validator(mode="after")
    def _order(self):
        _req(self.element != "tet" or self.degree <= 4,
             "tetrahedral DGTD degree must be between 1 and 4")
        return self


_TRANSVERSE = {"x": ("y", "z"), "y": ("x", "z"), "z": ("x", "y")}

class ModeDomainSpec(_StrictModel):
    'mode 包络段·域（Q18 拍②/③，2.0.1a3 断代；Q20 v2.1；Q30 2.0.1a17 基础网格自 ModeMeshSpec 搬入；Q31 a18 段表；2.0.6a1 放置词汇 v2）： 截面放置 + 两根**横截面真轴**的窗口（``center``+``size`` 槽对， 槽级 null = …'
    axis: Literal["x", "y", "z"]              # 传播轴（截面法向）
    position: float                           # 截面沿传播轴的位置 [m]
    # ── 放置词汇 v2（2.0.6a1）：center/size 槽对 = 横轴窗口；槽 null =
    # 该轴无窗口（coords 派生 / 整轴缺省）。半个真相（只给 center 槽或
    # 只给 size 槽）422；size 槽非 null 必须 > 0；传播轴槽禁（._check）。──
    center: Optional[OptVec3] = None
    size: Optional[OptVec3] = None
    dx: Optional[float] = Field(default=None, gt=0.0)
    dy: Optional[float] = Field(default=None, gt=0.0)
    dz: Optional[float] = Field(default=None, gt=0.0)
    x_coords: Optional[list[float]] = None
    y_coords: Optional[list[float]] = None
    z_coords: Optional[list[float]] = None
    x_spacing: Optional[list[SpacingSegmentSpec]] = None
    y_spacing: Optional[list[SpacingSegmentSpec]] = None
    z_spacing: Optional[list[SpacingSegmentSpec]] = None

    def window(self, a: str):
        '横轴窗口 → (lo, hi) | None（槽 null = 无窗口）。'
        i = "xyz".index(a)
        c = self.center[i] if self.center is not None else None
        s = self.size[i] if self.size is not None else None
        if c is None and s is None:
            return None
        return (c - s / 2.0, c + s / 2.0)

    def _axis_mesh(self, a: str):
        if getattr(self, f"d{a}") is not None:
            return ("uniform", getattr(self, f"d{a}"))
        if getattr(self, f"{a}_coords") is not None:
            return ("coords", getattr(self, f"{a}_coords"))
        if getattr(self, f"{a}_spacing") is not None:
            return ("table", getattr(self, f"{a}_spacing"))
        return None

    @model_validator(mode="after")
    def _check(self):
        # 放置词汇 v2（2.0.6a1）：槽对联合校验（成对 + size > 0）。
        _window_pair_check(self.center, self.size)
        t1, t2 = _TRANSVERSE[self.axis]
        for a in ("x", "y", "z"):
            i = "xyz".index(a)
            if a == self.axis and (
                    (self.center is not None
                     and self.center[i] is not None)
                    or (self.size is not None
                        and self.size[i] is not None)
                    or self._axis_mesh(a) is not None):
                raise ValueError(
                    f"domain.center/{a} / domain.size/{a} / d{a} / "
                    f"{a}_coords / {a}_spacing: axis {a!r} is the "
                    f"propagation axis — a mode cross-section has no "
                    f"extent or grid along it (give the two transverse "
                    f"axes {t1}/{t2})")
            d = getattr(self, f"d{a}")
            c = getattr(self, f"{a}_coords")
            s = getattr(self, f"{a}_spacing")
            if sum(x is not None for x in (d, c, s)) > 1:
                raise ValueError(
                    f"domain: axis {a!r} has more than one of d{a} / "
                    f"{a}_coords / {a}_spacing — spacing, coordinates and "
                    f"a spacing table are two truths for one grid, give "
                    f"exactly one")
            if c is not None:
                if len(c) < 2:
                    raise ValueError(
                        f"domain.{a}_coords needs >= 2 points, got "
                        f"{len(c)}")
                if any(c[i + 1] <= c[i] for i in range(len(c) - 1)):
                    raise ValueError(
                        f"domain.{a}_coords must be strictly increasing")
        return self

class ModeMeshSpec(_StrictModel, _NamedMesh):
    'mode mesh = **带名 2D 加密区对象**（Q30 对称迁移，2.0.1a17 断代）： 两根横轴的 box 窗口（2.0.6a1 起与其他放置对象同一 center+size 词汇， 槽级 null = 该轴无窗口）+ 每轴间距定义——**每轴二选一**（factor 或绝对值 <= …'
    center: Optional[OptVec3] = None
    size: Optional[OptVec3] = None

    def window(self, a: str):
        '横轴窗口 → (lo, hi) | None（槽 null = 无窗口）。'
        i = "xyz".index(a)
        c = self.center[i] if self.center is not None else None
        s = self.size[i] if self.size is not None else None
        if c is None and s is None:
            return None
        return (c - s / 2.0, c + s / 2.0)

    @model_validator(mode="after")
    def _check(self):
        # 放置词汇 v2（2.0.6a1）：槽对联合校验（成对 + size > 0）。
        _window_pair_check(self.center, self.size)
        _check_factor_or_d(self)
        return self

def _wavelength_ok(v):
    'Shared wavelength-list guard (mode / rcwa): finite, positive, strictly ascending.'
    vals = v if isinstance(v, list) else [v]
    if not vals:
        raise ValueError(
            "wavelength: empty list — give at least one wavelength "
            "(or a single float)")
    for w in vals:
        if isinstance(w, bool) or not (
                isinstance(w, (int, float)) and math.isfinite(w)
                and w > 0.0):
            raise ValueError(
                f"wavelength: every wavelength must be a finite "
                f"positive number [m], got {w!r}")
    if any(vals[i] >= vals[i + 1] for i in range(len(vals) - 1)):
        raise ValueError(
            "wavelength: list must be strictly ascending (duplicates "
            "and unsorted input are rejected — sort before sending)")
    return v

class ModeConfigSpec(_StrictModel):
    'mode 包络段 v2（Q18，2.0.1a3 断代；Q30 2.0.1a17 mesh 对象化）： ``domain / mesh / boundary`` 三段 + 顶层 ``wavelength / n_modes``。'
    domain: ModeDomainSpec
    mesh: list[ModeMeshSpec] = Field(default_factory=list)
    boundary: dict[str, BoundarySpec]
    wavelength: Union[float, list[float]]
    n_modes: int = Field(ge=1)
    n_ref: Optional[float] = Field(default=None, gt=0.0)
    rotate_axis: Optional[str] = None
    rotate_angle: float
    rotate_radius: float

    _check_wavelength = field_validator("wavelength", mode="after")(
        _wavelength_ok)

    @model_validator(mode="after")
    def _check(self):
        # 组合层守卫（单段物化没有对方判据的，都住这里）。
        ax = self.domain.axis
        t1, t2 = _TRANSVERSE[ax]
        for a in (t1, t2):
            rng = self.domain.window(a)
            coords = getattr(self.domain, f"{a}_coords")
            _req(rng is None or coords is None,
                 f"domain.center/size {a} and domain.{a}_coords are two "
                 f"truths for one axis window — give exactly one "
                 f"(coords imply the extent)")
            _req(rng is not None or coords is not None,
                 f"domain window on axis {a!r} is required unless "
                 f"domain.{a}_coords is given (axis={ax!r} → transverse "
                 f"axes {t1}/{t2})")
            # 段表轴：无缝覆盖窗口（窗口必在上面已判非 None）。
            segs = getattr(self.domain, f"{a}_spacing")
            if segs is not None:
                _check_spacing(a, segs, rng)
            _req(self.domain._axis_mesh(a) is not None,
                 f"domain: axis {a!r} needs d{a} or {a}_coords or {a}_spacing")
        _no_dups([z.name for z in self.mesh],
                 "duplicate mesh names: {dups} (mesh names must be unique "
                 "within the solver — they are addresses)")
        for zi, z in enumerate(self.mesh):
            who = f"mesh[{zi}] ({z.name!r})"
            for a in ("x", "y", "z"):
                rng = z.window(a)
                d = getattr(z, f"d{a}")
                if a == ax:
                    _req(rng is None and d is None
                         and getattr(z, f"factor_{a}") is None,
                         f"{who}: axis {a!r} is the propagation axis — a "
                         f"mode cross-section is not meshed along it "
                         f"(transverse axes: {t1}/{t2})")
                    continue
                _req(rng is not None,
                     f"{who}: the {a!r} window (center+size) is required "
                     f"— a mesh is a box on the two transverse axes "
                     f"(factor=1 marks an axis that is not refined)")
                _req(getattr(self.domain, f"{a}_coords") is None,
                     f"{who}: the {a!r} window and domain.{a}_coords are "
                     f"two truths for one axis grid — coords carry the "
                     f"whole axis, a mesh cannot apply on top")
                if d is not None:
                    base = self.domain._axis_mesh(a)
                    _no_coarser(who, a, d, base, rng, "the base")
        _check_rotation(self.rotate_axis, self.rotate_angle, ax,
                        f"（{t1!r} 或 {t2!r}）")
        _check_section(self.boundary, ax)
        return self

# ---------------------------------------------------------------------------
# Periodic solver envelopes
# ---------------------------------------------------------------------------

class RcwaDomainSpec(_StrictModel):
    'rcwa 包络段·域 = **周期单胞**（v1 沿 z 堆叠，站长拍 2026-12-18）：两条面内基矢 ``l1`` / ``l2``（SI，任意夹角）+ ``center``（单胞中心的 xy，默认 0；z 恒 0）。单胞 = 以 center 为心的平行四边形，四角 = center ± l1/2 ± l2/2。没有 ``size``——周期结构的尺寸就是两条基矢。'
    center: Vec3 = (0.0, 0.0, 0.0)
    l1: tuple[float, float]
    l2: tuple[float, float]

    def area(self) -> float:
        'Cell area |l1 × l2| [m²].'
        return abs(self.l1[0] * self.l2[1] - self.l1[1] * self.l2[0])

    @model_validator(mode="after")
    def _check(self):
        _req(self.center[2] == 0.0,
             f"domain.center z must be 0 — the periodic solver stacks layers along "
             f"z, the unit cell lies in the xy plane (got {self.center[2]!r})")
        for name in ("l1", "l2"):
            v = getattr(self, name)
            _req(v[0] != 0.0 or v[1] != 0.0,
                 f"domain.{name} must be a non-zero lattice vector")
        _req(self.area() > 0.0,
             "domain.l1 and domain.l2 are collinear (|l1 × l2| = 0) — "
             "two parallel vectors do not span a unit cell")
        return self

def _periodic_axis_input(value):
    """Reject bool before coercion to float, also when editing a numeric slot."""
    values = value if isinstance(value, (list, tuple)) else (value,)
    if any(isinstance(x, bool) for x in values):
        raise ValueError("Periodic solver axes require numeric values")
    return value


class _PeriodicConfig(_StrictModel):
    domain: RcwaDomainSpec
    z_cuts: list[float] = Field(min_length=2)
    n: Optional[int] = Field(default=None, ge=1)
    n1: Optional[int] = Field(default=None, ge=0)
    n2: Optional[int] = Field(default=None, ge=0)

    @field_validator("n", "n1", "n2", mode="before")
    @classmethod
    def _order(cls, value):
        if isinstance(value, bool):
            raise ValueError("Periodic truncation orders must be integers")
        return value

    @model_validator(mode="after")
    def _truncation(self):
        if self.n is None:
            _req(self.n1 is not None and self.n2 is not None,
                 "Periodic truncation requires n or both n1 and n2")
        else:
            _req(self.n1 is None and self.n2 is None,
                 "Periodic truncation cannot combine n with n1 or n2")
        return self

    @field_validator("z_cuts", mode="after")
    @classmethod
    def _check_z_cuts(cls, v):
        if any(v[i] >= v[i + 1] for i in range(len(v) - 1)):
            raise ValueError(
                "z_cuts must be strictly ascending — every entry is a "
                "layer boundary; duplicates and unsorted input are "
                "rejected (sort before sending)")
        return v


class RcwaConfigSpec(_PeriodicConfig):
    """Periodic cell evaluated at each z interval midpoint.

    The first and last cuts are the bottom and top reference planes.
    The solver infers each exterior medium from the adjacent geometry on
    the outward side of that plane. Unoccupied space is vacuum.
    All combinations of wavelength, incidence_theta and incidence_phi
    carry both input polarizations. Angles are in degrees from the normal
    and from +x, respectively.
    The SDK supplies explicit cuts and either a circular order n (radius
    2πn/√cell_area) or integer limits n1, n2 along the two reciprocal axes.
    """
    wavelength: Union[float, list[float]]
    incidence_theta: Union[float, list[float]]
    incidence_phi: Union[float, list[float]]

    _axis_input = field_validator("wavelength", "incidence_theta", "incidence_phi",
                                  mode="before")(_periodic_axis_input)

    @field_validator("incidence_theta", "incidence_phi")
    @classmethod
    def _angle_axis(cls, value, info):
        values = value if isinstance(value, list) else [value]
        if not values:
            raise ValueError(f"{info.field_name} requires at least one angle in degrees")
        if info.field_name == "incidence_theta" and any(not 0. <= t < 90. for t in values):
            raise ValueError("incidence_theta must be in [0, 90) degrees")
        return value

    _check_wavelength = field_validator("wavelength", mode="after")(
        _wavelength_ok)


class EigenConfigSpec(_PeriodicConfig):
    """Open slab, paired lab-frame wavevectors in rad/m, f = frequency − i decay in Hz."""
    kx: Union[float, list[float]]
    ky: Union[float, list[float]]
    frequency_range: Range2
    decay_range: Range2
    integration_points: int = Field(strict=True, ge=32)

    @field_validator("kx", "ky", "frequency_range", "decay_range", mode="before")
    @classmethod
    def _numbers(cls, value, info):
        values = value if isinstance(value, (list, tuple)) else (value,)
        _periodic_axis_input(value)
        if not values or any(isinstance(v, str) for v in values):
            raise ValueError(f"{info.field_name} requires real numeric values")
        return value

    _interval = field_validator("frequency_range", "decay_range")(_check_range)

    @model_validator(mode="after")
    def _path(self):
        _req(self.frequency_range[0] > 0, "frequency_range must be positive (Hz)")
        if isinstance(self.kx, list) and isinstance(self.ky, list):
            _req(len(self.kx) == len(self.ky), "kx and ky arrays must have equal lengths")
        return self


#: 求解器名 → 包络段形状（协议给**认识的**求解器定形状；开放集合语义
#: 不变——未列名的求解器其 config 只要求是 dict，"装没装 / 形状对不对"
#: 是部署事实，归内核能力表拒绝）。
_CONFIG_OF = {"fdtd": FdtdConfigSpec, "dgtd": DgtdConfigSpec, "mode": ModeConfigSpec,
              "rcwa": RcwaConfigSpec, "eigen": EigenConfigSpec}

class SimConfig(_StrictModel):
    '嵌套户型（Q17，2.0.1a1 断代）：结构一段 + 求解器选择面 + 该 求解器的包络段 + 顶层 run。b8 及以前的平铺载荷（domain/materials/ … 挂顶层）一律 422——那是 fdtd 冒充模型的形状。'
    model: ModelSpec
    solver: str = Field(pattern=_SOLVER_NAME)
    # 包络段：dict 进、按 solver 分派验证后物化为对应 Spec 实例
    # （认识谁验谁；未列名求解者原样透传——形状归部署侧能力表）。
    config: Optional[Union[FdtdConfigSpec, DgtdConfigSpec, ModeConfigSpec, RcwaConfigSpec,
                            EigenConfigSpec, dict]] = None
    run: RunSpec = Field(default_factory=RunSpec)

    @model_validator(mode="after")
    def _check(self):
        # ── 单求解器路：config 必在、按 solver 分派验证并物化 ────
        solver = self.solver
        if self.config is None:
            raise ValueError(
                f"config is required — the {solver!r} solver's envelope "
                f"(domain/mesh/source/monitor for fdtd) belongs under "
                f"'config', not at the top level (2.0.1a1 nested house)")
        spec = _CONFIG_OF.get(solver)
        if spec is not None and not isinstance(self.config, spec):
            object.__setattr__(self, "config", spec.model_validate(
                self.config if isinstance(self.config, dict)
                else self.config.model_dump(), context={"plan": self.run.plan}))
        if self.run.build and solver not in ("fdtd", "dgtd"):
            raise ValueError(
                f"run.build is a time-domain preview mode — {solver!r} has "
                f"no build preview; submit it as a normal {solver} job")
        if self.run.plan and solver not in ("fdtd", "dgtd"):
            raise ValueError(
                f"run.plan is a time-domain kernel planner mode — the "
                f"{solver} planner copy is not migrated yet (LEDGER L-62)")
        if self.run.plan and solver == "fdtd" and self.config.ppw is None:
            raise ValueError("config.ppw is required for automatic FDTD meshing")
        return self
