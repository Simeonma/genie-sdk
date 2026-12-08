"""genie.core.material.userlib — the **user library** write surface.

The bundled library (``genie-sdk/resources/materials/*.yml``, shipped in
the wheel) is read-only. The user library lives at a directory the caller
supplies (the worker passes ``GENIE_HOME/library/``; core is
environment-free by contract — it never reads ``GENIE_HOME``). The
loader in ``genie.core.material`` merges the two with **user first** (a
user file shadows a bundled one of the same name).

This module owns the write side only: create a user entry from entered
n-k rows, delete a user entry, and report where a name comes from. The
one creation path is ``save_nk`` — the GUI's New-material form and
``genie.import_material`` call it; there is no file-import path (Q81;
rows come from the user, wavelengths in ``wl_unit``).

Rows are µm / n / k (library storage units). All error messages are
English.
"""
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


def entry_source(name: str, user_dir=None) -> str | None:
    """``"user"`` / ``"builtin"`` / ``None`` — where a name resolves from
    (user shadows builtin). Used by the library dialog to mark rows and to
    refuse deleting built-in entries."""
    _check_material_name(name)
    if user_dir is not None and (Path(user_dir) / (name + ".yml")).exists():
        return "user"
    if (_BUNDLED_DIR / (name + ".yml")).exists():
        return "builtin"
    return None


def remove_user_entry(name: str, user_dir=None) -> str:
    """Delete a **user** library entry. Built-in entries are refused
    (the shipped library is read-only)."""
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
    """Create a **user** library entry from entered n-k rows.

    ``rows`` carry n / k as they are and wavelengths in ``wl_unit``
    (``"um"`` | ``"nm"`` — converted here, the library stores µm):

    - ``mode="iso"``: each row = ``[wl, n, k]`` (one table, applied to x/y/z);
    - ``mode="aniso"``: each row = ``[wl, nx, kx, ny, ky, nz, kz]`` (three
      axis tables on the shared wavelength grid).

    At least one row, finite values, positive wavelengths, and a name that
    does not already resolve in the library (built-in names are refused —
    they are read-only; pick another name).
    """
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
    if mode == "iso":
        clean = []
        for r in rows:
            vals = [float(v) for v in r]
            if len(vals) != 3:
                raise ValueError("save: iso rows must be [wavelength, n, k]")
            clean.append((vals[0] * scale, vals[1], vals[2]))
    else:
        clean = []
        for r in rows:
            vals = [float(v) for v in r]
            if len(vals) != 7:
                raise ValueError(
                    "save: anisotropic rows must be "
                    "[wavelength, nx, kx, ny, ky, nz, kz]")
            clean.append((vals[0] * scale, *vals[1:]))
    _check_manual(clean, name, mode)

    header = (f"# {name} — created in Studio Material library on "
              f"{date.today()}")
    out = [header, "DATA:"]
    if mode == "iso":
        out += ["  - type: tabulated nk", "    data: |"]
        for wl, n, k in clean:
            out.append(f"        {wl:.10g} {n:.10g} {k:.10g}")
    else:
        for axis, cols in (("x", (1, 2)), ("y", (3, 4)), ("z", (5, 6))):
            out += ["  - type: tabulated nk", f"    direction: {axis}",
                    "    data: |"]
            for r in clean:
                out.append(
                    f"        {r[0]:.10g} {r[cols[0]]:.10g} {r[cols[1]]:.10g}")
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
