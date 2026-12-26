'genie.core.results — the single canonical path for reading results (h5 → objects).'
from __future__ import annotations

import json
import shutil
import tempfile
from dataclasses import dataclass
from typing import Any

import h5py
import numpy as np

from .. import archive
from .dataset import (H5_FORMAT_PREFIX, Dataset, _DataBase,
                      axes_of, dataset_h5_bytes, make_dataset, to_dataset)
from .rcwa import RcwaDomain, RcwaOrder, RcwaPolarizedSide, RcwaResult, RcwaSide, read_rcwa
from .eigen import EigenResult, EigenSweep, read_eigen
from .view import dataset_view

__all__ = ["H5_FORMAT_PREFIX", "SimData", "TimeResult", "FreqResult",
           "IndexResult", "ModeResult", "ModeExpansionResult", "PortResult", "Dataset",
           "RcwaDomain", "RcwaOrder", "RcwaPolarizedSide", "RcwaResult", "RcwaSide", "read_rcwa",
           "EigenResult", "EigenSweep", "read_eigen",
           "make_dataset", "dataset_h5_bytes", "to_dataset", "axes_of",
           "dataset_view", "read_dataset_bytes",
           "read_dataset",
           "ensure_supported_format", "read_monitor", "read_modes",
           "read_expansion", "read_port", "modes_manifest", "open_result", "open_member"]

#: Positional axis dataset names (these keys are axes; field keys are never read as axes).
_AXES = ("x", "y", "z")

#: Domain letter → word (for error wording; parsing keys keep the kernel's f/t/i).
_DOMAIN_WORDS = {"t": "time", "f": "freq", "i": "index", "a": "analysis"}

def _decode_str(v) -> str:
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace")
    return str(v)

def _attr_json(raw, default, *, falsy_is_empty=False):
    # manifests count a falsy value as absent (the ambiguous-array ValueError
    # included, since the test sits inside the try); units / digest parse
    # whatever is not None and let json raise on non-text values
    if raw is None:
        return default
    raw = _decode_str(raw) if isinstance(raw, (bytes, np.bytes_)) else raw
    try:
        if falsy_is_empty and not raw:
            return default
        return json.loads(raw)
    except ValueError:
        return default

def _attr_dict(raw, default, *, falsy_is_empty=False) -> dict:
    parsed = _attr_json(raw, default, falsy_is_empty=falsy_is_empty)
    return parsed if isinstance(parsed, dict) else default

def ensure_supported_format(h5) -> None:
    'Root attrs ``format`` prefix guard: a bad prefix / missing attrs is reported loudly, never guessed.'
    fmt = _decode_str(h5.attrs.get("format", ""))
    if not fmt.startswith(H5_FORMAT_PREFIX):
        raise RuntimeError(
            f"result file format not recognized: {fmt!r} (expected "
            f"prefix {H5_FORMAT_PREFIX!r}) — the file is either not a "
            f"GENIE result h5 or from an incompatible format family")

def monitors_manifest(h5) -> dict:
    'Root attrs ``monitors`` → ``{name: meta}`` (source of truth for shape; a bad manifest does not block data retrieval — shape falls back to guessing from axis …'
    parsed = _attr_json(h5.attrs.get("monitors"), [], falsy_is_empty=True)
    if isinstance(parsed, list):
        return {m.get("name"): m for m in parsed if isinstance(m, dict)}
    return {}

def modes_manifest(h5) -> dict:
    'Root attrs ``modes`` → dict（Q18 拍①：模式列表的正源—— ``n / wavelength / sorted_by / 两轴名``；排序/模式识别口径归内核 M1， 锁在 manifest，不进 wire）。坏 JSON / 缺 attrs → {}（数据面照读， 同 monitors …'
    return _attr_dict(h5.attrs.get("modes"), {}, falsy_is_empty=True)

def _domain_of(group) -> str:
    return _decode_str(group.attrs.get("domain", ""))

def _shape_label(axes: dict, shape_hint) -> str:
    if shape_hint in ("point", "line", "surface", "volume"):
        return shape_hint
    n = sum(1 for ax in _AXES if ax in axes and np.size(axes[ax]) > 1)
    return ("point", "line", "surface", "volume")[n]

def _n_positions(fields: dict) -> int:
    pos = 1
    for v in fields.values():
        if getattr(v, "ndim", 0) > 1:
            pos = max(pos, int(np.prod(v.shape[1:])))
    return pos

def _init_monitor(res, name, fields, ax, shape_hint, dims, units) -> None:
    res.name = name
    res.fields = fields
    res.shape = shape_hint
    if ax is not None:
        res.x, res.y, res.z = ax.get("x"), ax.get("y"), ax.get("z")
        res.shape = _shape_label(
            {k: v for k, v in ax.items() if v is not None}, shape_hint)
    res.dims = dict(dims or {})
    res.units = dict(units or {})

# ── the three Result classes (return shapes of f.get_*; pure data containers, zero computation)────────────────

class TimeResult(_DataBase):
    """The ``.time`` axis gives electric step times in seconds.

    Use ``axes_of(result, comp)['time']`` for each component's sample times.
    FDTD magnetic fields precede the reference by half a solver step.
    DGTD samples both fields at the reference time.
    """
    def __init__(self, name: str, time: np.ndarray, fields: dict,
                 shape_hint=None, dims=None, coords=None, units=None,
                 **ax: Any):
        self.time = time
        self.n_samples = int(np.size(time))
        self.n_positions = _n_positions(fields)
        self._coords = dict(coords or {})
        _init_monitor(self, name, fields, ax, shape_hint, dims, units)

    def coords(self, comp: str) -> dict:
        '该分量自己的精确采样坐标 {轴: 值}（无 = {}）。'
        return dict(self._coords.get(comp) or {})

def _mask_rows(values, valid):
    """Give each result its own writable mask over the frequency axis."""
    mask = ~valid
    if values.ndim == 2:
        mask = np.broadcast_to(mask[:, None], values.shape).copy()
    return np.ma.array(values, mask=mask)


def _read_plane(group, nf):
    """Load an optional plane spectrum while the H5 file is open."""
    if "plane" not in group:
        return {}
    p = group["plane"]
    error = f"invalid plane spectrum for {group.name!r}"
    if not isinstance(p, h5py.Group):
        raise ValueError(error)
    attrs = dict(p.attrs)
    kind = attrs.get("source_kind")
    if (kind not in ("face", "multiple", "radiation", "port", "none")
            or attrs.get("flux_unit") != "J/Hz"
            or attrs.get("plane_axis") not in (0, 1, 2)
            or "plane_position" not in attrs):
        raise ValueError(f"{error}: missing or inconsistent metadata")
    ratios = {"source_flux", "transmission", "valid"}
    expected = ratios if kind == "face" else set()
    if "flux" not in p or (ratios.intersection(p) != expected):
        raise ValueError(f"{error}: inconsistent datasets for source kind {kind!r}")
    data = {}
    for key in expected | {"flux"}:
        ds = p[key]
        if (not isinstance(ds, h5py.Dataset) or ds.shape != (nf,)
                or ds.dtype.kind != ("b" if key == "valid" else "f")):
            raise ValueError(f"{error}: check the frequency axis and dtype of {key!r}")
        data[key] = ds[()]
    if kind == "face":
        data["transmission"] = _mask_rows(data["transmission"], data["valid"])
    data["plane_attrs"] = attrs
    return data


class FreqResult(_DataBase):
    """Native Yee DFT samples and, where recorded, a signed plane spectrum."""
    def __init__(self, name: str, freqs: np.ndarray, fields: dict,
                 shape_hint=None, dims=None, coords=None, units=None,
                 plane=None, **ax: Any):
        self._plane = plane
        self.freqs = freqs
        self.n_freqs = int(np.size(freqs))
        self.n_positions = _n_positions(fields)
        self._coords = dict(coords or {})
        _init_monitor(self, name, fields, ax, shape_hint, dims, units)

    def coords(self, comp: str) -> dict:
        '该分量自己的精确采样坐标 {轴: 值}（无 = {}）。'
        return dict(self._coords.get(comp) or {})

    def _plane_member(self, key):
        if not self._plane:
            raise ValueError(
                f"monitor {self.name!r} has no plane spectrum in this result. "
                "Record a frequency plane with all tangential E and H components "
                "and both neighboring E layers available, then rerun.")
        if key not in self._plane:
            raise ValueError(
                f"{key} needs a single plane-wave, Gaussian or mode source. "
                "Use flux for the signed net spectrum.")
        return self._plane[key]

    @property
    def plane_attrs(self):
        return self._plane_member("plane_attrs")

    @property
    def flux(self):
        return self._plane_member("flux")

    @property
    def source_flux(self):
        return self._plane_member("source_flux")

    @property
    def transmission(self):
        return self._plane_member("transmission")

    @property
    def valid(self):
        return self._plane_member("valid")


class IndexResult(_DataBase):
    """Index point clouds with one (x, y, z) position per recorded value."""

    def __init__(self, name: str, fields: dict, *, shape_hint, dims, coords, units):
        error = f"index monitor {name!r} needs per-field Yee coordinates"
        if (not fields or not fields.keys() <= {"eps", "mu"}
                or fields.keys() != dims.keys() or fields.keys() != coords.keys()):
            raise ValueError(f"{error}. Please rerun the job.")
        for key, values in fields.items():
            cloud = coords[key]
            if (dims[key] != ["cell"] or values.ndim != 1
                    or set(cloud) != set(_AXES)
                    or any(a.shape != values.shape for a in cloud.values())):
                raise ValueError(
                    f"{error}. Expected one x, y, z per {key} value. Please rerun the job.")
        _init_monitor(self, name, fields, None, shape_hint, dims, units)
        self._coords = coords
        self.eps = fields.get("eps")
        self.mu = fields.get("mu")

    def coords(self, comp: str) -> dict:
        """Return per-sample x, y, z in metres for a recorded quantity."""
        if comp not in self._coords:
            raise ValueError(f"index monitor {self.name!r} did not record {comp!r}")
        return dict(self._coords[comp])


class _ModeView(_DataBase):
    def __init__(self, neff, fields: dict) -> None:
        self.neff = neff
        self.fields = fields

    def __repr__(self):
        inner = ", ".join(
            f"{k}: {v.shape}" + (" complex" if np.iscomplexobj(v) else "")
            for k, v in self.fields.items())
        return f"<ModeView neff={self.neff}: {inner or '(empty)'}>"

#: 模分类阈值（只标注、不过滤）：|Im(neff)| < 它 = 实模（guided）。
#: 虚部是物理结果（材料有耗 / 辐射泄漏），分类只帮助判读，不删任何模。
GUIDED_IM_TOL = 1e-6

class ModePlane:
    'mode 结果的一张面（h5 /2：``cross-section`` / ``delivery`` 同构载荷）： ``.fields`` {分量: (n, Nv+1, Nh+1)}、``.edges`` {"h"/"v": (N+1,)}（**完整 边**，非格心）、``.frame_origin (3,)`` / …'
    def __init__(self, fields: dict, edges: dict,
                 frame_origin, frame_R) -> None:
        self.fields = fields
        self.edges = edges
        self.frame_origin = frame_origin
        self.frame_R = frame_R

    @property
    def centers(self) -> dict:
        return {k: 0.5 * (v[:-1] + v[1:]) for k, v in self.edges.items()}

    def __repr__(self):
        inner = ", ".join(f"{k}: {v.shape}" for k, v in self.fields.items())
        return f"<ModePlane {inner or '(empty)'}>"

class ModeResult(_DataBase):
    '一个波长的模列表（ModeSweepResult 的元素）：``.neff (n,)``、 ``.fields`` {分量: (n, N1, N2)}（**交付面单位功率**归一，绝对尺度归 注入侧幅度）、``.coords`` {轴: (N,)}`` …'
    def __init__(self, neff: np.ndarray, fields: dict, coords: dict,
                 wavelength=None, sorted_by=None, delivery=None,
                 cross_section=None) -> None:
        self.neff = neff
        self.fields = fields
        self.coords = coords
        self.wavelength = wavelength
        self.sorted_by = sorted_by
        self.n_modes = int(np.size(neff))
        self.delivery = delivery
        self.cross_section = cross_section

    @property
    def modes(self) -> list[_ModeView]:
        return [_ModeView(self.neff[i],
                          {k: v[i] for k, v in self.fields.items()})
                for i in range(self.n_modes)]

    @property
    def kinds(self) -> list[str]:
        '逐模分类标签（只标注，不删模）：``"guided"`` = |Im(neff)| < ``GUIDED_IM_TOL``（实模）；``"lossy_leaky"`` = 其余（材料有耗或 辐射泄漏——虚部是物理结果，不是噪声）。'
        return ["guided" if abs(complex(x).imag) < GUIDED_IM_TOL
                else "lossy_leaky" for x in self.neff]

    def __repr__(self):
        inner = ", ".join(
            f"{k}: {v.shape}" + (" complex" if np.iscomplexobj(v) else "")
            for k, v in self.fields.items())
        return (f"<ModeResult n={self.n_modes} "
                f"wavelength={self.wavelength!r}: {inner or '(empty)'}>")

# ── h5 → object parsing (single canonical path)──────────────────────────────────

#: domain letter → (result class, its shared axis dataset)
_AXIS_RESULT = {"t": (TimeResult, "time"), "f": (FreqResult, "freqs")}

def _comp_axes(grp) -> dict:
    axes_grp = grp.get("axes")
    if not isinstance(axes_grp, h5py.Group):
        return {}
    return {str(comp): {ax: np.asarray(axes_grp[comp][ax][()])
                         for ax in axes_grp[comp].keys()}
            for comp in axes_grp.keys()}

def read_monitor(h5, domain: str, name: str | None = None):
    'Pick the monitor group by domain → Result object (``domain ∈ {"t","f","i"}``).'
    word = _DOMAIN_WORDS.get(domain, domain)
    ensure_supported_format(h5)
    cands = [k for k in h5.keys() if _domain_of(h5[k]) == domain]
    if name is None:
        if not cands:
            raise RuntimeError(
                f"no {word} monitor in this result h5 "
                f"(monitors: {', '.join(h5.keys()) or 'none'})")
        if len(cands) > 1:
            raise RuntimeError(
                f"multiple {word} monitors present "
                f"({', '.join(cands)}) — pass name explicitly")
        name = cands[0]
    elif name not in cands:
        raise RuntimeError(
            f"{word} monitor {name!r} not found; available {word} "
            f"monitors: {', '.join(cands) or 'none'}")

    grp = h5[name]
    man = monitors_manifest(h5).get(name, {})
    if "dims" not in man:
        raise RuntimeError(
            f"{word} monitor {name!r} carries no dims — the "
            f"genie-results-h5/1 flattened layout is not back-read by "
            f"design (L-79, 2026-12-03); rerun the job to regenerate it "
            f"in /3 (fields carry true dimensions and per-component axes)")

    shared: dict = {}
    fields: dict = {}
    for key in grp.keys():                       # datasets: shared axes + fields
        obj = grp[key]
        if isinstance(obj, h5py.Group):          # axes/<comp>/… handled below
            continue
        if key in ("time", "freqs"):
            shared[key] = np.asarray(obj[()])
        else:
            fields[key] = np.asarray(obj[()])
    comp_axes = _comp_axes(grp)
    units = _attr_dict(grp.attrs.get("units"), {})
    dims_map = dict(man.get("dims") or {})
    hint = man.get("shape")
    if domain == "i":
        return IndexResult(name, fields, shape_hint=hint, dims=dims_map,
                           coords=comp_axes, units=units)
    # Time and frequency monitors retain the first component's nominal axes.
    nominal: dict = {}
    for comp_axes_first in comp_axes.values():
        for ax in ("x", "y", "z"):
            v = comp_axes_first.get(ax)
            if v is not None:
                nominal[ax] = v
        break
    cls, axis = _AXIS_RESULT[domain]
    if axis not in shared:
        raise RuntimeError(
            f"{word} monitor {name!r} has no {axis!r} axis dataset")
    kwargs = dict(shape_hint=hint, dims=dims_map, coords=comp_axes,
                  units=units, **nominal)
    if domain == "f":
        kwargs["plane"] = _read_plane(grp, shared[axis].size)
    return cls(name, shared[axis], fields, **kwargs)

def read_dataset(h5, name: str | None = None) -> Dataset:
    'analysis 输出件 → ``Dataset``（**同一份 /3 布局**，组 domain = ``a``）。'
    ensure_supported_format(h5)
    groups = [k for k in h5.keys() if isinstance(h5[k], h5py.Group)]
    if name is not None and name in groups:
        groups = [name]
    if len(groups) != 1:
        raise RuntimeError(
            f"analysis result must carry exactly one output group, found "
            f"{len(groups)} ({', '.join(groups) or 'none'})")
    group = groups[0]
    man = monitors_manifest(h5).get(group, {})
    if "dims" not in man:
        raise RuntimeError(
            f"analysis output {group!r} carries no dims — old or foreign "
            f"file; re-run the recipe to regenerate it in "
            f"genie-results-h5/3")
    grp = h5[group]
    fields: dict = {}
    for key in grp.keys():
        obj = grp[key]
        if isinstance(obj, h5py.Group):          # axes/<field>/… handled below
            continue
        fields[key] = np.asarray(obj[()])
    dims_map = {k: list(v) for k, v in (man.get("dims") or {}).items()}
    comp_axes = _comp_axes(grp)
    units = _attr_dict(grp.attrs.get("units"), {})
    labels = _attr_dict(grp.attrs.get("labels"), {})
    return Dataset(fields, dims_map, comp_axes, units, name=str(group), labels=labels)

def read_dataset_bytes(blob: bytes, name: str | None = None) -> Dataset:
    "One analysis member's **raw bytes** → ``Dataset`` (the same /3 parser; the sweep reads point documents with this)."
    import io
    with h5py.File(io.BytesIO(blob), "r") as h5:
        return read_dataset(h5, name)

def _read_plane_group(g) -> "ModePlane":
    fields: dict = {}
    edges: dict = {}
    frame_origin = frame_R = None
    for key in g.keys():
        arr = np.asarray(g[key][()])
        if key == "edges_h":
            edges["h"] = arr
        elif key == "edges_v":
            edges["v"] = arr
        elif key == "frame_origin":
            frame_origin = arr
        elif key == "frame_R":
            frame_R = arr
        else:
            fields[key] = arr
    if not edges:
        raise RuntimeError(
            f"mode plane group {g.name!r} has no edges datasets — a /2 "
            f"plane carries edges_h/edges_v + frame + field components")
    return ModePlane(fields, edges, frame_origin, frame_R)

def read_modes(h5) -> ModeSweepResult:
    'mode 结果 → ``ModeSweepResult``（唯一读法：**λ 是组，不是形态**）。'
    ensure_supported_format(h5)
    if "modes" not in h5.keys():
        raise RuntimeError(
            f"no 'modes' group in this result h5 (groups: "
            f"{', '.join(h5.keys()) or 'none'}) — mode results carry an "
            f"eigenmode list, not monitors")
    man = modes_manifest(h5)
    root = h5["modes"]
    groups = [root[k] for k in root.keys()]
    if not groups:
        raise RuntimeError(
            "modes group is empty — mode results carry one 'lam_###' "
            "subgroup per wavelength (a single-λ result is the same shape "
            "with one subgroup)")
    missing = [g.name for g in groups if "wavelength" not in g.attrs]
    if missing:
        raise RuntimeError(
            f"modes subgroup(s) {missing} carry no 'wavelength' attr — the "
            f"wavelength lives on the group (one subgroup per wavelength)")
    groups.sort(key=lambda g: float(g.attrs["wavelength"]))
    axes = man.get("axes") or ["h", "v"]
    results = []
    for g in groups:
        if "delivery" not in g.keys():
            raise RuntimeError(
                f"modes subgroup {g.name!r} has no 'delivery' plane — mode "
                f"results are the two-plane layout (genie-results-h5/2, "
                f"2.0.1a10+); pre-a10 archives are not back-read by "
                f"design (no compatibility shim) — rerun the job")
        if "cross-section" not in g.keys():
            raise RuntimeError(
                f"modes subgroup {g.name!r} has 'delivery' but no "
                f"'cross-section' — a /2 group carries both planes")
        if "neff" not in g.keys():
            raise RuntimeError("modes group has no 'neff' dataset")
        delivery = _read_plane_group(g["delivery"])
        cross = _read_plane_group(g["cross-section"])
        centers = delivery.centers
        coords = {axes[0]: centers["h"], axes[1]: centers["v"]}
        results.append(ModeResult(
            np.asarray(g["neff"][()]), delivery.fields, coords,
            wavelength=float(g.attrs["wavelength"]),
            sorted_by=man.get("sorted_by"),
            delivery=delivery, cross_section=cross))
    return ModeSweepResult([r.wavelength for r in results], results,
                           man.get("sorted_by"))

class ModeSweepResult:
    'mode 结果容器：``wavelengths``（升序）+ 每 λ 一枚 ModeResult （**ragged 如实**——死支消失、新支排组末尾，各组 n 可不同）。单 λ 结果 = 只含一个元素的同一个容器——没有"单 λ 结果类"。'
    def __init__(self, wavelengths, results, sorted_by=None) -> None:
        self.wavelengths = [float(w) for w in wavelengths]
        self.results = list(results)
        self.sorted_by = sorted_by

    @property
    def n_lambdas(self) -> int:
        return len(self.wavelengths)

    def __len__(self) -> int:
        return len(self.results)

    def __iter__(self):
        return iter(self.results)

    def __getitem__(self, i: int) -> ModeResult:
        return self.results[i]

    def __repr__(self) -> str:
        ns = [r.n_modes for r in self.results]
        return (f"<ModeSweepResult n_lambdas={self.n_lambdas} "
                f"modes_per_lambda={ns} sorted_by={self.sorted_by!r}>")

# ── SimData (lazy wrapper over h5)───────────────────────────────────────────

@dataclass(frozen=True)
class PortResult:
    """One output block of a scattering column, indexed by frequency and mode."""
    freqs: np.ndarray
    neff: np.ndarray
    a: np.ndarray
    b: np.ndarray
    s: np.ma.MaskedArray
    valid: np.ndarray
    flux: np.ndarray
    residual: np.ndarray
    input_port: str
    input_mode: int
    attrs: dict


def read_port(h5, name: str) -> PortResult:
    """Read kernel amplitudes and the S column, masking undefined ratios."""
    root = h5.get("ports")
    if not name or "/" in name or root is None or name not in root:
        raise KeyError(f"no modal port {name!r} in this result")
    g = root[name]
    keys = ("freqs", "neff", "a", "b", "s", "valid", "flux", "residual")
    if not all(k in g for k in keys):
        raise ValueError(f"port {name!r}: incomplete result datasets")
    d = {k: np.asarray(g[k][()]) for k in keys}
    nf = d["freqs"].size
    shape = d["a"].shape
    if (not nf or len(shape) != 2 or shape[0] != nf or not shape[1]
            or any(d[k].shape != shape for k in ("neff", "b", "s"))
            or any(d[k].shape != (nf,) for k in ("freqs", "valid", "flux", "residual"))
            or d["valid"].dtype.kind != "b"):
        raise ValueError(f"port {name!r}: inconsistent frequency or mode axes")
    d["s"] = _mask_rows(d["s"], d["valid"])
    return PortResult(**d, input_port=str(g.attrs["input_port"]),
                      input_mode=int(g.attrs["input_mode"]), attrs=dict(g.attrs))


@dataclass
class ModeExpansionResult:
    """Projected fields. When provided, valid marks usable normalization rows."""
    freqs: np.ndarray
    wavelengths: np.ndarray
    neff: np.ndarray
    amplitudes: np.ndarray
    powers: np.ndarray
    fractions: np.ndarray
    residual: np.ndarray
    flux: np.ndarray
    source_norm: np.ndarray | None
    valid: np.ndarray | None
    attrs: dict

def read_expansion(h5, name: str | None = None) -> ModeExpansionResult:
    'Read ``/mode_expansion/<name>`` from a result h5.'
    if "mode_expansion" not in h5:
        raise KeyError(
            "no mode-expansion result in this h5 (the monitor did not "
            "request mode_expansion)")
    root = h5["mode_expansion"]
    names = list(root.keys())
    if name is None:
        if len(names) != 1:
            raise ValueError(
                f"mode expansion: {len(names)} monitors present "
                f"({', '.join(names) or 'none'}); pass the monitor name")
        name = names[0]
    if name not in root:
        raise KeyError(
            f"mode expansion: no monitor {name!r} (existing: "
            f"{', '.join(names) or 'none'})")
    g = root[name]
    keys = ("freqs", "wavelengths", "neff", "amplitudes", "powers", "fractions",
            "residual", "flux")
    missing = [k for k in keys if k not in g]
    if missing:
        raise ValueError(f"mode expansion {name!r}: missing dataset(s) {missing}")
    data = {k: np.asarray(g[k][()]) for k in keys}
    norm = np.asarray(g["source_norm"][()]) if "source_norm" in g else None
    valid = np.asarray(g["valid"][()]) if "valid" in g else None
    kind = g.attrs.get("source_kind")
    if valid is not None or kind == "face" or (kind == "radiation" and norm is not None):
        # Keep the kernel's decision, including weak positive and truncated bins.
        shape = data["neff"].shape
        if (len(shape) != 2 or data["freqs"].shape != (shape[0],)
                or any(data[k].shape != shape for k in ("amplitudes", "powers", "fractions"))
                or any(data[k].shape != (shape[0],) for k in ("wavelengths", "flux", "residual"))
                or norm is None or norm.shape != (shape[0],) or norm.dtype.kind != "f"
                or valid is None or valid.shape != (shape[0],) or valid.dtype.kind != "b"):
            raise ValueError(f"mode expansion {name!r}: check valid, source_norm and frequency axes")
        for key in ("amplitudes", "powers", "residual", "flux"):
            data[key] = _mask_rows(data[key], valid)
    return ModeExpansionResult(**data, source_norm=norm, valid=valid, attrs=dict(g.attrs))


class _MonitorView:
    def __init__(self, group, owner=None) -> None:
        self._g = group
        self._owner = owner

    def __getattr__(self, name: str):           # underscore guard prevents recursion
        if name.startswith("_"):
            raise AttributeError(name)
        try:
            return self._g[name]
        except KeyError as e:
            raise AttributeError(name) from e

    def __getitem__(self, name: str):
        return self._g[name][()]                # subscript returns an ndarray directly

    def keys(self) -> list[str]:
        return list(self._g.keys())

    def __dir__(self):
        return list(self._g.keys())

class SimData:
    'Lazy wrapper over a result h5 (groups = monitors, datasets = fields/axes).'
    def __init__(self, h5file, job_id: str = "", scratch=None) -> None:
        self._f = h5file
        self.job_id = job_id
        self._scratch = scratch

    def close(self) -> None:
        scratch = getattr(self, "_scratch", None)
        self._scratch = None
        try:
            self._f.close()
        except Exception:                       # noqa: BLE001 — already closed, must not raise
            pass
        if scratch is not None:
            shutil.rmtree(scratch, ignore_errors=True)

    def __enter__(self) -> "SimData":
        return self

    def __exit__(self, *exc):
        self.close()

    def __del__(self):
        try:
            self.close()
        except Exception:                       # noqa: BLE001 — backstop, must not raise
            pass

    @property
    def attrs(self) -> dict:
        return dict(self._f.attrs)

    @property
    def digest(self):
        'Root attrs ``digest`` (JSON) → dict; missing key / bad JSON → None.'
        raw = self._f.attrs.get("digest")
        if raw is None or raw == "" or raw == b"":
            return None
        return _attr_dict(raw, None)

    @property
    def monitors(self) -> list[str]:
        return [k for k in self._f.keys()
                if _domain_of(self._f[k]) in ("f", "t", "i")]

    # -- parsing entry points (same canonical path as f.get_*)----------

    def get_time(self, name: str | None = None) -> TimeResult:
        return read_monitor(self._f, "t", name)

    def get_freq(self, name: str | None = None) -> FreqResult:
        return read_monitor(self._f, "f", name)

    def get_index(self, name: str | None = None) -> IndexResult:
        return read_monitor(self._f, "i", name)

    def get_modes(self) -> ModeSweepResult:
        'mode 结果 → ModeSweepResult（与 get_time/get_freq/get_index 同一条 eager 解析路径）。单 λ 结果 = 只含一个元素；没有第二个人口、也没有 "单 λ 结果类型"。'
        return read_modes(self._f)

    def get_rcwa(self) -> RcwaResult:
        """Read the RCWA spectra and diffraction data before this file closes."""
        return read_rcwa(self._f)

    def get_eigen(self) -> EigenSweep:
        """Read every location on the EIGEN path, including empty windows."""
        return read_eigen(self._f)

    @property
    def ports(self) -> list[str]:
        return [k for k, g in self._f.get("ports", {}).items()
                if isinstance(g, h5py.Group) and "input_port" in g.attrs]

    def get_port(self, name: str) -> PortResult:
        return read_port(self._f, name)

    def get_expansion(self, name: str | None = None) -> ModeExpansionResult:
        'Kernel-written mode-expansion result (``/mode_expansion/<name>``).'
        return read_expansion(self._f, name)

    def __getattr__(self, name: str):           # monitor-name direct access; underscore guard
        if name.startswith("_"):
            raise AttributeError(name)
        try:
            return _MonitorView(self._f[name], self)
        except KeyError as e:
            raise AttributeError(name) from e

    def __getitem__(self, name: str) -> _MonitorView:
        return _MonitorView(self._f[name], self)

    def __dir__(self):
        return sorted(set(list(super().__dir__()) + self.monitors))

    def __repr__(self) -> str:
        return (f"SimData(job_id={self.job_id!r}, monitors={self.monitors}, "
                f"attrs={self.attrs})")

def open_result(path, *, job_id: str = "", scratch=None) -> SimData:
    'h5 file path → SimData behind a format guard (lazy).'
    h5 = h5py.File(str(path), "r")
    try:
        ensure_supported_format(h5)
    except BaseException:
        h5.close()
        if scratch is not None:
            shutil.rmtree(scratch, ignore_errors=True)
        raise
    return SimData(h5, job_id=job_id, scratch=scratch)

def open_member(doc_path, job_id, scratch=None) -> SimData:
    '``.gensim`` result member → SimData — **the single member-opening machine** (Q54 收口：api.get 的结果成员 / post 配方执行 / sweep cube 全部委托此处，各自不再手写 extract→open→close 舞步)。'
    own = scratch is None
    if own:
        scratch = tempfile.mkdtemp(prefix="genie-result.")
    path = archive.extract_result(doc_path, scratch, job_id)
    return open_result(path, job_id=str(job_id),
                       scratch=scratch if own else None)
