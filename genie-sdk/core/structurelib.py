"""genie.core.structurelib — the bundled structure library (Q12).

The library is **plain scripts + one manifest**:

- ``resources/structures/<file>.py`` — the script body, raw Python that
  runs with ``genie`` and the declared inputs injected as names;
- ``resources/structures/library.json`` — one entry per script:
  ``{name, file, description, inputs}``. ``inputs`` are the default input
  values (the script references them by name); ``description`` feeds the
  GUI picker / future gallery.

Only stdlib (no yaml dependency — the manifest is JSON). The document
stores the authoritative copy on import; the library is a snapshot
source.
"""
from __future__ import annotations

import json
from pathlib import Path

__all__ = ["list_structure_library", "load_structure_entry",
           "describe_structure_library", "MANIFEST"]

#: Library directory: ships inside the package, resolved relative to
#: ``__file__`` (core/ is one level under the package root genie-sdk/).
_DATA_DIR = Path(__file__).resolve().parents[1] / "resources" / "structures"
MANIFEST = "library.json"


def _check_name(name) -> str:
    """Name guard: library names map 1:1 to manifest entries — path
    separators / ``.`` / ``..`` / empty / non-strings are rejected
    (English)."""
    if (not isinstance(name, str) or not name
            or "/" in name or "\\" in name or name in (".", "..")):
        raise ValueError(
            f"structure library name requires a bare name (no path "
            f"separators), got {name!r}")
    return name


def _entries() -> list[dict]:
    """The manifest entries (unreadable / bad shape → ``[]``; the caller
    keeps working — the library is optional content)."""
    f = _DATA_DIR / MANIFEST
    if not f.is_file():
        return []
    try:
        raw = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    entries = raw.get("entries") if isinstance(raw, dict) else raw
    return entries if isinstance(entries, list) else []


def _find(name: str) -> "dict | None":
    for e in _entries():
        if isinstance(e, dict) and e.get("name") == name:
            return e
    return None


def list_structure_library() -> list[str]:
    """All bundled structure names (manifest order; works offline)."""
    return [e.get("name") for e in _entries()
            if isinstance(e, dict) and isinstance(e.get("name"), str)]


def load_structure_entry(name: str) -> dict:
    """``{name, script, inputs}`` for one entry — the script's full text
    (the document's authoritative copy on import) + its default inputs.
    Unknown name → one-line English error listing the library."""
    _check_name(name)
    e = _find(name)
    if e is None:
        known = ", ".join(list_structure_library()) or "none"
        raise ValueError(
            f"no structure library entry {name!r} (bundled: {known})")
    fname = e.get("file") or (name + ".py")
    f = _DATA_DIR / fname
    if not f.is_file():
        raise ValueError(
            f"structure library entry {name!r}: script file {fname!r} is "
            f"missing")
    inputs = e.get("inputs")
    return {"name": name,
            "script": f.read_text(encoding="utf-8"),
            "inputs": dict(inputs) if isinstance(inputs, dict) else {}}


def describe_structure_library() -> list[dict]:
    """``[{name, description}]`` for the GUI picker / gallery."""
    out = []
    for e in _entries():
        if not isinstance(e, dict) or not isinstance(e.get("name"), str):
            continue
        out.append({"name": e["name"],
                    "description": str(e.get("description") or "")})
    return out
