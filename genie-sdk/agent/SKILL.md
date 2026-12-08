# GENIE Studio — agent skill

You drive a **local photonic-FDTD workbench**. Studio (the browser app the
human has open) is the one execution surface: your edits land in the same
editor buffer, your runs land in the same terminal. There is no second model.

## Connecting

The human starts Studio:

```
genie studio
```

It writes a *studio plate* — `~/.genie/studio.json` (pid + port + local
session token). The adapter reads that plate; there is no default port and
you must not scan ports.

- Plate missing / stale → the tools answer `no Studio session`. Ask the human
  to run `genie studio` (or to restart it). Do not invent a URL.
- Explicit override: `GENIE_STUDIO_URL` (+ `GENIE_STUDIO_TOKEN`), or
  `genie mcp --url http://127.0.0.1:<port> --token <token>`.
- Sanity check from a shell: `genie connect` prints
  `{"base_url": ..., "token": ...}` when the session is up.

Wire the MCP server into the agent runtime (stdio):

```json
{"mcpServers": {"genie": {"command": "<absolute path to genie.exe>", "args": ["mcp"]}}}
```

`command` is **this install's absolute path**, not a bare `genie` — the
agent runtime resolves it on its own PATH, where `genie` may not be. Do not
retype the line; take the exact one from `genie mcp --print-config` (prints
it and exits) or from Studio's **Agent** button (shows it with a copy
button). Both name the same executable.

## The five tools — and when to use which

| tool | what it does | use it when |
|---|---|---|
| `read_script()` | the editor buffer as the human sees it (text, bound path, dirty flag) | **before every `edit_script`** — that replace is wholesale, this is the only way to keep what was there |
| `edit_script(text)` | replaces the editor buffer wholesale (memory; disk untouched) | authoring or rewriting a model; the human sees your text in the editor |
| `save_script(path=None)` | explicit save: buffer → the bound `script.py` (path = save-as) | the script should survive a host restart, or be the case's record |
| `run_script()` | runs the buffer with **Run** semantics: fresh namespace, model rebuilt from the script | after `edit_script`, to make the model real |
| `run_code(code)` | runs one snippet in the terminal's namespace; the model survives | probing the live model, reading a value, small edits |

Rules that bite:

- Every call **blocks to the terminal state** and returns the tail of the
  terminal output. A failing run comes back `ok: false` with the error text.
- One write at a time: while a run is in progress, another write answers
  `busy: true` and is not queued. Reads never block. Wait, then retry once.
- The script is not the model. Editing the script changes nothing until
  `run_script`; model changes (via `run_code`) do not rewrite the script.
  Drift between the two is expected and accepted.
- The buffer is not the file. `edit_script` alone leaves nothing on disk;
  only `save_script` writes `script.py`. Running is not saving.
- `genie` is already in the session (script and terminal). Never write
  `import genie` in a script: it shadows the session object and the run fails.

## Where the knowledge lives

The manual (`genie/manual/api.md` in the installed package, next to the
adapter) is the single source of truth for the `genie` API — its
collections, solvers, verbs, and field semantics. Read that file before
authoring. Do not memorise API from this file; this file only routes.

For live probing:

- `run_code("dir(genie)")` — the public surface, names only.
- `run_code("help(genie.run_fdtd)")` — one verb's signature and docstring.

A typical first session: `run_code("dir(genie)")` → `edit_script(...)` →
`run_script()` → read the terminal output.
