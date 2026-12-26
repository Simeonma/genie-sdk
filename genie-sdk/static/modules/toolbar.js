import { bindMenu } from "../views/menu.js";
import { $, el, mintName, py } from "./util.js";
import { runAfterEdits, submitEdit } from "../core/ring.js";
import { ICON_SRC, previewEl } from "../views/previews.js";
import { NAMED_SOLVERS, TIME_SOLVERS, cfg, objectsOf, selection, timeSolver, toast } from "./state.js";
import { requestEdit, resultMode } from "./result.js";
import { runBuild, runEigen, runMode, runModel, runRcwa } from "./term.js";
import { selectObj } from "./inspector.js";
import { openLibraryDialog } from "../views/material.js";
import { Dock } from "./dock.js";

// 添加成功才定位。请求的返回值只是编号，等本次操作的完成事件和真实快照。
async function createObject(kind, code, onError = (msg) => toast(msg, "err")) {
  const before = new Set(objectsOf(cfg, kind).map((o) => o.id ?? o.name));
  const active = selection;
  try {
    await submitEdit(code, { echo: true });
  } catch (err) {
    onError(err.message);
    return false;
  }
  if (selection === active) {
    const list = objectsOf(cfg, kind);
    const index = list.findIndex((o) => !before.has(o.id ?? o.name));
    if (index >= 0) {
      const i = kind === "domain" || NAMED_SOLVERS.includes(kind) ? list[index].id : index;
      selectObj(kind, i, true);
    }
  }
  return true;
}

const solvers = {
  fdtd: "Time-domain fields and monitor spectra",
  dgtd: "High-order time-domain fields on hex or tetrahedral meshes",
  mode: "Waveguide modes and effective indices",
  rcwa: "Reflection and diffraction in periodic layers",
  eigen: "Resonant modes and Q factors along a k path",
};

function addSolver(kind) {
  const single = kind === "fdtd" && objectsOf(cfg, "domain").find((sv) => sv.kind === kind);
  if (single) return selectObj("domain", single.id, true);
  return createObject(TIME_SOLVERS.includes(kind) ? "domain" : kind, "genie.add_solver(type='" + kind + "')");
}

// A single set of controls follows the active time-domain tab.
export function activateTimeRibbon(kind) {
  if (!TIME_SOLVERS.includes(kind)) return;
  const page = $("page-" + kind);
  const old = $("tb-run-box")?.parentElement;
  if (old && old !== page) page.append(...Array.from(old.children));
  const sv = objectsOf(cfg, "domain").find((s) => s.kind === kind);
  if (sv && timeSolver()?.kind !== kind) selectObj("domain", sv.id);
  syncSolverTargets();
}

// 首屏入口与功能区调用同一条命令。已有模型不插入引导行。
export function modelStart() {
  const host = el("section", "model-start");
  if (!cfg) return host;
  if (cfg.solvers?.length) {
    host.append(el("h2", null, "Object settings"),
      el("p", null, "Select an object in the tree to inspect its settings."));
    return host;
  }
  const empty = !cfg.materials?.length && !cfg.geometry?.length && !cfg.structures?.length;
  host.append(el("h2", null, empty ? "Start a model" : "Choose a solver"),
    el("p", null, "Add a solver here or build your geometry in Design."));
  const choices = el("div", "solver-list");
  for (const [kind, description] of Object.entries(solvers)) {
    const btn = tbBtn({ title: "Add " + kind.toUpperCase(), icon: "solver_" + kind,
      cls: "solver-choice", onClick: () => addSolver(kind) });
    const text = el("span", "solver-description");
    text.append(el("strong", null, kind.toUpperCase()), el("span", null, description));
    btn.appendChild(text);
    btn.dataset.startSolver = kind;
    choices.appendChild(btn);
  }
  host.appendChild(choices);
  if (empty) {
    const open = el("button", "open-project", "Open a model…");
    open.type = "button";
    open.appendChild(el("kbd", null, "Ctrl+O"));
    open.addEventListener("click", () => $("file-open-btn").click());
    host.appendChild(open);
  }
  return host;
}

// 一组对象已占的名字（自动编号的「已占」集合）。
const names = (list) => new Set((list || []).map((x) => x.name));

// The four object families share one address space inside their solver.
function addToTimeSolver(kind, command) {
  return () => {
    const sv = timeSolver();
    if (!sv) return;
    const taken = names(["mesh", "source", "monitor", "port"].flatMap((key) => sv.config?.[key] || []));
    return createObject(kind, command(sv.name, mintName(kind, taken)));
  };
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
    for (const t of Object.keys(solvers)) {
      const btn = tbBtn({ title: "Add " + t.toUpperCase() + " solver", icon: "solver_" + t,
        text: t, onClick: () => addSolver(t) });
      btn.dataset.solver = t;
      solverBtns.appendChild(btn);
    }
  }

  // add_mesh 必须带名字（不像 add_solver 能省）：这里自动编号
  const meshBtns = $("tb-mesh-btns");
  if (meshBtns) {
    meshBtns.appendChild(tbBtn({
      title: "Add a named refinement mesh (genie.<solver>.add_mesh(name)): box window + per-axis factor or absolute step",
      icon: "mesh", text: "Refinement",
      onClick: addToTimeSolver("mesh", (solver, name) =>
        `genie.${solver}.add_mesh(${py(name)})`) }));
  }

  const srcBtns = $("tb-src-btns");
  if (srcBtns) {
    for (const [type, label] of [["soft_source", "Soft source"], ["plane_wave", "Plane wave"],
                                 ["gaussian_beam", "Gaussian beam"]]) {
      srcBtns.appendChild(tbBtn({
        title: `Add ${label} (genie.<solver>.add_source(name, '${type}'))`,
        icon: type, text: label,
        onClick: addToTimeSolver("source", (solver, name) =>
          `genie.${solver}.add_source(${py(name)}, '${type}')`) }));
    }
  }

  const monBtns = $("tb-mon-btns");
  if (monBtns) {
    for (const [type, label] of [["time", "Time"], ["freq", "Freq"], ["index", "Index"]]) {
      monBtns.appendChild(tbBtn({
        title: `Add ${label} (genie.<solver>.add_monitor(name, '${type}'))`,
        icon: "mon_" + type, text: label,
        onClick: addToTimeSolver("monitor", (solver, name) =>
          `genie.${solver}.add_monitor(${py(name)}, '${type}')\n`
          + `genie.set(${py(solver + "." + name)}, center=[0.0, 0.0, 0.0], size=[2e-6, 2e-6, 2e-6])`) }));
    }
    monBtns.appendChild(tbBtn({
      title: "Add a modal port. Drive one input mode and measure all ports.",
      icon: "mon_mode", text: "Port",
      onClick: addToTimeSolver("port", (solver, name) =>
        `genie.${solver}.add_port(${py(name)})\n`
        + `genie.set(${py(solver + "." + name)}, size=[None, None, 0.0], direction="+")`) }));
  }

  const matBtns = $("tb-mat-btns");
  if (matBtns) {
    for (const [type, label] of [["const", "Const"], ["lorentz", "Lorentz"]]) {
      matBtns.appendChild(tbBtn({
        title: `Add ${label} (genie.add_material(name, '${type}'))`,
        icon: "mat_" + type, text: label, aria: label,
        onClick: () => createObject("materials", `genie.add_material(${JSON.stringify(mintName("mat", names(cfg && cfg.materials), false))}, '${type}')`) }));
    }
    matBtns.appendChild(tbBtn({
      title: "Material library — add to model, import, delete",
      icon: "mat_library", text: "Library", aria: "Library",
      onClick: () => openLibraryDialog((code, report) => createObject("materials", code, report)) }));
  }

  const geoBtns = $("tb-geo-btns");
  if (geoBtns) {
    // 几何是 model 级集合（不是 solver 子节点）：add_geometry；新对象没有 material（wire
    // 必填）——用户在卡里选，模型未提交前不 422
    for (const [type, label] of [["box", "Box"], ["sphere", "Sphere"], ["cylinder", "Cylinder"],
                                 ["ngon_z", "N-gon"], ["ellipse_z", "Ellipse"], ["ring_z", "Ring"],
                                 ["polygon_z", "Polygon"]]) {
      geoBtns.appendChild(tbBtn({
        title: `Add ${label}`, icon: type, aria: label,
        onClick: () => createObject("geometry", `genie.add_geometry(name=${
          JSON.stringify(mintName(type, names(cfg && cfg.geometry)))}, type='${type}')`) }));
    }
    const addStructure = (library) => {
      const name = library || mintName("structure", names(cfg && cfg.structures));
      const call = library
        ? "genie.add_structure(library=" + JSON.stringify(library) + ")"
        : "genie.add_structure(" + JSON.stringify(name) + ")";
      createObject("structure", call);
    };
    const stBtn = tbBtn({
      title: "Create a blank structure group or choose one from the library",
      icon: "structure", aria: "Structure group" });
    bindMenu(stBtn, "structure-menu", () => [
      { label: "Blank structure", pick: () => addStructure(null) },
      ...(cfg?.structure_library || []).map((rec) => ({
        label: rec.name, detail: rec.description, pick: () => addStructure(rec.name),
      })),
    ]);
    geoBtns.appendChild(stBtn);
  }

  const fdtdRun = $("tb-fdtd-run-btns");
  if (fdtdRun) {
    const target = el("select", "solver-target");
    target.setAttribute("aria-label", "Time-domain solver");
    target.addEventListener("change", () => selectObj("domain", Number(target.value), true));
    fdtdRun.appendChild(target);
    const run = el("button", "run-btn");
    run.id = "submit";
    const label = el("span", null, "Run");
    label.id = "submit-label";
    run.append(previewEl("play"), label);
    run.addEventListener("click", () => {
      if (resultMode) requestEdit();     /* 结果态 = Edit：告诉 host 退出，显示随投影 */
      else runModel();                   /* 编辑态 = 提交当前时域模型 */
    });
    fdtdRun.appendChild(run);
    fdtdRun.appendChild(tbBtn({
      title: "Build the selected mesh and report the time step and GPU memory",
      icon: "build", text: "Build", onClick: () => runBuild() }));
    runBtnRefresh();
  }

  for (const [kind, run] of [["mode", runMode], ["rcwa", runRcwa], ["eigen", runEigen]]) {
    const bar = $("tb-" + kind + "-run-btns");
    if (!bar) continue;
    const target = el("select", "solver-target");
    target.setAttribute("aria-label", kind.toUpperCase() + " solver");
    target.addEventListener("change", () => {
      if (target.value) selectObj(kind, Number(target.value), true);
    });
    bar.append(target, tbBtn({
      title: "Run the selected " + kind.toUpperCase() + " solver",
      icon: "play", text: "Run", cls: "run-btn",
      onClick: () => {
        if (resultMode) return requestEdit();
        const solver = cfg?.solvers?.find((s) => s.kind === kind && String(s.id) === target.value);
        if (solver) run(solver.name);
        else {
          target.focus();
          toast("Choose a " + kind.toUpperCase() + " solver first.");
        }
      } }));
  }

  const studyBtns = $("tb-study-btns");
  if (studyBtns) {
    studyBtns.appendChild(tbBtn({
      title: "New post-processing recipe (genie.add_analysis(name)): read-only consumer of monitor results",
      icon: "analysis", text: "Analysis",
      onClick: () => createObject("analysis", `genie.add_analysis(${
        JSON.stringify(mintName("analysis", names(cfg && cfg.analysis)))})`) }));
    studyBtns.appendChild(tbBtn({
      title: "New parameter sweep (genie.add_sweep(name)): axes and values "
        + "are edited in the Sweep page",
      icon: "sweep", text: "Sweep",
      onClick: () => runAfterEdits(`genie.add_sweep(${
        JSON.stringify(mintName("sweep", new Set(Object.keys(cfg?.sweeps || {}))))})`,
        { echo: true }).catch((e) => toast(e.message, "err")) }));
  }

  const viewBtns = $("tb-view-btns");
  const tools = $("scene-tools");
  if (viewBtns && tools && !tools.classList.contains("hidden")) {
    const actions = [];
    for (const source of tools.querySelectorAll(".tool-btn")) {
      const b = el("button", "tb-btn view-mirror-btn");
      b.type = "button";
      b.id = "view-" + source.id;
      b.dataset.preview = source.dataset.preview;
      b.addEventListener("click", () => {
        Dock.activatePanel("scene-panel");
        source.click();
      });
      viewBtns.appendChild(b);
      actions.push([source, b]);
    }
    // The scene updates its buttons first, including the wireframe section lock.
    function sync() {
      for (const [source, b] of actions) {
        b.disabled = source.disabled;
        b.title = source.title;
        for (const key of ["aria-label", "aria-pressed", "aria-controls"]) {
          if (source.hasAttribute(key)) b.setAttribute(key, source.getAttribute(key));
        }
      }
    }
    tools.addEventListener("click", sync);
    sync();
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

// 菜单值和树共用求解器 ID。多实例未选时留空，不替用户猜运行目标。
export function syncSolverTargets() {
  const fdtd = document.querySelector('#tb-solver-btns [data-solver="fdtd"]');
  const timed = objectsOf(cfg, "domain");
  if (fdtd) fdtd.title = timed.some((sv) => sv.kind === "fdtd") ? "Show FDTD settings" : "Add FDTD solver";
  const select = $("tb-fdtd-run-btns")?.querySelector(".solver-target");
  const current = timeSolver();
  if (select) {
    const list = timed.filter((s) => s.kind === current?.kind);
    select.replaceChildren(...list.map((s) => new Option(s.name, s.id)));
    select.value = String(current?.id ?? "");
    select.hidden = list.length <= 1;
  }
  for (const kind of NAMED_SOLVERS) {
    const target = $("tb-" + kind + "-run-btns")?.querySelector(".solver-target");
    if (!target) continue;
    const list = (cfg?.solvers || []).filter((s) => s.kind === kind);
    const chosen = list.length === 1 ? list[0]
      : selection.kind === kind && list.find((s) => s.id === selection.i);
    const options = list.map((s) => new Option(s.name, s.id));
    if (!chosen) options.unshift(new Option("Choose solver…", ""));
    target.replaceChildren(...options);
    target.value = chosen ? String(chosen.id) : "";
    target.title = chosen?.name || "Choose a solver to run";
  }
}

export function runBtnRefresh() {
  const l = $("submit-label");
  if (l) l.textContent = resultMode ? "Edit" : "Run";
  const b = $("submit");
  if (b) b.title = resultMode
    ? "Switch to edit mode — unlock the form and adjust (no submit)"
    : "Run the selected time-domain solver";
  const img = b && b.querySelector("img.pv-img");
  const want = resultMode ? "switch_back" : "play";
  if (img && ICON_SRC[want] && img.getAttribute("src") !== ICON_SRC[want]) {
    img.src = ICON_SRC[want];
  }
  for (const kind of NAMED_SOLVERS) {
    const run = $("tb-" + kind + "-run-btns")?.querySelector("button");
    if (!run) continue;
    run.title = resultMode ? "Switch to edit mode" : "Run the selected " + kind.toUpperCase() + " solver";
    const label = resultMode ? "Edit" : "Run";
    if (run.textContent !== label) run.replaceChildren(previewEl(want), label);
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
