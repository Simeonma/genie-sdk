'genie.worker.api — the unified user surface (Q25 / Q54 / docs/API-STYLE.md).'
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
from genie.core.model.defaults import DEFAULT_PPW, prepare_auto_grid
from genie.core.model.draft import PERIODIC_DRAFTS, TIME_DOMAIN_DRAFTS, to_wire
from genie.core.model.handle import PeriodicEnvelope, SOLVER_KINDS
from genie.net import GenieJobError

from . import analysis, chain, structure as structure_mod, sweep as sweep_mod
from .recipe import compose_script, parse_entry
from .chain import (ROW_ANALYSIS_FAILED, ROW_CANCELED, ROW_DONE, ROW_FAILED,
                    ROW_SUBMIT_ONE)
from genie.net import TERMINAL_OK

#: one address segment: letters/digits/underscore/hyphen, must not contain '.'
_SEG = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")

#: top-level families of the user surface
_FAMILIES = ("parameter", "material", "geometry", "attribute", "analysis",
             "sweep", "structure")

_MODEL_KINDS = frozenset({"parameter", "material", "geometry", "attribute",
                           "solver", "source", "monitor", "port", "mesh",
                           "global_source", "global_monitor", "structure"})

#: material types accepted by ``add_material`` (wire type in parentheses)
_MAT_TYPES = {"const": "const", "lorentz": "lorentz", "library": "lorentz"}

#: accepted types per creation verb (the wire kind carries the same name)
_TYPES = {
    "geometry": {"box", "sphere", "cylinder", "ngon_z", "polygon_z",
                 "ellipse_z", "ring_z"},
    "attribute": {"matrix_frame"},
    "source": {"plane_wave", "soft_source", "gaussian_beam", "mode"},
    "monitor": {"time", "freq", "index"},
}

# Solver-owned results are addressed by the declared instance, even after a rename.
_SOLVER_RESULTS = {
    "mode": ("modes", "ModeSweepResult", lambda data: data.get_modes()),
    "rcwa": ("result", "RcwaResult", lambda data: data.get_rcwa()),
    "eigen": ("result", "EigenSweep", lambda data: data.get_eigen()),
}

_SOLVER_FIELDS = {
    "center": ("domain", "center"), "size": ("domain", "size"),
    "total_time": ("domain", "total_time"),
    "cfl": ("domain", "cfl"), "boundary": ("domain", "boundary"),
    "dx": ("domain", "dx"), "dy": ("domain", "dy"), "dz": ("domain", "dz"),
    "x_spacing": ("domain", "x_spacing"),
    "y_spacing": ("domain", "y_spacing"),
    "z_spacing": ("domain", "z_spacing"),
}

def _check_type(kind, type):
    if type not in _TYPES[kind]:
        raise ValueError(
            f"{kind} type {type!r} is invalid (expected: "
            f"{', '.join(sorted(_TYPES[kind]))})")

def _auto_name(base, taken) -> str:
    name, i = base, 1
    while name in taken:
        i += 1
        name = f"{base}_{i}"
    return name

def _unique_tables(tables) -> "list[tuple[list, tuple]]":
    groups = []
    for ax in ("x", "y", "z"):
        tab = tables[ax]
        for axes, owner in groups:
            if owner is tab:
                axes.append(ax)
                break
        else:
            groups.append(([ax], tab))
    return groups

class _Target:
    __slots__ = ("kind", "family", "name", "obj", "solver")

    def __init__(self, kind, family, name, obj=None, solver=None):
        self.kind = kind          # parameter|material|geometry|analysis|sweep|
        #                           solver|source|monitor|port|mesh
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
    'Library name → the raw n-k data grouped by **unique table** (iso = one group owning x/y/z; uniaxial = two; biaxial = three — Q39 identity de-dup).'
    return [{"axes": axes,
             "wl": [float(x) for x in tab[0]],
             "n": [float(x) for x in tab[1]],
             "k": [float(x) for x in tab[2]]}
            for axes, tab in _unique_tables(
                core_material._load_axes(name, user_dir=user_dir))]

def fit_params(meta):
    'The knobs a fit ran with (the ``params`` half of the payload).'
    meta = {**core_material.FIT_DEFAULTS, **meta}
    band = meta.get("band")
    return {
        "band": [float(band[0]), float(band[1])] if band else None,
        "tolerance": float(meta["tolerance"]),
        "max_poles": int(meta["max_poles"]),
        "make_passive": bool(meta["make_passive"]),
        "imaginary_weight": float(meta["imaginary_weight"]),
    }

def fit_payload(name, groups, meta):
    '(name, [(axes, NKFit)], meta) → the ``matfit`` event payload — the one shape behind the material card\'s plot **and** the public read ``get(addr, "fit")`` …'
    params = fit_params(meta)
    fits = []
    for axes, fit in groups:
        raw = fit.curve()
        grid = np.linspace(fit.band[0], fit.band[1], 200)
        smooth = fit.curve(wl=grid)
        fits.append({
            "axes": list(axes),
            "band": [float(fit.band[0]), float(fit.band[1])],
            "n_poles": int(fit.n_poles),
            "tolerance": params["tolerance"],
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
        "params": params,
        "fits": fits,
    }

class Surface:
    'The user-facing surface bound to one model + session env.'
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
        env = self._model.envelope(solver)
        out = {}
        for kind in ("source", "monitor", "port"):
            for it in getattr(env, "_" + kind, ()):
                out[it.name] = _Target(kind, solver, it.name, it, solver)
        meshes = getattr(env, "meshes", None)
        if meshes is not None:
            for it in meshes._items:
                out[it.name] = _Target("mesh", solver, it.name, it, solver)
        return out

    def _all_candidates(self):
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
        if family in _MODEL_KINDS:
            self._guard_result_bound()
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
            self._mat_meta[name] = {"library": library, "quality": None}
        return f"material.{name}"

    def add_geometry(self, name, type):  # noqa: A002
        self._ensure_free(name, "geometry")
        _check_type("geometry", type)
        self._model.geometry.add(type, name)
        self._tag_owner("geometry", name)
        return f"geometry.{name}"

    def add_attribute(self, name, type="matrix_frame"):  # noqa: A002
        'Named, reusable object attribute (today: ``matrix_frame``).'
        self._ensure_free(name, "attribute")
        _check_type("attribute", type)
        self._model.attributes.add(type, name)
        return f"attribute.{name}"

    def add_analysis(self, name=None):
        if name is None:                       # GUI 便利：分析/分析_2 …
            name = _auto_name("analysis", self._env.analysis)
        self._ensure_free(name, "analysis")
        analysis.add_verb(self._env, name)          # creates the empty recipe
        return f"analysis.{name}"

    def add_sweep(self, name):
        self._ensure_free(name, "sweep")
        self._env.sweeps[name] = {"parameters": {}, "mode": "product",
                                  "n_gpu": None, "on_failure": "continue"}
        chain.sync_member(self._env, archive.write_sweeps, self._env.sweeps)
        return f"sweep.{name}"

    def _tag_owner(self, family, name):
        owner = getattr(self._env, structure_mod.CTX_ATTR, None)
        if owner is None:
            return
        item = self._family_members(family).get(name)
        if item is not None:
            item.owner = owner

    def add_structure(self, name=None, *, library=None):
        'Q12：建结构组条目。``library`` 给定时从随包库导入（清单 = 默认 inputs；脚本是**纯脚本正文**——直接跑，无 def 包裹；装齐即 build）。省 name = 自动名（structure / structure_2 …）。先解析 库条目、后动注册表——未知库名不留半条目。'
        entry = None
        if library is not None:
            if name is not None and name != library:
                raise ValueError(
                    f"add_structure(name={name!r}, library={library!r}): "
                    f"the name must equal the library entry")
            name = library
            entry = core_structurelib.load_structure_entry(library)
        if name is None:                     # GUI 便利：structure/structure_2 …
            name = _auto_name("structure", self._env.structures)
        self._ensure_free(name, "structure")
        structure_mod.add_verb(self._env, name)
        if entry is not None:
            parsed = parse_entry(entry["script"], name)
            self._env.structures[name]["script"] = entry["script"]
            self._env.structures[name]["inputs"] = {
                p: entry["inputs"].get(p) for p in parsed["params"]}
            chain.sync_member(self._env, archive.write_structures, self._env.structures)
            structure_mod.build(self._env, name)
        return f"structure.{name}"

    def add_solver(self, name=None, type=None):  # noqa: A002
        self._guard_result_bound()
        type = type or name
        if type not in SOLVER_KINDS:
            raise ValueError(f"solver type {type!r} is invalid (expected: "
                             f"{' | '.join(SOLVER_KINDS)})")
        if name is None:
            # GUI buttons / 终端便利：省 name = 自动唯一实例名
            # (mode, mode_2, mode_3, ...) — the naming rule lives here,
            # not in the caller.
            name = _auto_name(type, self._model._solvers)
        self._check_name(name)
        self._model.add_solver(name, type)
        return name

    # ══════════════════════════════════════════════════════════════
    # the single write channel
    # ══════════════════════════════════════════════════════════════

    def set(self, addr, **fields):
        "The one write channel: keyword fields (Q139 — the whole-node material exception is retired with the research verbs; a library material's poles are the fit's …"
        t = self._resolve(addr)
        if t.kind in _MODEL_KINDS:
            self._guard_result_bound()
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
        structure_mod.rebuild_all(self._env)

    def _set_global_source(self, t, fields):
        self._only(t, fields, {"freq_center", "freq_bw", "delay"})
        gs = self._model._global_source
        for k, v in fields.items():
            if not isinstance(v, (int, float, str)):
                raise ValueError(
                    f"{t.addr()}.{k}: expected a number or an expression "
                    f"string, got {type(v).__name__}")
            gs[k] = v

    def _set_global_monitor(self, t, fields):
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
                if k == "make_passive" and not isinstance(v, bool):
                    raise ValueError(
                        f"{t.addr()}.make_passive: must be bool (True/False), "
                        f"got {type(v).__name__} {v!r}")
                meta[k] = v
                meta["quality"] = None          # invalidate the fit
                meta.pop("fits", None)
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

    def _set_fields(self, t, fields):
        draft = t.obj
        self._only(t, fields, set(type(draft).model_fields))
        for k, v in fields.items():
            setattr(draft, k, v)

    _set_attribute = _set_source = _set_port = _set_mesh = _set_fields

    def _set_solver(self, t, fields):
        env = t.obj
        for k, v in fields.items():
            if k == "name":
                self._model.rename_solver(t.name, v)
                continue
            if isinstance(env, PeriodicEnvelope) and k.startswith("truncation."):
                raise ValueError("set truncation as a whole, with n or n1 and n2")
            if "." in k:                  # nested path (GUI boundary edits)
                self._set_path(t, env, k, v)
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
            allowed = (*_SOLVER_FIELDS, *getattr(env, "_FIELDS", ()))
            if isinstance(env, PeriodicEnvelope):
                allowed = (*env._FIELDS, *type(env.domain).model_fields)
            raise ValueError(
                f"unknown field {k!r} on solver {t.addr()!r} — fields: "
                f"{', '.join(sorted(allowed))} (or a dotted path)")

    @staticmethod
    def _set_path(t, node, k, v):
        parts = k.split(".")
        for part in parts[:-1]:
            if isinstance(node, dict):
                node = node.setdefault(part, {})
            else:
                node = getattr(node, part)
                if node is None:
                    raise ValueError(f"{t.addr()}.{k}: no parent "
                                     f"object {part!r}")
        if isinstance(node, dict):
            node[parts[-1]] = v
        else:
            setattr(node, parts[-1], v)

    def _set_monitor(self, t, fields):
        draft = t.obj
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
                        f"{env.kind!r}, not 'mode'")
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

    def _set_analysis(self, t, fields):
        fields = dict(fields)
        val = fields.pop("script", None)
        if val is not None:
            if not isinstance(val, str) or not val.strip():
                raise ValueError(f"{t.addr()}.script: expected source text "
                                 f"or a .py file path")
            code, src = self._script_text(t.addr(), val, "analysis")
            analysis.set_code(self._env, t.name, code, src)
            self._state.setdefault("sources", {})[t.name] = src
        if fields:
            analysis.set_inputs(self._env, t.name, fields)

    @staticmethod
    def _script_text(addr, val, kind):
        if "\n" not in val and val.endswith(".py"):
            if not Path(val).is_file():
                raise ValueError(
                    f"{addr}.script: cannot read {kind} script file {val!r}")
            return Path(val).read_text(encoding="utf-8"), val
        return val, None

    def _set_sweep(self, t, fields):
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
        chain.sync_member(self._env, archive.write_sweeps, self._env.sweeps)

    def _set_structure(self, t, fields):
        entry = self._env.structures[t.name]
        fields = dict(fields)
        if "name" in fields:
            new = fields.pop("name")
            if not isinstance(new, str) or not _SEG.fullmatch(new):
                raise ValueError(
                    f"{t.addr()}.name: invalid structure name {new!r} "
                    f"(letters / digits / '_' / '-' only, no '.')")
            if new != t.name:
                self._rename_structure(t, entry, new)
                return f"structure.{new}"
        pos = fields.pop("position", None)
        if pos is not None:
            entry["position"] = self._position(t, pos)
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
            code, _ = self._script_text(t.addr(), val, "structure")
            parsed = parse_entry(code, t.name)
            old = entry.get("inputs") or {}
            entry["script"] = code
            entry["inputs"] = {p: old.get(p) for p in parsed["params"]}
        if "body" in fields:
            body = fields.pop("body")
            if not isinstance(body, str):
                raise ValueError(f"{t.addr()}.body: expected text")
            entry["script"] = compose_script(
                t.name, list(entry.get("inputs") or {}), body)
        if fields:
            self._set_structure_inputs(t, entry, fields)
        chain.sync_member(self._env, archive.write_structures, self._env.structures)
        if entry.get("script"):
            try:
                structure_mod.build(self._env, t.name)
            except RuntimeError as e:
                if "needs input(s)" not in str(e):
                    raise
                # 缺值参数：只记账（表格逐行填值时不该每一步都报错）

    def _rename_structure(self, t, entry, new):
        if new in self._env.structures:
            raise ValueError(
                f"structure {new!r} already exists")
        code = entry.get("script") or ""
        if code:
            parsed = parse_entry(code, t.name)
            entry["script"] = compose_script(
                new, list(entry.get("inputs") or {}), parsed["body"])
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
        chain.sync_member(self._env, archive.write_structures, self._env.structures)
        if entry.get("script"):
            structure_mod.build(self._env, new)

    @staticmethod
    def _position(t, pos):
        ok = (isinstance(pos, (list, tuple)) and len(pos) == 3
              and all(isinstance(v, (int, float))
                      and not isinstance(v, bool) for v in pos))
        if not ok:
            raise ValueError(
                f"{t.addr()}.position: expected [x, y, z] numbers in "
                f"metres, got {pos!r}")
        return [float(v) for v in pos]

    def _set_structure_inputs(self, t, entry, fields):
        for k in fields:
            if not re.fullmatch(r"[A-Za-z_]\w*", k):
                raise ValueError(
                    f"{t.addr()}.{k}: input names must be Python "
                    f"identifiers (they become the function's "
                    f"parameters)")
        for k, v in fields.items():
            if v is None:                 # None = 删除参数
                entry.setdefault("inputs", {}).pop(k, None)
            elif not isinstance(v, (str, bool, int, float, list, dict)):
                raise ValueError(
                    f"{t.addr()}.{k}: input values must be scalar / "
                    f"str / list / dict, got {type(v).__name__}")
            else:
                entry.setdefault("inputs", {})[k] = v
        if entry.get("script"):
            parsed = parse_entry(entry["script"], t.name)
            entry["script"] = compose_script(
                t.name, list(entry.get("inputs") or {}), parsed["body"])

    @staticmethod
    def _only(t, fields, allowed):
        bad = [k for k in fields if k not in allowed]
        if bad:
            raise ValueError(
                f"unknown field {bad[0]!r} on {t.kind} {t.addr()!r} — "
                f"fields: {', '.join(sorted(allowed))}")

    def get(self, addr, field=None):
        "One read verb, two tables: the field is looked up in the object's config fields (the live model) first, then in its result members (the ``.gensim``) — results …"
        t = self._resolve(addr)
        snap = getattr(self, f"_get_{t.kind}")(t)
        if field is None:
            return snap
        if isinstance(snap, dict) and field in snap:
            return snap[field]
        if t.kind in ("port", "monitor") and field != "enabled":
            report = self._solver_report(include_voided=True)
            owner = report.get("solver_id")
            if owner is not None and owner != self._model.envelope(t.solver).id:
                raise ValueError(f"the saved result belongs to {report['solver']!r}")
        if t.kind == "port":
            if field == "result":
                return self._read_current(lambda d: d.get_port(t.name))
            if any(f.name == field for f in dataclasses.fields(core_results.PortResult)):
                return self._read_current(lambda d: getattr(d.get_port(t.name), field))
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
            access = _SOLVER_RESULTS.get(t.obj.kind)
            if access is None or field != access[0]:
                raise ValueError(self._miss_msg(t, field))
            report = self._solver_report(include_voided=True)
            owner = report.get("solver_id")
            if owner is not None and owner != t.obj.id:
                raise ValueError(f"the saved result belongs to {report['solver']!r}")
            if owner is None and sum(s.kind == t.obj.kind for s in self._model._solvers.values()) > 1:
                raise ValueError("The result does not identify its solver. Run the selected solver first.")
            return self._read_current(access[2])
        _TOGGLEABLE = ("geometry", "materials", "source", "monitor", "port", "mesh")
        if field == "enabled" and t.kind in _TOGGLEABLE:
            return snap.get("enabled") is not False
        if t.kind == "analysis" and field == "output":
            return self._analysis_output(t)
        if t.kind == "material" and field == "fit":
            return self._material_fit_payload(t)
        raise ValueError(self._miss_msg(t, field))

    def _material_fit_payload(self, t):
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
        if t.kind == "port":
            return "result, " + ", ".join(f.name for f in dataclasses.fields(core_results.PortResult))
        if t.kind == "monitor":
            return ("result, expansion, or a member of the result object "
                    "(Ex, Ey, …, freqs, time, eps, flux, source_flux, "
                    "transmission, valid, plane_attrs)")
        if t.kind == "solver":
            access = _SOLVER_RESULTS.get(t.obj.kind)
            return f"{access[0]} ({access[1]})" if access else "none"
        if t.kind == "analysis":
            return "output (the npz produced by run_analysis)"
        return "none"

    @staticmethod
    def _mon_getter(d, t):
        typ = getattr(t.obj, "type", None)
        return {"freq": d.get_freq, "time": d.get_time,
                "index": d.get_index}[typ]

    def _solver_report(self, *, include_voided=False):
        runs = chain.current_runs(self._env.doc_path)
        if not include_voided and not archive.binds_result(runs):
            return {}
        return (archive.last_run(runs) or {}).get("report") or {}

    def _read_current(self, pick):
        jid = analysis.resolve_result(self._env)
        data = core_results.open_member(self._env.doc_path, jid)
        try:
            return pick(data)
        finally:
            data.close()

    def _analysis_output(self, t):
        import h5py
        doc = self._env.doc_path
        if not doc or not os.path.isfile(doc):
            raise RuntimeError(
                f"analysis {t.addr()!r} has no output yet — "
                f"run_analysis first")
        blob = archive.read_analysis(doc, t.name)
        with h5py.File(io.BytesIO(blob), "r") as h5:
            return core_results.read_dataset(h5, t.name)

    def _plot_data(self, addr, *, rid=None, field=None, axes=None,
                   slices=None, component="abs", output=None, rcwa=None, mode=None, eigen=None):
        payload = {"rid": rid, "addr": addr}
        try:
            if rcwa is not None or mode is not None or eigen is not None:
                from . import solver_views
                if mode is not None:
                    project, result, selection = solver_views.mode_view, self.get(addr, "modes"), mode
                elif eigen is not None:
                    project, result, selection = solver_views.eigen_view, self.get(addr, "result"), eigen
                else:
                    project, result, selection = solver_views.rcwa_view, self.get(addr, "result"), rcwa
                view = project(result, selection, field=field, axes=axes,
                               slices=slices, component=component)
                payload.update({"ok": True, "view": view})
            else:
                ds, info = self._plot_dataset(addr, output=output)
                if info is not None:
                    payload.update(info)
                else:
                    view = core_results.dataset_view(
                        ds, field=field, axes=axes, slices=slices,
                        component=component, leading=addr.startswith("sweep."))
                    payload.update({"ok": True, "view": view})
        except Exception as e:                  # noqa: BLE001 — the event is the error channel
            payload.update({"ok": False,
                            "error": f"{type(e).__name__}: {e}"})
        self._env.emit(ipc.out("", kind=ipc.OUT_KIND_DATASET, data=payload))
        return None

    def _plot_dataset(self, addr, *, output=None):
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
            if data.attrs.get("solver") in PERIODIC_DRAFTS:
                from ..core.orchestration.sweep import solver_name
                monitors.append(solver_name(doc))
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

    @staticmethod
    def material_snapshot(meta):
        return {**fit_params(meta), "library": meta["library"],
                "window_kind": meta.get("window_kind", "wavelength"),
                "quality": meta.get("quality")}

    def _get_material(self, t):
        meta = self._mat_meta.get(t.name)
        if meta is not None:
            return self.material_snapshot(meta)
        return self._get_fields(t)

    def _get_fields(self, t):
        return {k: getattr(t.obj, k) for k in type(t.obj).model_fields
                if getattr(t.obj, k, None) is not None}

    _get_geometry = _get_attribute = _get_source = _get_monitor = _get_port = _get_mesh = _get_fields

    def _get_solver(self, t):
        env = t.obj
        if isinstance(env, PeriodicEnvelope):
            cfg = to_wire(env._cfg)
            return {**cfg.pop("domain", {}), **cfg}
        out = to_wire(env._options) if env.kind in TIME_DOMAIN_DRAFTS else {}
        if env.kind == "fdtd":
            out.setdefault("ppw", DEFAULT_PPW)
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

    def _get_analysis(self, t):
        rec = self._env.analysis.get(t.name) or {}
        src = self._state.get("sources", {}).get(t.name)
        return {"script": rec.get("script") or "",
                "inputs": dict(rec.get("inputs") or {}),
                "source": src}

    def _get_sweep(self, t):
        return dict(self._env.sweeps[t.name])

    def _get_structure(self, t):
        entry = self._env.structures.get(t.name) or {}
        code = entry.get("script") or ""
        try:
            parsed = parse_entry(code, t.name) if code \
                else {"params": [], "body": ""}
        except Exception:                     # noqa: BLE001 — read is total
            parsed = {"params": [], "body": ""}
        inputs = dict(entry.get("inputs") or {})
        pos = entry.get("position") or [0.0, 0.0, 0.0]
        products = structure_mod.products_of(self._model, t.name)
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
            self._guard_result_bound()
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
            chain.sync_member(self._env, archive.write_sweeps, self._env.sweeps)
        elif t.kind == "structure":
            structure_mod.delete_verb(self._env, t.name)
        elif t.kind == "solver":
            self._model.remove_solver(t.name)
        else:                                   # solver child
            env = self._model.envelope(t.solver)
            if t.kind == "source":
                env.sources.remove(t.name)
            elif t.kind == "monitor":
                env.monitors.remove(t.name)
            elif t.kind == "port":
                env.ports.remove(t.name)
            else:
                env.meshes.remove(t.name)
        return t.addr()

    # ══════════════════════════════════════════════════════════════
    # material fitting
    # ══════════════════════════════════════════════════════════════

    def _source_band(self):
        cfg = self._model.to_config().get("config") or {}
        sources = list(cfg.get("source") or [])
        sources.extend(p["excitation"] for p in cfg.get("port") or []
                       if p.get("excitation") is not None)
        lo = hi = None
        for src in sources:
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
        groups: list = []                   # [(axes, NKFit)] one per unique table
        fits: dict = {}                     # axis → the fit of its table
        params = fit_params(meta)
        params["band"] = band
        report: dict = {}
        for axes, tab in _unique_tables(tables):
            wl, n, k = tab
            fit = core_material.fit_nk(wl, n, k, **params)
            if note is not None:
                fit = dataclasses.replace(
                    fit, warnings=tuple(fit.warnings) + (note,))
            groups.append((axes, fit))
            for ax in axes:
                fits[ax] = fit
        for ax in ("x", "y", "z"):
            fit = fits[ax]
            report[ax] = {
                **{k2: (float(v) if isinstance(v, (int, float)) else v)
                   for k2, v in fit.quality.items()},
                "n_poles": int(fit.n_poles),
                "warnings": list(fit.warnings)}
        node = core_material.assemble_nk(
            {"xx": fits["x"], "yy": fits["y"], "zz": fits["z"]}, name=name)
        draft = self._family_members("material")[name]
        draft.eps_inf = node.get("eps_inf", 1.0)
        for f in ("eps_inf_xx", "eps_inf_yy", "eps_inf_zz"):
            setattr(draft, f, node.get(f))
        draft.poles = node["poles"]
        meta["band"] = band
        meta["quality"] = report
        meta["fits"] = groups             # kept for get(…, "fit") — no refit
        self._env.emit(ipc.out(
            f"material fit {name}", kind=ipc.OUT_KIND_MATFIT,
            data=fit_payload(name, groups, meta)))
        return report

    def _fit_pending(self):
        for name, meta in list(self._mat_meta.items()):
            if meta.get("quality") is None:
                self.fit_material(name)

    def _backfill_grid_tables(self, jid, solver, cfg):
        comp = self._job_digest_compute(jid) or {}
        tables = (comp.get("grid") or {}).get("tables")
        if not tables:
            raise RuntimeError(
                f"auto_grid: the build report for job {jid} carries no "
                f"grid.tables — the server stack predates "
                f"protocol 2.0.10 (upgrade the relay/cluster wheels and "
                f"retry)")
        if not isinstance(tables, dict) or not all(tables.get(a) for a in "xyz"):
            raise RuntimeError(f"auto_grid: job {jid} returned incomplete grid.tables")
        # Check the whole returned grid before writing a single draft slot.
        # cfg is the submission copy and retains the original expressions.
        domain = cfg["config"]["domain"]
        for a in "xyz":
            domain[f"{a}_spacing"] = tables[a]
        chain._validate([cfg])
        d = self._model.envelope(solver).domain
        for key in ("center", "size"):
            if getattr(d, key) is None:
                setattr(d, key, domain[key])
        for a in "xyz":
            setattr(d, f"{a}_spacing", tables[a])
        d.dx = d.dy = d.dz = None

    def _job_digest_compute(self, jid):
        for st in self._env.client().job_statuses([jid]):
            comp = (st.get("digest") or {}).get("compute")
            if comp is not None:
                return comp
        return None

    # ══════════════════════════════════════════════════════════════
    # actions
    # ══════════════════════════════════════════════════════════════

    def run_fdtd(self, *, n_gpu=None, auto_grid=False):
        self._fit_pending()
        return self._run_solver("fdtd", n_gpu=n_gpu,
                                auto_grid=auto_grid, expect="fdtd")

    def build_fdtd(self, *, n_gpu=None, auto_grid=False):
        'Q35 build 预演：run.build=true 提交，内核 build 后即收—— 格/dt/步数、实测显存、index 监视器、mode 源 neff 一份报告， 不跑时间步。fdtd 专属（mode 无贵的后半段）。**产物 = 报告** （Q133 改裁 Q35③）：记在本档跑史的 build …'
        self._fit_pending()
        return self._run_solver("fdtd", n_gpu=n_gpu, build=True,
                                auto_grid=auto_grid, expect="fdtd")

    def run_dgtd(self, name="dgtd", *, n_gpu=None, auto_grid=False):
        """Run the selected 3D discontinuous Galerkin time-domain solver."""
        self._fit_pending()
        return self._run_solver(name, n_gpu=n_gpu, auto_grid=auto_grid, expect="dgtd")

    def build_dgtd(self, name="dgtd", *, n_gpu=None, auto_grid=False):
        """Build the DG mesh, sources and GPU state and save the build report."""
        self._fit_pending()
        return self._run_solver(name, n_gpu=n_gpu, build=True,
                                auto_grid=auto_grid, expect="dgtd")

    def _run_solver(self, solver, *, n_gpu=None, build=False,
                    auto_grid=False, expect="fdtd"):
        if expect == "fdtd":
            # FDTD is a singleton. A different algorithm may own the name "fdtd".
            solver = next((s.name for s in self._model._solvers.values() if s.kind == expect),
                          solver)
        got = getattr(self._model.envelope(solver), "kind", None)
        if not isinstance(auto_grid, bool):
            raise TypeError("auto_grid requires True or False")
        if auto_grid:
            self._guard_result_bound()
        if got != expect:
            raise ValueError(
                f"solver {solver!r} is declared as kind {got!r} — this "
                f"verb runs {expect!r} envelopes (the wire payload "
                f"carries the kind, so this would silently submit a "
                f"{got!r} job)")
        env = self._env
        cfg = self._model.to_config(solver)
        if auto_grid:
            prepare_auto_grid(cfg["config"]["domain"])
        kind = "build" if build else "run"
        jid = chain.submit(env, cfg, n_gpu=n_gpu,
                           build=build, plan=auto_grid)
        env.emit(ipc.out(ROW_SUBMIT_ONE.format(id=jid)))
        chain.stage(env, self._model, [jid], kind=kind)
        outcome = list(chain.as_completed(env, [jid]))[0]
        if outcome["state"] in TERMINAL_OK:
            if auto_grid:
                try:
                    self._backfill_grid_tables(jid, solver, cfg)
                except Exception as exc:
                    chain.settle(env, env.doc_path, jid, "failed", str(exc))
                    raise
                # Commit the executed mesh and its digest before binding a
                # result or settling a preview. Both read the staged archive.
                self.save()
            if kind != "run":
                chain.settle(env, env.doc_path, jid, "done",
                             report=self._job_digest_compute(jid))
                return jid
            else:
                env.emit(ipc.out(ROW_DONE.format(id=jid)))
                # 落档即分析（chain.store_result = 唯一一处）
                report = None
                if got in _SOLVER_RESULTS or got == "dgtd" or len(self._model._solvers) > 1:
                    report = {"solver": solver, "solver_id": self._model.envelope(solver).id}
                    if got in PERIODIC_DRAFTS:
                        report["harmonics"] = outcome.get("harmonics") or {}
                errors = chain.store_result(env, env.doc_path, jid, report=report)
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
                     outcome.get("error"))
        raise GenieJobError(jid, outcome["state"],
                            error=outcome.get("error"))

    def run_mode(self, name="mode", *, n_gpu=None):
        self._fit_pending()
        return self._run_solver(name, n_gpu=n_gpu, expect="mode")

    def run_rcwa(self, name="rcwa"):
        self._fit_pending()
        return self._run_solver(name, expect="rcwa")

    def run_eigen(self, name="eigen"):
        self._fit_pending()
        return self._run_solver(name, expect="eigen")

    def run_sweep(self, name, points=None):
        'Run a named sweep;'
        self._fit_pending()
        if name not in self._env.sweeps:
            raise ValueError(f"run_sweep({name!r}): no such sweep "
                             f"(existing: {self._names_hint(self._env.sweeps)})")
        return sweep_mod.run_verb(self._env, self._model, name, points=points)

    def switch_to_edit(self):
        "Leave the result-bound state (Q134): void the last run so the model can be edited again — the GUI's Edit button and scripts share this one door."
        return chain.void_last_run(self._env, self._env.doc_path)

    def run_analysis(self, name=None):
        return analysis.run_verb(self._env, name)

    def build_structure(self, name):
        'Q12：显式重建（= set 触发的同一台机器；重开档后、手改产物 漂移后收敛）。返回产物地址清单。'
        entry = self._env.structures.get(name)
        if entry is None:
            raise ValueError(
                f"build_structure({name!r}): no such structure (existing: "
                f"{self._names_hint(getattr(self._env, 'structures', {}))})")
        self._guard_result_bound()
        return structure_mod.build(self._env, name)

    # ══════════════════════════════════════════════════════════════
    # document commands
    # ══════════════════════════════════════════════════════════════

    @staticmethod
    def _follow_home(path) -> None:
        d = os.path.dirname(os.path.abspath(str(path)))
        try:
            same = os.path.realpath(d) == os.path.realpath(os.getcwd())
        except OSError:
            return
        if d and not same:
            os.chdir(d)

    def _new(self):
        env = self._env
        env.model = Model()
        env.doc_path = None
        env.analysis = {}
        env.sweeps = {}
        env.structures = {}
        env.structure_status = {}
        env.structure_log = {}
        env._reinject_genie()       # 换了模型，名字当场跟上（与 open 同款）：同一条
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
        env.structure_status = {}
        env.structure_log = {}
        object.__setattr__(self, "_model", model)
        env.api_state = {"mat_meta": {}}
        object.__setattr__(self, "_state", env.api_state)
        env._reinject_genie()
        self._follow_home(path)                    # 开别处的档 = 家跟过去
        return str(path)

class _SolverHandle:
    __slots__ = ("_s", "_name")

    def __init__(self, surface, name):
        object.__setattr__(self, "_s", surface)
        object.__setattr__(self, "_name", name)

    def __getattr__(self, name):
        raise AttributeError(
            f"genie.{self._name}.{name}: the solver handle carries only "
            f"verbs (add_source / add_monitor / add_port / add_mesh) — field reads "
            f"go through genie.get({self._name!r}[, field]), writes "
            f"through genie.set")

    def __setattr__(self, name, value):
        raise AttributeError(
            f"genie.{self._name}.{name}: attributes are read-only — use "
            f"genie.set({self._name + '.' + name!r}, ...)")

    def __repr__(self):
        return f"<genie.{self._name}>"

    def _free(self, name):
        env = self._s._model.envelope(self._name)
        if isinstance(env, PeriodicEnvelope):
            raise ValueError(
                f"{env.kind.upper()} has no sources, monitors, ports or meshes. "
                "Set truncation and z_slice_tolerance on the solver.")
        Surface._check_name(name)
        if name in self._s._solver_children(self._name):
            raise ValueError(f"{self._name}.{name} already exists")

    def add_source(self, name, type):  # noqa: A002
        self._s._guard_result_bound()
        self._free(name)
        _check_type("source", type)
        self._s._model.envelope(self._name).sources.add(type, name)
        return f"{self._name}.{name}"

    def add_monitor(self, name, type):  # noqa: A002
        self._s._guard_result_bound()
        self._free(name)
        _check_type("monitor", type)
        self._s._model.envelope(self._name).monitors.add(type, name)
        return f"{self._name}.{name}"

    def add_port(self, name):
        """Add a modal port to a time-domain solver."""
        self._s._guard_result_bound()
        self._free(name)
        env = self._s._model.envelope(self._name)
        if env.kind not in TIME_DOMAIN_DRAFTS:
            raise ValueError("add_port requires an FDTD or DGTD solver")
        env.ports.add("port", name)
        return f"{self._name}.{name}"

    def add_mesh(self, name):
        "Q30: a named refinement box (factor_x/y/z XOR absolute dx/dy/dz per axis; the base grid lives on the solver's domain)."
        self._s._guard_result_bound()
        self._free(name)
        self._s._model.envelope(self._name).meshes.add("mesh", name)
        return f"{self._name}.{name}"

def _payload(kind, **fields):
    node = {"kind": kind}
    node.update(fields)
    return node

def Drude(*, omega_p, gamma):
    return _payload("drude", omega_p=omega_p, gamma=gamma)

def Lorentz(*, omega_0, gamma, delta_eps=None, axis=None):
    node = _payload("lorentz", omega_0=omega_0, gamma=gamma)
    if delta_eps is not None:
        node["delta_eps"] = delta_eps
    if axis is not None:
        if axis not in ("x", "y", "z"):
            raise ValueError(f"Lorentz axis {axis!r}: expected x | y | z")
        node["axis"] = axis
    return node
