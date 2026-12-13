'genie.ipc — the host↔worker pipe vocabulary (a zero-IO leaf).'
from .vocab import *  # noqa: F401,F403 — public surface = all vocab names
from .vocab import __all__ as _vocab_all

__all__ = list(_vocab_all)
