'genie.net.client — the worker→host ``/gw`` job plane (four methods).'
from __future__ import annotations

import json

from ._http import call
from .errors import GW_CODES, GenieHTTPError

__all__ = ["Client", "WORKER_TOKEN_HEADER"]

#: Worker token header name (the host/gw validation side imports this one constant — not hand-copied).
WORKER_TOKEN_HEADER = "X-Genie-Worker-Token"

_CHUNK = 65536

class Client:
    'The job-plane client on the worker side.'
    def __init__(self, base_url: str, worker_token: str | None = None):
        self._base = base_url.rstrip("/")
        self._token = worker_token

    def _headers(self) -> dict:
        return {WORKER_TOKEN_HEADER: self._token} if self._token else {}

    def _request(self, method: str, path: str, body: dict | None = None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        h = self._headers()
        if data is not None:
            h["Content-Type"] = "application/json"
        resp = call(method, self._base + path, headers=h, body=data)
        if resp.status >= 400:
            raw = resp.read()
            resp.close()
            raise self._envelope_error(resp.status, raw)
        return resp

    def _post(self, path: str, body: dict, key: str):
        with self._request("POST", path, body=body) as resp:
            return json.loads(resp.read().decode("utf-8"))[key]

    @staticmethod
    def _envelope_error(status: int, raw: bytes) -> GenieHTTPError:
        try:
            env = json.loads(raw.decode("utf-8"))
            code = env.get("code")
            message = env.get("message") or GW_CODES.get(code) or ""
            detail = env.get("detail")
        except ValueError:
            code = None
            message = raw[:200].decode("utf-8", "replace")
            detail = None
        return GenieHTTPError(f"{status} {message}".strip(),
                              status=status, detail=detail, code=code)

    # -- the four job-plane methods -------------------------------------------------

    def submit(self, cfg_or_cfgs) -> str | list[str]:
        'Submit one or a batch of SimConfig dicts (**submit the whole batch at once**; the wire format is always ``{"configs": [...]}``, a single submission is a batch …'
        single = isinstance(cfg_or_cfgs, dict)
        cfgs = [cfg_or_cfgs] if single else list(cfg_or_cfgs)
        job_ids = self._post("/api/jobs", {"configs": cfgs}, "job_ids")
        return job_ids[0] if single else job_ids

    def job_statuses(self, job_ids) -> list[dict]:
        'Batch status query (the per-second feed for the worker wait loop).'
        return self._post("/api/jobs/statuses", {"job_ids": list(job_ids)}, "jobs")

    def cancel(self, job_id: str) -> None:
        'Cancel a job (cancellation = remote cancellation at the gateway; the public entry reaches session/host out of band, and the worker has no stop mechanism).'
        with self._request("POST", f"/api/jobs/{job_id}/cancel"):
            pass

    def stream_result(self, job_id: str):
        'Chunked iterator over result bytes — no whole-payload buffering anywhere along the chain; the consumer (worker/run) pours it straight into …'
        resp = self._request("GET", f"/api/jobs/{job_id}/result")

        def _iter():
            try:
                while True:
                    chunk = resp.read(_CHUNK)
                    if not chunk:
                        break
                    yield chunk
            finally:
                resp.close()

        return _iter()
