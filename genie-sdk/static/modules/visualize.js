/* modules/visualize.js — Visualize 面板（Q68：结果画图重做）
 *
 * 一个执行面：Plot 按钮 → 新建 plot → exec `genie._plot_data(...)` →
 * 环里的 `out(kind="dataset")` 事件（rid 配对）→ 画布。取数只消费
 * /3 Dataset 的真轴（dims/coords/units）；轴/切片决定权在 worker 的
 * `core/results.dataset_view`，前端只渲染，不补默认、不折叠数据。
 *
 * 一个事实一个主人：plot 列表 = 本模块内存（UI 状态，不落档）；
 * 数据 = worker 的结果档（每次 Refresh 重读，没有本地副本缓存）。
 */
import { exec } from "../core/bus.js";
import { Dock } from "./dock.js";
import { py } from "./util.js";

const COMPONENTS = [["abs", "|value|"], ["real", "real"],
                    ["imag", "imag"], ["angle", "phase"]];

let _seq = 0;
const _plots = [];             // [{id,name,src,output,outputs,view,sel,slices,...}]
let _active = null;
const _pending = new Map();    // rid → plot
let _ro = null;

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

function activePlot() { return _plots.find((p) => p.id === _active) || null; }

/* ── 对外：卡片上的按钮发 genie-plot，本模块接住 ─────────────────── */
export function openPlot(src) {
  if (!src || !src.addr) return null;
  const id = "plot" + (++_seq);
  const p = { id, name: "Plot " + _seq, src,
              output: src.output || null,
              outputs: src.outputs || null,
              view: null, error: "", loading: false,
              sel: { field: null, x: null, y: null, comp: "abs", log: false },
              slices: {}, pending: false, queued: false, timer: 0,
              queueTimer: 0 };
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

/* 取数（一条 exec → 一条 dataset 事件；rid 配对）────────────────── */
/* 前一个 exec 的 dataset 事件在 done 之前到达；马上再发 exec 会撞 busy。
 * 需要"响应后自动再取"的场景（sweep 先列输出）统一隔 300ms 排队。 */
function queueRequest(p, delay) {
  if (p.queueTimer) clearTimeout(p.queueTimer);
  p.queueTimer = setTimeout(() => {
    p.queueTimer = 0;
    if (!_plots.includes(p)) return;
    request(p);
  }, delay == null ? 300 : delay);
}

function request(p) {
  if (p.pending) { p.queued = true; return; }
  p.pending = true;
  p.loading = true;
  p.error = "";
  const rid = "p" + Date.now().toString(36) + "-" + (++_seq);
  p.rid = rid;
  _pending.set(rid, p);
  const args = ["rid=" + py(rid)];
  if (p.output) args.push("output=" + py(p.output));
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
  p.view = v;
  p.error = "";
  if (!p.sel.field || !v.fields.some((f) => f.name === p.sel.field))
    p.sel.field = v.field;
  p.sel.x = v.axes[0] || null;
  p.sel.y = v.axes[1] || null;
  if (!v.complex) p.sel.comp = "abs";
}

/* ── 渲染：页签 + 当前 plot ───────────────────────────────────────── */
function renderTabs() {
  const bar = document.getElementById("viz-tabs");
  if (!bar) return;
  bar.textContent = "";
  bar.classList.toggle("hidden", !_plots.length);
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
    bar.appendChild(t);
  }
}

function _label(text) {
  return el("span", "viz-field-label", text);
}

function _select(opts, val, onchange, aria) {
  const s = el("select", "viz-sel");
  if (aria) s.setAttribute("aria-label", aria);
  for (const o of opts) {
    const op = el("option", null, o[1]);
    op.value = o[0];
    s.appendChild(op);
  }
  s.value = val == null ? "" : String(val);
  s.addEventListener("change", () => onchange(s.value));
  return s;
}

function renderBody() {
  const host = document.getElementById("viz-body");
  if (!host) return;
  host.textContent = "";
  const p = activePlot();
  if (!p) return;
  const wrap = el("div", "viz-plot");
  host.appendChild(wrap);

  /* 头：名字 + 来源 + Refresh（sweep 还有输出选择） */
  const head = el("div", "viz-head");
  head.appendChild(el("span", "viz-title", p.name));
  head.appendChild(el("span", "viz-source", _sourceLabel(p)));
  if (p.src.kind === "sweep") {
    const outs = (p.outputs || p.src.outputs || []);
    if (outs.length) {
      const sel = _select(outs.map((o) => [o, o]), p.output,
        (v) => {
          p.output = v;
          p.view = null;
          p.sel = { field: null, x: null, y: null, comp: "abs", log: p.sel.log };
          p.slices = {};
          request(p);
        }, "Sweep result to plot");
      head.appendChild(_label("output"));
      head.appendChild(sel);
    } else {
      head.appendChild(el("span", "viz-hint", "reading outputs…"));
    }
  }
  const refresh = el("button", "mini viz-refresh", "Refresh");
  refresh.type = "button";
  refresh.title = "Re-read this result from the .gensim";
  refresh.addEventListener("click", () => request(p));
  head.appendChild(refresh);
  wrap.appendChild(head);

  if (p.error) wrap.appendChild(el("div", "viz-error", p.error));

  const v = p.view;
  if (!v) {
    if (p.loading) wrap.appendChild(el("div", "viz-loading", "Loading…"));
    return;
  }

  /* 标量输出（无轴）：只有字段/分量选择 + 一个数，没有 x/y/切片 */
  if (!v.dims.length) {
    if (v.fields.length > 1 || v.complex) {
      const bar = el("div", "viz-controls");
      if (v.fields.length > 1) {
        bar.appendChild(_label("field"));
        bar.appendChild(_select(v.fields.map((f) => [f.name, f.name]),
          p.sel.field, (name) => {
            p.sel.field = name;
            p.sel.x = null;
            p.sel.y = null;
            p.slices = {};
            request(p);
          }, "Field"));
      }
      if (v.complex) {
        bar.appendChild(_label("component"));
        bar.appendChild(_select(COMPONENTS, p.sel.comp, (c) => {
          p.sel.comp = c;
          request(p);
        }, "Complex component"));
      }
      wrap.appendChild(bar);
    }
    const cwrap = el("div", "viz-canvas-wrap");
    const cv = el("canvas", "viz-canvas");
    cwrap.appendChild(cv);
    wrap.appendChild(cwrap);
    const foot = el("div", "viz-foot");
    foot.appendChild(el("span", null, "field " + v.field
      + (v.complex ? " · " + _compLabel(p.sel.comp) : "")));
    wrap.appendChild(foot);
    window.requestAnimationFrame(() => draw(p, cv));
    return;
  }

  /* 控件：字段 / x / y / 分量 / 标度 */
  const bar = el("div", "viz-controls");
  bar.appendChild(_label("field"));
  bar.appendChild(_select(v.fields.map((f) => [f.name, f.name]), p.sel.field,
    (name) => {
      p.sel.field = name;
      p.sel.x = null;
      p.sel.y = null;
      p.slices = {};
      request(p);
    }, "Field"));
  bar.appendChild(_label("x"));
  bar.appendChild(_select(v.dims.map((a) => [a, a]), p.sel.x || "",
    (a) => {
      p.sel.x = a || null;
      if (p.sel.y === a) p.sel.y = null;
      if (a) delete p.slices[a];
      request(p);
    }, "X axis"));
  const yOpts = [["", "(line)"]].concat(
    v.dims.filter((a) => a !== p.sel.x).map((a) => [a, a]));
  bar.appendChild(_label("y"));
  bar.appendChild(_select(yOpts, p.sel.y || "", (a) => {
    p.sel.y = a || null;
    if (a) delete p.slices[a];
    request(p);
  }, "Y axis"));
  const fm = v.fields.find((f) => f.name === v.field) || {};
  if (fm.complex) {
    bar.appendChild(_label("component"));
    bar.appendChild(_select(COMPONENTS, p.sel.comp, (c) => {
      p.sel.comp = c;
      request(p);
    }, "Complex component"));
  }
  bar.appendChild(_label("scale"));
  bar.appendChild(_select([["linear", "linear"], ["log", "log10"]],
    p.sel.log ? "log" : "linear", (s) => {
      p.sel.log = s === "log";
      drawActive();
    }, "Value scale"));
  wrap.appendChild(bar);

  /* 切片：未画成 x/y 的轴，缺省峰值、可手动拖 */
  const sliced = v.dims.filter((a) => a !== p.sel.x && a !== p.sel.y);
  if (sliced.length) {
    const sl = el("div", "viz-slices");
    for (const a of sliced) {
      const n = v.sizes[a] || 1;
      const cur = p.slices[a] != null ? p.slices[a] : (v.slices[a] || 0);
      const row = el("span", "viz-slice");
      row.appendChild(_label(a + " = " + _sliceText(v, a, cur, n)));
      if (n > 1) {
        const r = el("input", "viz-range");
        r.type = "range";
        r.min = "0";
        r.max = String(n - 1);
        r.step = "1";
        r.value = String(cur);
        r.setAttribute("aria-label", "Slice " + a);
        const val = row.firstChild;
        r.addEventListener("input", () => {
          val.textContent = a + " = " + _sliceText(v, a, +r.value, n);
        });
        r.addEventListener("change", () => {
          p.slices[a] = +r.value;
          request(p);
        });
        row.appendChild(r);
        const peak = el("button", "mini viz-peak", "peak");
        peak.type = "button";
        peak.title = "Back to the peak slice";
        peak.addEventListener("click", () => {
          delete p.slices[a];
          request(p);
        });
        row.appendChild(peak);
      }
      sl.appendChild(row);
    }
    wrap.appendChild(sl);
  }

  const cwrap = el("div", "viz-canvas-wrap");
  const cv = el("canvas", "viz-canvas");
  cwrap.appendChild(cv);
  wrap.appendChild(cwrap);
  const foot = el("div", "viz-foot");
  foot.appendChild(el("span", null, "field " + v.field
    + (v.complex ? " · " + _compLabel(p.sel.comp) : "")));
  const stride = Object.entries(v.stride || {});
  if (stride.length)
    foot.appendChild(el("span", null, "stride "
      + stride.map(([a, s]) => a + "×" + s).join(", ")));
  const range = _rangeText(v);
  if (range) foot.appendChild(el("span", null, range));
  if (v.values.some((x) => x == null))
    foot.appendChild(el("span", null, "gray = no data"));
  foot.appendChild(el("span", null, _shapeText(v)));
  wrap.appendChild(foot);
  window.requestAnimationFrame(() => draw(p, cv));
}

function _sourceLabel(p) {
  const s = p.src;
  if (s.kind === "sweep")
    return "Sweep " + s.name + (p.output ? " · " + p.output : "");
  if (s.kind === "analysis") return "Analysis " + s.name;
  return s.addr;
}

function _compLabel(c) {
  return ({ abs: "|value|", real: "real", imag: "imag", angle: "phase" })[c]
    || c;
}

function _shapeText(v) {
  if (!v.dims.length) return "scalar";
  return v.axes.join(" × ")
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
  const c = v.slice_coords && v.slice_coords[axis];
  if (idx === (v.slices[axis] || 0) && c != null) {
    const [k, unit] = _unitScale(v.units[axis] || "", Math.abs(c));
    return _fmtNum(c * k) + (unit ? " " + unit : "")
      + " (" + (idx + 1) + "/" + n + ")";
  }
  return (idx + 1) + "/" + n;
}

/* ── 画布 ─────────────────────────────────────────────────────────── */
function drawActive() {
  const p = activePlot();
  if (!p || !p.view) return;
  const cv = document.querySelector(".viz-canvas");
  if (cv) draw(p, cv);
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
  ctx.fillStyle = "#fff";
  ctx.fillRect(0, 0, W, H);

  const M = { l: 62, r: 16, t: 14, b: 40 };
  const pw = W - M.l - M.r, ph = H - M.t - M.b;
  if (pw < 20 || ph < 20) return;

  if (!v.dims.length) {
    ctx.fillStyle = "#111";
    ctx.font = "600 18px system-ui, sans-serif";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText("scalar = " + _fmtNum(v.scalar), W / 2, H / 2);
    return;
  }
  if (v.axes.length === 2) _drawMap(ctx, v, p, M, pw, ph);
  else _drawLine(ctx, v, p, M, pw, ph);
  _drawAxes(ctx, v, p, M, pw, ph);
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
  if (lo === hi) { const d = Math.abs(lo) || 1; lo -= d * 0.05; hi += d * 0.05; }
  return [lo, hi];
}

const PAD = 0.04;

function _grid(ctx, M, pw, ph) {
  ctx.strokeStyle = "#eef1f4";
  ctx.lineWidth = 1;
  for (let k = 0; k <= 4; k++) {
    const y = M.t + ph * k / 4;
    ctx.beginPath(); ctx.moveTo(M.l, y); ctx.lineTo(M.l + pw, y); ctx.stroke();
    const x = M.l + pw * k / 4;
    ctx.beginPath(); ctx.moveTo(x, M.t); ctx.lineTo(x, M.t + ph); ctx.stroke();
  }
}

function _drawLine(ctx, v, p, M, pw, ph) {
  const vals = _vals(p, v);
  const [lo, hi] = _extent(vals);
  const pad = (hi - lo) * PAD;
  const y0 = lo - pad, y1 = hi + pad;
  const n = vals.length;
  const X = (i) => M.l + (n <= 1 ? pw / 2 : pw * i / (n - 1));
  const Y = (y) => M.t + ph - (y - y0) / (y1 - y0) * ph;
  _grid(ctx, M, pw, ph);
  ctx.strokeStyle = "#1f62b0";
  ctx.lineWidth = 1.6;
  ctx.lineJoin = "round";
  let open = false;
  for (let i = 0; i < n; i++) {
    const y = vals[i];
    if (!isFinite(y)) { open = false; continue; }
    const px = X(i), py = Y(y);
    if (!open) { ctx.beginPath(); ctx.moveTo(px, py); open = true; }
    else ctx.lineTo(px, py);
  }
  ctx.stroke();
  _ticksValues(ctx, M, pw, ph, lo, hi, p);
  _ticksCoords(ctx, v, v.axes[0], M, pw, ph, "x");
}

function _drawMap(ctx, v, p, M, pw, ph) {
  const vals = _vals(p, v);
  const nx = (v.coords[v.axes[0]] || []).length;
  const ny = nx ? Math.round(vals.length / nx) : 0;
  if (!nx || !ny || ny * nx !== vals.length) {
    ctx.fillStyle = "#b42318";
    ctx.font = "12px system-ui, sans-serif";
    ctx.fillText("map shape mismatch", M.l, M.t + 16);
    return;
  }
  const [lo, hi] = _extent(vals);
  const off = document.createElement("canvas");
  off.width = nx; off.height = ny;
  const ictx = off.getContext("2d");
  const img = ictx.createImageData(nx, ny);
  for (let i = 0; i < vals.length; i++) {
    const t = vals[i];
    const o = i * 4;
    if (!isFinite(t) || hi === lo) {
      img.data[o] = 235; img.data[o + 1] = 238; img.data[o + 2] = 242;
      img.data[o + 3] = 255;
      continue;
    }
    const c = _turbo((t - lo) / (hi - lo));
    img.data[o] = c[0]; img.data[o + 1] = c[1]; img.data[o + 2] = c[2];
    img.data[o + 3] = 255;
  }
  ictx.putImageData(img, 0, 0);
  /* y 轴第 0 行画在底部（坐标从小到大自下而上） */
  ctx.save();
  ctx.translate(M.l, M.t + ph);
  ctx.scale(1, -1);
  ctx.imageSmoothingEnabled = false;
  ctx.drawImage(off, 0, 0, pw, ph);
  ctx.restore();
  _ticksCoords(ctx, v, v.axes[0], M, pw, ph, "x");
  _ticksCoords(ctx, v, v.axes[1], M, pw, ph, "y");
}

function _ticksValues(ctx, M, pw, ph, lo, hi, p) {
  ctx.fillStyle = "#475569";
  ctx.font = "10px system-ui, sans-serif";
  ctx.textAlign = "right";
  ctx.textBaseline = "middle";
  for (let k = 0; k <= 4; k++) {
    const y = M.t + ph * (1 - k / 4);
    const val = lo + (hi - lo) * k / 4;
    ctx.fillText(p.sel.log ? "1e" + val.toFixed(1) : _fmtNum(val),
                 M.l - 6, y);
  }
}

function _ticksCoords(ctx, v, axis, M, pw, ph, dir) {
  const xs = v.coords[axis] || [];
  if (!xs.length) return;
  const [k, unit] = _axisScale(v, axis);
  const step = xs.length <= 1 ? 0 : Math.min(4, xs.length - 1);
  ctx.fillStyle = "#475569";
  ctx.font = "10px system-ui, sans-serif";
  if (dir === "x") {
    ctx.textAlign = "center";
    ctx.textBaseline = "top";
    for (let i = 0; i <= step; i++) {
      const j = step ? Math.round((xs.length - 1) * i / step) : 0;
      const x = M.l + (step ? pw * i / step : pw / 2);
      ctx.fillText(_fmtNum(xs[j] * k), x, M.t + ph + 6);
    }
  } else {
    ctx.textAlign = "right";
    ctx.textBaseline = "middle";
    for (let i = 0; i <= step; i++) {
      const j = step ? Math.round((xs.length - 1) * i / step) : 0;
      const y = M.t + ph * (step ? 1 - i / step : 0.5);
      ctx.fillText(_fmtNum(xs[j] * k), M.l - 6, y);
    }
  }
}

function _drawAxes(ctx, v, p, M, pw, ph) {
  ctx.strokeStyle = "#cbd5e1";
  ctx.lineWidth = 1;
  ctx.strokeRect(M.l, M.t, pw, ph);

  ctx.fillStyle = "#334155";
  ctx.font = "11px system-ui, sans-serif";
  ctx.textAlign = "center";
  ctx.textBaseline = "bottom";
  const xa = v.axes[0];
  const xu = _axisScale(v, xa)[1];
  ctx.fillText(xa + (xu ? " (" + xu + ")" : ""), M.l + pw / 2, M.t + ph + 32);

  ctx.save();
  ctx.translate(12, M.t + ph / 2);
  ctx.rotate(-Math.PI / 2);
  ctx.textBaseline = "top";
  if (v.axes.length === 2) {
    const ya = v.axes[1];
    const yu = _axisScale(v, ya)[1];
    ctx.fillText(ya + (yu ? " (" + yu + ")" : ""), 0, 0);
  } else {
    ctx.fillText(v.field
      + (v.complex ? " · " + _compLabel(p.sel.comp) : ""), 0, 0);
  }
  ctx.restore();
}

/* 轴单位取整条轴的最大量级（刻度不混单位）。 */
function _axisScale(v, axis) {
  const unit = v.units[axis] || "";
  const xs = v.coords[axis] || [];
  let maxAbs = 0;
  for (const x of xs) if (isFinite(x)) maxAbs = Math.max(maxAbs, Math.abs(x));
  return _unitScale(unit, maxAbs);
}

/* ── 数值/单位格式（显示层，不改数据）────────────────────────────── */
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
  const a = Math.abs(v);
  if (a === 0) return "0";
  if (a >= 1e4 || a < 1e-3) {
    const s = v.toExponential(2);
    return s.replace(/\.?0+e/, "e");
  }
  return String(+v.toPrecision(4));
}

/* 色表（turbo 近似；只用于显示） */
const _TURBO = (() => {
  const stops = [
    [48, 18, 59], [70, 107, 227], [40, 187, 220], [60, 205, 90],
    [230, 200, 50], [245, 130, 32], [180, 20, 20],
  ];
  const out = [];
  for (let i = 0; i < 256; i++) {
    const t = i / 255 * (stops.length - 1);
    const j = Math.min(stops.length - 2, Math.floor(t));
    const f = t - j;
    out.push(stops[j].map((c, k) => Math.round(c + (stops[j + 1][k] - c) * f)));
  }
  return out;
})();

function _turbo(t) {
  const i = Math.max(0, Math.min(255, Math.round(t * 255)));
  return _TURBO[i];
}

/* ── 接线：按钮发 genie-plot；面板尺寸变化重画 ───────────────────── */
window.addEventListener("genie-plot", (e) => {
  const d = e && e.detail;
  if (d) openPlot(d);
});

function _init() {
  const panel = document.getElementById("visualize-panel");
  if (!panel) return;
  if (typeof ResizeObserver !== "undefined") {
    _ro = new ResizeObserver(() => drawActive());
    _ro.observe(panel);
  }
  window.addEventListener("resize", drawActive);
}
if (document.readyState === "loading")
  document.addEventListener("DOMContentLoaded", _init);
else _init();
