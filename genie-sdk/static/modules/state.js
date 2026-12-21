import { el, fdtdConfig } from "./util.js";
/* modules/state.js — 共享状态与通用 UI（cfg/displayCfg/选中态/场景柄/toast）+ 树元数据。
 * ES module（main.js import 图的一个节点）：跨模块引用 = import，不靠加载顺序。 */
"use strict";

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
export function treePreviewKey(kind, i) {
  const list = kind === "source" || kind === "monitor" || kind === "port" || kind === "mesh"
    ? fdtdConfig(cfg)[kind] : cfg && cfg[kind];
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
export let treeSel = { kind: "domain", i: null };
export let inspectorSel = { kind: "domain", i: null };
export let treeGroupOpen = {};
export let scene = null;

// 2026-11-22 ESM：模块导出绑定只读——写入口收敛成 setter（写的人只有一个）
export function setCfg(v) { cfg = v; }
export function setDisplayCfg(v) { displayCfg = v; }
export function setTreeSel(v) { treeSel = v; }
export function setInspectorSel(v) { inspectorSel = v; }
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
