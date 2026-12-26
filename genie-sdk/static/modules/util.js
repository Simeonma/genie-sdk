// modules/util.js — 基础工具（$——全前端唯一公共依赖）。ES module：依赖经 import。
export const $ = (id) => document.getElementById(id);

// 造一个元素：类名与文字可省。
export function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

export function reservedName(name) {
  return name === "global_source" || name === "global_monitor";
}

// 自动编号：第 1 个用裸名，之后 base_2、base_3 …；bare = false 一律带序号（mat_1、param_1）。
export function mintName(base, taken, bare = true) {
  let name = bare ? base : base + "_1";
  for (let n = 2; taken.has(name); n++) name = base + "_" + n;
  return name;
}

// Python 字面量编码器（Q44：值插值统一走它，禁 JSON.stringify 裸拼）。
export function parseComplex(text) {
  const s = String(text == null ? "" : text).replace(/\s+/g, "").replace(/i/g, "j");
  if (!s) return null;
  if (!s.includes("j")) {
    if (!/^[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$/.test(s)) return null;
    return { re: Number(s), im: 0 };
  }
  const m = /^([-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?)?([-+]?)(\d*\.?\d+(?:[eE][-+]?\d+)?)?j$/
    .exec(s);
  if (!m) return null;
  const hasSign = m[4] === "+" || m[4] === "-";
  let re = 0, im;
  if (m[5] != null && m[5] !== "") {          /* a±bj */
    re = Number(m[1] || 0);
    im = (m[4] === "-" ? -1 : 1) * Number(m[5]);
  } else if (hasSign) {                       /* a±j */
    re = Number(m[1] || 0);
    im = m[4] === "-" ? -1 : 1;
  } else if (m[1] != null && m[1] !== "" && m[1] !== "+" && m[1] !== "-") {
    im = Number(m[1]);                        /* 2j → 纯虚数 2 */
  } else {
    im = 1;                                   /* j / -j */
  }
  if (!isFinite(re) || !isFinite(im)) return null;
  return { re, im };
}

// {re, im} → 输入框里的最简写法
export function formatComplex(re, im) {
  const r = Number(re) || 0, i = Number(im) || 0;
  if (i === 0) return String(r);
  const unit = (i === 1 ? "j" : i === -1 ? "-j" : i + "j");
  if (r === 0) return unit;
  return r + (i > 0 ? "+" : "") + unit;
}

export function py(v) {
  if (v === null || v === undefined) return "None";
  if (v === true) return "True";
  if (v === false) return "False";
  if (typeof v === "number") {
    if (!isFinite(v)) throw new Error("py(): non-finite number");
    return String(v);
  }
  if (typeof v === "string") return JSON.stringify(v);
  if (Array.isArray(v)) return "[" + v.map(py).join(", ") + "]";
  if (typeof v === "object")
    return "{" + Object.keys(v).map((k) => py(k) + ": " + py(v[k])).join(", ") + "}";
  throw new Error("py(): unsupported " + typeof v);
}

// 视图投影（2026-11-28 收口）：worker 的 cfg 快照 = 文档形状的
export function guiViewOf(c) {
  if (!c || typeof c !== "object") return c;
  if (!c.model) return c;
  return Object.assign({}, c, c.model);
}

// A solver name can be different from its algorithm.
export function buildCommand(s, auto = false) {
  const args = auto ? "auto_grid=True" : "";
  return s.kind === "dgtd"
    ? "genie.build_dgtd(" + py(s.name) + (auto ? ", " + args : "") + ")"
    : "genie.build_fdtd(" + args + ")";
}
