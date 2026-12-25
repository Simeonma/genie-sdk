'genie.core.results.dataset — the generic /3 container + its write face.'
from __future__ import annotations

import io
import json
from collections.abc import Mapping

import h5py
import numpy as np

__all__ = ["H5_FORMAT_PREFIX", "ANALYSIS_DOMAIN", "Dataset",
           "make_dataset", "dataset_h5_bytes", "to_dataset", "axes_of"]

#: Root attrs ``format`` prefix (the family guard, one home for read+write).
H5_FORMAT_PREFIX = "genie-results-h5/"

#: Group domain of an analysis output (monitor files carry ``t`` / ``f`` / ``i``).
ANALYSIS_DOMAIN = "a"

#: Axis-name → the group-level dataset it lives in when it comes from a
#: monitor container (``time`` / ``freqs`` are shared, not per-component).
_SHARED_AXES = {"time": "time", "freq": "freqs", "freqs": "freqs"}

# ── the read-only shell (shared with Time/Freq/IndexResult) ──────────────

class _DerivedFields(Mapping):
    """A numeric field can be a same-shape transform of stored fields.

    Looking up a value evaluates it. Metadata, slices of other fields and
    sweep assembly need only the source shape and dtype. Never retain a
    second full matrix in memory just to expose a different basis.
    """
    def __init__(self, arrays, derived):
        self.arrays = arrays
        self.derived = derived

    def __len__(self):
        return len(self.arrays) + len(self.derived)

    def __iter__(self):
        yield from self.arrays
        yield from self.derived

    def __contains__(self, key):
        return key in self.arrays or key in self.derived

    def __getitem__(self, key):
        if key in self.arrays:
            return self.arrays[key]
        src, transform = self.derived[key]
        return transform(self.arrays[src], self.arrays)


def _field_source(fields, key):
    if isinstance(fields, _DerivedFields) and key in fields.derived:
        key = fields.derived[key][0]
    return fields[key]


class _DataBase:
    fields: Mapping[str, np.ndarray]
    name: str
    shape: str

    def comps(self) -> list[str]:
        return list(self.fields)

    def keys(self) -> list[str]:
        return self.comps()

    def __contains__(self, key: str) -> bool:
        return key in self.fields

    def __getitem__(self, key: str) -> np.ndarray:
        return self.fields[key]

    def __repr__(self) -> str:
        def describe(k):
            v = _field_source(self.fields, k)
            return f"{k}: {v.shape}" + (" complex" if np.iscomplexobj(v) else "")
        inner = ", ".join(describe(k) for k in self.fields)
        return (f"<{type(self).__name__} {self.name!r} "
                f"{self.shape}: {inner or '(empty)'}>")

def _shape_label(dims: dict) -> str:
    n = max((len(v) for v in dims.values()), default=0)
    return ("point", "line", "surface", "volume")[min(n, 3)]

class Dataset(_DataBase):
    'A named set of fields over named axes (analysis output / generic /3).'
    def __init__(self, fields: dict, dims: dict, coords: dict,
                 units=None, name: str = "", *, labels=None) -> None:
        self.name = name
        self.fields = fields if isinstance(fields, _DerivedFields) else dict(fields)
        self.dims = {k: list(v) for k, v in dims.items()}
        self._coords = {k: dict(v) for k, v in coords.items()}
        self.units = dict(units or {})
        self.labels = {}
        for axis, names in (labels or {}).items():
            lengths = {_field_source(self.fields, k).shape[d.index(axis)]
                       for k, d in self.dims.items() if axis in d}
            if (not isinstance(names, (list, tuple)) or lengths != {len(names)}
                    or not all(isinstance(x, str) for x in names)):
                raise ValueError(f"labels[{axis!r}] must have one string per axis value")
            self.labels[axis] = list(names)
        self.shape = _shape_label(self.dims)
        self.n_fields = len(self.fields)

    def coords(self, comp: str) -> dict:
        '该字段自己的精确采样坐标 {轴: 值}（无 = {}）。'
        return dict(self._coords.get(comp) or {})

# ── the one constructor (recipes call it as genie.dataset) ──────────────

def _check_name(name, where: str) -> str:
    if not isinstance(name, str) or not name:
        raise ValueError(f"{where}: names must be non-empty strings, "
                         f"got {type(name).__name__}")
    if "/" in name or name == "axes":
        raise ValueError(f"{where}: {name!r} is reserved (`/` nests, "
                         f"`axes` is the coordinate group)")
    return name

def _axis_values(v, name: str) -> np.ndarray:
    arr = np.asarray(v)
    if arr.ndim != 1:
        raise ValueError(f"axes[{name!r}]: must be 1-D, got shape {arr.shape}")
    if arr.size == 0:
        raise ValueError(f"axes[{name!r}]: must not be empty")
    if arr.dtype.kind not in "iuf":
        raise ValueError(f"axes[{name!r}]: must be a real numeric array, "
                         f"got dtype {arr.dtype}")
    return arr

def _field_value(v, name: str) -> np.ndarray:
    if isinstance(v, str):
        raise ValueError(f"fields[{name!r}]: values must be numeric arrays "
                         f"or scalars, got str")
    arr = np.asarray(v)
    if arr.dtype.kind not in "biufc":
        raise ValueError(f"fields[{name!r}]: must be a numeric array, "
                         f"got dtype {arr.dtype}")
    return arr

def make_dataset(fields: dict, *, axes=None, dims=None, units=None) -> Dataset:
    'Bare data + axes → ``Dataset`` (the ``genie.dataset`` implementation).'
    if not isinstance(fields, dict) or not fields:
        raise ValueError("fields must be a non-empty {name: value} dict")
    axes = {_check_name(k, "axes"): _axis_values(v, k)
            for k, v in (axes or {}).items()}
    order = list(axes)
    full = tuple(int(len(axes[a])) for a in order)
    given = {k: list(v) for k, v in (dims or {}).items()}
    out_fields: dict = {}
    out_dims: dict = {}
    out_coords: dict = {}
    for name, raw in fields.items():
        _check_name(name, "fields")
        arr = _field_value(raw, name)
        if name in given:
            d = given.pop(name)
            for a in d:
                if a not in axes:
                    raise ValueError(
                        f"dims[{name!r}]: axis {a!r} is not declared in "
                        f"axes (declared: {order})")
            if d:                     # [] = raw field (no axes, any shape)
                want = tuple(int(len(axes[a])) for a in d)
                if arr.shape != want:
                    raise ValueError(
                        f"dims[{name!r}]: shape {arr.shape} does not match "
                        f"{d} → {want}")
        elif arr.shape == ():
            d = []                       # 标量 = 无轴的场
        elif arr.shape == full and order:
            d = list(order)
        else:
            raise ValueError(
                f"fields[{name!r}]: shape {arr.shape} does not match the "
                f"declared axes {order} ({full}) — pass dims="
                f"{{{name!r}: [...]}} with the axes in array order")
        out_fields[name] = arr
        out_dims[name] = d
        out_coords[name] = {a: axes[a] for a in d}
    if given:
        raise ValueError(f"dims: no such field(s) {sorted(given)}")
    kept_units = {}
    for k, v in (units or {}).items():
        if k not in axes:
            raise ValueError(f"units[{k!r}]: not a declared axis "
                             f"(declared: {order})")
        if v is not None and not isinstance(v, str):
            raise ValueError(f"units[{k!r}]: must be a string or None, "
                             f"got {type(v).__name__}")
        kept_units[k] = v
    return Dataset(out_fields, out_dims, out_coords, kept_units)

def axes_of(obj, key: str) -> dict:
    """Use the field's own coordinates first, including magnetic sample times.

    Fill missing time and frequency axes from the shared reference datasets.
    """
    out = dict(obj.coords(key)) if hasattr(obj, "coords") else {}
    dims = (getattr(obj, "dims", {}) or {}).get(key) or []
    for ax in dims:
        if ax in out:
            continue
        src = _SHARED_AXES.get(ax)
        v = getattr(obj, src, None) if src else None
        if v is not None:
            out[ax] = np.asarray(v)
    return out

def to_dataset(obj, *, name: str = "") -> Dataset:
    'Any analysis output → ``Dataset`` (one write face).'
    from .eigen import EigenSweep

    if isinstance(obj, EigenSweep):
        return obj._dataset(name)
    if isinstance(obj, Dataset):
        if name:
            obj.name = name
        return obj
    if isinstance(obj, dict):
        if not obj:
            raise ValueError(
                "analysis output must be a non-empty dict of values, a "
                "genie.dataset(...), or a monitor, RCWA or EIGEN result")
        fields: dict = {}
        for k, v in obj.items():
            _check_name(k, "fields")
            fields[k] = _field_value(v, k)
        return Dataset(fields, {k: [] for k in fields},
                       {k: {} for k in fields}, {}, name=name)
    fields = getattr(obj, "fields", None)
    dims = getattr(obj, "dims", None)
    if not isinstance(fields, Mapping) or not isinstance(dims, dict):
        raise ValueError(
            "analysis output must be a dict of values, a "
            f"genie.dataset(...), or a monitor, RCWA or EIGEN result; got "
            f"{type(obj).__name__}")
    coords: dict = {}
    for f in fields:
        # Index samples have three position arrays for a single cell dimension.
        coords[f] = axes_of(obj, f)
    return Dataset(fields, dims, coords, getattr(obj, "units", None),
                   name=name or getattr(obj, "name", "") or "",
                   labels=getattr(obj, "labels", None))

# ── the write face (genie-results-h5/3) ─────────────────────────────────

def dataset_h5_bytes(group: str, ds: Dataset) -> bytes:
    'One ``Dataset`` → genie-results-h5/3 bytes.'
    _check_name(group, "group")
    buf = io.BytesIO()
    with h5py.File(buf, "w") as h5:
        h5.attrs["format"] = H5_FORMAT_PREFIX + "3"
        h5.attrs["monitors"] = json.dumps(
            [{"name": group, "type": "analysis",
              "dims": {k: list(v) for k, v in ds.dims.items()}}],
            ensure_ascii=False)
        # Keep the default plotted field after reload (R before A) and allow
        # large lists of order labels in the optional attribute.
        g = h5.create_group(group, track_order=bool(ds.labels))
        g.attrs["domain"] = ANALYSIS_DOMAIN
        g.attrs["units"] = json.dumps(ds.units, ensure_ascii=False)
        if ds.labels:
            g.attrs["labels"] = json.dumps(ds.labels, ensure_ascii=False)
        axes_grp = g.create_group("axes")
        for field_name, arr in ds.fields.items():
            dset = g.create_dataset(field_name, data=np.asarray(arr))
            dset.attrs["dims"] = json.dumps(list(ds.dims.get(field_name, [])),
                                            ensure_ascii=False)
            fg = axes_grp.create_group(field_name)
            for ax, values in ds.coords(field_name).items():
                fg.create_dataset(ax, data=np.asarray(values))
    return buf.getvalue()
