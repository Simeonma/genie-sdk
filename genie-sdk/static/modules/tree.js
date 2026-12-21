import { $, fdtdConfig } from "./util.js";
import { exec } from "../core/bus.js";
import { iconEl } from "../icons.js";
import { selectObj } from "./inspector.js";
import { GEO_TYPE_LABEL, ICON_SRC, PREVIEW_PATHS, previewEl } from "../views/previews.js";
import { matAutoColor } from "../views/scene3d.js";
import { TREE_META, cfg, displayCfg, treeGroupOpen, treePreviewKey, treeSel } from "./state.js";

/* 未命名对象行退回的可读类型名（几何走 previews.js 的 GEO_TYPE_LABEL，
 * 源/监视器走本表——行内只留一个词，见 mkRowEl 的命名注释）。 */
export const KIND_TYPE_LABEL = {
  soft_source: "Dipole", plane_wave: "Plane wave", gaussian_beam: "Gaussian",
  mode: "Mode",
  time: "Time", freq: "Freq", index: "Index",
};

// 箭头槽：叶子与空 folder 没有箭头，但图标列要与 folder 行对齐。
const arrowPad = () => {
  const pad = document.createElement("span");
  pad.className = "tree-arrow-pad";
  pad.setAttribute("aria-hidden", "true");
  return pad;
};

export function renderTree() {
  const root = $("obj-tree");
  if (!root) return;
  root.setAttribute("role", "tree");
  root.setAttribute("aria-label", "Object tree");

  const TREE_VIRTUAL_THRESHOLD = 250;
  const TREE_ROW_H = 28;          /* 虚拟模式行高（CSS 同步钉死，见 style.css） */
  const OVERSCAN = 6;

  const model = [];
  const open = (key) => treeGroupOpen[key] !== false;

  // folder 行：{key, select?}——select 给了则行点击 = 选中进检查器
  const folder = (label, key, depth, iconKey, select) => {
    const sp = { t: "row", depth, label, folder: { key, select }, iconKey };
    model.push(sp);
    return sp;
  };
  const leaf = (kind, i, label, depth, pv, ic) => {
    const sp = { t: "row", depth, kind, i, label, pv, ic };
    model.push(sp);
    return sp;
  };

  folder("Models", "models", 0);
  if (open("models")) {
    leaf("params", null, "Parameters", 1, null, "parameters");
    const matSp = folder(TREE_META.materials[1], "setup", 1, "materials");
    matSp.hasKids = ((cfg && cfg.materials) || []).length > 0;
    if (open("setup")) {
      ((cfg && cfg.materials) || []).forEach((item, i) => {
        const sp = leaf("materials", i, item.name || "?", 2);
        /* 写/删地址族名 = material（单数；materials 只是模型里的数组名） */
        if (item.name) sp.addr = "material." + item.name;
      });
    }
    const geoSp = folder("Structures", "structs", 1, "structure");
    const structures = (cfg && cfg.structures) || [];
    const owned = (item) => !!(item && item.owner);
    geoSp.hasKids = structures.length
      + ((cfg && cfg.geometry) || []).filter((g) => !owned(g)).length > 0;
    if (open("structs")) {
      structures.forEach((rec, i) => {
        const key = "struct:" + (rec.name || i);
        const sp = folder(rec.name || "?", key, 2, "structure",
          "structure");
        sp.folder.i = i;               /* folder() 不收索引——补挂，行点击选中本组 */
        sp.addr = rec.name ? "structure." + rec.name : null;
        // 删除与普通几何同款：点 ✕ 直接删（不弹确认）——structure 是
        const kids = ((cfg && cfg.geometry) || []).filter(
          (g) => g.owner === rec.name);
        sp.hasKids = kids.length > 0;
        if (open(key)) {
          kids.forEach((item) => {
            const gi = ((cfg && cfg.geometry) || []).indexOf(item);
            const fallback = GEO_TYPE_LABEL[item.type] || item.type;
            const leafSp = leaf("geometry", gi, item.name || fallback, 3);
            if (item.name) leafSp.addr = "geometry." + item.name;
          });
        }
      });
      ((cfg && cfg.geometry) || []).forEach((item, i) => {
        if (owned(item)) return;                 /* 产物已缩进在组下 */
        const fallback = GEO_TYPE_LABEL[item.type] || item.type;
        const sp = leaf("geometry", i, item.name || fallback, 2);
        if (item.name) sp.addr = "geometry." + item.name;
      });
    }
  }

  const solvers = (cfg && cfg.solvers) || [];
  folder("Physics", "solvers", 0);
  if (open("solvers")) {
    // 全局 source 设置（2026-11-28 站长拍）：不再单独树节点——
    for (const sv of solvers) {
      if (sv.kind !== "fdtd") {
        const sp = leaf(sv.kind, sv.kind === "rcwa" ? sv.id : null, sv.name, 1, "solver_" + sv.kind);
        sp.addr = sv.name;                 /* 删求解器 = 包络整体消失 */
        sp.delConfirm = `删除 ${sv.name} 求解器？`;
        continue;
      }
      const key = "solver:" + sv.name;
      const svSp = folder(sv.name, key, 1, "solver_fdtd", "domain");
      const conf = sv.config || {};
      svSp.hasKids = (conf.mesh || []).length + (conf.source || []).length
        + (conf.monitor || []).length + (conf.port || []).length > 0;
      svSp.addr = sv.name;
      svSp.delConfirm = `删除 ${sv.name} 求解器（其 domain/source/monitor/port/mesh 一并删除）？`;
      if (!open(key)) continue;
      (conf.mesh || []).forEach((m, i) => {
        const sp = leaf("mesh", i, m.name || `refine ${i + 1}`, 2, "mesh");
        if (m.name) sp.addr = sv.name + "." + m.name;
      });
      (conf.source || []).forEach((item, i) => {
        const fallback = KIND_TYPE_LABEL[item.type] || item.type;
        const sp = leaf("source", i, item.name || fallback, 2);
        if (item.name) sp.addr = sv.name + "." + item.name;
      });
      (conf.port || []).forEach((p, i) => {
        const sp = leaf("port", i, p.name, 2, "mon_mode");
        if (p.name) sp.addr = sv.name + "." + p.name;
      });
      (conf.monitor || []).forEach((item, i) => {
        const fallback = KIND_TYPE_LABEL[item.type] || item.type;
        const sp = leaf("monitor", i, item.name || fallback, 2);
        if (item.name) sp.addr = sv.name + "." + item.name;
      });
    }
  }

  folder("Study", "study", 0);
  if (open("study")) {
    const anaSp = folder(TREE_META.analysis[1], "analysis", 1, "analysis");
    anaSp.hasKids = ((cfg && cfg.analysis) || []).length > 0;
    if (open("analysis")) {
      ((cfg && cfg.analysis) || []).forEach((rec, i) => {
        const sp = leaf("analysis", i, rec.name || "?", 2);
        if (rec.name) sp.addr = "analysis." + rec.name;
      });
    }
    const swSp = folder(TREE_META.sweep[1], "sweeps", 1, TREE_META.sweep[0]);
    const swNames = Object.keys((cfg && cfg.sweeps) || {});
    swSp.hasKids = swNames.length > 0;
    if (open("sweeps")) {
      swNames.forEach((nm, i) => {
        const sp = leaf("sweep", i, nm, 2, "sweep");
        sp.addr = "sweep." + nm;
      });
    }
    const pso = leaf(null, null, "PSO", 1, "pso", null);
    pso.placeholder = "PSO optimiser lands with L-24";
  }

  // 树内改名（2026-11-25 站长拍）：双击名字 → contenteditable；Enter/失焦提交，
  const solverNamed = (kind) => {
    const sv = ((cfg && cfg.solvers) || []).find(
      (s) => (s.kind || "fdtd") === kind);
    return sv ? sv.name : null;
  };
  const renameTarget = (sp) => {
    const at = (list, i) => (((list || [])[i] || {}).name || null);
    if (sp.folder && sp.folder.select === "structure" && sp.folder.i != null) {
      const nm = at(cfg && cfg.structures, sp.folder.i);
      return nm ? { addr: "structure." + nm, name: nm } : null;
    }
    if (sp.folder && sp.folder.select === "domain") {
      return { addr: solverNamed("fdtd"), name: solverNamed("fdtd") };
    }
    if (sp.kind === "mode" || sp.kind === "rcwa") return { addr: sp.label, name: sp.label };
    if (sp.kind === "materials")
      return { addr: "material." + at(cfg.materials, sp.i), name: at(cfg.materials, sp.i) };
    if (sp.kind === "geometry")
      return { addr: "geometry." + at(cfg.geometry, sp.i), name: at(cfg.geometry, sp.i) };
    if (sp.kind === "analysis")
      return { addr: "analysis." + at(cfg.analysis, sp.i), name: at(cfg.analysis, sp.i) };
    if (sp.kind === "sweep") {
      const nm = Object.keys((cfg && cfg.sweeps) || {})[sp.i];
      return nm ? { addr: "sweep." + nm, name: nm } : null;
    }
    if (sp.kind === "source" || sp.kind === "monitor" || sp.kind === "port" || sp.kind === "mesh") {
      const fd = solverNamed("fdtd");
      const name = at(fdtdConfig(cfg)[sp.kind], sp.i);
      return fd && name ? { addr: fd + "." + name, name } : null;
    }
    return null;
  };
  const makeRenameable = (el, target, row) => {
    el.title = "Click to select; click the name again (or double-click) to rename";
    const startEdit = (e) => {
      e.stopPropagation();
      e.preventDefault();
      if (document.body.classList.contains("run-lock")) return;
      const cur = target();
      if (!cur || !cur.name) return;
      el.contentEditable = "true";
      el.focus();
      try {
        const sel = window.getSelection();
        sel.selectAllChildren(el);
      } catch { /* selection unavailable */ }
      let cancelled = false;
      const done = () => {
        el.contentEditable = "false";
        const next = (el.textContent || "").trim();
        if (cancelled || !next || next === cur.name) {
          el.textContent = cur.name;
          return;
        }
        exec("genie.set(" + JSON.stringify(cur.addr) + ", name="
          + JSON.stringify(next) + ")", { echo: false }).catch(() => {
          el.textContent = cur.name;
        });
      };
      el.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter") { ev.preventDefault(); el.blur(); }
        else if (ev.key === "Escape") { ev.preventDefault(); cancelled = true; el.blur(); }
      });
      el.addEventListener("blur", done, { once: true });
    };
    el.addEventListener("dblclick", startEdit);
    el.addEventListener("click", (e) => {
      /* 首次点击是选中（selectObj 会重画树）——只在“已经选中”的行上进入编辑 */
      if (!row.classList.contains("active")) return;
      startEdit(e);
    });
  };

  const mkRowEl = (sp) => {
    const row = document.createElement("div");
    /* 宽松等号：单件叶子的 i 是 undefined，选中态的 i 是 null——二者同义；
     * select-folder（如 fdtd→domain）随其选中目标点亮 */
    const active = sp.folder
      ? (!!sp.folder.select && treeSel.kind === sp.folder.select
        && (sp.folder.i == null || treeSel.i == sp.folder.i))
      : (sp.kind != null && treeSel.kind === sp.kind && treeSel.i == sp.i);
    row.className = "tree-item" + (sp.folder ? " tree-folder" : "")
      + (sp.folder && !sp.iconKey ? " tree-group" : "")
      + (sp.placeholder ? " tree-ph" : "")
      + (active ? " active" : "");
    row.style.setProperty("--d", Math.max(0, (sp.depth || 0) - 1));
    row.tabIndex = 0;
    row.setAttribute("role", sp.folder ? "button" : "treeitem");
    if (sp.folder) {
      const openNow = open(sp.folder.key);
      if (sp.iconKey && sp.hasKids !== false) {
        row.setAttribute("aria-expanded", openNow ? "true" : "false");
        const ar = document.createElement("span");
        ar.className = "tree-arrow" + (openNow ? " open" : "");
        ar.appendChild(iconEl("chev_down"));
        ar.setAttribute("aria-hidden", "true");
        if (sp.folder.select) {
          /* select-folder：箭头自己折叠，别冒泡成行选中 */
          ar.addEventListener("click", (e) => {
            e.stopPropagation();
            treeGroupOpen[sp.folder.key] = !open(sp.folder.key);
            renderTree();
          });
        }
        row.appendChild(ar);
      } else if (!sp.iconKey) {
        row.title = (openNow ? "Collapse" : "Expand") + " " + sp.label;
      } else {
        row.appendChild(arrowPad());    /* 空 folder：箭头不画，槽要留 */
      }
    } else {
      row.appendChild(arrowPad());
      row.setAttribute("aria-selected", active ? "true" : "false");
    }
    row.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); row.click(); }
    });
    const ic = document.createElement("span");
    ic.className = "tree-ic";
    ic.setAttribute("aria-hidden", "true");
    let hasIcon = true;
    // 有素材就出素材（PNG/回退 SVG），没有才退 16px 线稿——一个判据，
    const hasAsset = (k) => !!(ICON_SRC[k] || PREVIEW_PATHS[k]);
    if (sp.folder) {
      const key = sp.iconKey || "";
      if (key && hasAsset(key)) {
        ic.classList.add("tree-pv");
        ic.appendChild(previewEl(key));
      } else if (key) {
        ic.appendChild(iconEl(key));
      } else {
        hasIcon = false;
      }
    } else {
      const key = sp.pv || sp.ic
        || (sp.kind === "analysis" ? "analysis" : treePreviewKey(sp.kind, sp.i));
      if (TREE_META[sp.kind]) ic.classList.add(TREE_META[sp.kind][0]);
      if (hasAsset(key)) {
        ic.classList.add("tree-pv");
        ic.appendChild(previewEl(key));
      } else {
        ic.appendChild(iconEl(key));
      }
    }
    if (hasIcon) row.appendChild(ic);
    const nm = document.createElement("span");
    nm.className = "tree-label";
    nm.textContent = sp.label;
    const rt = renameTarget(sp);
    if (rt && rt.name) makeRenameable(nm, () => renameTarget(sp), row);
    row.appendChild(nm);
    // 材料色标（2026-10-21）：3D 里实体按材料上色，树是"颜色↔材料"对照表。
    if (sp.kind === "materials") {
      const mt = (cfg && cfg.materials || [])[sp.i] || {};
      // 与 3D 同源：显式 color > 自动色（const-eps 明度带，优先求值孪生
      const rmt = (((displayCfg && displayCfg.materials) || [])
        .find((m) => m && m.name === mt.name)) || mt;
      let hex = "#" + matAutoColor(rmt).toString(16).padStart(6, "0");
      if (typeof mt.color === "string" && /^#?[0-9a-fA-F]{6}$/.test(mt.color.trim())) {
        hex = "#" + mt.color.trim().replace(/^#/, "");
      }
      const dot = document.createElement("span");
      dot.className = "tree-swatch";
      dot.style.background = hex;
      dot.title = "Click to pick a display colour (double-click = Auto)";
      dot.setAttribute("aria-hidden", "true");
      const swName = mt.name;
      let swPop = null;
      const setColor = (c) => {
        exec("genie.set(" + JSON.stringify("material." + swName)
          + ", color=" + JSON.stringify(c) + ")").catch(() => {});
      };
      const closeSw = () => {
        if (swPop && swPop.parentNode) swPop.parentNode.removeChild(swPop);
        swPop = null;
      };
      dot.addEventListener("click", (e) => {
        e.stopPropagation();
        closeSw();
        const r = dot.getBoundingClientRect();
        const pop = document.createElement("div");
        pop.className = "swatch-pop";
        pop.style.position = "fixed";
        pop.style.left = Math.max(8, Math.min(r.left - 40,
          window.innerWidth - 200)) + "px";
        pop.style.top = (r.bottom + 6) + "px";
        // 连续色板（Q110/Q111）：色相条（带指示器、可拖动）+ 饱和度×明度
        const hsv2hex = (h, sat, val) => {
          const c = val * sat;
          const x = c * (1 - Math.abs((h / 60) % 2 - 1));
          const m = val - c;
          let r = 0, g = 0, b = 0;
          if (h < 60) { r = c; g = x; }
          else if (h < 120) { r = x; g = c; }
          else if (h < 180) { g = c; b = x; }
          else if (h < 240) { g = x; b = c; }
          else if (h < 300) { r = x; b = c; }
          else { r = c; b = x; }
          const to = (u) => Math.round((u + m) * 255)
            .toString(16).padStart(2, "0");
          return "#" + to(r) + to(g) + to(b);
        };
        let hue = 210;
        let svX = 0.8, svY = 0.2;
        const hueBar = document.createElement("canvas");
        hueBar.className = "swatch-hue";
        hueBar.width = 156;
        hueBar.height = 12;
        const sv = document.createElement("canvas");
        sv.className = "swatch-sv";
        sv.width = 156;
        sv.height = 80;
        const drawHue = () => {
          const g = hueBar.getContext("2d");
          for (let x = 0; x < hueBar.width; x++) {
            g.fillStyle = "hsl(" + (x / hueBar.width * 360) + ",100%,50%)";
            g.fillRect(x, 0, 1, hueBar.height);
          }
          /* 当前色相指示器（让人看出这条可以选/拖）。 */
          const hx = Math.round(hue / 360 * (hueBar.width - 1));
          g.fillStyle = "#fff";
          g.fillRect(hx - 2, 0, 4, hueBar.height);
          g.strokeStyle = "rgba(0,0,0,.5)";
          g.lineWidth = 1;
          g.strokeRect(hx - 2.5, 0.5, 5, hueBar.height - 1);
        };
        const drawSv = () => {
          const g = sv.getContext("2d");
          const img = g.createImageData(sv.width, sv.height);
          for (let y = 0; y < sv.height; y++) {
            for (let x = 0; x < sv.width; x++) {
              const v = hsv2hex(hue, x / sv.width, 1 - y / sv.height);
              const i = (y * sv.width + x) * 4;
              img.data[i] = parseInt(v.slice(1, 3), 16);
              img.data[i + 1] = parseInt(v.slice(3, 5), 16);
              img.data[i + 2] = parseInt(v.slice(5, 7), 16);
              img.data[i + 3] = 255;
            }
          }
          g.putImageData(img, 0, 0);
          const cx = svX * (sv.width - 1);
          const cy = svY * (sv.height - 1);
          g.beginPath();
          g.arc(cx, cy, 4, 0, Math.PI * 2);
          g.strokeStyle = "#fff";
          g.lineWidth = 2;
          g.stroke();
          g.beginPath();
          g.arc(cx, cy, 5, 0, Math.PI * 2);
          g.strokeStyle = "rgba(0,0,0,.5)";
          g.lineWidth = 1;
          g.stroke();
        };
        drawHue();
        drawSv();
        pop.appendChild(hueBar);
        pop.appendChild(sv);
        const applySv = (e) => {
          const r = sv.getBoundingClientRect();
          svX = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
          svY = Math.min(1, Math.max(0, (e.clientY - r.top) / r.height));
          drawSv();
          const v = hsv2hex(hue, svX, 1 - svY);
          hexIn.value = v;
          return v;
        };
        let dragging = false;
        sv.addEventListener("pointerdown", (e) => {
          dragging = true;
          sv.setPointerCapture(e.pointerId);
          applySv(e);
        });
        sv.addEventListener("pointermove", (e) => {
          if (dragging) applySv(e);
        });
        sv.addEventListener("pointerup", (e) => {
          if (!dragging) return;
          dragging = false;
          setColor(applySv(e));
          closeSw();
        });
        const hueAt = (e) => {
          const r = hueBar.getBoundingClientRect();
          hue = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)) * 360;
          drawHue();
          drawSv();
          hexIn.value = hsv2hex(hue, svX, 1 - svY);
        };
        hueBar.addEventListener("pointerdown", (e) => {
          hueAt(e);
          hueBar.setPointerCapture(e.pointerId);
        });
        hueBar.addEventListener("pointermove", (e) => {
          if (e.buttons) hueAt(e);
        });
        const acts = document.createElement("div");
        acts.className = "swatch-actions";
        const auto = document.createElement("button");
        auto.type = "button";
        auto.className = "mini";
        auto.textContent = "Auto";
        auto.title = "Back to the automatic colour";
        auto.addEventListener("click", () => {
          exec("genie.set(" + JSON.stringify("material." + swName)
            + ", color=None)", { echo: false }).catch(() => {});
          closeSw();
        });
        acts.appendChild(auto);
        pop.appendChild(acts);
        document.body.appendChild(pop);
        swPop = pop;
        const onDoc = (ev) => {
          if (swPop && !swPop.contains(ev.target) && ev.target !== dot) {
            closeSw();
            document.removeEventListener("mousedown", onDoc);
          }
        };
        setTimeout(() => document.addEventListener("mousedown", onDoc), 0);
      });
      row.appendChild(dot);
    }
    if (sp.folder) {
      if (sp.folder.select) {
        row.addEventListener("click", () =>
          selectObj(sp.folder.select, sp.folder.i));
      } else {
        row.addEventListener("click", () => {
          treeGroupOpen[sp.folder.key] = !open(sp.folder.key);
          renderTree();
        });
      }
    } else if (sp.kind != null) {
      row.addEventListener("click", () => selectObj(sp.kind, sp.i));
    }
    const TOGGLE_KINDS = ["geometry", "materials", "source", "monitor", "port", "mesh"];
    const isStructureRow = sp.folder && sp.folder.select === "structure"
      && sp.folder.i != null && sp.addr;
    if ((!sp.folder && sp.addr && TOGGLE_KINDS.includes(sp.kind))
        || isStructureRow) {
      const off = isStructureRow
        ? ((((cfg && cfg.structures) || [])[sp.folder.i] || {}).enabled === false)
        : !!(function () {
            const list = (sp.kind === "source" || sp.kind === "monitor"
                          || sp.kind === "port" || sp.kind === "mesh")
              ? (fdtdConfig(cfg || {})[sp.kind] || [])
              : ((cfg || {})[sp.kind] || []);
            const it = list[sp.i];
            return it && it.enabled === false;
          })();
      if (off) row.classList.add("is-disabled");
      const tg = document.createElement("button");
      tg.className = "tree-toggle" + (off ? " is-off" : "");
      tg.type = "button";
      tg.textContent = off ? "○" : "●";
      tg.title = off
        ? "Enable " + sp.label
        : "Disable " + sp.label + " (not rendered, not submitted)";
      tg.setAttribute("aria-label", tg.title);
      tg.addEventListener("click", (e) => {
        e.stopPropagation();
        exec("genie.set(" + JSON.stringify(sp.addr) + ", enabled="
          + (off ? "True" : "False") + ")", { echo: false }).catch(() => {});
      });
      row.appendChild(tg);
    }
    // 删除 ✕（Q44 补二 C）：树上给叉、不加独立按钮；remove 是级联语义
    if (sp.addr) {
      const del = document.createElement("button");
      del.className = "tree-del";
      del.type = "button";
      del.textContent = "✕";
      del.title = "Delete " + sp.label;
      del.setAttribute("aria-label", "Delete " + sp.label);
      del.addEventListener("click", (e) => {
        e.stopPropagation();
        if (sp.delConfirm && !window.confirm(sp.delConfirm)) return;
        exec("genie.remove(" + JSON.stringify(sp.addr) + ")", { echo: true })
          .catch(() => {});
      });
      row.appendChild(del);
    }
    if (sp.placeholder) row.title = sp.placeholder;
    return row;
  };

  if (model.length <= TREE_VIRTUAL_THRESHOLD) {
    root.classList.remove("tree-virtual");
    root.textContent = "";
    for (const sp of model) root.appendChild(mkRowEl(sp));
    return;
  }

  /* ══ 虚拟滚动：垫层 + 可视窗口物化（万级行 ~40 个 DOM）═══ */
  root.classList.add("tree-virtual");
  root.textContent = "";
  const vspacer = document.createElement("div");
  vspacer.className = "tree-vspacer";
  vspacer.style.height = model.length * TREE_ROW_H + "px";
  const vwin = document.createElement("div");
  vwin.className = "tree-vwin";
  root.appendChild(vspacer);
  root.appendChild(vwin);

  const drawSlice = () => {
    const start = Math.max(0, Math.floor(root.scrollTop / TREE_ROW_H) - OVERSCAN);
    const end = Math.min(model.length,
      start + Math.ceil(root.clientHeight / TREE_ROW_H) + OVERSCAN * 2);
    vwin.innerHTML = "";
    vwin.style.transform = "translate3d(0," + start * TREE_ROW_H + "px,0)";
    for (let i = start; i < end; i++) {
      const el = mkRowEl(model[i]);
      el.style.position = "absolute";
      el.style.top = (i - start) * TREE_ROW_H + "px";
      el.style.left = "0"; el.style.right = "0";
      vwin.appendChild(el);
    }
  };
  let rafPending = false;
  root.addEventListener("scroll", () => {
    if (rafPending) return;
    rafPending = true;
    requestAnimationFrame(() => { rafPending = false; drawSlice(); });
  });
  drawSlice();
}
