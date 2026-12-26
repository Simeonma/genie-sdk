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
    verification_points: int | None
    frequency_drift: np.ndarray | None


def _subspaces(point):
    """Group overlapping complex-frequency error disks, including transitive overlaps."""
    freq, err = point.frequency, point.uncertainty
    near = abs(freq[:, None] - freq) <= err[:, None] + err
    remaining = np.ones(len(freq), bool)
    for i in range(len(freq)):
        if not remaining[i]:
            continue
        group = near[i].copy()
        while True:
            added = near[group].any(axis=0) & ~group
            if not added.any():
                break
            group |= added
        remaining[group] = False
        rows = np.flatnonzero(group)
        vectors = point.field[rows].reshape(len(rows), -1)
        # Orthonormal rows make overlap invariant to phase and rotations in a multiple root.
        if len(rows) == 1:
            norm = np.linalg.norm(vectors)
            if norm == 0:
                continue
            basis = vectors / norm
        else:
            _, singular, basis = np.linalg.svd(vectors, full_matrices=False)
            # A rank-deficient group cannot be tracked, but its nonzero directions
            # can still make a neighbouring match ambiguous.
            basis = basis[singular > singular[0] * max(vectors.shape) * np.finfo(float).eps]
            if not len(basis):
                continue
        yield rows, freq[rows].mean(), basis


def _links(left, right, span, max_step):
    """Only mutual, unambiguous matches. The weakest principal overlap must pass."""
    if not left or not right:
        return {}
    _, a, u = zip(*left)
    _, b, v = zip(*right)
    delta = np.subtract.outer(a, b)
    if max_step is None:
        close = (abs(delta.real) <= span.real/2) & (abs(delta.imag) <= span.imag/2)
    else:
        close = abs(delta) <= max_step

    # One contraction for the entire pair of points, including dark diffraction orders.
    cross = np.vstack(u).conj() @ np.vstack(v).T
    majority = np.sqrt(.5) + 32*np.finfo(float).eps
    if cross.shape == close.shape:
        candidates = close & (abs(cross) > majority)
        matches = candidates.copy()
    else:
        # A competing partial overlap or a split/merge vetoes a branch assignment.
        x = np.cumsum([0] + list(map(len, u)))
        y = np.cumsum([0] + list(map(len, v)))
        candidates = np.zeros_like(close)
        matches = np.zeros_like(close)
        for i, j in zip(*np.nonzero(close)):
            block = cross[x[i]:x[i+1], y[j]:y[j+1]]
            singular = np.linalg.svd(block, compute_uv=False)
            candidates[i, j] = singular[0] > majority
            matches[i, j] = len(u[i]) == len(v[j]) and singular[-1] > majority

    matches &= (candidates.sum(axis=1) == 1)[:, None] & (candidates.sum(axis=0) == 1)
    return {j: i for i, j in zip(*np.nonzero(matches))
            if len(left[i][0]) == len(u[i]) and len(right[j][0]) == len(v[j])}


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
    verification_points: np.ndarray | None
    frequency_drift: np.ndarray | None

    @property
    def mode_count(self):
        return np.diff(self.mode_offsets)

    @cached_property
    def results(self) -> tuple[EigenResult, ...]:
        """Array slices keep the original fields without copying the entire path."""
        path = zip(self.mode_offsets[:-1], self.mode_offsets[1:], self.contour_points, strict=True)
        return tuple(EigenResult(self.frequency[a:b], self.uncertainty[a:b], self.q_factor[a:b],
                                 self.linewidth_status[a:b], self.field[a:b], int(points),
                                 None if self.verification_points is None else int(self.verification_points[i]),
                                 None if self.frequency_drift is None else self.frequency_drift[a:b])
                     for i, (a, b, points) in enumerate(path))

    def track_bands(self, *, max_step=None) -> np.ndarray:
        """Return segment IDs aligned with frequency, one per packed mode.

        Equal IDs at one point describe a whole degenerate subspace. A missing
        or rank-deficient field has ID -1. By default a step can cover at most
        half of each search interval. max_step replaces that filter with an
        absolute complex-frequency distance in Hz.
        """
        if max_step is not None:
            if (isinstance(max_step, bool) or
                    not isinstance(max_step, (int, float, np.integer, np.floating)) or
                    not np.isfinite(max_step) or max_step <= 0):
                raise ValueError("max_step must be a finite positive frequency in Hz")
        span = complex(np.diff(self.frequency_range)[0], np.diff(self.decay_range)[0])
        ids = np.full(len(self.frequency), -1, dtype=np.intp)
        previous = []
        next_id = 0
        for k, point in enumerate(self.results):
            current = list(_subspaces(point))
            # Consecutive identical k points share the same roots. Distinct
            # longitudinal orders can have exactly the same tangential fields.
            repeated = k and self.kx[k] == self.kx[k-1] and self.ky[k] == self.ky[k-1]
            links = _links(previous, current, span, 0. if repeated else max_step)
            for j, (rows, _, basis) in enumerate(current):
                if len(basis) < len(rows):
                    continue
                if j in links:
                    old_rows = previous[links[j]][0]
                    band = ids[self.mode_offsets[k-1] + old_rows[0]]
                else:
                    band = next_id
                    next_id += 1
                ids[self.mode_offsets[k] + rows] = band
            previous = current
        return ids

    def _dataset(self, name, width=None):
        """Only rectangular analysis outputs need padding. A mode index is local to k."""
        from .dataset import Dataset

        counts = self.mode_count
        if width is None:
            width = int(counts.max())
        values = {"mode_count": counts, "kx": self.kx, "ky": self.ky,
                  "contour_points": self.contour_points}
        if self.verification_points is not None:
            values["verification_points"] = self.verification_points
        dims = {key: ["k"] for key in values}
        axes = {"k": np.arange(len(counts)), "mode": np.arange(width),
                "side": np.arange(2), "component": np.arange(2),
                "order": np.arange(len(self.orders))}
        labels = {}
        if width:
            # A missing root and a present root with unresolved Q must stay distinguishable.
            axes_shape = (len(counts), width)
            present = np.arange(width) < counts[:, None]
            for key in ("frequency", "uncertainty", "q_factor", "field", "frequency_drift"):
                data = getattr(self, key)
                if data is None:
                    continue
                fill = complex(np.nan, np.nan) if np.iscomplexobj(data) else np.nan
                grid = np.full(axes_shape + data.shape[1:], fill, dtype=data.dtype)
                grid[present] = data
                values[key] = grid
                dims[key] = ["k", "mode"]
            dims["field"] += ["side", "component", "order"]
            if self.frequency_drift is not None:
                axes["divisor"] = np.array([2, 4, 8])
                dims["frequency_drift"].append("divisor")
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
        if key not in ("q_factor", "frequency_drift") and not np.isfinite(data).all():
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
    # Earlier k-path/1 results did not record either diagnostic. Verification
    # work cannot be reconstructed from mode counts (shared and rejected circles).
    verification = drift = None
    if "verification_points" in h5 or "frequency_drift" in h5:
        verification = array("verification_points", kx.shape, "i")
        drift = array("frequency_drift", (n, 3))
        if np.any(verification < 0) or np.any(verification % 8):
            raise ValueError("Invalid EIGEN verification_points")
        if np.any(drift < 0) or np.isinf(drift).any():
            raise ValueError("Invalid EIGEN frequency_drift")
    frequency = array("frequency", (n,), "c")
    uncertainty = array("uncertainty", (n,))
    q = array("q_factor", (n,))
    status = array("linewidth_status", (n,), "S")
    if (np.any(uncertainty < 0) or not np.isin(status, ("decaying", "growing", "unresolved")).all()
            or not np.where(status == "decaying", np.isfinite(q) & (q > 0), np.isnan(q)).all()):
        raise ValueError("Invalid EIGEN uncertainty, linewidth_status or q_factor")
    return EigenSweep(domain, cuts, orders, freq_range, decay_range, kx, ky, offsets, points,
                      frequency, uncertainty, q, status, array("field", (n, 2, 2, len(orders)), "c"),
                      verification, drift)
