"""genie.worker.api — the unified user surface (Q25 / Q54 / docs/API-STYLE.md).

One address grammar, one write verb, one read verb:

    genie.add_parameter / add_material / add_geometry / add_attribute /
    add_analysis / add_sweep / add_structure / add_solver /
    <solver>.add_source / add_monitor / add_mesh
    genie.set(addr, **fields)           # the ONLY write channel
    genie.get(addr[, field])            # the ONLY read verb — two tables
    genie.remove(addr)
    genie.fit_material(name)            # explicit library fit
    genie.run_fdtd() / run_mode(name) / build_fdtd() / build_structure(name) /
    run_sweep(name) / run_analysis(name)
    genie.save(path=None) / open(path)

``get`` is **ambidextrous**: the field is looked up in the object's config
fields (the live model) first, then in its **result members** (the
``.gensim``) — results attach to the object that produced them:

    genie.get('fdtd.tr')               # config snapshot (dict)
    genie.get('fdtd.tr', 'freq_center')# config field (live model)
    genie.get('fdtd.tr', 'Ex')         # result field (the .gensim h5)
    genie.get('fdtd.tr', 'result')     # the whole domain object
    genie.get('fdtd.tr', 'expansion')  # the mode-expansion result
    genie.get('mode', 'modes')         # mode solver: ModeSweepResult
    genie.get('analysis.Q', 'output')  # analysis: the Dataset output (h5 /3)

The two tables are disjoint by naming guard (config names vs physics
component names); a miss on both is one line listing both tables.

Addresses are ``<family>.<name>`` for top-level objects, ``<solver>`` for a
solver itself, ``<solver>.<name>`` for its children (sources, monitors,
mesh objects; one shared namespace per solver), and ``global_source`` for
the document-level global source singleton (Q50). Q30: the base grid
dx/dy/dz lives on the solver's domain; ``add_mesh`` creates named
refinement boxes.
"""
from __future__ import annotations

import copy
import dataclasses
import io
import os
import re
from pathlib import Path

import numpy as np

from genie import ipc, paths
from genie.core import archive
from genie.core import material as core_material
from genie.core import results as core_results
from genie.core import structurelib as core_structurelib
from genie.core.model import Model
from genie.core.model.draft import digest
from genie.net import GenieJobError

from . import analysis, chain, structure as structure_mod, sweep as sweep_mod
from .chain import (ROW_ANALYSIS_FAILED, ROW_CANCELED, ROW_DONE, ROW_FAILED,
                    ROW_SUBMIT_ONE)
from genie.net import TERMINAL_OK

#: one address segment: letters/digits/underscore/hyphen, must not contain '.'
_SEG = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")

#: top-level families of the user surface
_FAMILIES = ("parameter", "material", "geometry", "attribute", "analysis",
             "sweep", "structure")

#: Target kinds that shape the **model** (Q134): while a live result is
#: bound to the model these are locked — `get('fdtd.refl')` reads results
#: through model objects, so the model must stay the one the result was
#: computed from. Analysis (re-working stored results), sweep definitions
#: and structures stay open. Key = `genie.switch_to_edit()`.
_MODEL_KINDS = frozenset({"parameter", "material", "geometry", "attribute",
                           "solver", "source", "monitor", "mesh",
                           "global_source", "global_monitor"})

#: material types accepted by ``add_material`` (wire type in parentheses)
_MAT_TYPES = {"const": "const", "lorentz": "lorentz", "library": "lorentz"}

#: attribute types accepted by ``add_attribute`` (one path: named frame)
_ATTR_TYPES = {"matrix_frame"}

#: geometry types → wire kinds (same name on both sides)
_GEO_TYPES = {"box", "sphere", "cylinder", "ngon_z", "polygon_z",
              "ellipse_z", "ring_z"}

#: source / monitor types → wire kinds
_SRC_TYPES = {"plane_wave", "soft_source", "gaussian_beam", "mode"}
_MON_TYPES = {"time", "freq", "index"}

#: solver-flattened fields: user name → (section, wire field). Q30: the
#: base grid dx/dy/dz lives on domain; the caps (max_refinement /
#: min_cells) are deleted from the language. Q31: per-axis spacing
#: tables (mutually exclusive with dx — auto_grid writes them).
#: 放置词汇 v2（2.0.6a1）：x/y/z_range → center + size（站长拍断代）。
_SOLVER_FIELDS = {
    "center": ("domain", "center"), "size": ("domain", "size"),
    "total_time": ("domain", "total_time"),
    "cfl": ("domain", "cfl"), "boundary": ("domain", "boundary"),
    "dx": ("domain", "dx"), "dy": ("domain", "dy"), "dz": ("domain", "dz"),
    "x_spacing": ("domain", "x_spacing"),
    "y_spacing": ("domain", "y_spacing"),
    "z_spacing": ("domain", "z_spacing"),
}

#: temporal source/monitor 别名层已删（2026-12-01 词汇统一）：freq_center
#: / freq_bw / freq_n 就是 wire 本名——此前 freq(=center)/bandwidth 与
#: monitor 嵌套 freq={center,bw,n} 的三套拼法全部收敛到这一套。

_SEVERITY = "error"


class _Target:
    """One resolved address: kind + the thing + how to read/write its fields."""

    __slots__ = ("kind", "family", "name", "obj", "solver")

    def __init__(self, kind, family, name, obj=None, solver=None):
        self.kind = kind          # parameter|material|geometry|analysis|sweep|
        #                           solver|source|monitor|mesh
        self.family = family      # address prefix as typed (may be None)
        self.name = name
        self.obj = obj
        self.solver = solver

    def addr(self):
        if self.kind == "solver":
            return self.name
        if self.family:
            return f"{self.family}.{self.name}"
        return self.name


def library_groups(name, user_dir):
    """Library name → the raw n-k data grouped by **unique table**
    (iso = one group owning x/y/z; uniaxial = two; biaxial = three —
    Q39 identity de-dup). The one grouping for every material read:
    ``[{axes, wl, n, k}]``, lists of floats, metres."""
    tables = core_material._load_axes(name, user_dir=user_dir)
    groups: list = []
    seen: dict = {}
    for ax in ("x", "y", "z"):
        tab = tables[ax]
        if id(tab) not in seen:
            seen[id(tab)] = len(groups)
            groups.append({"axes": [ax], "wl": [float(x) for x in tab[0]],
                           "n": [float(x) for x in tab[1]],
                           "k": [float(x) for x in tab[2]]})
        else:
            groups[seen[id(tab)]]["axes"].append(ax)
    return groups


def fit_params(meta):
    """The knobs a fit ran with (the ``params`` half of the payload)."""
    band = meta.get("band")
    return {
        "band": [float(band[0]), float(band[1])] if band else None,
        "tolerance": float(meta.get("tolerance", 0.1)),
        "max_poles": int(meta.get("max_poles", 10)),
        "make_passive": bool(meta.get("make_passive", False)),
    }


def fit_payload(name, groups, meta):
    """(name, [(axes, NKFit)], meta) → the ``matfit`` event payload —
    the one shape behind the material card's plot **and** the public
    read ``get(addr, "fit")`` (Q139: GUI and API are the same surface).

    Every unique table gets
    ``{axes, band, n_poles, tolerance, summary, quality, warnings,
    wl/n/k (raw data inside the band), wl_fit/n_fit/k_fit (dense grid)}``
    plus the knobs it ran with in ``params`` — the GUI draws the plot
    from this one payload and never fits a second time for it.
    """
    fits = []
    for axes, fit in groups:
        raw = fit.curve()
        grid = np.linspace(fit.band[0], fit.band[1], 200)
        smooth = fit.curve(wl=grid)
        fits.append({
            "axes": list(axes),
            "band": [float(fit.band[0]), float(fit.band[1])],
            "n_poles": int(fit.n_poles),
            "tolerance": float(meta.get("tolerance", 0.1)),
            "summary": fit.summary(),
            "quality": {k: (float(v) if isinstance(v, (int, float)) else v)
                        for k, v in fit.quality.items()},
            "warnings": [str(w) for w in fit.warnings],
            "wl": [float(x) for x in raw["wl"]],
            "n": [float(x) for x in raw["n"]],
            "k": [float(x) for x in raw["k"]],
            "wl_fit": [float(x) for x in smooth["wl"]],
            "n_fit": [float(x) for x in smooth["n_fit"]],
            "k_fit": [float(x) for x in smooth["k_fit"]],
        })
    return {
        "name": str(name),
        "params": fit_params(meta),
        "fits": fits,
    }


class Surface:
    """The user-facing surface bound to one model + session env."""

    __slots__ = ("_model", "_env", "_state")

    def __init__(self, model, env):
        state = getattr(env, "api_state", None)
        if state is None:
            state = {"mat_meta": {}}
            env.api_state = state
        object.__setattr__(self, "_model", model)
        object.__setattr__(self, "_env", env)
        object.__setattr__(self, "_state", state)

    # state kept on the exec env (a fresh Genie is bound on every exec)
    @property
    def _mat_meta(self):
        return self._state["mat_meta"]

    # ══════════════════════════════════════════════════════════════
    # address parsing / resolution
    # ══════════════════════════════════════════════════════════════

    @staticmethod
    def _check_name(name, what="object"):
        if not isinstance(name, str) or not _SEG.fullmatch(name):
            raise ValueError(
                f"{what} name {name!r} is invalid: letters / digits / '_' / '-' "
                f"only, must start with a letter, no '.' (the address "
                f"separator)")
        if name == "global_source":
            raise ValueError(
                "'global_source' is reserved for the document-level global "
                "source singleton")
        if name == "global_monitor":
            raise ValueError(
                "'global_monitor' is reserved for the document-level global "
                "monitor singleton")

    def _family_members(self, family):
        """family → {name: obj/tuple} (live view)."""
        m = self._model
        if family == "parameter":
            return {k: ("parameter", k) for k in m.parameters}
        if family == "material":
            return {it.name: it for it in m._materials}
        if family == "attribute":
            return {it.name: it for it in m._attributes}
        if family == "geometry":
            return {it.name: it for it in m._geometry}
        if family == "analysis":
            return {k: {"script": (v or {}).get("script")}
                    for k, v in self._env.analysis.items()}
        if family == "sweep":
            return {k: v for k, v in self._env.sweeps.items()}
        if family == "structure":
            return {k: v for k, v in
                    self._env.structures.items()}
        return {}

    def _solver_children(self, solver):
        """solver → {name: _Target} for sources / monitors / mesh objects."""
        env = self._model.envelope(solver)
        out = {}
        src = getattr(env, "_source", None)
        mon = getattr(env, "_monitor", None)
        if src is not None:
            for it in src:
                out[it.name] = _Target("source", solver, it.name, it, solver)
        if mon is not None:
            for it in mon:
                out[it.name] = _Target("monitor", solver, it.name, it, solver)
        meshes = getattr(env, "meshes", None)     # fdtd + mode (Q30)
        if meshes is not None:
            for it in meshes._items:
                out[it.name] = _Target("mesh", solver, it.name, it, solver)
        return out

    def _all_candidates(self):
        """{short name: [_Target, ...]} across every family + solver child."""
        cands: dict = {}

        def push(t):
            cands.setdefault(t.name, []).append(t)

        for fam in _FAMILIES:
            for nm, obj in self._family_members(fam).items():
                push(_Target(fam, fam, nm, obj))
        for sname in self._model._solvers:
            push(_Target("solver", None, sname, self._model.envelope(sname)))
            for nm, t in self._solver_children(sname).items():
                push(t)
        return cands

    def _guard_result_bound(self) -> None:
        """Q134: model writes are refused while a live result is bound to
        the model (archive.binds_result over the document's run history —
        read on every write, no cache: a stale cache once let the first
        write after a run slip through). The key is `genie.switch_to_edit()`."""
        doc = getattr(self._env, "doc_path", None)
        if doc and os.path.isfile(doc) and chain.has_live_result(doc):
            raise RuntimeError(
                "results are bound to the model — call "
                "genie.switch_to_edit() first (the run's results were "
                "computed from the model as it was)")

    def _resolve(self, addr):
        if "." in addr:
            fam, _, name = addr.partition(".")
            if fam in self._model._solvers:                 # solver child
                child = self._solver_children(fam).get(name)
                if child is None:
                    raise ValueError(
                        f"address {addr!r}: {fam} has no object named {name!r} "
                        f"(existing: {self._names_hint(self._solver_children(fam))})")
                return child
            if fam not in _FAMILIES:
                raise ValueError(
                    f"address {addr!r}: unknown family {fam!r} "
                    f"(expected one of: {', '.join(_FAMILIES)}; or a solver name)")
            members = self._family_members(fam)
            if name not in members:
                raise ValueError(
                    f"address {addr!r}: {fam} has no object named {name!r} "
                    f"(existing: {self._names_hint(members)})")
            return _Target(fam, fam, name, members[name])
        if addr == "global_source":                         # 全局 source 设置（文档级）
            return _Target("global_source", None, addr, self._model)
        if addr == "global_monitor":                        # 全局 monitor 设置（文档级，B 案）
            return _Target("global_monitor", None, addr, self._model)
        if addr in self._model._solvers:                    # the solver itself
            return _Target("solver", None, addr, self._model.envelope(addr))
        cands = self._all_candidates().get(addr, [])
        if not cands:
            raise ValueError(f"address {addr!r}: no object with that name")
        if len(cands) > 1:
            alts = ", ".join(t.addr() for t in cands)
            raise ValueError(
                f"address {addr!r} is ambiguous ({len(cands)} objects); "
                f"use the full form: {alts}")
        return cands[0]

    @staticmethod
    def _names_hint(members):
        names = sorted(members)[:12]
        more = "" if len(members) <= 12 else ", …"
        return ", ".join(names) + more if names else "none"

    # ══════════════════════════════════════════════════════════════
    # creation verbs (identity + type only)
    # ══════════════════════════════════════════════════════════════

    def _ensure_free(self, name, family):
        if family not in ("analysis", "sweep", "structure"):
            self._guard_result_bound()           # Q134: adding reshapes the model
        self._check_name(name)
        if name in self._family_members(family):
            raise ValueError(f"{family}.{name} already exists")

    def add_parameter(self, name):
        self._ensure_free(name, "parameter")
        self._model.parameters[name] = None
        return f"parameter.{name}"

    def add_material(self, name, type, *, library=None):  # noqa: A002
        self._ensure_free(name, "material")
        if type not in _MAT_TYPES:
            raise ValueError(
                f"material type {type!r} is invalid (expected: const | lorentz "
                f"| library)")
        if type == "library":
            if not isinstance(library, str) or not library:
                raise ValueError(
                    f"add_material(type='library') needs library=<name>, e.g. "
                    f"library='Si'")
            if library not in core_material.list_library_materials(
                    paths.library()):
                raise ValueError(
                    f"library {library!r} is not in the local n-k library "
                    f"(use genie.list_library_materials())")
        self._model.materials.add(_MAT_TYPES[type], name)
        self._tag_owner("material", name)
        if type == "library":
            self._mat_meta[name] = {"library": library, "band": None,
                                    "window_kind": "wavelength",
                                    "tolerance": 0.1, "max_poles": 10,
                                    "imaginary_weight": 1.0,
                                    "make_passive": True, "quality": None}
        return f"material.{name}"

    def add_geometry(self, name, type):  # noqa: A002
        self._ensure_free(name, "geometry")
        if type not in _GEO_TYPES:
            raise ValueError(
                f"geometry type {type!r} is invalid (expected: "
                f"{', '.join(sorted(_GEO_TYPES))})")
        self._model.geometry.add(type, name)
        self._tag_owner("geometry", name)
        return f"geometry.{name}"

    def add_attribute(self, name, type="matrix_frame"):  # noqa: A002
        """Named, reusable object attribute (today: ``matrix_frame``)."""
        self._ensure_free(name, "attribute")
        if type not in _ATTR_TYPES:
            raise ValueError(
                f"attribute type {type!r} is invalid (expected: "
                f"{', '.join(sorted(_ATTR_TYPES))})")
        self._model.attributes.add(type, name)
        return f"attribute.{name}"

    def add_analysis(self, name=None):
        if name is None:                       # GUI 便利：分析/分析_2 …
            taken = self._env.analysis
            name = "analysis"
            i = 1
            while name in taken:
                i += 1
                name = f"analysis_{i}"
        self._ensure_free(name, "analysis")
        analysis.add_verb(self._env, name)          # creates the empty recipe
        return f"analysis.{name}"

    def add_sweep(self, name):
        self._ensure_free(name, "sweep")
        self._env.sweeps[name] = {"parameters": {}, "mode": "product",
                                  "n_gpu": None, "on_failure": "continue"}
        sweep_mod.sync_sweeps(self._env)
        return f"sweep.{name}"

    def _tag_owner(self, family, name):
        """Q12 owner accounting: while a structure build runs
        (``env._structure_ctx``), every geometry / material the add verbs
        create is stamped with the active structure's name — the foreign
        key on the child (rebuild = delete same-owner + regenerate)."""
        owner = getattr(self._env, structure_mod.CTX_ATTR, None)
        if owner is None:
            return
        item = self._family_members(family).get(name)
        if item is not None:
            item.owner = owner

    def add_structure(self, name=None, *, library=None):
        """Q12：建结构组条目。``library`` 给定时从随包库导入（清单 =
        默认 inputs；脚本是**纯脚本正文**——直接跑，无 def 包裹；装齐即
        build）。省 name = 自动名（structure / structure_2 …）。先解析
        库条目、后动注册表——未知库名不留半条目。"""
        entry = None
        if library is not None:
            if name is not None and name != library:
                raise ValueError(
                    f"add_structure(name={name!r}, library={library!r}): "
                    f"the name must equal the library entry")
            name = library
            entry = core_structurelib.load_structure_entry(library)
        if name is None:                     # GUI 便利：structure/structure_2 …
            taken = self._env.structures
            name = "structure"
            i = 1
            while name in taken:
                i += 1
                name = f"structure_{i}"
        self._ensure_free(name, "structure")
        structure_mod.add_verb(self._env, name)
        if entry is not None:
            parsed = structure_mod.parse_entry(entry["script"], name)
            self._env.structures[name]["script"] = entry["script"]
            self._env.structures[name]["inputs"] = {
                p: entry["inputs"].get(p) for p in parsed["params"]}
            structure_mod.sync_structures(self._env)
            structure_mod.build(self._env, name)
        return f"structure.{name}"

    def add_solver(self, name=None, type=None):  # noqa: A002
        self._guard_result_bound()               # Q134
        type = type or name
        if type not in ("fdtd", "mode"):
            raise ValueError(f"solver type {type!r} is invalid (expected: "
                             f"fdtd | mode)")
        if name is None:
            # GUI buttons / 终端便利：省 name = 自动唯一实例名
            # (mode, mode_2, mode_3, ...) — the naming rule lives here,
            # not in the caller.
            taken = self._model._solvers
            name = type
            i = 1
            while name in taken:
                i += 1
                name = f"{type}_{i}"
        self._check_name(name)
        self._model.add_solver(name, type)
        return name

    def solver(self, name):
        """The solver-child creation handle (``genie.fdtd.add_source(...)``)."""
        return _SolverChildren(self, name)

    # ══════════════════════════════════════════════════════════════
    # the single write channel
    # ══════════════════════════════════════════════════════════════

    def set(self, addr, **fields):
        """The one write channel: keyword fields (Q139 — the whole-node
        material exception is retired with the research verbs; a library
        material's poles are the fit's business, a hand-built one takes
        ``poles=[genie.Drude(...), genie.Lorentz(...)]`` like any field)."""
        t = self._resolve(addr)
        if t.kind in _MODEL_KINDS:
            self._guard_result_bound()           # Q134: writes only
        if not fields:
            raise ValueError(f"set({addr!r}): no fields given")
        writer = getattr(self, f"_set_{t.kind}")
        writer(t, fields)
        return t.addr()

    # -- per-kind writers ------------------------------------------------

    def _set_parameter(self, t, fields):
        self._only(t, fields, {"value"})
        val = fields["value"]
        if not isinstance(val, (int, float, str)):
            raise ValueError(
                f"{t.addr()}.value: expected a number or an expression "
                f"string, got {type(val).__name__}")
        self._model.parameters[t.name] = val
        # 参数写的伴生重建（2026-12-01 站长拍）：结构输入的表达式引用
        # 参数表，值变了结构要重跑（rebuild_all 全量、失败记 status 不炸）。
        structure_mod.rebuild_all(self._env)

    def _set_global_source(self, t, fields):
        """The document-level global source values: the genuinely shared trio
        (freq_center / freq_bw / delay — 2026-12-01 词汇统一). Which sources
        follow it is each source's own ``use_global`` slot; ``phase`` /
        ``amplitude`` are per-source properties and stay on the source
        (2026-11-30 站长两拍)."""
        self._only(t, fields, {"freq_center", "freq_bw", "delay"})
        gs = self._model._global_source
        for k, v in fields.items():
            if not isinstance(v, (int, float, str)):
                raise ValueError(
                    f"{t.addr()}.{k}: expected a number or an expression "
                    f"string, got {type(v).__name__}")
            gs[k] = v

    def _set_global_monitor(self, t, fields):
        """The document-level global monitor values (B 案, 2026-11-28):
        measurement spectrum + point count + apodize. Followership is each
        freq monitor's own ``use_global`` slot (2026-11-30 站长拍).
        ``spectrum_from_source``（拍 A，同日）：布尔——成员频段跟
        global_source 走（默认 on = 借源侧频段）。"""
        self._only(t, fields, {"freq_center", "freq_bw", "freq_n", "apodize",
                               "spectrum_from_source"})
        gm = self._model._global_monitor
        for k, v in fields.items():
            if k == "spectrum_from_source":
                if not isinstance(v, bool):
                    raise ValueError(
                        f"{t.addr()}.spectrum_from_source: expected a "
                        f"boolean, got {type(v).__name__}")
                gm["spectrum_from_source"] = v
                continue
            if k == "apodize":
                if v is None:
                    gm.pop("apodize", None)   # None = 无窗（矩形）
                    continue
                if not isinstance(v, dict):
                    raise ValueError(
                        f"{t.addr()}.apodize: expected a dict "
                        f"(side/time_window/width)")
                gm["apodize"] = v
                continue
            if not isinstance(v, (int, float, str)):
                raise ValueError(
                    f"{t.addr()}.{k}: expected a number or an expression "
                    f"string, got {type(v).__name__}")
            gm[k] = v

    def _set_material(self, t, fields):
        draft = t.obj
        meta = self._mat_meta.get(t.name)
        allowed = set(getattr(type(draft), "model_fields", {}))
        if meta is not None:
            allowed |= {"library", "band", "window_kind", "tolerance",
                        "max_poles", "imaginary_weight", "make_passive"}
        self._only(t, fields, allowed)
        for k, v in fields.items():
            if meta is not None and k in ("library", "band", "window_kind",
                                          "tolerance", "max_poles",
                                          "imaginary_weight", "make_passive"):
                if k == "library":
                    if v not in core_material.list_library_materials(
                            paths.library()):
                        raise ValueError(
                            f"{t.addr()}.library: {v!r} is not in the local "
                            f"n-k library")
                meta[k] = v
                meta["quality"] = None          # invalidate the fit
                meta.pop("fits", None)          # …and its curves (Q139)
                continue
            setattr(draft, k, v)

    def _set_geometry(self, t, fields):
        draft = t.obj
        self._only(t, fields, set(type(draft).model_fields))
        for k, v in fields.items():
            if k == "material" and v is not None:
                if v not in self._family_members("material"):
                    raise ValueError(
                        f"{t.addr()}.material: material {v!r} not found "
                        f"(existing: {self._names_hint(self._family_members('material'))})")
            if k == "attribute" and v is not None:
                if v not in self._family_members("attribute"):
                    raise ValueError(
                        f"{t.addr()}.attribute: attribute {v!r} not found "
                        f"(existing: {self._names_hint(self._family_members('attribute'))})")
            setattr(draft, k, v)

    def _set_attribute(self, t, fields):
        draft = t.obj
        self._only(t, fields, set(type(draft).model_fields))
        for k, v in fields.items():
            setattr(draft, k, v)

    def _set_solver(self, t, fields):
        env = t.obj
        for k, v in fields.items():
            if k == "name":
                # 名字是字段（身份是 id，2026-11-25）：改名走同一条写通道
                self._model.rename_solver(t.name, v)
                continue
            if "." in k:                  # nested path (GUI boundary edits)
                node, attr = env, None
                parts = k.split(".")
                for part in parts[:-1]:
                    if isinstance(node, dict):
                        node = node.setdefault(part, {})
                    else:
                        node = getattr(node, part)
                        if node is None:
                            raise ValueError(f"{t.addr()}.{k}: no parent "
                                             f"object {part!r}")
                attr = parts[-1]
                if isinstance(node, dict):
                    node[attr] = v
                else:
                    setattr(node, attr, v)
                continue
            if hasattr(env, "_FIELDS") and k in env._FIELDS:
                # 包络自有字段优先（mode：boundary 在 ModeConfigSpec 顶层，
                # 不在 domain——_SOLVER_FIELDS 的 domain.boundary 是 fdtd
                # 形状，先查包络才不会把 mode 的边界写进 domain）
                setattr(env, k, v)
                continue
            if k in _SOLVER_FIELDS:
                section, wire = _SOLVER_FIELDS[k]
                setattr(getattr(env, section), wire, v)
                continue
            if k in getattr(type(env.domain), "model_fields", {}):
                setattr(env.domain, k, v)
                continue
            raise ValueError(
                f"unknown field {k!r} on solver {t.addr()!r} — fields: "
                f"{', '.join(sorted(_SOLVER_FIELDS))} (or a dotted path)")

    #: 写这些字段 = source 要自己的时域值 → 退出全局继承（GUI 同语义：
    #: Use global on 时 Spectrum/Temporal 表不渲染，能编就是独立态）。
    #: 2026-12-01 词汇统一：freq_center/freq_bw 即 wire 本名——别名层
    #: （freq/bandwidth → wire）已随统一删除，一条路。
    _TEMPORAL_FIELDS = {"freq_center", "freq_bw", "delay", "phase",
                        "amplitude"}

    def _set_source(self, t, fields):
        draft = t.obj
        self._only(t, fields, set(type(draft).model_fields))
        for k, v in fields.items():
            setattr(draft, k, v)

    def _set_monitor(self, t, fields):
        draft = t.obj
        # freq_center/freq_bw/freq_n 即 wire 平铺本名（2026-12-01 统一；
        #: 此前的 _MON_BAND 别名 + 嵌套 freq dict 合并已删）
        self._only(t, fields, set(type(draft).model_fields))
        from ..core.model.handle import ModeEnvelope
        for k, v in fields.items():
            if k == "mode_expansion" and isinstance(v, dict) \
                    and "mode_solver" in v:
                ref = dict(v)
                name = ref["mode_solver"]
                env = self._model.envelope(name)
                if not isinstance(env, ModeEnvelope):
                    raise ValueError(
                        f"mode_expansion.mode_solver={name!r} is kind "
                        f"{getattr(env, 'kind', 'fdtd')!r}, not 'mode'")
                extra = set(ref) - {"mode_solver", "freq"}
                if extra:
                    raise ValueError(
                        f"mode_expansion reference has unknown key(s) "
                        f"{sorted(extra)} (only mode_solver / freq)")
                object.__setattr__(draft, "_mode_expansion_ref",
                                   {**ref, "mode_solver_id": env.id})
                continue
            if k == "mode_expansion":
                object.__setattr__(draft, "_mode_expansion_ref", None)
            setattr(draft, k, v)
        # 显式写频谱三键或 apodize = 退出全局 monitor（同 source 的
        # Use global 语义：写即独立）
        if set(fields) & ({"freq_center", "freq_bw", "freq_n", "apodize"}):
            gm = self._model._global_monitor
            ids = gm.get("monitors") or []
            if draft.id in ids:
                gm["monitors"] = [x for x in ids if x != draft.id]

    def _set_mesh(self, t, fields):
        draft = t.obj
        self._only(t, fields, set(type(draft).model_fields))
        for k, v in fields.items():
            setattr(draft, k, v)

    def _set_analysis(self, t, fields):
        """分析写通道（Q67：与结构组同形——签名 = 输入表，值住文档）：
        ``script=<文本或 .py 路径>``（整份函数导入，门在此）；其余键 = 输入
        值（名必须在签名里，未知名一句话拒）。写不跑——产物是档案，不是
        模型状态。"""
        fields = dict(fields)
        val = fields.pop("script", None)
        if val is not None:
            if not isinstance(val, str) or not val.strip():
                raise ValueError(f"{t.addr()}.script: expected source text "
                                 f"or a .py file path")
            code, src = val, None
            if "\n" not in val and val.endswith(".py"):
                if not Path(val).is_file():
                    raise ValueError(
                        f"{t.addr()}.script: cannot read analysis script "
                        f"file {val!r}")
                code = Path(val).read_text(encoding="utf-8")
                src = val
            analysis.set_code(self._env, t.name, code, src)
            self._state.setdefault("sources", {})[t.name] = src
        if fields:
            analysis.set_inputs(self._env, t.name, fields)

    def _set_sweep(self, t, fields):
        """定义字段写腿（parameters / mode / n_gpu / on_failure）+ **改名**
        （``name=``，2026-12-01 站长拍：树上双击改——与其余对象同一条
        ``set(addr, name=…)`` 通道，名字规则复用 add 的同一个校验器）。"""
        self._only(t, fields, {"parameters", "mode", "n_gpu", "on_failure",
                              "name"})
        rec = dict(self._env.sweeps[t.name])
        new_name = fields.pop("name", None)
        for k, v in fields.items():
            if k == "parameters":
                if not isinstance(v, dict) or not v:
                    raise ValueError(
                        f"{t.addr()}.parameters: expected a non-empty "
                        f"{{parameter: [values, ...]}} dict")
                missing = [p for p in v if p not in self._model.parameters]
                if missing:
                    raise ValueError(
                        f"{t.addr()}.parameters: unknown parameter(s) "
                        f"{missing} (existing: {self._names_hint(self._family_members('parameter'))})")
            rec[k] = v
        # same rules as the definition path (shape / mode / 512-point cap)
        if rec.get("parameters"):
            rec["parameters"] = sweep_mod.validate_def(
                rec["parameters"], mode=rec.get("mode", "product"),
                on_failure=rec.get("on_failure", "continue"))
        name = t.name
        if new_name is not None:
            nn = sweep_mod.validate_name(new_name)
            if nn != t.name:
                if nn in self._env.sweeps:
                    raise ValueError(
                        f"{t.addr()}.name: {nn!r} already exists "
                        f"(existing: {sorted(self._env.sweeps)})")
                self._env.sweeps.pop(t.name, None)
                name = nn
        self._env.sweeps[name] = rec
        sweep_mod.sync_sweeps(self._env)

    def _set_structure(self, t, fields):
        """Q12 写通道（A 案：档内是**完整函数文本**）：

        - ``script=<文本或 .py 路径>``：整份函数导入（头部的参数表回填
          输入表；已有同名输入值保留，新参数置 None=未填）；
        - ``body=<函数体文本>``：GUI 脚本格的写腿——按**当前输入表**的
          参数重写函数头，只换体；
        - ``<param>=<值>``：写参数值（参数名 = 函数头形参，不一致即
          重写头部）；``None`` = 删除该参数（头部随之收缩）。

        写即重建：script 非空即 build（缺值=None 的参数 quiet 拒绝——
        见 structure.build）。"""
        entry = self._env.structures[t.name]
        fields = dict(fields)
        if "name" in fields:
            new = fields.pop("name")
            if not isinstance(new, str) or not _SEG.fullmatch(new):
                raise ValueError(
                    f"{t.addr()}.name: invalid structure name {new!r} "
                    f"(letters / digits / '_' / '-' only, no '.')")
            if new != t.name:
                if new in self._env.structures:
                    raise ValueError(
                        f"structure {new!r} already exists")
                code = entry.get("script") or ""
                if code:
                    parsed = structure_mod.parse_entry(code, t.name)
                    entry["script"] = structure_mod.compose_script(
                        new, list(entry.get("inputs") or {}),
                        parsed["body"])
                # 产物的 owner = 结构名（外键在子侧）——改名即同时改外键，
                # 否则重跑找不到旧产物、remove 也删不干净
                for coll in (self._model._geometry, self._model._materials):
                    for it in coll:
                        if getattr(it, "owner", None) == t.name:
                            it.owner = new
                self._env.structures[new] = entry
                del self._env.structures[t.name]
                status = self._env.structure_status or {}
                if t.name in status:
                    status[new] = status.pop(t.name)
                log = self._env.structure_log or {}
                if t.name in log:
                    log[new] = log.pop(t.name)
                structure_mod.sync_structures(self._env)
                if entry.get("script"):
                    structure_mod.build(self._env, new)
                return f"structure.{new}"
        pos = fields.pop("position", None)
        if pos is not None:
            ok = (isinstance(pos, (list, tuple)) and len(pos) == 3
                  and all(isinstance(v, (int, float))
                          and not isinstance(v, bool) for v in pos))
            if not ok:
                raise ValueError(
                    f"{t.addr()}.position: expected [x, y, z] numbers in "
                    f"metres, got {pos!r}")
            entry["position"] = [float(v) for v in pos]
        if "enabled" in fields:
            en = fields.pop("enabled")
            if en is not None and not isinstance(en, bool):
                raise ValueError(
                    f"{t.addr()}.enabled: expected True / False / None, "
                    f"got {en!r}")
            entry["enabled"] = en
        if "script" in fields:
            val = fields.pop("script")
            if not isinstance(val, str) or not val.strip():
                raise ValueError(
                    f"{t.addr()}.script: expected function text or a .py "
                    f"file path")
            code = val
            if "\n" not in val and val.endswith(".py"):
                if not Path(val).is_file():
                    raise ValueError(
                        f"{t.addr()}.script: cannot read structure script "
                        f"file {val!r}")
                code = Path(val).read_text(encoding="utf-8")
            parsed = structure_mod.parse_entry(code, t.name)
            old = entry.get("inputs") or {}
            entry["script"] = code
            entry["inputs"] = {p: old.get(p) for p in parsed["params"]}
        if "body" in fields:
            body = fields.pop("body")
            if not isinstance(body, str):
                raise ValueError(f"{t.addr()}.body: expected text")
            params = list(entry.get("inputs") or {})
            entry["script"] = structure_mod.compose_script(
                t.name, params, body)
        if fields:
            for k in fields:
                if not re.fullmatch(r"[A-Za-z_]\w*", k):
                    raise ValueError(
                        f"{t.addr()}.{k}: input names must be Python "
                        f"identifiers (they become the function's "
                        f"parameters)")
            for k, v in fields.items():
                if v is None:                 # None = 删除参数
                    entry.setdefault("inputs", {}).pop(k, None)
                    continue
                if not isinstance(v, (str, bool, int, float, list, dict)):
                    raise ValueError(
                        f"{t.addr()}.{k}: input values must be scalar / "
                        f"str / list / dict, got {type(v).__name__}")
                entry.setdefault("inputs", {})[k] = v
            if entry.get("script"):
                parsed = structure_mod.parse_entry(entry["script"], t.name)
                entry["script"] = structure_mod.compose_script(
                    t.name, list(entry.get("inputs") or {}), parsed["body"])
        structure_mod.sync_structures(self._env)
        if entry.get("script"):
            try:
                structure_mod.build(self._env, t.name)
            except RuntimeError as e:
                if "needs input(s)" not in str(e):
                    raise
                # 缺值参数：只记账（表格逐行填值时不该每一步都报错）

    @staticmethod
    def _only(t, fields, allowed):
        bad = [k for k in fields if k not in allowed]
        if bad:
            raise ValueError(
                f"unknown field {bad[0]!r} on {t.kind} {t.addr()!r} — "
                f"fields: {', '.join(sorted(allowed))}")

    # ══════════════════════════════════════════════════════════════
    # the single read verb (config fields + result members, Q54)
    # ══════════════════════════════════════════════════════════════

    def get(self, addr, field=None):
        """One read verb, two tables: the field is looked up in the
        object's config fields (the live model) first, then in its result
        members (the ``.gensim``) — results attach to the object that
        produced them. A miss on both is one line listing both tables."""
        t = self._resolve(addr)
        snap = getattr(self, f"_get_{t.kind}")(t)
        if field is None:
            return snap
        # 标量快照（参数值 = np.float64 等）没有容器语义——`field in snap`
        # 在这里炸 TypeError（L-78：'numpy.float64' object is not
        # iterable）；非 dict 快照直接走 miss 路（一句话列两表，不崩）。
        if isinstance(snap, dict) and field in snap:
            return snap[field]
        if t.kind == "monitor":
            if field == "result":
                return self._read_current(
                    lambda d: self._mon_getter(d, t)(t.name))
            if field == "expansion":
                return self._read_current(lambda d: d.get_expansion(t.name))
            def pick(d):
                obj = self._mon_getter(d, t)(t.name)
                if field in obj.fields:
                    return obj.fields[field]
                if not field.startswith("_") and hasattr(obj, field):
                    return getattr(obj, field)
                raise ValueError(self._miss_msg(t, field))
            return self._read_current(pick)
        if t.kind == "solver":
            from ..core.model.handle import ModeEnvelope
            if isinstance(t.obj, ModeEnvelope) and field == "modes":
                return self._read_current(lambda d: d.get_modes())
            raise ValueError(self._miss_msg(t, field))
        # 未写的 enabled 快照里不出现（None = 照常参与）——读它给 True，
        # 否则"查这个对象开没开"会在未写时报 unknown field（2026-11-30）。
        _TOGGLEABLE = ("geometry", "materials", "source", "monitor", "mesh")
        if field == "enabled" and t.kind in _TOGGLEABLE:
            return snap.get("enabled") is not False
        if t.kind == "analysis" and field == "output":
            return self._analysis_output(t)
        if t.kind == "material" and field == "fit":
            return self._material_fit_payload(t)
        raise ValueError(self._miss_msg(t, field))

    def _material_fit_payload(self, t):
        """``get(material, "fit")`` — the material card's plot data as a
        public read (Q139): fitted → the same ``fit_payload`` the
        ``matfit`` event carries (curves + report; read back from the
        fit the material node already holds — never a refit); not
        fitted yet → the raw data alone (no ``*_fit`` keys). Read-only:
        never fits, never touches the model. Emits the ``matfit`` event
        too, so a GUI-driven read refreshes the card."""
        meta = self._mat_meta.get(t.name)
        if meta is None:
            raise ValueError(
                f"{t.addr()}.fit: not a library material (add it with "
                f"add_material(type='library', library=...))")
        groups = meta.get("fits")
        payload = (fit_payload(t.name, groups, meta) if groups
                   else {"name": t.name, "params": fit_params(meta),
                         "fits": library_groups(meta["library"],
                                                paths.library())})
        self._env.emit(ipc.out(
            f"material fit {t.name}", kind=ipc.OUT_KIND_MATFIT,
            data=payload))
        return payload

    def _miss_msg(self, t, field):
        config = ", ".join(sorted(
            getattr(self, f"_get_{t.kind}")(t))) or "none"
        return (f"unknown field {field!r} on {t.kind} {t.addr()!r} — "
                f"config fields: {config}; result members: "
                f"{self._result_members_hint(t)}")

    @staticmethod
    def _result_members_hint(t):
        if t.kind == "monitor":
            return ("result, expansion, or a member of the result object "
                    "(Ex, Ey, …, freqs, time, eps)")
        if t.kind == "solver":
            return "modes (a mode solver's ModeSweepResult)"
        if t.kind == "analysis":
            return "output (the npz produced by run_analysis)"
        return "none"

    @staticmethod
    def _mon_getter(d, t):
        """Domain dispatch by the monitor's declared type — no trial loop
        (Q54; the retired get_result guessed freq/time/index by trying
        all three)."""
        typ = getattr(t.obj, "type", None)
        return {"freq": d.get_freq, "time": d.get_time,
                "index": d.get_index}[typ]

    def _read_current(self, pick):
        """The current results: resolve → ``open_member`` (the single
        member-opening machine) → ``pick`` → close (eager, zero terminal
        lines; the scratch belongs to the opened object)."""
        jid = analysis.resolve_result(self._env)
        data = core_results.open_member(self._env.doc_path, jid)
        try:
            return pick(data)
        finally:
            data.close()

    def _analysis_output(self, t):
        """The analysis object's output member → ``Dataset`` (the /3
        container: fields + dims + coords + units). No document / no
        output yet → one clear line; the retired npz family → a loud
        断代 line (``archive.read_analysis``)."""
        import h5py
        doc = self._env.doc_path
        if not doc or not os.path.isfile(doc):
            raise RuntimeError(
                f"analysis {t.addr()!r} has no output yet — "
                f"run_analysis first")
        blob = archive.read_analysis(doc, t.name)
        with h5py.File(io.BytesIO(blob), "r") as h5:
            return core_results.read_dataset(h5, t.name)

    # ── GUI plot data (Q68: one internal bridge, one event kind) ────────
    def plot_data(self, addr, *, rid=None, field=None, axes=None, slices=None,
                  component="abs", output=None):
        """Resolve one result source → one ``Dataset`` view event.

        Sources: ``<solver>.<monitor>`` (its current result), ``analysis.<name>``
        (its stored output), ``sweep.<name>`` (a sweep cube; ``output`` names
        which per-point result to lift — without it the reply lists the
        available outputs and the GUI asks again). **Never raises**: a
        failure rides the same event as ``{ok: false, error}`` so the plot
        card can show it without a terminal line.
        """
        payload = {"rid": rid, "addr": addr}
        try:
            ds, info = self._plot_dataset(addr, output=output)
            if info is not None:
                payload.update(info)
            else:
                view = core_results.dataset_view(
                    ds, field=field, axes=axes, slices=slices,
                    component=component,
                    leading=addr.startswith("sweep."))
                payload.update({"ok": True, "view": view})
        except Exception as e:                  # noqa: BLE001 — the event is the error channel
            payload.update({"ok": False,
                            "error": f"{type(e).__name__}: {e}"})
        self._env.emit(ipc.out("", kind=ipc.OUT_KIND_DATASET, data=payload))
        return None

    def _plot_dataset(self, addr, *, output=None):
        """One address → ``(Dataset, None)`` or ``(None, needs_output info)``."""
        if addr.startswith("sweep."):
            name = addr[len("sweep."):]
            folder = sweep_mod.sweep_dir(self._env, name)
            if not folder.is_dir():
                raise RuntimeError(
                    f"sweep {name!r} has no results on disk — run the "
                    f"sweep first")
            sw = sweep_mod.WorkerSweep(self._env, folder)
            if not output:
                return None, {"ok": True, "needs_output": True,
                              "outputs": self._sweep_outputs(sw)}
            return sw.get(output), None
        if addr.startswith("analysis."):
            return self.get(addr, "output"), None
        return core_results.to_dataset(self.get(addr, "result"),
                                       name=addr), None

    @staticmethod
    def _sweep_outputs(sw) -> list:
        """The first successful point's result names (analysis first, then
        monitors) — what ``sw.get(addr)`` can read for this sweep."""
        rows = sorted((r for r in sw.jobs.values() if r.get("ok")),
                      key=lambda r: int(r["i"]))
        if not rows:
            raise RuntimeError(
                f"all {sw.n_points} points of this sweep failed — no "
                f"results to read (see index.json)")
        row = rows[0]
        doc = sw.dir / str(row["doc"])
        data = core_results.open_member(doc, row["job_id"])
        try:
            monitors = list(data.monitors)
        finally:
            data.close()
        analyses = archive.analysis_names(doc)
        outputs = ["analysis." + n for n in analyses] + monitors
        if not outputs:
            raise RuntimeError(
                f"sweep {sw.sweep!r} carries no monitor/analysis results")
        return outputs

    def _get_parameter(self, t):
        return {"value": self._model.parameters[t.name]}

    def _get_global_source(self, t):
        return copy.deepcopy(self._model._global_source)

    def _get_global_monitor(self, t):
        return copy.deepcopy(self._model._global_monitor)

    # what a library material exposes as config: the knobs the user sets
    # plus the fit report — never the fitted pole coefficients (those are
    # the implementation; the curve is read with get(…, "fit"), Q139)
    _LIB_META_KEYS = ("library", "band", "window_kind", "tolerance",
                      "max_poles", "imaginary_weight", "make_passive",
                      "quality")

    def _get_material(self, t):
        meta = self._mat_meta.get(t.name)
        if meta is not None:
            return {k: meta[k] for k in self._LIB_META_KEYS if k in meta}
        return {k: getattr(t.obj, k) for k in type(t.obj).model_fields
                if getattr(t.obj, k, None) is not None}

    def _get_geometry(self, t):
        return {k: getattr(t.obj, k) for k in type(t.obj).model_fields
                if getattr(t.obj, k, None) is not None}

    def _get_attribute(self, t):
        return {k: getattr(t.obj, k) for k in type(t.obj).model_fields
                if getattr(t.obj, k, None) is not None}

    def _get_solver(self, t):
        env = t.obj
        out = {}
        for user, (section, wire) in _SOLVER_FIELDS.items():
            if hasattr(env, "_FIELDS") and user in env._FIELDS:
                out[user] = getattr(env, user)   # mode：boundary 在包络顶层
                continue
            holder = getattr(env, section)
            # 只读该求解器形状里真有的字段（mode 的 domain 没有
            # total_time/cfl——fdtd 形状的扁平表不能盲读全量）
            if user in getattr(type(holder), "model_fields", {}):
                out[user] = getattr(holder, wire)
        return out

    def _get_source(self, t):
        # 词汇统一后读面零翻译：wire 本名即用户名（别名翻译已删）
        return {k: getattr(t.obj, k) for k in type(t.obj).model_fields
                if getattr(t.obj, k, None) is not None}

    def _get_monitor(self, t):
        draft = t.obj
        return {k: getattr(draft, k) for k in type(draft).model_fields
                if getattr(draft, k, None) is not None}

    def _get_mesh(self, t):
        return {k: getattr(t.obj, k) for k in type(t.obj).model_fields
                if getattr(t.obj, k, None) is not None}

    def _get_analysis(self, t):
        rec = self._env.analysis.get(t.name) or {}
        src = self._state.get("sources", {}).get(t.name)
        return {"script": rec.get("script") or "",
                "inputs": dict(rec.get("inputs") or {}),
                "source": src}

    def _get_sweep(self, t):
        return dict(self._env.sweeps[t.name])

    def _get_structure(self, t):
        """Q12 读面：函数文本 + 函数体 + 参数表 + 值 + 当前产物清单。
        ``complete`` = 每个形参都有值（缺值 → build 拒绝）。"""
        entry = self._env.structures.get(t.name) or {}
        code = entry.get("script") or ""
        try:
            parsed = structure_mod.parse_entry(code, t.name) if code \
                else {"params": [], "body": ""}
        except Exception:                     # noqa: BLE001 — read is total
            parsed = {"params": [], "body": ""}
        inputs = dict(entry.get("inputs") or {})
        pos = entry.get("position") or [0.0, 0.0, 0.0]
        products = [f"geometry.{it.name}" for it in self._model._geometry
                    if getattr(it, "owner", None) == t.name] \
            + [f"material.{it.name}" for it in self._model._materials
               if getattr(it, "owner", None) == t.name]
        return {"script": code,
                "body": parsed["body"],
                "params": parsed["params"],
                "inputs": inputs,
                "position": list(pos),
                "enabled": entry.get("enabled"),
                "complete": all(inputs.get(p) is not None
                                for p in parsed["params"]),
                "products": products}

    def remove(self, addr):
        try:
            t = self._resolve(addr)
        except ValueError:
            # 幂等：已不存在的限定地址 / 求解器名 = 无操作（裸名只有
            # 求解器一种，词形判定与声明规则同源）。
            from ..core.model.handle import _SOLVER_RE
            if isinstance(addr, str) and ("." in addr
                                          or _SOLVER_RE.fullmatch(addr)):
                return addr
            raise
        if t.kind in _MODEL_KINDS:
            self._guard_result_bound()           # Q134: writes only
        if t.kind == "parameter":
            self._model.parameters.pop(t.name, None)
            # 同 _set_parameter：删了被表达式引用的参数 → 重建把错误
            # 亮到结构 status（不炸 remove 本身）。
            structure_mod.rebuild_all(self._env)
        elif t.kind == "material":
            self._model.materials.remove(t.name)
            self._mat_meta.pop(t.name, None)
        elif t.kind == "geometry":
            self._model.geometry.remove(t.name)
        elif t.kind == "attribute":
            self._model.attributes.remove(t.name)
        elif t.kind == "analysis":
            analysis.delete_verb(self._env, t.name)
        elif t.kind == "sweep":
            self._env.sweeps.pop(t.name, None)
            sweep_mod.sync_sweeps(self._env)
        elif t.kind == "structure":
            structure_mod.delete_verb(self._env, t.name)
        elif t.kind == "solver":
            # 声明制对称（2026-11-24 站长拍）：删求解器 = 其包络整体
            # 消失（domain/source/monitor/mesh 级联——它们住在包络里）；
            # 被 mode_expansion 引用的拒删（报错列引用者）。
            self._model.remove_solver(t.name)
        else:                                   # solver child
            env = self._model.envelope(t.solver)
            if t.kind == "source":
                env.sources.remove(t.name)
            elif t.kind == "monitor":
                env.monitors.remove(t.name)
            else:                               # mesh object (Q30)
                env.meshes.remove(t.name)
        return t.addr()

    # ══════════════════════════════════════════════════════════════
    # material fitting
    # ══════════════════════════════════════════════════════════════

    def _source_band(self):
        cfg = self._model.to_config()
        lo = hi = None
        for src in (cfg.get("config") or {}).get("source") or []:
            try:
                f0 = float(src.get("freq_center", 0.0))
                bw = float(src.get("freq_bw", 0.0))
            except (TypeError, ValueError):
                continue
            if f0 <= 0:
                continue
            if bw > 0:
                lo = f0 - bw / 2.0 if lo is None else min(lo, f0 - bw / 2.0)
                hi = f0 + bw / 2.0 if hi is None else max(hi, f0 + bw / 2.0)
        if lo is None or lo <= 0:
            return None
        c0 = core_material.C0_SI
        return (c0 / hi, c0 / lo)

    def fit_material(self, name):
        meta = self._mat_meta.get(name)
        if meta is None:
            raise ValueError(
                f"fit_material({name!r}): not a library material (add it with "
                f"add_material(type='library', library=...))")
        band = meta.get("band")
        note = None
        lib = meta["library"]
        tables = core_material._load_axes(lib, user_dir=paths.library())
        if band is None:
            band = self._source_band()
            if band is None:
                raise ValueError(
                    f"material.{name}: no fit window — set band=(lo, hi) in "
                    f"metres, or add a simulation source first")
            # The Lumerical rule, now on the one road: an explicit band is
            # never second-guessed; the *source-band default* falls back to
            # the data range when the source covers too little of it.
            w = np.asarray(tables["x"][0])
            inside = int(np.count_nonzero((w >= band[0]) & (w <= band[1])))
            if inside < 3:
                note = (f"source band {band[0] * 1e9:.0f}-{band[1] * 1e9:.0f} nm "
                        f"covers only {inside} data point(s) — fitted over "
                        f"the full data range instead; set band to force a "
                        f"window")
                band = None
        # Q39: three axes, one fit each — the same table object fits once
        # (iso); the report is the constant three-key dict {"x","y","z"}.
        fitted: dict = {}
        report: dict = {}
        groups: list = []                   # [(axes, NKFit)] one per unique table
        for ax in ("x", "y", "z"):
            t = tables[ax]
            if id(t) not in fitted:
                wl, n, k = t
                fitted[id(t)] = core_material.fit_nk(
                    wl, n, k, band=band,
                    tolerance=meta.get("tolerance", 0.1),
                    max_poles=int(meta.get("max_poles", 10)),
                    imaginary_weight=float(meta.get("imaginary_weight", 1.0)),
                    make_passive=bool(meta.get("make_passive", False)))
                if note is not None:
                    fitted[id(t)] = dataclasses.replace(
                        fitted[id(t)],
                        warnings=tuple(fitted[id(t)].warnings) + (note,))
                groups.append(([ax], fitted[id(t)]))
            else:
                groups[-1][0].append(ax)
            fit = fitted[id(t)]
            report[ax] = {
                **{k2: (float(v) if isinstance(v, (int, float)) else v)
                   for k2, v in fit.quality.items()},
                "n_poles": int(fit.n_poles),
                "warnings": list(fit.warnings)}
        node = core_material.assemble_nk(
            {"xx": fitted[id(tables["x"])],
             "yy": fitted[id(tables["y"])],
             "zz": fitted[id(tables["z"])]}, name=name)
        draft = self._family_members("material")[name]
        draft.eps_inf = node.get("eps_inf", 1.0)
        for f in ("eps_inf_xx", "eps_inf_yy", "eps_inf_zz"):
            setattr(draft, f, node.get(f))
        draft.poles = node["poles"]
        meta["band"] = band
        meta["quality"] = report
        meta["fits"] = groups             # kept for get(…, "fit") — no refit
        # The card's plot rides this one event (Q71): one fit, one
        # payload — the GUI never fits a second time for the curve.
        self._env.emit(ipc.out(
            f"material fit {name}", kind=ipc.OUT_KIND_MATFIT,
            data=fit_payload(name, groups, meta)))
        return report

    def _fit_pending(self):
        for name, meta in list(self._mat_meta.items()):
            if meta.get("quality") is None:
                self.fit_material(name)

    # ══════════════════════════════════════════════════════════════
    # auto grid (Q31)
    # ══════════════════════════════════════════════════════════════

    def _backfill_grid_tables(self, jid, solver):
        """Write a build report's planned spacing tables into the solver's
        domain (Q55: the report is the only truth; the document stores
        tables as input). Tables and uniform dx are mutually exclusive on
        the wire → clear dx. A report without tables (a server stack
        predating protocol 2.0.10) is stated loudly — the model is left
        untouched. Returns {axis: segment count}."""
        tables = self._job_digest_grid(jid).get("tables")
        if not tables:
            raise RuntimeError(
                f"auto_grid: the build report for job {jid} carries no "
                f"grid.tables — the server stack predates "
                f"protocol 2.0.10 (upgrade the relay/cluster wheels and "
                f"retry)")
        envlp = self._model.envelope(solver)
        d = envlp.domain
        for a in "xyz":
            setattr(d, f"{a}_spacing", [dict(t) for t in tables[a]])
        d.dx = d.dy = d.dz = None
        return {a: len(tables[a]) for a in "xyz"}

    def _job_digest_compute(self, jid):
        """终态 digest 的 ``compute``（statuses 透传，P1-21——SDK 不解释
        digest 其余部分）：格/dt/步数/显存/能量比，即一份 build / plan
        报告的全部（Q133：报告记在跑史条目上）。无 digest → None。"""
        for st in self._env.client().job_statuses([jid]):
            comp = (st.get("digest") or {}).get("compute")
            if comp is not None:
                return comp
        return None

    def _job_digest_grid(self, jid):
        """终态 digest 的 compute.grid（auto_grid 的回执）。"""
        comp = self._job_digest_compute(jid) or {}
        return comp.get("grid") or {}

    # ══════════════════════════════════════════════════════════════
    # actions
    # ══════════════════════════════════════════════════════════════

    def run_fdtd(self, *, n_gpu=None, auto_grid=False):
        self._fit_pending()
        return self._run_solver("fdtd", n_gpu=n_gpu,
                                auto_grid=auto_grid, expect="fdtd")

    def build_fdtd(self, *, n_gpu=None, auto_grid=False):
        """Q35 build 预演：run.build=true 提交，内核 build 后即收——
        格/dt/步数、实测显存、index 监视器、mode 源 neff 一份报告，
        不跑时间步。fdtd 专属（mode 无贵的后半段）。**产物 = 报告**
        （Q133 改裁 Q35③）：记在本档跑史的 build 条目上，不进 results/、
        不作废已有仿真结果——测量不动被测量的东西。"""
        self._fit_pending()
        return self._run_solver("fdtd", n_gpu=n_gpu, build=True,
                                auto_grid=auto_grid, expect="fdtd")

    def _run_solver(self, solver, *, n_gpu=None, build=False,
                    auto_grid=False, expect="fdtd"):
        # verb↔kind guard (2026-11-24): solver names are document labels;
        # the wire carries the kind — a name declared under another kind
        # must fail loudly here, not silently submit the other solver.
        got = getattr(self._model.envelope(solver), "kind", None)
        if auto_grid and expect != "fdtd":
            raise ValueError("auto_grid: the planner is fdtd-only (the "
                             "mode-side planner is not migrated yet, "
                             "LEDGER L-62)")
        if auto_grid:
            # Q134 补（站长实机 2026-12-06）：带规划的 build 会把段表回填进
            # domain——那是改模型。结果绑着模型时，改了它 get('fdtd.refl')
            # 读到的就是旧几何的数据。纯测量（auto_grid=False）不碰模型，放行。
            self._guard_result_bound()
        if got != expect:
            raise ValueError(
                f"solver {solver!r} is declared as kind {got!r} — this "
                f"verb runs {expect!r} envelopes (the wire payload "
                f"carries the kind, so this would silently submit a "
                f"{got!r} job)")
        env = self._env
        cfg = self._model.to_config(solver)
        chain._validate([cfg])
        # Q133：三种动作一台机器，跑史记 kind——run 是仿真（产物 = 结果
        # h5 进 results/）；build / plan 是对文档的测量（产物 = 终态 digest
        # 的 compute 报告，记在跑史条目上；不进 results/、不作废 run 的结果）
        # Q55 v2：auto_grid 不是独立提交——plan 与本动作同一作业发出，
        # 一次排队；报告回 tables 后在收结果处回填 domain。
        kind = "build" if (build or auto_grid) else "run"
        jid = chain.submit(env, self._model, cfg, n_gpu=n_gpu,
                           build=build or auto_grid, plan=auto_grid)
        env.emit(ipc.out(ROW_SUBMIT_ONE.format(id=jid)))
        chain.stage(env, self._model, [jid], kind=kind)
        outcome = chain.wait(env, [jid])[0]
        if outcome["state"] in TERMINAL_OK:
            if auto_grid:
                self._backfill_grid_tables(jid, solver)
            if kind != "run":
                # a measurement does not bind the model; the settle step
                # writes its report entry and saves the backfilled tables
                # (auto-save, symmetric with run staging) in one rewrite
                chain.settle(env, env.doc_path, jid, "done",
                             report=self._job_digest_compute(jid))
                return jid
            else:
                env.emit(ipc.out(ROW_DONE.format(id=jid)))
                # 落档即分析（chain.store_result = 唯一一处）
                errors = chain.store_result(env, env.doc_path, jid)
                # a successful run just bound the model: drop the cache so
                # the next write re-reads the document (真链路抓出：缓存停在
                # run 开头的 False，跨 exec 的第一次写没被锁)
                for name, detail in errors.items():
                    env.emit(ipc.out(ROW_ANALYSIS_FAILED.format(
                        name=name, id=jid, detail=detail)))
            return jid
        if outcome["state"] == "failed":
            env.emit(ipc.out(ROW_FAILED.format(
                id=jid, detail=outcome.get("error") or outcome["state"])))
        else:                                      # killed / canceled
            env.emit(ipc.out(ROW_CANCELED.format(id=jid)))
        chain.settle(env, env.doc_path, jid, outcome["state"],
                     outcome.get("error"))   # Q133：终态回写（非成功）
        raise GenieJobError(jid, outcome["state"],
                            error=outcome.get("error"))

    def run_mode(self, name="mode", *, n_gpu=None):
        self._fit_pending()
        return self._run_solver(name, n_gpu=n_gpu, expect="mode")

    def run_sweep(self, name, points=None):
        """Run a named sweep; ``points=[i, …]`` = (re)run only those
        points from their own point documents — a point re-run is not a
        new verb (Q133 verb surface). Rest of the batch untouched."""
        self._fit_pending()
        if name not in self._env.sweeps:
            raise ValueError(f"run_sweep({name!r}): no such sweep "
                             f"(existing: {self._names_hint(self._env.sweeps)})")
        return sweep_mod.run_verb(self._env, self._model, name, points=points)

    def switch_to_edit(self):
        """Leave the result-bound state (Q134): void the last run so the
        model can be edited again — the GUI's Edit button and scripts
        share this one door. The results stay on disk until the next run
        replaces them. Returns True if a binding was released."""
        released = chain.void_last_run(self._env, self._env.doc_path)
        return released

    def run_analysis(self, name=None):
        return analysis.run_verb(self._env, name)

    def build_structure(self, name):
        """Q12：显式重建（= set 触发的同一台机器；重开档后、手改产物
        漂移后收敛）。返回产物地址清单。"""
        entry = self._env.structures.get(name)
        if entry is None:
            raise ValueError(
                f"build_structure({name!r}): no such structure (existing: "
                f"{self._names_hint(getattr(self._env, 'structures', {}))})")
        return structure_mod.build(self._env, name)

    # ══════════════════════════════════════════════════════════════
    # document commands
    # ══════════════════════════════════════════════════════════════

    @staticmethod
    def _follow_home(path) -> None:
        """**档在哪，家就在哪**（2026-12-02 站长拍）：open / 另存把档落到
        别的目录时，worker 的 cwd 跟过去——exec 里相对路径写的产物从此落在
        档旁边，不再留在旧 workspace。锚只有档路径；cwd 是它的消费者，
        不构成第二个真相（旧 spawn-cwd 锚由 session 的 respawn 跟随档目录
        收口，见 session ``_live_home``）。只在成功后调用（失败不动家）。"""
        d = os.path.dirname(os.path.abspath(str(path)))
        try:
            same = os.path.realpath(d) == os.path.realpath(os.getcwd())
        except OSError:
            return
        if d and not same:
            os.chdir(d)

    def _new(self):
        """Blank document (File → New): empty model, recipes, sweeps and
        structure accounts cleared, doc path cleared (the GUI shows
        "Untitled"; a bare Ctrl+S then prompts for a location — Set
        directory / 甲拍板 2026-11-30). Internal bridge (no user-facing
        verb change); the GUI refreshes from the cfg snapshot exec
        always emits."""
        env = self._env
        env.model = Model()
        env.doc_path = None
        env.analysis = {}
        env.sweeps = {}
        env.structures = {}
        env.structure_status = {}
        env.structure_log = {}
        return True

    def save(self, path=None):
        env = self._env
        raw = path or env.doc_path
        if not raw:
            raise ValueError(
                "save: no document path — pass one "
                "(genie.save('<name>.gensim>'))")
        target = os.path.abspath(str(raw))    # 档路径一律绝对（host 消费端免歧义）
        cfg = self._model.to_document()
        archive.save(target, simconfig=cfg,
                     state=chain.state_for(cfg, self._model.last_id,
                                           runs=chain.current_runs(env.doc_path)),
                     carry_result_from=env.doc_path,
                     analysis=env.analysis, sweeps=env.sweeps,
                     structures=env.structures)
        self._follow_home(target)                  # 另存到别处 = 家跟过去
        env.doc_path = target
        return target

    def open(self, path):
        path = os.path.abspath(str(path))     # 档路径一律绝对（host 消费端免歧义）
        try:
            cfg = archive.read_config(path)
            state = archive.read_state(path)
        except Exception as e:                  # noqa: BLE001 — one-line error
            raise RuntimeError(f"cannot open {str(path)!r}: {e}") from e
        model = Model.from_config(cfg, next_id=state.get("allocator"))
        # 读面先跑完再动 env：旧档断代（Q67）必须响亮，不能先把档换上去
        try:
            recipes = archive.read_recipes(path)
        except archive.LegacyDocumentError:
            raise
        except Exception:                       # noqa: BLE001 — lenient restore
            recipes = {}
        try:
            sweeps = archive.read_sweeps(path)
        except Exception:                       # noqa: BLE001 — lenient restore
            sweeps = {}
        try:
            structures = archive.read_structures(path)
        except Exception:                       # noqa: BLE001 — lenient restore
            structures = {}
        env = self._env
        env.model = model
        env.doc_path = str(path)
        env.analysis = recipes
        env.sweeps = sweeps
        env.structures = structures
        # 归一旧形态条目（残缺 = 空槽，不炸恢复）
        for _n, _v in list(env.structures.items()):
            if not isinstance(_v, dict):
                _v = {}
            env.structures[_n] = {
                "script": _v.get("script") or "",
                "inputs": _v.get("inputs") or {},
                "position": list(_v.get("position") or [0.0, 0.0, 0.0]),
                "enabled": _v.get("enabled")}
        # 惰性恢复（Q12 待拍③）：产物已随 simconfig 在位，不自动重跑；
        # 要重建走 genie.build_structure(name)。
        env.structure_status = {}
        env.structure_log = {}
        object.__setattr__(self, "_model", model)
        env.api_state = {"mat_meta": {}}
        object.__setattr__(self, "_state", env.api_state)
        env._reinject_genie()
        self._follow_home(path)                    # 开别处的档 = 家跟过去
        return str(path)

    def __repr__(self):
        return "<genie surface>"


class _SolverChildren:
    """``genie.fdtd.add_source / add_monitor / add_mesh`` (mode solvers
    expose ``add_mesh`` too — Q30 symmetric migration)."""

    __slots__ = ("_s", "_name")

    def __init__(self, surface, name):
        self._s = surface
        self._name = name

    def _env(self):
        return self._s._model.envelope(self._name)

    def _free(self, name):
        Surface._check_name(name)
        if name in self._s._solver_children(self._name):
            raise ValueError(f"{self._name}.{name} already exists")

    def add_source(self, name, type):  # noqa: A002
        self._s._guard_result_bound()         # Q134
        self._free(name)
        if type not in _SRC_TYPES:
            raise ValueError(f"source type {type!r} is invalid (expected: "
                             f"{', '.join(sorted(_SRC_TYPES))})")
        env = self._env()
        env.sources.add(type, name)
        # 跟随全局 = source 自己的 use_global 槽（None = 自动：没写时域字段
        # 就跟随）。不再有文档级名单（2026-11-30 站长拍）。
        return f"{self._name}.{name}"

    def add_monitor(self, name, type):  # noqa: A002
        self._s._guard_result_bound()         # Q134
        self._free(name)
        if type not in _MON_TYPES:
            raise ValueError(f"monitor type {type!r} is invalid (expected: "
                             f"{', '.join(sorted(_MON_TYPES))})")
        env = self._env()
        env.monitors.add(type, name)
        return f"{self._name}.{name}"

    def add_mesh(self, name):
        self._s._guard_result_bound()         # Q134
        """Q30: a named refinement box (factor_x/y/z XOR absolute dx/dy/dz
        per axis; the base grid lives on the solver's domain)."""
        self._free(name)
        self._env().meshes.add("mesh", name)
        return f"{self._name}.{name}"

    def __repr__(self):
        return f"<solver {self._name} children>"


def _payload(kind, **fields):
    """Wire-shaped pole payload (a value, not a model object)."""
    node = {"kind": kind}
    node.update(fields)
    return node


def Drude(*, omega_p, gamma):
    return _payload("drude", omega_p=omega_p, gamma=gamma)


def Lorentz(*, omega_0, gamma, delta_eps, axis=None):
    node = _payload("lorentz", omega_0=omega_0, gamma=gamma,
                    delta_eps=delta_eps)
    if axis is not None:
        if axis not in ("x", "y", "z"):
            raise ValueError(f"Lorentz axis {axis!r}: expected x | y | z")
        node["axis"] = axis
    return node
