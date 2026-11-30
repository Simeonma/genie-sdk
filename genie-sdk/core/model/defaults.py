"""Authoring defaults as a pure function (L-62, 2026-11-28).

The document stores only explicit choices.  Defaults are applied when a
solver config becomes a **view** or a **submit payload**:

    to_document  -> raw (explicit choices only)
    to_view      -> effective (this module)
    to_config    -> effective (this module)

No creation seeding, no draft inheritance, no from_config migration, no
GUI seeds.  A default is "the value used when the document does not say";
it is never written back into the document.

Conditional defaults (boundary kind, mode axis) are resolved here as
branches: the effective output contains only the fields that apply to the
chosen kind/axis, so no setter has to clear stale keys.
"""
from __future__ import annotations

import copy
from typing import Any

#: speed of light (m/s) — the default band is anchored at 1.55 µm
C0 = 299792458.0

#: 放置词汇 v2（2.0.6a1）的默认域：center 原点、三轴 2 µm（等价旧
#: DEFAULT_RANGE (-1 µm, 1 µm)）
DEFAULT_CENTER = (0.0, 0.0, 0.0)
DEFAULT_SIZE = 2.0e-6
DEFAULT_SPACING = 5.0e-8
DEFAULT_TOTAL_TIME = 1.0e-12
DEFAULT_CFL = 0.99
DEFAULT_AUTO_SHUTOFF = 1.0e-6
DEFAULT_WAVELENGTH = 1.55e-6
DEFAULT_NMODES = 1

DEFAULT_SOURCE_FREQ = C0 / 1.55e-6          # 1.55 µm
DEFAULT_SOURCE_BW = 20.0e12
DEFAULT_MON_CENTER = 300.0e12
DEFAULT_MON_BW = 120.0e12
DEFAULT_MON_N = 200

FACES = ("x_min", "x_max", "y_min", "y_max", "z_min", "z_max")
MODE_TRANSVERSE = {"x": ("y", "z"), "y": ("x", "z"), "z": ("x", "y")}

BOUNDARY_PML = {"layers": 12, "kappa_max": 1.0, "order": 3}
BOUNDARY_BLOCH = {"k": [0.0, 0.0, 0.0], "from_source": False}

SOFT_POLARIZATION = [[1.0, 0.0], [0.0, 0.0], [0.0, 0.0]]

#: Global monitor defaults (B 案，2026-11-28 站长拍)：测量频谱独立于激励
#: （global_source）——频段/点数/apodize 是测量侧参数；apodize 不预设
#: （无窗 = 矩形窗），显式给才生效。``spectrum_from_source``（同日终拍：
#: 默认 on）= 频段跟源走（显式 False = 独立）。
GLOBAL_MONITOR_DEFAULTS = {
    "freq": C0 / 1.55e-6,
    "bandwidth": 20.0e12,
    "n": 200,
    "spectrum_from_source": True,
}

#: Global source values (document-level singleton). Which sources follow it
#: is NOT stored here (2026-11-30 站长拍): the ownership flag lives on each
#: source (``use_global``); the resolver expands it into payloads.
#: Only the genuinely shared trio lives here — ``phase`` / ``amplitude`` are
#: per-source properties (a circular pair differs in phase, a pumped pair in
#: amplitude), so they stay on the source (2026-11-30 站长第二拍).
GLOBAL_SOURCE_DEFAULTS = {
    "freq": C0 / 1.55e-6,
    "bandwidth": 20.0e12,
    "delay": 0.0,
}


def _set(d: dict, key: str, value: Any) -> None:
    """Fill only an absent/None slot; explicit 0/False/"" values win."""
    if d.get(key) is None:
        d[key] = copy.deepcopy(value)


def _set_slot(d: dict, key: str, axis: str, value: Any) -> None:
    """Slot-level fill for the mode-side center/size window pairs
    (2.0.6a1): the arrays are triplets with per-slot null; only an
    absent/null slot is filled."""
    i = "xyz".index(axis)
    arr = d.get(key)
    if arr is None:
        arr = [None, None, None]
        d[key] = arr
    if arr[i] is None:
        arr[i] = value


def _boundary_face(raw: Any) -> dict:
    """One boundary face: only the fields that apply to its kind."""
    raw = dict(raw or {})
    kind = raw.get("kind") or "pec"
    out: dict[str, Any] = {"kind": kind}
    if kind == "pml":
        for k, v in BOUNDARY_PML.items():
            out[k] = raw[k] if raw.get(k) is not None else v
        if raw.get("reflection") is not None:
            out["reflection"] = raw["reflection"]
    elif kind == "bloch":
        out["k"] = copy.deepcopy(
            raw["k"] if raw.get("k") is not None else BOUNDARY_BLOCH["k"])
        out["from_source"] = bool(raw.get("from_source", False))
    return out


def _domain(d: dict) -> None:
    # placement vocabulary v2 (2.0.6a1): center + size; a spacing table
    # defines the base grid itself and its window must be explicit (the
    # default window could not cover the table)
    if not any(d.get(f"{a}_spacing") for a in "xyz"):
        _set(d, "center", list(DEFAULT_CENTER))
        _set(d, "size", [DEFAULT_SIZE] * 3)
    _set(d, "total_time", DEFAULT_TOTAL_TIME)
    _set(d, "cfl", DEFAULT_CFL)
    _set(d, "auto_shutoff", DEFAULT_AUTO_SHUTOFF)
    # base grid: only when this axis has no spacing table (Q31 mutual exclusion)
    for a in "xyz":
        if not d.get(f"{a}_spacing"):
            _set(d, f"d{a}", DEFAULT_SPACING)
    raw = d.get("boundary") or {}
    d["boundary"] = {f: _boundary_face(raw.get(f)) for f in FACES}


def _mesh(m: dict) -> None:
    """加密区：放置不补（2026-11-28 站长拍）——wire 层 center/size
    必填，缺 = 422（用户的决定，不回落域范围）；factor/growth 是
    常数默认（不依存任何其他对象）。"""
    for a in "xyz":
        _set(m, f"factor_{a}", 1)
    _set(m, "growth_rate", 1.2)


def _source(s: dict) -> None:
    # 跟随全局 = 源自己的 use_global 槽（2026-11-30 站长拍）：None = 自动
    # ——作者没写任何**共享**时域字段就跟随（判定必须在下面补默认之前，
    # 否则每个源都被"补"成了独立）。phase/amplitude 不属共享组（第二拍）。
    if s.get("use_global") is None:
        s["use_global"] = not any(
            k in s for k in ("freq", "bandwidth", "delay"))
    _set(s, "freq", DEFAULT_SOURCE_FREQ)
    _set(s, "bandwidth", DEFAULT_SOURCE_BW)
    _set(s, "delay", 0.0)
    _set(s, "phase", 0.0)
    t = s.get("type")
    if t == "soft_source":
        _set(s, "amplitude", 1.0)
        _set(s, "center", [0.0, 0.0, 0.0])
        _set(s, "polarization", SOFT_POLARIZATION)
        _set(s, "kind", "electric")
    elif t in ("plane_wave", "gaussian_beam"):
        _set(s, "amplitude", 1.0)
        _set(s, "direction", "+")
        _set(s, "propagation_axis", "z")
        _set(s, "theta", 0.0)
        _set(s, "phi", 0.0)
        _set(s, "psi", 0.0)
        if t == "gaussian_beam":
            # wire 必填（gt=0、无默认）——resolver 给缺省孔径（站长拍
            # 2026-11-28：2 µm）；文档不物化，用户写了就用显式值
            _set(s, "radius", 2.0e-6)
        # center / size 不补（2026-11-28 站长拍）：放置是用户的决定，
        # 不回落域范围——wire 上两者 Optional，缺就是缺（不拦）。
    elif t == "mode":
        _set(s, "amplitude", 1.0)
        _set(s, "rotate_angle", 0.0)
        _set(s, "rotate_radius", 0.0)
        sel = s.get("mode_selection")
        if not isinstance(sel, dict):
            s["mode_selection"] = {"n_modes": 1, "index": 0}
        else:
            _set(sel, "n_modes", 1)
            _set(sel, "index", 0)


def _monitor(m: dict) -> None:
    _set(m, "center", [0.0, 0.0, 0.0])
    ds = m.get("down_sample")
    if isinstance(ds, dict):
        _set(ds, "stride", 1)
    t = m.get("type")
    if t == "time":
        _set(m, "size", [0.0, 0.0, 0.0])
        _set(m, "field", "all")
    elif t == "freq":
        # 跟随全局 = monitor 自己的 use_global 槽：None = 自动——作者没写
        # freq/apodize 就跟随（判定在补默认之前）
        if m.get("use_global") is None:
            m["use_global"] = not any(k in m for k in ("freq", "apodize"))
        _set(m, "size", [0.0, 0.0, 0.0])
        _set(m, "field", "all")
        freq = m.get("freq")
        if not isinstance(freq, dict):
            m["freq"] = {"center": DEFAULT_MON_CENTER,
                         "bw": DEFAULT_MON_BW, "n": DEFAULT_MON_N}
        else:
            _set(freq, "center", DEFAULT_MON_CENTER)
            _set(freq, "bw", DEFAULT_MON_BW)
            _set(freq, "n", DEFAULT_MON_N)
    elif t == "index":
        # size=(None,None,None) is the full-domain default; keep it absent
        _set(m, "field", "both")


def _fdtd(conf: dict) -> None:
    conf["domain"] = conf.get("domain") or {}
    _domain(conf["domain"])
    domain = conf["domain"]
    conf["mesh"] = [dict(m) for m in (conf.get("mesh") or [])]
    for m in conf["mesh"]:
        _mesh(m)
    conf["source"] = [dict(s) for s in (conf.get("source") or [])]
    for s in conf["source"]:
        _source(s)
    conf["monitor"] = [dict(m) for m in (conf.get("monitor") or [])]
    for m in conf["monitor"]:
        _monitor(m)


def _mode(conf: dict) -> None:
    d = conf.get("domain") or {}
    conf["domain"] = d
    axis = d.get("axis") or "z"
    d["axis"] = axis
    _set(d, "position", 0.0)
    t1, t2 = MODE_TRANSVERSE[axis]
    for a in (t1, t2):
        # coords / a spacing table define the window themselves; only fill
        # the uniform default when neither is present
        if not d.get(f"{a}_coords") and not d.get(f"{a}_spacing"):
            _set_slot(d, "center", a, 0.0)
            _set_slot(d, "size", a, DEFAULT_SIZE)
            _set(d, f"d{a}", DEFAULT_SPACING)
    raw = conf.get("boundary") or {}
    edges = [f"{a}_{side}" for a in (t1, t2) for side in ("min", "max")]
    conf["boundary"] = {e: _boundary_face(raw.get(e)) for e in edges}
    _set(conf, "wavelength", DEFAULT_WAVELENGTH)
    _set(conf, "n_modes", DEFAULT_NMODES)
    # Switching the propagation axis can strand a rotation about the new
    # normal (invalid: an in-plane spin). The resolver drops it; the
    # document keeps the explicit choice untouched.
    if conf.get("rotate_axis") == axis:
        conf["rotate_axis"] = None
        conf["rotate_angle"] = 0.0
        conf["rotate_radius"] = 0.0
    _set(conf, "rotate_angle", 0.0)
    _set(conf, "rotate_radius", 0.0)
    conf["mesh"] = [dict(m) for m in (conf.get("mesh") or [])]
    for m in conf["mesh"]:
        for a in (t1, t2):
            # 窗口默认跟 domain 横轴窗口走（旧语义：mesh range 缺 →
            # domain range）；domain 槽也缺时用默认中心 0 / DEFAULT_SIZE
            dc = (d.get("center") or [None, None, None])["xyz".index(a)]
            dsz = (d.get("size") or [None, None, None])["xyz".index(a)]
            _set_slot(m, "center", a, 0.0 if dc is None else dc)
            _set_slot(m, "size", a, DEFAULT_SIZE if dsz is None else dsz)
            _set(m, f"factor_{a}", 1)
        _set(m, "growth_rate", 1.2)


def _apply_global(conf: dict, global_source: dict | None,
                  *, strip: bool) -> None:
    """Expand the document-level global source into the sources that follow it.

    Ownership is the source's own authoring slot (2026-11-30 站长拍：跟随
    归子对象，不是文档级名单): ``use_global`` None = auto — a source that
    authored none of its own temporal fields follows, authoring any of them
    opts out; explicit True/False overrides. The payload strips the flag;
    the view keeps the effective boolean (GUI switch)."""
    if not isinstance(global_source, dict):
        global_source = {}
    own = ("freq", "bandwidth", "delay")   # phase/amplitude 归源自己
    for s in conf.get("source") or []:
        use = bool(s.get("use_global"))   # _source() 已定（自动或显式）
        if use:
            for k in own:
                s[k] = global_source.get(k, GLOBAL_SOURCE_DEFAULTS[k])
        if strip:
            s.pop("use_global", None)
        else:
            s["use_global"] = use


def _apply_global_monitor(conf: dict, global_monitor: dict | None,
                          global_source: dict | None, strip: bool) -> None:
    """Expand the global-monitor setting into the freq monitors that follow it
    (B 案): freq dict (center/bw/n) + apodize follow ``global_monitor`` — the
    measurement spectrum is independent of the excitation (global_source).

    Ownership is the monitor's own ``use_global`` slot (2026-11-30 站长拍):
    None = auto (authored its own freq/apodize → independent)；
    ``spectrum_from_source``（2026-11-28 站长拍 A，同日终拍：**默认 on**）：
    显式联动——成员的频段 center/bw 借 ``global_source``（真相仍只有
    一份，住源侧；缺值落 GLOBAL_SOURCE_DEFAULTS）；n/apodize 仍是测量
    自己的事。显式 ``False`` = 独立（频段住 global_monitor 自己）。"""
    if not isinstance(global_monitor, dict):
        global_monitor = {}
    if not isinstance(global_source, dict):
        global_source = {}
    v = global_monitor.get("spectrum_from_source")
    follow = True if v is None else bool(v)
    for m in conf.get("monitor") or []:
        if m.get("type") != "freq":
            continue
        use = bool(m.get("use_global"))   # _monitor() 已定（自动或显式）
        if use:
            freq = m.get("freq")
            freq = dict(freq) if isinstance(freq, dict) else {}
            if follow:
                freq["center"] = global_source.get(
                    "freq", GLOBAL_SOURCE_DEFAULTS["freq"])
                freq["bw"] = global_source.get(
                    "bandwidth", GLOBAL_SOURCE_DEFAULTS["bandwidth"])
            else:
                freq["center"] = global_monitor.get(
                    "freq", GLOBAL_MONITOR_DEFAULTS["freq"])
                freq["bw"] = global_monitor.get(
                    "bandwidth", GLOBAL_MONITOR_DEFAULTS["bandwidth"])
            freq["n"] = global_monitor.get(
                "n", GLOBAL_MONITOR_DEFAULTS["n"])
            m["freq"] = freq
            if "apodize" in global_monitor:
                m["apodize"] = copy.deepcopy(global_monitor["apodize"])
        if strip:
            m.pop("use_global", None)
        else:
            m["use_global"] = use


def effective_config(conf: dict, kind: str,
                     *, global_source: dict | None = None,
                     global_monitor: dict | None = None,
                     strip_authoring: bool = False) -> dict:
    """Return a new config with the authoring defaults filled in."""
    out = copy.deepcopy(conf or {})
    if kind == "mode":
        _mode(out)
    else:
        _fdtd(out)
        _apply_global(out, global_source, strip=strip_authoring)
        _apply_global_monitor(out, global_monitor, global_source,
                              strip=strip_authoring)
    return out


#: The item lists that carry ``enabled`` (solver excluded: disabling the
#: solver would leave nothing to run).
_ITEM_LISTS = ("materials", "geometry", "source", "monitor", "mesh")


def drop_disabled(payload: dict) -> dict:
    """The **payload boundary** for authoring slots (2026-11-30 站长拍;
    Q12 adds ``owner``).

    A disabled object is left out of the submitted payload and out of the
    3D view; it stays in the document, so the switch is reversible. One
    rule, two consequences:

    - drop ``enabled is False`` entries from every item list (model and
      config sides alike) and strip the authoring flags from the survivors
      (``enabled`` **and** ``owner`` — Q12 structure ownership; the
      kernel never sees either concept);
    - everything downstream (validation, resource estimate) sees the pruned
      payload, so a disabled object cannot fail or cost anything.

    A material disabled while an enabled geometry still uses it surfaces as
    the **existing** dangling-reference error at the single validation
    surface (``validate_for_ui``) — no second check here (校验只留一份).
    """
    out = copy.deepcopy(payload or {})
    for section in ("model", "config"):
        conf = out.get(section)
        if not isinstance(conf, dict):
            continue
        for key in _ITEM_LISTS:
            items = conf.get(key)
            if not isinstance(items, list):
                continue
            kept = []
            for it in items:
                if not isinstance(it, dict):
                    kept.append(it)
                    continue
                if it.get("enabled") is False:
                    continue
                it.pop("enabled", None)
                it.pop("owner", None)      # Q12: authoring ownership never rides
                kept.append(it)            # the payload (view/document keep it)
            conf[key] = kept
    return out


def effective_model(model: dict, *, with_global_source: bool = False,
                    with_global_monitor: bool = False) -> dict:
    """Return a new model section with the effective global-source /
    global-monitor blocks."""
    out = copy.deepcopy(model or {})
    # 几何对象的 authoring 默认（2026-11-28）：rotation / priority / center
    # 是 wire 声明默认（恒 0）——补 effective 让卡片有值可显示。尺寸（size/
    # radius/vertices…）是用户的决定，不补。polygon_z 无 center 字段。
    for g in out.get("geometry") or []:
        if isinstance(g, dict):
            _set(g, "rotation", [0.0, 0.0, 0.0])
            _set(g, "priority", 0)
            if g.get("type") != "polygon_z":
                _set(g, "center", [0.0, 0.0, 0.0])
    # 材料默认（2026-11-29 站长拍）：const 的 eps/mu、lorentz 的 eps_inf/
    # mu_inf 都是 wire 声明默认 1——补 effective，卡片显示 1 / isotropic。
    # 轴向命名键（eps_xx…）不补：None = 回落基值。
    for m in out.get("materials") or []:
        if isinstance(m, dict):
            if m.get("type") == "const":
                _set(m, "eps", 1.0)
                _set(m, "mu", 1.0)
            elif m.get("type") == "lorentz":
                _set(m, "eps_inf", 1.0)
                _set(m, "mu_inf", 1.0)
    if with_global_source:
        gs = out.get("global_source")
        if not isinstance(gs, dict):
            gs = {}
            out["global_source"] = gs
        for k, v in GLOBAL_SOURCE_DEFAULTS.items():
            _set(gs, k, v)
    if with_global_monitor:
        gm = out.get("global_monitor")
        if not isinstance(gm, dict):
            gm = {}
            out["global_monitor"] = gm
        for k, v in GLOBAL_MONITOR_DEFAULTS.items():
            _set(gm, k, v)
    return out
