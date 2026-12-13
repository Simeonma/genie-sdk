'genie.host.gw — ``/gw``: the sole gateway egress (token validation + whitelist + five-code normalization).'
from __future__ import annotations

import json
import re
from typing import Iterable, NamedTuple

from genie.net._http import call
from genie.net.client import WORKER_TOKEN_HEADER
from genie.net.errors import GW_CODES, GenieHTTPError

__all__ = ["handle", "upstream_headers", "status_to_code", "GwResponse"]

#: Account-plane upstream header (the cloud token is assembled only in /gw).
_UPSTREAM_AUTH_HEADER = "Authorization"

_ID = r"[^/]+"

#: Whitelist: the five job-plane routes (methods pinned) + the three
#: account-plane items (methods per common practice)
WHITELIST = [
    ("POST", re.compile(r"^/api/jobs$")),                 # batch-shaped submit
    ("POST", re.compile(r"^/api/jobs/statuses$")),        # batch status query
    ("GET", re.compile(rf"^/api/jobs/{_ID}$")),           # single-job status query
    ("POST", re.compile(rf"^/api/jobs/{_ID}/cancel$")),   # cancel
    ("GET", re.compile(rf"^/api/jobs/{_ID}/result$")),    # result stream
    ("GET", re.compile(r"^/whoami$")),
    ("POST", re.compile(r"^/api/auth/.+$")),
    ("GET", re.compile(r"^/api/health$")),
    ("GET", re.compile(r"^/api/usage$")),
]

class GwResponse(NamedTuple):
    'One /gw response: status + Content-Type + chunked byte iteration (streamable).'
    status: int
    content_type: str
    chunks: Iterable[bytes]

def status_to_code(status: int) -> str:
    'Status code → five-code bucket.'
    if status in (401, 403):
        return "auth"
    if status in (400, 422):
        return "resource"
    if status == 429:
        return "rate"
    return "server"                   # 5xx and all unlisted rest — fallback bucket

def upstream_headers(cloud_token: str | None) -> dict:
    'Upstream headers (the cloud token is injected only in /gw); omitted when there is no token.'
    if not cloud_token:
        return {}
    return {_UPSTREAM_AUTH_HEADER: f"Bearer {cloud_token}"}

def _envelope(status: int, detail, code: str | None = None) -> GwResponse:
    code = code or status_to_code(status)       # a transport failure says ``upstream``, not its 502 bucket
    body = {"code": code, "message": GW_CODES[code], "detail": detail}
    return GwResponse(status, "application/json",
                      [json.dumps(body).encode("utf-8")])

def _upstream_detail(raw: bytes):
    try:
        env = json.loads(raw.decode("utf-8"))
        if isinstance(env, dict) and "detail" in env:
            return env["detail"]
        return env
    except ValueError:
        return raw.decode("utf-8", "replace")

def _whitelisted(method: str, path: str) -> bool:
    return any(method == m and pattern.match(path) for m, pattern in WHITELIST)

def handle(method, path, headers, body, *, worker_token,
           gateway_url, upstream_headers=None) -> GwResponse:
    'One /gw forwarding pass.'
    if headers.get(WORKER_TOKEN_HEADER) != worker_token:
        return _envelope(401, "worker token required")
    if not _whitelisted(method, path):
        return _envelope(404, "not whitelisted")
    if not gateway_url:
        return _envelope(502, None, "upstream")
    fwd = dict(upstream_headers or {})
    ctype = headers.get("Content-Type")
    if body is not None and ctype:
        fwd["Content-Type"] = ctype
    try:
        resp = call(method, gateway_url.rstrip("/") + path, headers=fwd, body=body)
    except GenieHTTPError:            # status=None: the SDK-side transport-exception shape
        return _envelope(502, None, "upstream")
    if resp.status >= 400:
        raw = resp.read()
        resp.close()
        return _envelope(resp.status, _upstream_detail(raw))

    ctype_out = resp.getheader("Content-Type", "application/octet-stream")

    def _chunks(resp=resp):
        try:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                yield chunk
        finally:
            resp.close()

    return GwResponse(resp.status, ctype_out, _chunks())
