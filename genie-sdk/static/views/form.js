import { runAfterEdits } from "../core/ring.js";
import { timeSolver, toast } from "../modules/state.js";
import { el, py, parseComplex, formatComplex, buildCommand } from "../modules/util.js";
import { GEO_TYPE_LABEL, previewEl } from "./previews.js";

const MAT_TYPE_LABEL = { const: "Const material", lorentz: "Lorentz material" };
const SRC_TYPE_LABEL = { soft_source: "Soft source", plane_wave: "Plane wave",
  gaussian_beam: "Gaussian beam" };
const MON_TYPE_LABEL = { time: "Time monitor", freq: "Frequency monitor",
  index: "Index monitor", mode: "Mode monitor" };
import { materialPlot, plotSvg, bindPlot, requestMaterialFit } from "./material.js";
import { KIT, edit } from "./kit.js";
import { C0 } from "../modules/constants.js";
"use strict";

export const FIELD_UNITS = {
  len:  { toSI: (v) => v * 1e-6,  toUser: (v) => v * 1e6,
          label: "µm", suffix: "µm", si: "m",  hint: "len" },
  wl:   { toSI: (v) => v * 1e-9,  toUser: (v) => v * 1e9,
          label: "nm", suffix: "nm", si: "m",  hint: "len" },
  time: { toSI: (v) => v * 1e-15, toUser: (v) => v * 1e15,
          label: "fs", suffix: "fs", si: "s",  hint: "time" },
  freq: { toSI: (v) => v * 1e12,  toUser: (v) => v / 1e12,
          label: "THz", suffix: "THz", si: "Hz", hint: "freq" },
  /* ang 的值口径是 THz(ω=2πf)，后缀写不下也不该误读——框内不出后缀，
   * 单位仍在标签里说明 */
  ang:  { toSI: (v) => v * 2 * Math.PI * 1e12,
          toUser: (v) => v / (2 * Math.PI * 1e12),
          label: "THz(ω=2πf)", suffix: null, si: "rad/s", hint: "ang" },
};

// 可解析的友好显示：6 位有效数字、非极端量级用十进制（0.5 / 381.97）
export function fmtUserNum(x) {
  if (typeof x !== "number" || !isFinite(x)) return "";
  return String(parseFloat(x.toPrecision(6)));
}

export function _dispValue(val, unit) {
  if (Array.isArray(val))
    return val.map((x) =>
      typeof x === "number" && unit ? fmtUserNum(unit.toUser(x))
      : x == null ? "" : String(x)).join(", ");
  if (typeof val === "number" && unit) return fmtUserNum(unit.toUser(val));
  return val == null ? "" : String(val);
}

export const _UNIT_SUFFIX = {
  m: 1, dm: 1e-1, cm: 1e-2, mm: 1e-3,
  um: 1e-6, "µm": 1e-6, "μm": 1e-6, nm: 1e-9, pm: 1e-12,
  s: 1, ms: 1e-3, us: 1e-6, "µs": 1e-6, "μs": 1e-6,
  ns: 1e-9, ps: 1e-12, fs: 1e-15,
  thz: 1e12, ghz: 1e9, mhz: 1e6, khz: 1e3, hz: 1,
};
// 带单位的值（2026-11-29 站长拍：**只有方括号一种写法**）：`0.5[um]`。
export function parseSuffixed(t) {
  const m = String(t).trim().match(
    /^([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*\[\s*([a-zA-Zµμ]+)\s*\]$/);
  if (!m) return NaN;
  const f = _UNIT_SUFFIX[m[2].toLowerCase()];
  return f === undefined ? NaN : Number(m[1]) * f;
}

// 裸后缀（0.5um）单独识别：它既不是合法单位写法、也不该被当表达式透传
export function looksLikeBareUnit(t) {
  return /^[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?\s*[a-zA-Zµμ]+$/
    .test(String(t || "").trim());
}

const DOMAIN_FACES = ["x_min", "x_max", "y_min", "y_max", "z_min", "z_max"];

function _fmtSeg(t) {
  return t.map((s) => `${(s.d * 1e9).toPrecision(3)}nm`).join(" | ");
}

// 原生对表：范围 = wire 的 center / size 槽对，setSlot(轴号, 字段, 值) 写回。
function CS_PAIR_TABLE({ caption, path, center, size, setSlot, centerOnly }) {
  const AX = ["x", "y", "z"];
  const val = (arr, i) => (Array.isArray(arr) ? arr[i] : undefined);
  const cell = (field, i) => {
    const c = {
      kind: "num", path: path + "." + field + "." + i, unit: "len",
      value: val(field === "center" ? center : size, i),
      onSet: (v) => setSlot(i, field, v),
    };
    if (field === "size" && centerOnly && centerOnly.includes(i))
      c.disabled = true;
    return c;
  };
  return { type: "table", caption,
    cols: AX.map((a) => ({ label: a, unit: "µm" })),
    rows: [
      { label: "center", cells: AX.map((a, i) => cell("center", i)) },
      { label: "size", cells: AX.map((a, i) => cell("size", i)) },
    ] };
}

// 整对的写腿镜像：有值的槽原样保留（表达式串也是），缺的槽补 fill。
function csPair(center, size, fill = 0) {
  return {
    c: [0, 1, 2].map((k) =>
      (Array.isArray(center) && center[k] != null) ? center[k] : fill),
    z: [0, 1, 2].map((k) =>
      (Array.isArray(size) && size[k] != null) ? size[k] : null),
  };
}

// 一条 exec 写回 center + size（一次往返）。
function csWrite(addr, center, size) {
  edit("genie.set(" + JSON.stringify(addr) + ", center=" + py(center)
    + ", size=" + py(size) + ")");
}

const MODE_FACES = { x: ["y_min", "y_max", "z_min", "z_max"],
                     y: ["x_min", "x_max", "z_min", "z_max"],
                     z: ["x_min", "x_max", "y_min", "y_max"] };

// 单字段写腿：genie.set(<地址字面量>, <字段>=<字面量>)；地址的引号种类由调用方给。
const setVia = (addrLit) => (field, literal) => {
  edit("genie.set(" + addrLit + ", " + field + "=" + literal + ")");
};

// 只拦截写错单位的单个字面量。表达式保持原文，由 SDK 求值。
function meshInput(length, write) {
  return {
    kind: "num", unit: length ? "len" : null,
    onSet: (value, input) => {
      if (!Number.isNaN(parseSuffixed(input.value))) {
        if (!length) return KIT._reject(input, "Enter a refinement factor without units.");
        if (!lengthList(input.value)) return KIT._reject(input, "Enter a length, e.g. 15[nm].");
      }
      write(value);
    },
  };
}

// 段表与均匀步长逐轴互斥。时域求解器可规划，只有 FDTD 可设置每波长网格数。
function MESH_SECTIONS({ axes, d, key, path, addrLit, solver, commit }) {
  let ppwError = null;
  const onAuto = () => {
    if (ppwError) return toast(ppwError, "err");
    runAfterEdits(buildCommand(solver, true), { echo: true })
      .catch((err) => toast(err.message, "err"));
  };
  const uniform = axes.filter((a) => !Array.isArray(d[`${a}_spacing`]));
  const has = uniform.length < axes.length;
  const gridItems = [{ type: "row", label: "Grid mode", controls: [{
      kind: "select", value: has ? "Auto" : "Manual",
      options: solver || has ? ["Manual", "Auto"] : ["Manual"],
      confirm: has
        ? "Switching to Manual clears all mesh segment tables. Continue?"
        : null,
      onPick: (v, select) => {
        if (v === "Auto") {
          if (solver && !has) {
            select.value = "Manual";  // 自动规划成功回填后才显示 Auto。
            onAuto();
          }
        } else if (has) {
          edit("genie.set(" + addrLit + ", "
            + axes.map((a) => `${a}_spacing=None`).join(", ") + ")");
        }
      } }] }];
  if (uniform.length) {
    gridItems.push({ type: "table", caption: "Base mesh step",
      cols: uniform.map((a) => ({ label: `d${a}`, unit: "µm" })),
      rows: [{ cells: uniform.map((a) => ({
        path: `${path}.d${a}`, value: d[`d${a}`],
        ...meshInput(true, (v) => commit(`d${a}`, py(v))),
      })) }] });
  }
  if (solver?.kind === "fdtd") {
    gridItems.push({ type: "row", label: "Auto mesh · points per wavelength (PPW)", controls: [{
      kind: "str", path: "fdtd.ppw", value: solver.config.ppw,
      hint: "Enter a positive integer or a parameter expression.",
      validate: (s) => {
        const values = numberList(s);
        const v = values?.[0];
        const valid = values?.length === 1 && (typeof v === "number"
          ? Number.isSafeInteger(v) && v > 0
          : !looksLikeBareUnit(v) && Number.isNaN(parseSuffixed(v)));
        ppwError = valid ? null : "PPW must be a positive integer or a parameter expression.";
        return ppwError;
      },
      onSet: (s) => commit("ppw", py(numberList(s)[0])),
    }] }, { type: "note", text: "Higher PPW targets a finer mesh in each material. "
      + (has ? "Rebuild to replace the current mesh on all axes."
             : "Choose Auto to apply it. Manual steps stay unchanged until then.") });
    if (has) gridItems.push({ type: "row", controls: [{
      kind: "button", text: "Rebuild auto mesh", onClick: onAuto,
    }] });
  }
  const sections = [{ type: "section", key: key + ":grid", title: "Base mesh",
    open: true, items: gridItems }];
  if (has) {
    const items = axes.filter((a) => Array.isArray(d[`${a}_spacing`]))
      .map((a) => ({ type: "row", label: `${a}_spacing`,
        controls: [{ kind: "text",
          text: `${d[`${a}_spacing`].length} segments · `
            + `${_fmtSeg(d[`${a}_spacing`])}` }] }));
    items.push({ type: "note",
      text: "Each table replaces the step on its axis. Switching to Manual clears all tables." });
    sections.push({ type: "section", key: key + ":segments",
      title: "Auto mesh · segments", open: false, items });
  }
  return sections;
}

// Boundary 节（Boundary type → Bloch → PML；fdtd 六面与 mode 四缘同一副）：
// kAxes = Bloch k 列 [轴名, 在 k 向量里的下标]；边界表每次读最新再整份写回（连改两面不互相覆盖）。
function BOUNDARY_ITEMS({ faces, bnd, holder, path, kAxes, commit, allowPml = true }) {
  const kindOf = (f) => (bnd[f] || {}).kind || "";
  const write = (mutate) => {
    const cur = holder.boundary || {};
    const nb = {};
    for (const k of Object.keys(cur)) nb[k] = Object.assign({}, cur[k]);
    mutate(nb);
    holder.boundary = nb;
    commit("boundary", py(nb));
  };
  // 周期性是整轴的约束。切入、切出都成对写，常规边界仍按面独立编辑。
  const paired = (kind) => kind === "periodic" || kind === "bloch";
  const setKind = (face, kind) => write((nb) => {
    const other = faces.find((f) => f[0] === face[0] && f !== face);
    const pair = paired(kind) || paired(nb[other]?.kind);
    const existing = kind === "bloch" && Object.values(nb).find((b) => b.kind === kind);
    nb[face] = existing ? { ...existing } : { kind };
    if (pair) nb[other] = { ...nb[face] };
  });
  const faceCols = faces.map((f) => ({ label: f.replace("_", " ") }));
  const blochFaces = faces.filter((f) => kindOf(f) === "bloch");
  const items = [{
    type: "table", caption: "Boundary type", cols: faceCols,
    rows: [{ cells: faces.map((f) => ({
      kind: "select", path: `${path}.boundary.${f}.kind`, value: kindOf(f),
      options: ["pec", "pmc", "periodic", ...(allowPml ? ["pml"] : []), "bloch"],
      aria: `${f} boundary type`,
      onSet: (v) => setKind(f, v),
    })) }],
  }, { type: "note", text: "Periodic and Bloch apply to both ends of an axis." }];
  if (blochFaces.length) {
    const f0 = blochFaces[0];
    const hasSource = path === "domain";
    const fromSource = hasSource && bnd[f0].from_source === true;
    const commitBloch = (patch) => write((nb) => {
      for (const f of faces) if (nb[f]?.kind === "bloch") Object.assign(nb[f], patch);
    });
    const cols = kAxes.map(([a]) => ({ label: `k${a}`, unit: "rad/m" }));
    const cells = kAxes.map(([a, i]) => {
      // MODE 脚本可按轴给不同的向量，每轴只消费自己那一项。
      const source = blochFaces.find((f) => f[0] === a) || f0;
      return { kind: "num", group: true, disabled: fromSource,
        path: `${path}.boundary.${f0}.k.${i}`, value: bnd[source].k?.[i],
        aria: `Bloch k${a} (rad/m)` };
    });
    if (hasSource) {
      cols.unshift({ label: "From source" });
      cells.unshift({ kind: "select", path: `${path}.boundary.${f0}.from_source`,
        value: fromSource ? "yes" : "no", options: ["no", "yes"],
        aria: "Use the source wave vector",
        onSet: (v) => commitBloch({ from_source: v === "yes" }) });
    }
    items.push({
      type: "table", caption: "Bloch", cols,
      rows: [{ cells, onRow: (v) => {
        const k = [0, 0, 0];
        kAxes.forEach(([, i], j) => { k[i] = v[j]; });
        commitBloch({ k });
      } }],
    });
    if (fromSource) items.push({ type: "note",
      text: "The TFSF plane wave sets the wave vector at run time." });
  }
  if (faces.some((f) => kindOf(f) === "pml")) {
    items.push({ type: "table", caption: "PML", cols: faceCols,
      rows: [["layers", "layers"], ["κ", "kappa_max"], ["order", "order"], ["reflection", "reflection"]]
        .map(([label, key]) => ({
          label,
          cells: faces.map((f) => {
            const isPml = kindOf(f) === "pml";
            const b = bnd[f] || {};
            return {
              kind: "num", path: `${path}.boundary.${f}.${key}`,
              value: isPml ? b[key] : undefined,
              disabled: !isPml,
              aria: `${f} pml ${label}`,
              hint: isPml ? `${f} · pml ${label}` : `${f} is not PML`,
              onSet: (v) => write((nb) => { nb[f] = Object.assign({}, b, { [key]: v }); }),
            };
          }),
        })) });
  }
  return items;
}

export function DOMAIN_SCHEMA(sv, gs, setGs, gmon, setGm) {
  const cfg = sv.config || {};
  const d = cfg.domain || {};
  const commit = setVia(py(sv.name));

  /* 1. General settings —— 域放置（center/size 原生对表）+ 时间步进 */
  const pair = csPair(d.center, d.size);   /* 本 render 的镜像（逐格累加） */
  const setSlot = (i, field, v) => {
    (field === "center" ? pair.c : pair.z)[i] = v;
    csWrite(sv.name, pair.c, pair.z);  /* 一条 exec 写对（同 source 先例） */
  };

  const sections = [{
    type: "section", key: "domain:general", title: "General settings", open: true,
    items: [
      CS_PAIR_TABLE({ caption: "Domain range", path: "domain",
        center: d.center, size: d.size, setSlot }),
      { type: "table", caption: sv.kind.toUpperCase() + " solver settings",
        cols: [{ label: "time", unit: "fs" }, { label: "CFL" },
               { label: "auto shutoff" }],
        rows: [{
          cells: [
            { kind: "num", path: "domain.total_time", value: d.total_time,
              unit: "time", onSet: (v) => commit("total_time", py(v)) },
            { kind: "num", path: "domain.cfl", value: d.cfl,
              onSet: (v) => commit("cfl", py(v)) },
            { kind: "num", path: "domain.auto_shutoff", value: d.auto_shutoff,
              hint: "field-energy shutoff ratio; 0 = off",
              onSet: (v) => commit("auto_shutoff", py(v)),
              onClear: () => commit("auto_shutoff", "0.0") },
          ],
        }],
      },
    ],
  }];

  if (sv.kind === "dgtd") {
    const choice = (key, options) => ({
      kind: "select", path: "dgtd." + key, options, value: cfg[key],
      onSet: (value) => commit(key, py(value)),
    });
    sections[0].items.push({
      type: "table", caption: "Spatial discretization",
      cols: [{ label: "Element" }, { label: "Degree" }, { label: "Flux" }, { label: "Precision" }],
      rows: [{ cells: [
        choice("element", ["hex", "tet"]),
        { kind: "num", path: "dgtd.degree", value: cfg.degree,
          hint: cfg.element === "tet" ? "1–4" : "1–6", onSet: (v) => commit("degree", py(v)) },
        choice("flux", ["upwind", "central"]), choice("precision", ["single", "double"]),
      ] }],
    }, { type: "note", text: "Spacing controls element size. Degree controls interpolation inside each element." });
  }

  sections.push(...MESH_SECTIONS({
    axes: ["x", "y", "z"], d, key: "domain", path: "domain", addrLit: py(sv.name),
    solver: sv, commit,
  }));

  sections.push({ type: "section", key: "domain:boundary", title: "Boundary",
    open: true,
    items: BOUNDARY_ITEMS({ faces: DOMAIN_FACES, bnd: d.boundary || {}, holder: d,
      path: "domain", kAxes: [["x", 0], ["y", 1], ["z", 2]], commit }) });

  // 全局 source 节（2026-11-28 站长拍）：不再单独树节点/卡片，
  if (typeof setGs === "function") {
    sections.push(GLOBAL_SCHEMA(cfg, setGs, gs).sections[0]);
  }
  // 全局 monitor 节（2026-11-28 B 案）：测量频谱/点数/apodize；
  if (typeof setGm === "function") {
    sections.push(GLOBAL_MONITOR_SCHEMA(cfg, setGm, gmon).sections[0]);
  }

  return { sections };
}

// 单胞只编辑面内分量。整组写回沿用快照里的其他值，切换截断形状时丢掉另一组键。
export function PERIODIC_SCHEMA(solver, commit) {
  const { kind, config } = solver;
  const driven = kind === "rcwa";
  const cellRow = (key, label) => {
    const vector = config.domain[key].slice();
    return { label, cells: ["x", "y"].map((axis, i) => ({
      kind: "num", path: kind + "." + key + "." + i, unit: "len",
      value: vector[i], aria: label + " " + axis,
      onSet: (v) => { vector[i] = v; commit(key, py(vector)); },
    })) };
  };
  const trunc = { ...config.truncation };
  const circular = trunc.n != null;
  const keys = circular ? ["n"] : ["n1", "n2"];
  // 反切圆形时保留首个参数表达式，纯数值则沿用较大阶数（圆形最小为 1）。
  const circularOrder = () => [trunc.n1, trunc.n2].find((v) => typeof v === "string")
    ?? Math.max(1, trunc.n1, trunc.n2);

  return { sections: [
    { type: "section", key: kind + ":general", title: driven ? "Periodic cell and wavelength" : "Periodic cell", items: [
      { type: "table",
        cols: [{ label: "X", unit: "µm" }, { label: "Y", unit: "µm" }],
        rows: [cellRow("center", "Center"), cellRow("l1", "L1"), cellRow("l2", "L2")] },
      { type: "table",
        cols: [...(driven ? [{ label: "Wavelength", unit: "µm" }] : []),
               { label: "Z range", unit: "µm" },
               { label: "Z slice tolerance", unit: "nm" }],
        rows: [{ cells: [
          ...(driven ? [{ kind: "str", path: kind + ".wavelength", value: wavelengthText(config.wavelength),
            hint: wavelengthHint,
            validate: wavelengthError,
            onSet: (s) => commit("wavelength", wavelengthLiteral(s)) }] : []),
          { kind: "str", path: kind + ".z_range", aria: "Z min, Z max (µm)",
            placeholder: "Auto", value: _dispValue(config.z_range, FIELD_UNITS.len),
            hint: "Enter Z min, Z max (e.g. -0.5, 0.5). Clear for the full structure with vacuum on both sides.",
            validate: (s) => {
              if (!s.trim()) return;
              const z = lengthList(s);
              if (z?.length !== 2) return "Enter Z min and Z max in µm, separated by a comma.";
              if (z.every(Number.isFinite) && z[0] >= z[1]) return "Z min must be below Z max.";
            },
            onSet: (s) => commit("z_range", s.trim() ? py(lengthList(s)) : "None") },
          { kind: "num", path: kind + ".z_slice_tolerance", unit: "wl",
            value: config.z_slice_tolerance, hint: "Z slices are generated from the geometry.",
            onSet: (v) => commit("z_slice_tolerance", py(v)) },
        ] }] },
      { type: "note", text: "For a semi-infinite substrate, place Z min inside it." },
    ] },
    { type: "section", key: kind + ":truncation", title: "Fourier truncation", items: [
      { type: "table",
        cols: [{ label: "Shape", w: 120 }, ...keys.map((key) => ({ label: key.toUpperCase() }))],
        rows: [{ cells: [
          { kind: "select", path: kind + ".truncation.shape", options: ["Circular", "Rectangular"],
            value: circular ? "Circular" : "Rectangular",
            onPick: (shape) => commit("truncation", py(shape === "Circular"
              ? { n: circularOrder() } : { n1: trunc.n, n2: trunc.n })) },
          ...keys.map((key) => ({
            kind: "num", path: kind + ".truncation." + key, value: trunc[key],
            onSet: (v) => { trunc[key] = v; commit("truncation", py(trunc)); },
          })),
        ] }] },
      ...(solver.harmonics_count == null ? [] :
        [{ type: "note", text: "Retained harmonics: " + solver.harmonics_count }]),
    ] },
    ...(driven ? [incidenceSection(config, commit)] : eigenSections(config, commit)),
  ] };
}

function incidenceSection(config, commit) {
  const angleCell = (key) => {
    const theta = key === "incidence_theta";
    return { kind: "str", path: "rcwa." + key, value: _dispValue(config[key]),
      aria: theta ? "Theta (degrees)" : "Phi (degrees)",
      hint: "One angle or a comma-separated list in degrees",
      validate: (text) => {
        const angles = numberList(text);
        if (!angles) return "Enter angles in degrees, separated by commas";
        if (theta && angles.some((v) => typeof v === "number" && (v < 0 || v >= 90)))
          return "Theta must be at least 0° and below 90°";
      },
      onSet: (text) => {
        const angles = numberList(text);
        commit(key, py(angles.length === 1 ? angles[0] : angles));
      } };
  };
  return { type: "section", key: "rcwa:incidence", title: "Incidence", items: [
      { type: "table",
        cols: [{ label: "Theta", unit: "°" }, { label: "Phi", unit: "°" }],
        rows: [{ cells: [angleCell("incidence_theta"), angleCell("incidence_phi")] }] },
      { type: "note", text: "Each theta is combined with every phi. Both s and p are computed." },
    ] };
}


function eigenSections(config, commit) {
  const kCell = (key) => ({
    kind: "str", path: "eigen." + key, value: _dispValue(config[key]),
    aria: key + " (rad/m)",
    hint: Array.isArray(config[key]) ? config[key].length + " values · " + _dispValue(config[key])
      : "Enter a fixed value or comma-separated coordinates in rad/m.",
    validate: (s) => {
      const axis = numberList(s);
      if (!axis || axis.some(v => typeof v === "string" && (looksLikeBareUnit(v) || v.includes("["))))
        return "Enter coordinates in rad/m or parameter expressions.";
    },
    onSet: (s) => {
      const axis = numberList(s);
      commit(key, py(axis.length === 1 ? axis[0] : axis));
    },
  });

  const windowCell = (key, label) => ({
    kind: "str", path: "eigen." + key, aria: label + " min, max (THz)",
    // Keep nearby endpoints distinguishable even for a very narrow search.
    value: _dispValue(config[key].map(v => typeof v === "number" ? FIELD_UNITS.freq.toUser(v) : v)),
    hint: "Enter min, max in THz. For other units use brackets, e.g. 1[GHz]. Expressions use Hz.",
    validate: (s) => {
      const pair = quantityList(s, FIELD_UNITS.freq);
      if (pair?.length !== 2) return "Enter min, max in THz, separated by a comma.";
      if (key === "frequency_range" && pair.some(x => typeof x === "number" && x <= 0))
        return "Frequency must be positive.";
      if (pair.every(Number.isFinite) && pair[0] >= pair[1])
        return "The minimum must be below the maximum.";
    },
    onSet: (s) => commit(key, py(quantityList(s, FIELD_UNITS.freq))),
  });
  return [
    { type: "section", key: "eigen:path", title: "In-plane wavevector", items: [
      { type: "table", cols: [{ label: "Coordinates", unit: "rad/m" }],
        rows: ["kx", "ky"].map(key => ({ label: key, cells: [kCell(key)] })) },
      { type: "note", text: "Pair kx and ky by position. Use one number to keep a component fixed." },
    ] },
    { type: "section", key: "eigen:window", title: "Search window", items: [
      { type: "table", cols: [{ label: "Frequency min, max", unit: "THz" },
                               { label: "Decay min, max", unit: "THz" }],
        rows: [{ cells: [windowCell("frequency_range", "Frequency"), windowCell("decay_range", "Decay")] }] },
      { type: "note", text: "Positive decay means loss. Negative decay means gain." },
      { type: "row", label: "Base integration points", controls: [{
        kind: "str", path: "eigen.integration_points", value: _dispValue(config.integration_points),
        aria: "Base integration points per k point", hint: "Enter an integer of at least 32 or a parameter expression.",
        validate: (s) => {
          const v = numberList(s);
          if (v?.length !== 1 || (typeof v[0] === "number" && (!Number.isSafeInteger(v[0]) || v[0] < 32)))
            return "Enter an integer of at least 32.";
        },
        onSet: (s) => commit("integration_points", py(numberList(s)[0])),
      }] },
      { type: "note", text: "Per k point, including both sides of branch cuts. One refinement pass can add up to the base count. Verification adds 8 points per circle." },
    ] },
  ];
}

// 与 fdtd 同一副面板：节 → 题目 → 控件/表；范围 = center/size 原生对
export function MODE_SCHEMA(sv, commit) {
  const name = sv.name;
  const mc = sv.config || {};
  const d = mc.domain || {};
  const axis = d.axis;
  const edges = MODE_FACES[axis] || [];
  const [t1, t2] = [edges[0][0], edges[2][0]];
  const IDX = { x: 0, y: 1, z: 2 };
  const propI = "xyz".indexOf(axis);
  // 换轴 = 只写 axis；新横轴窗口 / 网格 / 边界 / 失效旋转由 resolver 按 axis 产出。
  const switchAxis = (v) => commit("axis", py(v));

  /* 本 render 的写腿镜像（mode 的未设槽是槽级 null，fill = null） */
  const pair = csPair(d.center, d.size, null);
  const sections = [{
    type: "section", key: "mode:general", title: "General settings", open: true,
    items: [
      { type: "row", label: "Propagation axis", controls: [{
          kind: "select", value: axis, options: ["x", "y", "z"], rerender: true,
          onPick: (v) => switchAxis(v) }] },
      CS_PAIR_TABLE({ caption: "Domain range", path: "mode",
        center: [0, 1, 2].map((k) => (k === propI ? d.position
          : (Array.isArray(d.center) ? d.center[k] : undefined))),
        size: d.size,
        centerOnly: [propI],       /* 传播轴 = position，只编 center */
        setSlot: (i, field, v) => {
          if (i === propI) { commit("position", py(v)); return; }
          pair[(field === "center" ? "c" : "z")][i] = v;
          csWrite(name, pair.c, pair.z);  /* 一条 exec 写对（同 domain 先例） */
        } }),
      { type: "table", caption: "MODE solver settings",
        cols: [{ label: "Wavelength", unit: "µm" }, { label: "Modes" },
               { label: "Search index" }],
        rows: [{ cells: [
          { kind: "str", path: "mode.wavelength",
            value: wavelengthText(mc.wavelength),
            hint: wavelengthHint,
            validate: wavelengthError,
            onSet: (s) => commit("wavelength", wavelengthLiteral(s)) },
          { kind: "num", path: "mode.n_modes", value: mc.n_modes,
            onSet: (v) => commit("n_modes", py(v)) },
          /* 空 = 内核取截面最大折射率（n_ref=None），不需要 auto 状态 */
          { kind: "num", path: "mode.n_ref", value: mc.n_ref,
            hint: "refractive index for the mode search; empty = cross-section max",
            onSet: (v) => commit("n_ref", py(v)),
            onClear: () => commit("n_ref", "None") },
        ] }] },
      { type: "table", caption: "Rotation",
        cols: [{ label: "Axis" }, { label: "Angle" },
               { label: "Radius", unit: "µm" }],
        rows: [{ cells: [
          { kind: "select", path: "mode.rotate_axis", value: mc.rotate_axis || "",
            options: ["", t1, t2], rerender: true,
            onSet: (v) => {
              if (!v) {
                edit("genie.set(" + JSON.stringify(name) + ", rotate_axis=None,"
                  + " rotate_angle=None, rotate_radius=None)");
              } else {
                edit("genie.set(" + JSON.stringify(name) + ", rotate_axis="
                  + py(v) + ", rotate_angle=0.0, rotate_radius=0.0)");
              }
            } },
          { kind: "num", path: "mode.rotate_angle",
            value: mc.rotate_axis ? mc.rotate_angle : undefined,
            disabled: !mc.rotate_axis,
            hint: "degrees, right-hand rule; |angle| < 90",
            onSet: (v) => commit("rotate_angle", py(v)) },
          { kind: "num", path: "mode.rotate_radius",
            value: mc.rotate_axis ? mc.rotate_radius : undefined,
            disabled: !mc.rotate_axis, unit: "len",
            hint: "offset of the rotation axis from the plane centre; 0 = centre",
            onSet: (v) => commit("rotate_radius", py(v)) },
        ] }] },
    ],
  }];

  sections.push(...MESH_SECTIONS({
    axes: [t1, t2], d, key: "mode", path: "mode.domain",
    addrLit: JSON.stringify(name), commit }));

  /* Boundary：4 条横截面边缘 → Boundary type → Bloch → PML */
  sections.push({ type: "section", key: "mode:boundary", title: "Boundary",
    open: true,
    items: BOUNDARY_ITEMS({ faces: edges, bnd: mc.boundary || {}, holder: mc,
      path: "mode",
      /* 2D 问题：Bloch k 只有截面内两个分量（传播轴分量恒 0，不提供） */
      kAxes: [t1, t2].map((a) => [a, IDX[a]]), commit }) });

  return { sections };
}

function PORT_SCHEMA(p, addr) {
  const commit = setVia(JSON.stringify(addr));
  const pair = csPair(p.center, p.size);
  const axis = pair.z.indexOf(0);
  const axes = ["x", "y", "z"];
  const face = axes[axis];
  const excitation = p.excitation;
  const updateDrive = (patch) => commit("excitation", py({ ...excitation, ...patch }));
  const drive = [{
    type: "row", label: "Input", controls: [{
      kind: "select", path: "port.excitation", options: ["Receive", "Drive"],
      value: excitation ? "Drive" : "Receive",
      onSet: (v) => commit("excitation", v === "Drive" ? "{}" : "None") }],
  }, { type: "note", text: "Drive one port mode per run. All ports record both directions." }];
  if (excitation) {
    drive.push({ type: "table", caption: "Input mode and frequency sampling",
      cols: [{ label: "Mode index (from 0)" }, { label: "Points (odd)" }],
      rows: [{ cells: ["index", "freq_n"].map((k) => ({
        kind: "num", path: "port.excitation." + k, value: excitation[k],
        onSet: (v) => updateDrive({ [k]: v }) })) }] },
    ...spectrumTiming({
      band: [excitation.freq_center, excitation.freq_bw], path: "port.excitation",
      temporal: { delay: excitation.delay, phase: excitation.phase, power: excitation.power },
      onBand: updateDrive, onTemporal: (k, v) => updateDrive({ [k]: v }),
    }));
  }
  const section = [
    { type: "row", label: "Normal axis", controls: [{
      kind: "select", path: "port.axis", value: face || "", options: axes,
      onSet: (a) => {
        if (axis >= 0) pair.z[axis] = null;
        pair.z[axes.indexOf(a)] = 0;
        commit("size", py(pair.z));
      } }] },
    { type: "row", label: "Into device", controls: [{
      kind: "select", path: "port.direction", value: p.direction, options: ["+", "-"],
      onSet: (v) => commit("direction", py(v)) }] },
    CS_PAIR_TABLE({ caption: "Measurement plane", path: "port",
      center: pair.c, size: pair.z, centerOnly: [axis],
      setSlot: (i, field, v) => {
        pair[field === "center" ? "c" : "z"][i] = v;
        csWrite(addr, pair.c, pair.z);
      } }),
    { type: "note", text: "Blank transverse spans use the full width. Leave a uniform guide outside the plane for injection." },
    { type: "table", caption: "Mode solver",
      cols: [{ label: "Modes" }, { label: "Search index" }],
      rows: [{ cells: ["n_modes", "n_ref"].map((k) => ({
        kind: "num", path: "port." + k, value: p[k], onSet: (v) => commit(k, py(v)),
        onClear: k === "n_ref" ? () => commit(k, "None") : undefined })) }] },
  ];
  const sections = [
    { type: "section", key: "port:plane", title: "Port settings", open: true, items: section },
    { type: "section", key: "port:input", title: "Excitation", open: true, items: drive },
  ];
  if (face) sections.push({ type: "section", key: "port:boundary", title: "Mode boundary",
    open: true, items: BOUNDARY_ITEMS({ faces: MODE_FACES[face],
      bnd: p.boundary || {}, holder: p, path: "port", allowPml: false,
      kAxes: axes.map((a, i) => [a, i]).filter(([a]) => a !== face), commit }) });
  return { sections };
}

// 角度和波长共用列表语法。只拆最外层逗号，max(a, b) 等表达式交给 SDK 求值。
function numberList(text) {
  const values = [];
  let start = 0, depth = 0;
  for (let i = 0; i <= text.length; i++) {
    if (text[i] === "(") depth++;
    if (text[i] === ")" && --depth < 0) return null;
    if (i < text.length && (text[i] !== "," || depth)) continue;
    const token = text.slice(start, i).trim();
    if (!token || depth || /^[+-]?(NaN|Infinity)$/i.test(token)) return null;
    const value = Number(token);
    if (Number.isFinite(value)) values.push(value);
    else if (Number.isNaN(value) && /[a-zA-Z_+*/()-]/.test(token)) values.push(token);
    else return null;
    start = i + 1;
  }
  return values;
}

// 波长：显示文本（µm）、解析、字面量。单值 = float，多值 = 升序 list。
const wavelengthHint = "Enter ascending wavelengths in µm, e.g. 1.3, 1550[nm], or use a parameter.";
function wavelengthText(v) {
  if (Array.isArray(v)) return v.map(wavelengthText).join(", ");
  if (typeof v === "string") return v;  // 参数表达式按原文投影，避免被当作 SI 数值换算。
  if (typeof v === "number") return (v * 1e6).toPrecision(6);
  return "";
}
function lengthList(s) { return quantityList(s, FIELD_UNITS.len); }
function quantityList(s, unit) {
  const values = numberList(s);
  if (!values) return null;
  for (let i = 0; i < values.length; i++) {
    const v = values[i];
    if (typeof v === "number") {
      values[i] = unit.toSI(v);
    } else {
      if (looksLikeBareUnit(v)) return null;
      const value = parseSuffixed(v);
      if (Number.isNaN(value)) continue;  // Expression in SI, resolved by the SDK.
      const matches = unit === FIELD_UNITS.len ? /m\s*\]$/i : /hz\s*\]$/i;
      if (!matches.test(v)) return null;
      values[i] = value;
    }
    if (!Number.isFinite(values[i])) return null;
  }
  return values;
}
function wavelengthError(s) {
  const xs = lengthList(s);
  if (!xs || xs.some(x => typeof x === "number" && x <= 0))
    return "Enter positive wavelengths in µm. Write other units in brackets, e.g. 1550[nm].";
  let last = 0;
  for (const x of xs) {
    if (typeof x !== "number") continue;
    if (x <= last) return "Enter wavelengths in ascending order without duplicates.";
    last = x;
  }
  return null;
}
function wavelengthLiteral(s) {
  const xs = lengthList(s);
  if (!xs) return "None";
  return xs.length === 1 ? py(xs[0]) : py(xs);
}

let SIM_UNIT = "frequency";

export function MESH_SCHEMA(cfg, commit, addr, m) {
  const axes = ["x", "y", "z"];
  const cell = (a, absolute) => {
    const [key, other] = absolute ? ["d" + a, "factor_" + a] : ["factor_" + a, "d" + a];
    return {
      path: `mesh.${a}.${absolute ? "d" : "factor"}`, value: m[key],
      hint: absolute ? "Step must not exceed the base step on this axis."
                     : "Divide the base step by this factor. 1 keeps the base step.",
      ...meshInput(absolute, (v) => edit("genie.set(" + py(addr) + ", " + key + "=" + py(v)
        + ", " + other + "=None)")),
      onClear: () => commit(key, "None"),
    };
  };
  const pair = csPair(m.center, m.size);   /* 本 render 的写腿镜像 */
  return { sections: [{
    type: "section", key: "mesh:general", title: "General settings", open: true,
    items: [
      CS_PAIR_TABLE({ caption: "Range", path: "mesh",
        center: m.center, size: m.size,
        setSlot: (i, field, v) => {
          (field === "center" ? pair.c : pair.z)[i] = v;
          csWrite(addr, pair.c, pair.z);  /* 一条 exec 写对（同 domain 先例） */
        } }),
      { type: "table", caption: "Mesh control",
        cols: axes.map((a) => ({ label: a })),
        rows: [
          { label: "Factor", cells: axes.map((a) => cell(a, false)) },
          { label: "Step", unitLabel: "µm", cells: axes.map((a) => cell(a, true)) },
        ] },
      { type: "note", text: "Enter a factor or a step for each axis. Editing one clears the other on that axis." },
      { type: "row", label: "Growth rate", controls: [{
        kind: "num", path: "mesh.growth_rate", value: m.growth_rate,
        hint: "refinement transition gradient; 1 = hard step",
        onSet: (v) => commit("growth_rate", py(v)),
      }] },
    ],
  }] };
}

// 全局 source / 全局 monitor / 所有 source 卡 / freq monitor 卡共用这一副

// 频带 ↔ 波带（精确、非线性；长度用 SI 米）：f₁,f₂ = fc ∓ bw/2 ↔
function bwHzFromSpanM(lamM, spanM) {
  const fc = C0 / lamM;
  if (!(spanM > 0)) return 0;
  const r = spanM / lamM;
  const x = (Math.sqrt(1 + r * r) - 1) / r;
  return 2 * fc * x;
}
function spanMFromBwHz(fcHz, bwHz) {
  return C0 / (fcHz - bwHz / 2) - C0 / (fcHz + bwHz / 2);
}
// 同一条反解公式的**表达式形**（站长拍乙，2026-12-02）：wl 模式下 bw 格
function synthBwExpr(lamExpr, spanExpr) {
  const r = `((${spanExpr})/(${lamExpr}))`;
  return `2*(c0/(${lamExpr}))*(sqrt(1+${r}**2)-1)/${r}`;
}

// source / monitor 卡的单字段写腿：{freq_center: v} → genie.set(addr, k=v)。
const setOneVia = (addr) => (f) => {
  const k = Object.keys(f)[0];
  edit("genie.set(" + JSON.stringify(addr) + ", " + k + "=" + py(f[k]) + ")");
};

function spectrumTiming({ band, temporal, path, onBand, onTemporal,
                          withSpectrum = true }) {
  const wl = SIM_UNIT === "wavelength";
  const [fc, fb] = Array.isArray(band) ? band : [null, null];
  const num = (x) => typeof x === "number" && isFinite(x);
  const showCenter = fc == null ? undefined : (num(fc) ? (wl ? C0 / fc : fc) : fc);
  const showBw = fb == null ? undefined
    : (!num(fb) ? fb : !wl ? fb
       : (num(fc) ? spanMFromBwHz(fc, fb) : fmtUserNum(fb / 1e12) + " THz"));
  const lamExpr = fc == null ? null : (num(fc) ? `c0/${fc}` : fc);
  const centerCell = {
    kind: "num", path: `${path}.center`, unit: wl ? "len" : "freq",
    value: showCenter,
    hint: wl ? "numbers in µm; expressions in SI (m)"
            : "numbers in THz; expressions in SI (Hz)",
    onSet: (v) => onBand({ freq_center:
      typeof v === "string" ? (wl ? `c0/(${v})` : v) : (wl ? C0 / v : v) }),
  };
  const bwCell = {
    kind: "num", path: `${path}.bw`, unit: wl ? "len" : "freq",
    value: showBw,
    hint: wl ? "numbers in µm (span); expressions in SI (m)"
            : "numbers in THz; expressions in SI (Hz)",
    onSet: (v) => {
      if (!wl) return onBand({ freq_bw: v });
      if (lamExpr == null) return;                 /* center 未填：λc 无从取 */
      if (typeof v === "number" && num(fc))
        return onBand({ freq_bw: bwHzFromSpanM(C0 / fc, v) });
      onBand({ freq_bw: synthBwExpr(lamExpr, v) });
    },
  };
  const TF = {
    delay: { label: "delay", unit: "fs", kind: "time",
             hint: "extra offset after the auto-placed pulse peak; 0 = none" },
    phase: { label: "phase", unit: "rad", kind: null },
    power: { label: "Power", unit: "W", kind: null,
             hint: "Peak cycle-averaged incident power through this aperture (per periodic cell)" },
    amplitude: { label: "amplitude", unit: "", kind: null },
  };
  const cell = (field, value, unitKind, hint) => {
    const c = { kind: "num", path: `${path}.${field}`, value };
    if (unitKind) c.unit = unitKind;
    if (hint) c.hint = hint;
    c.onSet = (v) => onTemporal(field, v);
    return c;
  };
  const tkeys = temporal == null ? [] : Object.keys(temporal);
  const delayKeys = tkeys.filter((k) => k === "delay");
  const restKeys = tkeys.filter((k) => k !== "delay");
  const specCols = [{ label: "" },
    { label: "center", unit: wl ? "µm" : "THz" },
    { label: "bw", unit: wl ? "µm" : "THz" }]
    .concat(delayKeys.map((k) => ({ label: TF[k].label, unit: TF[k].unit })));
  const specCells = [
    { kind: "select", value: wl ? "wavelength" : "frequency",
      options: ["frequency", "wavelength"], rerender: true,
      onPick: (v) => { SIM_UNIT = v; } },
    centerCell, bwCell]
    .concat(delayKeys.map((k) => cell(k, temporal[k], TF[k].kind, TF[k].hint)));
  const SPECTRUM_TABLE = {
    type: "table", caption: "Spectrum", cols: specCols,
    rows: [{ cells: specCells }],
  };
  const out = withSpectrum ? [SPECTRUM_TABLE] : [];
  // 剩余时域键（phase 和激励强度）单列一张 Temporal 表；没有就不出表
  if (restKeys.length) {
    out.push({
      type: "table", caption: "Temporal",
      cols: restKeys.map((k) => ({ label: TF[k].label, unit: TF[k].unit })),
      rows: [{ cells: restKeys.map((k) =>
        cell(k, temporal[k], TF[k].kind, TF[k].hint)) }],
    });
  }
  return out;
}

// 与 fdtd/mode/mesh 同一副面板：General settings（Position / Type /
export function SOURCE_SCHEMA(cfg, commit, s, addr) {
  const vec = (key) => {
    const v = Array.isArray(s[key]) ? s[key] : [];
    return {
      cells: ["x", "y", "z"].map((_, k) => ({
        kind: "num", value: v[k], unit: "len",
        path: `source.${key}.${k}`,
        onSet: (val) => {
          const a = [v[0] ?? 0, v[1] ?? 0, v[2] ?? 0];
          a[k] = val;
          commit(key, py(a));
        },
      })),
    };
  };
  const pol = (Array.isArray(s.polarization) && Array.isArray(s.polarization[0]))
    ? s.polarization : [];
  const bound = s.use_global === true;
  const band = [s.freq_center, s.freq_bw];   /* 原始槽值（数或表达式串），显示归 spectrumTiming */
  /* Waveform & spectrum 节：Use global 在节首；勾上时仍可独立设置相位和激励。 */
  const isSoft = s.type === "soft_source";
  const drive = isSoft ? { amplitude: s.amplitude } : { power: s.power };
  const wave = [{
    type: "row", label: "Use global", controls: [{
      kind: "select", path: "source.use_global",
      value: bound ? "on" : "off", options: ["off", "on"],
      onSet: (v) => commit("use_global", py(v === "on")),
    }] }];
  if (bound) {
    wave.push({ type: "note",
      text: "Spectrum and timing follow the Global source setting." });
    wave.push(...spectrumTiming({
      withSpectrum: false, path: "source",
      temporal: { phase: s.phase, ...drive },
      onTemporal: (field, v) => commit(field, py(v)),
    }));
  } else {
    wave.push(...spectrumTiming({
      band, path: "source",
      temporal: { delay: s.delay, phase: s.phase, ...drive },
      onBand: setOneVia(addr),
      onTemporal: (field, v) => commit(field, py(v)),
    }));
  }
  let general;
  if (isSoft) {
    general = [
      { type: "table", caption: "Position",
        cols: ["x", "y", "z"].map((a) => ({ label: a, unit: "µm" })),
        rows: [vec("center")] },
      { type: "row", label: "Type", controls: [{
          kind: "select", value: s.kind,
          options: ["electric", "magnetic"], rerender: true,
          onPick: (v) => commit("kind", py(v)) }] },
      { type: "table", caption: "Polarization",
        cols: ["x", "y", "z"].map((a) => ({ label: a })),
        rows: [{ cells: [0, 1, 2].map((k) => ({
          kind: "str", path: `source.polarization.${k}`,
          value: pol[k] ? formatComplex(pol[k][0], pol[k][1]) : "",
          hint: "complex per component: 1 / 2j / 1-0.5j",
          validate: (v) => (parseComplex(v) ? null
            : "Enter a complex number such as 1, 2j or 1-0.5j."),
          onSet: (v) => {
            const c = parseComplex(v);
            if (!c) return;
            const m = [[0, 0], [0, 0], [0, 0]];
            for (let i = 0; i < 3; i++)
              for (let j = 0; j < 2; j++)
                m[i][j] = Number(pol[i] && pol[i][j]) || 0;
            m[k] = [c.re, c.im];
            commit("polarization", py(m));
          },
        })) }] },
    ];
  } else if (s.type === "mode") {
    general = [{ type: "row", label: "Mode source",
      controls: [{ kind: "text",
        text: "temporarily unavailable — capability redesign in progress" }] }];
  } else {
    const IDX = { x: 0, y: 1, z: 2 };
    const axis = s.propagation_axis || null;
    const center = Array.isArray(s.center) ? s.center : null;
    const size = Array.isArray(s.size) ? s.size : null;
    const hasSize = size && size.some((x) => x != null);
    /* 本 render 的放置镜像（center/size 逐格累加，两格连改不互相回滚） */
    const place = {
      c: [0, 1, 2].map((k) => (center && center[k] != null) ? center[k] : 0.0),
      z: [0, 1, 2].map((k) => (size && size[k] != null) ? size[k] : null),
    };
    if (axis) place.z[IDX[axis]] = null;   /* 传播槽恒 null（wire 契约） */
    const setPlacement = (mut) => {
      mut(place.c, place.z);
      edit("genie.set(" + JSON.stringify(addr)
        + ", center=" + py(place.c) + ", size=" + py(place.z) + ")");
    };
    general = [
      { type: "table", caption: "Propagation",
        cols: [{ label: "axis" }, { label: "direction" }],
        rows: [{ cells: [
          { kind: "select", path: "source.propagation_axis", value: axis,
            options: ["x", "y", "z"], rerender: true,
            onPick: (v) => {
              const z = [0, 1, 2].map((k) =>
                (size && size[k] != null) ? size[k] : null);
              z[IDX[v]] = null;        /* 新传播槽让位（横槽保留） */
              edit("genie.set(" + JSON.stringify(addr)
                + ", propagation_axis=" + py(v)
                + (hasSize ? ", size=" + py(z) : "") + ")");
            } },
          { kind: "select", path: "source.direction",
            value: s.direction, options: ["+", "-"],
            onSet: (v) => commit("direction", py(v)) },
        ] }] },
      CS_PAIR_TABLE({ caption: "Domain range", path: "source",
        center, size, centerOnly: axis ? [IDX[axis]] : [],
        setSlot: (i, field, v) => setPlacement((c, z) => {
          (field === "center" ? c : z)[i] = v;
        }) }),
      { type: "table", caption: "Angles",
        cols: [{ label: "polar θ (°)" }, { label: "azimuthal φ (°)" },
               { label: "polarization ψ (°)" }],
        rows: [{ cells: [
          { kind: "num", path: "source.theta", value: s.theta,
            onSet: (v) => commit("theta", py(v)) },
          { kind: "num", path: "source.phi", value: s.phi,
            onSet: (v) => commit("phi", py(v)) },
          { kind: "num", path: "source.psi", value: s.psi,
            onSet: (v) => commit("psi", py(v)) },
        ] }] },
      { type: "row", label: "Reference index",
        controls: [{ kind: "num", path: "source.reference_index", value: s.reference_index,
          hint: "Leave blank to use the material on a uniform isotropic plane. Other planes default to vacuum with a warning. A positive index selects a nondispersive, nonmagnetic medium.",
          onSet: (v) => commit("reference_index", py(v)),
          onClear: () => commit("reference_index", "None") }] },
    ];
    // gaussian_beam = plane_wave 全套 + radius（wire 继承 PlaneWaveSpec）；
    if (s.type === "gaussian_beam") {
      general.splice(2, 0, { type: "row", label: "Radius",
        controls: [{ kind: "num", path: "source.radius", value: s.radius,
          unit: "len",
          hint: "3σ cutoff of the target field (default 2 µm). Nominal 1/e² intensity radius ≈ 0.47 × radius. Diffraction can change the spot size.",
          onSet: (v) => commit("radius", py(v)) }] });
    }
  }
  return { sections: [{
    type: "section", key: "src:general", title: "General settings", open: true,
    items: general,
  }, {
    type: "section", key: "src:wave", title: "Waveform & spectrum",
    open: true,
    items: wave,
  }] };
}

// 文档级 model.global_source：source 用 id 成员继承；resolver 在 view/载荷
export function GLOBAL_SCHEMA(cfg, setGs, gs) {
  const g = gs || {};
  const band = [g.freq_center, g.freq_bw];
  return { sections: [{
    type: "section", key: "sim:source", title: "Global source", open: true,
    items: spectrumTiming({
      band, path: "global_source",
      temporal: { delay: g.delay },
      onBand: setGs,
      onTemporal: (field, v) => setGs({ [field]: v }),
    }),
  }] };
}

// Apodization 表：Global monitor 节与 freq monitor 卡同一副；write 收整份对象或 null（无窗 = 矩形窗）。
function APODIZATION_TABLE(ap, path, write) {
  const setAp = (patch) => {
    if (patch.side === null || patch.side === "") { write(null); return; }
    const d = {};
    if (ap.side) d.side = ap.side;
    if (Array.isArray(ap.time_window)) d.time_window = ap.time_window;
    if (ap.width != null) d.width = ap.width;
    Object.assign(d, patch);
    write(d);
  };
  return { type: "table", caption: "Apodization",
    cols: [{ label: "side" }, { label: "window (fs)" }, { label: "width (fs)" }],
    rows: [{ cells: [
      { kind: "select", path: `${path}.apodize.side`,
        value: ap.side || "", options: ["", "start", "stop", "both"],
        unsetLabel: "none",
        onSet: (v) => setAp({ side: v || null }) },
      { kind: "num", path: `${path}.apodize.time_window`,
        value: Array.isArray(ap.time_window) ? ap.time_window[0] : undefined,
        unit: "time",
        hint: "window start; second slot follows width",
        onSet: (v) => setAp({ time_window: [v, (ap.width || 0) + v] }) },
      { kind: "num", path: `${path}.apodize.width`,
        value: ap.width, unit: "time",
        hint: "cosine taper width; empty = no window",
        onSet: (v) => setAp({ width: v }) },
    ] }] };
}

// 文档级 model.global_monitor：默认测量频谱独立于激励（global_source）。
export function GLOBAL_MONITOR_SCHEMA(cfg, setGm, gm) {
  const g = gm || {};
  const follow = g.spectrum_from_source === true;
  const band = [g.freq_center, g.freq_bw];
  return { sections: [{
    type: "section", key: "sim:monitor", title: "Global monitor",
    open: true,
    items: [
      /* Use global source：on = 频段跟源走（真相住源侧，本卡不再显示频段）；
       * off = 独立（本卡可编）。来回切不丢值：跟源时自己的频段字段原样保留。 */
      { type: "row", label: "Use global source", controls: [{
          kind: "select",
          path: "global_monitor.spectrum_from_source",
          value: follow ? "on" : "off",
          options: ["on", "off"],
          rerender: true,
          onSet: (v) => setGm({ spectrum_from_source: v === "on" }) }] },
      ...(follow ? [] : spectrumTiming({
        band, path: "global_monitor", temporal: null,
        onBand: setGm,
        onTemporal: null,
      })),
      { type: "row", label: "Frequency points",
        controls: [{ kind: "num", path: "global_monitor.freq_n", value: g.freq_n,
          hint: "DFT sample count across the band; 0 = unset",
          onSet: (v) => setGm({ freq_n: v }) }] },
      APODIZATION_TABLE(g.apodize || {}, "global_monitor",
        (d) => setGm({ apodize: d })),
    ],
  }] };
}

export const FormPanel = {
  container: null,
  cfg: null,
  current: "domain",    // 当前打开的节

  init(containerId) {
    this.container = document.getElementById(containerId);
  },

  setCfg(cfg) { this.cfg = cfg; },

  // nav/组视图入口 → 复位为组视图（only=null 持久，直到 showInstance）
  show(sectionKey, subIndex) {
    this.current = sectionKey;
    this.only = null;
    this._render();
  },

  // 场景树 P1（2026-09-scene-editor）：只渲染列表中的选中实例——
  showInstance(sectionKey, index) {
    if (this.cfg == null) return;
    this.current = sectionKey;
    this.only = index;
    this._render();
  },

  _items(list) {
    if (this.only != null && list[this.only] != null)
      return [[list[this.only], this.only]];
    return list.map((v, i) => [v, i]);
  },

  _rerender() {
    this._render();
  },

  _render() {
    const c = this.container;
    c.textContent = "";
    const panel = {
      domain: "domain", mesh: "mesh", materials: "materials",
      geometry: "geometry", source: "source", monitor: "monitor", port: "port",
      mode: "mode", rcwa: "rcwa", eigen: "eigen",
    }[this.current];
    if (!panel) return;

    const body = document.createElement("div");
    body.className = "pane-body";
    c.appendChild(body);
    switch (this.current) {
      case "domain": this._domain(body); break;
      case "mode":
      case "rcwa":
      case "eigen": this._solver(body); break;
      case "mesh": this._mesh(body); break;
      case "materials": this._materials(body); break;
      case "geometry": this._geometry(body); break;
      case "port": this._port(body); break;
      case "source": this._source(body); break;
      case "monitor": this._monitor(body); break;
    }

    body.querySelectorAll(".flabel").forEach((lb) => {
      if (!lb.title) lb.title = (lb.textContent || "").trim();
    });
  },

  _paneId(iconKey, name) {
    const row = el("div", "pane-id");
    row.appendChild(this._preview(iconKey));
    row.appendChild(el("span", "pane-id-name", name));
    return row;
  },

  _paneEmpty(iconKey, title, hint) {
    const wrap = el("div", "empty-state pane-empty-state");
    const ic = el("span", "empty-ic");
    try { ic.appendChild(previewEl(iconKey)); } catch { /* 图标缺失不拦渲染 */ }
    wrap.appendChild(ic);
    wrap.appendChild(el("div", "empty-title", title));
    wrap.appendChild(el("div", "empty-hint", hint));
    return wrap;
  },

  _fillLabel(lab, label) {
    const m = typeof label === "string"
      ? label.match(/^(.*?)\s*\(([^()]*)\)\s*$/) : null;
    if (m && m[1]) {
      const t = el("span", null, m[1]);
      t.style.minWidth = "0";           /* 配合 .flabel flex：长名截省略号，单位永不截 */
      lab.appendChild(t);
      lab.appendChild(el("span", "unit", "(" + m[2] + ")"));
    } else if (label != null) {
      lab.textContent = label;
    }
    return lab;
  },

  _fid(path) {
    const base = "f-" + String(path).replace(/[^A-Za-z0-9_-]/g, "-");
    let id = base, n = 1;
    while (document.getElementById(id)) id = base + "-" + (++n);
    return id;
  },
  _tagField(e, path) {
    if (!path) return;
    const id = this._fid(path);
    e.id = id;
    e.name = id;
    e.setAttribute("autocomplete", "off");
  },

  _input(path, val, kind /* num|str */, hintKind) {
    const input = document.createElement("input");
    input.type = "text";
    input.readOnly = true;
    input.tabIndex = -1;
    if (path) input.dataset.path = path;
    this._tagField(input, path);
    input.dataset.kind = kind;
    if (kind === "num" || kind === "num3") input.inputMode = "decimal";
    const unit = FIELD_UNITS[hintKind] || null;
    /* dataset.unit 只标"框内真有后缀"的单位——ang（THz(ω=2πf)）没有后缀，
     * 标了会让 _row 把标签里的单位也剥掉，单位就丢了。 */
    if (unit && unit.suffix) input.dataset.unit = hintKind;
    input.value = _dispValue(val, unit);
    const f = parseFloat(input.value);
    if (unit && isFinite(f)) {
      const si = parseFloat(unit.toSI(f).toPrecision(15));
      input.title = `${f} ${unit.label} → cfg ${si} ${unit.si}`;
    }
    const wrap = document.createElement("span");
    wrap.className = "inwrap";
    wrap.appendChild(input);
    if (unit && unit.suffix)
      wrap.appendChild(el("span", "unit", unit.suffix));
    return wrap;
  },

  _select(path, val, options) {
    const sel = document.createElement("select");
    sel.disabled = true;
    if (path) sel.dataset.path = path;
    this._tagField(sel, path);
    sel.dataset.kind = "str";
    for (const o of options) {
      const opt = document.createElement("option");
      opt.value = o;
      opt.textContent = o === "" ? "(none)" : o;
      sel.appendChild(opt);
    }
    if (val != null && val !== "") {
      if (!options.includes(val)) {
        const opt = document.createElement("option");
        opt.value = val; opt.textContent = String(val);
        sel.appendChild(opt);
      }
      sel.value = val;
    }
    return sel;
  },

  _matEditor(addr, mt, base, label) {
    const AX = ["x", "y", "z"];
    const suf = ["xx", "yy", "zz"];
    const commit = (fields) => {
      const parts = Object.entries(fields)
        .map(([k, v]) => k + "=" + v).join(", ");
      edit("genie.set(" + JSON.stringify(addr) + ", " + parts + ")");
    };
    const shapeKey = addr + "." + base;
    const hasKeys = suf.some((k) => mt[base + "_" + k] !== undefined
      && mt[base + "_" + k] !== null);
    if (this._matShape[shapeKey] == null) {
      this._matShape[shapeKey] = hasKeys ? "anisotropic" : "isotropic";
    }
    const aniso = this._matShape[shapeKey] === "anisotropic";
    const shapeSel = {
      kind: "select", path: addr + "." + base + ".shape",
      value: aniso ? "anisotropic" : "isotropic",
      options: ["isotropic", "anisotropic"],
      /* 形态是编辑态（iso 只写基值；aniso 写命名键）。切 iso = 清命名键，
       * 切 aniso = 什么都不写（命名键 None 本就回落基值）；rerender 让
       * 可编性格即时跟着变。 */
      rerender: true,
      onSet: (v) => {
        this._matShape[shapeKey] = v;
        if (v === "isotropic") {
          commit({ [base + "_xx"]: "None", [base + "_yy"]: "None",
                   [base + "_zz"]: "None" });
        }
      } };
    const cell = (a, i) => {
      const key = base + "_" + suf[i];
      const known = mt[key] != null ? mt[key] : null;
      const value = known != null ? known : mt[base];
      const c = {
        kind: "num", path: addr + "." + key, value,
        onSet: (v) => {
          if (!aniso) {                /* iso：只有 x 能编 → 写基值 */
            commit({ [base]: py(v) });
            return;
          }
          commit({ [key]: py(v) });
        },
      };
      if (!aniso && i > 0) {
        c.disabled = true;             /* iso：y/z 只显示（基值），不可编 */
        c.value = mt[base];
      }
      return c;
    };
    const table = {
      type: "table",
      cols: [{ label: "" }].concat(AX.map((a) => ({ label: a }))),
      rows: [{ cells: [shapeSel, cell("x", 0), cell("y", 1), cell("z", 2)] }],
    };
    if (String(label || "").indexOf("<") >= 0) table.captionHtml = label;
    else table.caption = label;
    return table;
  },

  _fldSeq: 0,
  _msecOpen: {},      // 折叠组 open 状态（key 持久，rerender 不复位）
  _matShape: {},      // 材料 ε/μ 形态 UI 态（键 addr.base；2.0.8a1）

  _objHead(iconKey, label) {
    const head = [];
    head.push(this._preview(iconKey));
    const t = el("span", "card-title", label);
    t.title = label;
    head.push(t);
    return head;
  },

  _preview(type) {
    const pv = el("span", "obj-preview");
    pv.appendChild(previewEl(type));
    return pv;
  },

  _dimIfOff(card, obj) {
    if (card && obj && obj.enabled === false) card.classList.add("is-disabled");
    return card;
  },

  // 对象卡：预览 + 类型名做卡头；enabled=false 的对象整卡置灰。
  _objCard(type, label, wrap, obj, plotBtn) {
    const head = this._objHead(type, label);
    if (plotBtn) head.push(plotBtn);
    return this._dimIfOff(this._card(head, wrap), obj);
  },

  _matNames() {
    return (this.cfg.materials || []).map((m) => m.name).filter(Boolean);
  },

  _domain(body) {
    const sv = timeSolver(this.cfg);
    if (!sv) return;
    const title = sv.kind.toUpperCase() + " solver" + (sv.name === sv.kind ? "" : " · " + sv.name);
    body.appendChild(this._paneId("solver_" + sv.kind, title));
    // 全局单例写腿：global_source / global_monitor 逐键各发一句 genie.set。
    const mkSingleton = (addr) => (fields) => {
      const lines = [];
      for (const [k, v] of Object.entries(fields || {})) {
        lines.push("genie.set('" + addr + "', " + k + "=" + py(v) + ")");
      }
      if (lines.length) edit(lines.join("\n"));
    };
    const setGs = mkSingleton("global_source");
    const setGm = mkSingleton("global_monitor");
    const gs = (this.cfg && this.cfg.global_source) || {};
    const gmon = (this.cfg && this.cfg.global_monitor) || {};
    this.renderPage(DOMAIN_SCHEMA(sv, gs, setGs,
      gmon, setGm), body);
  },

  _mtxInput(value, unitKind) {
    const inp = document.createElement("input");
    inp.type = "text";
    inp.inputMode = "decimal";
    inp.readOnly = true;
    inp.tabIndex = -1;                 /* 只读格不进 Tab；可编辑由 _edit() 打开 */
    inp.className = "mtx-in";
    inp.value = _dispValue(value, FIELD_UNITS[unitKind] || null);
    inp.dataset.unitKind = unitKind || "";
    return inp;
  },
  _fieldUnit(kind) { return FIELD_UNITS[kind] || null; },

  _numFromInput(inp, unit) {
    const t = String(inp && inp.value != null ? inp.value : "").trim();
    if (!t) return null;
    const suf = parseSuffixed(t);
    if (!isNaN(suf)) return suf;
    if (looksLikeBareUnit(t)) return null;    /* 0.5um → 提示写 0.5[um] */
    if (/^[+-]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$/.test(t))
      return unit ? unit.toSI(Number(t)) : Number(t);
    /* 像表达式（标识符 / 运算符 / 括号）：原样写模型。拼错的数字
     * （1.2.3）不碰字母也不带运算符，落到这里仍是 null → 就地报错。 */
    if (/^[A-Za-z_(]/.test(t) || /[+\-*/()]/.test(t)) return t;
    return null;
  },

  _solver(body) {
    const sv = (this.cfg.solvers || []).find((s) => s.id === this.only && s.kind === this.current);
    if (!sv) return;
    const wrap = el("div", "pane-body");
    const schema = sv.kind === "mode" ? MODE_SCHEMA : PERIODIC_SCHEMA;
    this.renderPage(schema(sv, setVia(JSON.stringify(sv.name))), wrap);
    const head = this._objHead("solver_" + sv.kind, sv.name);
    const plot = this._plotBtn(sv.kind, sv.name, sv.name);
    if (sv.has_result === false) {
      plot.disabled = true;
      plot.title = "The saved result belongs to another solver.";
      plot.setAttribute("aria-label", plot.title);
    }
    head.push(plot);
    body.appendChild(this._card(head, wrap));
  },

  _mesh(body) {
    // mesh 卡：每项一张卡（MESH_SCHEMA + kit），卡内是标准节。
    const sv = timeSolver(this.cfg);
    for (const [m] of this._items(sv?.config?.mesh || [])) {
      const addr = sv.name + "." + m.name;
      const wrap = el("div", "pane-body");
      this.renderPage(MESH_SCHEMA(this.cfg || {}, setVia(JSON.stringify(addr)), addr, m), wrap);
      body.appendChild(this._card(this._objHead("mesh", "Mesh"), wrap));
    }
  },

  _libraryCard(inner, mt, i, addr, meta) {
    /* ── General settings：fitting parameters 表 + Make passive ── */
    const sec = this._msec("mat" + i + ":gen", "General settings", false);
    inner.appendChild(sec.head); inner.appendChild(sec.body);
    const band = Array.isArray(meta.band) && meta.band.length === 2
      ? meta.band : null;
    const loM = band ? band[0] : 400e-9;
    const hiM = band ? band[1] : 800e-9;
    const commitSet = (parts) =>
      edit("genie.set(" + JSON.stringify(addr) + ", " + parts + ")");
    const commitMeta = (fields) => commitSet(
      Object.entries(fields).map(([k, v]) => k + "=" + py(v)).join(", "));
    let curLo = loM, curHi = hiM;
    const commitBand = () => commitSet(
      "band=(" + Number(curLo) + ", " + Number(curHi) + ")");
    const numCtrl = (value, onSet, aria, unit) => ({
      kind: "num", value, aria, unit,
      onSet: (v, inp) => { if (typeof v === "number") onSet(v, inp); },
    });
    const kind = meta.window_kind === "frequency" ? "frequency" : "wavelength";
    const unitKind = kind === "frequency" ? "freq" : "len";
    const unitLabel = kind === "frequency" ? "THz" : "µm";
    const dispMin = kind === "frequency" ? C0 / curHi : curLo;
    const dispMax = kind === "frequency" ? C0 / curLo : curHi;
    const okWin = (lo, hi) => lo >= 1e-9 && hi > lo && hi <= 1e-3;
    const setMin = (v, inp) => {
      const lo = kind === "frequency" ? curLo : v;
      const hi = kind === "frequency" ? C0 / v : curHi;
      if (!okWin(lo, hi)) {
        this._reject(inp, "window must stay within 1 nm – 1 mm");
        return;
      }
      if (kind === "frequency") curHi = C0 / v;
      else curLo = v;
      commitBand();
    };
    const setMax = (v, inp) => {
      const lo = kind === "frequency" ? C0 / v : curLo;
      const hi = kind === "frequency" ? curHi : v;
      if (!okWin(lo, hi)) {
        this._reject(inp, "window must stay within 1 nm – 1 mm");
        return;
      }
      if (kind === "frequency") curLo = C0 / v;
      else curHi = v;
      commitBand();
    };
    /* fitting parameters 表：window 下拉（units）+ min / max + 极点数/容差。 */
    this._item({}, {
      type: "table",
      caption: "fitting parameters",
      cols: [{ label: "" },
             { label: "min", unit: unitLabel },
             { label: "max", unit: unitLabel },
             { label: "max poles" }, { label: "tolerance" },
             { label: "passive" }],
      rows: [{ cells: [
        { kind: "select", value: kind,
          options: ["wavelength", "frequency"], rerender: true,
          onPick: (v) => {
            meta.window_kind = v;    /* 乐观更新：切完立刻按新单位重渲染 */
            commitMeta({ window_kind: v });
          } },
        numCtrl(dispMin, setMin, "window min", unitKind),
        numCtrl(dispMax, setMax, "window max", unitKind),
        numCtrl(Number(meta.max_poles),
          (v) => commitMeta({ max_poles: v }), "max poles"),
        numCtrl(Number(meta.tolerance),
          (v) => commitMeta({ tolerance: v }), "tolerance"),
        { kind: "select", value: meta.make_passive ? "on" : "off",
          options: ["on", "off"],
          onPick: (v) => commitMeta({ make_passive: v === "on" }) },
      ] }],
    }, sec.body);

    /* ── Fitting preview：Fit now + 每轴子卡（n|k 图 + 该轴报告） ── */
    const sec2 = this._msec("mat" + i + ":prev", "Fitting preview", false);
    inner.appendChild(sec2.head); inner.appendChild(sec2.body);
    /* Fit now = 节头右侧的动作（不占节内纵向空间；点按钮不触发表头折叠）。 */
    const fitBtn = document.createElement("button");
    fitBtn.type = "button";
    fitBtn.className = "mini";
    fitBtn.textContent = "Fit now";
    fitBtn.title = "Fit this library material now (genie.fit_material)";
    fitBtn.style.marginLeft = "auto";
    fitBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      runAfterEdits("genie.fit_material(" + JSON.stringify(mt.name) + ")",
        { echo: true }).catch((err) => toast(err.message, "err"));
    });
    sec2.head.appendChild(fitBtn);
    const previewHost = document.createElement("div");
    previewHost.className = "mat-preview-host";
    sec2.body.appendChild(previewHost);
    let selAxis = null;
    let quantity = "index";
    const renderPreview = () => {
      previewHost.innerHTML = "";
      const plot = materialPlot(mt.name, meta);
      if (!plot) {
        requestMaterialFit(mt.name, meta, "material." + mt.name);
        previewHost.appendChild(el("div", "note", "Loading data…"));
        return;
      }
      const fits = plot.fits || [];
      if (!fits.length) {
        previewHost.appendChild(el("div", "note", "No data"));
        return;
      }
      const names = fits.map((f) => (f.axes || []).join("/"));
      if (!names.includes(selAxis)) selAxis = names[0];
      const isAniso = fits.length > 1;
      this._item({}, {
        type: "table",
        caption: "preview",
        cols: [{ label: "" }, { label: "Type" }, { label: "axis" }],
        rows: [{ cells: [
          { kind: "select", value: quantity,
            options: ["index", "permittivity"],
            onPick: (v) => { quantity = v; renderPreview(); } },
          { kind: "select", value: isAniso ? "anisotropic" : "isotropic",
            options: ["isotropic", "anisotropic"], disabled: true },
          { kind: "select", value: selAxis, options: names,
            disabled: !isAniso,
            onPick: (v) => {
              selAxis = v;
              renderPreview();
            } },
        ] }],
      }, previewHost);
      const body = document.createElement("div");
      body.className = "mat-tab-body";
      previewHost.appendChild(body);
      const cur = fits[names.indexOf(selAxis)];
      const host = document.createElement("div");
      host.className = "mat-plot";
      host.innerHTML = plotSvg([cur], plot.mode, plot.band, null, null, quantity);
      bindPlot(host, { fits: [cur], mode: plot.mode, band: plot.band, quantity });
      body.appendChild(host);
      const ax = (cur.axes || [])[0];
      const r = meta.quality && ax ? meta.quality[ax] : null;
      if (r) {
        this._item({}, {
          type: "table",
          caption: "fitting result",
          cols: [{ label: "poles" }, { label: "ε-RMS" },
                 { label: "coverage (%)" }],
          rows: [{ cells: [
            { kind: "num", value: Number(r.n_poles) },
            { kind: "num", value: Number(Number(r.rms).toPrecision(3)) },
            { kind: "num",
              value: Number((Number(r.coverage) * 100).toFixed(0)) },
          ] }],
        }, body);
        if (r.warnings && r.warnings.length) {
          body.appendChild(el("div", "note",
            "⚠ " + r.warnings.join(" · ")));
        }
      } else {
        body.appendChild(el("div", "note",
          "Not fitted yet — press Fit now"));
      }
    };
    renderPreview();
    const repaint = (e) => {
      if (!sec2.body.isConnected) {
        window.removeEventListener("genie-matfit", repaint);
        return;
      }
      if (!e.detail || e.detail.name !== mt.name) return;
      renderPreview();
    };
    window.addEventListener("genie-matfit", repaint);
  },

  _materials(body) {
    const list = this.cfg.materials || [];
    if (!list.length) {
      body.appendChild(this._paneEmpty("materials", "No materials yet",
        "Add from the DESIGN ribbon: Materials ▸ Const / Lorentz"));
      return;
    }
    this._items(list).forEach(([mt, i]) => {
      /* 写地址族名 = material（单数）；DOM path 同用（唯一即可，不参与寻址） */
      const addr = "material." + mt.name;
      const commit = setVia(JSON.stringify(addr));
      const inner = document.createDocumentFragment();
      const isLib = mt.type === "lorentz" && mt.meta
        && mt.meta.library;
      const headChildren = this._objHead(
        isLib ? "mat_library" : "mat_" + mt.type,
        isLib ? "Library material" : (MAT_TYPE_LABEL[mt.type] || mt.type));
      if (mt.type === "const") {
        const bE = this._msec("mat" + i + ":eps", "permittivity", false);
        inner.appendChild(bE.head); inner.appendChild(bE.body);
        this._item({}, this._matEditor(addr, mt, "eps", "ε"), bE.body);
        const bM = this._msec("mat" + i + ":mu", "permeability", true);
        inner.appendChild(bM.head); inner.appendChild(bM.body);
        this._item({}, this._matEditor(addr, mt, "mu", "μ"), bM.body);
      } else if (mt.type === "lorentz") {
        const poles = Array.isArray(mt.poles) ? mt.poles : [];
        const muPoles = Array.isArray(mt.mu_poles) ? mt.mu_poles : [];
        /* ＋行 的初值：1 µm 处一个 Lorentz 振子（ω₀ = 2πc/1µm、Δε = 1、
         * γ = ω₀/100）——wire 的 pole 字段必须数值才成立，这是"加一行"
         * 唯一诚实的起点（用户改 ω₀ 即成自己的材料）。 */
        const DEFAULT_POLE = { kind: "lorentz",
          omega_0: 1.8849555921538759e15,
          gamma: 1.8849555921538759e13 };

        if (isLib) {
          this._libraryCard(inner, mt, i, addr, mt.meta);
        } else {
        const POLE_FIELDS = {
          lorentz: { unused: ["omega_p"] },
          drude: { unused: ["omega_0", "delta_eps"] },
        };
        /* 列宽交给 grid 的 1fr（表格铺满卡片宽；动作列在 _table 里追加） */
        const POLE_COLS = [
          { label: "axis" }, { label: "kind" }, { label: "ω0", unit: "THz" },
          { label: "ωp", unit: "THz" }, { label: "Δε" }, { label: "γ", unit: "THz" }];
        const writeList = (listKey, next) => commit(listKey, py(next));
        const poleRow = (listKey, listNow, pl, idx) => {
          const put = (patch) => writeList(listKey, listNow.map((p, k2) =>
            (k2 === idx ? Object.assign({}, p, patch) : p)));
          const replace = (obj) => writeList(listKey, listNow.map((p, k2) =>
            (k2 === idx ? obj : p)));
          const unused = (POLE_FIELDS[pl.kind || "lorentz"] || {}).unused || [];
          const num = (field, unitKind) => ({
            kind: "num", unit: unitKind,
            path: `material.${mt.name}.${listKey}.${idx}.${field}`,
            value: pl[field], disabled: unused.includes(field),
            onSet: (v) => put({ [field]: v }) });
          const axSel = { kind: "select",
            path: `material.${mt.name}.${listKey}.${idx}.axis`,
            value: pl.axis || "isotropic",
            options: ["isotropic", "x", "y", "z"],
            aria: "Axis " + (pl.axis || "isotropic"),
            onSet: (v) => put({ axis: v === "isotropic" ? null : v }) };
          const kindSel = { kind: "select",
            path: `material.${mt.name}.${listKey}.${idx}.kind`,
            value: pl.kind || "lorentz", options: ["lorentz", "drude"],
            onSet: (v) => {
              const next = { kind: v, gamma: pl.gamma, axis: pl.axis };
              if (v === "drude") next.omega_p = pl.omega_p;
              else { next.omega_0 = pl.omega_0; next.delta_eps = pl.delta_eps; }
              replace(next);
            } };
          return { cells: [axSel, kindSel, num("omega_0", "ang"),
            num("omega_p", "ang"), num("delta_eps", null),
            num("gamma", "ang")] };
        };
        const poleSection = (listKey, base, label, title, listNow, open) => {
          const sec = this._msec("mat" + i + ":" + listKey, title, open);
          inner.appendChild(sec.head); inner.appendChild(sec.body);
          this._item({}, this._matEditor(addr, mt, base, label), sec.body);
          const tblHost = document.createElement("div");
          sec.body.appendChild(tblHost);
          // 乐观更新（Q116）：+/✕ 先改本地表再写模型——不用等 cfg 重建，
          const renderPoles = (cur) => {
            const rows = cur.map((pl, j) => poleRow(listKey, cur, pl, j));
            rows.push({
              cells: POLE_COLS.map(() => el("div", "mtx-empty")),
            });
            tblHost.innerHTML = "";
            this._item({}, { type: "table", caption: "Drude-Lorentz components",
              cols: POLE_COLS, rows,
              deleteRow: { title: "Delete this pole", max: cur.length,
                insertTitle: "Add pole",
                onClick: (idx) => writeList(cur.filter((p, k2) => k2 !== idx)),
                onInsert: () => writeList(cur.concat([DEFAULT_POLE])) } },
              tblHost);
          }
          const writeList = (newList) => {
            commit(listKey, py(newList));
            renderPoles(newList);
          }
          renderPoles(listNow);
        };
        poleSection("poles", "eps_inf", "ε<sub>∞</sub>",
          "permittivity", poles, false);
        poleSection("mu_poles", "mu_inf", "μ<sub>∞</sub>",
          "permeability", muPoles, true);
        }
      }
      body.appendChild(this._card(headChildren, inner));
    });
  },

  _geometry(body) {
    const list = this.cfg.geometry || [];
    if (!list.length) {
      body.appendChild(this._paneEmpty("structure", "No geometry yet",
        "Add from the DESIGN ribbon: Structures ▸ Box / Sphere / …"));
      return;
    }
    const matNames = this._matNames();
    for (const [g] of this._items(list)) {
      const addr = "geometry." + g.name;
      const inner = el("div", "pane-body");
      this.renderPage(GEOMETRY_SCHEMA(this.cfg || {}, setVia(JSON.stringify(addr)), g, matNames),
        inner);
      body.appendChild(this._objCard(g.type, GEO_TYPE_LABEL[g.type] || g.type, inner, g));
    }
  },

  _port(body) {
    const sv = timeSolver(this.cfg);
    for (const [p] of this._items(sv?.config?.port || [])) {
      const addr = sv.name + "." + p.name;
      const wrap = el("div", "pane-body");
      this.renderPage(PORT_SCHEMA(p, addr), wrap);
      body.appendChild(this._objCard("mon_mode", "Port", wrap, p));
    }
  },

  _source(body) {
    // source 卡 = SOURCE_SCHEMA + kit；地址 = <当前时域求解器名>.<源名>。
    const sv = timeSolver(this.cfg);
    const list = sv?.config?.source || [];
    if (!list.length) {
      body.appendChild(this._paneEmpty("soft_source", "No sources yet",
        "Add from the solver ribbon: Sources ▸ Soft source / Plane wave"));
      return;
    }
    for (const [src] of this._items(list)) {
      const addr = sv.name + "." + src.name;
      const wrap = el("div", "pane-body");
      this.renderPage(SOURCE_SCHEMA(this.cfg || {}, setVia(JSON.stringify(addr)), src, addr), wrap);
      body.appendChild(this._objCard(src.type, SRC_TYPE_LABEL[src.type] || src.type, wrap, src));
    }
  },

  // monitor 卡 = MONITOR_SCHEMA + kit；地址 = <当前时域求解器名>.<监视器名>。
  _monitor(body) {
    const sv = timeSolver(this.cfg);
    const list = sv?.config?.monitor || [];
    if (!list.length) {
      body.appendChild(this._paneEmpty("mon_time", "No monitors yet",
        "Add from the solver toolbar: Monitors ▸ Time / Freq / Index"));
      return;
    }
    for (const [m] of this._items(list)) {
      const addr = sv.name + "." + m.name;
      const wrap = el("div", "pane-body");
      this.renderPage(MONITOR_SCHEMA(this.cfg || {}, setVia(JSON.stringify(addr)), m, addr), wrap);
      body.appendChild(this._objCard("mon_" + m.type, MON_TYPE_LABEL[m.type] || m.type, wrap, m,
        this._plotBtn("monitor", addr, m.name)));
    }
  },
};

// 与 source/monitor 同构：GEOMETRY_SCHEMA = 数据描述符，DOM 由 kit 生成；
function parseVertices(text) {
  /* 顶点表（µm，SI 写出）：一行 "x, y"；空行 = 子多边形分隔（[null,null]
   * 哨兵，与 wire PolygonZSpec 同一语义）。< 3 点 = 非法（wire min_length）。 */
  const out = [];
  for (const row of String(text || "").split(/\r?\n/)) {
    const t = row.trim();
    if (!t) {
      if (out.length) out.push([null, null]);
      continue;
    }
    const m = t.split(",").map((x) => Number(x.trim()));
    if (m.length !== 2 || !m.every((x) => isFinite(x))) return null;
    out.push([m[0] * 1e-6, m[1] * 1e-6]);
  }
  while (out.length && out[out.length - 1][0] == null) out.pop();
  return out.length >= 3 ? out : null;
}

export function GEOMETRY_SCHEMA(cfg, commit, g, matNames) {
  const AX = ["x", "y", "z"];
  const center = Array.isArray(g.center) ? g.center : null;
  const size = Array.isArray(g.size) ? g.size : null;
  const centerOf = (i) => ((center && center[i] != null) ? center[i] : undefined);
  const addr = "geometry." + g.name;

  // 行内写腿：单个字段一条 exec。center/size/rotation 是整份 tuple，
  const setField = (field, literal) => commit(field, literal);
  const centerMirror = AX.map((a, i) =>
    (center && center[i] != null) ? center[i] : 0.0);
  const setCenterSlot = (i, v) => {
    centerMirror[i] = v;
    setField("center", py(centerMirror));
  };
  const vecMirror = (field) => {
    const cur = Array.isArray(g[field]) ? g[field] : null;
    return [0, 1, 2].map((k) => (cur && cur[k] != null) ? cur[k] : 0.0);
  };
  const rotMirror = vecMirror("rotation");
  const setVecSlot = (field, i, v) => {
    rotMirror[i] = v;              /* 当前唯一消费者 = rotation */
    setField(field, py(rotMirror));
  };

  const items = [{
    type: "row", label: "Material", controls: [{
      kind: "select", path: addr + ".material",
      value: g.material || "", options: ["", ...(matNames || [])],
      unsetLabel: "(choose material)",
      onSet: (v) => { if (v) setField("material", py(v)); } }] }];

  const posTable = { type: "table", caption: "Position",
    cols: AX.map((a) => ({ label: a, unit: "µm" })),
    rows: [{ cells: AX.map((a, i) => ({
      kind: "num", path: addr + ".center." + i, unit: "len",
      value: centerOf(i),
      onSet: (v) => setCenterSlot(i, v) })) }] };
  const shapeFields = {
    sphere: ["radius"],
    cylinder: ["height", "radius"],
    ngon_z: ["n_sides", "circumradius", "height"],
    ellipse_z: ["rx", "ry", "height"],
    ring_z: ["inner_radius", "outer_radius", "height"],
  }[g.type] || [];
  let shapeTable;
  if (g.type === "box") {
    const sizeVals = AX.map((a, i) => ((size && size[i] != null) ? size[i] : null));
    shapeTable = { type: "table", caption: "Shape",
      cols: AX.map((a) => ({ label: a, unit: "µm" })),
      rows: [{ cells: AX.map((a, i) => ({
        kind: "num", path: addr + ".size." + i, unit: "len",
        value: sizeVals[i],
        onSet: (v) => {
          sizeVals[i] = v;
          if (sizeVals.every((x) => x != null)) setField("size", py(sizeVals));
        } })) }] };
  } else {
    shapeTable = { type: "table", caption: "Shape",
      cols: shapeFields.map((f) => ({
        label: f, unit: f === "n_sides" ? "" : "µm" })),
      rows: [{ cells: shapeFields.map((f) => ({
        kind: "num", path: addr + "." + f, value: g[f],
        unit: f === "n_sides" ? null : "len",
        onSet: (v) => setField(f, py(v)) })) }] };
  }
  /* Rotation 列名 = 欧拉角 α/β/γ（wire 唯一真相：绕全局固定轴外旋，
   * 顺序 x→y→z——α 先绕 x、β 再绕 y、γ 最后绕 z；等价矩阵写法
   * R = Rz(γ)·Ry(β)·Rx(α)（右乘先作用，别读成"先转 γ"）。
   * 写 x/y/z 会被读成"旋转轴分量"，所以列名只用希腊字母。 */
  const rotTable = { type: "table", caption: "Rotation (x→y→z, extrinsic)",
    cols: [{ label: "α (°)" }, { label: "β (°)" }, { label: "γ (°)" }],
    rows: [{ cells: AX.map((a, i) => ({
      kind: "num", path: addr + ".rotation." + i,
      hint: ["about global x; applied first",
             "about global y; applied second",
             "about global z; applied last"][i],
      value: Array.isArray(g.rotation) ? g.rotation[i] : undefined,
      onSet: (v) => setVecSlot("rotation", i, v) })) }] };

  /* polygon_z（形状由顶点定义，无 center）：vertices + Extrusion + Rotation */
  const polygonItems = [];
  if (g.type === "polygon_z") {
    // 数字 → µm 展示；表达式串原样（串里自带单位）
    const fmtSlot = (v) =>
      (Number.isFinite(v) ? fmtUserNum(v * 1e6) : String(v));
    const verts = (g.vertices || []).map((p) =>
      (!Array.isArray(p) || p[0] == null || p[1] == null)
        ? "" : `${fmtSlot(p[0])}, ${fmtSlot(p[1])}`);
    polygonItems.push({
      type: "row", label: "vertices (µm)", controls: [{
        kind: "area", path: addr + ".vertices", value: verts.join("\n"),
        rows: 6,
        validate: (t) => (parseVertices(t) == null
          ? "Enter one x, y pair per line in µm. Use at least 3 points per polygon and a blank line between polygons." : null),
        onSet: (t) => {
          const v = parseVertices(t);
          if (v) setField("vertices", py(v));
        } }] });
    const zr = Array.isArray(g.z_range) ? g.z_range.slice() : [null, null];
    polygonItems.push({
      type: "table", caption: "Extrusion",
      cols: [{ label: "z", unit: "µm" }],
      rows: [["min", 0], ["max", 1]].map(([lab, slot]) => ({
        label: lab,
        cells: [{ kind: "num", path: addr + ".z_range." + slot, unit: "len",
          value: zr[slot],
          onSet: (v) => {
            zr[slot] = v;
            if (zr[0] != null && zr[1] != null)
              setField("z_range", py([zr[0], zr[1]]));  /* 两格全填才发（box Shape 同规） */
          } }] })) });
  }

  const materialRow = items[0];
  const priorityRow = { type: "row", label: "Priority", controls: [{
    kind: "num", path: addr + ".priority", value: g.priority,
    onSet: (v) => setField("priority", py(v)) }] };

  return { sections: [
    { type: "section", key: "geo:general", title: "General settings",
      open: true,
      items: g.type === "polygon_z"
        ? [...polygonItems, rotTable] : [posTable, shapeTable, rotTable] },
    { type: "section", key: "geo:material", title: "Material settings",
      open: true, items: [materialRow, priorityRow] },
  ] };
}

Object.assign(FormPanel, KIT);

export function MONITOR_SCHEMA(cfg, commit, m, addr) {
  const center = Array.isArray(m.center) ? m.center : null;
  const size = Array.isArray(m.size) ? m.size : null;
  const num = (x) => typeof x === "number" && isFinite(x);
  const AX = ["x", "y", "z"];
  const DEFAULT_MON_SIZE = 2e-6;
  const sizeOf = (a) => (Array.isArray(m.size)
    ? m.size[AX.indexOf(a)] : undefined);
  const isZero = (v) => num(v) && v === 0;   /* 数字 0 = 收窄成单格 */
  const hasDim = (a) => {
    const v = sizeOf(a);
    return v === null || (v !== undefined && !isZero(v));
  };
  const ds = { dim: AX.filter(hasDim).length,
               dir: AX.filter(hasDim).join("") };
  const dirLabel = (act) => (act === "xz" ? "zx" : act);
  const setDims = (n, dirStr) => {
    let act;
    if (n === 0) act = [];
    else if (n === 3) act = AX.slice();
    else if (n === 1) act = [dirStr || (ds.dir.length === 1 ? ds.dir : "x")];
    else act = (dirStr || (ds.dir.length === 2 ? dirLabel(ds.dir) : "xy"))
      .split("");
    // 活动轴长度按顺序搬（改方向不丢已填长度，表达式原样搬）；新活动轴
    const oldLens = (ds.dir || "").split("").map((a) => sizeOf(a));
    const sizeArr = AX.map((a) => {
      const k = act.indexOf(a);
      if (k < 0) return 0;
      if (k < oldLens.length) return oldLens[k];
      const v = sizeOf(a);
      return (v === null || (v !== undefined && !isZero(v)))
        ? v : DEFAULT_MON_SIZE;
    });
    commit("size", py(sizeArr));
  };
  const bound = m.use_global === true;   /* freq 型：自身 use_global 槽 */
  const band = [m.freq_center, m.freq_bw];   /* 原始槽值（数或表达式串） */

  const COMPONENTS = ["Ex", "Ey", "Ez", "Hx", "Hy", "Hz"];
  let fieldItems;
  if (m.type === "index") {
    fieldItems = [{ type: "row", label: "field", controls: [{
        kind: "select", value: m.field,
        options: ["eps", "mu", "both"],
        onSet: (v) => commit("field", py(v)) }] }];
  } else {
    const cur = m.field === "all" ? new Set(COMPONENTS)
      : new Set(Array.isArray(m.field) ? m.field
        : (m.field ? [m.field] : []));
    const allOn = cur.size === 6;
    const write = (next) => {
      if (next.size === 6) commit("field", py("all"));
      else commit("field", py(COMPONENTS.filter((c) => next.has(c))));
    };
    // 表内联动：all ↔ 六分量的锁与显示（同一行 7 个 select 的 DOM 联动，
    const rowSelects = (sel) =>
      Array.from((sel.closest("table") || document)
        .querySelectorAll("select"));
    const lockComps = (locked, self) => {
      for (const s of rowSelects(self)) {
        if ((s.getAttribute("aria-label") || "") === "all") continue;
        s.disabled = locked;
        s.classList.toggle("flat-locked", locked);
      }
    };
    const syncAll = (on, self) => {
      for (const s of rowSelects(self)) {
        if ((s.getAttribute("aria-label") || "") === "all") s.value = on ? "on" : "off";
      }
    };
    const cell = (comp) => ({
      kind: "select", path: "mon.field." + comp,
      value: cur.has(comp) ? "on" : "off", options: ["off", "on"],
      aria: comp, disabled: allOn, flatLocked: allOn,
      onSet: (v, sel) => {
        const next = new Set(cur);
        if (v === "on") next.add(comp); else next.delete(comp);
        if (!next.size) { sel.value = "on"; return; }   /* 关到空 = 弹回 */
        write(next);
        if (next.size === 6) { syncAll(true, sel); lockComps(true, sel); }
      } });
    const allCell = {
      kind: "select", path: "mon.field.all",
      value: allOn ? "on" : "off", options: ["off", "on"],
      aria: "all",
      // 不 rerender：关 all 是纯 UI 态（不写值），快照仍是 "all"，
      onSet: (v, sel) => {
        if (v === "on") {
          commit("field", py("all"));
          lockComps(true, sel);
          return;
        }
        /* 关 all = 解锁子集编辑，不写值（选中态 = 当前快照展开） */
        lockComps(false, sel);
      } };
    fieldItems = [{ type: "table", caption: "Polarization",
      cols: [{ label: "all" }].concat(COMPONENTS.map((c) => ({ label: c }))),
      rows: [{ cells: [allCell].concat(COMPONENTS.map(cell)) }] }];
  }

  // 范围表（2026-11-29 A 案）：center/size 原生对，恒两行三列。非活动轴
  const active = (k) => ds.dir.includes(AX[k]);
  const centerOnly = [0, 1, 2].filter((k) => !active(k));
  const pair = csPair(center, size);   /* 本 render 的写腿镜像（逐格累加） */
  const setSlot = (i, field, v) => {
    if (field === "center" && !active(i)) {
      pair.c[i] = v;
      commit("center", py(pair.c));   /* 非活动轴只写 center（size = 整轴） */
      return;
    }
    (field === "center" ? pair.c : pair.z)[i] = v;
    csWrite(addr, pair.c, pair.z);    /* 一条 exec 写对（同 source 先例） */
  };
  const dimItems = [{ type: "row", label: "Dimensionality",
    controls: [{ kind: "select", path: "mon.dim",
      value: `${ds.dim}D`, options: ["0D", "1D", "2D", "3D"],
      onSet: (v) => setDims(parseInt(v, 10), null) }] }];
  if (ds.dim === 1 || ds.dim === 2) {
    dimItems.push({ type: "row", label: "Axes",
      controls: [{ kind: "select", path: "mon.dir",
        value: dirLabel(ds.dir),
        options: ds.dim === 1 ? ["x", "y", "z"] : ["xy", "yz", "zx"],
        onSet: (v) => setDims(ds.dim, v) }] });
  }

  const sections = [{
    type: "section", key: "mon:general", title: "General settings", open: true,
    items: [
      /* 域放置（A 案）：center+size 原生对；size 槽空 = 整轴，写整份物化
       * （同 plane wave setPlacement 先例）。monitor 的 size 允许 0
       * （0 = 单格，点/线/面监视器）——守卫归 run 时 validate_for_ui。 */
      ...dimItems,
      CS_PAIR_TABLE({ caption: "Domain range", path: "mon",
        center, size, centerOnly, setSlot }),
      ...fieldItems,
    ],
  }];

  if (m.type === "freq") {
    const observe = [{
      type: "row", label: "Use global monitor setting", controls: [{
        kind: "select", path: "mon.use_global",
        value: bound ? "on" : "off", options: ["off", "on"],
        onSet: (v) => commit("use_global", py(v === "on")) }] }];
    if (bound) {
      observe.push({ type: "note",
        text: "Spectrum and apodization follow the Global monitor setting." });
    } else {
      observe.push(...spectrumTiming({
        band, path: "mon", temporal: null,
        onBand: setOneVia(addr),
        onTemporal: null,
      }));
      observe.push({ type: "row", label: "Frequency points",
        controls: [{ kind: "num", path: "mon.freq_n", value: m.freq_n,
          hint: "DFT sample count across the band",
          onSet: (v) => commit("freq_n", py(v)) }] });
      observe.push(APODIZATION_TABLE(m.apodize || {}, "mon",
        (d) => commit("apodize", d === null ? "None" : py(d))));
    }
    sections[0].items.push(...observe);
  }

  if (m.type === "time") {
    const ds = m.down_sample || {};
    sections.push({ type: "section", key: "mon:sample",
      title: "Sampling", open: true, items: [
        { type: "table", caption: "Down sample",
          cols: [{ label: "window start (fs)" },
                 { label: "window end (fs)" }, { label: "stride" }],
          rows: [{ cells: [
            { kind: "num", path: "mon.down_sample.time_window",
              value: Array.isArray(ds.time_window) ? ds.time_window[0] : undefined,
              unit: "time",
              onSet: (v) => {
                const end = Array.isArray(ds.time_window)
                  ? ds.time_window[1] : v;
                commit("down_sample", py({ time_window: [v, end],
                  stride: ds.stride != null ? ds.stride : 1 }));
              } },
            { kind: "num", path: "mon.down_sample.time_window_1",
              value: Array.isArray(ds.time_window) ? ds.time_window[1] : undefined,
              unit: "time",
              onSet: (v) => {
                const start = Array.isArray(ds.time_window)
                  ? ds.time_window[0] : v;
                commit("down_sample", py({ time_window: [start, v],
                  stride: ds.stride != null ? ds.stride : 1 }));
              } },
            { kind: "num", path: "mon.down_sample.stride",
              value: ds.stride,
              hint: "record every Nth step; 1 = every step",
              onSet: (v) => {
                const d = { stride: v };
                if (Array.isArray(ds.time_window)) d.time_window = ds.time_window;
                commit("down_sample", py(d));
              } },
          ] }] },
      ] });
  }

  return { sections };
}
