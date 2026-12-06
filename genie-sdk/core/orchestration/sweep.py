"""genie.core.orchestration.sweep — the Sweep account: the pure read face
over one ``parameter_sweep_<name>/`` directory.

The data is the truth and lives on disk: per-job point documents
``p####.gensim`` (plain ``.gensim`` files — openable with ``f._open``)
plus ``index.json`` (a point manifest: axes + document names — no state;\nthe GUI reads it\ndirectly). This handle is only the skin: **zero caching** — every call
re-reads the point documents, scratch is cleaned afterwards (the same
discipline as the single-run read verbs).

Cube semantics (Q67, 2026-12-03 站长拍): **every sweep read returns one
``Dataset``** — fields carry the sweep axes as their **leading** dims
(dims = sweep axis names + the per-point field's own dims; coordinates =
the sweep axis values + the per-point coords). Product = k leading dims
(axis order = definition insertion order; the first axis is the slowest /
outermost loop, matching ``itertools.product``); zip = a single point-axis
(k=1) whose coordinate values are not representable as one vector — the
axis keeps its joined name, the tuples stay on ``axis_values``. Failed
points are NaN slices; the per-point dims / units / coordinates are taken
from the first point and must agree across points (mismatch → one-line
error — refuse rather than guess). An old account (v1, no axis values) is
refused by the cube with one line (re-run the sweep) — no unlabelled axes.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path

import numpy as np

from .. import archive
from .. import results as core_results


__all__ = ["Sweep", "read_index", "write_index", "doc_name"]

INDEX_NAME = "index.json"
#: index schema version. v3 (Q133 / L-100 ⑦): the index is a **point
#: manifest** — {sweep, mode, created, axes, points: [{i, doc}]} — no
#: per-point state. A point's state lives in its own document (the run
#: history's last run-kind entry + the results/ member), so cancel /
#: retry never have to write the index back: one account per fact.
INDEX_VERSION = 3


def doc_name(i: int) -> str:
    """Point document name (1-based, four digits): ``p0001.gensim``."""
    return f"p{i:04d}.gensim"


#: Domain letter → the SimData entry (the monitor result families).
_GETTER = {"t": "get_time", "f": "get_freq", "i": "get_index"}


def _container(data, domain: str, name: str):
    return getattr(data, _GETTER[domain])(name)


def _lead_names(names, per_dims) -> list:
    """Sweep-axis names made distinct from a field's own dims.

    A sweep parameter may share a name with a per-point axis (the test
    sweep ``x`` over a monitor whose field also has an ``x`` axis). The
    leading sweep axis is renamed ``<name> [sweep]`` for that field so
    ``dims`` / ``coords`` stay one-to-one — without this the cube would
    silently drop one of the two coordinates. Unique names are untouched.
    """
    used = set(per_dims)
    out = []
    for name in names:
        label = name
        while label in used:
            label += " [sweep]"
        used.add(label)
        out.append(label)
    return out


def _first_domain(data, name: str):
    """Resolve a monitor's domain from the document itself (no guessing
    across the file): the first family that knows the name wins; none →
    one line listing what the result carries."""
    for domain in ("t", "f", "i"):
        try:
            return domain, _container(data, domain, name)
        except RuntimeError:
            continue
    raise RuntimeError(
        f"monitor {name!r} not found in this result "
        f"(monitors: {', '.join(data.monitors) or 'none'})")


def read_index(dir) -> dict:
    """``index.json`` → dict; a missing index → one-line error (the
    directory is not a sweep account)."""
    p = Path(dir) / INDEX_NAME
    if not p.is_file():
        raise RuntimeError(
            f"no {INDEX_NAME} in {str(dir)!r} — not a sweep directory")
    return json.loads(p.read_text(encoding="utf-8"))


def write_index(dir, index: dict) -> None:
    """Atomic index rewrite (temp + rename) — one write per job; the
    driver's only index action."""
    dir = Path(dir)
    fd, tmp = tempfile.mkstemp(dir=str(dir), prefix=".index.",
                               suffix=".tmp")
    os.close(fd)
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(index, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, dir / INDEX_NAME)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


class Sweep:
    """Read face over one sweep directory. Built by the worker driver
    (``f.run_param_sweep`` returns a subclass that also carries
    ``run_analysis``); this pure base exists so the cube semantics
    are testable with fabricated point documents — no subprocess needed.
    ``jobs`` = ``{i: row}``; a row = ``{i, doc, job_id, state, ok,
    parameters}`` lifted from the point document (not from the index)."""

    def __init__(self, dir):
        self.dir = Path(dir)
        idx = read_index(self.dir)
        self.index = idx                  # the manifest (points + axes)
        self.sweep = idx.get("sweep")
        self.mode = idx.get("mode", "product")
        names = [a[0] for a in (idx.get("axes") or [])]
        lens = [int(a[1]) for a in (idx.get("axes") or [])]
        # L-79：轴值（index 第三列，v2；旧两列账 = None 不猜）
        vals = [a[2] if len(a) > 2 else None
                for a in (idx.get("axes") or [])]
        if self.mode == "zip":
            # one point-axis: the zipped tuple of all axes (k = 1)
            self.axis_names = [",".join(names) or "zip"]
            self.grid = (lens[0],) if lens else ()
            self.axis_values = ([list(t) for t in zip(*vals)]
                                if vals and all(v is not None for v in vals)
                                else [None])
        else:
            self.axis_names = names
            self.grid = tuple(lens)
            self.axis_values = vals
        self.n_points = int(np.prod(self.grid)) if self.grid else 0
        # Per-point rows are lifted from the point documents (Q133: the
        # document is the only account — index carries no state). A row =
        # {i, doc, state, ok, job_id}; missing / unreadable document →
        # state None (never ran), ok False.
        pts = idx.get("points") or idx.get("jobs") or []
        self.jobs = {int(r["i"]): self._point_row(r) for r in pts}

    def _point_row(self, r) -> dict:
        doc = self.dir / str(r["doc"])
        state, jid = None, r.get("job_id")
        try:
            runs = archive.read_state(doc)["runs"]
        except Exception:                 # noqa: BLE001 — not staged / unreadable
            runs = []
        last = archive.last_run(runs)             # the one definition
        err = None
        if last:
            state, jid = last["state"], last["job_id"]
            err = last.get("error")
        row = {"i": int(r["i"]), "doc": r["doc"], "job_id": jid,
               "state": state, "ok": state == "done",
               "parameters": r.get("parameters")}
        if err:
            row["error"] = err
        return row

    def __repr__(self):
        return (f"<Sweep {self.sweep!r} {self.dir.name}/ "
                f"{self.n_points} points, axes {self.axis_names}>")

    # -- where point i sits on the grid ---------------------------------

    def _pos(self, i: int) -> tuple:
        """Grid position of point i (1-based; C order — last axis varies
        fastest, matching itertools.product with the first axis
        outermost)."""
        if not (1 <= i <= self.n_points):
            raise RuntimeError(
                f"index row i={i} is outside the sweep grid "
                f"({self.n_points} points)")
        return tuple(int(x) for x in np.unravel_index(i - 1, self.grid))

    # -- the one read verb (one Dataset out, sweep axes leading)---------

    def get(self, addr):
        """**One read verb**, the same address idea as ``genie.get``: an
        analysis output and a monitor result are both results this
        simulation carries, so they are read the same way.

        - ``analysis.<name>`` → the analysis output stored in each point
          document (produced when that point's results were stored; this
          face only reads — it never re-runs a recipe).
        - anything else (``<solver>.<monitor>`` or the bare monitor name)
          → that monitor's result; the domain is resolved from the point
          documents themselves.

        Points without the object are NaN slices; none at all → one line.
        """
        if addr.startswith("analysis."):
            return self._read_analysis(addr[len("analysis."):])
        return self._read(addr.rsplit(".", 1)[-1])

    # -- internals ------------------------------------------------------

    def _read_analysis(self, name):
        ok: dict = {}
        first = None
        for i in sorted(self.jobs):
            row = self.jobs[i]
            if not row.get("ok"):
                continue                   # failed point → NaN slice
            try:
                blob = archive.read_analysis(self.dir / doc_name(i), name)
            except (ValueError, archive.LegacyDocumentError):
                continue                   # this point never produced it
            c = core_results.read_dataset_bytes(blob, name)
            if first is None:
                first = c
            else:
                self._check_agree(first, c, i)
            ok[i] = c
        if first is None:
            raise RuntimeError(
                f"no point of this sweep carries an analysis output "
                f"{name!r} — the point documents never produced it")
        return self._cube(first, ok)

    def _read(self, name, domain=None):
        ok: dict = {}                          # i -> container
        first = None
        scratch = tempfile.mkdtemp(prefix="genie-sweep.")
        try:
            for i in sorted(self.jobs):
                row = self.jobs[i]
                if not row.get("ok"):
                    continue                   # failed point → NaN slice
                data = core_results.open_member(
                    self.dir / doc_name(i), row["job_id"], scratch=scratch)
                try:
                    if domain is None:
                        domain, c = _first_domain(data, name)
                    else:
                        c = _container(data, domain, name)
                finally:
                    data.close()               # shared scratch: not cleared here
                if first is None:
                    first = c
                else:
                    self._check_agree(first, c, i)
                ok[i] = c
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        if first is None:
            raise RuntimeError(
                f"all {self.n_points} points of this sweep failed — "
                f"no results to read (see the point documents)")
        return self._cube(first, ok)

    def _sweep_coords(self) -> dict:
        """The sweep axes' own coordinates: product → the axis values from
        the manifest; zip → none (the point axis is a tuple, not a
        vector). A v1 account carries no axis values — the cube refuses it
        in one line (re-run the sweep) rather than hand back unlabelled
        axes."""
        if self.mode == "zip":
            return {}
        missing = [a for a, v in zip(self.axis_names, self.axis_values)
                   if v is None]
        if missing:
            raise RuntimeError(
                f"sweep axis value(s) {', '.join(missing)} are missing from "
                f"index.json (a v1 account) — re-run the sweep to "
                f"regenerate the account with axis values")
        return {a: np.asarray(v, dtype=float)
                for a, v in zip(self.axis_names, self.axis_values)}

    def _cube(self, first, ok) -> "core_results.Dataset":
        """Stack the points into one ``Dataset``: sweep axes as leading
        dims, the per-point dims / coords / units after them."""
        fields = {key: self._stack(first, ok, key) for key in first.fields}
        sweep = self._sweep_coords()
        dims: dict = {}
        coords: dict = {}
        for key in fields:
            per_dims = list((getattr(first, "dims", {}) or {}).get(key) or [])
            lead = _lead_names(self.axis_names, per_dims)
            dims[key] = lead + per_dims
            c = {new: sweep[old] for old, new in zip(self.axis_names, lead)
                 if old in sweep}
            c.update(core_results.axes_of(first, key))
            coords[key] = c
        return core_results.Dataset(
            fields, dims, coords, getattr(first, "units", None),
            name=getattr(first, "name", "") or "")

    def _check_agree(self, first, c, i: int) -> None:
        """Dims / units / coordinates / field sets / shapes must agree
        across points."""
        if set(first.fields) != set(c.fields):
            raise RuntimeError(
                f"point {i} field set differs from the first point "
                f"({sorted(c.fields)} vs {sorted(first.fields)})")
        if (getattr(first, "dims", {}) or {}) != (getattr(c, "dims", {}) or {}):
            raise RuntimeError(
                f"point {i} dims disagree with the first point — "
                f"coordinates must agree across sweep points "
                f"(refuse rather than guess)")
        if (getattr(first, "units", {}) or {}) != (getattr(c, "units", {}) or {}):
            raise RuntimeError(
                f"point {i} units disagree with the first point")
        for key, arr in c.fields.items():
            if arr.shape != first.fields[key].shape:
                raise RuntimeError(
                    f"point {i} field {key!r} shape {arr.shape} differs "
                    f"from the first point "
                    f"({first.fields[key].shape})")
        for key in first.fields:
            a, b = core_results.axes_of(first, key), core_results.axes_of(c, key)
            if set(a) != set(b) or any(
                    np.shape(a[k]) != np.shape(b[k])
                    or not np.array_equal(a[k], b[k]) for k in a):
                raise RuntimeError(
                    f"point {i} disagrees with the first point on "
                    f"coords[{key!r}] — coordinates must agree across "
                    f"sweep points (refuse rather than guess)")

    def _stack(self, first, ok, key):
        """Pure stacking: grid + per-point shape; failed points NaN."""
        base = first.fields[key]
        dtype = np.result_type(base,
                               *(c.fields[key] for c in ok.values()))
        if self.n_points > len(ok) and not (
                np.issubdtype(dtype, np.floating)
                or np.issubdtype(dtype, np.complexfloating)):
            dtype = np.float64          # NaN needs a float-able slot
        out = np.full(self.grid + np.shape(base), np.nan, dtype=dtype)
        for i, c in ok.items():
            out[self._pos(i)] = c.fields[key]
        return out


