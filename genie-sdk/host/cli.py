'genie.host.cli — the ``genie`` command line (the six verbs).'
from __future__ import annotations

import getpass
import json
import os
import sys
import threading

from .. import paths
from . import cred, logfile
from .app import DEFAULT_GATEWAY, DEFAULT_HOST_STATE, DEFAULT_PLATE, App

__all__ = ["main", "studio_main", "VERBS"]

VERBS = ("login", "logout", "connect", "studio", "mcp", "agent")

HELP = """\
usage: genie <verb> [options]

  studio              start GENIE Studio (bare `genie` = `genie studio`)
                        --port N    fixed port (default: system-assigned)
                        --browser   use browser mode (default outside Windows)
  login <token>       store the cloud token
  logout              clear the cloud token
  connect             print the running Studio's base URL + session token (JSON)
  mcp                 stdio MCP server: lets an AI agent operate the running Studio
                        --url / --token   override the studio plate (~/.genie/studio.json)
  mcp --print-config  print the MCP config to add to your agent, then exit (no server;
                        command = this install's absolute genie.exe path, so it works
                        even when `genie` is not on the agent's PATH)
  agent ["<message>"]  send a message to the Studio agent and run one turn, in this
                        case directory (no message = answer what is already waiting)
                        --case DIR        case directory (default: current directory)
                        --session ID      which conversation (default: <case>/agent/current.json)
                        --preset NAME     which preset answers (default: the conversation's own)
                        --model NAME / --base-url URL   override ~/.genie/model.json
"""

def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ("--help", "-h", "help"):
        print(HELP, end="")
        return 0
    verb = argv[0] if argv else "studio"          # bare genie is the same as studio
    rest = argv[1:]
    if verb == "login":
        return _login(rest)
    if verb == "logout":
        return _logout()
    if verb == "connect":
        return _connect()
    if verb == "studio":
        return _studio(rest)
    if verb == "mcp":
        return _mcp(rest)
    if verb == "agent":
        return _agent(rest)
    print(f"unknown verb {verb!r} (available: {' / '.join(VERBS)})")
    return 2

def studio_main(argv=None) -> int:
    'GUI 入口（`genie-studio.exe`，安装为 Windows 子系统 → 双击无控制台）。'
    argv = list(sys.argv[1:] if argv is None else argv)
    logfile.redirect_std_streams(paths.studio_log())
    return main(["studio"] + argv)

def _login(rest) -> int:
    token = rest[0] if rest else getpass.getpass("cloud token: ")
    if not token:
        print("empty token; not logged in")
        return 1
    cred.save_token(token)                        # store writes go only through cred (single write function)
    print(f"logged in (credentials written to {cred.DEFAULT_PATH}, 0600)")
    return 0

def _logout() -> int:
    cred.clear()
    print("logged out (cloud credentials cleared)")
    return 0

def _connect() -> int:
    data = paths.read_plate(DEFAULT_PLATE)
    if not data:
        print("session: false (unreachable — start `genie studio` first)")
        return 1
    print(json.dumps({"base_url": f"http://127.0.0.1:{data['port']}",
                      "token": data["token"]}))
    return 0

def _version_text() -> str:
    import genie
    root = os.path.dirname(os.path.dirname(os.path.abspath(genie.__file__)))
    kind = "editable" if os.path.isdir(os.path.join(root, ".git")) else "wheel"
    return f"{genie.__version__} · {kind}"

def _studio_args(rest):
    port, native, i = 0, sys.platform == "win32", 0
    while i < len(rest):
        a = rest[i]
        if a == "--port" and i + 1 < len(rest) and rest[i + 1].isdigit():
            port, i = int(rest[i + 1]), i + 2
        elif a == "--browser":
            native, i = False, i + 1
        elif a != "--debug":                       # devtools (F12) in the window
            return None
        else:
            i += 1
    return port, native

def _native_window(studio, url: str):
    try:
        import webview                             # pywebview (WebView2 shell)
        from webview.menu import Menu, MenuAction
    except ImportError:
        print("pywebview not installed — falling back to the browser "
              "(pip install pywebview for the native window)")
        return None
    import ctypes
    u32 = ctypes.windll.user32
    try:
        scale = u32.GetDpiForSystem() / 96.0
    except Exception:                              # noqa: BLE001 — pre-1607 fallback
        scale = 1.0
    sw = u32.GetSystemMetrics(0) / scale
    sh = u32.GetSystemMetrics(1) / scale

    def _reload(window):
        try:
            window.evaluate_js("location.reload()")
        except Exception:                          # noqa: BLE001 — window gone
            pass

    menu = Menu("View", [
        MenuAction("Reload page", _reload),
    ])
    win = webview.create_window(
        "GENIE-OPTICS Studio", url,
        width=int(min(1440, sw * 0.92)),
        height=int(min(900, sh * 0.92)),
        menu=[menu])                               # pywebview 6: a list, not one Menu
    closing_ok = {"v": False}

    def _on_closing():
        if closing_ok["v"]:
            return True
        from .chat import any_running
        try:
            busy = bool(any_running(studio.workspace))
        except Exception:                          # noqa: BLE001 — never block close on a bug
            busy = False
        if not busy:
            return True
        try:
            ok = win.create_confirmation_dialog(
                "会话还在跑",
                "Agent 这一轮还没结束。关闭窗口会中断它；"
                "已经做完的动作都落在盘上，重开后可以接着跑。\n\n要关闭吗？")
        except Exception:                          # noqa: BLE001 — dialog unavailable
            return True
        if ok:
            closing_ok["v"] = True
        return bool(ok)

    win.events.closing += _on_closing
    return win

def _run_window(win, debug: bool) -> None:
    import webview
    # 窗口/任务栏图标 = 品牌 favicon（部署产物，母版在 20-market/brand）；
    # pywebview 6 的 icon 在 start() 上（winforms 后端生效），不在 create_window。
    icon = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                        "static", "brand", "favicon.ico")
    webview.start(debug=debug,
                  icon=icon if os.path.isfile(icon) else None)

def _studio(rest) -> int:
    picked = _studio_args(rest)
    if picked is None:
        print("usage: genie studio [--port N] [--browser] [--debug]")
        return 2
    port, native = picked
    gw = os.environ.get("GENIE_BACKEND") or DEFAULT_GATEWAY
    studio = App(os.getcwd(), port=port, gateway_url=gw,
                 state_path=DEFAULT_HOST_STATE)
    try:
        studio.start()                             # single-instance guard lives here
    except RuntimeError as e:                      # already running → that window
        _focus_studio_window((paths.read_plate(studio.plate_path) or {}).get("pid"))
        print(str(e))
        return 0
    url = f"http://127.0.0.1:{studio.port}"
    win = _native_window(studio, url) if native else None
    print(f"Genie Studio: {url}"
          f" (genie {_version_text()}; workspace: {studio.workspace};"
          f" plate: {studio.plate_path}"
          + ("" if win is not None else "; Ctrl+C to stop") + ")")
    try:
        if win is None:
            threading.Event().wait()               # browser mode: block to keep serving
        else:
            _run_window(win, "--debug" in rest)
    except KeyboardInterrupt:
        pass
    finally:
        studio.stop()
    return 0

def _focus_studio_window(pid) -> bool:
    if os.name != "nt" or not pid:
        return False
    import ctypes
    from ctypes import wintypes

    u32 = ctypes.windll.user32
    found = []
    proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, _param):
        owner = wintypes.DWORD()
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == int(pid) and u32.IsWindowVisible(hwnd):
            found.append(hwnd)
        return True

    try:
        u32.EnumWindows(proc(_cb), 0)
    except OSError:
        return False
    if not found:
        return False
    hwnd = found[0]
    u32.ShowWindow(hwnd, 9)                        # SW_RESTORE（最小化过也拉回来）
    u32.SetForegroundWindow(hwnd)
    return True

def _mcp(rest) -> int:
    from ..agent.mcp import main as agent_main
    return agent_main(rest)

_AGENT_OPTS = {"--case": "case", "--session": "session", "--preset": "preset",
               "--model": "model", "--base-url": "base_url"}

def _agent(rest) -> int:
    opts, message = {}, None
    usage = ("usage: genie agent [\"<message>\"] [--case DIR] [--session ID] "
             "[--preset NAME] [--model NAME] [--base-url URL]")
    i = 0
    while i < len(rest):
        a = rest[i]
        if a in _AGENT_OPTS:
            if i + 1 >= len(rest):
                print(usage)
                return 2
            opts[_AGENT_OPTS[a]] = rest[i + 1]
            i += 2
        elif a.startswith("-"):
            print(usage)
            return 2
        elif message is None:
            message = a
            i += 1
        else:
            print(usage + "  (the message is one argument; quote it)")
            return 2
    from .chat import accept, current as _current, new_session as _new, set_preset
    case, session, preset = opts.get("case", "."), opts.get("session"), opts.get("preset")
    if preset is not None:                # which instructions this conversation answers with
        session = session or _current(case) or _new(case)
        res = set_preset(case, session, preset)
        if not res.get("ok"):
            print(f"genie agent: {res['error']}")
            return 2
    if message is not None:               # the CLI writes the human's row, like the host
        session = session or _current(case) or _new(case)
        res = accept(case, session, message)
        if not res.get("ok"):
            print(f"genie agent: {res['error']}")
            return 2
    elif session is None:
        session = _current(case)
        if session is None:
            print("genie agent: no conversation — pass a message "
                  "(genie agent \"<message>\")")
            return 2
    cfg = cred.load_model()
    cfg.update({k: opts[k] for k in ("model", "base_url") if opts.get(k)})
    from ..agent.runner import main as run_agent
    return run_agent(case, session=session, model_cfg=cfg)
