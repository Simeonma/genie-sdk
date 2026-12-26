import { el } from "./util.js";
/* modules/state.js — 共享状态与通用 UI（cfg/displayCfg/选中态/场景柄/toast）+ 树元数据。
 * ES module（main.js import 图的一个节点）：跨模块引用 = import，不靠加载顺序。 */
"use strict";

// Time-domain solvers share one inspector, ribbon and 3D selection by stable ID.
export const TIME_SOLVERS = ["fdtd", "dgtd"];
let timeId = null;
export function timeSolver(c = cfg, id = timeId) {
  const list = (c?.solvers || []).filter((s) => TIME_SOLVERS.includes(s.kind));
  return list.find((s) => s.id === id) || list[0];
}
export function timeConfig(c, id) {
  return timeSolver(c, id)?.config || {};
}

export const NAMED_SOLVERS = ["mode", "rcwa", "eigen"];

export const TREE_META = {
  domain: ["domain", "Domain"], mesh: ["mesh", "Mesh"],
  materials: ["materials", "Materials"], geometry: ["geometry", "Structures"],
  structure: ["structure", "Structure"], source: ["source", "Sources"],
  monitor: ["monitor", "Monitors"], port: ["port", "Ports"],
  analysis: ["analysis", "Analysis"],
  run: ["run", "Settings"],
  sweep: ["sweep", "Sweep"],
  params: ["params", "Parameters"],
};
export function treePreviewKey(kind, i, owner) {
  const list = kind === "source" || kind === "monitor" || kind === "port" || kind === "mesh"
    ? timeConfig(cfg, owner)[kind] : cfg && cfg[kind];
  const it = (list || [])[i] || null;
  const t = it && it.type;
  if (kind === "materials") {
    if (it && it.meta && it.meta.library) return "mat_library";
    return it && it.type === "const" ? "mat_const"
         : it && it.type === "lorentz" ? "mat_lorentz"
         : "materials";
  }
  if (kind === "monitor") return t ? "mon_" + t : "mon_time";
  if (kind === "source") return t || "soft_source";
  if (kind === "port") return "mon_mode";
  if (kind === "mesh") return "mesh";
  return t || "box";
}

/* ── 状态（模型每次预览整体替换；无写门） ───────────────────── */
export let cfg = null;                        // preview 模型（只读消费；v1 组件吃这个形状）
export let displayCfg = null;                 // 3D 显示副本（resolved：表达式槽已解析；缺则回退 cfg）
// 树与检查器共用一个选中项。求解器用稳定 ID，表格的行号由对象身份在新快照中重新定位。
export let selection = { kind: null, i: null };
export let treeGroupOpen = {};
export let scene = null;

// 模型写入会影响已绑定的结果。分析与扫描定义独立，运行中同样暂停写入。
export function canEdit(kind) {
  const mode = document.body.classList;
  return !mode.contains("run-lock")
    && (!mode.contains("result-mode") || kind === "analysis" || kind === "sweep");
}

export function objectsOf(c, kind) {
  if (!c) return [];
  if (kind === "sweep") return Object.keys(c.sweeps || {}).map((name) => ({ name }));
  if (kind === "structure") return c.structures || [];
  if (["source", "monitor", "port", "mesh"].includes(kind)) return timeConfig(c)[kind] || [];
  if (kind === "domain") return (c.solvers || []).filter((s) => TIME_SOLVERS.includes(s.kind));
  if (NAMED_SOLVERS.includes(kind)) return (c.solvers || []).filter((s) => s.kind === kind);
  return c[kind] || [];
}

export function setSelection(kind, i = null, owner) {
  if (kind === "domain") timeId = i = i ?? timeSolver()?.id;
  else if (owner != null) timeId = owner;
  selection = { kind, i };
}

export function setCfg(next) {
  const { kind, i } = selection;
  const solvers = objectsOf(next, "domain");
  const preferred = document.querySelector(".app-tab[aria-selected=true]")?.dataset.page;
  if (!solvers.some((s) => s.id === timeId))
    timeId = (solvers.find((s) => s.kind === preferred) || solvers[0])?.id ?? null;
  if (kind && kind !== "params") {
    const list = objectsOf(next, kind);
    if (kind === "domain" || NAMED_SOLVERS.includes(kind)) {
      if (!list.some((s) => s.id === i)) setSelection(null);
    } else {
      const old = objectsOf(cfg, kind)[i];
      const index = old ? list.findIndex((o) => old.id != null ? o.id === old.id : o.name === old.name) : -1;
      if (index < 0) setSelection(null);
      else if (index !== i) setSelection(kind, index);
    }
  }
  cfg = next;
}
export function setDisplayCfg(v) { displayCfg = v; }
export function setScene(v) { scene = v; }

export function toast(msg, kind = "info") {
  let host = document.getElementById("v2-toasts");
  if (!host) {
    host = document.createElement("div");
    host.id = "v2-toasts";
    document.body.appendChild(host);
  }
  const k = kind === "err" || kind === "error" ? "err" : kind === "ok" ? "ok"
    : kind === "warn" ? "warn" : "info";
  const box = el("div", "toast toast-" + k);
  box.setAttribute("role", "status");
  const dot = el("span", "toast-dot");
  dot.setAttribute("aria-hidden", "true");
  box.append(dot, el("span", "toast-msg", msg));
  host.appendChild(box);
  window.setTimeout(() => {
    box.classList.add("toast-out");
    window.setTimeout(() => box.remove(), 200);
  }, k === "err" ? 6000 : 3500);
}

// 模型快照的只读副本（GUI 各面读它，不持可编辑副本）
export function getCfg() { return structuredClone(cfg); }
