"""genie.host.app — HTTP surface (browser + agent) + studio plate + session wiring.

Content routes: three URLs (``/`` / ``/manual/`` / ``/examples/``) +
``/static/*``; session routes (ring projection / exec downstream / cancel /
restart / script read-write — via session; the "restart worker" entry
point = ``POST /restart``); the agent surface = the same set of verbs
mounted under the ``/session/*`` prefix, carrying a local session token
(delivered via the studio plate); ``/gw`` belongs to ``host/gw`` (a
pure proxy). Studio plate ``~/.genie/studio.json``: 0600, only
removes its own pid, no default port — binds ``127.0.0.1:0`` and lets the
system assign; no scanning.

**No form-intent channel** (2026-11-25 站长拍，L-39 裁决)：GUI 表单直接
exec 公开动词（值插值走 static `util.py()` 字面量编码器），host 不生成
第二套 Python 行——写路径只有一条（`/exec`）。
"""
from __future__ import annotations

import json
import zipfile
import mimetypes
import os
import secrets
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from urllib.parse import parse_qs, urlparse

from . import auth, card, cred, dialogs, gw
from .campaign import campaign, say as campaign_say, start as campaign_start, \
    stop as campaign_stop, current as campaign_current, \
    sessions as campaign_sessions, new_session as campaign_new_session, \
    select as campaign_select, rename_session as campaign_rename, \
    delete_session as campaign_delete, any_running as campaign_running
from .script import ScriptState
# archive is stdlib-only (zipfile + json): the one home of the run-history
# read face — the host purity rule bans genie.core *except* archive
from genie.core import archive
from genie import paths
from genie.net.client import WORKER_TOKEN_HEADER
from genie.session import Session

__all__ = ["App", "write_plate", "read_plate", "remove_plate",
           "SESSION_TOKEN_HEADER", "DEFAULT_PLATE", "pid_alive"]

#: Local session token header for the agent surface (same-origin browser requests carry none)
SESSION_TOKEN_HEADER = "X-Genie-Session-Token"

DEFAULT_PLATE = paths.plate()          # 唯一主人 = genie/paths.py（GENIE_HOME）

#: 上一轮的工作区（唯一的"我该写到哪"= 文件夹，2026-12-01 站长拍根治）：
#: 启动时读它，读不到才退回进程 cwd；Set directory 写它。快捷方式的
#: WorkingDirectory 从此与行为无关（冻结的旧路径不再生效）。
DEFAULT_HOST_STATE = paths.host_state()

_STATIC_ROOT = Path(__file__).resolve().parent.parent / "static"


# ── studio plate ─────────────────────────────────────────────────────────

def pid_alive(pid) -> bool:
    """进程还在不在（单实例判活的唯一探针）。

    Windows 上**不能拿 `os.kill(pid, 0)` 当探针**：对没有控制台的 GUI 进程
    （`pythonw.exe`，也就是 `genie-studio.exe` 拉起的那份）它报 WinError 87
    「参数错误」，于是守卫放行、同一个 home 里起了第二扇 Studio、同一份文档
    两个写者（2026-12-01 实测）。改走 OpenProcess + WaitForSingleObject(0)：
    WAIT_TIMEOUT = 还活着，WAIT_OBJECT_0 = 已退出。
    """
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)                        # POSIX：唯一的探针姿势
        except OSError:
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


def read_plate(path) -> dict | None:
    """Read the studio plate (what agent/cli consumes); missing / bad plate → None."""
    p = str(path)
    if not os.path.exists(p):
        return None
    try:
        with open(p, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def remove_plate(path) -> None:
    """Removes the plate only if it carries its own pid (others' / bad plates are left untouched)."""
    p = str(path)
    if not os.path.exists(p):
        return
    try:
        with open(p, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return
    if isinstance(data, dict) and data.get("pid") == os.getpid():
        os.remove(p)


# ── host state: the one workspace (2026-12-01 站长拍根治) ────────────

def read_host_workspace(path):
    """The persisted workspace, or ``None`` when absent / unparsable / the
    folder is gone (a stale path must not trap the next launch)."""
    if not path or not os.path.exists(str(path)):
        return None
    try:
        with open(str(path), "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    ws = (data or {}).get("workspace") if isinstance(data, dict) else None
    return str(ws) if ws and os.path.isdir(str(ws)) else None


def write_host_workspace(path, workspace) -> None:
    """Atomic write of the one workspace value (host state, never derived
    from the process cwd again)."""
    if not path:
        return
    p = str(path)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"workspace": str(workspace)}, fh)
    os.replace(tmp, p)


def _runs_of(doc_path) -> list:
    """A document's run history (stdlib zipfile via archive; unreadable → [])."""
    try:
        return archive.read_state(doc_path)["runs"]
    except (OSError, ValueError, KeyError, zipfile.BadZipFile):
        return []


def _point_state(doc_path) -> tuple:
    """(state, job_id) of a point document: its run history's last run-kind
    entry (archive.last_run — the one definition). Unreadable → (None, None)."""
    r = archive.last_run(_runs_of(doc_path))
    return ((r.get("state"), r.get("job_id")) if r else (None, None))


def _sweeps(workspace) -> list:
    """Read the sweep accounts off disk: ``parameter_sweep_<name>/index.json``
    is a **point manifest** (axes + document names); each point's state is
    lifted from its own document (Q133 / L-100 ⑦ — one account per fact:
    the index never carries state). Read-only; never enumerates beyond
    that pattern."""
    out = []
    try:
        dirs = sorted(Path(workspace).glob("parameter_sweep_*"))
    except OSError:
        return out
    for d in dirs:
        if not d.is_dir():
            continue
        data = None
        try:
            data = json.loads((d / "index.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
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


_PLACEHOLDER = {                         # content routes still awaiting their content line
    "/manual/": "Genie Manual",
    "/examples/": "Genie Examples",
}


#: Default cloud gateway: the sole entry point in production; switching
#: gateways goes through env ``GENIE_BACKEND`` (read at the cli layer).
DEFAULT_GATEWAY = "https://genie-optics.com"


# ── App (HTTP surface + session wiring) ────────────────────────────────

# ── App (HTTP surface + session wiring) ────────────────────────────────

# ── App (HTTP surface + session wiring) ────────────────────────────────

class App:
    """All the wiring of one Studio process. Usage::

        app = App(workspace, gateway_url="https://gw.example")  # None = not connected
        app.start()                  # bind 127.0.0.1:0 → session → studio plate
        ...                          # http://127.0.0.1:{app.port}
        app.stop()                   # withdraw own plate + reap worker + stop server

    ``worker_cmd`` is a test seam (fake worker; production has only ``python -m genie.worker``).
    """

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

    # -- lifecycle ----------------------------------------------------

    def _live_instance_port(self):
        """The port of an already-running Studio, or None. **Judged by the
        plate's pid being alive**, not by dialing the port: orphaned
        WebView2/HTTP leftovers kept answering and blocked honest restarts
        (2026-11-22 实测). Single instance is deliberate — two Studios
        would write the same workspace document from two processes."""
        plate = read_plate(self.plate_path)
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

    # -- cancel callback (session → /gw, the same entry point) --------------------------

    def _doc_dir(self) -> str:
        """**这个会话往哪个目录写**（2026-12-02：正源 = session 的活档目录
        ——``档在哪，家就在哪``；扫参账、点档、编辑器 script.py、/workspace
        读面全是它的消费者）。没起 session（测试早期）= workspace。"""
        if self.session is not None:
            return self.session.home
        return self.workspace

    def _doc_dirty(self) -> bool:
        """Last cfg snapshot's ``doc.dirty``（唯一源 = worker 的 ``run.Genie._dirty``）.
        环里没有快照（刚启动 / 假 worker）= 不算脏。"""
        if self.session is None:
            return False
        try:
            _epoch, _nxt, evs = self.session.events(0)
        except Exception:                            # noqa: BLE001 — never block setdir on projection
            return False
        dirty = False
        for ev in evs:
            if ev.get("ev") == "cfg":
                dirty = bool(((ev.get("cfg") or {}).get("doc") or {})
                             .get("dirty"))
        return dirty

    def result_mode(self) -> bool:
        """Q134: result mode = a live result is bound to the open document
        (its last run succeeded and was not voided) and nothing is in
        flight. Read off the document (stdlib zipfile; the host imports no
        genie.core) — the session's rollup memory only supplies the
        in-flight half."""
        if self.session.inflight:
            return False
        return archive.binds_result(_runs_of(self.session.doc_path))

    def _cancel_via_gw(self, job_ids) -> None:
        hdrs = gw.upstream_headers(cred.load_token(path=self.cred_path))
        for jid in job_ids:
            res = gw.handle(
                "POST", f"/api/jobs/{jid}/cancel",
                {WORKER_TOKEN_HEADER: self.worker_token}, None,
                worker_token=self.worker_token, gateway_url=self.gateway_url,
                upstream_headers=hdrs)
            if res.status >= 400:
                raise RuntimeError(f"cancel {jid}: HTTP {res.status}")


class _RouteHandler(BaseHTTPRequestHandler):
    """Thin routing layer: content routes / session routes (browser) + /session (agent) + /gw."""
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
            if origin and origin != f"http://127.0.0.1:{app.port}":
                return self._json(403, {"error": "cross-origin"})
        return self._verbs(app, method, path, parsed)

    def _gw(self, app, method: str, path: str):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        res = gw.handle(method, path, self.headers, body,
                        worker_token=app.worker_token,
                        gateway_url=app.gateway_url,
                        upstream_headers=gw.upstream_headers(
                            cred.load_token(path=app.cred_path)))
        self.send_response(res.status)
        self.send_header("Content-Type", res.content_type)
        self.end_headers()
        for chunk in res.chunks:                    # streaming passthrough
            self.wfile.write(chunk)

    def _verbs(self, app, method: str, path: str, parsed):
        q = parse_qs(parsed.query)
        if method == "GET":
            if path == "/events":                   # ring projection (single 300ms tick)
                since = int(q.get("since", ["0"])[0])
                epoch, nxt, evs = app.session.events(since)
                return self._json(200, {"epoch": epoch, "since": nxt,
                                        "events": evs,
                                        "busy": app.session.busy,
                                        # Q134: result mode = the document's
                                        # binding (last run done & not voided)
                                        # while nothing is in flight — one
                                        # truth for GUI, scripts and refresh
                                        "result": app.result_mode()})
            if path == "/auth":                     # login status (whoami-backed, sanitized)
                return self._json(200, auth.status(app))
            if path == "/usage":                    # month ledger + quota (gateway /api/usage)
                return self._json(200, auth.usage(app))
            if path == "/sweeps":                   # sweep accounts (parameter_sweep_<name>/index.json)
                return self._json(200, {"sweeps": _sweeps(app._doc_dir())})
            if path == "/workspace":                # the live home (the open doc's
                return self._json(200,              # directory, else workspace) —
                    {"root": app._doc_dir()})       # external/agent read; no GUI display
            if path == "/model":                    # the user's own model access
                return self._json(200, _model_view(app))
            if path == "/sessions":                 # the rail: conversations in
                return self._json(200,              # this workspace (Q141 M4n)
                    {"sessions": campaign_sessions(app.workspace),
                     "current": campaign_current(app.workspace)})
            if path == "/campaign":                 # the agent's work as files
                return self._json(200,              # on disk (Q141 M4a: the
                    campaign(app.workspace))        # Studio panel watches it)
            if path == "/script":                   # editor backfill
                focused = q.get("focus", ["0"])[0] == "1"
                return self._json(200, app.script.read(focused=focused))
            if path == "/":                        # the Studio shell (static/index.html)
                return self._static("index.html")
            if path in _PLACEHOLDER:                # content routes not yet grown
                name = _PLACEHOLDER[path]
                return self._html(200, _page(name), "text/html; charset=utf-8")
            if path.startswith("/static/"):
                return self._static(path[len("/static/"):])
            return self._json(404, {"error": "no route"})

        body = self._read_json()
        if path == "/auth/login":                  # the GUI login (token captured host-side)
            return self._json(200, auth.login(
                app, str(body.get("username") or ""),
                str(body.get("password") or "")))
        if path == "/auth/logout":
            return self._json(200, auth.logout(app))
        if path == "/exec":                         # exec downstream (terminal/Run/form)
            rid = app.session.submit_exec(
                body.get("code", ""), fresh=bool(body.get("fresh")),
                echo=bool(body.get("echo", True)))
            return self._json(200,
                              {"id": rid} if rid is not None else {"busy": True})
        if path == "/cancel":                       # job card stop control / genie.cancel, the same entry point
            ids = (body or {}).get("job_ids") or None   # a row's ✕ passes one id (Q133)
            return self._json(200, {"canceled": card.stop(app.session, ids)})
        if path == "/restart":                      # the "restart worker" entry point
            app.session.restart_worker()
            return self._json(200, {"ok": True})
        if path == "/edit":                         # Edit 钮 = genie.switch_to_edit()
            # Q134: the same door a script uses — the worker voids the last
            # run on the document; the display follows on the next tick
            app.session.submit_exec("genie.switch_to_edit()", echo=False)
            return self._json(200, {"result": app.result_mode()})
        if path == "/script":                       # editor buffer write (memory only —
            return self._json(200,                  # no disk; Q57 2026-12-03 站长拍
                {"version": app.script.write(body.get("text", ""))})
        if path == "/script/save":                  # explicit Save / Save As
            try:                                    # text 缺省 = 落当前缓冲
                saved = app.script.save(
                    body.get("text") if "text" in body else None,
                    path=body.get("path") or None)
            except OSError as e:
                return self._json(500, {"error": str(e)})
            return self._json(200, {"version": app.script.version,
                                    "path": saved})
        if path == "/script/target":                # open a .py file into the buffer
            ver = app.script.open_as(body.get("path", ""))
            return self._json(200, {"version": ver,
                                    "path": str(app.script.path)})
        if path == "/pick":                         # native file/folder dialog (M6/L-41)
            mode = (body or {}).get("mode") or "open"
            # 起步目录：显式 initial > 当前的家（档目录；host 是它唯一住所）
            initial = (body or {}).get("initial") or app._doc_dir()
            if mode == "folder":                    # Set directory（选文件夹）
                picked = dialogs.ask_folder(
                    (body.get("title") or ""), initial)
            else:
                fn = dialogs.ask_save if mode == "save" else dialogs.ask_open
                picked = fn((body.get("title") or ""),
                            [(body.get("label") or "Genie simulation",
                              (body or {}).get("pattern") or "*.gensim")],
                            initial)
            return self._json(200, {"path": picked})
        if path == "/setdir":                       # switch the working directory
            target = (body or {}).get("path") or ""
            if not target or not os.path.isdir(target):
                return self._json(400, {"error": f"not a directory: {target!r}"})
            target = os.path.abspath(str(target))
            if target == os.path.abspath(app.workspace):
                return self._json(200, {"ok": True, "root": app.workspace})
            # 换目录 = 换 case：worker 的 cwd 跟着走（重启），所以忙时拒绝——
            # 一次运行的产物不能落在两个目录（2026-12-01 根治）。
            if app.session is not None and app.session.busy:
                return self._json(409, {"error": (
                    "worker busy — wait for the run to finish, "
                    "then set the directory")})
            # 未保存的模型不跟过去（它属于旧 case 的档）：先存，再换。
            if app._doc_dirty():
                return self._json(409, {"error": (
                    "the document has unsaved changes — save it first "
                    "(Save / Save As), then set the directory")})
            if app.session is not None:
                app.session.set_workspace(target)   # 唯一锚：host 与 worker 同一个目录
            app.workspace = target
            app.script = ScriptState(target)        # script.py 跟随（项目语义）
            write_host_workspace(app.state_path, target)   # 下次启动就落这儿
            return self._json(200, {"ok": True, "root": app.workspace})
        if path == "/model":                        # save the human's own key
            return self._json(200, _model_save(app, body))
        if path == "/model/discover":               # "获取可用模型" (the human's
            res = _model_discover(app, body)        # own key; never echoed)
            return self._json(200 if "models" in res else 400, res)
        if path == "/sessions/new":                 # start an empty conversation
            return self._json(200, {"ok": True,
                                    "session": campaign_new_session(app.workspace)})
        if path == "/sessions/rename":
            res = campaign_rename(app.workspace,
                                  str((body or {}).get("session") or ""),
                                  str((body or {}).get("title") or ""))
            return self._json(200 if res.get("ok") else 400, res)
        if path == "/sessions/delete":
            res = campaign_delete(app.workspace,
                                  str((body or {}).get("session") or ""))
            return self._json(200 if res.get("ok") else 400, res)
        if path == "/sessions/select":              # switch the panel's conversation
            res = campaign_select(app.workspace,
                                  str((body or {}).get("session") or ""))
            return self._json(200 if res.get("ok") else 400, res)
        if path in ("/campaign/start", "/campaign/say", "/campaign/inbox"):
            # 起一班要模型接入（用户自己的 key）。已在跑时的插话不拦——那时配置
            # 早就在用了；这一层挡的是"子进程起来 0.3 秒就死、面板毫无回执"的
            # 那种失败（2026-12-09 实测：装好的客户端打字像没反应）。
            if not _model_view(app)["configured"] and not campaign_running(app.workspace):
                return self._json(409, {
                    "error": ("还差模型接入：在 Agent 面板的「设置」里填你自己的 "
                              "API key（Base URL / 模型 / API Key 三项）"),
                    "code": "model"})
        if path == "/campaign/start":               # the panel's Start (Q141 M4b):
            res = campaign_start(                    # one child = `genie agent`
                app.workspace, str((body or {}).get("task") or ""),
                preset=str((body or {}).get("preset") or "explorer"))
            return self._json(200 if res.get("ok") else 409, res)
        if path == "/campaign/say":                 # the human speaks — the host
            res = campaign_say(app.workspace,        # decides new/continue/steer
                               str((body or {}).get("text") or ""))
            return self._json(200 if res.get("ok") else 400, res)
        if path == "/campaign/inbox":               # the human speaks mid-shift
            res = campaign_say(app.workspace, str((body or {}).get("text") or ""))
            return self._json(200 if res.get("ok") else 400, res)
        if path == "/campaign/stop":                # stop after the current action
            return self._json(200, campaign_stop(app.workspace))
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
    """The user's own model access, **redacted**: the key never leaves the disk.

    ``configured`` = all three fields present (file or env); ``env`` names the
    env fields overriding the file, so the dialog can say why a save looks
    ignored. ``key_mask`` is the only form the browser ever sees.
    """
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
    """Merge what the dialog sent into the model file (0600; one writer).

    An empty field keeps what is there — the dialog shows the key only masked,
    so it cannot round-trip a value; it sends what the human retyped. The file
    is merged from disk (not ``load_model``): env vars are dev-only and must
    not be baked in by a save.
    """
    cfg = cred.load_model_file(path=app.model_path)
    for field in ("base_url", "model", "api_key"):
        value = str((body or {}).get(field) or "").strip()
        if value:
            cfg[field] = value
    if cfg:
        cred.save_model(cfg, path=app.model_path)
    return _model_view(app)


def _model_discover(app, body) -> dict:
    """``GET {base_url}/models`` — the "获取可用模型" button (DSH: discoverModels).

    The draft fields win (the human may be typing a key for the first time);
    otherwise the stored ones are used. The key goes into one Authorization
    header and nowhere else: not into the reply, not into a log line.
    """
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
    rows = payload.get("data") if isinstance(payload, dict) else None
    if rows is None and isinstance(payload, dict):
        rows = payload.get("models")
    ids = []
    for row in rows or []:
        if isinstance(row, dict):
            name = str(row.get("id") or row.get("name") or "").strip()
        else:
            name = str(row or "").strip()
        if name:
            ids.append(name)
    return {"models": sorted(set(ids)), "base_url": base}


def _page(name: str) -> str:
    return (f"<!doctype html><html><head><meta charset='utf-8'>"
            f"<title>{name}</title></head><body><h1>{name}</h1>"
            f"<p>The GUI shell arrives with static/.</p></body></html>")
