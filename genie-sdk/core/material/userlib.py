"""genie.core.material.userlib — the **user library** write surface.

The bundled library (``genie-sdk/resources/materials/*.yml``, shipped in
the wheel) is read-only. The user library lives at a directory the caller
supplies (the worker passes ``GENIE_HOME/library/``; core is
environment-free by contract — it never reads ``GENIE_HOME``). The
loader in ``genie.core.material`` merges the two with **user first** (a
user file shadows a bundled one of the same name).

This module owns the write side only: import an n-k file (text or
Excel) into a library ``.yml``, delete a user entry, and report where a
name comes from. Parsing rules:

- ``.yml`` — a ready-made RII library file: validated by parsing it the
  same way the loader does, then copied verbatim.
- ``.csv`` / ``.tsv`` / ``.txt`` / ``.dat`` — rows of ``wl n k``
  (whitespace or comma separated); a non-numeric first row is treated
  as a header and skipped; a missing ``k`` column = ``k = 0``.
- ``.xlsx`` — openpyxl; first worksheet (or ``sheet=`` by name), same
  header rule.

Wavelengths are converted to µm before writing (the library's storage
unit); ``unit`` must be ``"nm"``, ``"um"`` or ``"m"``. All error
messages are English.
"""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from . import _DATA_DIR as _BUNDLED_DIR
from . import _check_material_name, _parse_entry, _scan_entries

__all__ = ["entry_source", "import_nk", "remove_user_entry"]

_UNIT_TO_UM = {"nm": 1e-3, "um": 1.0, "µm": 1.0, "m": 1e6}

_NUM = re.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$")


def entry_source(name: str, user_dir=None) -> str | None:
    """``"user"`` / ``"builtin"`` / ``None`` — where a name resolves from
    (user shadows builtin). Used by Manage library to mark rows and to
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


def import_nk(path, name=None, unit="nm", sheet=None, user_dir=None) -> str:
    """Import an n-k file into the user library; returns the entry name.

    ``path`` is a workspace file (the GUI picks it through the host's
    native dialog); ``name`` defaults to the file stem. Importing over
    an existing name **shadows** it (a built-in is never touched; the
    user copy wins on load) — the GUI asks for confirmation first.
    """
    if not user_dir:
        raise ValueError(
            "import: no user library directory supplied (the caller owns "
            "the GENIE_HOME/library location)")
    p = Path(str(path))
    if not p.is_file():
        raise ValueError(f"import: file not found: {path}")
    ext = p.suffix.lower()
    name = (name or p.stem).strip()
    _check_material_name(name)

    if ext in (".yml", ".yaml"):
        text = p.read_text(encoding="utf-8")
        _validate_yml_text(text, want=name)
        body = text
    elif ext in (".csv", ".tsv", ".txt", ".dat"):
        rows = _read_delimited(p)
        body = _build_yml(name, rows, source=p.name, unit=unit)
    elif ext in (".xlsx", ".xlsm"):
        rows = _read_excel(p, sheet=sheet)
        body = _build_yml(name, rows, source=p.name, unit=unit)
    else:
        raise ValueError(
            f"import: unsupported file type {ext or '(none)'} — use .yml, "
            f".csv, .tsv, .txt or .xlsx")

    d = Path(user_dir)
    d.mkdir(parents=True, exist_ok=True)
    (d / (name + ".yml")).write_text(body, encoding="utf-8")
    return name


def _validate_yml_text(text: str, want: str) -> None:
    """A ready-made library file must load with the loader (≥5 rows,
    known blocks) — a broken file would poison the whole library."""
    entries = _scan_entries(text, src=want)
    if not entries:
        raise ValueError(
            f"import: {want}.yml has no DATA block — expecting a "
            f"refractiveindex.info library file")
    for e in entries:
        _parse_entry(e, f"{want}.yml")


def _read_delimited(p: Path):
    """Text table → list of float rows (first two columns + optional k)."""
    raw = p.read_text(encoding="utf-8", errors="replace")
    rows, saw_row = [], False
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        toks = re.split(r"[\s,;]+", line)
        if not saw_row and not _NUM.match(toks[0]):
            continue                    # header row (only before data)
        saw_row = True
        try:
            vals = [float(t) for t in toks[:3]]
        except ValueError:
            raise ValueError(
                f"import: bad data row in {p.name}: {line!r} (expecting "
                f"wavelength n [k])") from None
        if len(vals) == 2:
            vals.append(0.0)
        rows.append(tuple(vals))
    _check_rows(rows, p.name)
    return rows


def _read_excel(p: Path, sheet=None):
    """First worksheet (or the named one) → list of float rows."""
    try:
        import openpyxl
    except ImportError as exc:          # pragma: no cover — packaging guard
        raise ValueError(
            "import: reading .xlsx needs openpyxl (install it, or save "
            "the sheet as .csv)") from exc
    wb = openpyxl.load_workbook(p, data_only=True, read_only=True)
    try:
        ws = wb[sheet] if sheet else wb.worksheets[0]
        rows = []
        for i, row in enumerate(ws.iter_rows(values_only=True)):
            nums = [float(v) for v in row[:3]
                    if isinstance(v, (int, float)) and not isinstance(v, bool)]
            if i == 0 and len(nums) < 2:
                continue                    # header row
            if len(nums) == 2:
                nums.append(0.0)
            if len(nums) >= 2:
                rows.append(tuple(nums[:3]))
        _check_rows(rows, p.name)
        return rows
    finally:
        wb.close()


def _check_rows(rows, src: str) -> None:
    if len(rows) < 5:
        raise ValueError(
            f"import: {src} has {len(rows)} usable data row(s) — a "
            f"library entry needs at least 5 (wavelength, n[, k])")
    for wl, n, k in rows:
        for v in (wl, n, k):
            if v != v or v in (float("inf"), float("-inf")):
                raise ValueError(
                    f"import: {src} contains a non-finite value — clean "
                    f"the table first")


def _build_yml(name: str, rows, *, source: str, unit: str) -> str:
    """Rows → a library .yml (µm storage; RII tabulated-block shape)."""
    if unit not in _UNIT_TO_UM:
        raise ValueError(
            f"import: wavelength unit {unit!r} is invalid (expected nm | "
            f"um | m)")
    f = _UNIT_TO_UM[unit]
    out = [
        f"# {name} — imported through Studio Manage library on {date.today()}",
        f"# Source: {source} (wavelength {unit}, n, k; {len(rows)} rows)",
        "DATA:",
        "  - type: tabulated nk",
        "    data: |",
    ]
    for wl, n, k in rows:
        out.append(f"        {wl * f:.10g} {n:.10g} {k:.10g}")
    return "\n".join(out) + "\n"
