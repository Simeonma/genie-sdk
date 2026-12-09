"""genie.agent.mcp — the stdio MCP server (Q6.6): five tools over Studio.

Entry point is the CLI verb ``genie mcp`` (Q6.9), never a second script
name. The server speaks MCP on stdio; the tools are the five verbs from
``genie.agent`` (thin wrappers over the same host endpoints the browser
uses — no second execution face, Q3.1).

An agent runtime is wired in with ``client_config()`` (one line of JSON,
one owner — Q140): ``genie mcp --print-config`` prints it, Studio's Agent
dialog shows it, ``SKILL.md`` documents its shape. ``command`` is the
**absolute path** of this install's ``genie`` executable (站长拍 A,
2026-12-08): an agent runtime resolves ``command`` on *its own* PATH, and a
bare ``genie`` is not on PATH unless Python was installed with "Add to
PATH" (L-113, measured) — a path works everywhere.

``GENIE_STUDIO_URL`` (+ ``GENIE_STUDIO_TOKEN``) overrides the studio plate;
otherwise the adapter follows ``~/.genie/studio.json`` (Q3.2).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import sysconfig

from . import ENV_TOKEN, ENV_URL
from . import connect as _connect
from . import edit_script as _edit_script
from . import read_script as _read_script
from . import run_script as _run_script
from . import save_script as _save_script
from . import run_code as _run_code

__all__ = ["build", "main", "INSTRUCTIONS", "client_config",
           "client_config_text", "genie_command", "MANUAL"]

#: The manual, as a path inside the installed package (``genie/manual/api.md``).
MANUAL = "genie/manual/api.md"


def _script_dirs() -> tuple[str, ...]:
    """Where pip puts console scripts for the running interpreter — asked of
    ``sysconfig``, not guessed: the default scheme (a venv → its ``Scripts`` /
    ``bin``; a system Python → ``<python dir>\\Scripts``) and then the *user*
    scheme (``pip install --user`` lands in ``%APPDATA%\\Python\\Python3xx\\Scripts``
    — the case a non-admin install into a protected Python falls back to)."""
    dirs: list[str] = []
    for scheme in (sysconfig.get_default_scheme(), f"{os.name}_user"):
        try:
            d = sysconfig.get_path("scripts", scheme)
        except KeyError:                      # user scheme absent (user site disabled)
            continue
        if d and d not in dirs:
            dirs.append(d)
    return tuple(dirs)


def genie_command() -> str:
    """This install's ``genie`` executable, absolute (Q140 / L-113).

    Resolved for the interpreter that is running ``genie mcp`` (CLI) or
    ``genie studio`` (the host serving the GUI), so dev venv and user-side
    install each name their own. Nothing found → the bare name, i.e.
    whatever the agent's PATH gives (the pre-L-113 behaviour)."""
    names = ("genie.exe", "genie") if os.name == "nt" else ("genie",)
    for d in _script_dirs():
        for n in names:
            p = os.path.join(d, n)
            if os.path.isfile(p):
                return p
    return "genie"


def client_config() -> dict:
    """What an agent runtime needs in its MCP config to drive this Studio
    (Q140). The one owner of that text: the CLI prints it, the host serves
    it to the GUI, ``SKILL.md`` documents the shape."""
    return {"mcpServers": {"genie": {"command": genie_command(),
                                     "args": ["mcp"]}}}


def client_config_text() -> str:
    """``client_config()`` as the one line a config file takes (``genie mcp
    --print-config``; same bytes from every door on a given install)."""
    return json.dumps(client_config())


#: Handed to the agent at handshake: how to connect, when to use which verb,
#: where the knowledge lives. Deliberately no API list / field names (Q6.5:
#: the manual is the single source; this text only routes).
INSTRUCTIONS = f"""\\
GENIE Studio is a local photonic-FDTD workbench. You drive the same script
and the same terminal the human sees in the browser — not a copy.

Connection: the human runs `genie studio` first; it writes the studio plate
(`~/.genie/studio.json`). If a tool reports "no Studio session", ask the
human to start Studio; do not invent a port.

Tools and when to use them:
- `read_script()` — the editor buffer as the human sees it (text, bound path,
  dirty flag). Read it before `edit_script`: that replace is wholesale, so
  it is the only way to keep what was there.
- `edit_script(text)` — replace the editor buffer wholesale. Use it to author
  or rewrite a model. The browser editor shows your text. Buffer only — the
  bound `script.py` on disk changes only via `save_script`. The `genie` object
  is already in the session: never `import genie` in a script (it shadows the
  session object and the run fails).
- `save_script(path=None)` — explicit save: buffer → the bound `script.py`
  (path given = save-as). Call it whenever the script should survive a host
  restart / be the record of the case.
- `run_script()` — run the current buffer with Run semantics: a
  fresh namespace, the model rebuilt from the script. Use it after editing.
- `run_code(code)` — run one snippet in the terminal's namespace. Use it to
  poke at the live model or read a value without touching the script.

Every call blocks until the run reaches its terminal state and returns the
tail of the terminal output. While a run is in progress any further write is
rejected as busy (the call returns `busy: true`); reads are not.

Read the API: the single source of truth is the manual at `{MANUAL}`,
installed with the package. First step in any session: `run_code("dir(genie)")`
to see the public surface, then `run_code("help(genie.<verb>)")` for one
signature.
"""


def build(server_factory=None):
    """Wire the five verbs onto an MCP server (``server_factory`` is a test seam)."""
    if server_factory is None:
        from mcp.server.mcpserver import MCPServer       # lazy: verbs work without mcp
        server_factory = MCPServer
    server = server_factory("genie", instructions=INSTRUCTIONS)

    @server.tool(name="read_script")
    def read_script() -> str:
        """Read the editor buffer (text, path, dirty, version) — read before edit_script."""
        return _as_text(_read_script())

    @server.tool(name="edit_script")
    def edit_script(text: str) -> str:
        """Replace the editor buffer wholesale with `text` (read_script first; disk untouched)."""
        return _as_text(_edit_script(text))

    @server.tool(name="save_script")
    def save_script(path: str | None = None) -> str:
        """Save the buffer to the bound script.py (path = save-as; binding follows)."""
        return _as_text(_save_script(path))

    @server.tool(name="run_script")
    def run_script() -> str:
        """Run the current editor buffer (Run = fresh namespace, model rebuilt)."""
        return _as_text(_run_script())

    @server.tool(name="run_code")
    def run_code(code: str) -> str:
        """Run one snippet in the terminal's namespace (the model survives)."""
        return _as_text(_run_code(code))

    return server


def _as_text(result: dict) -> str:
    return json.dumps(result, ensure_ascii=False)


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    ap = argparse.ArgumentParser(
        prog="genie mcp",
        description="stdio MCP server exposing Studio's five verbs "
                    "(read_script / edit_script / save_script / run_script / run_code)")
    ap.add_argument("--url", help="Studio base URL (overrides the studio plate)")
    ap.add_argument("--token", help="local session token (with --url)")
    ap.add_argument("--print-config", action="store_true",
                    help="print the MCP config for your agent runtime and exit "
                         "(command = this install's absolute genie path; "
                         "no server is started; Studio need not be running)")
    args = ap.parse_args(argv)
    if args.print_config:
        print(client_config_text())
        return 0
    if args.url:
        os.environ[ENV_URL] = args.url
    if args.token:
        os.environ[ENV_TOKEN] = args.token

    status = _connect()
    if not status.get("session"):
        # stdout belongs to MCP once the server starts; a missing Studio is
        # reported to the human on stderr and the server still starts (the
        # human may start Studio later; every tool then re-reads the plate).
        print(f"genie mcp: {status.get('error')}", file=sys.stderr)
    else:
        print(f"genie mcp: Studio {status.get('base_url')} "
              f"(workspace {status.get('workspace')})", file=sys.stderr)
    build().run("stdio")
    return 0


if __name__ == "__main__":          # pragma: no cover — the entry is `genie mcp`
    sys.exit(main())
