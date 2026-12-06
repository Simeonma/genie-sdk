"""genie — SDK package root.

The public surface is the pre-injected ``genie`` handle only (Q15): the
worker pre-injects it on every exec; the root package **does not export
model entry points**.
"""

#: Kept in sync with the root pyproject.toml in both places (release discipline).
# Version single owner (2026-12-06 A): the protocol package. SDK, tag,
# Release and both pyproject values all equal it — 三仓同号.
from genie_protocol import __version__  # noqa: E402
