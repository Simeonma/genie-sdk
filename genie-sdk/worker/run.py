"""genie.worker.run — the genie verb surface (the manifest file: every
public action in one place; the machinery lives in chain / analysis / sweep —
the material verbs' thin-delegation pattern, generalized).

- ``genie.<solver>.run(n_gpu=None)`` (the one public run verb, Q15):
  runs the model **through one declared solver** — promote + validate →
  submit to ``/gw`` (batch of 1) → stage the ``.gensim`` → wait → inject
  → the analysis tail hook → return the job id; failure / cancel raises
  ``GenieJobError``. The fdtd default omits the wire ``solver`` field
  (legacy payloads byte-identical); any other declared name goes into
  the payload verbatim, never written back to the model (same rule as
  `
_gpu``). Composed from chain's primitives — the same machine the
  sweep driver imports (Q10: a sweep is a batched run).
- ``genie.build_fdtd()`` (Q35): the build preview — the same chain with
  ``run.build=true``, stops after build (no time steps, no analysis tail).
- Design-time preflight is **not a verb** (Q37, 2026-11-22): ``run``'s
  precheck is local and free — an invalid model raises before any network
  traffic. (The retired ``genie.validate()`` lived here.)
- The read verb is one: ``genie.get(addr[, field])`` — ambidextrous
  (config fields of the live model + result members of the ``.gensim``,
  attached to the object that produced them; Q54). The parsing semantics
  live in core/results; this surface only resolves the address and picks
  the member. The retired read verbs (results / mode_results /
  get_expansion / get_result / get_named / describe) are all folded into
  it. The result-view plot layer is gone by decision (Q67, 2026-12-03) —
  it is rebuilt from ``core/results`` against the h5 /3 containers.
- The four analysis verbs (add / update / run / delete) — thin delegates to
  ``worker.analysis``.
- The material door ``import_material`` + ``fit_material`` — thin delegates to
  ``core/material``; the research verbs that used to sit beside them
  (``fit_nk`` / ``assemble_nk`` / ``load_nk``) retired with Q139 — the
  library owns the table, the fit owns the poles, the user reads curves.
- Document commands ``_save`` / ``_open`` / ``_dirty`` (restore is
  inlined in ``Surface.open`` — a document is opened in one place).

The five terminal rows (constants) live in chain; they are re-exported
here because this file is the wording surface.
"""
from __future__ import annotations

import os

from genie import ipc, paths
from genie.core import archive
from genie.core import material as core_material
from genie.core import results as core_results
from genie.core.model import Model
from genie.core.model.draft import digest
from genie.net import TERMINAL_OK, GenieJobError

from . import chain, sweep
from .api import Drude as _Drude, Lorentz as _Lorentz, Surface, library_groups
from .chain import (ROW_ANALYSIS_FAILED, ROW_CANCELED, ROW_DONE, ROW_FAILED,
                    ROW_SUBMIT_ONE)

__all__ = ["Genie", "bind", "ROW_SUBMIT_ONE", "ROW_DONE", "ROW_FAILED",
           "ROW_CANCELED", "ROW_ANALYSIS_FAILED"]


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
    (``genie.fdtd`` — or any name declared via ``genie.add_solver``).
    Everything else — the model collections, field reads — travels
    through ``genie.get`` / ``genie.set`` / ``add_*`` / ``remove`` (Q54:
    the read-only attribute sugar is retired; Q139: ``genie.lib`` too —
    the package is one ``import genie`` away, no private channel).
    Read / material / analysis / sweep verbs + the document commands;
    **there is no cancel** — public cancel is a session-intercepted
    command, not in worker."""

    __slots__ = ("_model", "_env", "_surface")

    def __init__(self, model, env):
        object.__setattr__(self, "_model", model)
        object.__setattr__(self, "_env", env)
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

    # -- the material library (GUI bridges + the one creation door; implementation lives in core/material, zero terminal lines)----
    def _material_points(self, name):
        """Library name → its raw n-k data (no fit) → emits
        ``out(kind="matfit")`` — the **same payload shape** as
        ``get(material, "fit")`` before a fit (Q139), for a material that
        is not in the model and so has no address for ``get`` (the
        Library dialog's n/k table). Read-only: never touches the model,
        never fits."""
        payload = {"name": str(name), "params": None,
                   "fits": library_groups(name, paths.library())}
        self._env.emit(ipc.out(f"material data {name}",
                               kind=ipc.OUT_KIND_MATFIT, data=payload))
        return payload

    def _material_library(self):
        """Local library rows for the GUI pickers → emits
        ``out(kind="matlib")`` and returns the names (script / agent keep
        the plain list).

        Each row = ``{name, source}`` where source is ``user`` (lives in
        ``GENIE_HOME/library/``) or ``builtin`` (shipped; read-only).
        Lives on the worker (not a host route): the host is barred from
        importing ``genie.core`` (test_host_purity), and the library is the
        one source of truth for names.
        """
        from genie.core.material import userlib
        names = list(core_material.list_library_materials(paths.library()))
        rows = [{"name": n, "source": userlib.entry_source(n,
                                                          user_dir=paths.library())}
                for n in names]
        self._env.emit(ipc.out("material library", kind=ipc.OUT_KIND_MATLIB,
                               data={"materials": rows}))
        return names

    def _library_delete(self, name):
        """Library → delete a **user** entry (built-ins refused)."""
        from genie.core.material import userlib
        got = userlib.remove_user_entry(name, user_dir=paths.library())
        self._material_library()
        return got

    def import_material(self, name, rows, mode="iso", wl_unit="um"):
        """Create a **user** library entry from entered n-k rows (Q80;
        the one path the GUI New-material form and scripts share).
        ``rows`` = ``[wl, n, k]`` (iso) or ``[wl, nx, kx, ny, ky, nz, kz]``
        (aniso), wavelengths in ``wl_unit`` (``"um"`` | ``"nm"`` — Q139;
        the library stores µm). Emits a fresh matlib row list; built-in
        names are refused."""
        from genie.core.material import userlib
        got = userlib.save_nk(name, rows, mode=mode, user_dir=paths.library(),
                              wl_unit=wl_unit)
        self._material_library()
        return got

    def list_library_materials(self):
        """Local library material names (sorted; bundled + user library)."""
        return core_material.list_library_materials(paths.library())

    # -- internal primitives (for driver orchestration, silent throughout)-------------------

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


    def set(self, addr, **fields):
        return self._surface.set(addr, **fields)

    def get(self, addr, field=None):
        return self._surface.get(addr, field)

    def _plot_data(self, addr, *, rid=None, field=None, axes=None,
                   slices=None, component="abs", output=None):
        """GUI 画图取数桥（Q68）：一个来源地址 → 一条 ``dataset`` 环事件
        （/3 Dataset 的已切片视图）。不是公开读面——脚本读结果仍只用
        ``get``；失败也走事件（``ok: false``），不抛给 REPL。"""
        return self._surface.plot_data(
            addr, rid=rid, field=field, axes=axes, slices=slices,
            component=component, output=output)

    def dataset(self, fields, *, axes=None, dims=None, units=None):
        """结果构造器（Q67，纯计算、零模型/文档访问）：裸 data + 轴 →
        结果容器（与 monitor 结果**同一副接口**：`.fields` / `.dims` /
        `.coords(comp)` / `.units`）。analysis 配方用它出声——
        ``genie.dataset({"R": r, "T": t}, axes={"freq": f},
        units={"freq": "Hz"})``。轴声明顺序 = 数组维度序；形状不符一句
        报错，不猜。"""
        return core_results.make_dataset(fields, axes=axes, dims=dims,
                                         units=units)

    def remove(self, addr):
        return self._surface.remove(addr)

    def fit_material(self, name):
        return self._surface.fit_material(name)

    def run_fdtd(self, *, n_gpu=None, auto_grid=False):
        return self._surface.run_fdtd(n_gpu=n_gpu, auto_grid=auto_grid)

    def build_fdtd(self, *, n_gpu=None, auto_grid=False):
        """Q35 build 预演（与 run_fdtd 成对；fdtd 专属）。``auto_grid=True``
        = 同一作业里先规划段表再建格（Q55 v2：规划不是独立提交）。"""
        return self._surface.build_fdtd(n_gpu=n_gpu, auto_grid=auto_grid)

    def run_mode(self, name="mode", *, n_gpu=None):
        return self._surface.run_mode(name, n_gpu=n_gpu)

    def run_sweep(self, name, points=None):
        return self._surface.run_sweep(name, points=points)

    def switch_to_edit(self):
        """Leave the result-bound state (Q134): void the last run so the model
        can be edited again — the GUI's Edit button and scripts share this door."""
        return self._surface.switch_to_edit()

    def run_analysis(self, name=None):
        return self._surface.run_analysis(name)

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


def bind(model, env) -> Genie:
    """The genie composite (exec.py only builds the binding; action
    implementations live in this package)."""
    return Genie(model, env)
