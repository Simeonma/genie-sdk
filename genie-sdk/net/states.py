'genie.net.states — the job terminal-state vocabulary (the single copy).'
from __future__ import annotations

__all__ = ["TERMINAL_OK", "TERMINAL_BAD", "TERMINAL_FAILED"]

TERMINAL_OK = frozenset({"done"})
TERMINAL_BAD = frozenset({"failed", "killed", "canceled"})
TERMINAL_FAILED = frozenset({"failed"})
