'genie.host.auth — the login service for the browser surface (a frontend service piece; the only cloud-account face the page talks to).'
from __future__ import annotations

import json

from . import cred

__all__ = ["status", "login", "logout", "usage"]

def _call(app, method: str, path: str, body: dict | None = None):
    res = app.gw_call(method, path, body)
    raw = b"".join(res.chunks)
    try:
        parsed = json.loads(raw.decode("utf-8")) if raw else None
    except ValueError:
        parsed = None
    return res.status, parsed

def _field(obj, name):
    return obj.get(name) if isinstance(obj, dict) else None

def _username(who) -> str | None:
    if not isinstance(who, dict):
        return None
    principal = who.get("principal")
    if isinstance(principal, str):
        return principal
    if isinstance(principal, dict) and isinstance(principal.get("name"), str):
        return principal["name"]
    return None

def status(app) -> dict:
    'Login status for the page: whoami against the gateway when a token is stored; a failed whoami never touches the store.'
    has_token = cred.load_token(path=app.cred_path) is not None
    if not app.gateway_url:
        return {"gateway": False, "token": False, "logged_in": False}
    if not has_token:
        return {"gateway": True, "token": False, "logged_in": False}
    code, who = _call(app, "GET", "/whoami")
    if code == 200:
        return {"gateway": True, "token": True, "logged_in": True,
                "username": _username(who)}
    # stale/invalid token (auth) or an unreachable gateway (upstream/…) —
    # report which, keep the store (explicit logout is the only clear).
    return {"gateway": True, "token": True, "logged_in": False,
            "error": _field(who, "code")}

def login(app, username: str, password: str) -> dict:
    'The GUI login: ``/gw/api/auth/login`` → capture the token into the store → sanitized reply (the token never reaches the browser).'
    if not app.gateway_url:
        return {"ok": False, "code": "upstream",
                "detail": "no gateway configured"}
    code, body = _call(app, "POST", "/api/auth/login",
                       {"username": username, "password": password})
    if code != 200:
        return {"ok": False, "code": _field(body, "code"),
                "detail": _field(body, "detail")}
    token = _field(body, "token") or _field(body, "access_token")
    if not isinstance(token, str) or not token:
        return {"ok": False, "code": None,
                "detail": "login response carries no token"}
    cred.save_token(token, path=app.cred_path)   # the same write function as the CLI
    return {"ok": True, "username": username or ""}

def logout(app) -> dict:
    'Logout = withdraw the store (no gateway call; the token value never lands in a second place).'
    cred.clear(path=app.cred_path)
    return {"ok": True}

def usage(app) -> dict:
    "This month's ledger for the page (2026-11-22): GPU card-hours / CPU core-hours + counts + monthly quota + budget — the gateway's ``/api/usage`` body verbatim …"
    if not app.gateway_url:
        return {"gateway": False}
    if cred.load_token(path=app.cred_path) is None:
        return {"gateway": True, "logged_in": False}
    code, body = _call(app, "GET", "/api/usage")
    if code == 200 and isinstance(body, dict):
        return body
    return {"gateway": True, "logged_in": False, "error": _field(body, "code")}
