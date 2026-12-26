'Authoring defaults as a pure function (L-62, 2026-11-28).'
from __future__ import annotations

import copy
from typing import Any

from genie_protocol import spacing_equal

from .draft import PERIODIC_DRAFTS

#: speed of light (m/s) — the default band is anchored at 1.55 µm
C0 = 299792458.0

#: 放置词汇 v2（2.0.6a1）的默认域：center 原点、三轴 2 µm（等价旧
#: DEFAULT_RANGE (-1 µm, 1 µm)）
DEFAULT_CENTER = (0.0, 0.0, 0.0)
DEFAULT_SIZE = 2.0e-6
DEFAULT_SPACING = 5.0e-8
DEFAULT_DG_SPACING = 2.0e-7
DEFAULT_PPW = 14
DEFAULT_TOTAL_TIME = 1.0e-12
DEFAULT_CFL = 0.99
DEFAULT_AUTO_SHUTOFF = 1.0e-6
DEFAULT_WAVELENGTH = 1.55e-6
DEFAULT_NMODES = 1

DEFAULT_SOURCE_FREQ = C0 / DEFAULT_WAVELENGTH          # 1.55 µm
DEFAULT_SOURCE_BW = 20.0e12
DEFAULT_MON_CENTER = 300.0e12
DEFAULT_MON_BW = 120.0e12
DEFAULT_MON_N = 201
DEFAULT_GROWTH_RATE = 1.2

FACES = ("x_min", "x_max", "y_min", "y_max", "z_min", "z_max")

BOUNDARY_PML = {"layers": 12, "kappa_max": 1.0, "order": 3}
BOUNDARY_BLOCH = {"k": [0.0, 0.0, 0.0], "from_source": False}

SOFT_POLARIZATION = [[1.0, 0.0], [0.0, 0.0], [0.0, 0.0]]

LOCAL_MONITOR_DEFAULTS = {"freq_center": DEFAULT_MON_CENTER, "freq_bw": DEFAULT_MON_BW}

GLOBAL_MONITOR_DEFAULTS = {
    "freq_center": DEFAULT_SOURCE_FREQ,
    "freq_bw": DEFAULT_SOURCE_BW,
    "freq_n": DEFAULT_MON_N,
    "spectrum_from_source": True,
}

GLOBAL_SOURCE_DEFAULTS = {
    "freq_center": DEFAULT_SOURCE_FREQ,
    "freq_bw": DEFAULT_SOURCE_BW,
    "delay": 0.0,
}

def _set(d: dict, key: str, value: Any) -> None:
    if d.get(key) is None:
        d[key] = copy.deepcopy(value)

def _set_slot(d: dict, key: str, axis: str, value: Any) -> None:
    i = "xyz".index(axis)
    arr = d.get(key)
    if arr is None:
        arr = [None, None, None]
        d[key] = arr
    if arr[i] is None:
        # A different propagation axis can expose an unset tuple slot.
        if isinstance(arr, tuple):
            arr = list(arr)
            d[key] = arr
        arr[i] = value

def _boundary_face(raw: Any, *, section=False, dg=False) -> dict:
    raw = dict(raw or {})
    kind = raw.get("kind") or "pec"
    out: dict[str, Any] = {"kind": kind}
    if kind == "pml":
        for k, v in BOUNDARY_PML.items():
            if dg and k == "layers":
                v = 6
            out[k] = raw[k] if raw.get(k) is not None else v
        out["reflection"] = raw.get("reflection")
        _set(out, "reflection", 1.e-6 if section or dg else 1.e-3)
    elif kind == "bloch":
        out["k"] = copy.deepcopy(
            raw["k"] if raw.get("k") is not None else BOUNDARY_BLOCH["k"])
        out["from_source"] = bool(raw.get("from_source", False))
    return out

def _uniform_spacing(d: dict, axes, default=DEFAULT_SPACING) -> None:
    for a in axes:
        for segment in d.get(f"{a}_spacing") or []:
            _set(segment, "growth_rate", DEFAULT_GROWTH_RATE)
    keys = [f"d{a}" for a in axes if d.get(f"{a}_spacing") is None
            and d.get(f"{a}_coords") is None]
    explicit = [d[k] for k in keys if d.get(k) is not None]
    # Ambiguous choices remain absent in the view. Wire validation names
    # the missing axis on submission, so a draft can still be edited.
    for v in explicit[1:]:
        base = explicit[0]
        if v != base and (isinstance(v, str) or isinstance(base, str)
                          or not spacing_equal(v, base)):
            return
    for key in keys:
        _set(d, key, explicit[0] if explicit else default)


def _window(d: dict) -> None:
    _set(d, "center", list(DEFAULT_CENTER))
    _set(d, "size", [DEFAULT_SIZE] * 3)


def prepare_auto_grid(d: dict) -> None:
    """Discard the old grid on the submission copy, before expression resolution."""
    for a in "xyz":
        d.pop(f"d{a}", None)
        d.pop(f"{a}_spacing", None)
    _window(d)


def _domain(d: dict, *, dg: bool) -> None:
    # placement vocabulary v2 (2.0.6a1): center + size; a spacing table
    # defines the base grid itself and its window must be explicit (the
    # default window could not cover the table)
    if not any(d.get(f"{a}_spacing") for a in "xyz"):
        _window(d)
    _set(d, "total_time", DEFAULT_TOTAL_TIME)
    _set(d, "cfl", DEFAULT_CFL)
    _set(d, "auto_shutoff", DEFAULT_AUTO_SHUTOFF)
    _uniform_spacing(d, "xyz", DEFAULT_DG_SPACING if dg else DEFAULT_SPACING)
    raw = d.get("boundary") or {}
    d["boundary"] = {f: _boundary_face(raw.get(f), dg=dg) for f in FACES}

def _source(s: dict) -> None:
    if s.get("use_global") is None:
        s["use_global"] = not any(
            k in s for k in ("freq_center", "freq_bw", "delay"))
    _set(s, "freq_center", DEFAULT_SOURCE_FREQ)
    _set(s, "freq_bw", DEFAULT_SOURCE_BW)
    _set(s, "delay", 0.0)
    _set(s, "phase", 0.0)
    t = s.get("type")
    _set(s, "center", list(DEFAULT_CENTER))
    if t == "soft_source":
        _set(s, "amplitude", 1.0)
        _set(s, "polarization", SOFT_POLARIZATION)
        pol = s["polarization"]
        if isinstance(pol, (list, tuple)) and all(isinstance(x, (int, float, str)) for x in pol):
            s["polarization"] = [[x, 0.0] for x in pol]
        _set(s, "kind", "electric")
        return
    _set(s, "power", 1.0)
    size = s.get("size") or ()
    normal = [a for a, v in zip("xyz", size) if v is None or (
        t == "mode" and isinstance(v, (int, float)) and v <= 0)]
    _set(s, "propagation_axis", normal[0] if len(normal) == 1 else "z")
    if t in ("plane_wave", "gaussian_beam"):
        _set(s, "direction", "+")
        _set(s, "theta", 0.0)
        _set(s, "phi", 0.0)
        _set(s, "psi", 0.0)
        if t == "gaussian_beam":
            _set(s, "radius", 2.0e-6)
    elif t == "mode":
        _mode_section(s, s["propagation_axis"])
        _set(s, "mode_selection", {})
        sel = s["mode_selection"]
        if isinstance(sel, dict):
            _set(sel, "index", 0)
            index = sel["index"]
            _set(sel, "n_modes", f"({index}) + 1" if isinstance(index, str) else index + 1)

def _section_boundary(profile: dict, axis: str) -> None:
    raw = profile.get("boundary") or {}
    profile["boundary"] = {
        f: _boundary_face(raw.get(f), section=True) for f in FACES if f[0] != axis}

def _mode_section(profile: dict, axis: str) -> None:
    _section_boundary(profile, axis)
    _set(profile, "rotate_angle", 0.0)
    _set(profile, "rotate_radius", 0.0)

def _port(port: dict, source: dict, monitor: dict) -> None:
    _set(port, "center", list(DEFAULT_CENTER))
    _set(port, "n_modes", DEFAULT_NMODES)
    size = port.get("size") or ()
    if 0 in size:
        _section_boundary(port, "xyz"[size.index(0)])
    drive = port.get("excitation")
    if drive is not None:
        _set(drive, "index", 0)
        _set(drive, "power", 1.0)
        _set(drive, "phase", 0.0)
        for key, default in GLOBAL_SOURCE_DEFAULTS.items():
            _set(drive, key, source.get(key, default))
        # One measured frequency still needs a nonzero pulse bandwidth.
        _set(drive, "freq_n", monitor.get("freq_n", DEFAULT_MON_N))

def _band(m: dict, defaults: dict) -> None:
    _set(m, "freq_center", defaults["freq_center"])
    # A sweep can cross the single-frequency boundary. Leave the dependent
    # choice open until the point's controlling expression is numeric.
    if not isinstance(m.get("freq_n"), str):
        _set(m, "freq_bw", 0.0 if m.get("freq_n") == 1 else defaults["freq_bw"])
    if not isinstance(m.get("freq_bw"), str):
        _set(m, "freq_n", 1 if m.get("freq_bw") == 0 else DEFAULT_MON_N)

def resolve_bands(conf: dict, expr_at: dict) -> None:
    """Evaluate the same band rule per sweep point, after substituting parameters."""
    for i, m in enumerate(conf.get("monitor") or []):
        if not isinstance(m, dict) or m.get("type") != "freq":
            continue
        prefix = ("config", "monitor", i)
        if not any(prefix + (k,) in expr_at for k in ("freq_n", "freq_bw")):
            continue
        if "freq_center" not in m:
            continue
        if m.get("use_global"):
            if m.get("freq_bw") is None:
                continue
            m.pop("use_global")
            # An inherited bandwidth is a fallback, never an explicit local choice.
            _band(m, {"freq_center": m["freq_center"], "freq_bw": m.pop("freq_bw")})
        else:
            _band(m, LOCAL_MONITOR_DEFAULTS)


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
        expansion = m.get("mode_expansion")
        if isinstance(expansion, dict) and not (
                "mode_solver" in expansion or "mode_solver_id" in expansion):
            # A script may reuse its FDTD domain dict for this profile.
            m["mode_expansion"] = copy.deepcopy(expansion)
            profile = m["mode_expansion"]
            size = m.get("size") or ()
            if 0 in size:
                _mode_section(profile, "xyz"[size.index(0)])
            _set(profile, "n_modes", DEFAULT_NMODES)
            _set(profile, "freq", "center")
        # 跟随全局 = monitor 自己的 use_global 槽：None = 自动——作者没写
        # 频段三键/apodize 就跟随（判定在补默认之前）
        if m.get("use_global") is None:
            m["use_global"] = not any(
                k in m for k in ("freq_center", "freq_bw", "freq_n",
                                 "apodize"))
        _set(m, "size", [0.0, 0.0, 0.0])
        _set(m, "field", "all")
        _band(m, LOCAL_MONITOR_DEFAULTS)
    elif t == "index":
        _set(m, "size", [None, None, None])
        _set(m, "field", "both")

def _refinement(m: dict, axes) -> None:
    for a in axes:
        if m.get(f"d{a}") is None:
            _set(m, f"factor_{a}", 1)
    _set(m, "growth_rate", DEFAULT_GROWTH_RATE)

def _time_domain(conf: dict, kind: str) -> None:
    conf["domain"] = dict(conf.get("domain") or {})
    _domain(conf["domain"], dg=kind == "dgtd")
    conf["mesh"] = [dict(m) for m in (conf.get("mesh") or [])]
    for m in conf["mesh"]:
        _refinement(m, "xyz")
    conf["source"] = [dict(s) for s in (conf.get("source") or [])]
    for s in conf["source"]:
        _source(s)
    conf["monitor"] = [dict(m) for m in (conf.get("monitor") or [])]
    for m in conf["monitor"]:
        _monitor(m)

def _periodic(conf: dict, kind: str) -> None:
    d = conf.setdefault("domain", {})
    _set(d, "center", list(DEFAULT_CENTER))
    _set(d, "l1", [1e-6, 0.])
    _set(d, "l2", [0., 1e-6])
    _set(conf, "truncation", {"n": 8 if kind == "eigen" else 10})
    _set(conf, "z_slice_tolerance", 5e-9)
    if kind == "eigen":
        _set(conf, "kx", 0.)
        _set(conf, "ky", 0.)
        _set(conf, "frequency_range", [1.8e14, 2.2e14])
        _set(conf, "decay_range", [0., 1e13])
        _set(conf, "integration_points", 256)
    else:
        _set(conf, "wavelength", DEFAULT_WAVELENGTH)
        _set(conf, "incidence_theta", 0.)
        _set(conf, "incidence_phi", 0.)


def _mode(conf: dict, *, strip: bool) -> None:
    d = conf.get("domain") or {}
    conf["domain"] = d
    axis = d.get("axis") or "z"
    d["axis"] = axis
    _set(d, "position", 0.0)
    t1, t2 = "xyz".replace(axis, "")
    _uniform_spacing(d, (t1, t2))
    for a in (t1, t2):
        if d.get(f"{a}_coords") is None and d.get(f"{a}_spacing") is None:
            _set_slot(d, "center", a, 0.0)
            _set_slot(d, "size", a, DEFAULT_SIZE)
    _mode_section(conf, axis)
    _set(conf, "wavelength", DEFAULT_WAVELENGTH)
    _set(conf, "n_modes", DEFAULT_NMODES)
    # Switching the propagation axis can strand a rotation about the new
    # normal (invalid: an in-plane spin). The resolver drops it; the
    # document keeps the explicit choice untouched.
    if conf.get("rotate_axis") == axis:
        conf["rotate_axis"] = None
        conf["rotate_angle"] = 0.0
        conf["rotate_radius"] = 0.0
    conf["mesh"] = [dict(m) for m in (conf.get("mesh") or [])]
    for m in conf["mesh"]:
        for a in (t1, t2):
            # 窗口默认跟 domain 横轴窗口走（旧语义：mesh range 缺 →
            # domain range）；domain 槽也缺时用默认中心 0 / DEFAULT_SIZE
            dc = (d.get("center") or [None, None, None])["xyz".index(a)]
            dsz = (d.get("size") or [None, None, None])["xyz".index(a)]
            _set_slot(m, "center", a, 0.0 if dc is None else dc)
            _set_slot(m, "size", a, DEFAULT_SIZE if dsz is None else dsz)
        _refinement(m, (t1, t2))

    if strip:
        # Normal-axis edits are dormant when the section turns. Keep them
        # in the draft and the editor, but never submit a 3D window to MODE.
        i = "xyz".index(axis)
        for obj in (d, *conf["mesh"]):
            for key in ("center", "size"):
                if obj.get(key) is not None and obj[key][i] is not None:
                    obj[key] = list(obj[key])
                    obj[key][i] = None
            obj.pop(f"d{axis}", None)
            obj.pop(f"factor_{axis}", None)
        d.pop(f"{axis}_spacing", None)
        d.pop(f"{axis}_coords", None)

def _apply_global(conf: dict, global_source: dict | None,
                  *, strip: bool) -> None:
    if not isinstance(global_source, dict):
        global_source = {}
    own = ("freq_center", "freq_bw", "delay")   # phase 和激励强度归源自己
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
    if not isinstance(global_monitor, dict):
        global_monitor = {}
    if not isinstance(global_source, dict):
        global_source = {}
    gm = dict(global_monitor)
    follow = gm.get("spectrum_from_source") is not False
    if follow:
        gm["freq_center"] = global_source.get("freq_center", DEFAULT_SOURCE_FREQ)
        gm.pop("freq_bw", None)
    fallback = global_source.get("freq_bw", DEFAULT_SOURCE_BW) if follow else GLOBAL_MONITOR_DEFAULTS["freq_bw"]
    _band(gm, {"freq_center": GLOBAL_MONITOR_DEFAULTS["freq_center"], "freq_bw": fallback})
    for m in conf.get("monitor") or []:
        if m.get("type") != "freq":
            continue
        use = bool(m.get("use_global"))
        if use:
            for key in ("freq_center", "freq_bw", "freq_n", "apodize"):
                if gm.get(key) is None:
                    m.pop(key, None)
                else:
                    m[key] = copy.deepcopy(gm[key])
            if "freq_bw" not in m:
                # Keep the source bandwidth until an expression supplies the count.
                m["freq_bw"] = fallback
                continue
        if strip:
            m.pop("use_global", None)


def effective_config(conf: dict, kind: str,
                     *, global_source: dict | None = None,
                     global_monitor: dict | None = None,
                     strip_authoring: bool = False) -> dict:
    'Return a new config with the authoring defaults filled in.'
    out = copy.deepcopy(conf or {})
    if kind == "mode":
        _mode(out, strip=strip_authoring)
    elif kind in PERIODIC_DRAFTS:
        _periodic(out, kind)
    else:
        _time_domain(out, kind)
        if kind == "fdtd":
            _set(out, "ppw", DEFAULT_PPW)
        if kind == "dgtd":
            _set(out, "element", "hex")
            _set(out, "degree", 3)
            _set(out, "flux", "upwind")
            _set(out, "precision", "single")
        for p in out.get("port") or []:
            _port(p, global_source or {}, global_monitor or {})
        _apply_global(out, global_source, strip=strip_authoring)
        _apply_global_monitor(out, global_monitor, global_source,
                              strip=strip_authoring)
    return out

#: The item lists that carry ``enabled`` (solver excluded: disabling the
#: solver would leave nothing to run).
_ITEM_LISTS = ("materials", "geometry", "source", "monitor", "mesh", "port")

def drop_disabled(payload: dict) -> dict:
    'The **payload boundary** for authoring slots (2026-11-30 站长拍;'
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
                it.pop("owner", None)
                kept.append(it)            # the payload (view/document keep it)
            conf[key] = kept
    return out

def effective_model(model: dict, *, with_global_source: bool = False,
                    with_global_monitor: bool = False) -> dict:
    'Return a new model section with the effective global-source / global-monitor blocks.'
    out = copy.deepcopy(model or {})
    for g in out.get("geometry") or []:
        if isinstance(g, dict):
            _set(g, "rotation", [0.0, 0.0, 0.0])
            _set(g, "priority", 0)
            if g.get("type") != "polygon_z":
                _set(g, "center", [0.0, 0.0, 0.0])
    for m in out.get("materials") or []:
        if isinstance(m, dict):
            if m.get("type") == "const":
                _set(m, "eps", 1.0)
                _set(m, "mu", 1.0)
            elif m.get("type") == "lorentz":
                _set(m, "eps_inf", 1.0)
                _set(m, "mu_inf", 1.0)
                for key in ("poles", "mu_poles"):
                    for pole in m.get(key) or []:
                        if pole.get("kind") == "lorentz":
                            _set(pole, "delta_eps", 1.0)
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
        _set(gm, "spectrum_from_source", GLOBAL_MONITOR_DEFAULTS["spectrum_from_source"])
        if gm["spectrum_from_source"]:
            _set(gm, "freq_n", DEFAULT_MON_N)
        _band(gm, GLOBAL_MONITOR_DEFAULTS)
    return out
