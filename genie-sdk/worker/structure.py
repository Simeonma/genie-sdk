"""genie.worker.structure — the structure-group machine (Q12): the
document registry, the owner bookkeeping, and the rebuild.

Design anchors (DECISIONS Q12, 2026-11-30 站长拍，A 案):

- **the stored artifact is a real function**: ``def <name>(genie, p1,
  …):`` + body. Opening a structure parses the signature → the GUI's
  Inputs table; editing the table (add / delete a parameter) recomposes
  the header; the GUI edits only the **body** (``set(addr, body=…)``).
  One parse/compose implementation lives here — no second parser.
- **simconfig is the single truth**: products are ordinary model
  components; the recipe ``{script, inputs}`` is a birth record + a
  rebuild tool, not a parametric DAG. Manual edits to products drift;
  the next build converges (unconditional overwrite).
- **inputs are values keyed by the function's parameter names**: an
  input ``None`` = not yet set (build refuses quietly on it) or, via a
  write, deletion of the parameter (header recomposed).
- **write = rebuild** (the one rule): a body write, a parameter
  add / delete, or a value write rebuilds immediately. Event-driven
  only: one explicit write, one rebuild.
- **ownership is recorded by the SDK, not returned by the user**: while
  a build runs, ``env._structure_ctx`` names the active structure and
  the add verbs stamp ``owner`` on every geometry / material they create
  (foreign key on the child — the Q46 ``use_global`` shape; stripped at
  the payload boundary by ``core.model.defaults.drop_disabled``).
"""
from __future__ import annotations

import os

from genie.core import archive

from .recipe import (compose_script, live_model as _live_model, parse_entry,
                     resolve_inputs)

__all__ = ["add_verb", "build", "delete_verb", "purge", "rebuild_all",
           "sync_structures", "parse_entry", "compose_script", "CTX_ATTR"]

#: The attribute exec.py's owner accounting reads (set on the ExecContext
#: for the duration of one build; absent / None = normal session writes).
CTX_ATTR = "_structure_ctx"


def sync_structures(env) -> None:
    """Registry → document (immediate atomic write when the document
    exists; no document = deferred to staging / ``save``)."""
    doc = env.doc_path
    if doc and os.path.isfile(doc):
        archive.write_structures(doc, env.structures)


def add_verb(env, name):
    """**Create an empty structure entry** (placeholder — ``script`` /
    ``body`` / inputs arrive via ``genie.set``). Same name → one-line
    error."""
    if not name:
        raise TypeError("add_structure(name): name is required")
    if name in env.structures:
        raise RuntimeError(
            f"structure {name!r} already exists — set('structure.{name}', "
            f"script=...) to change its code")
    env.structures[name] = {"script": "", "inputs": {},
                            "position": [0.0, 0.0, 0.0],
                            "enabled": None}
    log = getattr(env, "structure_log", None)
    if log is not None:
        log.pop(name, None)
    sync_structures(env)


def purge(env, name) -> "list[str]":
    """Delete every model component whose ``owner`` is this structure
    (geometry + materials). Returns the purged names (for drift reports:
    names the new code no longer produces)."""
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


def _offset_products(env, name, position) -> None:
    """Translate every product this structure owns by the structure-level
    ``position`` (Q12 General settings): the code's own coordinates **plus**
    this position = the real placement. Geometry with ``center`` moves the
    center; ``polygon_z`` has no center, so every finite vertex moves (the
    nan separators stay) and ``z_range`` shifts. Expression slots in a
    product's center are refused with one line (offsetting needs numbers)."""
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
    """Append one line to the structure's build log (the GUI's terminal-
    style output under the code). In-memory only, capped at 100 lines."""
    log = getattr(env, "structure_log", None)
    if log is None:
        log = env.structure_log = {}
    lines = log.setdefault(name, [])
    lines.append(line)
    del lines[:-100]


def build(env, name) -> "list[str] | None":
    """**Rebuild**: validate the stored function → refuse quietly when a
    parameter has no value (``None``) → purge owner products → exec the
    function → call ``<name>(genie, **values)``. Returns the products
    created this run; a mid-run failure leaves partial products (cleaned
    by the next successful build). The outcome (ok / error / products) is
    recorded on ``env.structure_status[name]`` — the GUI's feedback box
    reads it from the snapshot."""
    entry = env.structures.get(name)
    if entry is None:
        raise RuntimeError(
            f"no structure named {name!r} — add_structure({name!r}) first")
    try:
        return _build(env, name, entry)
    except Exception as e:
        detail = f"{type(e).__name__}: {e}"
        status = getattr(env, "structure_status", None)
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

    ns = dict(env.current_ns())
    exec(compile(code, f"<genie-structure:{name}>", "exec"), ns)
    fn = ns.get(name)
    if not callable(fn):
        raise RuntimeError(
            f"structure {name!r}: exec did not yield a callable {name!r}")
    # genie 用 ns 里现成的那份——exec.py 每次注入保证它在，且 fresh 跑
    # 途中它指向脚本正在建的模型（换血前 env.model 还是旧的；此前此处
    # 自行 bind(env.model) = 第二份真相，fresh Run 的结构产物全落进被
    # 换掉的旧模型——2026-12-01 bench7 实测丢产物根因）。缺 genie =
    # 内部契约已破，大声炸。
    g = ns["genie"]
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
            # 整组 disable（Q12）：产物照常生成，但全部置 enabled=False →
            # 3D 不渲染、载荷边界 drop_disabled 整剔（对象仍在文档里，可逆）
            m = _live_model(env)
            for coll in (m._geometry, m._materials):
                for it in coll:
                    if getattr(it, "owner", None) == name:
                        it.enabled = False
    finally:
        setattr(env, CTX_ATTR, prev)
    m = _live_model(env)
    products = [f"{label}.{it.name}"
                for label, coll in (("geometry", m._geometry),
                                    ("material", m._materials))
                for it in coll
                if getattr(it, "owner", None) == name]
    status = getattr(env, "structure_status", None)
    if status is None:
        status = env.structure_status = {}
    status[name] = {"ok": True, "error": None, "products": products}
    _log(env, name, f"build ok · {len(products)} product(s)")
    return products


def rebuild_all(env) -> "dict[str, list[str] | None]":
    """参数写的伴生重建（2026-12-01 站长拍）：重跑**所有**结构。不做
    「哪个结构用了哪个参数」的依赖追踪——结构是纯函数、重建毫秒级，
    追踪表是会漂移的第二本账；全量重建永远正确。失败**不抛**：参数写
    本身合法（因），结构错误是果——记 status（GUI 结构卡红字可见），
    不把合法的参数写判死。返回 {结构名: 产物清单 | None(失败)}。"""
    out: "dict[str, list[str] | None]" = {}
    for name in list(getattr(env, "structures", None) or {}):
        try:
            out[name] = build(env, name)
        except Exception:                   # noqa: BLE001 — status 已记
            out[name] = None
    return out


def delete_verb(env, name) -> None:
    """**Delete one**: the registry entry + every product it owns (the
    document member is rewritten when it exists). Idempotent: unknown
    names are silent."""
    if name not in env.structures:
        return
    purge(env, name)
    env.structures.pop(name, None)
    log = getattr(env, "structure_log", None)
    if log is not None:
        log.pop(name, None)
    status = getattr(env, "structure_status", None)
    if status is not None:
        status.pop(name, None)
    doc = env.doc_path
    if doc and os.path.isfile(doc):
        archive.write_structures(doc, env.structures)
