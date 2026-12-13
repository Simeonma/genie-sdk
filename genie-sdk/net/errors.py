"genie.net.errors — the SDK's outward error contract (the GenieError family)."
from __future__ import annotations

from typing import Any

__all__ = ["GenieError", "GenieConfigError", "GenieHTTPError",
           "GenieJobError", "GW_CODES", "ENVELOPE_KEYS"]

#: /gw error envelope keys (produced by host/gw, consumed by client)
ENVELOPE_KEYS = ("code", "message", "detail")

#: Five-code table: code → fixed English message (**the single copy**).
#: host/gw references it to produce envelopes and client references it on
#: transport failure — neither hand-copies; consumers match on code only
#: and display message, with no second mapping.
GW_CODES = {
    "auth": "Authentication required",
    "upstream": "Upstream unreachable",
    "resource": "Request rejected",
    "rate": "Rate limited",
    "server": "Server error",
}

class GenieError(Exception):
    'SDK base exception.'
    def __init__(self, message: str, *, status: int | None = None,
                 detail: Any = None):
        super().__init__(message)
        self.status = status
        self.detail = detail

class GenieConfigError(GenieError):
    'Local config pre-check failure at the submit boundary.'
class GenieHTTPError(GenieError):
    'Request failure (4xx/5xx) or transport failure (``status=None``).'
    def __init__(self, message: str, *, status: int | None = None,
                 detail: Any = None, code: str | None = None):
        super().__init__(message, status=status, detail=detail)
        self.code = code

class GenieJobError(GenieError):
    'The job ended in the failed/killed terminal state.'
    def __init__(self, job_id: str, state: str, error: str | None = None):
        msg = f"job {job_id} terminal state = {state}"
        if error:
            msg += f": {error}"
        super().__init__(msg, detail=error)
        self.job_id = job_id
        self.state = state
        self.error = error
