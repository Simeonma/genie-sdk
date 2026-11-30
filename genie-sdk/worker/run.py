"""genie.worker.run — the genie verb surface (the manifest file: every
public action in one place; the machinery lives in chain / post / sweep —
the material verbs' thin-delegation pattern, generalized).

- ``genie.<solver>.run(n_gpu=None)`` (the one public run verb, Q15):
  runs the model **through one declared solver** — promote + validate →
  submit to ``/gw`` (batch of 1) → stage the ``.gensim`` → wait → inject
  → the post tail hook → return the job id; failure / cancel raises
  ``GenieJobError``. The fdtd default omits the wire ``solver`` field
  (legacy payloads byte-identical); any other declared name goes into
  the payload verbatim, never written back to the model (same rule as
  `
_gpu``). Composed from chain's primitives — the same machine the
  sweep driver imports (Q10: a sweep is a batched run).
- ``genie.build_fdtd()`` (Q35): the build preview — the same chain with
  ``run.build=true``, stops after build (no time steps, no post tail).
- Design-time preflight is **not a verb** (Q37, 2026-11-22): ``run``'s
  precheck is local and free — an invalid model raises before any network
  traffic. (The retired ``genie.validate()`` lived here.)
- The read verb is one: ``genie.get(addr[, field])`` — ambidextrous
  (config fields of the live model + result members of the ``.gensim``,
  attached to the object that produced them; Q54). The parsing semantics
  live in core/results; this surface only resolves the address and picks
  the member. The retired read verbs (results / mode_results /
  get_expansion / get_result / get_named / describe) are all folded into
  it; the GUI bridges survive as internal ``_results`` / ``_result_meta`` /
  ``_visualize`` (emit structured events, not public reads).
- The four post verbs (add / update / run / delete) — thin delegates to
  ``worker.post``.
- The five material verbs — thin delegates to ``core/material``.
- Document commands ``_save`` / ``_open`` / ``_dirty`` and the restore
  entry points ``load_model`` / ``load_recipes``.
- Internal primitives ``_submit`` / ``_wait`` / ``_cancel`` — thin
  delegates to ``worker.chain`` (silent, zero terminal lines; not on the
  public face).

``genie.lib`` is the package escape hatch (the handle shadows the module
name ``genie`` inside exec namespaces; everything the package exports is
reachable through it). The five terminal rows (constants) live in chain;
they are re-exported here because this file is the wording surface.
"""
from __future__ import annotations

import dataclasses
import os

import numpy as np

import genie as _genie_pkg

from genie import ipc
from genie.core import archive
from genie.core import material as core_material
from genie.core import results as core_results
from genie.core.material import C0_SI as C0
from genie.core.model import Model
from genie.core.model.draft import digest
from genie.net import TERMINAL_OK, GenieJobError

from . import chain, plot, post, sweep
from .api import (Drude as _Drude, Lorentz as _Lorentz,
                  Rational as _Rational, Surface)
from .chain import (ROW_CANCELED, ROW_DONE, ROW_FAILED, ROW_POST_FAILED,
                    ROW_SUBMIT_ONE)
from .post import UNSET, resolve_result

__all__ = ["Genie", "bind", "load_model", "load_recipes", "load_sweeps",
           "load_structures", "ROW_SUBMIT_ONE", "ROW_DONE", "ROW_FAILED",
           "ROW_CANCELED", "ROW_POST_FAILED"]


def load_model(doc_path) -> tuple[Model, dict]:
    """``.gensim`` → (Model, state): the id allocator resumes from max —
    the single implementation shared by startup restore and ``genie._open``.
    Unreadable (missing file / not a .gensim / state missing the four
    fields) → RuntimeError with a one-line message."""
    try:
        cfg = archive.read_config(doc_path)
        state = archive.read_state(doc_path)
    except Exception as e:                      # noqa: BLE001 — one-line error
        raise RuntimeError(f"cannot open {str(doc_path)!r}: {e}") from e
    return Model.from_config(cfg, next_id=state.get("allocator")), state


def load_recipes(doc_path) -> dict:
    """``.gensim`` → the named recipe set ``{name: {code, script}}``; no
    document / member absent / unreadable → ``{}`` (the single
    implementation for startup restore and ``genie._open``). Legacy entries
    (plain script strings / older {script, files} dicts) are normalized
    into {code, script} entries (missing code = empty — re-import via
    update)."""
    if doc_path and os.path.isfile(doc_path):
        try:
            raw = archive.read_recipes(doc_path)
        except Exception:                       # noqa: BLE001 — lenient restore
            return {}
        out = {}
        for name, val in raw.items():
            if isinstance(val, str):            # legacy plain-string entry
                val = {"script": val}
            out[name] = {"code": val.get("code", ""),
                         "script": val.get("script", "")}
        return out
    return {}


def load_sweeps(doc_path) -> dict:
    """``.gensim`` → the named sweep definitions ``{name: {parameters,
    mode, n_gpu, on_failure}}``; no document / member absent /
    unreadable → ``{}`` (restored with the document, like the recipe
    set)."""
    if doc_path and os.path.isfile(doc_path):
        try:
            return archive.read_sweeps(doc_path)
        except Exception:                 # noqa: BLE001 — lenient restore
            return {}
    return {}


def load_structures(doc_path) -> dict:
    """``.gensim`` → the named structure definitions ``{name: {script,
    inputs}}`` (Q12); no document / member absent / unreadable → ``{}``
    (lenient restore, the recipe set's rule). Legacy / partial entries
    are normalized (missing slots = empty; a non-dict entry = both
    empty)."""
    if doc_path and os.path.isfile(doc_path):
        try:
            raw = archive.read_structures(doc_path)
        except Exception:                 # noqa: BLE001 — lenient restore
            return {}
        out = {}
        for name, val in raw.items():
            val = val if isinstance(val, dict) else {}
            out[name] = {"script": val.get("script") or "",
                         "inputs": val.get("inputs") or {},
                         "position": list(val.get("position")
                                          or [0.0, 0.0, 0.0]),
                         "enabled": val.get("enabled")}
        return out
    return {}


class _SolverHandle:
    """One declared solver seen from the script side. The surface is
    **verbs only**: the Q25 creation verbs ``add_source`` / ``add_monitor`` /
    ``add_mesh``. There are no attribute reads/writes — fields travel
    through ``genie.get('<solver>'[, field])`` / ``genie.set`` (Q54: the
    read-only attribute sugar is retired)."""

    __slots__ = ("_model", "_env", "_name", "_surface")

    def __init__(self, model, env, name, surface=None):
        object.__setattr__(self, "_model", model)
        object.__setattr__(self, "_env", env)
        object.__setattr__(self, "_name", name)
        object.__setattr__(self, "_surface", surface)

    def _solver(self):
        return self._model.envelope(self._name)

    def __getattr__(self, name):
        raise AttributeError(
            f"genie.{self._name}.{name}: the solver handle carries only "
            f"verbs (add_source / add_monitor / add_mesh) — field reads "
            f"go through genie.get({self._name!r}[, field]), writes "
            f"through genie.set")

    def __setattr__(self, name, value):
        raise AttributeError(
            f"genie.{self._name}.{name}: attributes are read-only — use "
            f"genie.set({self._name + '.' + name!r}, ...)")

    def __repr__(self):
        return f"<genie.{self._name}>"

    # -- Q25 creation verbs ------------------------------------------

    def _children(self):
        if self._surface is None:
            raise RuntimeError("solver handle is not bound to a genie surface")
        return self._surface.solver(self._name)

    def add_source(self, name, type):        # noqa: A002
        return self._children().add_source(name, type)

    def add_monitor(self, name, type):       # noqa: A002
        return self._children().add_monitor(name, type)

    def add_mesh(self, name):
        return self._children().add_mesh(name)


class Genie:
    """genie = core ``Model`` + actions (semantics live in core; binding
    and action implementations live in worker). The only attribute
    surface: a declared solver name resolves to its handle
    (``genie.fdtd`` — or any name declared via ``genie.add_solver``);
    ``genie.lib`` is the package escape hatch. Everything else — the
    model collections, field reads — travels through ``genie.get`` /
    ``genie.set`` / ``add_*`` / ``remove`` (Q54: the read-only attribute
    sugar is retired).
    Read / material / post / sweep verbs + the document commands;
    **there is no cancel** — public cancel is a session-intercepted
    command, not in worker."""

    __slots__ = ("_model", "_env", "lib", "_surface")

    def __init__(self, model, env):
        object.__setattr__(self, "_model", model)
        object.__setattr__(self, "_env", env)
        # the handle shadows the package name inside exec namespaces;
        # this is the way back to everything the package exports
        object.__setattr__(self, "lib", _genie_pkg)
        object.__setattr__(self, "_surface", Surface(model, env))

    def __getattr__(self, name):
        # solver access: a well-formed but undeclared name raises with
        # add_solver guidance (as AttributeError, so hasattr() behaves);
        # anything else points at the one read/write path
        try:
            self._model.envelope(name)
        except LookupError as e:
            raise AttributeError(str(e)) from None
        except AttributeError:
            pass
        else:
            return _SolverHandle(self._model, self._env, name,
                                 self._surface)
        raise AttributeError(
            f"genie.{name}: no such attribute — the public surface is "
            f"genie.get / genie.set / add_* / remove / the action verbs; "
            f"a solver arrives via genie.add_solver")

    def __setattr__(self, name, value):
        raise AttributeError(
            f"genie.{name}: attributes are read-only — use "
            f"genie.set(\"<family>.{name}\", ...)")

    def __repr__(self):
        return f"<genie model={self._model!r}>"

    # -- internal result machinery (the GUI bridges' base; public reads
    # go through genie.get — Q54) --------------------------------------

    def _results(self):
        """The current results → lazy SimData wrapper (``data.<mon>.<field>``
        direct access; no argument — the document always holds exactly one
        member). The read-cache directory belongs to the returned object
        (cleared on close). Internal: the bridges and the post machine
        consume it; script reads go through ``genie.get``."""
        env = self._env
        jid = resolve_result(env)
        return core_results.open_member(env.doc_path, jid)

    def _result_meta(self):
        """Current result's structure list → emits ``out(kind="meta")``
        and returns the same dict (the GUI's M8 bridge; internal, Q8)."""
        data = self._results()
        try:
            payload = plot.build_meta(data)
            self._env.emit(ipc.out("result meta",
                                   kind=ipc.OUT_KIND_META, data=payload))
        finally:
            data.close()
        return payload

    def _visualize(self, mon, field=None, axes=None, slices=None):
        """One result-view series → emits ``out(kind="series")`` and returns
        the same dict (the GUI's M8 bridge; internal, Q8). ``axes`` = two
        of x/y/z for index 2D grids; ``slices`` = pin the remaining axis
        at an index (``{axis: i}``). Full arrays — no downsampling
        (station decision 2026-11-06)."""
        data = self._results()
        try:
            payload = plot.build_series(data, mon, field=field,
                                        axes=axes, slices=slices)
            self._env.emit(ipc.out("result series",
                                   kind=ipc.OUT_KIND_SERIES, data=payload))
        finally:
            data.close()
        return payload

    # -- material verbs (implementation lives in core/material, zero terminal lines)------------

    def _source_band(self):
        """The configured **source band** as a wavelength window [m], or None.

        Lumerical's rule: the material fit range follows the simulation
        band, not the raw data range. Sources are stored as
        ``{freq_center, freq_bw}`` in Hz (2026-12-01 词汇统一); the window
        is the union of ``freq_center ± freq_bw/2`` converted to wavelength
        (min f → max λ).
        """
        try:
            cfg = self._model.to_config()
        except Exception:                                   # noqa: BLE001
            return None
        lo_hz = hi_hz = None
        for src in (cfg.get("config") or {}).get("source") or []:
            if not isinstance(src, dict):
                continue
            try:
                f0 = float(src.get("freq_center", 0.0))
                bw = float(src.get("freq_bw", 0.0))
            except (TypeError, ValueError):
                continue
            if not (f0 > 0.0):
                continue
            lo, hi = f0 - 0.5 * abs(bw), f0 + 0.5 * abs(bw)
            if not (lo > 0.0):
                lo = 0.5 * f0                    # guard a band crossing DC
            lo_hz = lo if lo_hz is None else min(lo_hz, lo)
            hi_hz = hi if hi_hz is None else max(hi_hz, hi)
        if lo_hz is None:
            return None
        return (C0 / hi_hz, C0 / lo_hz)

    def _fit_band(self, wl, band):
        """Resolve the fit window: **explicit band, verbatim**; otherwise the
        simulation source band; otherwise (no source) the data range.

        An explicit ``band`` is never second-guessed: if it holds too few
        samples the fit raises Lumerical-style ("Only N data points in band
        … widen band"), because the user asked for exactly that window. The
        *default* (source band) is a convenience, so it falls back to the
        data range when it is too sparse — and says so.
        """
        if band is not None:
            return band, None
        want = self._source_band()
        if want is None:
            return None, None
        w = np.asarray(wl, dtype=float)
        inside = int(np.count_nonzero((w >= want[0]) & (w <= want[1])))
        if inside >= 3:
            return want, None
        note = (f"source band {want[0] * 1e9:.0f}-{want[1] * 1e9:.0f} nm "
                f"covers only {inside} data point(s) — fitted over the full "
                f"data range instead; pass band= to force a window")
        return None, note

    def fit_nk(self, wl, n, k, band=None, max_poles=10,
               imaginary_weight=1.0, make_passive=False, tolerance=0.1):
        """**Single-component** nk → an ``NKFit`` (band · poles · quality ·
        warnings; the opaque pole payload lives in ``model``).

        The band defaults to the **simulation source band** (fit where you
        will simulate, as Lumerical does), falling back to the data range
        when the source band is too sparse. ``max_poles`` is the order-search
        ceiling (default 10); ``imaginary_weight`` weights the imaginary
        residual (default 1.0). Iso still goes through ``genie.assemble_nk``."""
        band, note = self._fit_band(wl, band)
        fit = core_material.fit_nk(wl, n, k, band=band,
                                   max_poles=max_poles,
                                   imaginary_weight=imaginary_weight,
                                   make_passive=make_passive,
                                   tolerance=tolerance)
        if note is not None:
            fit = dataclasses.replace(fit, warnings=tuple(fit.warnings)
                                      + (note,))
        return fit

    def assemble_nk(self, fits, name=None):
        """Per-component fit_nk results → a single material node (diagonal
        xx/yy/zz required; the off-diagonal upper triangle mounted under
        one name and mirrored to keep symmetry; rank-1 = the kernel-native
        form)."""
        return core_material.assemble_nk(fits, name=name)

    def load_nk(self, name, axis=None):
        """Local n-k library → (wl_m, n, k) (iso taken directly;
        anisotropic materials must name the axis explicitly — single
        returns directly, multiple errors out)."""
        return core_material.load_nk(name, axis=axis)

    def _fit_preview(self, name, band=None, max_poles=10, make_passive=False,
                    tolerance=0.1):
        """Library name → fit **preview** (emits ``out(kind="matfit")`` and
        returns the same payload).

        Read-only: it fits and reports the curves, it does **not** touch the
        model (the GUI's material dialog draws them; 入模走
        add_material(type='library') + fit_material). ``band`` [m] omitted →
        the fit follows the simulation source band.

        **Per-axis (L-16)**: every unique axis table gets its own entry
        (``fits: [{axes, band, summary, wl/n/k, wl_fit/n_fit/k_fit}, …]``) —
        iso = one entry with all three axes, uniaxial = two, biaxial =
        three; the GUI draws one plot per entry. Same fit knobs for every
        table (no per-axis knobs — no consumer).
        """
        tables = core_material._load_axes(name)
        seen: dict = {}
        fits: list = []
        for ax in ("x", "y", "z"):
            key = id(tables[ax])
            if key in seen:
                fits[seen[key]]["axes"].append(ax)
                continue
            wl, n, k = tables[ax]
            fit = self.fit_nk(wl, n, k, band=band, max_poles=max_poles,
                              make_passive=make_passive,
                              tolerance=tolerance)
            raw = fit.curve()                   # data points inside the band
            grid = np.linspace(fit.band[0], fit.band[1], 200)
            smooth = fit.curve(wl=grid)         # the fit on a dense grid
            seen[key] = len(fits)
            fits.append({
                "axes": [ax],
                "band": [float(fit.band[0]), float(fit.band[1])],
                "n_poles": int(fit.n_poles),
                "tolerance": float(tolerance),
                "summary": fit.summary(),
                "quality": {k2: (float(v) if isinstance(v, (int, float))
                                 else v)
                            for k2, v in fit.quality.items()},
                "warnings": [str(w) for w in fit.warnings],
                "wl": [float(x) for x in raw["wl"]],
                "n": [float(x) for x in raw["n"]],
                "k": [float(x) for x in raw["k"]],
                "wl_fit": [float(x) for x in smooth["wl"]],
                "n_fit": [float(x) for x in smooth["n_fit"]],
                "k_fit": [float(x) for x in smooth["k_fit"]],
            })
        payload = {"name": str(name), "fits": fits}
        self._env.emit(ipc.out(f"material fit {name}",
                               kind=ipc.OUT_KIND_MATFIT, data=payload))
        return payload

    def _material_library(self):
        """Local library names for the GUI picker → emits
        ``out(kind="matlib")`` and returns the same list (script / agent).

        Lives on the worker (not a host route): the host is barred from
        importing ``genie.core`` (test_host_purity), and the library is the
        one source of truth for names.
        """
        names = list(core_material.list_library_materials())
        self._env.emit(ipc.out("material library", kind=ipc.OUT_KIND_MATLIB,
                               data={"materials": names}))
        return names

    def list_library_materials(self):
        """Local library material names (sorted)."""
        return core_material.list_library_materials()

    # -- internal primitives (for driver orchestration, silent throughout)-------------------

    def _submit(self, cfg_or_cfgs=None, *, n_gpu=None):
        """Submit and return handles immediately (no staging, no waiting,
        zero terminal text; single = batch of 1, same shape as the public
        surface)."""
        return chain.submit(self._env, self._model, cfg_or_cfgs,
                            n_gpu=n_gpu)

    def _wait(self, handles):
        """Wait for a batch of jobs to reach a terminal state, collecting
        them in completion order; refreshes the progress job card during
        the wait loop (zero terminal text). Reports terminal states
        without judging — failure policy belongs to the driver layer.
        Returns ``[{job_id, state, error?}]`` (completion order)."""
        return chain.wait(self._env, handles)

    def _cancel(self, handles=None) -> None:
        """Cancel in-flight jobs (dialed straight through the gateway;
        zero terminal text). ``handles=None`` = every in-flight job of
        this f (the inflight tracked on the exec surface)."""
        chain.cancel(self._env, handles)

    # -- document commands (_save + startup restore)--

    def _dirty(self) -> bool:
        """Model fingerprint ≠ the current `.gensim`'s state.digest →
        True; no document / unreadable document = True (the mirror side of
        staging counting as one save)."""
        env = self._env
        doc = env.doc_path
        if not doc or not os.path.isfile(doc):
            return True
        try:
            state = archive.read_state(doc)
        except Exception:                   # noqa: BLE001 — no saved state to compare against
            return True
        return digest(self._model.to_document()) != state.get("digest")


    # ══════════════════════════════════════════════════════════════════
    # Q25/Q54 unified surface (docs/API-STYLE.md) — thin delegates to
    # worker.api.Surface; set is the only write channel, get the only
    # read verb (config fields + result members).
    # ══════════════════════════════════════════════════════════════════

    def add_parameter(self, name):
        return self._surface.add_parameter(name)

    def add_material(self, name, type, *, library=None):  # noqa: A002
        return self._surface.add_material(name, type, library=library)

    def add_geometry(self, name, type):  # noqa: A002
        return self._surface.add_geometry(name, type)

    def add_attribute(self, name, type="matrix_frame"):  # noqa: A002
        return self._surface.add_attribute(name, type)

    def add_analysis(self, name=None):
        return self._surface.add_analysis(name)

    def add_sweep(self, name):
        return self._surface.add_sweep(name)

    def add_structure(self, name=None, *, library=None):
        """Q12：建结构组条目（``library=`` 从随包库导入；code / inputs
        仍走 set）。"""
        return self._surface.add_structure(name, library=library)

    def build_structure(self, name):
        """Q12：显式重建（重开档后 / 手改产物漂移后收敛）。
        ``build_*`` 家族 = 构建模型（Q35 build_fdtd 同族）。"""
        return self._surface.build_structure(name)

    def add_solver(self, name=None, type=None):  # noqa: A002
        return self._surface.add_solver(name, type)


    def set(self, addr, node=None, **fields):
        return self._surface.set(addr, node, **fields)

    def get(self, addr, field=None):
        return self._surface.get(addr, field)

    def remove(self, addr):
        return self._surface.remove(addr)

    def fit_material(self, name):
        return self._surface.fit_material(name)

    def auto_grid(self, solver=None):
        """Q55：自动网格（规划在内核；详见 Surface.auto_grid）。"""
        return self._surface.auto_grid(solver=solver)

    def run_fdtd(self, *, n_gpu=None):
        return self._surface.run_fdtd(n_gpu=n_gpu)

    def build_fdtd(self, *, n_gpu=None):
        """Q35 build 预演（与 run_fdtd 成对；fdtd 专属）。"""
        return self._surface.build_fdtd(n_gpu=n_gpu)

    def run_mode(self, name="mode", *, n_gpu=None):
        return self._surface.run_mode(name, n_gpu=n_gpu)

    def run_sweep(self, name):
        return self._surface.run_sweep(name)

    def run_analysis(self, name=None, call=UNSET):
        return self._surface.run_analysis(name, call)

    def save(self, path=None):
        return self._surface.save(path)

    def open(self, path):
        return self._surface.open(path)

    def _new(self):
        """File → New 的内部桥（无用户面动词变化）：空模型 + 清文档路径。"""
        return self._surface._new()

    # payload constructors (values, not model objects)
    Drude = staticmethod(_Drude)
    Lorentz = staticmethod(_Lorentz)
    Rational = staticmethod(_Rational)


def bind(model, env) -> Genie:
    """The genie composite (exec.py only builds the binding; action
    implementations live in this package)."""
    return Genie(model, env)
