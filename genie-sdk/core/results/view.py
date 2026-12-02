"""genie.core.results.view — one ``Dataset`` → one JSON-safe plot view (Q68).

Pure: zero IO, zero physics. The GUI names a field, one or two axes to
keep and (optionally) slice indices for the rest; this module decides the
defaults (which axes, peak slices, strides), slices the real array and
returns plain Python values plus the real axis coordinates/units.

Why this lives in ``core/results``: the plot surface must consume the
``genie-results-h5/3`` container exactly as stored (dims / coords /
units — Q58/Q67), and **slicing is a data-shape decision, not a drawing
decision**. One home for that decision means the worker bridge stays a
thin source resolver and the tests need no subprocess.

Rules (deliberate, no guessing):

- a field's ``dims`` may be shorter than the array's ndim (raw data, or a
  sweep cube whose per-point matrix had no axes) — the trailing axes get
  synthetic names ``dim<k>`` and index coordinates;
- two axes kept = a map ``(y, x)``; one axis = a line; zero = a scalar;
- a sliced axis without an explicit index is cut at its **peak** (max
  ``|value|`` along that axis) — a useful default, not a data fold (the
  returned view says which index was used);
- a big axis is decimated by an **integer stride** and the response says
  so; the axis coordinates are decimated with it (no fake axis values);
- non-finite values become ``null`` (JSON has no NaN and one NaN would
  make the browser reject the whole event batch).
"""
from __future__ import annotations

import math

import numpy as np

__all__ = ["dataset_view", "MAX_LINE", "MAX_MAP"]

#: Points sent for a line axis (beyond: integer stride, reported).
MAX_LINE = 4000
#: Points per axis sent for a map (beyond: integer stride, reported).
MAX_MAP = 320

_COMPONENTS = ("abs", "real", "imag", "angle")
#: Preferred x axis for monitor / analysis views (a scanned sweep prefers
#: its own leading axes instead — see ``leading``).
_TIME_AXES = ("time", "freq", "freqs")


def _dims_for(ds, name: str, arr: np.ndarray) -> list[str]:
    dims = list((getattr(ds, "dims", {}) or {}).get(name) or [])
    if len(dims) > arr.ndim:
        raise ValueError(
            f"field {name!r}: dims {dims} are longer than its shape "
            f"{arr.shape}")
    if len(set(dims)) != len(dims):
        raise ValueError(
            f"field {name!r}: duplicate axis names in dims {dims} — one "
            f"coordinate per axis is required")
    for k in range(len(dims), arr.ndim):
        axis = "dim" + str(k)
        while axis in dims:
            axis += "_"
        dims.append(axis)
    return dims


def _field_meta(ds, name: str, arr: np.ndarray) -> dict:
    return {"name": name,
            "dims": _dims_for(ds, name, arr),
            "shape": [int(v) for v in arr.shape],
            "complex": bool(np.iscomplexobj(arr))}


def _peak_index(arr: np.ndarray, axis: int) -> int:
    """Index of the max ``|value|`` along ``axis`` (all-NaN → 0)."""
    mag = np.abs(arr)
    other = tuple(i for i in range(mag.ndim) if i != axis)
    with np.errstate(all="ignore"):
        prof = np.nanmax(mag, axis=other) if other else mag
    prof = np.asarray(prof)
    finite = np.isfinite(prof)
    if not finite.any():
        return 0
    prof = np.where(finite, prof, -np.inf)
    return int(np.argmax(prof))


def _component(arr: np.ndarray, comp: str) -> np.ndarray:
    if not np.iscomplexobj(arr):
        return arr
    if comp == "real":
        return arr.real
    if comp == "imag":
        return arr.imag
    if comp == "angle":
        return np.angle(arr)
    return np.abs(arr)


def _finite(v):
    """numpy / Python number → plain int/float, non-finite → None."""
    if isinstance(v, (int, np.integer)) and not isinstance(v, bool):
        return int(v)
    if isinstance(v, (float, np.floating)):
        v = float(v)
        return v if math.isfinite(v) else None
    return v


def _values(arr: np.ndarray) -> list:
    return [_finite(v) for v in np.asarray(arr).ravel().tolist()]


def _coord(ds, field: str, axis: str, n: int) -> np.ndarray:
    coords = ds.coords(field) if hasattr(ds, "coords") else {}
    raw = coords.get(axis) if isinstance(coords, dict) else None
    if raw is None:
        return np.arange(n, dtype=float)
    arr = np.asarray(raw)
    if arr.shape != (n,):
        raise ValueError(
            f"field {field!r}: coordinate {axis!r} has shape {arr.shape}, "
            f"but the field axis has length {n}")
    return arr


def _slice_index(requested, axis: str, arr: np.ndarray, ax: int) -> int:
    v = (requested or {}).get(axis)
    if isinstance(v, (bool, np.bool_)) or not isinstance(v, (int, np.integer)):
        return _peak_index(arr, ax)
    idx = int(v)
    n = arr.shape[ax]
    if not (0 <= idx < n):
        raise ValueError(
            f"slice {axis!r}={idx} is outside 0..{n - 1}")
    return idx


def dataset_view(ds, *, field: str | None = None, axes=None, slices=None,
                 component: str = "abs", leading: bool = False) -> dict:
    """One Dataset → a JSON-safe 1-D / 2-D view (see the module docstring)."""
    if component not in _COMPONENTS:
        raise ValueError(
            f"component must be one of {_COMPONENTS}, got {component!r}")
    names = list(getattr(ds, "fields", {}) or {})
    if not names:
        raise ValueError("dataset has no fields")
    if field is None:
        field = names[0]
    if field not in names:
        raise ValueError(
            f"unknown field {field!r} — fields: {', '.join(names)}")
    arr = np.asarray(ds.fields[field])
    dims = _dims_for(ds, field, arr)
    fields = [_field_meta(ds, n, np.asarray(ds.fields[n])) for n in names]

    # ── scalar field: one number (component still applies) ──────────────
    if arr.ndim == 0:
        value = _component(np.asarray(arr).reshape(()), component).item()
        return {"field": field, "fields": fields, "dims": [], "shape": [],
                "sizes": {}, "axes": [], "slices": {}, "coords": {},
                "units": {}, "component": component,
                "complex": bool(np.iscomplexobj(arr)),
                "scalar": _finite(value), "values": [], "stride": {}}

    req = [a for a in (axes or []) if a]
    if len(req) > 2:
        raise ValueError("at most two axes can be kept (a line or a map)")
    if len(set(req)) != len(req):
        raise ValueError(f"axes must be distinct, got {req}")
    for a in req:
        if a not in dims:
            raise ValueError(
                f"unknown axis {a!r} for field {field!r} — its axes: "
                f"{', '.join(dims)}")
    if not req:
        if leading:
            req = list(dims[:2])
        else:
            pref = next((a for a in dims if a in _TIME_AXES), None)
            if pref is not None:
                req = [pref]
            else:
                req = list(dims[:2])

    keep = [a for a in dims if a in req]
    sliced = [a for a in dims if a not in req]
    chosen = {a: _slice_index(slices, a, arr, dims.index(a)) for a in sliced}

    out = arr
    for a in sorted(sliced, key=dims.index, reverse=True):
        out = np.take(out, chosen[a], axis=dims.index(a))

    # One axis = line; two = map with rows = y, columns = x.
    if len(req) == 2 and keep[0] == req[0]:
        out = np.swapaxes(out, 0, 1)
    vals = _component(out, component)
    if len(req) == 2:
        ny, nx = vals.shape
        cap_x = cap_y = MAX_MAP
    else:
        ny, nx = 1, int(vals.shape[0])
        cap_x, cap_y = MAX_LINE, 1
    sx = max(1, int(math.ceil(nx / cap_x)))
    sy = max(1, int(math.ceil(ny / cap_y)))
    if sy > 1:
        vals = vals[::sy, :]
    if sx > 1:
        vals = vals[:, ::sx] if vals.ndim == 2 else vals[::sx]

    axis_coords = {}
    for a in req:
        axis_coords[a] = _coord(ds, field, a, arr.shape[dims.index(a)])
    coords = {}
    for a in req:
        step = sy if (len(req) == 2 and a == req[1]) else sx
        coords[a] = _values(np.asarray(axis_coords[a])[::step])
    units = {a: v for a, v in (getattr(ds, "units", {}) or {}).items()
             if a in dims}
    slice_coords = {}
    for a, idx in chosen.items():
        c = _coord(ds, field, a, arr.shape[dims.index(a)])
        slice_coords[a] = _finite(c[idx])

    return {"field": field, "fields": fields, "dims": list(dims),
            "shape": [int(v) for v in arr.shape],
            "sizes": {a: int(arr.shape[dims.index(a)]) for a in dims},
            "axes": list(req), "slices": chosen, "slice_coords": slice_coords,
            "coords": coords, "units": units, "component": component,
            "complex": bool(np.iscomplexobj(arr)),
            "stride": {a: s for a, s in ((req[0], sx),
                                         (req[1] if len(req) == 2 else None, sy))
                       if a and s > 1},
            "values": _values(vals)}
