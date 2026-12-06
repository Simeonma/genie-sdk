import { $ } from "./util.js";
import { exec } from "../core/bus.js";
import { ICON_SRC, previewEl } from "../views/previews.js";
import { cfg } from "./state.js";
import { requestEdit, resultMode } from "./result.js";
import { runBuild, runMode, runModel } from "./term.js";
import { selectObj } from "./inspector.js";
import { openLibraryDialog } from "../views/material.js";
/* modules/toolbar.js — 工具条（M1 重接：按钮 → exec → 公开动词）
 *
 * 本批接回（Q44 白名单：add_solver / run_fdtd / build_fdtd / run_mode）：
 * - DESIGN ▸ Solver：fdtd / mode 声明按钮（genie.add_solver，省 name）
 * - FDTD ▸ Simulation：Run（run_fdtd）+ Build（build_fdtd 预演）
 * - MODE ▸ Simulation：Run（run_mode 缺省实例）
 * 加对象组（材料/几何/源/监视器/分析）仍随 M3-M7 逐模块重接。
 * 页签显隐由 term.js syncSolverTabs 按 cfg.solvers 投影。 */
"use strict";

export function buildToolbar() {
  /* DESIGN ▸ Solver：声明按钮（站长拍 2026-11-24：没有缺省求解器）。 */
  const solverBtns = $("tb-solver-btns");
  if (solverBtns) {
    for (const t of ["fdtd", "mode"]) {
      const b = document.createElement("button");
      b.className = "tb-btn tb-add";
      b.type = "button";
      b.title = "Declare a " + t + " solver (genie.add_solver(type='" + t + "'))";
      b.appendChild(previewEl("solver_" + t));
      b.appendChild(document.createTextNode(t));
      b.addEventListener("click", () => {
        /* 声明 = 只建包络；默认值是 payload/view 边界的纯函数（L-62），
         * GUI 不写种子。 */
        exec("genie.add_solver(type='" + t + "')",
          { echo: true }).catch(() => {});
      });
      solverBtns.appendChild(b);
    }
  }

  /* FDTD ▸ Mesh：带名加密区（genie.<fdtd>.add_mesh(name)）；名字自动编号，
   * 因为 add_mesh 必须带名字（不像 add_solver 能省略）。 */
  const meshBtns = $("tb-mesh-btns");
  if (meshBtns) {
    const b = document.createElement("button");
    b.className = "tb-btn tb-add";
    b.type = "button";
    b.title = "Add a named refinement mesh (genie.<fdtd>.add_mesh(name)): box window + per-axis factor or absolute step";
    b.appendChild(previewEl("mesh"));
    b.appendChild(document.createTextNode("Refinement"));
    b.addEventListener("click", () => {
      const sv = ((cfg && cfg.solvers) || []).find((x) => x.kind === "fdtd");
      const solver = (sv && sv.name) || "fdtd";
      const taken = new Set((((sv && sv.config) || {}).mesh || [])
        .map((m) => m.name));
      let name = "mesh", i = 1;
      while (taken.has(name)) { i += 1; name = "mesh_" + i; }
      exec("genie." + solver + ".add_mesh(" + JSON.stringify(name) + ")",
        { echo: true }).catch(() => {});
    });
    meshBtns.appendChild(b);
  }

  /* FDTD ▸ Sources：soft source（偶极子式点源）+ plane wave（平面波）。
   * 名字自动编号；声明只建对象，默认值由 payload/view 的 resolver 给（L-62）。 */
  const srcBtns = $("tb-src-btns");
  if (srcBtns) {
    const mkSourceBtn = (type, label, prefix) => {
      const b = document.createElement("button");
      b.className = "tb-btn tb-add";
      b.type = "button";
      b.title = `Add ${label} (genie.<fdtd>.add_source(name, '${type}'))`;
      b.appendChild(previewEl(type));
      b.appendChild(document.createTextNode(label));
      b.addEventListener("click", () => {
        const sv = ((cfg && cfg.solvers) || []).find((x) => x.kind === "fdtd");
        const solver = (sv && sv.name) || "fdtd";
        const taken = new Set((((sv && sv.config) || {}).source || [])
          .map((x) => x.name));
        let name = prefix, i = 1;
        while (taken.has(name)) { i += 1; name = prefix + "_" + i; }
        exec("genie." + solver + ".add_source(" + JSON.stringify(name)
          + ", '" + type + "')", { echo: true }).catch(() => {});
      });
      return b;
    };
    srcBtns.appendChild(mkSourceBtn("soft_source", "Soft source", "source"));
    srcBtns.appendChild(mkSourceBtn("plane_wave", "Plane wave", "source"));
    srcBtns.appendChild(mkSourceBtn("gaussian_beam", "Gaussian beam", "source"));
    /* mode source 暂下架（L-65）：direction/横截面窗口的能力面待 kernel
     * 改动后重定，卡先不给入口——wire 字段仍在，脚本可建。 */
  }

  /* FDTD ▸ Monitors：time / freq / index 三型（genie.<fdtd>.add_monitor）。
   * 名字自动编号（source/mesh 同款）；声明只建对象，新 freq monitor
   * 默认入 global_monitor 名单、频谱缺省由 resolver 给（L-62）。 */
  const monBtns = $("tb-mon-btns");
  if (monBtns) {
    const mkMonBtn = (type, label, prefix) => {
      const b = document.createElement("button");
      b.className = "tb-btn tb-add";
      b.type = "button";
      b.title = `Add ${label} (genie.<fdtd>.add_monitor(name, '${type}'))`;
      b.appendChild(previewEl("mon_" + type));
      b.appendChild(document.createTextNode(label));
      b.addEventListener("click", () => {
        const sv = ((cfg && cfg.solvers) || []).find((x) => x.kind === "fdtd");
        const solver = (sv && sv.name) || "fdtd";
        const taken = new Set((((sv && sv.config) || {}).monitor || [])
          .map((x) => x.name));
        let name = prefix, i = 1;
        while (taken.has(name)) { i += 1; name = prefix + "_" + i; }
        /* 新建即写默认域（2026-11-28 站长拍）：center 原点 + size 三轴
         * 2 µm（3D 体监视器起点；维度/方向切换后非活动轴归 0）。 */
        exec("genie." + solver + ".add_monitor(" + JSON.stringify(name)
          + ", '" + type + "')\n"
          + "genie.set(" + JSON.stringify(name)
          + ", center=[0.0, 0.0, 0.0], size=[2e-6, 2e-6, 2e-6])",
          { echo: true }).catch(() => {});
      });
      return b;
    };
    monBtns.appendChild(mkMonBtn("time", "Time", "monitor"));
    monBtns.appendChild(mkMonBtn("freq", "Freq", "monitor"));
    monBtns.appendChild(mkMonBtn("index", "Index", "monitor"));
  }

  /* FDTD ▸ Simulation：Run（主 CTA，两态）+ Build（预演，伴生钮）。 */
  /* DESIGN ▸ Materials：两种真类型（const / drude-lorentz）。库材料
   * （from library）下一批接（L-38）。名字自动编号 mat_N。 */
  const matBtns = $("tb-mat-btns");
  if (matBtns) {
    const mkMatBtn = (type, label) => {
      const b = document.createElement("button");
      b.className = "tb-btn tb-add";
      b.type = "button";
      b.title = `Add ${label} (genie.add_material(name, '${type}'))`;
      b.setAttribute("aria-label", label);
      b.appendChild(previewEl("mat_" + type));
      b.appendChild(document.createTextNode(label));
      b.addEventListener("click", () => {
        const taken = new Set(((cfg && cfg.materials) || [])
          .map((x) => x.name));
        let n = 1, name = "mat_" + n;
        while (taken.has(name)) { n += 1; name = "mat_" + n; }
        exec("genie.add_material(" + JSON.stringify(name) + ", '" + type
          + "')", { echo: true }).catch(() => {});
      });
      return b;
    };
    matBtns.appendChild(mkMatBtn("const", "Const"));
    matBtns.appendChild(mkMatBtn("lorentz", "Lorentz"));

    /* 材料库（Q72）：一个 Library 入口——选材入模、导入、删除都在
     * 同一个弹窗里（views/material.js）。图标 = 设计里那枚 mat_library
     * （三本书脊，Q45 图标体系；PNG 素材未画，走内联 SVG）。 */
    const libBtn = document.createElement("button");
    libBtn.className = "tb-btn tb-add";
    libBtn.type = "button";
    libBtn.title = "Material library — add to model, import, delete";
    libBtn.setAttribute("aria-label", "Library");
    libBtn.appendChild(previewEl("mat_library"));
    libBtn.appendChild(document.createTextNode("Library"));
    libBtn.addEventListener("click", () => openLibraryDialog());
    matBtns.appendChild(libBtn);
  }

  /* DESIGN ▸ Structures：七型 primitive（genie.<fdtd>.add_<type>(name)）。
   * 名字自动编号（source/monitor/mesh 同款）；新建对象无 material（wire
   * 必填）——用户在卡里选，模型未提交前不 422。 */
  const geoBtns = $("tb-geo-btns");
  if (geoBtns) {
    const mkGeoBtn = (type, label) => {
      const b = document.createElement("button");
      b.className = "tb-btn tb-add";
      b.type = "button";
      b.title = `Add ${label} (genie.<fdtd>.add_${type}(name))`;
      b.setAttribute("aria-label", label);
      /* 七型同组：图标式（不带文字）——带字会撑爆按钮条，Sphere 盖住
       * Box（2026-11-28 实测）；title/aria 给全名。 */
      b.appendChild(previewEl(type));
      b.addEventListener("click", () => {
        const taken = new Set(((cfg && cfg.geometry) || []).map((x) => x.name));
        let name = type, i = 1;
        while (taken.has(name)) { i += 1; name = type + "_" + i; }
        /* 几何是 model 级集合（不是 solver 子节点）：genie.add_geometry */
        exec("genie.add_geometry(name=" + JSON.stringify(name)
          + ", type='" + type + "')", { echo: true }).catch(() => {});
      });
      return b;
    };
    geoBtns.appendChild(mkGeoBtn("box", "Box"));
    geoBtns.appendChild(mkGeoBtn("sphere", "Sphere"));
    geoBtns.appendChild(mkGeoBtn("cylinder", "Cylinder"));
    geoBtns.appendChild(mkGeoBtn("ngon_z", "N-gon"));
    geoBtns.appendChild(mkGeoBtn("ellipse_z", "Ellipse"));
    geoBtns.appendChild(mkGeoBtn("ring_z", "Ring"));
    geoBtns.appendChild(mkGeoBtn("polygon_z", "Polygon"));
    /* Q12 参数化结构组：新建 = 菜单（Blank + 随包结构库条目，
     * resources/structures/*.py；库名 = 结构名 = 入口函数名）。选中后
     * exec add_structure（库条目走 library=，装齐即 build——带默认值
     * 的参数不算缺输入），再按快照选中进面板。 */
    const stBtn = document.createElement("button");
    stBtn.className = "tb-btn tb-add";
    stBtn.type = "button";
    stBtn.title = "New parameterized structure group "
      + "(genie.add_structure): blank, or from the bundled library";
    stBtn.setAttribute("aria-label", "Structure group");
    stBtn.appendChild(previewEl("structure"));

    const pickStructure = (name, left) => {
      const idx = ((cfg && cfg.structures) || [])
        .findIndex((r) => r.name === name);
      if (idx >= 0) { selectObj("structure", idx); return; }
      if (left > 0) setTimeout(() => pickStructure(name, left - 1), 250);
    };
    const addStructure = (library) => {
      let name = library;
      if (!name) {
        const taken = new Set(((cfg && cfg.structures) || [])
          .map((r) => r.name));
        name = "structure";
        let i = 1;
        while (taken.has(name)) { i += 1; name = "structure_" + i; }
      }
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
    stBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      openMenu();
    });
    geoBtns.appendChild(stBtn);
  }

  const fdtdRun = $("tb-fdtd-run-btns");
  if (fdtdRun) {
    const run = document.createElement("button");
    run.className = "run-btn";
    run.id = "submit";
    /* 白线稿三角（currentColor = .run-btn 的白字色）：play.png 是白底用的
     * 蓝色玻璃渲染件，落在实心蓝钮上糊成一块蓝影（2026-12-03 站长实机）——
     * 主行动钮用素材（play.png 的 ▶▶ 键帽）。 */
    run.appendChild(previewEl("play"));
    const span = document.createElement("span");
    span.id = "submit-label";
    span.textContent = "Run";
    run.appendChild(span);
    run.addEventListener("click", () => {
      if (resultMode) requestEdit();     /* 结果态 = Edit：告诉 host 退出，显示随投影 */
      else runModel();                   /* 编辑态 = 提交当前 fdtd 模型 */
    });
    fdtdRun.appendChild(run);

    const build = document.createElement("button");
    build.className = "tb-btn tb-add";
    build.type = "button";
    build.title = "Dry build (genie.build_fdtd()): grid/steps report, no submission";
    build.appendChild(previewEl("build"));
    build.appendChild(document.createTextNode("Build"));
    build.addEventListener("click", () => runBuild());
    fdtdRun.appendChild(build);
    runBtnRefresh();
  }

  /* MODE ▸ Simulation：Run（genie.run_mode()，缺省实例名 mode）。 */
  const modeRun = $("tb-mode-run-btns");
  if (modeRun) {
    const b = document.createElement("button");
    b.className = "run-btn";
    b.type = "button";
    b.title = "Run the mode solver (genie.run_mode(); multiple instances: name them in the script)";
    b.appendChild(previewEl("play"));
    b.appendChild(document.createTextNode("Run"));
    b.addEventListener("click", () => runMode());
    modeRun.appendChild(b);
  }

  /* STUDY（2026-12-01 站长拍：原 Analysis 框改名，Study 一族一个入口）：
   * Analysis（M7·L-42，新建空配方）+ Sweep（L-37/M2，新建扫参定义）。
   * 名字都在这里按快照 mint（analysis / analysis_2；sweep / sweep_2），
   * 写腿一条 exec——面板只管选/编辑/跑。 */
  const studyBtns = $("tb-study-btns");
  if (studyBtns) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "tb-btn tb-add";
    b.title = "New post-processing recipe (genie.add_analysis(name)): read-only consumer of monitor results";
    b.appendChild(previewEl("analysis"));
    b.appendChild(document.createTextNode("Analysis"));
    b.addEventListener("click", () => {
      const taken = new Set(((cfg && cfg.analysis) || []).map((r) => r.name));
      let name = "analysis", i = 1;
      while (taken.has(name)) { i += 1; name = "analysis_" + i; }
      exec("genie.add_analysis(" + JSON.stringify(name) + ")",
        { echo: true }).catch(() => {});
    });
    studyBtns.appendChild(b);

    const s = document.createElement("button");
    s.type = "button";
    s.className = "tb-btn tb-add";
    s.title = "New parameter sweep (genie.add_sweep(name)): axes and values "
      + "are edited in the Sweep page";
    s.appendChild(previewEl("sweep"));
    s.appendChild(document.createTextNode("Sweep"));
    s.addEventListener("click", () => {
      const taken = new Set(Object.keys((cfg && cfg.sweeps) || {}));
      let name = "sweep", i = 1;
      while (taken.has(name)) { i += 1; name = "sweep_" + i; }
      /* 只建定义（树上长出子树）；点那一行才开卡片 —— 2026-12-01 站长拍 */
      exec("genie.add_sweep(" + JSON.stringify(name) + ")",
        { echo: true }).catch(() => {});
    });
    studyBtns.appendChild(s);

    /* PSO（2026-12-03 站长拍进 Study 工具栏）：动词还没落地（L-24 挂账），
     * 与树里 PSO 占位行同语义——渲染入口但禁用 + title 说明，落地后摘
     * disabled 接 add_param_optimization。 */
    const p = document.createElement("button");
    p.type = "button";
    p.className = "tb-btn tb-add";
    p.disabled = true;
    p.title = "PSO optimiser lands with L-24 (genie.add_param_optimization)";
    p.appendChild(previewEl("pso"));
    p.appendChild(document.createTextNode("PSO"));
    studyBtns.appendChild(p);
  }

  /* VIEW 页的 3D 显示开关镜像：真身仍是 3D 浮条上的 #btn-*。 */  const viewBtns = $("tb-view-btns");
  if (viewBtns) {
    for (const [src, icon, label] of [
      ["btn-fitcam", "view_fit", "复位视角"],
      ["btn-proj", "view_proj", "透视 / 正交"],
      ["btn-sec", "view_section", "剖面切片"],
      ["btn-wire", "view_wire", "结构线框"],
      ["btn-ruler", "view_ruler", "边框坐标"],
      ["btn-xray", "view_xray", "X 光"],
      ["btn-shot", "view_shot", "截图"],
    ]) {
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

/* 空组不占位（2026-11-25）：组的存在由按钮决定——没有按钮就不画组名与
 * 发丝线。M3-M7 把按钮接进 #tb-*-btns 后重跑本函数，组自动出现；不要用
 * display 硬隐藏（组间发丝线靠 :not(.is-empty) 相邻选择器）。 */
export function pruneEmptyGroups() {
  document.querySelectorAll("#workspace-bar .tb-box").forEach((b) => {
    const btns = b.querySelector(".tb-box-btns");
    b.classList.toggle("is-empty", !btns || !btns.children.length);
  });
}

/* VIEW 镜像状态同步：真身的 aria-pressed 是唯一真源，镜像只读它。 */
export function syncViewMirror() {
  for (const id of ["btn-fitcam", "btn-proj", "btn-sec", "btn-wire",
                    "btn-ruler", "btn-xray", "btn-shot"]) {
    const a = $(id), b = $("view-" + id);
    if (!a || !b) continue;
    const p = a.getAttribute("aria-pressed");
    if (p !== null) b.setAttribute("aria-pressed", p);
  }
}

export function runBtnRefresh() {
  const l = $("submit-label");
  if (l) l.textContent = resultMode ? "Edit" : "Run";
  const b = $("submit");
  if (b) b.title = resultMode
    ? "Switch to edit mode — unlock the form and adjust (no submit)"
    : "Submit the current fdtd model (genie.run_fdtd(); progress in the terminal)";
  /* 图标随模式换（2026-12-03）：Run ▶▶ ⇄ Edit ◀。
   * 用的是同一套 3D 素材（play.png / switch_back.png），换的是 <img> 的 src。 */
  const img = b && b.querySelector("img.pv-img");
  const want = resultMode ? "switch_back" : "play";
  if (img && ICON_SRC[want] && img.getAttribute("src") !== ICON_SRC[want]) {
    img.src = ICON_SRC[want];
  }
  /* Q127：脚本头的 Run 同款切换——结果态 = Edit（switch_back），编辑态 = Run
   * 白三角。编辑态图标是 [data-icon] 注入那份，先克隆保存再恢复；白三角只
   * 属于脚本头这一处（Run 主钮的渲染件规则别扩散）。 */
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
