# _paramname — 参数名契约（线格式的一部分）
'什么是一个合法的参数名——SimConfig.parameters 的键规则。'
from __future__ import annotations

import re

__all__ = ["PARAM_NAME_RULE", "param_name_error", "valid_param_name"]

PARAM_NAME_RULE = (
    "must be an identifier (starting with a letter or underscore, "
    "letters/digits/underscores only, <= 64 chars)")

_PARAM_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

def param_name_error(k: str) -> str:
    'The full way-pointing error for an illegal parameter name (the single source of **the entire wording**).'
    return (f"parameter name {k!r} is invalid: {PARAM_NAME_RULE} — "
            f"it is referenced by expression slots in numeric fields "
            f"and by sweep axes (parameters[name])")

def valid_param_name(name: str) -> bool:
    'Parameter-name validity (for schema to reuse the same hands: identifier + ≤64 chars).'
    return (isinstance(name, str) and len(name) <= 64
            and _PARAM_NAME_RE.fullmatch(name) is not None)
