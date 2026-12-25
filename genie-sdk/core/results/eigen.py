"""Open-slab modes. A row belongs to one path location, never to a tracked band."""
from __future__ import annotations

from dataclasses import dataclass
from functools import cached_property

import h5py
import numpy as np

from .rcwa import RcwaDomain


@dataclass(frozen=True)
class EigenResult:
    """One window. Field axes are mode, bottom/top, x/y and Fourier order."""
    frequency: np.ndarray
    uncertainty: np.ndarray
    q_factor: np.ndarray
    linewidth_status: np.ndarray
    field: np.ndarray
    contour_points: int


@dataclass(frozen=True)
class EigenSweep:
    """Paired wavevectors (rad/m) and packed complex frequencies (Hz)."""
    domain: RcwaDomain
    z_cuts: np.ndarray
    orders: np.ndarray
    frequency_range: np.ndarray
    decay_range: np.ndarray
    kx: np.ndarray
    ky: np.ndarray
    mode_offsets: np.ndarray
    contour_points: np.ndarray
    frequency: np.ndarray
    uncertainty: np.ndarray
    q_factor: np.ndarray
    linewidth_status: np.ndarray
    field: np.ndarray

    @property
    def mode_count(self):
        return np.diff(self.mode_offsets)

    @cached_property
    def results(self) -> tuple[EigenResult, ...]:
        """Array slices keep the original fields without copying the entire path."""
        return tuple(EigenResult(self.frequency[a:b], self.uncertainty[a:b], self.q_factor[a:b],
                                 self.linewidth_status[a:b], self.field[a:b], int(points))
                     for a, b, points in zip(self.mode_offsets[:-1], self.mode_offsets[1:],
                                             self.contour_points, strict=True))

    def _dataset(self, name, width=None):
        """Only rectangular analysis outputs need padding. A mode index is local to k."""
        from .dataset import Dataset

        counts = self.mode_count
        if width is None:
            width = int(counts.max())
        values = {"mode_count": counts, "kx": self.kx, "ky": self.ky,
                  "contour_points": self.contour_points}
        dims = {key: ["k"] for key in values}
        axes = {"k": np.arange(len(counts)), "mode": np.arange(width),
                "side": np.arange(2), "component": np.arange(2),
                "order": np.arange(len(self.orders))}
        labels = {}
        if width:
            # A missing root and a present root with unresolved Q must stay distinguishable.
            axes_shape = (len(counts), width)
            present = np.arange(width) < counts[:, None]
            for key in ("frequency", "uncertainty", "q_factor", "field"):
                data = getattr(self, key)
                fill = complex(np.nan, np.nan) if np.iscomplexobj(data) else np.nan
                grid = np.full(axes_shape + data.shape[1:], fill, dtype=data.dtype)
                grid[present] = data
                values[key] = grid
                dims[key] = ["k", "mode"]
            dims["field"] += ["side", "component", "order"]
            labels = {"side": ["bottom", "top"], "component": ["x", "y"],
                      "order": [f"({i}, {j})" for i, j in self.orders]}
        coords = {q: {a: axes[a] for a in d} for q, d in dims.items()}
        return Dataset(values, dims, coords, name=name, labels=labels)


def read_eigen(h5) -> EigenSweep:
    """Validate index boundaries before exposing views into the packed mode table."""
    for key, value in (("solver", "eigen"), ("format", "genie-results-h5/4"),
                       ("eigen_layout", "k-path/1")):
        if h5.attrs.get(key) != value:
            raise ValueError(f"Unsupported EIGEN result {key}, expected {value!r}")

    def array(key, shape, kind="f"):
        d = h5.get(key)
        if (not isinstance(d, h5py.Dataset) or d.dtype.kind not in kind
                or d.ndim != len(shape) or any(w != n if w is not None else not n
                                              for w, n in zip(shape, d.shape))):
            raise ValueError(f"Invalid EIGEN result {key}, expected {shape} of type {kind}")
        if kind == "S":
            return d.asstr()[()]
        data = d[()]
        if key != "q_factor" and not np.isfinite(data).all():
            raise ValueError(f"EIGEN result {key} must be finite")
        return data

    domain = RcwaDomain(array("domain/l1", (2,)), array("domain/l2", (2,)),
                        array("domain/center", (3,)))
    cuts = array("z_cuts", (None,))
    freq_range, decay_range = array("frequency_range", (2,)), array("decay_range", (2,))
    if (len(cuts) < 2 or np.any(np.diff(cuts) <= 0) or not 0 < freq_range[0] < freq_range[1]
            or decay_range[0] >= decay_range[1]):
        raise ValueError("Invalid EIGEN result layer boundaries or search window")
    orders = array("orders", (None, 2), "i")
    if not np.any((orders == 0).all(axis=1)) or len(np.unique(orders, axis=0)) != len(orders):
        raise ValueError("Invalid EIGEN Fourier orders")
    kx = array("kx", (None,))
    ky = array("ky", kx.shape)
    points = array("contour_points", kx.shape, "i")
    offsets = array("mode_offsets", (len(kx)+1,), "i")
    if offsets[0] != 0 or np.any(offsets[1:] < offsets[:-1]) or np.any(points < 0):
        raise ValueError("Invalid EIGEN mode_offsets or contour_points")
    n = int(offsets[-1])
    frequency = array("frequency", (n,), "c")
    uncertainty = array("uncertainty", (n,))
    q = array("q_factor", (n,))
    status = array("linewidth_status", (n,), "S")
    if (np.any(uncertainty < 0) or not np.isin(status, ("decaying", "growing", "unresolved")).all()
            or not np.where(status == "decaying", np.isfinite(q) & (q > 0), np.isnan(q)).all()):
        raise ValueError("Invalid EIGEN uncertainty, linewidth_status or q_factor")
    return EigenSweep(domain, cuts, orders, freq_range, decay_range, kx, ky, offsets, points,
                      frequency, uncertainty, q, status, array("field", (n, 2, 2, len(orders)), "c"))
