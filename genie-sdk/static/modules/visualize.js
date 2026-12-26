import { exec } from "../core/bus.js";
import { Dock } from "./dock.js";
import { el, py } from "./util.js";
import { FormPanel } from "../views/form.js";
import { eigenBandRows, eigenCaption, eigenControls, eigenQuantity,
         modeCaption, modeControls, newRcwaPlot, plotSelect as _mtxSelect,
         rcwaCaption, rcwaControls, rcwaQuantity, rcwaSelection } from "../views/solver_plot.js";

const COMPONENTS = [["abs", "|value|"], ["real", "real"],
                    ["imag", "imag"], ["angle", "phase (rad)"]];
const WIN_MIN = 0.002;          // 显示窗口的最小宽 / 高（占全轴的比例）

let _seq = 0;
const _plots = [];             // [{id,name,src,output,outputs,view,sel,slices,...}]
let _active = null;
const _pending = new Map();    // rid → plot
let _ro = null;

function activePlot() { return _plots.find((p) => p.id === _active) || null; }

export function openPlot(src) {
  if (!src || !src.addr) return null;
  const id = "plot" + (++_seq);
  /* 页签名 = 数据源名字（monitor / analysis / sweep），不再叫 Plot N */
  const base = src.name || src.addr;
  let name = base, n = 1;
  while (_plots.some((p) => p.name === name)) name = base + " (" + (++n) + ")";
  const p = { id, name, src,
              output: src.output || null,
              outputs: src.outputs || null,
              view: null, error: "", loading: false,
              sel: { field: null, x: null, y: null, comp: "abs", log: false },
              slices: {}, win: { x0: 0, x1: 1, y0: 0, y1: 1 },
              color: { map: "turbo", fixed: false, lo: null, hi: null },
              pending: false, queued: false, timer: 0, queueTimer: 0 };
  if (src.kind === "rcwa") {
    p.rcwa = newRcwaPlot();
    p.sel.field = "T";
  } else if (src.kind === "eigen") {
    p.eigen = { index: 0, mode: 0, display: "points" };
    p.sel.field = "frequency";
  } else if (src.kind === "mode") {
    p.mode = { wavelength: 0, index: 0, plane: "cross-section" };
  }
  _plots.push(p);
  _active = id;
  Dock.activatePanel("visualize-panel");
  renderTabs();
  renderBody();
  request(p);
  return p;
}

export function closePlot(id) {
  const i = _plots.findIndex((p) => p.id === id);
  if (i < 0) return;
  const p = _plots[i];
  if (p.timer) clearTimeout(p.timer);
  if (p.queueTimer) clearTimeout(p.queueTimer);
  _pending.delete(p.rid);
  _plots.splice(i, 1);
  if (_active === id) _active = (_plots[i] || _plots[i - 1] || {}).id || null;
  renderTabs();
  renderBody();
}

// 取数（一条 exec → 一条 dataset 事件；rid 配对）──────────────────
function queueRequest(p, delay) {
  if (p.queueTimer) clearTimeout(p.queueTimer);
  p.queueTimer = setTimeout(() => {
    p.queueTimer = 0;
    if (!_plots.includes(p)) return;
    request(p);
  }, delay == null ? 300 : delay);
}

function request(p) {
  if (p.queueTimer) { clearTimeout(p.queueTimer); p.queueTimer = 0; }
  if (p.pending) { p.queued = true; return; }
  p.pending = true;
  p.loading = true;
  p.error = "";
  const rid = "p" + Date.now().toString(36) + "-" + (++_seq);
  p.rid = rid;
  _pending.set(rid, p);
  const args = ["rid=" + py(rid)];
  if (p.output) args.push("output=" + py(p.output));
  if (p.rcwa) args.push("rcwa=" + py(rcwaSelection(p)));
  if (p.eigen) args.push("eigen={}");
  if (p.mode) args.push("mode=" + py(p.mode));
  if (p.sel.field) args.push("field=" + py(p.sel.field));
  if (p.sel.x) {
    const axes = [p.sel.x];
    if (p.sel.y) axes.push(p.sel.y);
    args.push("axes=" + py(axes));
  }
  if (Object.keys(p.slices).length) args.push("slices=" + py(p.slices));
  if (p.sel.comp) args.push("component=" + py(p.sel.comp));
  const code = "genie._plot_data(" + py(p.src.addr) + ", "
    + args.join(", ") + ")";
  p.timer = setTimeout(() => {
    if (!_pending.has(rid)) return;
    _pending.delete(rid);
    p.pending = false;
    p.loading = false;
    p.error = "no data came back (timed out)";
    renderBody();
  }, 30000);
  exec(code, { echo: false }).then((r) => {
    if (r && r.busy) fail(p, "worker is busy — Refresh after the run");
  }).catch((e) => fail(p, String((e && e.message) || e)));
  if (_active === p.id) renderBody();
}

function fail(p, msg) {
  if (!p.pending) { p.error = msg; renderBody(); return; }
  if (p.timer) clearTimeout(p.timer);
  p.pending = false;
  p.loading = false;
  p.error = msg;
  _pending.delete(p.rid);
  if (_active === p.id) renderBody();
}

export function ingestDatasets(list) {
  for (const d of list || []) {
    const p = _pending.get(d && d.rid);
    if (!p) continue;                     /* 旧响应 / 已关掉的 plot */
    _pending.delete(d.rid);
    if (p.timer) clearTimeout(p.timer);
    p.pending = false;
    p.loading = false;
    if (p.queued && p.view) {
      // A later choice supersedes this response. Do not overwrite its axes.
      p.queued = false;
      p.loading = true;
      queueRequest(p, 80);
      continue;
    }
    if (!d.ok) {
      p.error = d.error || "plot data failed";
    } else if (d.needs_output) {
      p.outputs = d.outputs || [];
      p.output = p.outputs[0] || null;
      if (!p.output) p.error = "this sweep has no results to plot";
      else p.queued = true;
    } else if (d.view) {
      applyView(p, d.view);
    } else {
      p.error = "empty plot data";
    }
    if (p.queued) { p.queued = false; queueRequest(p, 300); }
    if (_active === p.id) renderBody();
  }
}

function applyView(p, v) {
  if (v.eigen) {
    const { kx, mode_offsets: offsets } = v.eigen;
    const index = Math.min(p.eigen.index, kx.length - 1);
    p.eigen.index = index;
    if (p.eigen.mode >= offsets[index + 1] - offsets[index]) p.eigen.mode = 0;
    if (v.field !== "q_factor")
      v.values = v.values.map(x => x == null ? null : x / 1e12);
  }
  p.view = v;
  p.error = "";
  if (!p.rcwa && (!p.sel.field || !v.fields.some((f) => f.name === p.sel.field)))
    p.sel.field = v.field;
  p.sel.x = v.axes[0] || null;
  p.sel.y = v.axes[1] || null;
  if (!v.complex) p.sel.comp = "abs";
}

function _actions() {
  const box = el("div", "viz-actions");
  const controls = el("button", "mini viz-toggle", activePlot()?.collapsed ? "Show controls" : "Hide controls");
  controls.type = "button";
  controls.title = "Show or hide plot controls";
  controls.setAttribute("aria-expanded", String(!activePlot()?.collapsed));
  controls.addEventListener("click", () => {
    const p = activePlot();
    if (!p) return;
    p.collapsed = !p.collapsed;
    controls.textContent = p.collapsed ? "Show controls" : "Hide controls";
    controls.setAttribute("aria-expanded", String(!p.collapsed));
    renderBody();
  });
  box.appendChild(controls);
  const refresh = el("button", "mini viz-refresh", "Refresh");
  refresh.type = "button";
  refresh.title = "Re-read this result from the .gensim";
  refresh.addEventListener("click", () => {
    const p = activePlot();
    if (p) request(p);
  });
  box.appendChild(refresh);
  return box;
}

function renderTabs() {
  const bar = document.getElementById("viz-tabs");
  if (!bar) return;
  bar.textContent = "";
  bar.classList.toggle("hidden", !_plots.length);
  const list = el("div", "viz-tablist");
  for (const p of _plots) {
    const t = el("button", "viz-tab" + (p.id === _active ? " active" : ""));
    t.type = "button";
    t.setAttribute("role", "tab");
    t.setAttribute("aria-selected", p.id === _active ? "true" : "false");
    t.appendChild(el("span", "viz-tab-name", p.name));
    const x = el("span", "viz-tab-x", "×");
    x.title = "Close " + p.name;
    x.addEventListener("click", (e) => { e.stopPropagation(); closePlot(p.id); });
    t.appendChild(x);
    t.addEventListener("click", () => {
      if (_active === p.id) return;
      _active = p.id;
      renderTabs();
      renderBody();
    });
    list.appendChild(t);
  }
  bar.appendChild(list);
  bar.appendChild(_actions());
}

function _table(caption, cols, rows, min) {
  const wrap = el("div", "tbl viz-tbl");
  if (caption) wrap.appendChild(el("div", "mtx-cap", caption));
  wrap.appendChild(FormPanel._matrix({ cols, rows, min }));
  return wrap;
}

function _mtxText(text) {
  return el("span", "mtx-txt", text);
}

function _resetWin(p) { p.win = { x0: 0, x1: 1, y0: 0, y1: 1 }; }

// 入射角按给定次序采样，可非等距、逆序、重复。显示取原坐标，不在两角之间造值。
const isIncidenceAngle = (axis) => axis === "incidence_theta" || axis === "incidence_phi";

function _rangeValues(p, v) {
  const out = {};
  for (const [i, dim] of v.axes.entries()) {
    const axis = i ? "y" : "x";
    const xs = _plotCoords(v, dim);
    const [k] = _axisScale(v, dim);
    const at = (f) => {
      if (!xs.length) return 0;
      if (!isIncidenceAngle(dim)) return _coordAt(xs, f) * k;
      const j = v.axes.length === 2 ? Math.floor(xs.length * f) : Math.round((xs.length - 1) * f);
      return xs[Math.min(j, xs.length - 1)] * k;
    };
    out[axis + "min"] = at(p.win[axis + "0"]);
    out[axis + "max"] = at(p.win[axis + "1"]);
  }
  return out;
}

function _dualRange(p, v, axis) {
  const wrap = el("div", "viz-dual");
  wrap.setAttribute("data-axis", axis);
  const loIn = el("input", "viz-dual-a");
  const hiIn = el("input", "viz-dual-b");
  for (const [inp, which] of [[loIn, "min"], [hiIn, "max"]]) {
    inp.type = "range";
    inp.min = "0";
    inp.max = "1";
    inp.step = "0.001";
    inp.setAttribute("aria-label", axis + " range " + which);
  }
  const fill = el("i", "viz-dual-fill");
  wrap.appendChild(fill);
  wrap.appendChild(loIn);
  wrap.appendChild(hiIn);
  const cur = () => (axis === "x"
    ? [p.win.x0, p.win.x1] : [p.win.y0, p.win.y1]);
  const set = (a, b) => {
    if (axis === "x") { p.win.x0 = a; p.win.x1 = b; }
    else { p.win.y0 = a; p.win.y1 = b; }
    _clampWin(p.win);
  };
  const apply = (which) => {
    let a = parseFloat(loIn.value), b = parseFloat(hiIn.value);
    if (!isFinite(a) || !isFinite(b)) return;
    if (which === "lo") a = Math.min(a, b - WIN_MIN);
    else b = Math.max(b, a + WIN_MIN);
    a = Math.max(0, Math.min(1, a));
    b = Math.max(0, Math.min(1, b));
    if (!(b - a >= WIN_MIN)) return;
    set(a, b);
    drawActive();
  };
  loIn.addEventListener("input", () => apply("lo"));
  hiIn.addEventListener("input", () => apply("hi"));
  const [a0, b0] = cur();
  loIn.value = String(a0);
  hiIn.value = String(b0);
  fill.style.left = "6px";
  fill.style.width = "0";
  return wrap;
}

// 范围一行的文字：lo – hi，带单位。
const _spanText = (lo, hi, unit) => _fmtNum(lo) + " – " + _fmtNum(hi)
  + (unit ? " " + unit : "");

function _rangeTextFor(p, v, axis) {
  const vals = _rangeValues(p, v);
  const dim = axis === "x" ? v.axes[0] : v.axes[1];
  const unit = _axisScale(v, dim)[1];
  const lo = axis === "x" ? vals.xmin : vals.ymin;
  const hi = axis === "x" ? vals.xmax : vals.ymax;
  const t = _mtxText(_spanText(lo, hi, unit));
  t.classList.add("viz-range-txt");
  t.setAttribute("data-axis", axis);
  return t;
}

function _syncRanges(p) {
  if (p !== activePlot()) return;
  const v = p.view;
  if (!v || !v.dims || !v.dims.length) return;
  const vals = _rangeValues(p, v);
  for (const axis of ["x", "y"]) {
    const dual = document.querySelector('.viz-dual[data-axis="' + axis + '"]');
    if (!dual) continue;
    const lo = axis === "x" ? p.win.x0 : p.win.y0;
    const hi = axis === "x" ? p.win.x1 : p.win.y1;
    const a = dual.querySelector(".viz-dual-a");
    const b = dual.querySelector(".viz-dual-b");
    const fill = dual.querySelector(".viz-dual-fill");
    if (a && document.activeElement !== a) a.value = String(lo);
    if (b && document.activeElement !== b) b.value = String(hi);
    if (fill) {
      const W = dual.clientWidth || 100;
      const span = Math.max(1, W - 12);
      fill.style.left = (6 + lo * span) + "px";
      fill.style.width = ((hi - lo) * span) + "px";
    }
    const txt = document.querySelector('.viz-range-txt[data-axis="' + axis + '"]');
    if (txt) {
      const dim = axis === "x" ? v.axes[0] : v.axes[1];
      const unit = _axisScale(v, dim)[1];
      const l = axis === "x" ? vals.xmin : vals.ymin;
      const h = axis === "x" ? vals.xmax : vals.ymax;
      txt.textContent = _spanText(l, h, unit);
    }
  }
}

function _colorRail(p, v) {
  const rail = el("div", "viz-color");
  const cap = el("div", "mtx-cap viz-cap-row", "Color");
  const auto = el("button", "mini viz-color-auto", "Auto");
  auto.type = "button";
  auto.title = "Auto color range from the current data";
  auto.addEventListener("click", () => {
    p.color.fixed = false;
    p.color.lo = p.color.hi = null;
    _syncColor(p);
    drawActive();
  });
  cap.appendChild(auto);
  rail.appendChild(cap);

  const barWrap = el("div", "viz-colorbar-wrap");
  const bar = el("canvas", "viz-colorbar");
  const lbl = el("div", "viz-colorbar-lbl");
  lbl.appendChild(el("span", "viz-colorbar-max"));
  lbl.appendChild(el("span", "viz-colorbar-min"));
  barWrap.appendChild(bar);
  barWrap.appendChild(lbl);
  const body = el("div", "viz-color-body");
  body.appendChild(barWrap);
  const ctl = el("div", "viz-color-ctl");
  body.appendChild(ctl);
  rail.appendChild(body);

  const mk = (key) => {
    const row = el("label", "viz-color-field");
    row.appendChild(el("span", null, key));
    const inp = el("input", "mtx-in viz-color-in");
    inp.type = "text";
    inp.setAttribute("inputmode", "decimal");
    inp.setAttribute("data-c", key);
    inp.addEventListener("change", () => {
      const a = parseFloat(document.querySelector('.viz-color-in[data-c="min"]').value);
      const b = parseFloat(document.querySelector('.viz-color-in[data-c="max"]').value);
      if (isFinite(a) && isFinite(b) && b > a && (!p.sel.log || a > 0)) {
        p.color.fixed = true;
        p.color.lo = a;
        p.color.hi = b;
        rail.querySelectorAll(".viz-color-in").forEach((el2) => el2.classList.remove("viz-range-bad"));
        _syncColor(p);
        drawActive();
      } else {
        rail.querySelectorAll(".viz-color-in").forEach((el2) => el2.classList.add("viz-range-bad"));
      }
    });
    row.appendChild(inp);
    ctl.appendChild(row);
    return inp;
  };
  mk("min");
  mk("max");

  const sel = _mtxSelect([["turbo", "turbo"], ["viridis", "viridis"],
                          ["gray", "gray"]], p.color.map, (m) => {
    p.color.map = m;
    drawActive();
    _drawColorbar(p);
  }, "Colormap");
  ctl.appendChild(sel);

  _syncColor(p);
  window.requestAnimationFrame(() => _drawColorbar(p));
  return rail;
}

function _syncColor(p) {
  if (p !== activePlot()) return;
  const v = p.view;
  if (!v) return;
  const [lo, hi] = _colorRange(p, _vals(p, v));
  const max = document.querySelector(".viz-colorbar-max");
  const min = document.querySelector(".viz-colorbar-min");
  if (max) max.textContent = _colorLabel(p, hi);
  if (min) min.textContent = _colorLabel(p, lo);
  const loI = document.querySelector('.viz-color-in[data-c="min"]');
  const hiI = document.querySelector('.viz-color-in[data-c="max"]');
  if (loI && document.activeElement !== loI) loI.value = _colorLabel(p, lo);
  if (hiI && document.activeElement !== hiI) hiI.value = _colorLabel(p, hi);
}

function _drawColorbar(p) {
  if (p !== activePlot()) return;
  const bar = document.querySelector(".viz-colorbar");
  if (!bar || !p.view) return;
  const w = Math.max(1, Math.round(bar.clientWidth || 14));
  const h = Math.max(2, Math.round(bar.clientHeight || 120));
  const dpr = window.devicePixelRatio || 1;
  bar.width = Math.round(w * dpr);
  bar.height = Math.round(h * dpr);
  const ctx = bar.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const name = (p.color && p.color.map) || "turbo";
  for (let y = 0; y < h; y++) {
    const t = h <= 1 ? 0 : 1 - y / (h - 1);
    const c = _colorAt(t, name);
    ctx.fillStyle = "rgb(" + c[0] + "," + c[1] + "," + c[2] + ")";
    ctx.fillRect(0, y, w, 1);
  }
  _syncColor(p);
}

function _resultSelect(p, v) {
  return _mtxSelect(v.fields.map((f) => [f.name, f.name]), p.sel.field,
    (name) => {
      p.sel.field = name;
      p.sel.x = null;
      p.sel.y = null;
      p.slices = {};
      _resetWin(p);
      request(p);
    }, "Result");
}

function _setRole(p, v, a, role) {
  const dims = v.dims || [];
  const other = (avoid) => dims.find((d) => d !== a && d !== avoid)
                        || dims.find((d) => d !== a);
  if (role === "x") {
    if (p.sel.y === a) p.sel.y = null;
    p.sel.x = a;
    delete p.slices[a];
  } else if (role === "y") {
    if (a === p.sel.x) {
      const nx = p.sel.y && p.sel.y !== a ? p.sel.y : other();
      if (!nx) return;
      p.sel.x = nx;
    }
    p.sel.y = a;
    delete p.slices[a];
  } else {
    if (a === p.sel.x) {
      const nx = other(p.sel.y);
      if (!nx) return;
      p.sel.x = nx;
      if (p.sel.y === nx) p.sel.y = null;
    }
    if (a === p.sel.y) p.sel.y = null;
    delete p.slices[a];
  }
  _resetWin(p);
  request(p);
}

function _roleCell(p, v, a) {
  const role = a === p.sel.x ? "x" : a === p.sel.y ? "y" : "slice";
  if ((v.dims || []).length < 2) return _mtxText("x");
  return _mtxSelect([["x", "x"], ["y", "y"], ["slice", "slice"]], role,
    (r) => _setRole(p, v, a, r), "Role of " + a);
}

function _scaleSelect(p, v) {
  return _mtxSelect([["linear", "Linear"], ["log", "Log₁₀"]],
    p.sel.log ? "log" : "linear", (s) => {
      p.sel.log = s === "log";
      _resetWin(p);
      drawActive();
      _drawColorbar(p);
    }, "Value scale");
}

function _displayTable(p, v) {
  if (p.eigen) return eigenControls(p, v, _scaleSelect(p, v), () => {
    _resetWin(p);
    request(p);
  }, renderBody);
  if (p.rcwa || p.mode) {
    const controls = p.rcwa ? rcwaControls : modeControls;
    return controls(p, v, COMPONENTS, () => {
      _resetWin(p);
      request(p);
    }, _scaleSelect(p, v));
  }
  const cols = [{ label: "result" }];
  const cells = [_resultSelect(p, v)];
  if (v.complex) {
    cols.push({ label: "component" });
    cells.push(_mtxSelect(COMPONENTS, p.sel.comp, (c) => {
      p.sel.comp = c;
      _resetWin(p);
      request(p);
    }, "Complex component"));
  }
  cols.push({ label: "scale" });
  cells.push(_scaleSelect(p, v));
  return _table("Display", cols, [{ cells }]);
}

function _axisName(a, v) {
  if (v.eigen && a === "k") return "K point index";
  if (v.modes?.rotated) return a + "′";
  return ({incidence_theta: "Incident θ", incidence_phi: "Incident φ",
    wavelength: "Wavelength", xy_in: "XY in", xy_out: "XY out",
    pol_in: "Pol. in", pol_out: "Pol. out", order: "Order"})[a] || a;
}

function _axisTable(p, v) {
  const rows = (v.dims || []).map((a) => {
    const label = _axisName(a, v);
    const cells = [_roleCell(p, v, a)];
    if (a === p.sel.x || a === p.sel.y) {
      const axis = a === p.sel.x ? "x" : "y";
      cells.push(_dualRange(p, v, axis), _rangeTextFor(p, v, axis));
      return { label, cells };
    }
    const n = v.sizes[a] || 1;
    const cur = p.slices[a] != null ? p.slices[a] : (v.slices[a] || 0);
    const val = _mtxText(_sliceText(v, a, cur, n));
    val.title = val.textContent;
    if (n <= 1) {
      cells.push(_mtxText("—"), val);
      return { label, cells };
    }
    const r = el("input", "mtx-range");
    r.type = "range";
    r.min = "0";
    r.max = String(n - 1);
    r.step = "1";
    r.value = String(cur);
    r.setAttribute("aria-label", "Slice " + a);
    r.setAttribute("aria-valuetext", val.textContent);
    r.addEventListener("input", () => {
      val.title = val.textContent = _sliceText(v, a, +r.value, n);
      r.setAttribute("aria-valuetext", val.textContent);
    });
    r.addEventListener("change", () => {
      p.slices[a] = +r.value;
      request(p);
    });
    cells.push(r, val);
    return { label, cells };
  });
  const cols = [{ label: "role", w: 64 }, { label: "position" },
                { label: "value" }];
  return _table("Axes", cols, rows);
}

function renderBody() {
  const host = document.getElementById("viz-body");
  if (!host) return;
  const focused = host.contains(document.activeElement) && document.activeElement.getAttribute("aria-label");
  const scroll = host.querySelector(".viz-tables")?.scrollTop || 0;
  host.textContent = "";
  const p = activePlot();
  if (!p) return;
  const wrap = el("div", "viz-plot");
  wrap.setAttribute("aria-busy", String(p.loading));
  host.appendChild(wrap);

  if (p.error) wrap.appendChild(el("div", "viz-error", p.error));

  const v = p.view;
  const tables = el("div", "viz-tables");
  const cwrap = el("div", "viz-canvas-wrap");
  const cv = el("canvas", "viz-canvas");
  const foot = el("div", "viz-foot");
  const zoomable = !!(v && v.dims.length);
  const mount = () => {
    if (tables.children.length && !p.collapsed) {
      wrap.appendChild(tables);
      tables.scrollTop = scroll;
      if (focused) tables.querySelector('[aria-label="' + CSS.escape(focused) + '"]')?.focus({preventScroll:true});
    }
    if (p.error) return;
    if (p.collapsed) {
      const parts = p.rcwa ? rcwaCaption(p) : p.mode ? modeCaption(v)
        : p.eigen ? eigenCaption(p, v) : [];
      for (const [axis, i] of Object.entries(v.slices || {}))
        parts.push(_axisName(axis, v) + " " + _sliceText(v, axis, i, v.sizes[axis]));
      if (parts.length) wrap.appendChild(el("div", "viz-hint", parts.join("  ·  ")));
    }
    cwrap.appendChild(cv);
    const row = el("div", "viz-plotrow");
    row.appendChild(cwrap);
    if (v.axes.length === 2) row.appendChild(_colorRail(p, v));
    wrap.appendChild(row);
    foot.appendChild(el("span", null, _valueName(p, v)));
    const stride = Object.entries(v.stride || {});
    if (stride.length)
      foot.appendChild(el("span", null, "stride "
        + stride.map(([a, s]) => a + "×" + s).join(", ")));
    const range = _rangeText(v);
    if (range) foot.appendChild(el("span", null, range));
    if (v.values.some((x) => x == null))
      foot.appendChild(el("span", null, v.eigen ? "Unavailable Q omitted" : "gray = no data"));
    foot.appendChild(el("span", null, _shapeText(v)));
    if (zoomable) foot.appendChild(_zoomBar(p, cv));
    wrap.appendChild(foot);
    if (zoomable) wireZoom(p, cv);
    window.requestAnimationFrame(() => draw(p, cv));
  };

  if (!v) {
    if (p.loading) wrap.appendChild(el("div", "viz-loading", "Loading…"));
    return;
  }

  // 标量输出（无轴）：Display 里给 result / component / scale，图上一个数
  if (!v.dims.length) {
    tables.appendChild(_displayTable(p, v));
    mount();
    return;
  }

  // 扫参：输出选择（点档里的 analysis / monitor）
  if (p.src.kind === "sweep") {
    const outs = (p.outputs || p.src.outputs || []);
    if (outs.length) {
      tables.appendChild(_table("Sweep result", [{ label: "output" }], [{
        cells: [_mtxSelect(outs.map((o) => [o, o]), p.output, (out) => {
          p.output = out;
          p.view = null;
          p.sel = { field: null, x: null, y: null, comp: "abs",
                    log: p.sel.log };
          p.slices = {};
          _resetWin(p);
          request(p);
        }, "Sweep result to plot")],
      }]));
    } else {
      tables.appendChild(el("div", "viz-hint", "reading outputs…"));
    }
  }

  /* 顺序：看什么（Display）→ 每个维度给角色（Axes，x/y 行带范围双滑点） */
  tables.appendChild(_displayTable(p, v));
  if (!v.eigen) tables.appendChild(_axisTable(p, v));

  mount();
}

function _valueName(p, v) {
  if (v.eigen) return eigenQuantity(v.field);
  const base = p.rcwa ? rcwaQuantity(v.field) : v.field + (v.modes?.rotated ? "′" : "");
  return base + (v.complex ? " · " + _compLabel(p.sel.comp) : "");
}

function _compLabel(c) {
  return ({ abs: "|value|", real: "real", imag: "imag", angle: "phase (rad)" })[c]
    || c;
}

function _shapeText(v) {
  if (v.eigen) return v.eigen.kx.length + " k points · " + v.values.length + " modes";
  if (!v.dims.length) return "scalar";
  return v.axes.map((a) => _axisName(a, v)).join(" × ")
    + (v.axes.length === 2 ? " map" : " line");
}

function _rangeText(v) {
  let lo = Infinity, hi = -Infinity;
  for (const x of v.values) {
    if (x == null || !isFinite(x)) continue;
    if (x < lo) lo = x;
    if (x > hi) hi = x;
  }
  if (!isFinite(lo)) return "";
  return "range " + _fmtNum(lo) + " … " + _fmtNum(hi);
}

function _sliceText(v, axis, idx, n) {
  const label = v.labels?.[axis]?.[idx];
  if (label != null) return label + " (" + (idx + 1) + "/" + n + ")";
  const c = v.slice_coords && v.slice_coords[axis];
  if (idx === (v.slices[axis] || 0) && c != null) {
    const [k, unit] = _unitScale(v.units[axis] || "", Math.abs(c));
    return _fmtNum(c * k) + (unit ? " " + unit : "")
      + " (" + (idx + 1) + "/" + n + ")";
  }
  return (idx + 1) + "/" + n;
}

function drawActive() {
  const p = activePlot();
  if (!p || !p.view) return;
  const cv = document.querySelector(".viz-canvas");
  if (cv) draw(p, cv);
}

function _clampWin(w) {
  let xw = Math.min(1, Math.max(WIN_MIN, w.x1 - w.x0));
  let yw = Math.min(1, Math.max(WIN_MIN, w.y1 - w.y0));
  w.x0 = Math.min(Math.max(0, w.x0), 1 - xw);
  w.x1 = w.x0 + xw;
  w.y0 = Math.min(Math.max(0, w.y0), 1 - yw);
  w.y1 = w.y0 + yw;
  return w;
}

function _zoomAt(p, factor, fx, fy) {
  const w = p.win;
  const xw = w.x1 - w.x0, yw = w.y1 - w.y0;
  const xc = w.x0 + xw * fx, yc = w.y0 + yw * fy;
  const nxw = Math.min(1, Math.max(WIN_MIN, xw * factor));
  const nyw = Math.min(1, Math.max(WIN_MIN, yw * factor));
  w.x0 = xc - nxw * fx;
  w.x1 = w.x0 + nxw;
  w.y0 = yc - nyw * fy;
  w.y1 = w.y0 + nyw;
  _clampWin(w);
}

function _panWin(p, dx, dy) {
  const w = p.win;
  const xw = w.x1 - w.x0, yw = w.y1 - w.y0;
  w.x0 -= dx * xw;
  w.x1 -= dx * xw;
  w.y0 += dy * yw;
  w.y1 += dy * yw;
  _clampWin(w);
}

function _zoomBar(p, cv) {
  const bar = el("div", "viz-zoom");
  const mk = (label, title, fn) => {
    const b = el("button", "mini viz-zoom-btn", label);
    b.type = "button";
    b.title = title;
    b.setAttribute("aria-label", title);
    b.addEventListener("click", (e) => {
      e.stopPropagation();
      fn();
      draw(p, cv);
    });
    bar.appendChild(b);
  };
  mk("+", "Zoom in", () => _zoomAt(p, 0.8, 0.5, 0.5));
  mk("−", "Zoom out", () => _zoomAt(p, 1.25, 0.5, 0.5));
  mk("⟲", "Reset view", () => _resetWin(p));
  return bar;
}

function wireZoom(p, cv) {
  cv.style.touchAction = "none";
  cv.style.cursor = "grab";
  cv.addEventListener("wheel", (e) => {
    e.preventDefault();
    const r = cv.getBoundingClientRect();
    const a = p.plotArea;
    if (!a) return;
    const fx = Math.max(0, Math.min(1, (e.clientX - r.left - a.left) / a.width));
    const fy = 1 - Math.max(0, Math.min(1, (e.clientY - r.top - a.top) / a.height));
    _zoomAt(p, e.deltaY < 0 ? 0.82 : 1.22, fx, fy);
    draw(p, cv);
  }, { passive: false });
  cv.addEventListener("dblclick", () => {
    _resetWin(p);
    draw(p, cv);
  });
  let drag = null;
  cv.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    drag = { x: e.clientX, y: e.clientY, win: Object.assign({}, p.win) };
    try { cv.setPointerCapture(e.pointerId); } catch { /* older WebView */ }
    cv.style.cursor = "grabbing";
  });
  cv.addEventListener("pointermove", (e) => {
    if (!drag) return;
    const a = p.plotArea;
    if (!a) return;
    p.win = Object.assign({}, drag.win);
    _panWin(p, (e.clientX - drag.x) / a.width, (e.clientY - drag.y) / a.height);
    draw(p, cv);
  });
  const end = () => { drag = null; cv.style.cursor = "grab"; };
  cv.addEventListener("pointerup", end);
  cv.addEventListener("pointercancel", end);
}

/* 画布不能吃 CSS：主题色/字体/字号从 :root token 读一次——样式唯一住所
 * 仍是 style.css；这里的兜底 hex 只防 token 缺失，不是第二份色表。 */
let _theme = null;
function theme() {
  if (_theme) return _theme;
  const cs = getComputedStyle(document.documentElement);
  const g = (n, fb) => cs.getPropertyValue(n).trim() || fb;
  _theme = {
    bg: g("--bg-secondary", "#ffffff"),
    ink: g("--text-primary", "#000000"),
    line: g("--accent", "#1f62b0"),
    grid: g("--border-soft", "#edeff2"),
    frame: g("--border-raise", "#c3cad3"),
    tick: g("--text-muted", "#5e6a76"),
    axis: g("--text-secondary", "#39434e"),
    danger: g("--danger", "#c0392b"),
    nodata: g("--bg-hover", "#edf0f4"),
    font: g("--font", "system-ui, sans-serif"),
    fs: parseFloat(cs.getPropertyValue("--fs-2xs")) || 11,
  };
  return _theme;
}

function _rgb(hex) {
  const s = String(hex || "").replace("#", "");
  const v = parseInt(s.length === 3
    ? s.split("").map((c) => c + c).join("") : s, 16);
  return isFinite(v) ? [(v >> 16) & 255, (v >> 8) & 255, v & 255]
                     : [235, 238, 242];
}

function draw(p, canvas) {
  const v = p.view;
  if (!v || !canvas) return;
  const box = canvas.parentElement.getBoundingClientRect();
  const W = Math.max(120, Math.round(box.width));
  const H = Math.max(120, Math.round(box.height));
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.round(W * dpr);
  canvas.height = Math.round(H * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, W, H);
  const T = theme();
  ctx.fillStyle = T.bg;
  ctx.fillRect(0, 0, W, H);

  /* 页边距 = 绘图区几何；左 66 留给 11px 刻度 + 竖排轴名。 */
  const M = { l: 66, r: 16, t: 14, b: 40 };
  let pw = W - M.l - M.r, ph = H - M.t - M.b;
  if (pw < 20 || ph < 20) return;
  if (v.cells) {
    const [x, y] = v.axes.map((a) => v.cells[a]);
    const dx = (x.at(-1) - x[0]) * (p.win.x1 - p.win.x0);
    const dy = (y.at(-1) - y[0]) * (p.win.y1 - p.win.y0);
    const scale = Math.min(pw / dx, ph / dy);
    M.l += (pw - dx * scale) / 2;
    M.t += (ph - dy * scale) / 2;
    pw = dx * scale;
    ph = dy * scale;
  }
  p.plotArea = { left: M.l, top: M.t, width: pw, height: ph };

  if (!v.dims.length) {
    ctx.fillStyle = T.ink;
    ctx.font = "600 18px " + T.font;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText("scalar = " + _fmtNum(v.scalar), W / 2, H / 2);
    return;
  }
  if (v.axes.length === 2) _drawMap(ctx, v, p, M, pw, ph);
  else _drawLine(ctx, v, p, M, pw, ph);
  _drawAxes(ctx, v, p, M, pw, ph);
  _syncRanges(p);
}

function _vals(p, v) {
  const log = p.sel.log;
  return v.values.map((x) => {
    if (x == null) return NaN;              /* server already applied comp */
    return log ? (x > 0 ? Math.log10(x) : NaN) : x;
  });
}

function _extent(vals) {
  let lo = Infinity, hi = -Infinity;
  for (const y of vals) {
    if (!isFinite(y)) continue;
    if (y < lo) lo = y;
    if (y > hi) hi = y;
  }
  if (!isFinite(lo)) { lo = 0; hi = 1; }
  // Give a numerically flat spectrum the same display range as a constant one.
  const scale = Math.max(Math.abs(lo), Math.abs(hi));
  if (hi - lo <= 16 * Number.EPSILON * scale) {
    const pad = (scale || 1) * 0.05;
    lo -= pad; hi += pad;
  }
  return [lo, hi];
}

const PAD = 0.04;

function _tickCount(size, per, lo, hi) {
  return Math.max(lo, Math.min(hi, Math.round(size / per)));
}

function _linTicks(lo, hi, n) {
  const out = [];
  for (let i = 0; i <= n; i++) out.push(lo + (hi - lo) * i / n);
  return out;
}

function _niceStep(span, n) {
  const raw = span / Math.max(1, n);
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const f = raw / mag;
  const m = f > 7 ? 10 : f > 3 ? 5 : f > 1.5 ? 2 : 1;
  return m * mag;
}

function _niceTicks(lo, hi, n) {
  if (!isFinite(lo) || !isFinite(hi) || hi <= lo) return [lo, hi];
  const step = _niceStep(hi - lo, n);
  if (!(step > 0) || !isFinite(step)) return [lo, hi];
  const out = [];
  const start = Math.ceil(lo / step - 1e-9) * step;
  // Adding a sub-ULP step at a large offset can leave v unchanged forever.
  // _niceStep rounds down by at most a factor of 1.5.
  for (let i = 0; i <= 2 * n + 1; i++) {
    const v = start + i * step;
    if (v > hi + step * 1e-9) break;
    const label = +v.toPrecision(12);
    if (label !== out.at(-1)) out.push(label);
  }
  return out.length >= 2 ? out : _linTicks(lo, hi, 2);
}

// A MODE map has explicit spatial cell boundaries. Its axes and window
// use distances. A line uses the positions of its first and last samples.
function _plotCoords(v, axis) {
  const xs = v.cells?.[axis] || v.coords[axis] || [];
  return v.modes && xs.length > 1 ? [xs[0], xs.at(-1)] : xs;
}

function _mapIndices(edges, start, end, count) {
  const out = new Uint32Array(count);
  const length = edges.at(-1) - edges[0];
  const a = edges[0] + length * start;
  const step = length * (end - start) / count;
  for (let i = 0, j = 0; i < count; i++) {
    const coordinate = a + (i + 0.5) * step;
    while (j + 2 < edges.length && edges[j + 1] <= coordinate) j++;
    out[i] = j;
  }
  return out;
}

function _coordAt(xs, f) {
  const n = xs.length;
  if (n <= 1) return Number(xs[0]);
  const u = Math.min(n - 1, Math.max(0, f * (n - 1)));
  const i0 = Math.floor(u), i1 = Math.min(n - 1, i0 + 1);
  return Number(xs[i0]) + (Number(xs[i1]) - Number(xs[i0])) * (u - i0);
}

function _coordFrac(xs, value) {
  const n = xs.length;
  if (n <= 1) return 0.5;
  for (let i = 0; i < n - 1; i++) {
    const a = Number(xs[i]), b = Number(xs[i + 1]);
    if (a === b) continue;
    if ((value - a) * (value - b) <= 0)
      return (i + (value - a) / (b - a)) / (n - 1);
  }
  return null;
}

function _coordTicks(v, axis, f0, f1, n) {
  const xs = _plotCoords(v, axis);
  if (!xs.length) return [];
  const labels = v.labels?.[axis];
  if (xs.length === 1)
    return [{raw: xs[0], f: (f0 + f1) / 2, label: labels?.[0]}];
  if (labels || isIncidenceAngle(axis) || v.eigen) {
    // Each tick belongs to one sampled coordinate, at its actual data index.
    const ticks = [];
    const step = Math.max(1, Math.ceil((f1 - f0) * xs.length / n));
    const stride = v.stride?.[axis] || 1;
    for (let i = 0; i < xs.length; i += step) {
      const f = v.eigen || v.axes.length === 2 ? (i + 0.5) / xs.length : i / (xs.length - 1);
      if (f >= f0 && f <= f1) ticks.push({f, label: labels?.[i * stride] ?? String(xs[i])});
    }
    return ticks;
  }
  const a = _coordAt(xs, f0), b = _coordAt(xs, f1);
  const out = [];
  for (const raw of _niceTicks(Math.min(a, b), Math.max(a, b), n)) {
    const f = _coordFrac(xs, raw);
    if (f != null) out.push({ raw, f });
  }
  return out;
}

function _grid(ctx, M, pw, ph, xs, ys, T) {
  ctx.strokeStyle = T.grid;
  ctx.lineWidth = 1;
  for (const y of ys) {
    ctx.beginPath(); ctx.moveTo(M.l, y); ctx.lineTo(M.l + pw, y); ctx.stroke();
  }
  for (const x of xs) {
    ctx.beginPath(); ctx.moveTo(x, M.t); ctx.lineTo(x, M.t + ph); ctx.stroke();
  }
}

function _drawLine(ctx, v, p, M, pw, ph) {
  const T = theme();
  const vals = _vals(p, v);
  const [lo, hi] = _extent(vals);
  const pad = (hi - lo) * PAD;
  const full0 = lo - pad, full1 = hi + pad;
  const w = p.win;
  const y0 = full0 + (full1 - full0) * w.y0;
  const y1 = full0 + (full1 - full0) * w.y1;
  const n = v.eigen ? v.eigen.kx.length : vals.length;
  const xw = Math.max(1e-9, w.x1 - w.x0);
  const xs = v.coords[v.axes[0]];
  const position = (i) => v.eigen ? (i + 0.5) / n
    : v.modes ? (xs[i] - xs[0]) / (xs.at(-1) - xs[0]) : i / (n - 1);
  const X = (i) => M.l + (n <= 1 ? pw / 2 : (position(i) - w.x0) / xw * pw);
  const Y = (y) => M.t + ph - (y - y0) / (y1 - y0) * ph;
  // An empty window has no measured vertical extent.
  const yTicks = v.eigen && !vals.some(Number.isFinite) ? [] : p.sel.log
    ? _linTicks(y0, y1, 4)
    : _niceTicks(y0, y1, _tickCount(ph, 80, 3, 5));
  const xt = _coordTicks(v, v.axes[0], w.x0, w.x1,
                         _tickCount(pw, 130, 3, 5));
  _grid(ctx, M, pw, ph,
        xt.map((t) => M.l + (t.f - w.x0) / xw * pw),
        yTicks.map(Y), T);
  ctx.save();
  ctx.beginPath();
  ctx.rect(M.l, M.t, pw, ph);
  ctx.clip();
  if (v.eigen) _drawEigen(ctx, v, p, M, pw, ph, vals, X, Y, T);
  else _polyline(ctx, vals, X, Y, T);
  ctx.restore();
  _ticksValues(ctx, M, yTicks, Y, p.sel.log, T);
  _ticksCoords(ctx, v, v.axes[0], M, pw, ph, "x", w, xt, T);
}

function _drawEigen(ctx, v, p, M, pw, ph, vals, X, Y, T) {
  const { kx, mode_offsets: offsets } = v.eigen;
  const { index, mode } = p.eigen;
  const active = offsets[index] + mode;
  // Only the SDK assigns bands. A gap, unresolved Q or hidden value breaks a line.
  if (p.eigen.display === "bands") {
    let previous = new Map();
    ctx.beginPath();
    ctx.strokeStyle = T.line;
    ctx.lineWidth = 1.4;
    for (let i = 0; i < kx.length; i++) {
      const current = eigenBandRows(v.eigen, i);
      for (const [id, j] of current) {
        const k = previous.get(id);
        if (k == null || j == null || !Number.isFinite(vals[k]) || !Number.isFinite(vals[j])) continue;
        ctx.moveTo(X(i - 1), Y(vals[k]));
        ctx.lineTo(X(i), Y(vals[j]));
      }
      previous = current;
    }
    ctx.stroke();
  }
  ctx.fillStyle = T.line;
  let visible = false;
  for (let i = 0; i < kx.length; i++) {
    for (let j = offsets[i]; j < offsets[i + 1]; j++) {
      if (!isFinite(vals[j])) continue;
      visible = true;
      ctx.beginPath();
      ctx.arc(X(i), Y(vals[j]), 3, 0, 2 * Math.PI);
      ctx.fill();
    }
  }
  if (!visible) {
    ctx.fillStyle = T.tick;
    ctx.font = T.fs + "px " + T.font;
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    const msg = !vals.length ? "No modes in this search window"
      : p.sel.log ? "No positive values on this scale" : "No resolved Q factors";
    ctx.fillText(msg, M.l + pw / 2, M.t + ph / 2, pw);
  } else if (active < offsets[index + 1] && isFinite(vals[active])) {
    ctx.beginPath();
    ctx.strokeStyle = T.line;
    ctx.lineWidth = 1.5;
    ctx.arc(X(index), Y(vals[active]), 6, 0, 2 * Math.PI);
    ctx.stroke();
  }
}

function _polyline(ctx, vals, X, Y, T) {
  const n = vals.length;
  ctx.strokeStyle = T.line;
  ctx.lineWidth = 1.6;
  ctx.lineJoin = "round";
  ctx.beginPath();
  let open = false;
  for (let i = 0; i < n; i++) {
    const y = vals[i];
    if (!isFinite(y)) { open = false; continue; }
    const px = X(i), py = Y(y);
    // One wavelength or an isolated propagating order still has a visible value.
    if (!open && !isFinite(vals[i + 1])) {
      ctx.moveTo(px + 1.6, py);
      ctx.arc(px, py, 1.6, 0, 2 * Math.PI);
    } else if (!open) { ctx.moveTo(px, py); open = true; }
    else ctx.lineTo(px, py);
  }
  ctx.stroke();
}

function _drawMap(ctx, v, p, M, pw, ph) {
  const T = theme();
  const vals = _vals(p, v);
  const nx = (v.coords[v.axes[0]] || []).length;
  const ny = nx ? Math.round(vals.length / nx) : 0;
  if (!nx || !ny || ny * nx !== vals.length) {
    ctx.fillStyle = T.danger;
    ctx.font = T.fs + "px " + T.font;
    ctx.textAlign = "left";
    ctx.textBaseline = "alphabetic";
    ctx.fillText("map shape mismatch", M.l, M.t + 16);
    return;
  }
  const w = p.win;
  const [lo, hi] = _colorRange(p, vals);
  const [nr, ng, nb] = _rgb(T.nodata);
  const off = document.createElement("canvas");
  off.width = nx; off.height = ny;
  const ictx = off.getContext("2d");
  const img = ictx.createImageData(nx, ny);
  for (let i = 0; i < vals.length; i++) {
    const t = vals[i];
    const o = i * 4;
    if (!isFinite(t) || hi === lo) {
      img.data[o] = nr; img.data[o + 1] = ng; img.data[o + 2] = nb;
      img.data[o + 3] = 255;
      continue;
    }
    const c = _colorAt((t - lo) / (hi - lo),
                       (p.color && p.color.map) || "turbo");
    img.data[o] = c[0]; img.data[o + 1] = c[1]; img.data[o + 2] = c[2];
    img.data[o + 3] = 255;
  }
  // Remap only the colour pixels. The solver samples stay unchanged.
  // The lookup costs O(width + height) even on nonuniform meshes.
  if (v.cells) {
    const dpr = window.devicePixelRatio || 1;
    const width = Math.max(1, Math.round(pw * dpr));
    const height = Math.max(1, Math.round(ph * dpr));
    const x = _mapIndices(v.cells[v.axes[0]], w.x0, w.x1, width);
    const y = _mapIndices(v.cells[v.axes[1]], w.y0, w.y1, height);
    off.width = width;
    off.height = height;
    const mapped = ictx.createImageData(width, height);
    const source = new Uint32Array(img.data.buffer);
    const dest = new Uint32Array(mapped.data.buffer);
    for (let j = 0; j < height; j++) {
      const offset = y[j] * nx;
      for (let i = 0; i < width; i++) dest[j * width + i] = source[offset + x[i]];
    }
    ictx.putImageData(mapped, 0, 0);
  } else {
    ictx.putImageData(img, 0, 0);
  }
  /* y 轴第 0 行画在底部（坐标从小到大自下而上） */
  ctx.save();
  ctx.translate(M.l, M.t + ph);
  ctx.scale(1, -1);
  ctx.imageSmoothingEnabled = false;
  if (v.cells) ctx.drawImage(off, 0, 0, pw, ph);
  else ctx.drawImage(off, w.x0 * nx, w.y0 * ny, (w.x1 - w.x0) * nx, (w.y1 - w.y0) * ny,
                     0, 0, pw, ph);
  ctx.restore();
  const xt = _coordTicks(v, v.axes[0], w.x0, w.x1,
                         _tickCount(pw, 130, 3, 5));
  const yt = _coordTicks(v, v.axes[1], w.y0, w.y1,
                         _tickCount(ph, 60, 3, 5));
  _ticksCoords(ctx, v, v.axes[0], M, pw, ph, "x", w, xt, T);
  _ticksCoords(ctx, v, v.axes[1], M, pw, ph, "y", w, yt, T);
}

function _ticksValues(ctx, M, ticks, Y, log, T) {
  ctx.fillStyle = T.tick;
  ctx.font = T.fs + "px " + T.font;
  ctx.textAlign = "right";
  ctx.textBaseline = "middle";
  for (const val of ticks)
    ctx.fillText(log ? "1e" + val.toFixed(1) : _fmtNum(val),
                 M.l - 6, Y(val));
}

function _ticksCoords(ctx, v, axis, M, pw, ph, dir, win, ticks, T) {
  if (!ticks || !ticks.length) return;
  const [k] = _axisScale(v, axis);
  ctx.fillStyle = T.tick;
  ctx.font = T.fs + "px " + T.font;
  let last = null;
  if (dir === "x") {
    const xw = Math.max(1e-9, win.x1 - win.x0);
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    for (const t of ticks) {
      const txt = t.label ?? _fmtNum(t.raw * k);
      if (txt === last && !isIncidenceAngle(axis)) continue;
      last = txt;
      ctx.fillText(txt, M.l + (t.f - win.x0) / xw * pw, M.t + ph + 6);
    }
  } else {
    const yw = Math.max(1e-9, win.y1 - win.y0);
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    for (const t of ticks) {
      const txt = t.label ?? _fmtNum(t.raw * k);
      if (txt === last && !isIncidenceAngle(axis)) continue;
      last = txt;
      ctx.fillText(txt, M.l - 6, M.t + ph - (t.f - win.y0) / yw * ph);
    }
  }
}

function _drawAxes(ctx, v, p, M, pw, ph) {
  const T = theme();
  ctx.strokeStyle = T.frame;
  ctx.lineWidth = 1;
  ctx.strokeRect(M.l, M.t, pw, ph);

  ctx.fillStyle = T.axis;
  ctx.font = T.fs + "px " + T.font;
  ctx.textAlign = "center";
  ctx.textBaseline = "bottom";
  const xa = v.axes[0];
  const xu = _axisScale(v, xa)[1];
  ctx.fillText(_axisName(xa, v) + (xu ? " (" + xu + ")" : ""), M.l + pw / 2, M.t + ph + 32);

  ctx.save();
  ctx.translate(M.l - 54, M.t + ph / 2);
  ctx.rotate(-Math.PI / 2);
  ctx.textBaseline = "top";
  if (v.axes.length === 2) {
    const ya = v.axes[1];
    const yu = _axisScale(v, ya)[1];
    ctx.fillText(_axisName(ya, v) + (yu ? " (" + yu + ")" : ""), 0, 0);
  } else {
    ctx.fillText(_valueName(p, v), 0, 0, ph);
  }
  ctx.restore();
}

function _axisScale(v, axis) {
  const unit = v.units[axis] || "";
  const xs = _plotCoords(v, axis);
  let maxAbs = 0;
  for (const x of xs) if (isFinite(x)) maxAbs = Math.max(maxAbs, Math.abs(x));
  return _unitScale(unit, maxAbs);
}

function _unitScale(unit, maxAbs) {
  if (!unit) return [1, ""];
  if (!maxAbs) return [1, unit];
  if (unit === "m") {
    const a = Math.abs(maxAbs);
    if (a >= 1) return [1, "m"];
    if (a >= 1e-3) return [1e3, "mm"];
    if (a >= 1e-6) return [1e6, "µm"];
    return [1e9, "nm"];
  }
  if (unit === "s") {
    const a = Math.abs(maxAbs);
    if (a >= 1) return [1, "s"];
    if (a >= 1e-3) return [1e3, "ms"];
    if (a >= 1e-6) return [1e6, "µs"];
    if (a >= 1e-9) return [1e9, "ns"];
    if (a >= 1e-12) return [1e12, "ps"];
    return [1e15, "fs"];
  }
  if (unit === "Hz") {
    const a = Math.abs(maxAbs);
    if (a >= 1e12) return [1e-12, "THz"];
    if (a >= 1e9) return [1e-9, "GHz"];
    if (a >= 1e6) return [1e-6, "MHz"];
    return [1, "Hz"];
  }
  return [1, unit];
}

function _fmtNum(v) {
  if (v == null || !isFinite(v)) return "—";
  if (typeof v === "boolean") return v ? "1" : "0";
  const a = Math.abs(v);
  if (a === 0) return "0";
  if (a >= 1e4 || a < 1e-3) {
    const s = v.toExponential(2);
    return s.replace(/\.?0+e/, "e");
  }
  return String(+v.toPrecision(4));
}

/* 色表（只用于显示；colormap 切换 = 换一段 stops） */
const _RAMPS = {
  turbo: [[48, 18, 59], [70, 107, 227], [40, 187, 220], [60, 205, 90],
          [230, 200, 50], [245, 130, 32], [180, 20, 20]],
  viridis: [[68, 1, 84], [59, 82, 139], [33, 145, 140], [94, 201, 98],
            [253, 231, 37]],
  gray: [[0, 0, 0], [255, 255, 255]],
};
const _RAMP_CACHE = {};

function _ramp(name) {
  if (_RAMP_CACHE[name]) return _RAMP_CACHE[name];
  const stops = _RAMPS[name] || _RAMPS.turbo;
  const out = [];
  for (let i = 0; i < 256; i++) {
    const t = i / 255 * (stops.length - 1);
    const j = Math.min(stops.length - 2, Math.floor(t));
    const f = t - j;
    out.push(stops[j].map((c, k) => Math.round(c + (stops[j + 1][k] - c) * f)));
  }
  _RAMP_CACHE[name] = out;
  return out;
}

function _colorAt(t, name) {
  const r = _ramp(name);
  const i = Math.max(0, Math.min(255, Math.round(t * 255)));
  return r[i];
}

function _colorRange(p, vals) {
  const c = p.color || {};
  if (c.fixed && isFinite(c.lo) && isFinite(c.hi) && c.hi > c.lo) {
    if (!p.sel.log) return [c.lo, c.hi];
    const lo = c.lo > 0 ? Math.log10(c.lo) : -300;
    return [lo, Math.log10(c.hi)];
  }
  return _extent(vals);
}

function _colorLabel(p, v) {
  return _fmtNum(p.sel.log ? Math.pow(10, v) : v);
}

/* ── 接线：按钮发 genie-plot；面板尺寸变化重画 ───────────────────── */
window.addEventListener("genie-plot", (e) => {
  const d = e && e.detail;
  if (d) openPlot(d);
});

function _init() {
  const panel = document.getElementById("visualize-panel");
  if (!panel) return;
  const fit = () => {
    panel.classList.toggle("viz-narrow", panel.clientWidth < 440);
  };
  const redraw = () => {
    const p = activePlot();
    if (!p) return;
    drawActive();
    _drawColorbar(p);
  };
  fit();
  if (typeof ResizeObserver !== "undefined") {
    let pending = false;
    _ro = new ResizeObserver(() => {
      if (pending) return;
      pending = true;
      window.requestAnimationFrame(() => { pending = false; fit(); redraw(); });
    });
    _ro.observe(panel);
  }
  window.addEventListener("resize", () => { fit(); redraw(); });
}
if (document.readyState === "loading")
  document.addEventListener("DOMContentLoaded", _init);
else _init();
