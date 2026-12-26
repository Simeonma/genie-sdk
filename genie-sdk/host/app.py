'genie.host.app — HTTP surface (browser + agent) + studio plate + session wiring.'
from __future__ import annotations

import json
import zipfile
import mimetypes
import os
import secrets
import sys
import threading
import urllib.error
import urllib.request
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qs, urlparse

from . import auth, cred, gw
from .chat import chat, say as chat_say, \
    stop as chat_stop, \
    new_session as chat_new_session, \
    select as chat_select, rename_session as chat_rename, \
    delete_session as chat_delete, any_running as chat_running, \
    set_preset as chat_set_preset
from .script import ScriptState
# archive is stdlib-only (zipfile + json): the one home of the run-history
# read face — the host purity rule bans genie.core *except* archive
from genie.core import archive
from genie import paths
from genie.net.client import WORKER_TOKEN_HEADER
from genie.paths import DEFAULT_PLATE, SESSION_TOKEN_HEADER
from genie.session import Session, StaleSnapshot

__all__ = ["App", "write_plate", "remove_plate",
           "SESSION_TOKEN_HEADER", "DEFAULT_PLATE", "pid_alive"]

DEFAULT_HOST_STATE = paths.host_state()

_STATIC_ROOT = Path(__file__).resolve().parent.parent / "static"

# ── studio plate ─────────────────────────────────────────────────────────

def pid_alive(pid) -> bool:
    '进程还在不在（单实例判活的唯一探针）。'
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "posix":
        try:
            os.kill(pid, 0)  # Existence check only. No signal is sent.
        except PermissionError:
            return True
        except (ProcessLookupError, OverflowError):
            return False
        return True
    import ctypes
    k32 = ctypes.windll.kernel32
    # SYNCHRONIZE 是 WaitForSingleObject 的门票（只给 QUERY_LIMITED 会 WAIT_FAILED）；
    # QUERY_LIMITED 顺手留着，之后要看命令行/镜像也用得上。
    handle = k32.OpenProcess(0x00100000 | 0x1000, False, pid)
    if not handle:
        return False
    try:
        return k32.WaitForSingleObject(handle, 0) == 0x102   # WAIT_TIMEOUT
    finally:
        k32.CloseHandle(handle)

def write_plate(path, port: int, token: str) -> None:
    data = {"pid": os.getpid(), "port": port, "token": token}
    os.makedirs(os.path.dirname(str(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    os.chmod(path, 0o600)

def remove_plate(path) -> None:
    "Removes the plate only if it carries its own pid (others' / bad plates are left untouched)."
    p = str(path)
    plate = paths.read_plate(p)
    if plate is not None and plate.get("pid") == os.getpid():
        os.remove(p)

def read_host_workspace(path):
    'The persisted workspace, or ``None`` when absent / unparsable / the folder is gone (a stale path must not trap the next launch).'
    if not path:
        return None
    data = paths.read_json(str(path))
    ws = data.get("workspace") if isinstance(data, dict) else None
    return str(ws) if ws and os.path.isdir(str(ws)) else None

def write_host_workspace(path, workspace) -> None:
    'Atomic write of the one workspace value (host state, never derived from the process cwd again).'
    if not path:
        return
    p = str(path)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"workspace": str(workspace)}, fh)
    os.replace(tmp, p)

def _runs_of(doc_path) -> list:
    try:
        return archive.read_state(doc_path)["runs"]
    except (OSError, ValueError, KeyError, zipfile.BadZipFile):
        return []

def _point_state(doc_path) -> tuple:
    r = archive.last_run(_runs_of(doc_path))
    return ((r.get("state"), r.get("job_id")) if r else (None, None))

def _sweeps(workspace) -> list:
    out = []
    try:
        dirs = sorted(Path(workspace).glob("parameter_sweep_*"))
    except OSError:
        return out
    for d in dirs:
        if not d.is_dir():
            continue
        data = paths.read_json(d / "index.json")
        pts = (data or {}).get("points") or (data or {}).get("jobs") or []
        jobs = []
        for r in pts:
            state, jid = _point_state(d / str(r.get("doc")))
            jobs.append({"i": r.get("i"), "job_id": jid or r.get("job_id"),
                         "doc": r.get("doc"), "state": state,
                         "ok": state == "done"})
        ok = sum(1 for j in jobs if j["state"] == "done")
        bad = sum(1 for j in jobs if j["state"] not in (None, "done", "running", "queued"))
        out.append({
            "name": (data or {}).get("sweep")
                    or d.name[len("parameter_sweep_"):],
            "dir": d.name,
            "created": (data or {}).get("created"),
            "total": len(jobs),
            "done": ok,
            "failed": bad,
            "jobs": jobs,
        })
    return out

#: Default cloud gateway: the sole entry point in production; switching
#: gateways goes through env ``GENIE_BACKEND`` (read at the cli layer).
DEFAULT_GATEWAY = "https://genie-optics.com"

# ── App (HTTP surface + session wiring) ────────────────────────────────

class App:
    'All the wiring of one Studio process.'
    def __init__(self, workspace, *, gateway_url=None, port: int = 0,
                 plate_path=None, cred_path=None, model_path=None,
                 worker_cmd=None, state_path=None):
        self.state_path = str(state_path) if state_path else None
        # 持久化的 workspace 优先（唯一锚）；没有才退回调用方给的目录（= 进程 cwd）。
        # state_path=None = 不读写持久化（测试/内嵌用）。
        picked = read_host_workspace(self.state_path) if self.state_path else None
        self.workspace = str(picked or workspace)
        self.gateway_url = gateway_url
        self.port_hint = port
        self.plate_path = str(plate_path) if plate_path else DEFAULT_PLATE
        self.cred_path = str(cred_path) if cred_path else cred.DEFAULT_PATH
        self.model_path = str(model_path) if model_path else cred.MODEL_PATH
        self.worker_cmd = worker_cmd
        self.token = secrets.token_hex(16)          # local session token (per-start random)
        self.worker_token = secrets.token_hex(16)   # random at spawn
        self.script = ScriptState(self.workspace)
        self.session = None
        self.port = None
        self._srv = None
        self.updater = None
        self.exit_for_update = None
        self._changes = threading.Lock()

    # -- lifecycle ----------------------------------------------------

    def _live_instance_port(self):
        plate = paths.read_plate(self.plate_path)
        pid = (plate or {}).get("pid")
        if not pid:
            return None
        if not pid_alive(pid):
            return None
        return plate.get("port")

    def start(self) -> None:
        live = None
        if not __import__("os").environ.get("GENIE_ALLOW_MULTI_STUDIO"):
            live = self._live_instance_port()
        if live is not None:
            raise RuntimeError(
                f"Genie Studio already running at http://127.0.0.1:{live} "
                f"— use that window (close it first)")
        outer = self

        class _Handler(_RouteHandler):
            pass

        _Handler.app = outer
        self._srv = ThreadingHTTPServer(("127.0.0.1", self.port_hint),
                                        _Handler)
        self._srv.daemon_threads = True
        self.port = self._srv.server_address[1]
        # Bind the port before spawning: GENIE_GW_BASE_URL must carry the real port
        self.session = Session(
            self.workspace,
            gw_base_url=f"http://127.0.0.1:{self.port}/gw",
            worker_token=self.worker_token,
            on_cancel=self._cancel_via_gw,
            worker_cmd=self.worker_cmd)
        self.session.start()
        # poll_interval: serve_forever wakes this often to notice shutdown(); the
        # 0.5 s default only delays exit (tests start/stop App ~23×).
        threading.Thread(target=self._srv.serve_forever, daemon=True,
                     kwargs={"poll_interval": 0.02}).start()
        write_plate(self.plate_path, self.port, self.token)

    def stop(self) -> None:
        remove_plate(self.plate_path)               # only removes its own pid
        if self.session is not None:
            self.session.close()
            self.session = None
        if self._srv is not None:
            self._srv.shutdown()
            self._srv.server_close()
            self._srv = None

    # -- what the open document is ------------------------------------------------

    def _doc_dir(self) -> str:
        if self.session is not None:
            return self.session.home
        return self.workspace

    def _doc_dirty(self, *, unknown=False) -> bool:
        if self.session is None:
            return unknown
        try:
            _epoch, _nxt, evs = self.session.events(0)
        except Exception:                            # noqa: BLE001 — never block setdir on projection
            return unknown
        for ev in reversed(evs):
            if ev.get("ev") == "cfg":
                return bool(((ev.get("cfg") or {}).get("doc") or {}).get("dirty", unknown))
        return unknown

    def result_mode(self) -> bool:
        'Q134: result mode = a live result is bound to the open document (its last run succeeded and was not voided) and nothing is in flight.'
        if self.session.inflight:
            return False
        return archive.binds_result(_runs_of(self.session.doc_path))

    # -- gateway egress (the browser's account plane + the cancel callback) ----

    def gw_call(self, method: str, path: str, body=None, headers=None,
                *, upstream=None) -> gw.GwResponse:
        'One ``/gw`` pass dialed by the host itself: the worker token goes on, the cloud token is read here (``upstream`` = headers read once before a batch).'
        hdrs = {WORKER_TOKEN_HEADER: self.worker_token} if headers is None else headers
        if isinstance(body, dict):
            body = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        if upstream is None:
            upstream = gw.upstream_headers(cred.load_token(path=self.cred_path))
        return gw.handle(method, path, hdrs, body,
                         worker_token=self.worker_token, gateway_url=self.gateway_url,
                         upstream_headers=upstream)

    def _cancel_via_gw(self, job_ids) -> None:
        upstream = gw.upstream_headers(cred.load_token(path=self.cred_path))
        for jid in job_ids:
            res = self.gw_call("POST", f"/api/jobs/{jid}/cancel", upstream=upstream)
            if res.status >= 400:
                raise RuntimeError(f"cancel {jid}: HTTP {res.status}")

class _RouteHandler(BaseHTTPRequestHandler):
    app: "App"
    protocol_version = "HTTP/1.0"

    def log_message(self, *a):                      # silent
        pass

    # -- response helpers ----------------------------------------------------

    def _send(self, status: int, data: bytes, ctype: str,
              no_cache: bool = False) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if no_cache:
            self.send_header("Cache-Control", "no-cache")   # 本地 GUI：改静态刷新即生效
        self.end_headers()
        self.wfile.write(data)

    def _json(self, status: int, obj) -> None:
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                   "application/json")

    def _html(self, status: int, text: str, ctype: str) -> None:
        self._send(status, text.encode("utf-8"), ctype)

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length).decode("utf-8"))
        except ValueError:
            return {}

    # -- dispatch --------------------------------------------------------

    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def _route(self, method: str):
        try:
            self._dispatch(method)
        except BrokenPipeError:
            pass
        except Exception as e:                      # noqa: BLE001 — per-request backstop
            try:
                self._json(500, {"error": str(e)})
            except OSError:
                pass

    def _dispatch(self, method: str):
        app = self.app
        parsed = urlparse(self.path)
        path = parsed.path
        if path == "/gw" or path.startswith("/gw/"):
            return self._gw(app, method, path[3:] or "/")
        if path.startswith("/session/"):
            if self.headers.get(SESSION_TOKEN_HEADER) != app.token:
                return self._json(401, {"error": "session token required"})
            if path.startswith("/session/update"):
                return self._json(403, {"error": "Update from Studio."})
            if path == "/session/model" or path.startswith("/session/model/"):
                # 模型 key 是**人的**配置，不是 agent 的动词：外部 harness 走
                # /session/* 拿不到它、不许改它，也不许借 host 当探测代理
                # （/session/model/discover 会带着用户的 key 去连任意端点）。
                return self._json(403, {"error": (
                    "the model key is the human's — set it in Studio "
                    "(Agent panel → Settings)")})
            return self._verbs(app, method,
                               path[len("/session"):] or "/", parsed)
        if method == "POST":                        # cross-site guard on the browser surface (same-origin sends none)
            origin = self.headers.get("Origin")
            host = f"127.0.0.1:{app.port}"
            if path.startswith("/update/") and (not origin or self.headers.get("Host") != host):
                return self._json(403, {"error": "Update from Studio."})
            if origin and origin != f"http://{host}":
                return self._json(403, {"error": "cross-origin"})
        return self._verbs(app, method, path, parsed)

    def _gw(self, app, method: str, path: str):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        res = app.gw_call(method, path, body, headers=self.headers)
        self.send_response(res.status)
        self.send_header("Content-Type", res.content_type)
        self.end_headers()
        for chunk in res.chunks:                    # streaming passthrough
            self.wfile.write(chunk)

    def _verbs(self, app, method: str, path: str, parsed):
        if method == "GET":
            route = _GET.get(path)
            if route is not None:
                return route(self, app, parse_qs(parsed.query))
            if path.startswith("/static/"):
                return self._static(path[len("/static/"):])
        else:
            body = self._read_json()                # read even when unmatched: the client must not see a reset
            route = _POST.get(path)
            if route is not None:
                # Hold the idle check and handoff against writes from all tabs and agents.
                # Network calls and native pickers must not block a user action.
                if path in ("/update/download", "/pick", "/model/discover", "/auth/login", "/auth/logout", "/cancel"):
                    return route(self, app, body)
                with app._changes:
                    if app.updater and app.updater.installing:
                        return self._json(409, {"error": "Studio is restarting."})
                    return route(self, app, body)
        return self._json(404, {"error": "no route"})

    def _static(self, rel: str):
        parts = PurePosixPath(rel).parts
        if not parts or any(p in ("..", "") for p in parts):
            return self._json(404, {"error": "no route"})
        f = _STATIC_ROOT.joinpath(*parts)
        if not f.is_file():
            return self._json(404, {"error": "no route"})
        ctype = mimetypes.guess_type(str(f))[0] or "application/octet-stream"
        data = f.read_bytes()
        if ctype.startswith("text/"):           # bytes go out as-is; only the label gains a charset
            ctype = ctype + "; charset=utf-8"
        self._send(200, data, ctype, no_cache=True)

def _model_view(app) -> dict:
    cfg = cred.load_model(path=app.model_path)
    key = str(cfg.get("api_key") or "")
    return {
        "configured": all(str(cfg.get(k) or "").strip()
                          for k in ("base_url", "api_key", "model")),
        "base_url": str(cfg.get("base_url") or ""),
        "model": str(cfg.get("model") or ""),
        "key_mask": (key[:4] + "…" + key[-4:]) if len(key) > 10 else ("…" if key else ""),
        "env": [k for k, env in cred.MODEL_ENV.items() if os.environ.get(env)],
    }

def _model_save(app, body) -> dict:
    cfg = cred.load_model_file(path=app.model_path)
    for field in ("base_url", "model", "api_key"):
        value = str((body or {}).get(field) or "").strip()
        if value:
            cfg[field] = value
    if cfg:
        cred.save_model(cfg, path=app.model_path)
    return _model_view(app)

def _model_rows(payload) -> list:
    rows = None
    if isinstance(payload, dict):
        rows = payload.get("data")
        if rows is None:
            rows = payload.get("models")
    return rows or []

def _model_id(row) -> str:
    if isinstance(row, dict):
        row = row.get("id") or row.get("name") or ""
    return str(row or "").strip()

def _model_discover(app, body) -> dict:
    cfg = cred.load_model(path=app.model_path)
    base = str((body or {}).get("base_url") or cfg.get("base_url") or "").strip().rstrip("/")
    key = str((body or {}).get("api_key") or cfg.get("api_key") or "").strip()
    if not base:
        return {"error": "还没有 Base URL"}
    if not key:
        return {"error": "还没有 API Key"}
    req = urllib.request.Request(base + "/models",
                                 headers={"Authorization": f"Bearer {key}"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            payload = json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "replace")[:200]
        return {"error": f"端点回了 HTTP {e.code}：{detail}"}
    except (urllib.error.URLError, OSError, ValueError) as e:
        return {"error": f"连不上 {base}（{type(e).__name__}: {e}）"}
    names = {_model_id(row) for row in _model_rows(payload)}
    return {"models": sorted(names - {""}), "base_url": base}

# ── route handlers (the two tables sit at the bottom) ─────────────────────

def _update_check(h, app, q):
    try:
        result = app.updater.check() if app.updater else {"supported": False}
    except RuntimeError as exc:
        return h._json(502, {"error": str(exc)})
    return h._json(200, result)

def _update_download(h, app, body):
    if not app.updater:
        return h._json(409, {"error": "Updates are unavailable in this installation."})
    try:
        app.updater.download(body.get("version"))
    except RuntimeError as exc:
        return h._json(502, {"error": str(exc)})
    return h._json(200, {"ok": True})

def _update_install(h, app, body):
    if not app.updater:
        return h._json(409, {"error": "Updates are unavailable in this installation."})
    if app.session.busy or app.session.inflight or chat_running(app.workspace):
        return h._json(409, {"error": "Wait for all runs and Agent conversations to finish."})
    if app._doc_dirty(unknown=True) or app.script.read(focused=True)["dirty"]:
        return h._json(409, {"error": "Save the project and script before updating."})
    try:
        app.updater.install(body.get("version"))
    except RuntimeError as exc:
        return h._json(409, {"error": str(exc)})
    try:
        h._json(200, {"ok": True})
    finally:
        if app.exit_for_update:
            app.exit_for_update()

def _events(h, app, q):
    since = int(q.get("since", ["0"])[0])
    epoch, nxt, evs = app.session.events(since)
    return h._json(200, {"epoch": epoch, "since": nxt, "events": evs,
                         "busy": app.session.busy, "result": app.result_mode()})

def _script_read(h, app, q):
    return h._json(200, app.script.read(focused=q.get("focus", ["0"])[0] == "1"))

def _guide(title: str):
    def route(h, app, q):
        source = (_STATIC_ROOT.parent / "manual" / "api.md").read_text(encoding="utf-8")
        return h._html(200, f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Genie {title}</title>
<link rel="stylesheet" href="/static/style.css">
<link rel="stylesheet" href="/static/guide.css">
<script type="module" src="/static/modules/guide.js"></script></head>
<body class="guide">
<header><strong>GENIE-OPTICS</strong>
<a href="/manual/">Manual</a><a href="/examples/">Examples</a></header>
<div class="guide-layout">
<aside><input type="search" placeholder="Find a topic or keyword" aria-label="Search topics">
<nav aria-label="Contents"></nav></aside>
<main><pre id="guide-source">{escape(source, quote=False)}</pre></main>
</div></body></html>""", "text/html; charset=utf-8")
    return route

def _exec(h, app, body):
    try:
        rid = app.session.submit_exec(
            body.get("code", ""), fresh=bool(body.get("fresh")),
            echo=bool(body.get("echo", True)), if_current=body.get("if_current"))
    except StaleSnapshot as exc:
        return h._json(409, {"error": str(exc)})
    return h._json(200, {"id": rid} if rid is not None else {"busy": True})

def _cancel(h, app, body):
    return h._json(200, {"canceled": app.session.cancel_inflight(
        (body or {}).get("job_ids") or None)})

def _restart(h, app, body):
    app.session.restart_worker()                  # the "restart worker" entry point
    return h._json(200, {"ok": True})

def _edit(h, app, body):
    app.session.submit_exec("genie.switch_to_edit()", echo=False)   # Edit 钮 = genie.switch_to_edit()
    return h._json(200, {"result": app.result_mode()})

def _script_save(h, app, body):
    try:                                    # text 缺省 = 落当前缓冲
        saved = app.script.save(
            body.get("text") if "text" in body else None,
            path=body.get("path") or None)
    except OSError as e:
        return h._json(500, {"error": str(e)})
    return h._json(200, {"version": app.script.version, "path": saved})

def _script_target(h, app, body):
    ver = app.script.open_as(body.get("path", ""))   # open a .py file into the buffer
    return h._json(200, {"version": ver, "path": str(app.script.path)})

def _pick(h, app, body):
    if sys.platform != "win32":
        return h._json(501, {"error": "Native file dialogs require Windows."})
    from . import dialogs
    mode = (body or {}).get("mode") or "open"
    # 起步目录：显式 initial > 当前的家（档目录；host 是它唯一住所）
    initial = (body or {}).get("initial") or app._doc_dir()
    if mode == "folder":                    # Set directory（选文件夹）
        picked = dialogs.ask_folder((body.get("title") or ""), initial)
    else:
        fn = dialogs.ask_save if mode == "save" else dialogs.ask_open
        picked = fn((body.get("title") or ""),
                    [(body.get("label") or "Genie simulation",
                      (body or {}).get("pattern") or "*.gensim")],
                    initial)
    return h._json(200, {"path": picked})

def _setdir_blocker(app) -> str | None:
    'Why the directory cannot switch right now, or ``None``.'
    if app.session is not None and app.session.busy:
        return ("worker busy — wait for the run to finish, "
                "then set the directory")
    # 未保存的模型不跟过去（它属于旧 case 的档）：先存，再换。
    return ("the document has unsaved changes — save it first "
            "(Save / Save As), then set the directory") if app._doc_dirty() else None

def _setdir(h, app, body):
    target = (body or {}).get("path") or ""
    if not target or not os.path.isdir(target):
        return h._json(400, {"error": f"not a directory: {target!r}"})
    target = os.path.abspath(str(target))
    if target == os.path.abspath(app.workspace):
        return h._json(200, {"ok": True, "root": app.workspace})
    blocker = _setdir_blocker(app)
    if blocker:
        return h._json(409, {"error": blocker})
    if app.session is not None:
        app.session.set_workspace(target)   # 唯一锚：host 与 worker 同一个目录
    app.workspace = target
    app.script = ScriptState(target)        # script.py 跟随（项目语义）
    write_host_workspace(app.state_path, target)   # 下次启动就落这儿
    return h._json(200, {"ok": True, "root": app.workspace})

def _session_new(h, app, body):
    preset = str((body or {}).get("preset") or "") or None
    try:
        sid = chat_new_session(app.workspace, preset=preset)
    except ValueError as e:                # unknown preset: say so, create nothing
        return h._json(400, {"ok": False, "error": str(e)})
    return h._json(200, {"ok": True, "session": sid})

def _session_verb(fn, *fields):
    def route(h, app, body):
        res = fn(app.workspace, *(str((body or {}).get(f) or "") for f in fields))
        return h._json(200 if res.get("ok") else 400, res)
    return route

def _discover(h, app, body):
    res = _model_discover(app, body)       # "获取可用模型" (the human's own key; never echoed)
    return h._json(200 if "models" in res else 400, res)

def _say(h, app, body):
    if not _model_view(app)["configured"] and not chat_running(app.workspace):
        return h._json(409, {
            "error": ("还差模型接入：在 Agent 面板的「设置」里填你自己的 "
                      "API key（Base URL / 模型 / API Key 三项）"),
            "code": "model"})
    # the human speaks — the host decides: new turn, or cut into a running one
    res = chat_say(app.workspace, str((body or {}).get("text") or ""))
    return h._json(200 if res.get("ok") else 400, res)

#: GET routes of both surfaces (browser + `/session/*`); `/static/*` is a prefix, not a row
_GET = {
    "/update": _update_check,
    "/": lambda h, app, q: h._static("index.html"),       # the Studio shell (static/index.html)
    "/events": _events,                                   # ring projection (single 300ms tick)
    "/auth": lambda h, app, q: h._json(200, auth.status(app)),          # login status (whoami-backed, sanitized)
    "/usage": lambda h, app, q: h._json(200, auth.usage(app)),          # month ledger + quota (gateway /api/usage)
    "/sweeps": lambda h, app, q: h._json(200, {"sweeps": _sweeps(app._doc_dir())}),   # sweep accounts (parameter_sweep_<name>/index.json)
    "/workspace": lambda h, app, q: h._json(200, {"root": app._doc_dir()}),   # the live home (the open doc's directory, else workspace); external/agent read; no GUI display
    "/model": lambda h, app, q: h._json(200, _model_view(app)),         # the user's own model access
    "/chat": lambda h, app, q: h._json(200, chat(app.workspace)),       # one conversation as files on disk (the Studio panel)
    "/script": _script_read,                              # editor backfill
    "/manual/": _guide("Manual"),
    "/examples/": _guide("Examples"),
}

#: POST routes of both surfaces
_POST = {
    "/update/download": _update_download,
    "/update/install": _update_install,
    "/auth/login": lambda h, app, body: h._json(          # the GUI login (token captured host-side)
        200, auth.login(app, str(body.get("username") or ""),
                        str(body.get("password") or ""))),
    "/auth/logout": lambda h, app, body: h._json(200, auth.logout(app)),
    "/exec": _exec,                                       # exec downstream (terminal/Run/form)
    "/cancel": _cancel,                                   # job card stop control / genie.cancel, the same entry point
    "/restart": _restart,
    "/edit": _edit,
    "/script": lambda h, app, body: h._json(200, {"version": app.script.write(body.get("text", ""))}),   # editor buffer write (memory only — the bound script.py changes only via /script/save)
    "/script/save": _script_save,                         # explicit Save / Save As
    "/script/target": _script_target,
    "/pick": _pick,
    "/setdir": _setdir,                                   # switch the working directory
    "/model": lambda h, app, body: h._json(200, _model_save(app, body)),   # save the human's own key
    "/model/discover": _discover,
    "/sessions/new": _session_new,                        # start an empty conversation
    "/sessions/preset": _session_verb(chat_set_preset, "session", "preset"),
    "/sessions/rename": _session_verb(chat_rename, "session", "title"),
    "/sessions/delete": _session_verb(chat_delete, "session"),
    "/sessions/select": _session_verb(chat_select, "session"),   # switch the panel's conversation
    "/chat/say": _say,
    "/chat/stop": lambda h, app, body: h._json(200, chat_stop(app.workspace)),   # stop after the current action
}
