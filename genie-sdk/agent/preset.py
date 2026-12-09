"""genie.agent.preset — the brain's presets: one markdown file each (Q141).

A preset is **data**: identity, role, flow, and which presets it may hand over
to. Changing how the designer works = editing a file, not the code.

Format (stdlib only — the repo has no pyyaml and a config file is not worth a
dependency):

    ---
    id: explorer
    name: Explorer
    allow: [settler]            # empty/absent = any shipped preset
    ---
    ## role
    you are ...

    ## flow
    this shift ...

``role`` and ``flow`` are the prose the model reads; ``id`` / ``name`` /
``allow`` are the checked keys. The hands are deliberately **not** per-preset:
every shift gets the same four verbs (``exec`` / ``read`` / ``switch`` /
``deliver``), so a per-preset list would be a second, unenforced truth.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

__all__ = ["Preset", "PresetError", "parse", "load", "available", "presets_dir"]

#: Front-matter keys we know. Anything else is an error (a typo must not
#: silently become a no-op: the file is the contract with the model).
_FRONT_KEYS = ("id", "name", "allow")


class PresetError(ValueError):
    """The preset file does not say what a preset has to say."""


@dataclass(frozen=True)
class Preset:
    id: str
    name: str
    role: str = ""
    flow: str = ""
    allow: tuple[str, ...] = ()          # empty = any shipped preset
    text: str = ""                       # the file verbatim (snapshot into the case)
    source: str = ""                     # file name, for error messages


def _list(value: str, source: str, key: str) -> tuple[str, ...]:
    v = value.strip()
    if not (v.startswith("[") and v.endswith("]")):
        raise PresetError(f"{source}: `{key}` must be a [a, b] list, got {value!r}")
    return tuple(x.strip() for x in v[1:-1].split(",") if x.strip())


def parse(text: str, source: str = "<text>") -> Preset:
    """Parse one preset file. Unknown keys / missing required fields = error."""
    lines = text.replace("\r\n", "\n").split("\n")
    if not lines or lines[0].strip() != "---":
        raise PresetError(f"{source}: a preset starts with a `---` front matter")
    try:
        end = [i for i, ln in enumerate(lines[1:], 1) if ln.strip() == "---"][0]
    except IndexError:
        raise PresetError(f"{source}: front matter is not closed by `---`") from None

    front: dict[str, str] = {}
    for ln in lines[1:end]:
        if not ln.strip() or ln.lstrip().startswith("#"):
            continue
        if ":" not in ln:
            raise PresetError(f"{source}: front-matter line without `key: value`: {ln!r}")
        k, v = ln.split(":", 1)
        k = k.strip()
        if k not in _FRONT_KEYS:
            raise PresetError(f"{source}: unknown key {k!r} (known: {', '.join(_FRONT_KEYS)})")
        front[k] = v.strip()

    sections: dict[str, list[str]] = {}
    current = None
    for ln in lines[end + 1:]:
        if ln.startswith("## "):
            current = ln[3:].strip()
            sections[current] = []
        elif current is not None:
            sections[current].append(ln)
    body = {k: "\n".join(v).strip() for k, v in sections.items()}
    unknown = set(body) - {"role", "flow"}
    if unknown:
        raise PresetError(f"{source}: unknown section(s) {sorted(unknown)} (known: role, flow)")

    for required in ("id", "name"):
        if not front.get(required):
            raise PresetError(f"{source}: `{required}` is required")
    if not body.get("role"):
        raise PresetError(f"{source}: `## role` is required")

    return Preset(
        id=front["id"], name=front["name"],
        role=body["role"], flow=body.get("flow", ""),
        allow=_list(front["allow"], source, "allow") if "allow" in front else (),
        text=text, source=source)


def load(path: str | Path) -> Preset:
    p = Path(path)
    try:
        text = p.read_text(encoding="utf-8")
    except OSError as e:
        raise PresetError(f"cannot read preset {p}: {e}") from None
    return parse(text, source=p.name)


def presets_dir() -> Path:
    """The shipped presets (data, copied into the wheel like manual/)."""
    return Path(__file__).resolve().parent / "presets"


def available(directory: str | Path | None = None) -> dict[str, Preset]:
    """Every preset in ``directory`` (default: the shipped ones), keyed by id."""
    d = Path(directory) if directory is not None else presets_dir()
    if not d.is_dir():
        raise PresetError(f"no presets directory: {d}")
    out: dict[str, Preset] = {}
    for f in sorted(d.glob("*.md")):
        p = load(f)
        if p.id in out:
            raise PresetError(f"duplicate preset id {p.id!r}: {out[p.id].source} / {p.source}")
        out[p.id] = p
    if not out:
        raise PresetError(f"no presets in {d}")
    return out
