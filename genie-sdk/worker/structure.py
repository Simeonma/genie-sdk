'genie.worker.structure — the structure-group machine (Q12): the document registry, the owner bookkeeping, and the rebuild.'
from __future__ import annotations

from genie.core import archive

from . import chain
from .recipe import (exec_entry, live_model as _live_model, parse_entry,
                     resolve_inputs)

__all__ = ["add_verb", "build", "delete_verb", "purge", "products_of",
           "rebuild_all", "CTX_ATTR"]

#: The attribute exec.py's owner accounting reads (set on the ExecContext
#: for the duration of one build; absent / None = normal session writes).
CTX_ATTR = "_structure_ctx"

def add_verb(env, name):
    '**Create an empty structure entry** (placeholder — ``script`` / ``body`` / inputs arrive via ``genie.set``).'
    if not name:
        raise TypeError("add_structure(name): name is required")
    if name in env.structures:
        raise RuntimeError(
            f"structure {name!r} already exists — set('structure.{name}', "
            f"script=...) to change its code")
    env.structures[name] = {"script": "", "inputs": {},
                            "position": [0.0, 0.0, 0.0],
                            "enabled": None}
    log = env.structure_log
    if log is not None:
        log.pop(name, None)
    chain.sync_member(env, archive.write_structures, env.structures)

def purge(env, name) -> "list[str]":
    'Delete every model component whose ``owner`` is this structure (geometry + materials).'
    model = _live_model(env)
    removed = []
    mat_meta = (getattr(env, "api_state", None) or {}).get("mat_meta", {})
    for coll, view in ((model._geometry, model.geometry),
                       (model._materials, model.materials)):
        is_geo = coll is model._geometry
        label = "geometry" if is_geo else "material"
        for it in list(coll):
            if getattr(it, "owner", None) != name:
                continue
            view.remove(it.name)
            if not is_geo:
                mat_meta.pop(it.name, None)   # library fit meta dies with it
            removed.append(f"{label}.{it.name}")
    return removed

def products_of(model, name) -> "list[str]":
    'The geometry + material addresses whose ``owner`` is this structure.'
    return [f"{label}.{it.name}"
            for label, coll in (("geometry", model._geometry),
                                ("material", model._materials))
            for it in coll
            if getattr(it, "owner", None) == name]

def _offset_products(env, name, position) -> None:
    dx, dy, dz = (float(v) for v in position)
    if dx == 0.0 and dy == 0.0 and dz == 0.0:
        return
    for it in _live_model(env)._geometry:
        if getattr(it, "owner", None) != name:
            continue
        if getattr(it, "type", None) == "polygon_z":
            verts = []
            for x, y in (it.vertices or []):
                if isinstance(x, str) or isinstance(y, str):
                    raise RuntimeError(
                        f"structure {name!r}: cannot offset polygon "
                        f"{it.name!r} — its vertices hold expression "
                        f"strings (position needs numbers)")
                if x != x or y != y:          # nan separator: keep as-is
                    verts.append((x, y))
                else:
                    verts.append((x + dx, y + dy))
            it.vertices = verts
            zr = it.z_range
            if zr is not None:
                it.z_range = (zr[0] + dz, zr[1] + dz)
            continue
        if not hasattr(it, "center"):
            continue
        c = list(it.center) if it.center is not None else [0.0, 0.0, 0.0]
        for k, d in zip(range(3), (dx, dy, dz)):
            if isinstance(c[k], str):
                raise RuntimeError(
                    f"structure {name!r}: cannot offset geometry {it.name!r}"
                    f" — its center holds an expression string (position "
                    f"needs numbers)")
            base = 0.0 if c[k] is None else c[k]
            c[k] = base + d
        it.center = tuple(c)

def _log(env, name, line: str) -> None:
    log = env.structure_log
    if log is None:
        log = env.structure_log = {}
    lines = log.setdefault(name, [])
    lines.append(line)
    del lines[:-100]

def build(env, name) -> "list[str] | None":
    '**Rebuild**: validate the stored function → refuse quietly when a parameter has no value (``None``) → purge owner products → exec the function → call …'
    entry = env.structures.get(name)
    if entry is None:
        raise RuntimeError(
            f"no structure named {name!r} — add_structure({name!r}) first")
    try:
        return _build(env, name, entry)
    except Exception as e:
        detail = f"{type(e).__name__}: {e}"
        status = env.structure_status
        if status is None:
            status = env.structure_status = {}
        status[name] = {"ok": False, "error": detail, "products": []}
        _log(env, name, f"build failed: {detail}")
        raise

def _build(env, name, entry) -> "list[str]":
    code = entry.get("script") or ""
    if not code:
        raise RuntimeError(
            f"structure {name!r} has no script — set('structure.{name}', "
            f"body=...) or script=<function text> first")
    parsed = parse_entry(code, name)
    inputs = entry.get("inputs") or {}
    if not isinstance(inputs, dict):
        raise RuntimeError(
            f"structure {name!r}: inputs must be a dict "
            f"{{parameter: value}}, got {type(inputs).__name__}")
    missing = [p for p in parsed["params"] if inputs.get(p) is None]
    if missing:
        raise RuntimeError(
            f"structure {name!r} needs input(s) {', '.join(missing)} — "
            f"set('structure.{name}', {missing[0]}=<value>) first")
    purge(env, name)

    fn = exec_entry(env, code, name, "structure")
    g = env.current_ns()["genie"]
    values = resolve_inputs(_live_model(env),
                            {p: inputs[p] for p in parsed["params"]})
    prev = getattr(env, CTX_ATTR, None)
    setattr(env, CTX_ATTR, name)
    try:
        fn(g, **values)
        pos = entry.get("position") or [0.0, 0.0, 0.0]
        if not isinstance(pos, (list, tuple)) or len(pos) != 3:
            raise RuntimeError(
                f"structure {name!r}: position must be [x, y, z], got "
                f"{pos!r}")
        _offset_products(env, name, pos)
        if entry.get("enabled") is False:
            m = _live_model(env)
            for coll in (m._geometry, m._materials):
                for it in coll:
                    if getattr(it, "owner", None) == name:
                        it.enabled = False
    finally:
        setattr(env, CTX_ATTR, prev)
    products = products_of(_live_model(env), name)
    status = env.structure_status
    if status is None:
        status = env.structure_status = {}
    status[name] = {"ok": True, "error": None, "products": products}
    _log(env, name, f"build ok · {len(products)} product(s)")
    return products

def rebuild_all(env) -> "dict[str, list[str] | None]":
    '参数写的伴生重建（2026-12-01 站长拍）：重跑**所有**结构。不做 「哪个结构用了哪个参数」的依赖追踪——结构是纯函数、重建毫秒级， 追踪表是会漂移的第二本账；全量重建永远正确。失败**不抛**：参数写 本身合法（因），结构错误是果——记 status（GUI 结构卡红字可见）， 不把合法的参数写判死。返回 …'
    out: "dict[str, list[str] | None]" = {}
    for name in list(env.structures or {}):
        try:
            out[name] = build(env, name)
        except Exception:                   # noqa: BLE001 — status 已记
            out[name] = None
    return out

def delete_verb(env, name) -> None:
    '**Delete one**: the registry entry + every product it owns (the document member is rewritten when it exists).'
    if name not in env.structures:
        return
    purge(env, name)
    env.structures.pop(name, None)
    log = env.structure_log
    if log is not None:
        log.pop(name, None)
    status = env.structure_status
    if status is not None:
        status.pop(name, None)
    chain.sync_member(env, archive.write_structures, env.structures)
