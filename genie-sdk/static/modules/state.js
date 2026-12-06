import { FormPanel } from "../views/form.js";
import { GEO_TYPE_LABEL } from "../views/previews.js";
import { fdtdConfig } from "./util.js";
import { buildToolbar } from "./toolbar.js";
import { renderTree } from "./tree.js";
/* modules/state.js — 共享状态与通用 UI（cfg/displayCfg/选中态/场景柄/toast）+ 树元数据
 * G5 拆分（2026-10-14）：自 app.js 机械切出，零行为变化；
 * 经典 script 按序加载，跨模块引用为运行期全局查找。 */
/* GENIE Studio v2 — 显示型工作台（terminal 战役修订，2026-10-10 定案）。
 *
 * 唯一仿真主体 = SimConfig（worker 里的 f，真 SDK + 登录 key）。
 * 三条编辑通道同汇执行层 /api/exec：①下方 Terminal 逐条指令 ②脚本
 * 编辑器「运行」整体 exec（脚本文本只是程序，运行才生效）③工具栏
 * Run = genie.run()。表单/树/3D/Plot 全是 f 的只读投影：exec 后 cfg 快照
 * 回流刷新全视图；表单字段级修改防抖 400ms 经 model/patch 推回 worker。
 * 脚本文本永不跟随 cfg（它是程序，不是状态）。
 *
 * 渲染机器直接复用 v1 资产：form.js（FormPanel）、scene3d/scene2d、
 * icons/previews（含 GEO_TYPE_LABEL）。树/工具条按 v1 renderTree/
 * buildToolbar 同款 DOM 结构重写（去掉拖拽/右键/增删的**接线**，器官保留）。
 */
"use strict";


export const TREE_META = {
  domain: ["domain", "Domain"], mesh: ["mesh", "Mesh"],
  materials: ["materials", "Materials"], geometry: ["geometry", "Structures"],
  structure: ["structure", "Structure"], source: ["source", "Sources"],
  monitor: ["monitor", "Monitors"],
  analysis: ["analysis", "Analysis"],
  run: ["run", "Settings"],
  sweep: ["sweep", "Sweep"],
  params: ["params", "Parameters"],
};
export function treePreviewKey(kind, i) {
  /* 快照 v2（2026-11-28）：fdtd 子对象（source/monitor/mesh）住
   * solvers[].config，不在顶层——顶层读法会让图标永远走兜底。 */
  const inFdtd = kind === "source" || kind === "monitor" || kind === "mesh";
  const it = inFdtd
    ? ((fdtdConfig(cfg)[kind] || [])[i] || null)
    : ((cfg && cfg[kind]) ? cfg[kind][i] : null);
  const t = it && it.type;
  if (kind === "materials") {
    /* 库材（meta.library，快照下发）= library 图标（Q106 站长拍：三本书）；
     * const / lorentz 手建卡各用各的。 */
    if (it && it.meta && it.meta.library) return "mat_library";
    return it && it.type === "const" ? "mat_const"
         : it && it.type === "lorentz" ? "mat_lorentz"
         : "materials";
  }
  if (kind === "monitor") return t ? "mon_" + t : "mon_time";
  if (kind === "source") return t || "soft_source";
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

/* 2026-11-22 ESM：模块导出绑定只读——写入口收敛成 setter（写的人只有一个） */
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
  const el = document.createElement("div");
  el.className = "toast toast-" + k;
  el.setAttribute("role", "status");
  const dot = document.createElement("span");
  dot.className = "toast-dot";
  dot.setAttribute("aria-hidden", "true");
  const tx = document.createElement("span");
  tx.className = "toast-msg";
  tx.textContent = msg;
  el.appendChild(dot);
  el.appendChild(tx);
  host.appendChild(el);
  window.setTimeout(() => {
    el.classList.add("toast-out");
    window.setTimeout(() => el.remove(), 200);
  }, k === "err" ? 6000 : 3500);
}

/* 模型快照的只读副本（GUI 各面读它，不持可编辑副本） */
export function getCfg() { return structuredClone(cfg); }
