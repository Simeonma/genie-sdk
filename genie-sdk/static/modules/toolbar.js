import { $, el, mintName } from "./util.js";
import { exec } from "../core/bus.js";
import { ICON_SRC, previewEl } from "../views/previews.js";
import { cfg, inspectorSel, toast } from "./state.js";
import { requestEdit, resultMode } from "./result.js";
import { runBuild, runMode, runModel, runRcwa } from "./term.js";
import { selectObj } from "./inspector.js";
import { openLibraryDialog } from "../views/material.js";

// VIEW 页的 3D 显示开关镜像：真身仍是 3D 浮条上的 #btn-*（[真身 id, 图标, 文案]）。
const VIEW_MIRROR = [
  ["btn-fitcam", "view_fit", "复位视角"],
  ["btn-proj", "view_proj", "透视 / 正交"],
  ["btn-sec", "view_section", "剖面切片"],
  ["btn-wire", "view_wire", "结构线框"],
  ["btn-ruler", "view_ruler", "边框坐标"],
  ["btn-xray", "view_xray", "X 光"],
  ["btn-shot", "view_shot", "截图"],
];

// 发一条命令：回显进终端，失败也由终端报。
const fire = (code) => exec(code, { echo: true }).catch(() => {});

// 一组对象已占的名字（自动编号的「已占」集合）。
const names = (list) => new Set((list || []).map((x) => x.name));

// FDTD 包络里加对象：地址用 fdtd 求解器名，名字在该包络的同类列表里自动编号。
function fdtdNamed(list) {
  const sv = ((cfg && cfg.solvers) || []).find((x) => x.kind === "fdtd");
  const taken = names(((sv && sv.config) || {})[list]);
  return [(sv && sv.name) || "fdtd", mintName(list, taken)];
}

// 工具栏钮 = 图标 + 可选文字；没有 onClick 的是占位钮。
function tbBtn({ title, icon, text = null, aria = null, cls = "tb-btn tb-add", onClick = null }) {
  const b = el("button", cls, text);
  b.type = "button";
  b.title = title;
  if (aria) b.setAttribute("aria-label", aria);
  b.prepend(previewEl(icon));
  if (onClick) b.addEventListener("click", onClick);
  return b;
}

// 装配功能区的工具栏：加对象钮、Run / Build、VIEW 镜像。
export function buildToolbar() {
  const solverBtns = $("tb-solver-btns");
  if (solverBtns) {
    // add_solver 能省名字：实例名由 SDK 起
    for (const t of ["fdtd", "mode", "rcwa"]) {
      solverBtns.appendChild(tbBtn({
        title: "Declare a " + t + " solver (genie.add_solver(type='" + t + "'))",
        icon: "solver_" + t, text: t,
        onClick: () => fire("genie.add_solver(type='" + t + "')") }));
    }
  }

  // add_mesh 必须带名字（不像 add_solver 能省）：这里自动编号
  const meshBtns = $("tb-mesh-btns");
  if (meshBtns) {
    meshBtns.appendChild(tbBtn({
      title: "Add a named refinement mesh (genie.<fdtd>.add_mesh(name)): box window + per-axis factor or absolute step",
      icon: "mesh", text: "Refinement",
      onClick: () => {
        const [solver, name] = fdtdNamed("mesh");
        fire(`genie.${solver}.add_mesh(${JSON.stringify(name)})`);
      } }));
  }

  const srcBtns = $("tb-src-btns");
  if (srcBtns) {
    for (const [type, label] of [["soft_source", "Soft source"], ["plane_wave", "Plane wave"],
                                 ["gaussian_beam", "Gaussian beam"]]) {
      srcBtns.appendChild(tbBtn({
        title: `Add ${label} (genie.<fdtd>.add_source(name, '${type}'))`,
        icon: type, text: label,
        onClick: () => {
          const [solver, name] = fdtdNamed("source");
          fire(`genie.${solver}.add_source(${JSON.stringify(name)}, '${type}')`);
        } }));
    }
  }

  const monBtns = $("tb-mon-btns");
  if (monBtns) {
    for (const [type, label] of [["time", "Time"], ["freq", "Freq"], ["index", "Index"]]) {
      monBtns.appendChild(tbBtn({
        title: `Add ${label} (genie.<fdtd>.add_monitor(name, '${type}'))`,
        icon: "mon_" + type, text: label,
        onClick: () => {
          const [solver, name] = fdtdNamed("monitor");
          fire(`genie.${solver}.add_monitor(${JSON.stringify(name)}, '${type}')\n`
            + `genie.set(${JSON.stringify(name)}, center=[0.0, 0.0, 0.0], size=[2e-6, 2e-6, 2e-6])`);
        } }));
    }
    monBtns.appendChild(tbBtn({
      title: "Add a modal port. Drive one input mode and measure all ports.",
      icon: "mon_mode", text: "Port",
      onClick: () => {
        const [solver, name] = fdtdNamed("port");
        const addr = JSON.stringify(solver + "." + name);
        fire('genie.' + solver + '.add_port(' + JSON.stringify(name) + ')\n'
          + 'genie.set(' + addr + ', size=[None, None, 0.0], direction="+")');
      } }));
  }

  const matBtns = $("tb-mat-btns");
  if (matBtns) {
    for (const [type, label] of [["const", "Const"], ["lorentz", "Lorentz"]]) {
      matBtns.appendChild(tbBtn({
        title: `Add ${label} (genie.add_material(name, '${type}'))`,
        icon: "mat_" + type, text: label, aria: label,
        onClick: () => fire(`genie.add_material(${JSON.stringify(mintName("mat", names(cfg && cfg.materials), false))}, '${type}')`) }));
    }
    matBtns.appendChild(tbBtn({
      title: "Material library — add to model, import, delete",
      icon: "mat_library", text: "Library", aria: "Library",
      onClick: () => openLibraryDialog() }));
  }

  const geoBtns = $("tb-geo-btns");
  if (geoBtns) {
    // 几何是 model 级集合（不是 solver 子节点）：add_geometry；新对象没有 material（wire
    // 必填）——用户在卡里选，模型未提交前不 422
    for (const [type, label] of [["box", "Box"], ["sphere", "Sphere"], ["cylinder", "Cylinder"],
                                 ["ngon_z", "N-gon"], ["ellipse_z", "Ellipse"], ["ring_z", "Ring"],
                                 ["polygon_z", "Polygon"]]) {
      geoBtns.appendChild(tbBtn({
        title: `Add ${label} (genie.<fdtd>.add_${type}(name))`, icon: type, aria: label,
        onClick: () => fire(`genie.add_geometry(name=${
          JSON.stringify(mintName(type, names(cfg && cfg.geometry)))}, type='${type}')`) }));
    }
    const pickStructure = (name, left) => {
      const idx = ((cfg && cfg.structures) || [])
        .findIndex((r) => r.name === name);
      if (idx >= 0) { selectObj("structure", idx); return; }
      if (left > 0) setTimeout(() => pickStructure(name, left - 1), 250);
    };
    const addStructure = (library) => {
      const name = library || mintName("structure", names(cfg && cfg.structures));
      const call = library
        ? "genie.add_structure(library=" + JSON.stringify(library) + ")"
        : "genie.add_structure(" + JSON.stringify(name) + ")";
      exec(call, { echo: true })
        .then(() => pickStructure(name, 8)).catch(() => {});
    };
    const closeMenu = () => {
      const m = document.querySelector(".tb-menu");
      if (m) m.remove();
      document.removeEventListener("click", closeMenu);
      document.removeEventListener("keydown", onKey);
    };
    const onKey = (e) => { if (e.key === "Escape") closeMenu(); };
    const openMenu = () => {
      closeMenu();
      const lib = (cfg && cfg.structure_library) || [];
      const menu = document.createElement("div");
      menu.className = "tb-menu";
      menu.setAttribute("role", "menu");
      const item = (label, sub, onClick) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "tb-menu-item";
        b.setAttribute("role", "menuitem");
        b.appendChild(document.createTextNode(label));
        if (sub) {
          const s = document.createElement("span");
          s.className = "tb-menu-sub";
          s.textContent = sub;
          b.appendChild(s);
        }
        b.addEventListener("click", (e) => {
          e.stopPropagation();
          closeMenu();
          onClick();
        });
        menu.appendChild(b);
      };
      item("Blank structure", "", () => addStructure(null));
      for (const rec of lib) {
        item(rec.name || "?", rec.description || "",
          () => addStructure(rec.name));
      }
      const r = stBtn.getBoundingClientRect();
      menu.style.left = Math.max(8, r.left) + "px";
      menu.style.top = (r.bottom + 4) + "px";
      document.body.appendChild(menu);
      setTimeout(() => {
        document.addEventListener("click", closeMenu);
        document.addEventListener("keydown", onKey);
      }, 0);
    };
    const stBtn = tbBtn({
      title: "New parameterized structure group (genie.add_structure): blank, or from the bundled library",
      icon: "structure", aria: "Structure group",
      onClick: (e) => { e.stopPropagation(); openMenu(); } });
    geoBtns.appendChild(stBtn);
  }

  const fdtdRun = $("tb-fdtd-run-btns");
  if (fdtdRun) {
    const run = el("button", "run-btn");
    run.id = "submit";
    const label = el("span", null, "Run");
    label.id = "submit-label";
    run.append(previewEl("play"), label);
    run.addEventListener("click", () => {
      if (resultMode) requestEdit();     /* 结果态 = Edit：告诉 host 退出，显示随投影 */
      else runModel();                   /* 编辑态 = 提交当前 fdtd 模型 */
    });
    fdtdRun.appendChild(run);
    fdtdRun.appendChild(tbBtn({
      title: "Dry build (genie.build_fdtd()): grid/steps report, no submission",
      icon: "build", text: "Build", onClick: () => runBuild() }));
    runBtnRefresh();
  }

  const modeRun = $("tb-mode-run-btns");
  if (modeRun) {
    modeRun.appendChild(tbBtn({
      title: "Run the mode solver (genie.run_mode(); multiple instances: name them in the script)",
      icon: "play", text: "Run", cls: "run-btn", onClick: () => runMode() }));
  }

  const rcwaRun = $("tb-rcwa-run-btns");
  if (rcwaRun) {
    rcwaRun.appendChild(tbBtn({
      title: RCWA_RUN_TITLE,
      icon: "play", text: "Run", cls: "run-btn",
      onClick: () => {
        if (resultMode) return requestEdit();
        const rcwa = (cfg?.solvers || []).filter((s) => s.kind === "rcwa");
        const solver = rcwa.length === 1 ? rcwa[0]
          : inspectorSel.kind === "rcwa" && rcwa.find((s) => s.id === inspectorSel.i);
        if (solver) runRcwa(solver.name);
        else toast("Select an RCWA solver in Physics first.");
      } }));
  }

  const studyBtns = $("tb-study-btns");
  if (studyBtns) {
    studyBtns.appendChild(tbBtn({
      title: "New post-processing recipe (genie.add_analysis(name)): read-only consumer of monitor results",
      icon: "analysis", text: "Analysis",
      onClick: () => fire(`genie.add_analysis(${
        JSON.stringify(mintName("analysis", names(cfg && cfg.analysis)))})`) }));
    studyBtns.appendChild(tbBtn({
      title: "New parameter sweep (genie.add_sweep(name)): axes and values "
        + "are edited in the Sweep page",
      icon: "sweep", text: "Sweep",
      onClick: () => fire(`genie.add_sweep(${
        JSON.stringify(mintName("sweep", new Set(Object.keys((cfg && cfg.sweeps) || {}))))})`) }));
    studyBtns.appendChild(tbBtn({
      title: "PSO optimiser lands with L-24 (genie.add_param_optimization)",
      icon: "pso", text: "PSO" })).disabled = true;
  }

  const viewBtns = $("tb-view-btns");
  if (viewBtns) {
    for (const [src, icon, label] of VIEW_MIRROR) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "tb-btn view-mirror-btn";
      b.id = "view-" + src;
      b.dataset.preview = icon;
      b.title = label;
      b.setAttribute("aria-label", label);
      b.addEventListener("click", () => {
        const orig = $(src);
        if (!orig) return;
        orig.click();
        setTimeout(syncViewMirror, 0);
      });
      viewBtns.appendChild(b);
    }
    syncViewMirror();
  }
  pruneEmptyGroups();
}

// 空组不占位：组里没有按钮就不画组名。
export function pruneEmptyGroups() {
  document.querySelectorAll("#workspace-bar .tb-box").forEach((b) => {
    const btns = b.querySelector(".tb-box-btns");
    b.classList.toggle("is-empty", !btns || !btns.children.length);
  });
}

// VIEW 镜像状态同步：真身的 aria-pressed 是唯一真源，镜像只读它。
export function syncViewMirror() {
  for (const [src] of VIEW_MIRROR) {
    const a = $(src), b = $("view-" + src);
    if (!a || !b) continue;
    const p = a.getAttribute("aria-pressed");
    if (p !== null) b.setAttribute("aria-pressed", p);
  }
}

const RCWA_RUN_TITLE = "Run the selected RCWA solver on CPU";

export function runBtnRefresh() {
  const l = $("submit-label");
  if (l) l.textContent = resultMode ? "Edit" : "Run";
  const b = $("submit");
  if (b) b.title = resultMode
    ? "Switch to edit mode — unlock the form and adjust (no submit)"
    : "Submit the current fdtd model (genie.run_fdtd(); progress in the terminal)";
  const img = b && b.querySelector("img.pv-img");
  const want = resultMode ? "switch_back" : "play";
  if (img && ICON_SRC[want] && img.getAttribute("src") !== ICON_SRC[want]) {
    img.src = ICON_SRC[want];
  }
  const rcwa = $("tb-rcwa-run-btns")?.querySelector("button");
  if (rcwa) {
    rcwa.title = resultMode ? "Switch to edit mode" : RCWA_RUN_TITLE;
    rcwa.replaceChildren(previewEl(want), resultMode ? "Edit" : "Run");
  }
  const rb = $("run-py");
  if (rb) {
    if (resultMode) {
      if (!rb._runIcon && rb.firstElementChild) {
        rb._runIcon = rb.firstElementChild.cloneNode(true);
      }
      rb.title = "Switch to edit mode — return to the setting";
      rb.setAttribute("aria-label", "Switch to edit");
      if (!rb.querySelector("img.pv-img")) {
        rb.replaceChildren(previewEl("switch_back"));
      }
    } else {
      rb.title = "Run — executes in the Terminal session";
      rb.setAttribute("aria-label", "Run script");
      if (rb._runIcon && rb.querySelector("img.pv-img")) {
        rb.replaceChildren(rb._runIcon.cloneNode(true));
      }
    }
  }
}
