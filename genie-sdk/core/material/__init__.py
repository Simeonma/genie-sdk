'genie.core.material — material fitting (fit_nk) + general assembly (assemble_nk) + local n-k library loading.'
from __future__ import annotations

import math
import re
import warnings
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from genie_protocol import _wire
from ..model.defaults import effective_model
from ..structurelib import _check_bare_name
from .fit import (C0_SI,
                  coverage_fraction, evaluate_dispersion, fit_adaptive,
                  fit_range_bounds,
                  pole_from_node, scalar_result)

__all__ = ["fit_nk", "assemble_nk", "load_nk",
           "list_library_materials"]

#: Speed of light [m/s] (same value as the kernel's C0_PHYS).

#: Library data directory: ships inside the package, resolved
#: relative to ``__file__`` (core/material/ up three levels = the
#: package root genie-sdk/).
_DATA_DIR = Path(__file__).resolve().parents[2] / "resources" / "materials"

def _library_dirs(user_dir=None) -> list[Path]:
    out: list[Path] = []
    if user_dir is not None:
        out.append(Path(user_dir))
    out.append(_DATA_DIR)
    return out

# ═══════════════════════════════════════════════════════════════════════════
# Library loading (load_nk / list_library_materials)
# ═══════════════════════════════════════════════════════════════════════════

def _check_material_name(name) -> None:
    _check_bare_name(name, "load_nk(name) requires a bare material name")

def list_library_materials(user_dir=None) -> list[str]:
    "All library names: the bundled n-k library **plus the caller's user library** (merged, sorted, deduplicated; works offline)."
    names: set[str] = set()
    for d in _library_dirs(user_dir):
        try:
            names.update(f.stem for f in d.glob("*.yml"))
        except OSError:
            continue
    return sorted(names)

def _scan_entries(raw_text: str, src: str = "") -> list[dict]:
    entries: list[dict] = []
    cur: dict | None = None
    in_data = False
    bad_rows: list[tuple[int, str]] = []
    for lineno, line in enumerate(raw_text.split("\n"), start=1):
        s = line.strip()
        m = re.match(r"^-\s*type:\s*(.+)$", s)
        if m:
            cur = {"type": m.group(1).strip(), "direction": None,
                   "wavelength_range": None, "coefficients": None,
                   "data_lines": [], "saw_data": False}
            entries.append(cur)
            in_data = False
            continue
        if s.lower().startswith("data: |"):
            in_data = True
            if cur is None:
                # Bare-block form (a top-level ``DATA: |`` with no
                # ``- type:`` entry structure) → an implicit iso
                # tabulated-data entry.
                cur = {"type": "tabulated nk", "direction": None,
                       "wavelength_range": None, "coefficients": None,
                       "data_lines": [], "saw_data": True}
                entries.append(cur)
            else:
                cur["saw_data"] = True
            continue
        if in_data:
            if not s or s.startswith("#"):
                continue
            # 1) Numeric row: the character class contains '-', so "-0.5 2 0" (negative first column, no space) is data
            if re.match(r"^[\d.eE+\-]+\s+[\d.eE+\-]+\s+[\d.eE+\-]+", s):
                cur["data_lines"].append(s)
                continue
            # 2) The next entry (starts with a dash) ends this block — checked before the bad-row branch
            if re.match(r"^-\s|^-$", s):
                in_data = False
                continue
            # 3) Numeric-shaped but malformed (missing columns / stray tokens): skip + warning, without truncating
            if re.match(r"^[\d.eE+\-]", s):
                bad_rows.append((lineno, s))
                continue
            # 4) The next YAML key = end of the DATA block
            if re.match(r"^[A-Za-z_][\w\-]*\s*:", s):
                in_data = False
            continue
        if cur is None:
            continue
        m = re.match(r"^direction:\s*(\S+)$", s)
        if m:
            cur["direction"] = m.group(1)
            continue
        m = re.match(r"^wavelength_range:\s*(.+)$", s)
        if m:
            parts = m.group(1).split()
            if len(parts) >= 2:
                try:
                    cur["wavelength_range"] = (float(parts[0]),
                                               float(parts[1]))
                except ValueError:
                    pass            # a bad range stays None → formula uses the default window
            continue
        m = re.match(r"^coefficients:\s*(.+)$", s)
        if m:
            cur["coefficients"] = m.group(1).strip()
            continue
    if bad_rows:
        of = f" of {src}" if src else ""
        warnings.warn(
            f"materials: skipped {len(bad_rows)} malformed data line(s) in "
            f"a DATA block{of} (first: line {bad_rows[0][0]}: "
            f"{bad_rows[0][1]!r}) — check the .yml for missing columns or "
            f"stray characters")
    return entries

def _parse_entry(entry: dict, src: str):
    if entry["saw_data"]:
        return _tabulated(entry, src)

    coeffs_str = entry["coefficients"]
    if not coeffs_str:
        raise ValueError(
            f"materials file {src}: entry (direction "
            f"{entry['direction']!r}) has neither tabulated data nor "
            f"coefficients")
    try:
        coeffs = [float(v) for v in coeffs_str.split()]
    except ValueError as exc:
        raise ValueError(
            f"materials file {src}: bad coefficients string "
            f"{coeffs_str!r} ({exc})") from exc
    wl_range = entry["wavelength_range"] or (0.2, 2.0)
    wl_um = np.linspace(wl_range[0], wl_range[1], 500)
    ftype = entry["type"] or ""
    if ftype.startswith("formula 1") and len(coeffs) >= 3:
        # Sellmeier: n² = A + Σ Bᵢ·λ²/(λ² − Cᵢ²); with coefficients "0 B₁ C₁ …", A=1.
        a = 1.0 if coeffs[0] == 0 else coeffs[0]
        pairs = coeffs[1:]
        n2 = np.full_like(wl_um, a, dtype=float)
        for i in range(0, len(pairs) - 1, 2):
            b, c = pairs[i], pairs[i + 1]
            n2 += b * wl_um**2 / (wl_um**2 - c**2)
        n = np.sqrt(np.maximum(n2, 1.0))
        return (wl_um, n, np.zeros_like(n))
    if ftype.startswith("formula 4") and len(coeffs) >= 5:
        # Extended Sellmeier (ZnO type): n² = A + B₁·λ^p₁/(λ² − C₁^p₂)
        # + Σ P·λ^p (coeffs[8]==1 marks the polynomial correction pairs).
        a, b1, p1, c1, p2 = coeffs[:5]
        n2 = np.full_like(wl_um, a, dtype=float)
        n2 += b1 * wl_um**p1 / (wl_um**2 - c1**p2)
        if len(coeffs) >= 11 and int(coeffs[8]) == 1:
            for j in range(9, len(coeffs) - 1, 2):
                n2 += coeffs[j] * wl_um**coeffs[j + 1]
        n = np.sqrt(np.maximum(n2, 1.0))
        return (wl_um, n, np.zeros_like(n))
    raise ValueError(
        f"materials file {src}: entry (direction {entry['direction']!r}) "
        f"has unknown or inapplicable type {ftype!r}")

def _tabulated(entry: dict, src: str):
    if len(entry["data_lines"]) < 1:
        raise ValueError(
            f"materials file exists but could not be parsed: {src} "
            f"(tabulated block, direction {entry['direction']!r}, "
            f"has no valid data rows)")
    wl, nv, kv, overflow = [], [], [], []
    for dl in entry["data_lines"]:
        parts = dl.split()               # the line regex guarantees ≥3 tokens
        try:
            vals = (float(parts[0]), float(parts[1]), float(parts[2]))
        except ValueError:
            continue
        if not all(math.isfinite(v) for v in vals):
            overflow.append(dl)
            continue
        wl.append(vals[0])
        nv.append(vals[1])
        kv.append(vals[2])
    if overflow:
        of = f" of {src}" if src else ""
        warnings.warn(
            f"materials: dropped {len(overflow)} non-finite data "
            f"row(s){of} (first: {overflow[0]!r}) — values like 1e999 "
            f"overflow to inf")
    if len(wl) < 1:
        raise ValueError(
            f"materials file {src}: tabulated block (direction "
            f"{entry['direction']!r}) has no valid data rows")
    return (np.array(wl), np.array(nv), np.array(kv))

_AXIS_KEYS = ("x", "y", "z")

def _load_raw(name: str, user_dir=None):
    _check_material_name(name)
    path = None
    for d in _library_dirs(user_dir):
        cand = d / (name + ".yml")
        if cand.exists():
            path = cand
            break
    if path is None:
        return None
    raw_text = path.read_text(encoding="utf-8")
    entries = _scan_entries(raw_text, src=str(path))
    comps: dict = {}
    for e in entries:
        arr = _parse_entry(e, str(path))
        key = e["direction"] or ""
        if key not in ("",) + _AXIS_KEYS:
            raise ValueError(
                f"materials file {path}: block direction {key!r} is not "
                f"an axis label (expected one of x/y/z, or no label = "
                f"iso) — regenerate the file with tools/import_rii.py")
        if key in comps:
            raise ValueError(
                f"materials file {path}: duplicate component "
                f"{key or '(iso)'}")
        comps[key] = arr
    if not comps:
        raise ValueError(
            f"materials file exists but could not be parsed: {path} "
            f"(no data entries with a known formula or tabulated block)")
    return comps

def _load_axes(name: str, user_dir=None):
    comps = _load_raw(name, user_dir=user_dir)
    if comps is None:
        raise ValueError(
            f"library {name!r} not found in the local n-k library — "
            f"f.list_library_materials() lists all local library names")
    if set(comps) == {""}:
        t = _to_m(comps[""])
        return {"x": t, "y": t, "z": t}
    by = {ax: _to_m(comps[ax]) for ax in comps}
    missing = [ax for ax in _AXIS_KEYS if ax not in by]
    if missing:
        raise ValueError(
            f"library {name!r}: blocks {sorted(comps)} do not cover "
            f"axes {missing} — the library entry is incomplete")
    return by

def _to_m(arr):
    wl_um, n, k = arr
    return (np.asarray(wl_um, dtype=float) * 1e-6,
            np.asarray(n, dtype=float), np.asarray(k, dtype=float))

def load_nk(name, axis=None, user_dir=None):
    'Library name → raw n-k data ``(wl_m, n, k)`` (**direct pick when unambiguous, otherwise error listing options**).'
    comps = _load_raw(name, user_dir=user_dir)
    if comps is None:
        raise ValueError(
            f"library {name!r} not found in the local n-k library — "
            f"f.list_library_materials() lists all local library names")
    if set(comps) == {""}:
        if axis is not None:
            raise ValueError(
                f"library {name!r} is isotropic (single data set) — no "
                f"axis to select")
        return _to_m(comps[""])
    if axis is None:
        raise ValueError(
            f"library {name!r} has multiple axis blocks — pass one of: "
            + ", ".join(repr(c) for c in sorted(comps)))
    if axis not in comps:
        raise ValueError(
            f"library {name!r} has no axis block {axis!r} — "
            f"available: " + ", ".join(repr(c) for c in sorted(comps)))
    return _to_m(comps[axis])

# Tensor assembly (general assembly). Pole coupling = **axis mount**
# (``axis='x'|'y'|'z'``, the only form the wire format still carries):
# a diagonal element mounts its poles on that element's axis. The old
# off-diagonal mirrored mount (α=e_i,β=e_j pairs) was removed with the
# rank-1 coupling itself — oblique and complex couplings pump energy in
# the broadband time domain (phase conjugation / half-cell Yee
# misalignment), so off-diagonal dispersive keys are rejected loudly.
_ELEM_AXES = {"xx": (0, 0), "yy": (1, 1), "zz": (2, 2),
              "xy": (0, 1), "xz": (0, 2), "yz": (1, 2)}
_DIAG = ("xx", "yy", "zz")
_OFFDIAG = ("xy", "xz", "yz")

def assemble_nk(fits, name=None):
    'Per-component ``fit_nk`` results → **a single** lorentz material node (the only node factory).'
    if not isinstance(fits, dict) or not fits:
        raise ValueError(
            "assemble_nk(fits) requires a non-empty dict of fit_nk "
            "results keyed by tensor element (xx/yy/zz)")
    for key in fits:
        if key in _OFFDIAG:
            raise ValueError(
                f"assemble_nk: off-diagonal element {key!r} is no "
                "longer supported — dispersive coupling is axis-only "
                "(oblique/complex pole couplings pump energy in the "
                "broadband time domain and were removed from the wire "
                "format). Fit the diagonal xx/yy/zz separately; a "
                "constant off-diagonal goes through the const "
                "material tensor path.")
        if key not in _ELEM_AXES:
            raise ValueError(
                f"assemble_nk: unknown element key {key!r} — use "
                f"diagonal names xx/yy/zz")
    for need in _DIAG:
        if need not in fits:
            raise ValueError(
                f"assemble_nk: diagonal element {need!r} is required — "
                f"got {sorted(fits)}")
    for key, r in fits.items():
        if not isinstance(r, NKFit):
            raise ValueError(
                f"assemble_nk: component {key!r} must be an NKFit from "
                f"genie.fit_nk(...), got {type(r).__name__}")

    ei = {c: fits[c].model["eps_inf"] for c in _DIAG}
    poles = []
    for c, axis_name in zip(_DIAG, ("x", "y", "z")):
        for p in fits[c].model["poles"]:
            q = dict(p)
            q.pop("alpha", None)        # 旧载荷可能带着：坍缩后无此字段
            q.pop("beta", None)
            q["axis"] = axis_name       # 轴装（对角各向异性）
            poles.append(q)
    node = {"type": "lorentz", "name": name or "assembled",
            "poles": poles}
    if ei["xx"] == ei["yy"] == ei["zz"]:
        node["eps_inf"] = ei["xx"]      # iso: scalar base form
    else:
        node.update({f"eps_inf_{c}": ei[c] for c in _DIAG})
    # Keep the fitted draft sparse, but validate the same material sent at run time.
    _wire.LorentzMatSpec.model_validate(effective_model({"materials": [node]})["materials"][0])
    return node

# ═══════════════════════════════════════════════════════════════════════════
# Public entry points
# ═══════════════════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class NKFit:
    "One component's fit result — **what the user gets**."
    band: tuple
    n_poles: int
    quality: dict
    warnings: tuple
    model: dict

    def summary(self) -> str:
        'One line: band · poles · ε-RMS · passive · coverage.'
        q = self.quality
        state = "passive" if q.get("passive") else "NOT passive"
        return (f"{self.band[0] * 1e9:.0f}-{self.band[1] * 1e9:.0f}nm | "
                f"{self.n_poles} pole(s) | "
                f"ε-RMS {q['rms']:.3g} | {state} | "
                f"coverage {q['coverage']:.0%}")

    def curve(self, wl=None):
        'Sampled curves for a plot: ``{wl, n, k, n_fit, k_fit}``.'
        wl_in, n_in, k_in = self.model["data"]
        if wl is None:
            wl = wl_in
        omega = 2.0 * np.pi * C0_SI / np.asarray(wl, dtype=float)
        d = evaluate_dispersion(
            self.model["eps_inf"],
            [pole_from_node(p) for p in self.model["poles"]], omega)
        return {"wl": wl, "n": n_in, "k": k_in,
                "n_fit": d.n, "k_fit": d.k}

# The cap is a ceiling. The search starts at zero and grows only if needed.
FIT_DEFAULTS = dict(max_poles=10, imaginary_weight=1.0, tolerance=0.1, make_passive=True)

def fit_nk(wl, n, k, band=None, max_poles=FIT_DEFAULTS["max_poles"],
           imaginary_weight=FIT_DEFAULTS["imaginary_weight"],
           tolerance=FIT_DEFAULTS["tolerance"], make_passive=FIT_DEFAULTS["make_passive"]):
    'Fit **one scalar n-k component** to a rational dispersion model.'
    wl = np.asarray(wl, dtype=float)
    n = np.asarray(n, dtype=float)
    k = np.asarray(k, dtype=float)
    if not (wl.size == n.size == k.size):
        raise ValueError(
            f"columns must have equal lengths, got wl={wl.size}, "
            f"n={n.size}, k={k.size} — boolean masking of mismatched "
            f"columns would crash with a bare IndexError far from the "
            f"cause")
    if band is None:
        lo = float(np.min(wl))
        hi = float(np.max(wl))
        if not lo < hi:          # a single sample still fits a constant model
            hi = float(np.nextafter(lo, np.inf))
    else:
        lo, hi = fit_range_bounds(band)      # explicit band: validated lo < hi
    mask = (wl >= lo) & (wl <= hi)
    n_in = int(mask.sum())
    if n_in < 1:                                  # an empty window has nothing to fit
        raise ValueError(
            f"band {lo * 1e9:.0f}-{hi * 1e9:.0f} nm contains no data points — "
            f"widen the band; the amount of data inside is the caller's call")
    # Non-finite inside the window = an input-data problem: raise with
    # a **data-cleaning prescription** before fitting, distinct from
    # the tuning advice given when the iteration cap is hit (the two
    # failure classes get different prescriptions). Only the window
    # is checked: dirty rows outside the window never enter the fit —
    # rejecting them would be paternalistic.
    for col_label, col in (("n", n), ("k", k)):
        bad = mask & ~np.isfinite(col)
        if bad.any():
            rows = np.flatnonzero(bad)
            raise ValueError(
                f"column {col_label!r} has {len(rows)} non-finite "
                f"value(s) inside fit range {lo * 1e9:.0f}-"
                f"{hi * 1e9:.0f} nm (first at data row {int(rows[0])} "
                f"of {wl.size}) — clean the data (drop or fix those "
                f"rows; JSON null becomes NaN here) or use library "
                f"data via f.load_nk; non-finite values cannot be "
                f"fitted")
    fit = fit_adaptive(wl[mask], n[mask], k[mask], tolerance=tolerance,
                       max_poles=max_poles, w_im=imaginary_weight,
                       make_passive=make_passive)
    # passivity is a property of the whole frequency axis, not of the window:
    # the fit is only constrained where the data are, and a pole's zero term
    # or a negative residue turns into gain outside it (Q149).  fit_adaptive
    # carries the exact verdict on the fit it delivers.
    res = scalar_result(fit, wl[mask], n[mask], k[mask],
                        coverage=coverage_fraction(lo, hi, wl))
    return NKFit(band=(lo, hi), n_poles=res["n_poles"],
                 quality=res["quality"], warnings=tuple(res["warnings"]),
                 model={"eps_inf": res["eps_inf"], "poles": res["poles"],
                        "data": (wl[mask], n[mask], k[mask])})
