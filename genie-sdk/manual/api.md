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
solvers, geometry, materials, sources, monitors, ports) is live in memory and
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

An FDTD index monitor samples `eps` and `mu` at staggered Yee positions.
The two point clouds can have different lengths. Use each quantity's own
coordinates, in metres, even for a point monitor.

```python
ix = genie.get("fdtd.ix", "result")
for key in ix.comps():
    values = ix.fields[key]
    xyz = ix.coords(key)
    print(key, values[0], xyz["x"][0], xyz["y"][0], xyz["z"][0])
```

Each value and its three coordinates share one sample index. The
`cell` axis in plots gives the sample number. An unrequested quantity
has a `None` attribute and is omitted from `.fields` and `.comps()`.
Asking for its coordinates raises `ValueError`. Rerun older jobs to read
index monitors stored with shared coordinates.

Result members per object kind are tabulated in §5.3; the return
objects in §5.4. Reading before anything ran — or after a new
submission invalidated the old batch — says so in one plain sentence.
For custom quantities such as a cavity's quality factor, use NumPy or an
analysis recipe (§4.3) that travels with the document.

#### 3.4.1 Signed transmission through a plane

Start in a fresh document. A pulse travels along −z through an empty
periodic cell. Its signed transmission should be close to −1 near the
carrier. The sign always follows the positive coordinate axis of the
monitor, regardless of which way the source points. The 12 µm path takes
about 40 fs. The 120 fs run captures the pulse before any reflection from
the far end can return.

```python
genie.add_solver(name="fdtd", type="fdtd")
bc = {side: dict(kind="periodic") for side in ("x_min", "x_max", "y_min", "y_max")}
for side in ("z_min", "z_max"):
    bc[side] = dict(kind="pml", layers=12, kappa_max=1., order=3, reflection=1e-8)
genie.set("fdtd", size=(240e-9, 240e-9, 40e-6), dx=20e-9, cfl=0.9,
          total_time=120e-15, auto_shutoff=0., boundary=bc)
genie.set("global_source", freq_center=200e12, freq_bw=100e12, delay=0.)
genie.fdtd.add_source(name="src", type="plane_wave")
genie.set("fdtd.src", center=(0., 0., 6e-6), propagation_axis="z",
          direction="-", power=1.)
genie.fdtd.add_monitor(name="tr", type="freq")
genie.set("fdtd.tr", center=(0., 0., -6e-6), size=(None, None, 0.),
          field="all", freq_center=200e12, freq_bw=30e12, freq_n=5)
genie.run_fdtd()
r = genie.get("fdtd.tr", "result")
T = genie.get("fdtd.tr", "transmission")
freqs, signed_T = r.freqs[r.valid], T[r.valid]
```

The one zero in `size` sets the plane normal. Record both tangential E
and both tangential H components. `field="all"` includes all four. The
solver integrates their net flow on one grid edge (§4.5). No mode
expansion or reference run is required.

- `r.flux` is the signed pulse energy spectrum through the plane in J/Hz.
  Waves crossing in opposite directions contribute with opposite signs.
- With a single plane wave, Gaussian beam or mode source, `r.source_flux`
  is the incident spectrum in J/Hz, positive along the launch direction.
  For a plane wave or beam it describes the prescribed wave in the
  reference medium (§4.6). `r.transmission` divides the measured net
  flux by this incident spectrum. A reflection on the same plane also
  affects this ratio. For separate incident and outgoing waves use modal
  ports (§4.5.1).
- `r.valid` marks the usable frequencies. The transmission array masks
  rows with an unresolved incident spectrum or incomplete recording.
  The incident power must exceed about 1.19 × 10⁻⁷ of its peak across
  the requested frequencies and the source carrier, even for a single bin.
  The source spectrum covers the emitted pulse even when a monitor
  selects only a later arrival. The ratio then describes that time window.
- `r.plane_attrs` includes `plane_axis` (0, 1 or 2), `plane_position` in
  meters, `source_kind`, `source_name`, `dt_s` and the recorded step
  interval `[window_start, window_stop)`. Check `windowed`, `early_stop`,
  `source_complete` and `window_complete` when diagnosing a result.
  A complete recording can still miss a late pulse. Check the time trace.

Multiple sources, soft sources and port excitations give a net flux on
ordinary planes. They have no default `source_flux`, `transmission` or
`valid` there. Results without the recorded plane spectrum still provide
their native fields. Rerun with a suitable monitor for the derived data.

### 3.5 Run again with a change

```python
genie.switch_to_edit()      # a finished run binds the model — release it first
genie.set("geometry.wg", size=(0.4e-6, 0.2e-6, 3e-6))
jid = genie.run_fdtd()
```

After a run the document holds a **result bound to the model**: while that
binding lasts, model writes (`set` / `add_*` / `remove` on geometry,
materials, sources, monitors, ports, solver fields, `build_fdtd(auto_grid=True)`)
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
record all six fields. A monitor can record 0 Hz. With `freq="center"`,
use an odd sample count. Only the positive center frequency is expanded.
With `freq="all"`, every sample needs a finite wavelength, so
`freq_center - freq_bw/2` must be strictly positive. For example, a
three-point band from 0 to 600 THz allows a center expansion at 300 THz.
Narrow the band to expand all three samples.

A standalone mode solve, an inline
expansion and a mode source use PEC on omitted transverse edges. A reference
takes its settings from the named mode solver. Set periodic edges explicitly
when reproducing an older periodic mode-source calculation.

A frequency plane selects whole cells by their centers along both transverse
axes. Its effective edges can move when the mesh changes. On a 20 nm grid
with an edge at zero, a centered 185 nm window selects ten cells and spans
200 nm. The expansion reports the selected edges and takes the positive
coordinate direction as the normal. Its net flux counts backward waves
with a negative sign.

Each component uses its own Yee positions. For example, on a z-normal
window of 9 × 7 cells inside the domain, Ex and Hy each have 10 x-edge
samples and 7 y-centers. Ey and Hx each have 9 x-centers and 8 y-edge
samples. Read each field with its own axes from `result.coords("Ex")` or
the corresponding component name. A full periodic span uses the first
edge once. A smaller window reaching the upper periodic boundary uses the
image of the global first edge, including the Bloch phase.

Time and frequency results keep the original Yee samples and component
coordinates. The plain monitor's `.flux` (§3.4.1) has units J/Hz. A mode
expansion with `.source_norm` reports `.flux` divided by that normalization
in the solver's raw DFT convention. Use the plain monitor for SI spectra.

For one face source, `e.flux` is the signed transmission at the selected
frequencies. The expansion uses the same validity test as the plane monitor,
including the full recorded band and the source carrier when you request
only the center frequency. Read `e.valid` for the per-frequency mask.
Invalid rows are masked in `.amplitudes`, `.powers`, `.residual` and `.flux`.
The source denominator, mode indices and power shares remain available.
A zero in a valid row is a measured zero.

`e.attrs["source_kind"]` identifies the excitation. For a single dipole,
`radiation` denotes a diagnostic scale. For multiple sources or a port
excitation the expansion retains raw projections, with `source_norm` and
`valid` both `None`. Read the port result for scattering coefficients.

For net flux and mode expansion, the solver uses the grid edge selected
along the plane normal (`e.attrs["plane_position"]` in meters). It keeps
the tangential H there and linearly interpolates each tangential E from
the two neighboring centers. For example, if the centers are 10 nm below
and 20 nm above the plane, the weights are 2/3 below and 1/3 above.
The raw plane result contains only the nearest E layer. To reproduce
the integral from recorded fields, also record a volume spanning both
centers and use each component's coordinates.

The solver uses the same rule across a periodic seam, applying the Bloch
phase only to samples taken from a periodic image. It applies no cosine
correction.

At a nonperiodic boundary with an E sample missing on one side, you can
still record raw fields. Flux and mode expansion require both sides and
raise an error there. Move the plane inward to an edge with both neighbors.

#### 4.5.1 Modal ports

**Development version, unreleased.** One FDTD run excites one mode at
one port. Reading the outgoing modes at every port gives one column of
the scattering matrix. Start with a fresh document for this example of
an empty rectangular guide with conducting side walls and absorbing ends.

```python
genie.add_solver(name="fdtd", type="fdtd")
pml = dict(kind="pml", layers=12, kappa_max=1., order=3, reflection=1e-8)
genie.set("fdtd", size=(1.2e-6, 560e-9, 32e-6), dx=40e-9, cfl=0.9,
          total_time=134e-15, auto_shutoff=0., boundary={"z_min": pml, "z_max": pml})
drive = dict(index=0, power=1., phase=0.65, delay=0.,
             freq_center=200e12, freq_bw=40e12, freq_n=3)
genie.fdtd.add_port(name="p1")
genie.set("fdtd.p1", center=(0., 0., -800e-9), size=(None, None, 0.),
          direction="+", n_modes=1, excitation=drive)
genie.fdtd.add_port(name="p2")
genie.set("fdtd.p2", center=(0., 0., 800e-9), size=(None, None, 0.),
          direction="-", n_modes=1)
genie.run_fdtd()

p2 = genie.get("fdtd.p2", "result")
ok = p2.valid
freqs = p2.freqs[ok]
s11 = genie.get("fdtd.p1", "s")[ok, 0]
s21 = p2.s[ok, 0]
R, T = abs(s11)**2, abs(s21)**2
```

**Placement.** The zero in `size` sets the normal axis. Each transverse
span can cover the physical domain (`None`) or a positive window in meters.
Place the entire window in a straight, uniform, lossless lead. If the
lead is anisotropic, its material tensors must have no coupling between
axial and transverse components. Choose nondegenerate propagating modes
that remain orthogonal on the window across the measurement band.
The four transverse `boundary` edges apply to the mode calculation.
Omitted edges are perfect electric conductors (PEC). PML is allowed
on the FDTD domain only. Rotated ports are unsupported.

`direction` points **into** the device along the normal. Here p1 looks
toward +z and p2 toward −z. The normal coordinate of `center` selects
the measurement plane on a grid edge. Leave room on both sides for the
neighboring Yee samples.

The mesh can be nonuniform. At the driven port, the solver searches
outward from the measurement plane, opposite to `direction`. It leaves
at least two whole cells between that plane and the launch cell. On a
uniform mesh the nearest launch center is 2.5 cell widths away.

The source applies one correction at the cell center for tangential E
and one at the upstream edge for tangential H. The two cells sharing
that edge must have equal widths along the normal. The solver selects
the first suitable location in the straight lead before the PML. The
source must also clear all port measurement planes. If no location
fits, extend the lead or add a locally uniform section to the mesh.

Read the actual measurement coordinate in meters from
`p2.attrs["plane_position"]`. In this example p1 is driven, so
`genie.get("fdtd.p1", "result").attrs["source_position"]` gives the
launch coordinate.

**Excitation.** Exactly one enabled port has an `excitation` dictionary.
Use `{}` for defaults or `None` for a receiving port. Disable ordinary
sources in a port run. Ordinary monitors may coexist with ports. The
monitor name `ports` is reserved in these runs.

- `n_modes` gives the number of modes per port (default 1). The optional
  `n_ref` sets the mode search index. The driven `index` starts at 0 and
  must be less than that port's `n_modes`.
- `power` sets the nominal incident power in watts (default 1), `phase`
  is in radians (default 0), and `delay` is in seconds. Missing
  `freq_center`, `freq_bw` and `delay` come from `global_source`.
- All ports sample the same frequencies in Hz. Set `freq_n=1` for the
  center only, or choose a larger odd count covering
  `freq_center ± freq_bw/2`. Keep the pulse bandwidth and lower frequency
  positive. The default count comes from `global_monitor.freq_n`.

**Reading a column.** Arrays `a` (inward wave), `b` (outward wave) and
`s` (complex scattering coefficient) have shape `(frequency, mode)`.
Each `s` divides the outgoing amplitude by the **measured** inward
amplitude of the driven mode at its measurement plane. Rows with an
unresolved denominator have `valid=False` and are masked in `s`.
Here R and T are the reflected and transmitted power fractions in mode 0.
The sign of `flux` follows the positive coordinate axis at either port.
`residual` is that signed flux minus the flux carried by the selected modes.

For the reverse column, keep the same directions and move the excitation.

```python
genie.switch_to_edit()
genie.set("fdtd.p1", excitation=None)
genie.set("fdtd.p2", excitation=drive)
genie.run_fdtd()
s12 = genie.get("fdtd.p1", "s")[:, 0]
```

### 4.6 Global source and global monitor

Shared excitation / shared measurement spectrum, held once at document
level:

```python
genie.set("global_source", freq_center=300e12, freq_bw=60e12)
genie.set("global_monitor", spectrum_from_source=False,
          freq_center=300e12, freq_bw=120e12, freq_n=201)
```

`global_source` carries the genuinely shared trio — `freq_center`,
`freq_bw`, `delay`. Each source has its own `phase` (rad). Plane waves, Gaussian
beams and mode sources use `power` (W, positive, default 1). This is the
nominal peak cycle-averaged incident power through the injection aperture,
per cell for periodic simulations. The pulse envelope has unit peak.
For example, `power=0.001` sets 1 mW. Doubling power multiplies the fields
by √2. At fixed power, changing the illuminated area or incidence angle can
change the field strength. Use a phase shift of π for a sign flip.
Only soft sources use `amplitude`. Old amplitude values on plane, beam and
mode sources have no general conversion to watts. Specify the intended power.

Plane waves and Gaussian beams each have an optional `reference_index`.
The reference medium sets the incident E and H fields, their power
normalization and the Bloch wavevector when `from_source=True`. It leaves
the model materials unchanged.

- Leave the field blank (`None`) to use the material on a uniform isotropic
  source plane, including its dispersion. On a nonuniform or anisotropic
  plane the solver uses vacuum. At job completion, the terminal identifies
  the job and source that used this fallback, including each sweep point.
  The warning leaves the job status unchanged.
- Set a finite positive index `n` to prescribe a nondispersive, nonmagnetic
  medium with εᵣ = n² and μᵣ = 1. For example, `reference_index=1` always
  selects vacuum, even inside glass.

```python
genie.set("fdtd.src", reference_index=1.5)
genie.set("fdtd.src", reference_index=None)  # restore automatic selection
```

A mismatch with the modeled cross section can generate backward waves.
Use a mode source to excite a particular eigenmode of the actual section.
For example, launch along +z in a 2 µm wide window centered at x = 0.2 µm.
The window spans the full y axis.

```python
genie.fdtd.add_source(name="launch", type="mode")
genie.set("fdtd.launch", propagation_axis="z",
          center=(0.2e-6, 0., 0.), size=(2e-6, None, 0.))
```

The solver selects whole Yee cells by their centers and solves the mode
on those grid edges. Omit `size` for the full section. The mode boundary
conditions apply only to the mode solve. The device has no new walls at
the window edges. Leave enough room for the field to decay there to limit
diffraction. Specify `propagation_axis` explicitly when one axis spans
the full section.

For a plane wave with one null size slot, that axis is the plane normal.
Specify `propagation_axis` when the aperture leaves the normal ambiguous
(default `"z"`). A soft source accepts three real components or three
complex `[real, imaginary]` pairs.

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

Every geometry, material, source, monitor, port and mesh takes an `enabled`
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

For FDTD, `ppw` is the target number of cells per material wavelength.
It defaults to 14. Enter a positive integer or a parameter expression
that evaluates to one. For a model with an active source or excited port,
try a finer mesh and inspect the preview before running.

```python
genie.set("fdtd", ppw=28)
genie.build_fdtd(auto_grid=True)
genie.run_fdtd()  # reuse the previewed tables
```

In Studio, set **Points per wavelength** under **Base mesh**, then choose
**Auto** or click **Rebuild auto mesh**. Changing `ppw` alone leaves manual
steps and stored segment tables unchanged. Use `genie.run_fdtd(auto_grid=True)`
to plan and run in a single job. Each new plan replaces all three base axes
and keeps named refinements. A local absolute step cannot be coarser than
the finest base segment it overlaps. A factor follows the new base step.

The planner uses the shortest source wavelength in vacuum and estimates
the refractive index from the electric and magnetic material response
over the source band. It targets a step of λ₀ / (ppw × n) with a growth
rate of 1.2. Integer cell counts and transitions change the actual steps.
Higher values can increase memory and run time substantially. Compare a
quantity of interest at successive resolutions to check convergence.
Previews require the gateway and appear in the document's run history.
Offline, specify manual steps or tables.

### 4.9 RCWA for periodic structures

Start in a new document. Define the unit cell with two in-plane vectors
in metres. The structure repeats in both directions. Light enters from
the top (+z). By default the stack spans all enabled geometry, with
vacuum beyond its two outer faces.

```python
genie.add_solver(name="rcwa", type="rcwa")
genie.add_material(name="si", type="const")
genie.set("material.si", eps=12.0)
genie.add_geometry(name="rod", type="cylinder")
genie.set("geometry.rod", material="si", center=(0, 0, 0),
          radius=200e-9, height=500e-9, priority=1)
genie.set("rcwa", center=(0, 0, 0), l1=(1e-6, 0), l2=(0, 1e-6),
          truncation={"n": 10}, z_slice_tolerance=5e-9,
          wavelength=[1.5e-6, 1.55e-6, 1.6e-6],
          incidence_theta=[0, 20], incidence_phi=[0, 45, 90])
jid = genie.run_rcwa()
r = genie.get("rcwa", "result")
print(r.T.shape)                    # (3, 2, 3, 2)
print(r.T[:, 1, 1, 0])              # theta=20°, phi=45°, s input
zero = r.order(0, 0)
print(zero.transmission.propagating, zero.T)
print(zero.reflection.theta, zero.transmission.theta)
print(zero.transmission.jones_sp[..., 1, 0])  # s input to p output
print(zero.transmission.jones_xy[..., 1, 0])  # X input to Y output
```

For a semi-infinite glass substrate, add the following before the run.
The rod above ends at −250 nm. The glass starts there and continues
below the lower calculation plane at −500 nm.

```python
genie.add_material(name="glass", type="const")
genie.set("material.glass", eps=2.25)
genie.add_geometry(name="base", type="box")
genie.set("geometry.base", material="glass", center=(0, 0, -750e-9),
          size=(1e-6, 1e-6, 1e-6))
genie.set("rcwa", z_range=(-500e-9, 500e-9), wavelength=[2.1e-6, 2.2e-6, 2.3e-6])
```

- `z_range=(z_min, z_max)` gives the two reference planes in metres.
  Set `z_range=None` to restore the automatic range. The Studio field
  uses µm and accepts a pair such as `-0.5, 0.5`. Clear it for Auto.
- The solver extends the medium immediately **outside** each plane to
  infinity. A solid ending at the plane from inside stays finite.
  An uncovered face gives vacuum. At an overlap the highest priority
  wins, with the later structure winning ties. Each exterior must be
  uniform over the whole cell, isotropic and lossless. Both relative
  permittivity and relative permeability must be positive at every
  wavelength. Magnetic media are supported. Set `mu` on the material.
  If a face fails these checks, Studio identifies the superstrate
  (top) or substrate (bottom). Check the material or move the
  corresponding plane into a uniform region.
- Moving a plane within its uniform medium changes the propagation
  phase. Use the same reference planes when comparing Jones matrices.
- `center` sets the cell centre, with z fixed at zero. The vectors can
  be oblique. The default is a 1 µm square centred at the origin.
  Higher `priority` wins in an overlap.
- `truncation={"n": 10}` (default) selects a disk of reciprocal vectors
  with radius 2π times the positive integer `n` divided by the square
  root of the cell area. A square cell at `n=10` keeps 317 orders.
  For separate limits on the two reciprocal axes, use
  `genie.set("rcwa", truncation={"n1": 10, "n2": 10})` before running.
  This keeps 441 orders. Either limit may be zero. Each assignment
  replaces the complete selection. Check `len(r.orders)` after the run.
- The SDK builds the stack from the enabled geometry at each sweep
  point. Flat extrusions keep their exact end faces. A sphere is split
  at its equator and refined until each midpoint section meets the
  radial error tolerance. Tilted sections use projected face heights
  and a conservative half-layer thickness bound. `z_slice_tolerance`
  is in metres (default 5 nm). Inspect `r.z_cuts` to see the actual
  partition. Check convergence by changing the tolerance and the
  truncation separately.
- `wavelength`, `incidence_theta` and `incidence_phi` each accept a scalar
  or a nonempty one-dimensional array. Every combination is evaluated,
  even for arrays of equal length. A single value keeps a length-one axis.
  Vacuum wavelengths are positive, strictly increasing and in metres (default 1.55 µm).
  Angles are in degrees and keep their input order. Both default to zero.
  The polar angle in the upper medium runs from normal incidence up to, but excluding, 90°.
  Azimuth starts at +x towards +y and can be negative. At normal incidence
  it sets the s,p reference axes for that direction.
- `R`, `T` and `A` use wavelength × incidence_theta × incidence_phi ×
  pol_in, with s then p in the last axis. `R_orders` and `T_orders` insert
  the diffraction order before pol_in. `order(m, n)` selects one order by
  integer indices. Both sides share `kx` and `ky`. Read `kz`, `theta`,
  `phi` and `propagating` on `reflection` or `transmission`. The same
  order can propagate on only one side. Each `kz` points outward, along
  +z in reflection and −z in transmission. Rerun older RCWA jobs to
  obtain separate directions for each side.
- `reflection` and `transmission` each expose complex `jones_sp` and
  `jones_xy` matrices, indexed by output then input. Each ray has its
  own s,p frame. The s axis is normal to the plane of incidence, and
  the tangential p component points along the in-plane wavevector on
  both sides. X,Y rotate from the sample axes into each ray's transverse
  plane, preserving the polarization ellipse. These axes coincide with
  the sample axes at normal incidence. Evanescent orders retain `jones_sp`
  and have zero normal power, undefined outgoing angles and undefined
  `jones_xy`. Phases use exp(−iωt), the cell centre in xy, the top face
  for reflection and the bottom face for transmission.
- Jones amplitudes describe the electric field. Power uses the normal
  energy flux, proportional to Re(kz)/μ for a unit field. The SDK
  includes the incident-to-transmitted permeability ratio when
  computing transmission for any polarization.

To scan the two angles independently, you can also pass NumPy arrays.
For example, before running, use `genie.set("rcwa", incidence_theta=np.linspace(0, 20, 11), incidence_phi=np.arange(0, 91, 15))`
after importing `numpy as np`. This gives 77 angular combinations per wavelength.

Select the incident polarization **after** the run. The same result supports
any normalized superposition, including a relative phase between components.

```python
print(r.polarization("s").T)                # wavelength × theta × phi
print(r.polarization("unpolarized").R)      # equal s,p power average
q = r.polarization([1, 1j], basis="xy")
zero = q.order(0, 0)
print(zero.transmission.amplitude, zero.transmission.phase)
```

Use `"s"`, `"p"`, `"x"`, `"y"` or `"unpolarized"`, or supply two complex
components in `basis="sp"` (default) or `basis="xy"`. The SDK normalizes
the vector and combines the complex fields before computing power.
`amplitude`, `phase` (radians) and `power` resolve outgoing s,p components.
Unpolarized light has no single field amplitude or phase.

Use `analyzer` to select the outgoing polarization on both sides. The
selection applies separately to each outgoing ray in its own frame.

```python
cross = r.polarization("x", analyzer="y")
print(cross.R, cross.T)               # sum over all orders
zero = cross.order(0, 0)
print(zero.T, zero.transmission.amplitude, zero.transmission.phase)

q = r.order(0, 0).polarization([1, 1j], basis="xy", analyzer=[1, -1j])
print(q.R, q.T)
print(r.polarization("unpolarized", analyzer="x").T)
```

The analyzer accepts `"s"`, `"p"`, `"x"`, `"y"` or a complex pair. Named
states select their own frame. A pair uses `basis` by default. Set
`analyzer_basis="xy"` to analyze in X,Y while supplying the input in s,p.
For normalized input a and analyzer b, the detected field is b† J a.
Each order has one amplitude, phase and power. An evanescent order has
zero power and an undefined X,Y amplitude. For unpolarized input the SDK
averages the two detected powers and reports NaN for amplitude and phase.

`R` and `T` are fractions of total incident power. The analyzer can block
part of the outgoing light, so the channel has no `A`. For absorption,
select the input alone, for example `r.polarization("x").A`.

Select the solver in Studio and choose **Plot**. The first plot shows
total transmittance for unpolarized light. Sweep the wavelength or an
angle on the x axis. Set a second axis to y for a map. Other axes start
at the first sample you supplied.

To measure cross-polarized transmission, choose **X** under **Incident**
and **Y** under **Analyzer**. Choose an individual order or **By order**
to compare orders. **Custom** takes two relative amplitudes and the
phase of the second component relative to the first in degrees. Changing
these settings reads the stored result without running the solver again.
For the phase of a coherent channel, choose a transmission or reflection
amplitude and select **phase** under **Component**.

An analysis can return
`r`, a single order or a polarization channel directly to store the spectra
with labelled axes.
For a sweep, `sw.get("rcwa")` stacks matching spectra. If the retained
orders differ, select a common order in an analysis before stacking.
For a named instance use the same name in `run_rcwa("probe")` and
`get("probe", "result")`.

### 4.10 EIGEN for periodic slabs

Use EIGEN to find outgoing modes without an incident wave. In a new
document, this example scans seven wavevectors through the Γ point
for a film on a substrate. The lower reference plane touches the
substrate. Both in-plane directions are periodic and z is open.

```python
genie.add_solver(name="bands", type="eigen")
genie.add_material(name="core", type="const")
genie.set("material.core", eps=9.0)
genie.add_material(name="base", type="const")
genie.set("material.base", eps=4.0)
genie.add_geometry(name="film", type="box")
genie.set("geometry.film", material="core", center=(0, 0, 0),
          size=(1e-6, 1e-6, 500e-9))
genie.add_geometry(name="support", type="box")
genie.set("geometry.support", material="base", center=(0, 0, -500e-9),
          size=(1e-6, 1e-6, 500e-9))
genie.set("bands", l1=(400e-9, 0), l2=(0, 400e-9),
          z_range=(-250e-9, 250e-9), truncation={"n": 1},
          kx=[-1.38e6, -8.2e5, -4.4e5, 0, 4.4e5, 8.2e5, 1.38e6], ky=0,
          frequency_range=(93e12, 106e12), decay_range=(30e12, 42e12),
          integration_points=256)
genie.save("film.gensim")
jid = genie.run_eigen("bands")
s = genie.get("bands", "result")
for x, y, point in zip(s.kx, s.ky, s.results):
    print(x, y, point.frequency, point.q_factor)
    print(point.contour_points, point.verification_points, point.frequency_drift)
```

- Cell vectors, z limits, slicing tolerance and truncation formats follow §4.9.
  EIGEN defaults to circular truncation with `truncation={"n": 8}`. Check
  convergence at higher orders when measuring small mode splittings.
  Use a uniform exterior on each side. EIGEN checks both media across the
  complex search window. A material pole or an unsupported exterior can
  invalidate the window.
- Enter laboratory `kx` and `ky` in **rad/m**. Equal-length vectors pair
  by position. A scalar stays fixed along the path. Repeated points keep
  their original positions. The default is (0, 0).
- Both ranges are increasing pairs in **Hz**. The complex frequency is
  `frequency − i decay`. Positive decay describes loss. The default window
  is 180–220 THz in frequency and 0–10 THz in decay. Studio displays THz.
- `integration_points` sets the **base** number of global samples per
  distinct wavevector. Enter an integer of at least 32 (default 256).
  The rectangle and both sides of diffraction branch cuts share this count.
  If verification needs more samples, the solver can refine once, adding
  at most 96 points per affected region and at most the base count in total.
- `point.contour_points` counts all global samples, including refinement.
  `point.verification_points` counts samples on all local circles, eight per
  circle. Degenerate modes can share a circle. Rejected candidates also count.
  Add the two fields for the total cost at that wavevector. For example,
  256 base points, 32 extra global points and six circles cost 336 solves.
  Count repeated wavevectors only once when adding up the cost of a path.
- `point.frequency_drift` has one row per mode. The three columns give
  absolute differences in complex frequency (Hz) between the final estimate
  and estimates from subsets of size `N // 2`, `N // 4` and `N // 8`.
  Here `N = integration_points`. These checks reuse the original sampled
  fields. NaN indicates no usable match. Small changes suggest numerical
  stability but cannot establish that all modes were found. Earlier archives
  without these diagnostics return `None` for both new fields.
- `s.results[i]` contains the modes found at point `i`. An empty window
  returns zero modes. A failed search reports an error. Each mode has a
  complex `frequency`, a frequency `uncertainty` in Hz, a `q_factor` and a
  `linewidth_status` of `decaying`, `growing` or `unresolved`. Only a resolved
  decaying mode has a numerical Q. An unresolved linewidth does not prove a BIC.
- `point.field` contains normalized tangential electric-field coefficients,
  indexed by local mode, bottom/top, x/y and Fourier order (`s.orders`).
  Each eigenfield has an arbitrary global phase. Point indices start at zero.
  `s.mode_count` counts modes at each k. The packed arrays such as
  `s.frequency` use the slices `s.mode_offsets[i]:s.mode_offsets[i+1]`.
- Open **Plot** on the solver to inspect frequency, decay or Q by path
  index. **Points** shows the raw modes. Choose **Tracked bands** to
  connect unique matches between adjacent points. Hover over **K point**
  for sample counts and **Local mode** for frequency drift. A missing value or
  ambiguous match breaks the line. Degenerate groups stay as points.
- In analysis outputs and parameter sweeps, mode rows are padded with NaN
  to a common width. Use `mode_count` to identify the valid rows. A
  completely empty scan keeps its path and counts.

**Tracking bands**

```python
ids = s.track_bands()
for i, point in enumerate(s.results):
    a, b = s.mode_offsets[i:i+2]
    print(i, ids[a:b], point.frequency)
```

Each entry of `ids` labels the corresponding mode in `s.frequency`.
IDs start at zero and identify continuous segments along this scan.
Overlapping frequency uncertainties form a group with one ID. A zero
field or a group with too few independent fields gets −1.

Tracking compares the complex fields on both faces across all orders.
Each direction in a group must project more than half its squared norm
onto the matching group, with a unique candidate in both directions.
By default, frequency and decay can each change by up to half their
respective search widths. Use `s.track_bands(max_step=2e12)` to limit the
distance in the complex frequency plane to 2 THz instead. Repeated
adjacent wavevectors require equal frequencies.

Field overlap is a guide. Different modes can have similar fields on the
two faces. Sample more k points near a crossing to check the assignment.

### 4.11 DGTD for three-dimensional time-domain fields

Declare a DGTD solver to evolve Maxwell fields on discontinuous elements.
Each element has its own field polynomial. Adjacent elements exchange the
tangential electric and magnetic traces through a numerical flux.
Geometry, materials and coordinate frames belong to the shared model.
Each solver owns its domain, sources, refinements, monitors and ports.

This empty-cell example measures a normally incident pulse in vacuum.
The two transverse directions are periodic. The two outer layers along
the propagation axis absorb outgoing waves. All three transmission
samples should be close to one.

```python
genie.add_solver("dgtd")
wall = {a + side: {"kind": "periodic"} for a in "xy" for side in ("_min", "_max")}
for side in ("z_min", "z_max"):
    wall[side] = {"kind": "pml", "layers": 6, "reflection": 1e-6}
genie.set("dgtd", element="hex", degree=4, flux="upwind", precision="single",
          size=(0.5e-6, 0.5e-6, 4e-6), dx=0.25e-6, boundary=wall,
          total_time=140e-15, auto_shutoff=0.0, cfl=0.85)
genie.dgtd.add_source("incident", "plane_wave")
genie.set("dgtd.incident", center=(0, 0, -1e-6), propagation_axis="z",
          freq_center=2e14, freq_bw=6e13, power=1.0)
genie.dgtd.add_monitor("out", "freq")
genie.set("dgtd.out", center=(0, 0, 1e-6), size=(None, None, 0),
          field="all", freq_center=2e14, freq_bw=2e13, freq_n=3)
job = genie.run_dgtd(n_gpu=1)
print(genie.get("dgtd.out", "transmission"))
```

| Setting | Choices | Meaning |
|---|---|---|
| `element` | `"hex"` (default), `"tet"` | Aligned hexahedra or a geometry-conforming tetrahedral mesh. The latter needs Netgen on the compute node. |
| `degree` | 1–6 for hex, 1–4 for tet, default 3 | Polynomial degree within an element. Raising the degree increases the work per element and reduces the stable time step. |
| `flux` | `"upwind"` (default), `"central"` | Upwind damps jumps in the tangential fields. Tetrahedra at absorbing layers retain interface damping with either choice. |
| `precision` | `"single"` (default), `"double"` | Precision of the GPU field state. Frequency monitors accumulate in complex double precision. |

Set `dx`, `dy`, `dz` or spacing tables to the **element size** in metres.
For example, degree 3 puts four interpolation nodes along each hex edge.
Use `genie.dgtd.add_mesh(name)` for each region of interest and set its
center, size, factors and growth rate. Hex refinements extend across
the corresponding coordinate planes. On sloping and curved interfaces
the solver estimates material fractions in each nodal control volume.
Resolve thin layers explicitly and check convergence.

Tetrahedral refinements are local and use the smallest requested spacing.
The mesher fits flat triangles to curved surfaces and reduces the target
edge length near a point source to one third of the base size. Both meshes
use a global time step. A tiny sliver can dominate runtime. Compare the
total solve times at the accuracy you need, including mesh generation.

Absorbing layers extend beyond the physical box. Continue a straight
lead to the box boundary. If its material tensor couples the face normal
to a tangential component, that face uses a graded scalar absorber.
Increase its thickness and measure the residual reflection. For a rotated
dispersive medium, assign a matrix frame to the geometry and specify the
electric and magnetic poles along the material axes. The instantaneous
permittivity and permeability tensors must be positive definite.

Plane waves, Gaussian beams and modes inject through interior faces.
Gaussian beams use a forward angular spectrum at the carrier frequency.
For broadband pulses check the reverse power across the band. Frequency
planes use collocated quadrature points within the requested window.
Use the component coordinates returned with the monitor to plot a cut.

Use `genie.build_dgtd(auto_grid=True)` to preview a wavelength-based
mesh and store the editable spacing tables. Use `genie.run_dgtd(auto_grid=True)`
to plan and solve in one job. To select a named instance use
`genie.run_dgtd(name="guide")`. Use the same monitor and port reads as
in §§3.4 and 4.5.1. Electric and magnetic DG fields share sample times.
For a straight port, leave space for an interior source face behind
the reference plane. Test convergence by varying mesh size, degree,
absorbing thickness and observation time.

## 5. Reference

### 5.1 Addresses

```
<family>.<name>       top-level objects
fdtd / dgtd / mode / rcwa / eigen    a solver itself
<solver>.<name>       the solver's children (sources, monitors, ports, meshes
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
| `add_solver(name=None, type=None)` | fdtd \| dgtd \| mode \| rcwa \| eigen |
| `<solver>.add_source(name, type)` | plane_wave \| soft_source \| gaussian_beam \| mode |
| `<solver>.add_monitor(name, type)` | time \| freq \| index |
| `<solver>.add_port(name)` | FDTD or DGTD modal port (§4.5.1) |
| `<solver>.add_mesh(name)` | — |

### 5.3 Result members (the second table of `get`)

| object | members |
|---|---|
| monitor | `result` (whole object); `expansion` (if mode expansion was set); field components (`Ex`…`Hz`, `eps`, `mu`); time and frequency monitor axes (`freqs`, `time`, `x`, `y`, `z`); scalar facts (`n_freqs`, `n_samples`, `shape`). Frequency planes can also provide `flux`, `plane_attrs`, `source_flux`, `transmission` and `valid` (§3.4.1) |
| EIGEN solver | `result` → EigenSweep (§4.10) |
| RCWA solver | `result` → RcwaResult (§4.9) |
| mode solver | `modes` → the ModeSweepResult container |
| modal port | `result` → PortResult, or any of its fields listed below |
| analysis | `output` → the Dataset stored in `analysis/<name>.h5` (the same `/3` container as monitor results) |

Config fields answer first; a miss on both tables lists both menus.

### 5.4 Result objects

| object (returned by) | fields |
|---|---|
| freq result (`get(mon, "result")`) | `.freqs`, `.fields {component: **true dims** `(n_f, *spatial)`}`, `.dims {component: [axis, ...]}`, `.coords(comp) {axis: exact sample coordinates}`, `.units`, `.x/.y/.z` (nominal, first component), `.shape` ("point"/"line"/"surface"/"volume"), `.n_freqs`, `.n_positions`. For a measured plane, `.flux` and `.plane_attrs`. With one face source, `.source_flux`, masked `.transmission` and `.valid` |
| time result | `.time` (electric reference in s), `.fields` (true dims `(n_t, *spatial)`), `.dims`, `.coords(comp)`, `.units`, `.n_samples`, `.x/.y/.z`, `.shape` |
| index result | `.eps`, `.mu` (one-dimensional samples), `.coords("eps")` or `.coords("mu")` (per-sample x, y, z), `.comps()`, `.shape` (requested geometry) |
| `EigenSweep` | `.kx`, `.ky`, `.results`, `.mode_count`, `.frequency`, `.q_factor`, `.linewidth_status`, `.field`, `.uncertainty`, `.orders`, `.contour_points`, `.verification_points`, `.frequency_drift`, `.track_bands()` (§4.10) |
| `RcwaResult` (`get("rcwa", "result")`) | `.wavelengths`, `.incidence_theta`, `.incidence_phi`, `.domain`, `.z_cuts`, `.layer_thickness`, `.orders`, `.R`, `.T`, `.A`, `.R_orders`, `.T_orders`, `.order(m, n)`, `.polarization(...)`, `.reflection`, `.transmission` (§4.9) |
| `ModeSweepResult` (`get(mode, "modes")`) | `.wavelengths`, `.n_lambdas`, `.sorted_by`, `len`/`[i]`/iterate → per-λ entries |
| per-λ mode entry | `.neff (n,)`, `.fields {component: (n, N1, N2)}` (delivery frame, unit-power), `.coords`, `.wavelength`, `.modes[i]` (one mode: `.neff` scalar, `.fields`), `.delivery` / `.cross_section` (frames with edges + transform) |
| `ModeExpansionResult` (`get(mon, "expansion")`) | `.freqs`, `.wavelengths`, `.neff`, `.amplitudes`, `.powers`, `.fractions`, `.residual`, `.flux`, `.source_norm`, `.valid`, `.attrs` |
| `PortResult` (`get(port, "result")`) | `.freqs`, `.neff`, `.a`, `.b`, `.s`, `.valid`, `.flux`, `.residual`, `.input_port`, `.input_mode`, `.attrs` |
| analysis output (`get(analysis, "output")`) | the `Dataset`: `.fields {quantity: array}`, `.dims {quantity: [axis, ...]}`, `.coords(quantity) {axis: values}`, `.units` — the same surface as a monitor result |

#### Sample times and frequency-domain phase

DGTD samples both fields at `n * dt`. In FDTD, at the start of step
`n`, the electric field is at `n * dt` and the
magnetic field is at `(n - 0.5) * dt`. The shared `.time` array gives the
electric reference even for a magnetic-only monitor. Use the component's
own times when plotting or transforming a field. The half step always
uses the solver's `dt`, even when the monitor records every eighth step.

For a point monitor named `pt` that records `Hy` at every step, this
reproduces the unwindowed frequency sample at 300 THz over the same run.

```python
import numpy as np
from genie.core.results import axes_of

r = genie.get("fdtd.pt", "result")
t = axes_of(r, "Hy")["time"]
hy = r.fields["Hy"]
sample = np.sum(hy.conj() * np.exp(2j * np.pi * 300e12 * t))
```

The frequency monitor uses the complex conjugate of the returned trace
and the positive exponential shown above. With apodization, multiply
each term by the window weight for the same absolute step `n`. The result
is a discrete sum with no `dt` factor. Downsampling a trace drops terms
from that sum.

Earlier files can lack the magnetic time axis. In that case `axes_of`
falls back to the shared reference. For absolute phase comparisons,
rerun those jobs with the updated solver.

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
| `<solver>.add_source / add_monitor / add_port / add_mesh` | create solver children |
| `set(addr, **fields)` | the only write |
| `get(addr[, field])` | the only read — config fields and result members |
| `dataset(fields, *, axes=None, dims=None, units=None)` | build an analysis output (the `/3` container); axes order = array order |
| `remove(addr)` | delete (idempotent) |
| `import_material(name, rows, mode="iso", wl_unit="um")` | create a **user library** entry from n-k rows (the Studio New-material door); wavelengths in `nm` or `um` |
| `fit_material(name)` | fit a library material now (also lazy on run) → per-axis report |
| `get(material, "fit")` | the material card's plot data (raw + fitted curves + report); never fits |
| `run_eigen(name="eigen")` | search a periodic slab for outgoing modes on CPU (§4.10) |
| `run_rcwa(name="rcwa")` | run a periodic cell on CPU and save its result (§4.9) |
| `run_dgtd(name="dgtd", *, n_gpu=None, auto_grid=False)` / `build_dgtd(name="dgtd", *, n_gpu=None, auto_grid=False)` | solve or preview the selected DG mesh (§4.11) |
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
