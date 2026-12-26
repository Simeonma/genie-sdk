// Each tab owns its display choices. Only the worker reads or projects fields.
import { el } from "../modules/util.js";

export function plotSelect(opts, val, onchange, aria) {
  const s = el("select", "mtx-sel");
  if (aria) s.setAttribute("aria-label", aria);
  for (const [value, text] of opts) s.add(new Option(text, value));
  s.value = val == null ? "" : String(val);
  s.addEventListener("change", () => onchange(s.value));
  return s;
}

const QUANTITIES = [
  ["T", "Transmittance (T)"], ["R", "Reflectance (R)"], ["A", "Absorptance (A)"],
  ["transmission.amplitude", "Transmission amplitude"],
  ["reflection.amplitude", "Reflection amplitude"],
  ["transmission.jones_sp", "Jones T · s/p"], ["reflection.jones_sp", "Jones R · s/p"],
  ["transmission.jones_xy", "Jones T · X/Y"], ["reflection.jones_xy", "Jones R · X/Y"],
  ...[["transmission", "Transmitted"], ["reflection", "Reflected"]].flatMap(([side, label]) => [
    [side + ".theta", label + " angle θ (°)"], [side + ".phi", label + " azimuth φ (°)"],
    [side + ".propagating", label + " propagating orders"], [side + ".kz", label + " kz (rad/m)"],
  ]),
  ["kx", "kx (rad/m)"], ["ky", "ky (rad/m)"], ["m", "Order index m"], ["n", "Order index n"],
];

export function rcwaQuantity(field) {
  if (field === "R_orders") return "R by order";
  if (field === "T_orders") return "T by order";
  return QUANTITIES.find(([key]) => key === field)?.[1] || field;
}
const STATES = [["s", "s"], ["p", "p"], ["x", "X"], ["y", "Y"], ["custom", "Custom…"]];

export function newRcwaPlot() {
  const state = (kind) => ({ kind, basis: "sp", a: 1, b: 1, phase: 0 });
  return { order: "total", incident: state("unpolarized"), analyzer: state("none") };
}

function options(p) {
  const field = p.sel.field;
  const power = field === "T" || field === "R";
  const absorption = field === "A";
  const amplitude = field.endsWith(".amplitude");
  const indices = field === "m" || field === "n";
  const { order, incident, analyzer } = p.rcwa;
  return {
    power, absorption, amplitude, indices,
    order: indices ? "each" : absorption ? "total" :
      (!power && order === "total") ? "0,0" : order,
    incident: amplitude && incident.kind === "unpolarized" ? "s" : incident.kind,
    analyzer: absorption ? "none" : amplitude && analyzer.kind === "none" ? "s" : analyzer.kind,
  };
}

export function rcwaSelection(p) {
  const o = options(p);
  const selection = { order: o.order.includes(",") ? o.order.split(",").map(Number) : o.order };
  if (o.power || o.absorption || o.amplitude) {
    for (const key of ["incident", "analyzer"]) {
      const kind = o[key];
      const { basis, a, b, phase } = p.rcwa[key];
      if (kind !== "none") selection[key] = kind === "custom" ? { basis, a, b, phase } : kind;
    }
  }
  return selection;
}

export function rcwaCaption(p) {
  const { order, incident, analyzer } = rcwaSelection(p);
  const state = (s) => {
    if (typeof s === "string") return ({ x: "X", y: "Y", unpolarized: "Unpolarized" })[s] || s;
    return (s.basis === "xy" ? "X/Y" : "s/p") + " [" + s.a + ", " + s.b + " ∠ " + s.phase + "°]";
  };
  const parts = [order === "total" ? "All orders" : order === "each" ? "By order" : "(" + order.join(", ") + ")"];
  if (incident) parts.push(state(incident) + (analyzer ? " → " + state(analyzer) : ""));
  return parts;
}

function control(label, input) {
  const box = el("label", "viz-control");
  box.append(el("span", "", label), input);
  return box;
}

const EIGEN_FIELDS = { frequency: "Frequency (THz)", decay: "Decay (THz)", q_factor: "Q factor" };

export function eigenQuantity(field) { return EIGEN_FIELDS[field]; }

// An ID shared by multiple modes describes a subspace, with no unique row.
export function eigenBandRows({ mode_offsets, band_ids }, index) {
  const rows = new Map();
  for (let j = mode_offsets[index]; j < mode_offsets[index + 1]; j++) {
    const id = band_ids[j];
    if (id >= 0) rows.set(id, rows.has(id) ? null : j);
  }
  return rows;
}

function bandLabel(id, rows) {
  if (id < 0) return "Untracked";
  return (rows.get(id) === null ? "Group " : "Band ") + id;
}

export function eigenCaption(p, v) {
  const { index, mode } = p.eigen;
  const { kx, ky, mode_offsets: offsets, linewidth_status: status } = v.eigen;
  const point = "k[" + index + "] = (" + kx[index] + ", " + ky[index] + ") rad/m";
  const j = offsets[index] + mode;
  if (j >= offsets[index + 1]) return [point, "No modes"];
  const value = v.values[j];
  const name = "Mode " + (mode + 1) + " · " + (value == null ? "—" : value);
  const parts = [point, name, status[j]];
  if (p.eigen.display === "bands")
    parts.push(bandLabel(v.eigen.band_ids[j], eigenBandRows(v.eigen, index)));
  return parts;
}

export function eigenControls(p, v, scale, update, redraw) {
  const wrap = el("div", "viz-channels");
  const row = el("div", "viz-eigen");
  const { kx, ky, mode_offsets: offsets, linewidth_status: status } = v.eigen;
  const { index, mode } = p.eigen;
  const result = plotSelect(v.fields.map(({name}) => [name, eigenQuantity(name)]), p.sel.field,
    (key) => { p.sel.field = key; update(); }, "Result");
  const display = plotSelect([["points", "Points"], ["bands", "Tracked bands"]], p.eigen.display,
    (key) => { p.eigen.display = key; redraw(); }, "Band display");
  display.title = "Lines connect unique matches at adjacent k points. Degenerate groups stay as points.";
  const point = plotSelect(kx.map((x, i) => [i, i + " · (" + x + ", " + ky[i] + ")"]),
    index, (i) => { p.eigen.index = Number(i); p.eigen.mode = 0; redraw(); }, "K point");
  const caption = eigenCaption(p, v);
  point.title = caption[0];
  const rows = p.eigen.display === "bands" ? eigenBandRows(v.eigen, index) : null;
  const modes = [];
  for (let j = offsets[index]; j < offsets[index + 1]; j++) {
    const i = j - offsets[index], value = v.values[j];
    const text = value == null ? "—" : Number(value.toPrecision(8));
    const band = rows ? " · " + bandLabel(v.eigen.band_ids[j], rows) : "";
    modes.push([i, (i + 1) + band + " · " + text + " · " + status[j]]);
  }
  const choice = plotSelect(modes.length ? modes : [[0, "No modes"]], mode,
    (i) => { p.eigen.mode = Number(i); redraw(); }, "Local mode");
  choice.disabled = !modes.length;
  choice.title = caption.slice(1).join(" · ");
  if (v.eigen.verification_points) {
    const points = v.eigen.contour_points[index];
    const checks = v.eigen.verification_points[index];
    point.title += ` · ${points} global + ${checks} verification = ${points + checks} points`;
    if (modes.length) {
      const drift = v.eigen.frequency_drift[offsets[index] + mode];
      // Actual global counts include refinement. Coarse subsets use the base count.
      choice.title += " · Frequency drift (Hz) · " + drift.map((delta, i) =>
        `${delta == null ? "—" : Number(delta.toPrecision(4))} vs 1/${2 ** (i + 1)} of base`).join(" · ");
    }
  }
  row.append(control("Result", result), control("Scale", scale), control("Display", display),
    control("K point · (kx, ky) in rad/m", point), control("Local mode · value · linewidth", choice));
  wrap.appendChild(row);
  return wrap;
}

const modePlanes = [["cross-section", "Cross-section"], ["delivery", "Delivery"]];
const wavelengthText = (m) => +Number(m * 1e6).toPrecision(9) + " µm";
function modeIndex([re, im], full = false) {
  const fmt = (v) => full ? v : Number(v.toPrecision(7));
  return String(fmt(re)) + (im ? (im < 0 ? " − " : " + ") + fmt(Math.abs(im)) + "i" : "");
}

export function modeCaption(v) {
  const m = v.modes;
  return [wavelengthText(m.wavelengths[m.wavelength]), "Mode " + (m.index + 1),
    "nₑff = " + modeIndex(m.neff[m.index]), modePlanes.find(([key]) => key === m.plane)[1]];
}

export function modeControls(p, v, components, update, scale) {
  const wrap = el("div", "viz-channels");
  const row = el("div", "viz-modes");
  const m = v.modes;
  const wl = plotSelect(m.wavelengths.map((w, i) => [i, wavelengthText(w)]),
    p.mode.wavelength, (value) => {
      p.mode.wavelength = +value;
      // Each wavelength has its own mode list. Its ordinal is not a branch ID.
      p.mode.index = 0;
      update();
    }, "Wavelength");
  const mode = plotSelect(m.neff.map((n, i) => [i, (i + 1) + "  ·  " + modeIndex(n)]),
    p.mode.index, (value) => { p.mode.index = +value; update(); }, "Mode");
  mode.disabled = p.mode.wavelength !== m.wavelength;
  mode.title = "Effective index  " + modeIndex(m.neff[m.index], true);
  const plane = plotSelect(modePlanes, p.mode.plane, (value) => {
    p.mode.plane = value;
    update();
  }, "Plane");
  plane.title = m.rotated ? "Primed axes and field components use the tilted cross-section frame." :
    "Field components in the laboratory frame";
  const result = plotSelect(v.fields.map(({name}) => [name, name + (m.rotated ? "′" : "")]),
    p.sel.field, (field) => { p.sel.field = field; update(); }, "Result");
  row.append(control("Wavelength", wl), control("Mode · effective index", mode),
    control("Plane", plane), control("Field", result));
  if (v.complex) {
    row.appendChild(control("Component", plotSelect(components, p.sel.comp, (value) => {
      p.sel.comp = value;
      update();
    }, "Complex component")));
  }
  row.appendChild(control("Scale", scale));
  wrap.appendChild(row);
  return wrap;
}

function customState(state, name, update) {
  const row = el("div", "viz-custom");
  const basis = plotSelect([["sp", "s / p"], ["xy", "X / Y"]], state.basis, (v) => {
    state.basis = v;
    update();
  }, name + " basis");
  row.appendChild(control(name, basis));
  const msg = el("div", "viz-invalid");
  msg.setAttribute("role", "alert");
  const inputs = {};
  function commit() {
    const values = {};
    let err = "";
    for (const [key, input] of Object.entries(inputs)) {
      const value = input.value === "" ? NaN : Number(input.value);
      const invalid = !Number.isFinite(value) || (key !== "phase" && value < 0);
      if (invalid) err = "Enter non-negative amplitudes and a phase in degrees.";
      input.setAttribute("aria-invalid", String(invalid));
      values[key] = value;
    }
    if (!err && !values.a && !values.b) {
      err = "At least one amplitude must be positive.";
      inputs.a.setAttribute("aria-invalid", "true");
      inputs.b.setAttribute("aria-invalid", "true");
    }
    msg.textContent = err;
    if (err) return;
    Object.assign(state, values);
    update();
  }
  const xy = state.basis === "xy";
  for (const [key, caption, aria] of [
    ["a", xy ? "X amplitude" : "s amplitude", "first amplitude"],
    ["b", xy ? "Y amplitude" : "p amplitude", "second amplitude"],
    ["phase", "Δ phase (°)", "phase (deg)"],
  ]) {
    const input = el("input", "mtx-in");
    input.type = "number";
    input.step = "any";
    if (key !== "phase") input.min = "0";
    input.value = state[key];
    input.setAttribute("aria-label", name + " " + aria);
    input.title = key === "phase" ? "Phase of the second component relative to the first" :
      "Relative amplitude. The pair is normalized automatically.";
    input.addEventListener("change", commit);
    input.addEventListener("keydown", (e) => {
      if (e.key === "Enter") input.blur();
    });
    inputs[key] = input;
    row.appendChild(control(caption, input));
  }
  row.appendChild(msg);
  return row;
}

export function rcwaControls(p, v, components, update, scale) {
  const wrap = el("div", "viz-channels");
  const o = options(p);
  const row = el("div", "viz-choices");
  const result = plotSelect(QUANTITIES, p.sel.field, (field) => {
    p.sel.field = field;
    update();
  }, "Result");
  const orders = [];
  if (o.power || o.absorption) orders.push(["total", "Total"]);
  if (!o.absorption) {
    orders.push(["each", "By order"]);
    if (!o.indices) {
      for (const [m, n] of v.orders) orders.push([m + "," + n, "(" + m + ", " + n + ")"]);
    }
  }
  const order = plotSelect(orders, o.order, (v) => { p.rcwa.order = v; update(); }, "Diffraction order");
  order.disabled = o.indices || o.absorption;
  row.append(control("Result", result), control("Order", order));
  if (o.power || o.absorption || o.amplitude) {
    const incident = plotSelect(o.amplitude ? STATES : [["unpolarized", "Unpolarized"], ...STATES],
      o.incident, (v) => { p.rcwa.incident.kind = v; update(); }, "Incident polarization");
    const analyzer = plotSelect(o.amplitude ? STATES : [["none", "None"], ...STATES],
      o.analyzer, (v) => { p.rcwa.analyzer.kind = v; update(); }, "Analyzer");
    analyzer.disabled = o.absorption;
    row.append(control("Incident", incident), control("Analyzer", analyzer));
  }
  if (v.complex) {
    row.appendChild(control("Component", plotSelect(components, p.sel.comp, (v) => {
      p.sel.comp = v; update();
    }, "Complex component")));
  }
  row.appendChild(control("Scale", scale));
  wrap.appendChild(row);
  if (o.power || o.absorption || o.amplitude) {
    if (o.incident === "custom") wrap.appendChild(customState(p.rcwa.incident, "Incident", update));
    if (o.analyzer === "custom") wrap.appendChild(customState(p.rcwa.analyzer, "Analyzer", update));
  }
  return wrap;
}
