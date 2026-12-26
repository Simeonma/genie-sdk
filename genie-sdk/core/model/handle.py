'genie.core.model.handle -- Model (the core-side body: shared structure + declared solver envelopes) + collection views + short references + the id allocator …'
from __future__ import annotations

import copy
from functools import partial
import re

from genie_protocol import _wire
from genie_protocol._wire import _SOLVER_NAME

from .draft import DRAFT_OF, PERIODIC_DRAFTS, TIME_DOMAIN_DRAFTS, to_wire
from .defaults import drop_disabled, effective_config, effective_model

DomainDraft = DRAFT_OF[_wire.DomainSpec]
MeshDraft = DRAFT_OF[_wire.MeshSpec]
ModeDomainDraft = DRAFT_OF[_wire.ModeDomainSpec]
ModeMeshDraft = DRAFT_OF[_wire.ModeMeshSpec]
ModeConfigDraft = DRAFT_OF[_wire.ModeConfigSpec]

#: Exactly one FDTD envelope may exist per document.
FDTD_KIND = "fdtd"

_SOLVER_RE = re.compile(_SOLVER_NAME)

_GEO: dict = {
    "box": DRAFT_OF[_wire.BoxSpec],
    "sphere": DRAFT_OF[_wire.SphereSpec],
    "cylinder": DRAFT_OF[_wire.CylinderSpec],
    "ngon_z": DRAFT_OF[_wire.NgonZSpec],
    "polygon_z": DRAFT_OF[_wire.PolygonZSpec],
    "ellipse_z": DRAFT_OF[_wire.EllipseZSpec],
    "ring_z": DRAFT_OF[_wire.RingZSpec],
}
_MAT: dict = {
    "const": DRAFT_OF[_wire.ConstMatSpec],
    "lorentz": DRAFT_OF[_wire.LorentzMatSpec],
}
_ATTR: dict = {
    "matrix_frame": DRAFT_OF[_wire.MatrixFrameSpec],
}
_SRC: dict = {
    "soft_source": DRAFT_OF[_wire.SoftSourceSpec],
    "plane_wave": DRAFT_OF[_wire.PlaneWaveSpec],
    "gaussian_beam": DRAFT_OF[_wire.GaussianBeamSpec],
    "mode": DRAFT_OF[_wire.ModeSourceSpec],
}
_MON: dict = {
    "time": DRAFT_OF[_wire.TimeMonSpec],
    "freq": DRAFT_OF[_wire.FreqMonSpec],
    "index": DRAFT_OF[_wire.IndexMonSpec],
}
_PORT = {"port": DRAFT_OF[_wire.PortSpec]}
_MESH: dict = {
    "mesh": DRAFT_OF[_wire.MeshSpec],
}
_MODE_MESH: dict = {
    "mesh": DRAFT_OF[_wire.ModeMeshSpec],
}

class _Allocator:
    __slots__ = ("_next",)

    def __init__(self) -> None:
        self._next = 1

    def issue(self) -> int:
        v = self._next
        self._next += 1
        return v

    def raise_to(self, highest: int) -> None:
        if highest >= self._next:
            self._next = highest + 1

    @property
    def last_id(self) -> int:
        'The highest issued (or raised-to) id -- the value saved as the ``allocator`` key of ``state.json``.'
        return self._next - 1

class _Ref:
    __slots__ = ("_view", "_id")

    def __init__(self, view: "_CollectionView", iid: int) -> None:
        object.__setattr__(self, "_view", view)
        object.__setattr__(self, "_id", iid)

    def _item(self):
        for it in self._view._items:
            if it.id == self._id:
                return it
        raise LookupError(
            f"{self._view._label}[{self._id}]: item no longer exists "
            f"(removed?)")

    def __getattr__(self, name: str):
        return getattr(self._item(), name)

    def __setattr__(self, name: str, value):
        setattr(self._item(), name, value)

    def __repr__(self):
        return f"<{self._view._label}#{self._id}>"

class _CollectionView:
    def __init__(self, owner: "Model", label: str, items: list,
                 kinds: dict) -> None:
        self._model = owner
        self._label = label
        self._items = items
        self._kinds = kinds

    def _resolve(self, key) -> int:
        if isinstance(key, bool):
            raise TypeError("address by int id or str name, not bool")
        if isinstance(key, int):
            for it in self._items:
                if it.id == key:
                    return key
            raise LookupError(f"{self._label}[{key}]: no item with id {key}")
        if isinstance(key, str):
            for it in self._items:
                if it.name == key:
                    return it.id
            raise LookupError(f"{self._label}[{key!r}]: not found")
        raise TypeError(f"address {key!r}: expected int id or str name")

    def __getitem__(self, key) -> _Ref:
        return _Ref(self, self._resolve(key))

    def remove(self, key) -> None:
        iid = self._resolve(key)
        for i, it in enumerate(self._items):
            if it.id == iid:
                del self._items[i]
                return
        raise LookupError(f"{self._label}: id {iid} vanished mid-remove")

    def add(self, kind: str, name=None, node=None) -> str:
        'Add an object of ``kind`` (a wire kind: box / sphere / const / plane_wave / freq / mesh … — the one creation verb; there are no per-kind shells, the kind list …'
        iid = self._model._alloc.issue()
        # Narrow exception: material add accepts a
        # **whole node** -- only the output form of
        # assemble_nk (type check + fields set whole, guarded by the
        # draft's validate_assignment), never per-field kwargs.
        # Shorthand with node as the first argument (add_lorentz(node)):
        # a dict landing in the name slot is swapped into place -- both
        # spellings add_lorentz('n', node) / add_lorentz(node) work.
        if isinstance(name, dict) and node is None:
            name, node = None, name
        if node is not None:
            if not isinstance(node, dict):
                raise TypeError(
                    f"add_{kind}: node must be a dict (a material node "
                    f"from genie.assemble_nk), got "
                    f"{type(node).__name__}")
            if node.get("type") != kind:
                raise ValueError(
                    f"add_{kind} expects a {kind} node, got type "
                    f"{node.get('type')!r}")
            if name is None:
                name = node.get("name")
        if name is None:
            name = f"{kind}_{iid}"
        cls = self._kinds[kind]
        # ``type`` is passed only when the draft carries the field (mesh
        # objects are one-kind collections -- no discriminator field).
        kw = {"name": name, "id": iid}
        if "type" in cls.model_fields:
            kw["type"] = kind
        item = cls(**kw)
        if node is not None:
            for k, v in node.items():
                if k in ("type", "id", "name"):
                    continue
                setattr(item, k, v)     # unknown fields are blocked by the draft (extra=forbid)
        self._items.append(item)
        return name

    def __iter__(self):
        return iter([_Ref(self, it.id) for it in list(self._items)])

    def __len__(self):
        return len(self._items)

class Solver:
    "One declared solver's envelope: ``domain`` (singleton, direct assignment — carries the base grid ``dx/dy/dz`` since Q30) + ``meshes`` / ``sources`` / …"
    __slots__ = ("id", "name", "kind", "domain", "meshes", "sources", "_options", "_FIELDS",
                 "monitors", "ports", "_mesh", "_source", "_monitor", "_port")

    def __init__(self, owner: "Model", name: str, *, kind: str) -> None:
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "id", None)
        object.__setattr__(self, "kind", kind)
        draft = TIME_DOMAIN_DRAFTS[kind]
        object.__setattr__(self, "_FIELDS", tuple(
            k for k in draft.model_fields if k not in _wire._TimeDomainConfig.model_fields))
        object.__setattr__(self, "_options", draft())
        object.__setattr__(self, "domain", DomainDraft())
        self._mesh: list = []
        self._source: list = []
        self._monitor: list = []
        self._port: list = []
        object.__setattr__(self, "meshes",
                           _CollectionView(owner, "meshes", self._mesh,
                                           _MESH))
        object.__setattr__(self, "sources",
                           _CollectionView(owner, "sources",
                                           self._source, _SRC))
        object.__setattr__(self, "monitors",
                           _CollectionView(owner, "monitors",
                                           self._monitor, _MON))
        object.__setattr__(self, "ports",
                           _CollectionView(owner, "ports", self._port, _PORT))

    def __getattr__(self, name):
        if name in self._FIELDS:
            return getattr(self._options, name)
        raise AttributeError(f"{self.kind} envelope has no attribute {name!r}")

    def __setattr__(self, name, value):
        if name in self._FIELDS:
            setattr(self._options, name, value)
            return
        # name / domain are plain assignment (domain swaps on document
        # open); the collection views must not be overwritten
        if name in ("meshes", "sources", "monitors", "ports"):
            raise AttributeError(
                f"{self.name}.{name} is a collection view and "
                f"cannot be overwritten")
        object.__setattr__(self, name, value)

    def __repr__(self):
        return f"<solver {self.name!r}>"

class _ConfigEnvelope:
    __slots__ = ("id", "name", "kind", "_cfg")

    def __setattr__(self, name, value):
        if name in self._FIELDS:
            setattr(self._cfg, name, value)
        elif name in ("name", "_cfg") or name in type(self).__slots__:
            object.__setattr__(self, name, value)
        else:
            raise AttributeError(f"{self.kind} envelope has no attribute {name!r}")

    def __getattr__(self, name):
        if name in self._FIELDS:
            return getattr(self._cfg, name)
        raise AttributeError(f"{self.kind} envelope has no attribute {name!r}")

    def __repr__(self):
        return f"<solver {self.name!r} ({self.kind})>"


class PeriodicEnvelope(_ConfigEnvelope):
    __slots__ = ("_FIELDS",)

    def __init__(self, owner: "Model", name: str, *, kind: str) -> None:
        draft = PERIODIC_DRAFTS[kind]
        object.__setattr__(self, "_FIELDS", tuple(draft.model_fields))
        object.__setattr__(self, "kind", kind)
        self.name = name
        self._cfg = draft()


class ModeEnvelope(_ConfigEnvelope):
    'mode 求解器的包络（Q18）：``domain`` / ``boundary`` 段 + 顶层 ``wavelength`` / ``n_modes`` + ``meshes`` 集合（Q30 对称迁移：带名 2D 加密区对象；domain 携带基础网格）——**无 sources / monitors** …'
    __slots__ = ("meshes",)

    _FIELDS = ("domain", "boundary", "wavelength", "n_modes",
               "n_ref", "rotate_axis", "rotate_angle", "rotate_radius")

    def __init__(self, owner: "Model", name: str) -> None:
        # owner 形参与 Solver 同构（包络不回指模型——结构在 Model 上
        # 共享；owner 只进 meshes 集合视图，换 id 分配器）。
        object.__setattr__(self, "name", name)
        object.__setattr__(self, "id", None)
        object.__setattr__(self, "kind", "mode")
        cfg = ModeConfigDraft()
        cfg.domain = ModeDomainDraft()      # 急建单件：genie.mode.domain.axis 直达
        cfg.mesh = []
        cfg.boundary = {}
        object.__setattr__(self, "_cfg", cfg)
        object.__setattr__(self, "meshes",
                           _CollectionView(owner, "meshes", cfg.mesh,
                                           _MODE_MESH))

_ENVELOPE_OF = {
    **{k: partial(Solver, kind=k) for k in TIME_DOMAIN_DRAFTS},
    "mode": ModeEnvelope,
    **{k: partial(PeriodicEnvelope, kind=k) for k in PERIODIC_DRAFTS},
}
SOLVER_KINDS = tuple(_ENVELOPE_OF)

class Model:
    'The core-side body: shared structure + declared solver envelopes (semantics live in core, values live in worker).'
    def __init__(self) -> None:
        self._alloc = _Allocator()
        self.parameters: dict = {}
        self._global_source: dict = {}
        self._global_monitor: dict = {}
        self._geometry: list = []
        self._materials: list = []
        self._attributes: list = []
        self.geometry = _CollectionView(self, "geometry", self._geometry, _GEO)
        self.materials = _CollectionView(self, "materials", self._materials, _MAT)
        self.attributes = _CollectionView(self, "attributes",
                                          self._attributes, _ATTR)
        self._solvers: dict[str, Solver] = {}

    # -- solvers ------------------------------------------------------

    def add_solver(self, name, kind=None) -> Solver:
        kind = kind or name
        """Declare a solver. **声明只建空包络**（Q48 改裁 2026-11-28）：
        文档只存显式选择；求解器的默认值由 ``to_config`` / ``to_view``
        在边界补全（`core/model/defaults.py`），不在创建时物化、GUI 零 seed。
        The name follows the wire ``_SOLVER_NAME`` pattern (same ruler as
        the protocol -- no second regex here). Duplicate declaration is an
        error (it would silently discard the existing envelope). **One
        fdtd envelope per document** (2026-11-24 站长拍) — a second
        fdtd-kind declaration is rejected the same loud way."""
        if not isinstance(name, str) or not _SOLVER_RE.fullmatch(name):
            raise ValueError(
                f"bad solver name {name!r} — expected a lower-case "
                f"identifier like 'fdtd' / 'mode' (same pattern as the "
                f"wire format)")
        if name in self._solvers:
            raise ValueError(
                f"solver {name!r} is already declared — envelopes hold "
                f"solver state, re-declaring would discard it "
                f"(use the existing genie.{name})")
        if kind not in SOLVER_KINDS:
            raise ValueError(
                f"solver kind must be {'|'.join(SOLVER_KINDS)}, got {kind!r}")
        if kind == FDTD_KIND and any(
                s.kind == FDTD_KIND for s in self._solvers.values()):
            raise ValueError(
                "one document holds one fdtd envelope — the fdtd solver "
                "is already declared (edit genie.fdtd; another mode "
                "solver via genie.add_solver(type='mode'))")
        cls = _ENVELOPE_OF[kind]
        s = cls(self, name)
        object.__setattr__(s, "id", self._alloc.issue())
        self._solvers[name] = s
        return s

    def rename_solver(self, old: str, new: str) -> None:
        'Rename a declared solver (2026-11-25 站长拍：mode 实例可改名）。'
        if old not in self._solvers:
            raise LookupError(
                f"solver {old!r} is not declared — cannot rename it")
        if new == old:
            return
        if not isinstance(new, str) or not _SOLVER_RE.fullmatch(new):
            raise ValueError(
                f"bad solver name {new!r} — expected a lower-case identifier "
                f"like 'fdtd' / 'mode' (same pattern as the wire format)")
        if new in self._solvers:
            raise ValueError(
                f"solver {new!r} is already declared — names are identities")
        object.__setattr__(self._solvers[old], "name", new)
        items = [(new if k == old else k, v) for k, v in self._solvers.items()]
        self._solvers.clear()
        self._solvers.update(items)

    def remove_solver(self, name: str) -> None:
        'Undeclare a solver (2026-11-24 站长拍：声明制对称——能声明 就能反悔).'
        self._solvers.pop(name, None)

    def envelope(self, name) -> Solver:
        "The declared solver's envelope. **No default** (2026-11-24 站长拍)：fdtd declares like any other solver — an undeclared name is a one-line error pointing at …"
        try:
            return self._solvers[name]
        except KeyError:
            if isinstance(name, str) and _SOLVER_RE.fullmatch(name):
                raise LookupError(
                    f"solver {name!r} is not declared — call "
                    f"genie.add_solver({name!r}) first") from None
            raise AttributeError(
                f"model has no attribute {name!r}") from None

    def solver_list(self, global_source: dict | None = None,
                    global_monitor: dict | None = None) -> list:
        'The declared solvers as ``[{"id", "name", "kind", "config"}]`` (the GUI\'s one fact source — solvers are model declarations, not wire payload: the list rides …'
        out = []
        for n, s in self._solvers.items():
            kind = s.kind
            out.append({"id": s.id, "name": n, "kind": kind,
                        "config": effective_config(
                            self._envelope_conf_raw(s), kind,
                            global_source=global_source,
                            global_monitor=global_monitor)})
        return out

    # -- promotion ------------------------------------------------------

    def _wire_monitor_raw(self, mon) -> dict:
        me = getattr(mon, "mode_expansion", None)
        ref = getattr(mon, "_mode_expansion_ref", None)
        if ref is None:
            if not (isinstance(me, dict) and "mode_solver" in me):
                return to_wire(mon)
            ref = me
        ref = dict(ref)
        sid = ref.pop("mode_solver_id", None)
        name = ref.pop("mode_solver", None)
        env = None
        if sid is not None:
            env = next((s for s in self._solvers.values()
                        if getattr(s, "id", None) == sid), None)
        if env is None and name is not None:
            env = self._solvers.get(name)
        if not isinstance(env, ModeEnvelope):
            out = to_wire(mon)
            fallback = dict(ref)
            if name is not None:
                fallback["mode_solver"] = name
            elif sid is not None:
                fallback["mode_solver_id"] = sid
            out["mode_expansion"] = fallback
            return out
        profile = {k: to_wire(getattr(env, k)) for k in (
            "n_modes", "n_ref", "boundary", "rotate_axis", "rotate_angle",
            "rotate_radius") if getattr(env, k, None) is not None}
        if "freq" in ref:
            profile["freq"] = ref.pop("freq")
        if ref:
            raise ValueError(
                f"mode_expansion reference has unknown key(s) "
                f"{sorted(ref)} (only mode_solver / freq)")
        return {**to_wire(mon), "mode_expansion": profile}

    def to_config(self, solver: str | None = None) -> dict:
        cfg = self.run_template(solver)
        if cfg.get("solver") in PERIODIC_DRAFTS:
            from ..param.resolve import resolve_parameters
            return resolve_parameters(cfg)
        return cfg

    def run_template(self, solver: str | None = None) -> dict:
        """Fill defaults and strip disabled items before resolving a point."""
        if solver is not None:
            s = self.envelope(solver)
        elif not self._solvers:
            return drop_disabled({"model": self._document_model()})
        else:
            s = self._solvers[next(iter(self._solvers))]
        kind = s.kind
        timed = kind in TIME_DOMAIN_DRAFTS
        model = effective_model(
            self._document_model(), with_global_source=timed, with_global_monitor=timed)
        gs = model.get("global_source") if timed else None
        gm = model.get("global_monitor") if timed else None
        cfg = {
            "model": model,
            "config": effective_config(
                self._envelope_conf_raw(s), kind, global_source=gs,
                global_monitor=gm, strip_authoring=True),
        }
        # authoring-only document state never rides the payload
        cfg["model"].pop("global_source", None)
        cfg["model"].pop("global_monitor", None)
        cfg["solver"] = kind
        return drop_disabled(cfg)

    def to_view(self, resolved: bool = False) -> dict:
        'The GUI projection: the **document shape** with effective values.'
        timed = any(s.kind in TIME_DOMAIN_DRAFTS for s in self._solvers.values())
        with_gs = timed or bool(self._global_source)
        with_gm = timed or bool(self._global_monitor)
        model = effective_model(
            self._document_model(), with_global_source=with_gs,
            with_global_monitor=with_gm)
        view = {
            "model": model,
            "solvers": self.solver_list(
                model.get("global_source"), model.get("global_monitor")),
        }
        return self._resolved_view(view) if resolved else view

    @staticmethod
    def _resolved_view(view: dict) -> dict:
        from ..param.resolve import resolve_parameters
        solvers: list = []
        out_model = None
        for sv in view.get("solvers") or []:
            out = resolve_parameters({
                "model": view["model"],
                "solver": sv["kind"],
                "config": sv.get("config") or {}}, for_view=True)
            out_model = out["model"]
            solvers.append({**sv, "config": out.get("config") or sv.get("config")})
        if out_model is None:
            out_model = resolve_parameters({"model": view["model"]})["model"]
        return {"model": out_model, "solvers": solvers}

    def to_document(self) -> dict:
        'The **authoring document** (the ``simconfig.json`` member of a ``.gensim``): shared structure + **every declared solver envelope, by name** — nothing is …'
        mdl = self._document_model()
        solvers = []
        for name, s in self._solvers.items():
            solvers.append({"id": s.id, "name": name, "kind": s.kind,
                            "config": self._envelope_conf_raw(s)})
        return {"model": mdl, "solvers": solvers}

    def _document_model(self) -> dict:
        mdl = {
            "materials": [to_wire(i) for i in self._materials],
            "geometry": [to_wire(i) for i in self._geometry],
            # Empty attributes are OMITTED: the wire key is additive and
            # legacy configs must stay byte-identical (digest unchanged).
            "parameters": dict(self.parameters),
        }
        if self._attributes:
            mdl["attributes"] = [to_wire(i) for i in self._attributes]
        if self._global_source:
            mdl["global_source"] = copy.deepcopy(self._global_source)
        if self._global_monitor:
            mdl["global_monitor"] = copy.deepcopy(self._global_monitor)
        return mdl

    def _envelope_conf_raw(self, s) -> dict:
        if isinstance(s, _ConfigEnvelope):
            return to_wire(s._cfg)
        return {
            **to_wire(s._options),
            "domain": to_wire(s.domain),
            "mesh": [to_wire(i) for i in s._mesh],
            "source": [to_wire(i) for i in s._source],
            "monitor": [self._wire_monitor_raw(i) for i in s._monitor],
            "port": [to_wire(i) for i in s._port],
        }

    @property
    def last_id(self) -> int:
        "The id allocator's read-only port: when saving, the worker writes the ``allocator`` key of ``state.json``."
        return self._alloc.last_id

    @classmethod
    def from_config(cls, cfg: dict, *, next_id: int | None = None) -> "Model":
        'Open a document (the **Q38 slot layout**): ``{model, solvers: [{name, kind, config}, …]}`` → Model with **every** declared envelope restored by name — a …'
        if "model" not in cfg or "solvers" not in cfg:
            raise ValueError(
                "not a Q38 slot document (no 'model'/'solvers' section) — "
                "older documents (single-config or flat) are not openable "
                "after the Q38 breaking cut; rebuild the model")
        model = cfg.get("model") or {}
        slots = cfg.get("solvers") or []
        m = cls()
        all_meshes: list = []
        all_ports: list = []
        all_src: list = []
        all_mon: list = []
        for slot in slots:
            if "id" not in slot:
                raise ValueError(
                    f"solver slot {slot.get('name')!r} has no id 鈥?documents "
                    f"saved before the 2026-11-25 identity cut are not openable; "
                    f"rebuild the model")
            name = slot.get("name")
            kind = slot.get("kind")
            conf = slot.get("config") or {}
            if kind not in _ENVELOPE_OF:
                raise ValueError(
                    f"solver {name!r} (kind {kind!r}) has no SDK envelope "
                    f"(known: {', '.join(SOLVER_KINDS)}) — the wire passes "
                    f"it through, but this SDK cannot edit that envelope "
                    f"shape")
            s = m.add_solver(name, kind)
            object.__setattr__(s, "id", int(slot["id"]))
            if kind in TIME_DOMAIN_DRAFTS:
                s._options = TIME_DOMAIN_DRAFTS[kind].model_validate({
                    k: v for k, v in conf.items() if k not in _wire._TimeDomainConfig.model_fields})
                s.domain = DomainDraft.model_validate(conf.get("domain") or {})
                for raw in conf.get("mesh") or []:
                    s._mesh.append(MeshDraft.model_validate(raw))
                for raw in conf.get("source") or []:
                    if raw.get("type") not in _SRC:
                        raise ValueError(
                            f"source: unknown item type {raw.get('type')!r}")
                    s._source.append(_SRC[raw["type"]].model_validate(raw))
                for raw in conf.get("monitor") or []:
                    if raw.get("type") not in _MON:
                        raise ValueError(
                            f"monitor: unknown item type "
                            f"{raw.get('type')!r}")
                    s._monitor.append(
                        _MON[raw["type"]].model_validate(raw))
                for raw in conf.get("port") or []:
                    s._port.append(_PORT["port"].model_validate(raw))
                all_ports += s._port
                all_meshes += s._mesh
                all_src += s._source
                all_mon += s._monitor
            elif kind in PERIODIC_DRAFTS:
                s._cfg = PERIODIC_DRAFTS[kind].model_validate(conf)
            else:
                s._cfg = ModeConfigDraft.model_validate(conf)
                mesh_items = s._cfg.mesh or []
                # rebind the collection to the restored list (the view was
                # built against the envelope's original empty list)
                s.meshes._items = mesh_items
                all_meshes += mesh_items
        m.parameters = dict(model.get("parameters") or {})
        gs = model.get("global_source")
        if isinstance(gs, dict):
            m._global_source = copy.deepcopy(gs)
        gm = model.get("global_monitor")
        if isinstance(gm, dict):
            m._global_monitor = copy.deepcopy(gm)
        for kinds, items, src, key in (
                (_GEO, m._geometry, model, "geometry"),
                (_MAT, m._materials, model, "materials"),
                (_ATTR, m._attributes, model, "attributes")):
            for raw in src.get(key) or []:
                kind = raw.get("type")
                if kind not in kinds:
                    raise ValueError(f"{key}: unknown item type {kind!r}")
                items.append(kinds[kind].model_validate(raw))
        highest = max(
            [next_id or 0]
            + [getattr(sv, "id", None) for sv in m._solvers.values()
               if getattr(sv, "id", None) is not None]
            + [it.id for it in (m._geometry + m._materials + m._attributes
                                + all_src + all_mon + all_meshes + all_ports)
               if it.id is not None])
        m._alloc.raise_to(highest)
        return m
