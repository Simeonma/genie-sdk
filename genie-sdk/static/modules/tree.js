import { $, py } from "./util.js";
import { TIME_SOLVERS, timeConfig, timeSolver } from "./state.js";
import { materialSwatch } from "../views/swatch.js";
import { edit } from "../views/kit.js";
import { iconEl } from "../icons.js";
import { selectObj } from "./inspector.js";
import { GEO_TYPE_LABEL, ICON_SRC, PREVIEW_PATHS, previewEl } from "../views/previews.js";
import { matAutoColor } from "../views/scene3d.js";
import { NAMED_SOLVERS, TREE_META, canEdit, cfg, displayCfg, treeGroupOpen, treePreviewKey, selection } from "./state.js";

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

export function renderTree(reveal = false) {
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
  folder("Physics", "solvers", 0).hasKids = solvers.length > 0;
  if (open("solvers")) {
    // 全局 source 设置（2026-11-28 站长拍）：不再单独树节点——
    for (const sv of solvers) {
      if (!TIME_SOLVERS.includes(sv.kind)) {
        const sp = leaf(sv.kind, sv.id, sv.name, 1, "solver_" + sv.kind);
        sp.addr = sv.name;                 /* 删求解器 = 包络整体消失 */
        sp.delConfirm = `Delete solver “${sv.name}”?`;
        continue;
      }
      const key = "solver:" + sv.name;
      const svSp = folder(sv.name, key, 1, "solver_" + sv.kind, "domain");
      svSp.folder.i = sv.id;
      const conf = sv.config || {};
      const child = (...args) => Object.assign(leaf(...args), { owner: sv.id });
      svSp.hasKids = (conf.mesh || []).length + (conf.source || []).length
        + (conf.monitor || []).length + (conf.port || []).length > 0;
      svSp.addr = sv.name;
      svSp.delConfirm = `Delete “${sv.name}” and all its meshes, sources, monitors and ports?`;
      if (!open(key)) continue;
      (conf.mesh || []).forEach((m, i) => {
        const sp = child("mesh", i, m.name || `refine ${i + 1}`, 2, "mesh");
        if (m.name) sp.addr = sv.name + "." + m.name;
      });
      (conf.source || []).forEach((item, i) => {
        const fallback = KIND_TYPE_LABEL[item.type] || item.type;
        const sp = child("source", i, item.name || fallback, 2);
        if (item.name) sp.addr = sv.name + "." + item.name;
      });
      (conf.port || []).forEach((p, i) => {
        const sp = child("port", i, p.name, 2, "mon_mode");
        if (p.name) sp.addr = sv.name + "." + p.name;
      });
      (conf.monitor || []).forEach((item, i) => {
        const fallback = KIND_TYPE_LABEL[item.type] || item.type;
        const sp = child("monitor", i, item.name || fallback, 2);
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
  }

  // 树内改名（2026-11-25 站长拍）：双击名字 → contenteditable；Enter/失焦提交，
  const renameTarget = (sp) => {
    const at = (list, i) => (((list || [])[i] || {}).name || null);
    if (sp.folder && sp.folder.select === "structure" && sp.folder.i != null) {
      const nm = at(cfg && cfg.structures, sp.folder.i);
      return nm ? { addr: "structure." + nm, name: nm } : null;
    }
    if (sp.folder && sp.folder.select === "domain") {
      return { addr: sp.addr, name: sp.addr };
    }
    if (NAMED_SOLVERS.includes(sp.kind)) return { addr: sp.label, name: sp.label };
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
      const sv = timeSolver(cfg, sp.owner);
      const fd = sv?.name;
      const name = at(sv?.config?.[sp.kind], sp.i);
      return fd && name ? { addr: fd + "." + name, name } : null;
    }
    return null;
  };
  const makeRenameable = (el, target, row, kind) => {
    el.title = target()?.name + " · Click again to rename";
    const startEdit = (e) => {
      e.stopPropagation();
      e.preventDefault();
      if (!canEdit(kind) || el.isContentEditable) return;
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
        el.onkeydown = null;
        el.contentEditable = "false";
        const next = (el.textContent || "").trim();
        if (cancelled || !canEdit(kind) || !next || next === cur.name) {
          el.textContent = cur.name;
          return;
        }
        edit("genie.set(" + JSON.stringify(cur.addr) + ", name="
          + JSON.stringify(next) + ")").then((done) => {
            if (!done) el.textContent = cur.name;
          });
      };
      el.onkeydown = (ev) => {
        if (ev.isComposing) return;
        if (ev.key === "Enter") { ev.preventDefault(); el.blur(); }
        else if (ev.key === "Escape") { ev.preventDefault(); cancelled = true; el.blur(); }
      };
      el.addEventListener("blur", done, { once: true });
    };
    el.addEventListener("dblclick", startEdit);
    el.addEventListener("click", (e) => {
      /* 首次点击是选中（selectObj 会重画树）——只在“已经选中”的行上进入编辑 */
      if (!row.classList.contains("active")) return;
      startEdit(e);
    });
  };

  // 单一 Tab 入口。键盘用完整模型定位，虚拟列表中尚未挂到 DOM 的行也能到达。
  const active = (sp) => sp.folder
    ? !!sp.folder.select && selection.kind === sp.folder.select && selection.i == sp.folder.i
    : sp.kind === selection.kind && selection.i === sp.i
      && (sp.owner == null || sp.owner === timeSolver()?.id);
  const enabled = (sp) => sp.folder?.select || sp.hasKids !== false;
  const focused = () => root.contains(document.activeElement)
    ? document.activeElement.closest(".tree-item")?.dataset.row : undefined;
  const previous = focused();
  const chosen = model.findIndex(active);
  let cursor = previous != null && !reveal ? Math.min(Number(previous), model.length - 1)
    : Math.max(0, chosen);
  const rowAt = (i) => root.querySelector('[data-row="' + i + '"]');
  const restoreFocus = () => {
    if (previous != null && !reveal) rowAt(cursor)?.focus({ preventScroll: true });
  };
  const toggle = (sp) => {
    treeGroupOpen[sp.folder.key] = !open(sp.folder.key);
    renderTree();
  };
  let drawSlice;
  const focusRow = (i) => {
    if (i < 0 || i >= model.length || !enabled(model[i])) return;
    if (drawSlice) {
      const y = i * TREE_ROW_H;
      if (y < root.scrollTop) root.scrollTop = y;
      else if (y + TREE_ROW_H > root.scrollTop + root.clientHeight)
        root.scrollTop = y + TREE_ROW_H - root.clientHeight;
      if (!rowAt(i)) drawSlice();
    }
    const row = rowAt(i);
    if (!row) return;
    const previous = rowAt(cursor);
    if (previous) previous.tabIndex = -1;
    cursor = i;
    row.tabIndex = 0;
    row.focus({ preventScroll: true });
    if (!drawSlice) row.scrollIntoView({ block: "nearest" });
  };
  root.onkeydown = (e) => {
    if (!e.target.matches(".tree-item") || e.altKey || e.ctrlKey || e.metaKey) return;
    cursor = Number(e.target.dataset.row);
    const sp = model[cursor];
    const group = sp.folder && sp.hasKids !== false;
    let next = cursor;
    switch (e.key) {
      case "Enter": case " ":
        e.preventDefault();
        e.target.click();
        return;
      case "ArrowLeft":
        if (group && open(sp.folder.key)) { e.preventDefault(); toggle(sp); return; }
        if (sp.depth === 0) return;
        while (next > 0 && model[next].depth >= sp.depth) next--;
        break;
      case "ArrowRight":
        if (!group) return;
        if (!open(sp.folder.key)) { e.preventDefault(); toggle(sp); return; }
        if (model[next + 1]?.depth > sp.depth) next++;
        break;
      case "Home": next = model.findIndex(enabled); break;
      case "End": next = model.findLastIndex(enabled); break;
      case "ArrowUp": case "ArrowDown": {
        const delta = e.key === "ArrowUp" ? -1 : 1;
        do { next += delta; } while (model[next] && !enabled(model[next]));
        break;
      }
      default: return;
    }
    e.preventDefault();
    focusRow(next);
  };

  const mkRowEl = (sp, index) => {
    const row = document.createElement("div");
    const isActive = active(sp);
    row.className = "tree-item" + (sp.folder ? " tree-folder" : "")
      + (sp.depth === 0 ? " tree-group" : "") + (isActive ? " active" : "");
    row.style.setProperty("--d", Math.max(0, sp.depth - 1));
    row.dataset.row = index;
    row.tabIndex = index === cursor ? 0 : -1;
    row.addEventListener("focusin", () => {
      const prior = rowAt(cursor);
      if (prior) prior.tabIndex = -1;
      cursor = index;
      row.tabIndex = 0;
    });
    row.setAttribute("role", "treeitem");
    row.setAttribute("aria-level", String(sp.depth + 1));
    if (!enabled(sp)) row.setAttribute("aria-disabled", "true");
    if (!sp.folder || sp.folder.select) row.setAttribute("aria-selected", String(isActive));
    if (sp.folder && sp.hasKids !== false) {
      const openNow = open(sp.folder.key);
      row.setAttribute("aria-expanded", String(openNow));
      const ar = document.createElement("span");
      ar.className = "tree-arrow" + (openNow ? " open" : "");
      ar.appendChild(iconEl("chev_down"));
      ar.setAttribute("aria-hidden", "true");
      if (sp.folder.select) ar.addEventListener("click", (e) => {
        e.stopPropagation();
        toggle(sp);
      });
      row.appendChild(ar);
    } else {
      row.appendChild(arrowPad());
    }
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
        || (sp.kind === "analysis" ? "analysis" : treePreviewKey(sp.kind, sp.i, sp.owner));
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
    const editable = canEdit(sp.kind);
    if (rt && rt.name && editable) makeRenameable(nm, () => renameTarget(sp), row, sp.kind);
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
      const dot = materialSwatch(mt.name, hex, (value) => {
        edit("genie.set(" + py("material." + mt.name) + ", color=" + py(value) + ")");
      });
      dot.disabled = !editable;
      row.appendChild(dot);
    }
    if (sp.folder) {
      if (sp.folder.select) {
        row.addEventListener("click", () =>
          selectObj(sp.folder.select, sp.folder.i));
      } else if (sp.hasKids !== false) {
        row.addEventListener("click", () => toggle(sp));
      }
    } else if (sp.kind != null) {
      row.addEventListener("click", () => selectObj(sp.kind, sp.i, false, sp.owner));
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
              ? (timeConfig(cfg, sp.owner)[sp.kind] || [])
              : ((cfg || {})[sp.kind] || []);
            const it = list[sp.i];
            return it && it.enabled === false;
          })();
      if (off) row.classList.add("is-disabled");
      const tg = document.createElement("button");
      tg.className = "tree-toggle" + (off ? " is-off" : "");
      tg.type = "button";
      tg.disabled = !editable;
      tg.textContent = off ? "○" : "●";
      tg.title = !editable ? (off ? "Disabled" : "Enabled") : off
        ? "Enable " + sp.label
        : "Disable " + sp.label + " (not rendered, not submitted)";
      tg.setAttribute("aria-label", tg.title);
      tg.addEventListener("click", (e) => {
        e.stopPropagation();
        edit("genie.set(" + JSON.stringify(sp.addr) + ", enabled="
          + (off ? "True" : "False") + ")");
      });
      row.appendChild(tg);
    }
    // 删除 ✕（Q44 补二 C）：树上给叉、不加独立按钮；remove 是级联语义
    if (sp.addr && editable) {
      const del = document.createElement("button");
      del.className = "tree-del";
      del.type = "button";
      del.textContent = "✕";
      del.title = "Delete " + sp.label;
      del.setAttribute("aria-label", "Delete " + sp.label);
      del.addEventListener("click", (e) => {
        e.stopPropagation();
        if (sp.delConfirm && !window.confirm(sp.delConfirm)) return;
        edit("genie.remove(" + JSON.stringify(sp.addr) + ")", { echo: true });
      });
      row.appendChild(del);
    }
    return row;
  };

  root.onscroll = null;
  if (model.length <= TREE_VIRTUAL_THRESHOLD) {
    root.classList.remove("tree-virtual");
    root.textContent = "";
    model.forEach((sp, i) => root.appendChild(mkRowEl(sp, i)));
    restoreFocus();
    if (reveal) root.querySelector(".active")?.scrollIntoView({ block: "nearest" });
    return;
  }

  /* ══ 虚拟滚动：整棵树占位，只物化可视行和缓冲区═══ */
  root.classList.add("tree-virtual");
  root.textContent = "";
  const vwin = document.createElement("div");
  vwin.className = "tree-vwin";
  vwin.style.height = model.length * TREE_ROW_H + "px";
  root.appendChild(vwin);

  drawSlice = () => {
    const restore = focused() != null;
    const start = Math.max(0, Math.floor(root.scrollTop / TREE_ROW_H) - OVERSCAN);
    const end = Math.min(model.length,
      start + Math.ceil(root.clientHeight / TREE_ROW_H) + OVERSCAN * 2);
    vwin.innerHTML = "";
    for (let i = start; i < end; i++) {
      const el = mkRowEl(model[i], i);
      el.style.position = "absolute";
      el.style.top = i * TREE_ROW_H + "px";
      el.style.left = "0"; el.style.right = "0";
      vwin.appendChild(el);
    }
    if (restore) rowAt(cursor)?.focus({ preventScroll: true });
  };
  let rafPending = false;
  root.onscroll = () => {
    if (rafPending) return;
    rafPending = true;
    requestAnimationFrame(() => { rafPending = false; if (vwin.isConnected) drawSlice(); });
  };
  if ((reveal && chosen >= 0) || previous != null) {
    const y = cursor * TREE_ROW_H;
    if (y < root.scrollTop || y + TREE_ROW_H > root.scrollTop + root.clientHeight)
      root.scrollTop = Math.max(0, y - root.clientHeight / 2);
  }
  drawSlice();
  restoreFocus();
}
