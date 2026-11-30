# The `genie` API — a field guide

This is the user-facing reference for the `genie` handle — the object that
lives in every Studio terminal, every script, and every agent session. It
is shipped with the SDK (`genie/manual/api.md`) and is the single source
of truth for API semantics. When this file and anything else disagree,
this file wins (and please report it).

Everything below assumes you are in a Studio terminal, a `script.py`
pressed with **Run**, or an agent `run_code` call. In all three the same
`genie` object is pre-injected — there is nothing to import.

---

## 1. The shape of things

One GENIE **document** (a `.gensim` file) holds two kinds of truth:

- the **model** — your configuration: solvers, geometry, materials,
  sources, monitors. It lives in memory while Studio runs, and is what
  you edit;
- the **results** — what the cloud kernel computed: field arrays, mode
  lists, analysis outputs. They are bound to the objects that produced
  them and are read-only.

The API is deliberately tiny:

```python
genie.add_geometry(name="wg", type="box")   # create — identity + type only
genie.set("geometry.wg", material="si",     # write  — the ONE write verb
           center=(0.0, 0.0, 0.0), size=(2e-6, 0.5e-6, 0.2e-6))
genie.get("geometry.wg")                    # read   — the ONE read verb
genie.get("fdtd.tr", "Ex")                  # read   — a result field, same style
genie.remove("geometry.wg")                 # delete (idempotent)
```

`get` and `set` address objects by **string address**; `add_*` verbs
create; `run_*` verbs act. There are no attribute reads or writes on the
handle — `genie.geometry`, `genie.fdtd.domain`, assignments like
`genie.xxx.yyy = 1` are all refused with a pointer to the verb you need.
One road per action.

## 2. Addresses

```
<family>.<name>       top-level objects
fdtd / mode           a solver itself
<solver>.<name>       the solver's children (sources, monitors, meshes —
                      one shared namespace per solver)
global_source         the document-level global source singleton
global_monitor        the document-level global monitor singleton
```

| object | address example | created by |
|---|---|---|
| parameter | `parameter.L` | `genie.add_parameter(name="L")` |
| material | `material.Au` | `genie.add_material(name="Au", type="lorentz")` |
| geometry | `geometry.wg` | `genie.add_geometry(name="wg", type="box")` |
| object attribute | `attribute.rot` | `genie.add_attribute(name="rot", type="matrix_frame")` |
| analysis | `analysis.Q` | `genie.add_analysis(name="Q")` |
| sweep | `sweep.scan` | `genie.add_sweep(name="scan")` |
| solver | `fdtd` | `genie.add_solver(name="fdtd", type="fdtd")` |
| source | `fdtd.src` | `genie.fdtd.add_source(name="src", type="plane_wave")` |
| monitor | `fdtd.tr` | `genie.fdtd.add_monitor(name="tr", type="freq")` |
| mesh | `fdtd.m1` | `genie.fdtd.add_mesh(name="m1")` |

Rules:

- names are unique within their family; a solver's children share one
  namespace (a source and a monitor cannot both be `fdtd.tr`);
- names may contain letters, digits, `_`, `-`, and must not contain `.`
  (the separator) or whitespace;
- a short name (`"wg"`) works while it is globally unique; on a clash the
  error lists every full address to choose from;
- addresses are case-sensitive.

Solvers must be **declared** before use — `genie.fdtd` exists only after
`genie.add_solver(name="fdtd", type="fdtd")`. An undeclared well-formed
name fails with one line pointing at `add_solver` (this also catches
typos instead of silently building an empty run). Declaring no solver at
all is legal: you get an empty model, and reads of the model still work.

## 3. Creating objects — identity and type only

```python
genie.add_parameter(name)
genie.add_material(name, type, *, library=None)
#   type: "const" | "lorentz" | "library" (library= only for type="library")
genie.add_geometry(name, type)
#   type: box | sphere | cylinder | ngon_z | polygon_z | ellipse_z | ring_z
genie.add_attribute(name, type="matrix_frame")
genie.add_analysis(name=None)      # None → auto "analysis", "analysis_2", …
genie.add_sweep(name)
genie.add_solver(name=None, type=None)      # fdtd | mode; name omitted → auto
genie.fdtd.add_source(name, type)
#   type: plane_wave | soft_source | gaussian_beam | mode
genie.fdtd.add_monitor(name, type)          # time | freq | index
genie.fdtd.add_mesh(name)                   # a named refinement box
```

Creation never carries values — it validates identity only (type legal,
name legal and free, referenced library exists). The object is born as an
empty shell; fields arrive through `set`. A half-configured model is a
normal intermediate state: the form shows what is missing, and the run
refuses it loudly (see §14).

`genie.remove(addr)` deletes (idempotent — an already-gone address is a
no-op). Removing a solver removes its whole envelope (sources, monitors,
meshes inside it); a solver referenced by a monitor's `mode_expansion` is
refused with the referencing monitors listed.

## 4. Writing — `genie.set(addr, **fields)`

```python
genie.set("fdtd", total_time=60e-15, dx=20e-9)
genie.set("fdtd.src", freq_center=300e12, freq_bw=60e12)
genie.set("fdtd.tr", field="Ex", freq_center=300e12,
          freq_bw=120e12, freq_n=200)
genie.set("material.Au", eps_inf=1.0,
          poles=[genie.Drude(omega_p=1.37e16, gamma=1.2e14)])
genie.set("parameter.L", value=2e-6)
```

- several fields per call, order irrelevant;
- every field is validated at the call: unknown field names, wrong
  types/shapes, dangling references (`material="Si"` when no such
  material) are refused with one line naming the address, the field, and
  what is expected or available;
- solver renames: `genie.set("mode", name="m2")` — the name is a field,
  identity is an internal id, so references survive;
- **whole-node exception (materials only)**:
  `genie.set("material.au", node)` writes one complete material node at
  once — the product of `genie.assemble_nk` (§9.3). The node's `type`
  must match the declared one; its name is overridden by the address.
  Mixing a node with keyword fields, or using a node on a non-material
  address, is refused.

The GUI's forms emit exactly these `set(...)` lines — what you type in a
form and what you type in the terminal are the same road.

## 5. Reading — `genie.get(addr[, field])`, both kinds of truth

`get` looks the field up in **two tables**, in order:

1. the object's **config fields** — the live model;
2. its **result members** — the `.gensim` data, attached to the very
   object that produced them.

```python
genie.get("fdtd.tr")                 # config snapshot (a plain dict)
genie.get("fdtd.tr", "freq_center")  # one config field
genie.get("fdtd.tr", "result")       # the whole monitor result object
genie.get("fdtd.tr", "Ex")           # one result field array
genie.get("fdtd.tr", "freqs")        # the result's frequency axis
genie.get("fdtd.tr", "expansion")    # its mode-expansion result
genie.get("mode", "modes")           # the mode solver's eigenmode list
genie.get("analysis.Q", "output")    # the analysis' stored output dict
```

Config field names and result member names are different vocabularies by
design; a miss on both tables is a single error line listing **both**
menus. Reading results before anything has run (or after a newer
submission invalidated them — §12) says so in one plain sentence.

Result members per object kind:

| object | result members |
|---|---|
| monitor (`fdtd.tr`) | `result` (the whole domain object, see §11); `expansion` (if the monitor requested mode expansion); any field component (`Ex`, `Ey`, `Ez`, `Hx`, `Hy`, `Hz`, `eps`, `mu` …); the axes (`freqs`, `time`, `x`, `y`, `z`); scalar facts (`n_freqs`, `n_samples`, `shape`) |
| mode solver (`mode`) | `modes` → `ModeSweepResult` (§11.3) |
| analysis (`analysis.Q`) | `output` → the dict stored in `post/Q.npz` (§11.5) |

## 6. Parameters and expressions

Parameters are named values on the model; numeric slots accept
**expression strings** evaluated at run/validate time (COMSOL style):

```python
genie.add_parameter(name="L")
genie.set("parameter.L", value=2e-6)
genie.set("geometry.wg", size=("L*4", 0.5e-6, 0.2e-6))   # string slot
genie.set("parameter.w", value="L/2")                    # params may chain
```

Four constants are always available inside expressions: `pi`, `c0`
(299 792 458 m/s), `eps0`, `mu0`. A same-named parameter of your own
always wins. The document stores your authoring form (expressions + the
parameter table) — reopen and keep editing; the submitted payload always
carries resolved numbers.

Sweeps drive the same mechanism: each point is the same model with the
parameter table rewritten (§10).

## 7. Global source and global monitor

Two document-level singletons keep *shared excitation* and *shared
measurement spectrum* in one place:

```python
genie.set("global_source", freq=300e12, bandwidth=60e12)
genie.set("global_monitor", freq=300e12, bandwidth=120e12, n=201)
```

- every **new source joins** the global-source inheritance list; writing
  any of its own temporal fields (`freq`/`freq_center`, `bandwidth`/
  `freq_bw`, `delay`, `phase`, `amplitude`) **opts it out** — the write is
  the exit;
- likewise every new **freq monitor joins** the global-monitor list;
  writing its own spectrum (`freq_center`/`freq_bw`/`freq_n`) or
  `apodize` opts it out;
- `sources=[ids]` / `monitors=[ids]` set the membership lists explicitly
  (ids come from `genie.get("fdtd.src", "id")`);
- `global_monitor` also takes `spectrum_from_source=True` (borrow the
  source's band; default `False` = independent measurement) and
  `apodize={...}` (a spectral window; `None` = rectangular).

## 8. Materials

### 8.1 The three types

```python
genie.add_material(name="sio2", type="const")
genie.set("material.sio2", eps=2.1)

genie.add_material(name="Au", type="lorentz")
genie.set("material.Au", eps_inf=1.0,
          poles=[genie.Drude(omega_p=1.37e16, gamma=1.2e14),
                 genie.Lorentz(omega_0=2.0e15, gamma=1e13, delta_eps=3.5)])

genie.add_material(name="Si_fit", type="library", library="Si")
genie.set("material.Si_fit", band=(1.5e-6, 1.6e-6), tolerance=0.01)
genie.fit_material("Si_fit")
```

`poles` only accepts the value constructors:

```python
genie.Drude(omega_p=..., gamma=...)
genie.Lorentz(omega_0=..., gamma=..., delta_eps=..., axis=None)
genie.Rational(num=(a0, a1, a2), den=(b0, b1), axis=None)   # MCM, with zeros
```

### 8.2 Library materials — lazy fit

`type="library"` is an SDK-side state (it never rides the wire): the fit
is **deferred** until `fit_material`, a run, or `auto_grid` needs it —
idempotent, and re-done automatically after you change `band`,
`tolerance`, `max_poles`, `imaginary_weight` or `make_passive`. At
submission it leaves as a plain `lorentz` node.

`fit_material(name)` returns a constant three-key report
`{"x": …, "y": …, "z": …}` (per-axis `rms`, `tolerance_met`, `passive`,
`coverage`, `n_points`, `n_poles`, `warnings`); an isotropic fit reports
three equal entries. The default fit band follows the **simulation
source band** (fit where you will simulate), falling back to the data
range when that is too sparse — with a note in `warnings`.

### 8.3 The research path

For hand control over fits (anisotropy, custom data):

```python
names = genie.list_library_materials()
wl, n, k = genie.load_nk("Au")                 # iso: direct triple
wx, nx, kx = genie.load_nk("ZnO", "x")         # anisotropic: name the axis
fx = genie.fit_nk(wx, nx, kx, tolerance=0.01)  # one component per call
node = genie.assemble_nk({"xx": fx, "yy": fx, "zz": fz})
genie.add_material(name="my_zno", type="lorentz")
genie.set("material.my_zno", node)             # whole-node write (§4)
```

`fit_nk` is single-component; generality comes from composition (fit each
tensor element, then assemble). `assemble_nk` requires the diagonal
`xx/yy/zz`; the off-diagonal upper triangle mounts under one name and is
mirrored to keep symmetry.

## 9. Solvers and their envelopes

The **fdtd** envelope carries the domain, sources, monitors, meshes:

```python
genie.add_solver(name="fdtd", type="fdtd")
genie.set("fdtd", center=(0.0, 0.0, 0.0), size=(2e-6, 2e-6, 2e-6),
          total_time=60e-15, dx=20e-9, boundary={
              "x_min": {"kind": "pml", "layers": 12}, "x_max": {"kind": "pml"},
              "y_min": {"kind": "pml"}, "y_max": {"kind": "pml"},
              "z_min": {"kind": "pml"}, "z_max": {"kind": "pml"}})
```

- flat names on the solver address the domain: `center`, `size`,
  `total_time`, `cfl`, `dx/dy/dz`, `x_spacing/y_spacing/z_spacing`
  (per-axis segment tables, written by `auto_grid`; mutually exclusive
  with the uniform `dx`);
- per-axis segment tables are lists of `(lo, hi, step, growth_rate)`
  covering the whole axis seamlessly;
- boundary entries: `kind` ∈ pec | pmc | periodic | pml (bloch appears on
  the mode solver), `layers` (pml), plus `pml_scale` / `pml_order`.

The **mode** envelope is the eigenmode solver — no sources or monitors
(it is an eigenproblem):

```python
genie.add_solver(name="mode", type="mode")
genie.set("mode", axis="z", position=0.0,
          center=(0.0, 0.0, None), size=(2e-6, 2e-6, None),
          dx=20e-9, wavelength=1.55e-6, n_modes=4,
          boundary={"y_min": {"kind": "pml", "layers": 8},
                    "y_max": {"kind": "pml", "layers": 8}})
```

Fields: `axis` (propagation), `position`, the two transverse ranges as
`center/size` slots, `dx` (or `x_spacing`-style tables / per-axis
`*_coords` vectors, strictly increasing), `wavelength`, `n_modes`,
`n_ref` (search index; default = the cross-section's max transverse
index), `rotate_axis/rotate_angle/rotate_radius` (a tilted computation
plane; the delivered fields come back on the delivery frame), `boundary`
(the four transverse edges). A mode solver may be renamed
(`set("mode", name="probe")`); a run then addresses it by its new name.

Named refinement boxes live inside either solver:

```python
genie.fdtd.add_mesh(name="m1")
genie.set("fdtd.m1", center=(0.0, 0.0, 0.0), size=(1e-6, 1e-6, 1e-6),
          factor_x=2, factor_y=2, factor_z=2)     # or absolute dx/dy/dz
```

`auto_grid(n=None, growth=1.2, solver=None)` is a one-shot helper: it
projects geometry + material dispersion onto each axis and writes a
per-axis spacing table (a product you can edit or delete — no hidden
recompute at submit). `n` = points per wavelength (default 14); the fdtd
flavor needs a source band, the mode flavor uses the shortest wavelength.

## 10. Sweeps

```python
genie.add_sweep(name="scan")
genie.set("sweep.scan", parameters={"L": [2e-6, 3e-6, 4e-6]})
sw = genie.run_sweep("scan")
```

- `parameters` is a dict of **lists** (one axis per parameter; a single
  parameter is still a dict); `mode` is `"product"` (default) or `"zip"`;
  `n_gpu` and `on_failure` (`"continue"` | `"abort"`) are sweep fields;
- a point = one job on the same model with the parameter table rewritten;
  every point is a full `.gensim` under `parameter_sweep_scan/` with an
  `index.json` account beside them;
- `run_sweep` blocks until the whole batch terminates and returns a
  **sweep handle**:

```python
sw.get_result("tr")        # fields with the sweep axes as leading dims
sw.get_time("pt")          # same, per domain
sw.run_analysis("Q")       # re-run an analysis over every successful point
sw.index()                 # the per-point account (job ids, state, errors)
```

Failed points appear as NaN slices (with `on_failure="continue"`, the
default); `abort` cancels the rest and raises on the first failure.

## 11. Reading results in detail

`genie.get(...)` result members return eager, fully-parsed objects. Zero
computation happens on the way — the SDK returns raw arrays; derived
quantities (transmission, Q …) are your numpy, or an analysis (§10 style,
§ Analysis below).

### 11.1 Frequency-domain monitor — `get("fdtd.tr", "result")`

```python
r = genie.get("fdtd.tr", "result")
r.freqs            # (n,) frequency axis, Hz
r.fields           # {"Ex": (n, …), …} complex arrays; point monitors
                   # keep a trailing position axis
r.x, r.y, r.z      # position axes when the monitor is not a point
r.shape            # "point" | "line" | "surface" | "volume"
r.n_freqs, r.n_positions
```

### 11.2 Time- and index-domain monitors

Same family: `get("fdtd.pt", "result")` → `.time` (seconds), `.fields`,
`.n_samples`; `get("fdtd.ix", "result")` → `.eps`, `.mu` (per-cell point
cloud) with `.x/.y/.z` per-cell coordinates, `.comps()`.

### 11.3 Mode solver — `get("mode", "modes")`

```python
s = genie.get("mode", "modes")     # ModeSweepResult: one entry per λ
s.wavelengths; s.n_lambdas; s.sorted_by
r = s[0]                           # one wavelength
r.neff                             # (n,) effective indices
r.fields                           # {"Ey": (n, N1, N2), …} delivery-frame,
                                   # unit-power normalised
r.coords                           # {"h": (N1,), "v": (N2,)} cell centres
r.modes[i]                         # one mode: .neff (scalar), .fields
r.delivery / r.cross_section       # the two frames (edges + transform)
```

A single-wavelength job is the one-element case of the same container —
there is no separate "single-λ result type".

### 11.4 Mode expansion — `get("fdtd.tr", "expansion")`

A freq monitor with `mode_expansion={"mode_solver": "probe", "freq":
"center"}` makes the kernel decompose its fields onto that solver's
modes. The result: `.freqs`, `.wavelengths`, `.neff`, `.amplitudes`,
`.powers`, `.fractions`, `.residual`, `.flux`, `.source_norm`, `.attrs`.
Device-level S-parameters are yours to compose from these.

### 11.5 Analysis output — `get("analysis.Q", "output")`

The dict your analysis stored (§ Analysis), arrays/scalars/strings as
written. Before the first `run_analysis` (or after invalidation) the read
says so in one line.

## 12. Running, and the one current batch

```python
jid = genie.run_fdtd()               # blocks to the terminal state
jid = genie.run_fdtd(n_gpu=2)
jid = genie.build_fdtd()             # dry build: grid/dt/steps/VRAM report,
                                     # no time stepping, no post hooks
jid = genie.run_mode()               # or run_mode("probe") for a named solver
```

Terminal output is exactly five rows, ever:

```
submitted job {id}
done job {id}: result saved
failed job {id}: {detail}
canceled job {id}
post failed {name} job {id}: {detail}
```

A failed or canceled run raises `GenieJobError` (an English one-line
fact plus the log tail). Runs are single-simulation; the only public
batch entry point is `run_sweep` (§10). Cancel — type `f.cancel` in the
terminal (no arguments: it cancels this document's whole in-flight
batch; the command is intercepted before the model sees it, so the
legacy spelling is the only spelling) — or the stop control on the job
card; both are the same door.

**One current batch.** A submission *stages* the document first — model
and meta, no results — which **invalidates the previous results** on the
spot; the new batch's results arrive on success. Reading results between
submission and success says so in one line. This is the whole state
machine: there is none.

`auto_grid` and `run_*` run the pending library-material fits first
(lazily, idempotently, §8.2).

## 13. Analyses — post-processing that travels with the document

An analysis is a named recipe: your code, your call line, its output —
all stored **inside the `.gensim`** (the document is the authoritative
copy; a local file's later edits do nothing unless re-imported):

```python
genie.add_analysis(name="Q")
genie.set("analysis.Q", script="recipes/Q.py")     # a .py path (imported
                                                   # wholesale) or source text
genie.set("analysis.Q", call="calc_q(L=2e-6)")     # the call line
out = genie.run_analysis("Q")      # returns the output dict; stores npz
out = genie.run_analysis()         # runs every complete recipe → {name: out}
genie.get("analysis.Q", "output")  # read the stored output back (§11.5)
```

Recipe code sees `d` — the current results as a lazy object (`d.tr.Ex`,
`d.get_freq("tr")`) — and may call **only** `genie.get` (the read verb);
anything else on `genie` is refused at import time. The call must return
a `dict` of scalars / arrays / strings; nested values are refused with
the key and type. The call line is recorded before running (kept even on
failure); after a successful `run_fdtd` every complete recipe runs
automatically — a single failure prints one `post failed …` line and
does not block the run. `genie.remove("analysis.Q")` deletes recipe and
output together.

## 14. Documents — save / open

```python
genie.save()                 # in place (or genie.save(path) — path follows)
genie.open("other.gensim")   # the whole model is replaced; path follows
```

Unsaved model changes are lost when the process ends — saving is
explicit (Studio also saves on every submission and run completion).
`open` restores the model, the recipes, the sweep definitions, and the
results. Sharing a `.gensim` shares all of it; the receiving side needs
nothing else (external libraries like numpy come from the environment).

## 15. Error messages

Every refusal is one English line, no tracebacks: unknown fields list
the available ones, unknown/ambiguous addresses list the candidates,
type errors name the address and the expected shape, missing references
list what exists. Run failures are one fact sentence (from the kernel)
plus the log tail. Nothing suggests internal names, keys or environment
variables.

## 16. Verb reference

| verb | what it does |
|---|---|
| `add_parameter / add_material / add_geometry / add_attribute / add_analysis / add_sweep / add_solver` | create (identity + type only) |
| `<solver>.add_source / add_monitor / add_mesh` | create solver children |
| `set(addr, **fields)` / `set(addr, node)` | the only write (node: materials only) |
| `get(addr[, field])` | the only read — config fields and result members |
| `remove(addr)` | delete (idempotent) |
| `fit_material(name)` | fit a library material now (also lazy on run) |
| `auto_grid(n, growth, solver)` | one-shot spacing tables |
| `run_fdtd(n_gpu)` / `build_fdtd(n_gpu)` / `run_mode(name, n_gpu)` | run (build = dry build) |
| `run_sweep(name)` | run a defined sweep, returns the handle |
| `run_analysis(name, call)` | run recipe(s) |
| `save(path)` / `open(path)` | document commands |
| `list_library_materials()` / `load_nk(name, axis)` / `fit_nk(...)` / `assemble_nk(fits)` | the material research path |
| `genie.Drude / Lorentz / Rational` | pole value constructors |

Deliberately **not** on the surface: attribute reads/writes on `genie`
(`genie.geometry`, `genie.fdtd.domain`, `genie.xxx.yyy = …`), model
method passthroughs, per-job result selection, timeouts, validation
verbs. Each has exactly one replacement road listed in §1–§5.
