'genie.core.orchestration.sweep — the Sweep account: the pure read face over one ``parameter_sweep_<name>/`` directory.'
from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path

import numpy as np

from .. import archive
from .. import results as core_results
from ..results.dataset import _DerivedFields, _field_source

__all__ = ["Sweep", "read_index", "write_index", "doc_name", "solver_name"]

INDEX_NAME = "index.json"
INDEX_VERSION = 3

def doc_name(i: int) -> str:
    'Point document name (1-based, four digits): ``p0001.gensim``.'
    return f"p{i:04d}.gensim"

def solver_name(doc) -> str:
    """Each sweep point stores only the solver used to run it."""
    names = [s["name"] for s in archive.read_config(doc)["solvers"]
             if s["kind"] in ("rcwa", "eigen")]
    if len(names) != 1:
        raise RuntimeError(f"expected one periodic solver in sweep point {doc!s}")
    return names[0]

#: Domain letter → the SimData entry (the monitor result families).
_GETTER = {"t": "get_time", "f": "get_freq", "i": "get_index"}

def _container(data, domain: str, name: str):
    return getattr(data, _GETTER[domain])(name)

def _lead_names(names, per_dims) -> list:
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
    for domain in ("t", "f", "i"):
        try:
            return domain, _container(data, domain, name)
        except RuntimeError:
            continue
    raise RuntimeError(
        f"monitor {name!r} not found in this result "
        f"(monitors: {', '.join(data.monitors) or 'none'})")

def read_index(dir) -> dict:
    '``index.json`` → dict; a missing index → one-line error (the directory is not a sweep account).'
    p = Path(dir) / INDEX_NAME
    if not p.is_file():
        raise RuntimeError(
            f"no {INDEX_NAME} in {str(dir)!r} — not a sweep directory")
    return json.loads(p.read_text(encoding="utf-8"))

def write_index(dir, index: dict) -> None:
    "Atomic index rewrite (temp + rename) — one write per job; the driver's only index action."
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
    'Read face over one sweep directory.'
    def __init__(self, dir):
        self.dir = Path(dir)
        idx = read_index(self.dir)
        self.index = idx                  # the manifest (points + axes)
        self.sweep = idx.get("sweep")
        self.mode = idx.get("mode", "product")
        names = [a[0] for a in (idx.get("axes") or [])]
        lens = [int(a[1]) for a in (idx.get("axes") or [])]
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
        if not (1 <= i <= self.n_points):
            raise RuntimeError(
                f"index row i={i} is outside the sweep grid "
                f"({self.n_points} points)")
        return tuple(int(x) for x in np.unravel_index(i - 1, self.grid))

    # -- the one read verb (one Dataset out, sweep axes leading)---------

    def get(self, addr):
        '**One read verb**, the same address idea as ``genie.get``: an analysis output and a monitor result are both results this simulation carries, so they are read …'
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

    def _read(self, name):
        ok: dict = {}                          # i -> container
        first = None
        scratch = tempfile.mkdtemp(prefix="genie-sweep.")
        try:
            for i in sorted(self.jobs):
                row = self.jobs[i]
                if not row.get("ok"):
                    continue                   # failed point → NaN slice
                doc = self.dir / doc_name(i)
                data = core_results.open_member(doc, row["job_id"], scratch=scratch)
                try:
                    kind = data.attrs.get("solver")
                    if kind in ("rcwa", "eigen"):
                        actual = solver_name(doc)
                        if name != actual:
                            raise RuntimeError(
                                f"{kind.upper()} solver {name!r} not found at point {i} "
                                f"(available: {actual!r})")
                        c = (data.get_eigen() if kind == "eigen" else
                             core_results.to_dataset(data.get_rcwa(), name=name))
                    else:
                        c = _first_domain(data, name)[1]
                finally:
                    data.close()               # shared scratch: not cleared here
                ok[i] = c
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        if not ok:
            raise RuntimeError(
                f"all {self.n_points} points of this sweep failed — "
                f"no results to read (see the point documents)")
        # The number of modes in the window can also change along a parameter sweep.
        if any(isinstance(c, core_results.EigenSweep) for c in ok.values()):
            if not all(isinstance(c, core_results.EigenSweep) for c in ok.values()):
                raise RuntimeError("Cannot stack EIGEN with another solver")
            width = max(int(c.mode_count.max()) for c in ok.values())
            for i, c in ok.items():
                ok[i] = c._dataset(name, width)
        for i, c in ok.items():
            if first is None:
                first = c
            else:
                self._check_agree(first, c, i)
        return self._cube(first, ok)

    def _sweep_coords(self) -> dict:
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
        src = first.fields
        keys = src.arrays if isinstance(src, _DerivedFields) else src
        fields = {key: self._stack(first, ok, key) for key in keys}
        if isinstance(src, _DerivedFields):
            fields = _DerivedFields(fields, src.derived)
        sweep = self._sweep_coords()
        labels = getattr(first, "labels", {}) or {}
        dims: dict = {}
        coords: dict = {}
        for key in fields:
            per_dims = list((getattr(first, "dims", {}) or {}).get(key) or [])
            point_coords = core_results.axes_of(first, key)
            lead = _lead_names(self.axis_names, [*per_dims, *labels, *point_coords])
            dims[key] = lead + per_dims
            c = {new: sweep[old] for old, new in zip(self.axis_names, lead)
                 if old in sweep}
            c.update(point_coords)
            coords[key] = c
        return core_results.Dataset(
            fields, dims, coords, getattr(first, "units", None),
            name=getattr(first, "name", "") or "", labels=labels)

    def _check_agree(self, first, c, i: int) -> None:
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
        if (getattr(first, "labels", {}) or {}) != (getattr(c, "labels", {}) or {}):
            raise RuntimeError(
                f"point {i} axis labels disagree with the first point")
        for key in c.fields:
            current = _field_source(c.fields, key).shape
            expected = _field_source(first.fields, key).shape
            if current != expected:
                raise RuntimeError(
                    f"point {i} field {key!r} shape {current} differs "
                    f"from the first point "
                    f"({expected})")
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
        base = first.fields[key]
        dtype = np.result_type(base,
                               *(c.fields[key] for c in ok.values()))
        if self.n_points > len(ok) and not (
                np.issubdtype(dtype, np.floating)
                or np.issubdtype(dtype, np.complexfloating)):
            dtype = np.float64          # NaN needs a float-able slot
        out = np.empty(self.grid + np.shape(base), dtype=dtype)
        if self.n_points > len(ok):
            out.fill(np.nan)
        for i, c in ok.items():
            out[self._pos(i)] = c.fields[key]
        return out
