# The `genie` API

You are holding the one object that runs everything. It is called
`genie`, it is already in your terminal / script / agent session (never
imported), and it speaks to one document: your model plus its results.

This guide is organised the way you will actually use it:

- **§1** — a complete run in ~15 lines. Start here; paste it, run it.
- **§2** — the five rules that explain everything else.
- **§3** — everyday tasks, one recipe each: "I want to …".
- **§4** — deeper waters (fits, sweeps, analyses, mode solver) — read
  when you need them, not before.
- **§5** — reference tables (verbs, addresses, result objects, errors).

You never need to read this file end-to-end. Jump to the task you have.

---

## 1. A complete run in fifteen lines

Paste into the Studio script editor (or terminal) and press **Run**.
Needs a login (`genie login <token>`) and an internet gateway.

```python
# 1. declare the solver — nothing exists until you declare it
genie.add_solver(name="fdtd", type="fdtd")

# 2. a material from the built-in library (fit happens automatically)
genie.add_material(name="si", type="library", library="Si")

# 3. a box, then its fields — create carries identity only
genie.add_geometry(name="wg", type="box")
genie.set("geometry.wg", material="si",
          center=(0.0, 0.0, 0.0), size=(0.4e-6, 0.2e-6, 2e-6))

# 4. the world and the clock
genie.set("fdtd", center=(0.0, 0.0, 0.0), size=(1e-6, 1e-6, 4e-6),
          total_time=60e-15, dx=20e-9)

# 5. excite it, and watch it — one shared namespace per solver
genie.fdtd.add_source(name="src", type="plane_wave")
genie.set("fdtd.src", freq_center=300e12, freq_bw=60e12)
genie.fdtd.add_monitor(name="tr", type="freq")
genie.set("fdtd.tr", field="Ex", freq_center=300e12,
          freq_bw=120e12, freq_n=201)

# 6. run — blocks until the cloud job finishes, prints two lines,
#    writes the result into the document
jid = genie.run_fdtd()

# 7. read it back — same address you configured, plus the field name
r = genie.get("fdtd.tr", "result")     # the whole result object
ex = genie.get("fdtd.tr", "Ex")        # one array, same address
```

If those eight steps made sense, you know the API. Everything below is
variations: other object kinds, other reads, more automation.

## 2. The five rules

**1. One document, two truths.** The *model* (your configuration:
solvers, geometry, materials, sources, monitors) is live in memory and
yours to edit. The *results* (field arrays, mode lists, analysis
outputs) were computed by the kernel, live in the `.gensim` file, and
are read-only — attached to the very objects that produced them.

**2. Objects have addresses; you write with `set`, read with `get`.**

```python
genie.set("geometry.wg", material="si")    # the ONE write verb
genie.get("geometry.wg", "material")       # the ONE read verb
```

There are no attribute reads or writes — `genie.geometry`,
`genie.fdtd.domain`, `genie.xxx.yyy = 1` are all refused with a pointer
to the verb you need. One road per action, no exceptions to memorise.

**3. Create with `add_*` — identity and type only.** Values never ride
the creation call; they arrive through `set` right after. A
half-configured model is a normal intermediate state; the run will
refuse it loudly when it matters, not before.

**4. `get` is ambidextrous — config and results answer to the same
address.** `genie.get("fdtd.tr", "freq_center")` reads the monitor's
configuration; `genie.get("fdtd.tr", "Ex")` reads its recorded field.
The two vocabularies are disjoint by design; a miss on both is one
error line listing both menus (§5.3).

**5. Verbs act; documents persist.** `run_*` verbs submit to the cloud
and block; `save` / `open` move the `.gensim`. Sharing the file shares
model + results + analysis recipes — the receiving side needs nothing
else.

## 3. Everyday tasks

Each recipe: what you want → the line → the boundary that bites.

### 3.1 See what my model contains

```python
genie.get("fdtd.tr")              # one object's config snapshot (dict)
genie.get("geometry.wg", "size")  # one field
```

A snapshot only lists fields that are set. The full address grammar and
short-name rules are in §5.1. The GUI shows the same model through its
own projection — what you read here is what the form shows.

### 3.2 Change something

```python
genie.set("fdtd.tr", freq_center=310e12)          # one field
genie.set("geometry.wg", material="si",           # several at once,
          center=(0.0, 0.0, 1e-6))                # order irrelevant
genie.set("mode", name="probe")                   # rename — references
                                                   # survive (identity
                                                   # is an id)
```

Every field is validated at the call: unknown names, wrong types,
dangling references (`material="ghost"`) → one line naming the address,
the field, and what exists. Refusals never leave a half-applied write.

### 3.3 Add / remove an object

```python
genie.add_geometry(name="ring", type="ring_z")    # box | sphere |
                                                   # cylinder | ngon_z |
                                                   # polygon_z | ellipse_z
                                                   # | ring_z
genie.remove("geometry.wg")                       # idempotent
```

Families and types are tabulated in §5.2. Removing a solver removes its
whole envelope; a solver referenced by a monitor's `mode_expansion` is
refused with the referencing monitors listed.

### 3.4 Read my results

```python
r   = genie.get("fdtd.tr", "result")    # whole object (freq monitor)
ex  = genie.get("fdtd.tr", "Ex")        # one field array
f   = genie.get("fdtd.tr", "freqs")     # its frequency axis
```

The same three reads work for the other monitor kinds — a time monitor's
result has `.time` / `.fields`, an index monitor's has `.eps` / `.mu`
(`genie.get("fdtd.pt", "result")`, `genie.get("fdtd.ix", "result")`) —
once those monitors exist in your model (the minimal script only has
`tr`).

Result members per object kind are tabulated in §5.3; the return
objects in §5.4. Reading before anything ran — or after a new
submission invalidated the old batch — says so in one plain sentence.
Derived numbers (transmission, Q) are deliberately not computed for
you: `numpy` on the raw arrays, or an analysis recipe (§4.3) that
travels with the document.

### 3.5 Run again with a change

```python
genie.switch_to_edit()      # a finished run binds the model — release it first
genie.set("geometry.wg", size=(0.4e-6, 0.2e-6, 3e-6))
jid = genie.run_fdtd()
```

After a run the document holds a **result bound to the model**: while that
binding lasts, model writes (`set` / `add_*` / `remove` on geometry,
materials, sources, monitors, solver fields, `build_fdtd(auto_grid=True)`)
are refused with "results are bound to the model — call
`genie.switch_to_edit() first`" — reading (`get`) and analysis verbs stay
open. `switch_to_edit()` releases the binding (the results stay on disk)
and is the same door as the GUI's Edit button. A submission stages the
document first — which **invalidates the previous results on the spot** —
then waits, then fills in the new results. There is one current batch,
ever; no state machine, no "reopen". The old numbers are gone the moment
you submit.

### 3.6 Cancel a runaway run

```python
genie.cancel            # type it in the terminal — cancels this
                         # document's whole in-flight batch
```

It works while the run is in progress (the one command that does), and
is the same door as the stop button on the job card. `genie.cancel` stops
the document's whole in-flight batch; the GUI's per-row ✕ stops one job
only — addressed like `run` (per document or per job).

### 3.7 Save / open / share

```python
genie.save()                    # in place; genie.save(path) → path follows
genie.open("other.gensim")      # whole model replaced; results come along
```

Unsaved model edits are lost when the process ends — saving is explicit
(and automatic after every successful run). The `.gensim` is
self-contained: model, results, sweep definitions, analysis recipes.

### 3.8 Check a run without paying for it

```python
genie.build_fdtd()              # dry build: grid / dt / steps / VRAM
                                 # report — no time stepping
```

## 4. Deeper waters

Read these when the task calls for them.

### 4.1 Parameters, expressions, sweeps

Numeric slots accept **expression strings**, evaluated at run time:

```python
genie.add_parameter(name="L")
genie.set("parameter.L", value=2e-6)
genie.set("geometry.wg", size=("L*4", 0.2e-6, "L"))     # string slots
genie.set("parameter.w", value="L/2")                   # params chain
```

`pi`, `c0`, `eps0`, `mu0` are built into expressions; a same-named
parameter of your own wins. The document keeps your authoring form —
reopen and keep editing; the payload always carries resolved numbers.

A sweep is the same model with the parameter table rewritten per point:

```python
genie.add_sweep(name="scan")
genie.set("sweep.scan", parameters={"L": [2e-6, 3e-6, 4e-6]})
sw = genie.run_sweep("scan")     # blocks until the whole batch ends
sw.get("tr")                     # one Dataset: sweep axes lead the dims
sw.get("analysis.Q")             # same verb: the stored analysis outputs, lifted

sw.jobs                          # per-point state: ids, state, errors (from each point's run history)
sw.index                         # the point list: axes + point documents
```

**When each point's results are stored, the analysis runs right there** —
every point document carries its own `analysis/<name>.h5`, so a sweep is
summarised by **reading** those outputs (`sw.get("analysis.Q")`), exactly like
monitor results. There is **no batch re-run** — an analysis belongs to the
document it lives in (each point document carries its own recipe copy);

Each point's analysis runs **in that point's world**: its own results
(`d`), its own model (`genie.get("parameter.L")` answers the point's
value) and its own parameter table (string inputs are expressions
resolved against it — `L * 2` varies per point).

`parameters` is a dict of lists; `mode` is `"product"` (default) or
`"zip"`; `on_failure` is `"continue"` (failed points → NaN slices) or
`"abort"` (cancel the rest, raise on the first failure). Every point is
a full `.gensim` under `parameter_sweep_scan/`. A definition renames
through the same write as every other object
(`genie.set("sweep.scan", name="theta")`); the leaf-character rule
(letters / digits / `_` / `-`) is the one `add_sweep` enforces.

### 4.2 Materials: library first

A tabulated n-k table is the normal way to describe a material. The
library owns the table; the model only references it by name. Four
lines take an Excel worth of data to a fit you can inspect — no poles
to touch:

```python
genie.import_material("SiN", rows, wl_unit="nm")   # 1. into the user library
genie.add_material(name="sin", type="library", library="SiN")   # 2. into the model
genie.set("material.sin", band=(450e-9, 750e-9), tolerance=0.01)  # 3. fit config
fit = genie.get("material.sin", "fit")             # 4. what the material card plots
```

`rows` are `[wavelength, n, k]` (isotropic) or `[wavelength, nx, kx, ny,
ky, nz, kz]` (anisotropic, `mode="aniso"`), wavelengths in `wl_unit`
(`"nm"` or `"um"`). `import_material` is the same door as the
Studio **New material** form.

`get(..., "fit")` returns `{name, params, fits: [...]}` — one `fits`
entry per distinct axis table (`axes` says which), each carrying the
raw data (`wl`, `n`, `k`) and, once fitted, the dense curve
(`wl_fit`, `n_fit`, `k_fit`) plus `n_poles` / `quality` / `warnings`.
It never fits and never writes: before the first fit you get the raw
data only. The fit happens on `genie.fit_material("sin")` (and again
automatically on run); it returns a short per-axis report
`{"x": …, "y": …, "z": …}` and leaves the curves to `get`.

A library material is an SDK-side state — the fit is re-done whenever
you change `band` / `tolerance` / `max_poles` / `imaginary_weight` /
`make_passive`. `make_passive` is **on by default**: the fitted poles are
exactly passive on the whole frequency axis, so a time-domain run cannot
amplify. Turn it off only for data that carry gain themselves — the fit is
then the plain least-squares one and `quality["passive"]` reports, honestly,
whether it amplifies. The fit band defaults to the **simulation source band**
(fit where you simulate), falling back to the data range when too
sparse — with a note.

Built-in library names: `genie.list_library_materials()`.

```python
genie.add_material(name="Si_fit", type="library", library="Si")
genie.set("material.Si_fit", band=(1.5e-6, 1.6e-6), tolerance=0.01)
q = genie.fit_material("Si_fit")     # explicit; also lazy on run
```

**Const and Lorentz** are for materials you describe by hand, not by
a table:

```python
genie.add_material(name="sio2", type="const")
genie.set("material.sio2", eps=2.1)
```

Hand-built dispersive materials take pole value constructors (`Drude`,
`Lorentz`) — §5.5.

### 4.3 Analyses: post-processing that travels with the document
An analysis is a named recipe — **a real function** stored inside the
`.gensim` (the document is the authoritative copy; later edits to the
local file do nothing unless re-imported):

```python
genie.add_analysis(name="Q")
genie.set("analysis.Q", script="recipes/Q.py")   # whole function text (or a .py path)
genie.set("analysis.Q", L=2e-6, w="pitch*2")     # input values (a string = expression)
out = genie.run_analysis("Q")                    # stores analysis/Q.h5
out = genie.run_analysis()                       # every complete recipe → {name: out}
genie.get("analysis.Q", "output")                # read the stored output (Dataset)
```

The entry contract is `def Q(genie, …):` — **the header is the input
table** (first parameter `genie`). Input values live in the document; a
string value is an expression resolved against the model's parameter
table right before the call. A parameter with no value is refused in one
line — **writing is not running**. Inside the function `d` is the current
results, and two genie calls are allowed: `genie.get` (read) and
`genie.dataset` (build output); the gate refuses anything else at import
time.

The returned value **is** the output — three accepted shapes:

```python
return genie.dataset({"R": abs(ex) ** 2}, axes={"freq": f},
                     units={"freq": "Hz"})   # named axes → plottable with labels
return d.get_freq("tr")                       # a monitor result, passed through
return {"Q": 1234.5, "M": np.zeros((3, 4))}   # plain numbers / matrices (no axes)
```

Axes are optional: a raw dict keeps its shape but carries no axis names
or units (readable, weakly plottable) — that is the accepted trade. After
a successful `run_fdtd` every **complete** recipe runs automatically — one
failing recipe prints one `analysis failed …` line and never blocks the
run.

### 4.4 Structures: parameterized geometry groups

A structure is a named script + a dict of inputs — the dual of an
analysis: analysis reads results, a structure **builds the model**.
The entry function must be named after the structure and take `genie`
first; the document stores the authoritative copy (later edits to the
local file do nothing unless re-imported):

```python
genie.add_structure("pc")                       # empty placeholder
genie.add_structure(library="ring_row")         # or import a bundled entry
genie.set("structure.pc", script="recipes/pc.py")   # .py path or text
genie.set("structure.pc", n=3, pitch=1e-6)      # inputs → auto rebuild
genie.set("structure.pc", position=[1e-6, 0, 0])    # whole-group shift
genie.build_structure("pc")                     # explicit rebuild
genie.get("structure.pc")    # {script, body, params, inputs, position,
                             #  products, complete}
```

`position` is the structure's overall shift: the code's own coordinates
**plus** this position = the real placement (products are translated at
build time; polygon vertices move, nan separators stay).

The stored artifact is a real function — `def <name>(genie, p1, …):`
plus its body (the Inputs table is the parameter list: adding or
deleting a row rewrites the header, and opening an existing structure
refills the table from the signature). Studio edits only the body
(`set(addr, body=…)`).

Writing the script or any input **rebuilds immediately** (the same
write-through intuition as editing a box's `center`): products with
this structure's `owner` tag are deleted, the script runs with the full
`genie` handle, and every geometry / material it creates is re-stamped.
Inputs missing → the entry just records (one line tells you what's
missing); a mid-run failure leaves partial products — the next
successful build cleans them. Products are ordinary model components:
the submitted payload never mentions structures (the `owner` tag is
stripped at the payload boundary). Input values may be expression
strings (`pitch="L"`); they resolve at submit time like any numeric
slot. Reopening a document restores products as-is (no auto rebuild).

The bundled library (`genie-sdk/resources/structures/*.py`) holds
ready-made entries: the file name is the structure name and the entry
function name, so `genie.add_structure(library="ring_row")` imports it
as `structure.ring_row` and builds immediately — parameters with
defaults are not required, the signature is the input schema.

### 4.5 The mode solver, and mode expansion

The mode solver is an eigenproblem — no sources, no monitors:

```python
genie.add_solver(name="mode", type="mode")
genie.set("mode", axis="z", position=0.0,
          center=(0.0, 0.0, None), size=(2e-6, 2e-6, None),
          dx=20e-9, wavelength=1.55e-6, n_modes=4)
s = genie.get("mode", "modes")    # one entry per wavelength
s[0].neff                         # (n,) effective indices
s[0].fields["Ey"]                 # (n, N1, N2), delivery frame
```

Fields: `axis`, `position`, the two transverse ranges as `center/size`
slots, `dx` (or per-axis spacing tables / `*_coords` vectors), 
`wavelength`, `n_modes`, `n_ref` (search index; default = the
cross-section's max index), `rotate_axis/rotate_angle/rotate_radius`
(tilted computation plane; fields return on the delivery frame),
`boundary` (the four transverse edges).

To decompose a freq monitor's fields onto a mode solver's modes:

```python
genie.set("fdtd.tr", size=[None, None, 0], field="all", freq_n=201,
          mode_expansion={"mode_solver": "mode", "freq": "center"})
e = genie.get("fdtd.tr", "expansion")   # .amplitudes, .powers,
                                        # .fractions, … (§5.4)
```

Use a plane (one zero size, with `None` spanning the full domain) and
record all six fields. A center expansion needs an odd sample count.
Use `freq="all"` to expand each sample. A standalone mode solve, an inline
expansion and a mode source use PEC on omitted transverse edges. A reference
takes its settings from the named mode solver. Set periodic edges explicitly
when reproducing an older periodic mode-source calculation.

### 4.6 Global source and global monitor

Shared excitation / shared measurement spectrum, held once at document
level:

```python
genie.set("global_source", freq_center=300e12, freq_bw=60e12)
genie.set("global_monitor", spectrum_from_source=False,
          freq_center=300e12, freq_bw=120e12, freq_n=201)
```

`global_source` carries the genuinely shared trio — `freq_center`,
`freq_bw`, `delay`. `phase` and `amplitude` stay on each source (they are
what distinguishes one source from another, e.g. the two halves of a
circular pair). Phase is in radians. A plane wave with one null size slot
propagates along that axis. Specify `propagation_axis` for other orientations
when the aperture leaves the normal ambiguous (default `"z"`). A soft source
accepts three real components or three complex `[real, imaginary]` pairs.

Whether a given source or monitor follows the global settings is **its own
field** (`use_global`), not a list on the global settings:

```python
genie.set("fdtd.src2", use_global=False)   # this source carries its own band
```

- unset (`null`) = automatic: a source follows unless it authored its own
  `freq_center`, `freq_bw` or `delay`; a freq monitor follows unless it
  authored its own `freq_center`/`freq_bw`/`freq_n` or `apodize`;
- explicit `True` / `False` overrides the automatic rule.

`global_monitor` also takes `spectrum_from_source=True` (followers borrow
the source band; the band then has one owner) and `apodize={…}` (`None` =
rectangular). The global monitor follows the source by default. Set
`spectrum_from_source=False` to choose a separate global band. At a single
frequency set `freq_n=1` or `freq_bw=0`. The SDK supplies the other value.
Multiple samples require positive bandwidth. The default is 201 samples.

### 4.7 Enabling and disabling objects

Every geometry, material, source, monitor and mesh takes an `enabled`
field — the on/off switch, not a delete:

```python
genie.set("geometry.slab", enabled=False)   # not submitted, not drawn
genie.set("geometry.slab", enabled=True)    # back
```

A disabled object stays in the document (the switch is reversible) but
is **left out of the submitted payload and out of the 3D view**: no
validation, no resource estimate, no field. Disabling a material that an
enabled geometry still uses therefore surfaces as the ordinary
dangling-material error — enable the material or disable that geometry
too; nothing cascades silently.

### 4.8 Grids

The base grid lives on the solver's domain (`dx/dy/dz`, or per-axis
`x_spacing`-style segment tables — mutually exclusive). Named
refinement boxes:

```python
genie.fdtd.add_mesh(name="m1")
genie.set("fdtd.m1", center=(0.0, 0.0, 0.0), size=(1e-6, 1e-6, 1e-6),
          factor_x=2, factor_y=2, factor_z=2)    # or absolute dx/dy/dz
```

`genie.build_fdtd(auto_grid=True)` submits a plan-mode build preview: the
kernel planner projects geometry + material dispersion onto each axis and
the returned spacing tables are written back to the domain — a product
you can edit or delete, no hidden recompute at submit (`run_fdtd(auto_grid=True)`
plans and runs in one job). Criteria are kernel constants (14 points per
wavelength, growth 1.2); tune them by hand-filling the tables. The
report is kept on the document's run history (kind `build`). Needs the
gateway (offline users: hand-fill `dx` or the tables). fdtd only.

## 5. Reference

### 5.1 Addresses

```
<family>.<name>       top-level objects
fdtd / mode           a solver itself
<solver>.<name>       the solver's children (sources, monitors, meshes
                      — one shared namespace per solver)
global_source / global_monitor    document-level singletons
```

- names: unique in their family (a solver's children share one
  namespace); letters / digits / `_` / `-`; no `.` or whitespace;
  case-sensitive;
- a short name (`"wg"`) works while globally unique; a clash lists
  every full address;
- solvers must be declared — `genie.fdtd` exists only after
  `genie.add_solver(name="fdtd", type="fdtd")`; an undeclared
  well-formed name fails pointing at `add_solver` (typos are caught,
  not silently built).

### 5.2 Creation verbs and types

| verb | types |
|---|---|
| `add_parameter(name)` | — |
| `add_material(name, type, *, library=None)` | const \| lorentz \| library |
| `add_geometry(name, type)` | box \| sphere \| cylinder \| ngon_z \| polygon_z \| ellipse_z \| ring_z |
| `add_attribute(name, type="matrix_frame")` | matrix_frame (named frames, referenced by geometry) |
| `add_analysis(name=None)` | — (None → auto-numbered) |
| `add_structure(name=None)` | — (None → auto-numbered; script + inputs via `set`) |
| `add_sweep(name)` | — |
| `add_solver(name=None, type=None)` | fdtd \| mode |
| `<solver>.add_source(name, type)` | plane_wave \| soft_source \| gaussian_beam \| mode |
| `<solver>.add_monitor(name, type)` | time \| freq \| index |
| `<solver>.add_mesh(name)` | — |

### 5.3 Result members (the second table of `get`)

| object | members |
|---|---|
| monitor | `result` (whole object); `expansion` (if mode expansion was set); field components (`Ex`…`Hz`, `eps`, `mu`); axes (`freqs`, `time`, `x`, `y`, `z`); scalar facts (`n_freqs`, `n_samples`, `shape`) |
| mode solver | `modes` → the ModeSweepResult container |
| analysis | `output` → the Dataset stored in `analysis/<name>.h5` (the same `/3` container as monitor results) |

Config fields answer first; a miss on both tables lists both menus.

### 5.4 Result objects

| object (returned by) | fields |
|---|---|
| freq result (`get(mon, "result")`) | `.freqs`, `.fields {component: **true dims** `(n_f, *spatial)`}`, `.dims {component: [axis, ...]}`, `.coords(comp) {axis: exact Yee values}`, `.units`, `.x/.y/.z` (nominal, first component), `.shape` ("point"/"line"/"surface"/"volume"), `.n_freqs`, `.n_positions` |
| time result | `.time` (s), `.fields` (true dims `(n_t, *spatial)`), `.dims`, `.coords(comp)`, `.units`, `.n_samples`, `.x/.y/.z`, `.shape` |
| index result | `.eps`, `.mu` (per-cell), `.x/.y/.z` per-cell coordinates, `.comps()` |
| `ModeSweepResult` (`get(mode, "modes")`) | `.wavelengths`, `.n_lambdas`, `.sorted_by`, `len`/`[i]`/iterate → per-λ entries |
| per-λ mode entry | `.neff (n,)`, `.fields {component: (n, N1, N2)}` (delivery frame, unit-power), `.coords`, `.wavelength`, `.modes[i]` (one mode: `.neff` scalar, `.fields`), `.delivery` / `.cross_section` (frames with edges + transform) |
| `ModeExpansionResult` (`get(mon, "expansion")`) | `.freqs`, `.wavelengths`, `.neff`, `.amplitudes`, `.powers`, `.fractions`, `.residual`, `.flux`, `.source_norm`, `.attrs` |
| analysis output (`get(analysis, "output")`) | the `Dataset`: `.fields {quantity: array}`, `.dims {quantity: [axis, ...]}`, `.coords(quantity) {axis: values}`, `.units` — the same surface as a monitor result |

### 5.5 Hand-built dispersive materials

When a paper hands you plasma frequencies and damping constants — not a
table — you write the poles yourself. Two physical constructors; the
coefficients behind them are the fit's business.

```python
genie.Drude(omega_p=..., gamma=...)                              # free carriers
genie.Lorentz(omega_0=..., gamma=..., delta_eps=1.0, axis=None)  # bound oscillator

genie.add_material(name="Au", type="lorentz")
genie.set("material.Au", eps_inf=1.0,
          poles=[genie.Drude(omega_p=1.37e16, gamma=1.2e14),
                 genie.Lorentz(omega_0=2.0e15, gamma=1e13, delta_eps=3.5)])
```

That is the only place poles appear to you. A library material leaves
as exactly such a `lorentz` node at submission; you never see its
coefficients. (The research verbs that used to live here — `load_nk` /
`fit_nk` / `assemble_nk` — are gone from the surface; `import genie`
reaches the package if you truly need the core.)

### 5.6 The verb table

| verb | what it does |
|---|---|
| `add_parameter / add_material / add_geometry / add_attribute / add_analysis / add_structure / add_sweep / add_solver` | create (identity + type only) |
| `<solver>.add_source / add_monitor / add_mesh` | create solver children |
| `set(addr, **fields)` | the only write |
| `get(addr[, field])` | the only read — config fields and result members |
| `dataset(fields, *, axes=None, dims=None, units=None)` | build an analysis output (the `/3` container); axes order = array order |
| `remove(addr)` | delete (idempotent) |
| `import_material(name, rows, mode="iso", wl_unit="um")` | create a **user library** entry from n-k rows (the Studio New-material door); wavelengths in `nm` or `um` |
| `fit_material(name)` | fit a library material now (also lazy on run) → per-axis report |
| `get(material, "fit")` | the material card's plot data (raw + fitted curves + report); never fits |
| `run_fdtd(n_gpu, auto_grid)` / `build_fdtd(n_gpu, auto_grid)` / `run_mode(name, n_gpu)` | run (build = measurement, kept on the run history; `auto_grid=True` plans the spacing tables first) |
| `run_sweep(name, points=None)` | run a defined sweep → handle; `points=[i, …]` re-runs only those points from their own documents |
| `switch_to_edit()` | release the result binding (the GUI's Edit); model writes are refused while a result is bound |
| `build_structure(name)` | rebuild a structure's products (drift converge) |
| `run_analysis(name=None)` | run the document's recipe(s) (inputs from the document) |
| `save(path)` / `open(path)` | document commands |
| `list_library_materials()` | built-in + user library names |
| `genie.Drude / Lorentz` | pole value constructors for hand-built dispersive materials (§5.5) |

Terminal output is exactly five lines, ever: `submitted job {id}`,
`done job {id}: result saved`, `failed job {id}: {detail}`,
`canceled job {id}`, `analysis failed {name} job {id}: {detail}`. Failed or
canceled runs raise `GenieJobError` — one English fact sentence plus
the log tail.

### 5.7 What is deliberately not here

Attribute reads/writes (`genie.geometry`, `genie.fdtd.domain`,
`genie.xxx.yyy = 1`), model-method passthroughs, per-job result
selection, timeouts, validation verbs. Each had exactly one replacement
road in §§2–4 — the surface is small on purpose.
