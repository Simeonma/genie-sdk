'genie.core.material.userlib — the **user library** write surface.'
from __future__ import annotations

import math
import warnings
from datetime import date
from pathlib import Path

from . import _DATA_DIR as _BUNDLED_DIR
from . import _check_material_name

__all__ = ["entry_source", "remove_user_entry", "save_nk"]

# wavelength column of entered rows → library µm
_WL_SCALE = {"um": 1.0, "nm": 1e-3}
#: mode → (row width, wording of the wrong-width error)
_ROW_OF = {"iso": (3, "iso rows must be [wavelength, n, k]"),
           "aniso": (7, "anisotropic rows must be "
                         "[wavelength, nx, kx, ny, ky, nz, kz]")}

def entry_source(name: str, user_dir=None) -> str | None:
    '``"user"`` / ``"builtin"`` / ``None`` — where a name resolves from (user shadows builtin).'
    _check_material_name(name)
    if user_dir is not None and (Path(user_dir) / (name + ".yml")).exists():
        return "user"
    if (_BUNDLED_DIR / (name + ".yml")).exists():
        return "builtin"
    return None

def remove_user_entry(name: str, user_dir=None) -> str:
    'Delete a **user** library entry.'
    _check_material_name(name)
    src = entry_source(name, user_dir=user_dir)
    if src is None:
        raise ValueError(f"library {name!r} does not exist")
    if src == "builtin":
        raise ValueError(
            f"library {name!r} is built in (shipped with the SDK) and "
            f"cannot be deleted; import a user version with the same "
            f"name to shadow it instead")
    (Path(user_dir) / (name + ".yml")).unlink()
    return name

def save_nk(name, rows, mode="iso", user_dir=None, wl_unit="um") -> str:
    'Create a **user** library entry from entered n-k rows.'
    if not user_dir:
        raise ValueError(
            "save: no user library directory supplied (the caller owns "
            "the GENIE_HOME/library location)")
    _check_material_name(name)
    if entry_source(name, user_dir=user_dir) is not None:
        raise ValueError(
            f"library {name!r} already exists — pick another name (built-in "
            f"entries are read-only; import a user copy to shadow one)")
    if mode not in ("iso", "aniso"):
        raise ValueError(
            f"save: mode {mode!r} is invalid (expected iso | aniso)")
    scale = _WL_SCALE.get(wl_unit)
    if scale is None:
        raise ValueError(
            f"save: wl_unit {wl_unit!r} is invalid (expected um | nm)")
    width, bad_width = _ROW_OF[mode]
    clean = []
    for r in rows:
        vals = [float(v) for v in r]
        if len(vals) != width:
            raise ValueError(f"save: {bad_width}")
        clean.append((vals[0] * scale, *vals[1:]))
    _check_manual(clean, name, mode)

    out = [f"# {name} — created in Studio Material library on {date.today()}",
           "DATA:"]
    blocks = ([(None, 1, 2)] if mode == "iso"
              else [(ax, i, j) for ax, (i, j) in zip("xyz", ((1, 2), (3, 4), (5, 6)))])
    for axis, i, j in blocks:
        out.append("  - type: tabulated nk")
        if axis:
            out.append(f"    direction: {axis}")
        out.append("    data: |")
        out += [f"        {r[0]:.10g} {r[i]:.10g} {r[j]:.10g}" for r in clean]
    d = Path(user_dir)
    d.mkdir(parents=True, exist_ok=True)
    (d / (name + ".yml")).write_text("\n".join(out) + "\n", encoding="utf-8")
    return name

def _check_manual(rows, src: str, mode: str) -> None:
    if len(rows) < 1:
        raise ValueError(
            f"save: {src} has no data rows — enter at least one "
            f"(wavelength, n[, k]) row")
    if len(rows) < 5:
        warnings.warn(
            f"save: {src} has only {len(rows)} row(s) — a table this small "
            f"fits a near-constant model; fine for a quick custom material")
    for r in rows:
        if not r[0] > 0:
            raise ValueError(
                f"save: {src} has a non-positive wavelength ({r[0]:g} µm)")
        for v in r:
            if not math.isfinite(v):
                raise ValueError(
                    f"save: {src} contains a non-finite value — clean the "
                    f"table first")
