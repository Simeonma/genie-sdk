"""genie.host.cli — the ``genie`` command line (the five verbs).

Everything is "parse + call the host + print", **zero domain logic**; the
three bans (locked by tests): no model access (no importing core / worker),
no direct gateway dialing (no importing net — dialing belongs to host/gw,
cli needs not even the vocabulary), no credential-file writes (writing the
store goes only through ``host/cred`` functions). Bare ``genie`` is the
same as ``genie studio``.
"""
from __future__ import annotations

import getpass
import json
import os
import sys
import threading
from pathlib import Path

from .. import paths
from . import cred, logfile
from .app import (DEFAULT_GATEWAY, DEFAULT_HOST_STATE, DEFAULT_PLATE, App,
                  read_plate)

__all__ = ["main", "studio_main", "VERBS"]

VERBS = ("login", "logout", "connect", "studio", "mcp", "agent")

#: `genie --help` (Q140) and the agent verb (Q141 M2).
HELP = """\
usage: genie <verb> [options]

  studio              start GENIE Studio (bare `genie` = `genie studio`)
                        --port N    fixed port (default: system-assigned)
                        --browser   serve in a browser tab instead of the native window
  login <token>       store the cloud token
  logout              clear the cloud token
  connect             print the running Studio's base URL + session token (JSON)
  mcp                 stdio MCP server: lets an AI agent operate the running Studio
                        --url / --token   override the studio plate (~/.genie/studio.json)
  mcp --print-config  print the MCP config to add to your agent, then exit (no server;
                        command = this install's absolute genie.exe path, so it works
                        even when `genie` is not on the agent's PATH)
  agent "<task>"      run the GENIE agent on a task, in this case directory
                        --case DIR        case directory (default: current directory)
                        --preset NAME     first shift's preset (default: explorer)
                        --max-shifts N    stop after N shifts (resume by running again)
                        --session ID      which conversation (default: <case>/agent/current.json)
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
    """GUI 入口（`genie-studio.exe`，安装为 Windows 子系统 → 双击无控制台）。

    桌面快捷方式走这条：Studio 是窗口不是终端，`_studio` 的 print 在无控制台
    进程里没有去处（pythonw 下 `sys.stdout` 是 None），一律接进
    `paths.studio_log()`——启动信息与失败原因都还查得到。
    """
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
    """Report connection info (report whenever the studio plate is present; no dial-out verification — the caller tests real connectivity)."""
    data = read_plate(DEFAULT_PLATE)
    if not data:
        print("session: false (unreachable — start `genie studio` first)")
        return 1
    print(json.dumps({"base_url": f"http://127.0.0.1:{data['port']}",
                      "token": data["token"]}))
    return 0


def _version_text() -> str:
    """自报身份（2026-12-01）：`版本 · editable/wheel` —— 同机两套视角时
    一眼看出这个窗口跑的是哪棵树（editable = 源码树，wheel = 装好的包）。"""
    import genie
    root = os.path.dirname(os.path.dirname(os.path.abspath(genie.__file__)))
    kind = "editable" if os.path.isdir(os.path.join(root, ".git")) else "wheel"
    return f"{genie.__version__} · {kind}"


def _studio(rest) -> int:
    """Studio = a **native window** (pywebview / WebView2) by default
    (2026-11-22, 站长拍 A): same static GUI, no address bar. ``--browser``
    keeps the old server-in-a-browser mode (dev self-test: static edits
    need a page refresh only); no pywebview installed → loud fallback."""
    port = 0                                      # no default port: system-assigned
    use_webview = True
    i = 0
    while i < len(rest):
        a = rest[i]
        if a == "--port" and i + 1 < len(rest) and rest[i + 1].isdigit():
            port = int(rest[i + 1])
            i += 2
        elif a == "--browser":
            use_webview = False
            i += 1
        elif a == "--debug":                       # devtools (F12) in the window
            i += 1
        else:
            print("usage: genie studio [--port N] [--browser] [--debug]")
            return 2
    gw = os.environ.get("GENIE_BACKEND") or DEFAULT_GATEWAY
    studio = App(os.getcwd(), port=port, gateway_url=gw,
                 state_path=DEFAULT_HOST_STATE)
    try:
        studio.start()                             # single-instance guard lives here
    except RuntimeError as e:                      # already running → that window
        _focus_studio_window((read_plate(studio.plate_path) or {}).get("pid"))
        print(str(e))
        return 0
    url = f"http://127.0.0.1:{studio.port}"

    win = None
    debug = "--debug" in rest
    if use_webview:
        try:
            import webview                     # pywebview (WebView2 shell)
            from webview.menu import Menu, MenuAction
        except ImportError:
            print("pywebview not installed — falling back to the browser "
                  "(pip install pywebview for the native window)")
        else:
            # 尺寸按 **CSS 像素**给（WebView2 会按系统 DPI 再放大）：150% 缩放下
            # 1440×900 会变成 2160 物理宽、越界出屏（2026-11-22 实测）。
            import ctypes
            u32 = ctypes.windll.user32
            try:
                scale = u32.GetDpiForSystem() / 96.0
            except Exception:                  # noqa: BLE001 — pre-1607 fallback
                scale = 1.0
            sw = u32.GetSystemMetrics(0) / scale
            sh = u32.GetSystemMetrics(1) / scale

            def _reload(window):
                """窗口内刷新（调试静态文件用）：重载当前 URL。"""
                try:
                    window.evaluate_js("location.reload()")
                except Exception:              # noqa: BLE001 — window gone
                    pass

            menu = Menu("View", [
                MenuAction("Reload page", _reload),
            ])
            win = webview.create_window(
                "GENIE-OPTICS Studio", url,
                width=int(min(1440, sw * 0.92)),
                height=int(min(900, sh * 0.92)),
                menu=[menu])               # pywebview 6: a list, not one Menu

            # 会话在跑时关窗口会中断它（进程退出 = 引擎停）——先问一句
            # （站长 2026-12-09 拍 A）。confirm 只问一次，确认后不再拦。
            closing_ok = {"v": False}

            def _on_closing():
                if closing_ok["v"]:
                    return True
                from .campaign import any_running
                try:
                    busy = bool(any_running(studio.workspace))
                except Exception:            # noqa: BLE001 — never block close on a bug
                    busy = False
                if not busy:
                    return True
                try:
                    ok = win.create_confirmation_dialog(
                        "会话还在跑",
                        "Agent 这一轮还没结束。关闭窗口会中断它；"
                        "已经做完的动作都落在盘上，重开后可以接着跑。\n\n要关闭吗？")
                except Exception:            # noqa: BLE001 — dialog unavailable
                    return True
                if ok:
                    closing_ok["v"] = True
                return bool(ok)

            win.events.closing += _on_closing
    print(f"Genie Studio: {url}"
          f" (genie {_version_text()}; workspace: {studio.workspace};"
          f" plate: {studio.plate_path}"
          + ("" if win is not None else "; Ctrl+C to stop") + ")")
    try:
        if win is not None:
            # 窗口/任务栏图标 = 品牌 favicon（部署产物，母版在 20-market/brand）；
            # pywebview 6 的 icon 在 start() 上（winforms 后端生效），不在 create_window。
            icon = os.path.join(os.path.dirname(os.path.dirname(__file__)),
                                "static", "brand", "favicon.ico")
            webview.start(debug=debug,
                          icon=icon if os.path.isfile(icon) else None)
        else:
            threading.Event().wait()           # browser mode: block to keep serving
    except KeyboardInterrupt:
        pass
    finally:
        studio.stop()
    return 0


def _focus_studio_window(pid) -> bool:
    """把**那扇已经开着的** Studio 窗口提到前面（双击快捷方式时的期望）。

    单实例守卫只报错退出；桌面入口没有控制台，光报错 = 双击没反应。按门牌里的
    pid 找它的顶层窗口（标题会撞：dev 与用户侧两扇窗同名），SW_RESTORE +
    SetForegroundWindow。非 Windows / 没有该 pid 的窗口 → 静默返回 False。
    """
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
    """Agent adapter (Q6.6): hand off to ``genie.agent`` on stdio.

    Imported lazily and on purpose — the adapter is Studio's *client*, not
    part of the host; a plain Studio run never loads it. Locked by a test:
    importing this module must not import ``genie.agent``.
    """
    from ..agent.mcp import main as agent_main
    return agent_main(rest)


def _agent(rest) -> int:
    """``genie agent "<task>"`` — the shift machine (Q141 M2).

    Parse + read the model config + hand off; the loop itself lives in
    ``genie.agent.runner`` (imported lazily, same reason as ``mcp``).
    """
    case, task, first, cap, session = ".", None, "explorer", None, None
    over: dict[str, str] = {}
    usage = ("usage: genie agent \"<task>\" [--case DIR] [--preset NAME] "
             "[--max-shifts N] [--model NAME] [--base-url URL]")
    i = 0
    while i < len(rest):
        a = rest[i]
        if a in ("--case", "--preset", "--max-shifts", "--model", "--base-url",
                 "--session"):
            if i + 1 >= len(rest):
                print(usage)
                return 2
            v = rest[i + 1]
            i += 2
            if a == "--case":
                case = v
            elif a == "--preset":
                first = v
            elif a == "--session":
                session = v
            elif a == "--max-shifts":
                try:
                    cap = int(v)
                except ValueError:
                    print(usage)
                    return 2
            else:
                over["model" if a == "--model" else "base_url"] = v
        elif a.startswith("-"):
            print(usage)
            return 2
        elif task is None:
            task = a
            i += 1
        else:
            print(usage + "  (the task is one argument; quote it)")
            return 2
    if task is None:
        from .campaign import current as _current, sessions as _sessions
        sid = session or _current(case)
        if sid is None:
            print("genie agent: no conversation — pass a task "
                  "(genie agent \"<task>\")")
            return 2
        from pathlib import Path as _Path
        d = _Path(case) / "agent" / "sessions" / sid
        if not (d / "task.md").is_file() and not (d / "inbox.md").is_file():
            print("genie agent: nothing to do — this conversation has no task "
                  "and no new message")
            return 2
    cfg = cred.load_model()
    cfg.update({k: v for k, v in over.items() if v})
    from ..agent.runner import main as run_agent
    return run_agent(case, task=task, model_cfg=cfg, first_preset=first,
                     max_shifts=cap, session=session)
