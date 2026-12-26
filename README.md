# GENIE SDK

Build photonic FDTD simulations in Python: scriptable modeling → one-click
submission to cloud GPUs → results saved into a portable `.gensim`
document → custom analysis recipes (post-processing) travel with it.

## Install

Requires Python ≥ 3.10.

One download, one install. Each release ships a single zip that contains one
wheel (the wire-format protocol `genie_protocol` is inside it — there is no
second package):

- Windows: unzip, double-click `install.bat`
- macOS / Linux: unzip, `bash install.sh`

Both scripts run `pip install genie_sdk-<ver>-py3-none-any.whl` against the
Tsinghua PyPI mirror. Prefer plain pip:

```
pip install genie_sdk-<ver>-py3-none-any.whl
```

Upgrading from an older release that also installed `genie-protocol`? Remove
both first — the SDK now carries the protocol and refuses to import when two
copies are present:

```
pip uninstall -y genie-sdk genie-protocol
```

From a source checkout (the tree ships `protocol/` next to the SDK sources;
`pyproject.toml` maps both roots into the same wheel):

```
pip install .
```

## Update from Studio

Studio checks for updates in the background. Choose **Update to …** in
the top bar or on the sign-in screen, then **Update and restart**. Save
your Python script and let simulations and Agent conversations finish
first. Studio verifies the download, saves your project and restarts in
the same Python environment. Reopen the saved project to continue.
Python variables in memory are cleared on restart.

Updates use the default Genie service and the release checksum on GitHub.
Source checkouts and custom gateways do not offer this button. If your
installed version predates the button, use the installer above once.

## Connect to the cloud

GENIE simulations run on a cloud GPU cluster; the service endpoint is
`https://genie-optics.com`. You need a service token (request one from
your administrator). Log in once — credentials are written only to the
local `~/.genie/credentials.json` (permission 0600) and are never
uploaded anywhere:

```
genie login <your-token>
```

- Switch gateway: set the environment variable
  `GENIE_BACKEND=https://…` before launching (the default is the
  endpoint above);
- Revoke credentials: `genie logout`.

## Launch Studio

```
genie studio
```

On Windows, Studio opens a native window. Use `--browser` for browser mode.
On macOS and Linux, Studio uses browser mode by default.
In browser mode, open the printed address (`http://127.0.0.1:<port>`)
and press `Ctrl+C` in the terminal to stop Studio. To pick a fixed port use
`genie studio --port 8777` (by default the system assigns one).

Native file and folder pickers require Windows. On macOS and Linux,
use `genie.open("model.gensim")` and `genie.save("model.gensim")` in the script editor.

Minimal script (paste into the editor and run). Solvers are declared on
demand — there is no default (`genie.fdtd` exists only after
`add_solver`):

```python
genie.add_solver(name="fdtd", type="fdtd")
genie.set("fdtd", center=(0.0, 0.0, 0.0), size=(2e-6, 2e-6, 2e-6),
                total_time=60e-15, dx=40e-9)

genie.add_material(name="Au", type="library", library="Au")
genie.set("material.Au", band=(400e-9, 1000e-9), tolerance=0.01)
genie.fit_material("Au")                    # explicit fit (lazy on run too)

genie.add_geometry(name="wg", type="box")
genie.set("geometry.wg", material="Au",
                center=(0.0, 0.0, 0.0), size=(1e-6, 1e-6, 1e-6))

genie.fdtd.add_source(name="src", type="plane_wave")
genie.set("fdtd.src", freq_center=300e12, freq_bw=60e12)
genie.fdtd.add_monitor(name="tr", type="freq")
genie.set("fdtd.tr", field="Ex",
                freq_center=300e12, freq_bw=120e12, freq_n=200)

genie.run_fdtd()          # run; the result is saved back into the local .gensim
r = genie.get("fdtd.tr", "result")    # the monitor's whole result object
ex = genie.get("fdtd.tr", "Ex")       # one result field array (same address)
```

## Parameter sweeps

```python
genie.add_sweep(name="grid")
genie.set("sweep.grid", parameters={"L": [2e-6, 3e-6, 4e-6]})
sw = genie.run_sweep("grid")     # blocks until the whole batch finishes
sw.get("tr")                     # one Dataset: sweep axis leads, failed points NaN
sw.get("analysis.Q")             # same verb for an analysis output → one Dataset
```

Each point is a plain `.gensim` document under `parameter_sweep_grid/`,
with an `index.json` point list beside them (each point is its own document).

## Analyses (post-processing)

```python
genie.add_analysis(name="Q")
genie.set("analysis.Q", script="recipes/Q.py")
genie.set("analysis.Q", L=2e-6)          # inputs live in the document
genie.run_analysis("Q")          # → analysis/Q.h5 (a Dataset) in the document
genie.get("analysis.Q")          # read it back: fields, axes, units
```

## Command reference

| Command | Purpose |
|---|---|
| `genie login <token>` | Log in to the cloud (stores the token locally) |
| `genie studio` | Launch the local Studio (bare `genie` is equivalent) |
| `genie connect` | Print the current Studio address and token (for agents) |
| `genie logout` | Revoke cloud credentials |

Full API documentation is shipped with the SDK — `manual/api.md`
inside the installed package (the source lives at
[genie-sdk/manual/api.md](genie-sdk/manual/api.md)): the address
grammar, every verb, reading results, sweeps, analyses, and the error
conventions. For issues, contact your service administrator.
