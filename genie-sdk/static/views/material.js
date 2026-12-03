/* views/material.js — 材料库面（2026-12-03 站长拍；重接 L-38 / 解 L-30）
 *
 * 两个入口（工具栏 MATERIALS 组）：
 *  1) From library… 表格（名字 + 颜色）→ 选中 → Add to model：
 *     `genie.add_material(type='library', library=<名>)` + 默认拟合窗口
 *     400–800 nm 写进材料 meta；拟合结果在材料卡里看/重拟。
 *  2) Manage library… 表格（名字 + 颜色 + 来源）→ Import…（xlsx / csv /
 *     tsv / txt / yml 进 `GENIE_HOME/library/`）→ Delete（只删用户库；
 *     内置库只读）。
 * 列表数据 = worker `genie._material_library()` 的 matlib 事件（唯一来源，
 * 与脚本面同一条：库文件就是事实）。GUI 不算颜色以外的任何东西。
 */
"use strict";

import { exec, post } from "../core/bus.js";
import { modal, btn, selectTable } from "../core/modal.js";
import { getCfg } from "../modules/state.js";
import { py } from "../modules/util.js";
import { matColor } from "./scene3d.js";

/* ── matlib 事件 → 等待者 ──────────────────────────────────────── */
let _lastRows = null;
let _waiters = [];

export function ingestMatlib(data) {
  if (!data || !Array.isArray(data.materials)) return;
  _lastRows = data.materials;
  _waiters = _waiters.filter((w) => !w(_lastRows));
}

function waitRows(timeout = 10000) {
  return new Promise((resolve) => {
    let done = false;
    const cb = (rows) => {
      if (done) return;
      done = true;
      clearTimeout(t);
      resolve(rows);
    };
    const t = setTimeout(() => {
      if (done) return;
      done = true;
      _waiters = _waiters.filter((w) => w !== cb);
      resolve(_lastRows || []);
    }, timeout);
    _waiters.push(cb);
  });
}

async function refreshRows() {
  _lastRows = null;
  await exec("genie._material_library()", { echo: false }).catch(() => {});
  return waitRows();
}

/* ── 小部件 ───────────────────────────────────────────────────── */
function swatch(name) {
  const hex = "#" + matColor(name).toString(16).padStart(6, "0");
  const s = document.createElement("span");
  s.className = "dlg-swatch";
  s.style.background = hex;
  const wrap = document.createElement("span");
  wrap.appendChild(s);
  const h = document.createElement("span");
  h.textContent = hex;
  wrap.appendChild(h);
  return wrap;
}

function row(cells, extra) {
  return Object.assign({ cells }, extra || {});
}

function fill(body, t) {
  body.innerHTML = "";
  const hint = document.createElement("div");
  hint.className = "dlg-note";
  hint.textContent = "Loading local material library…";
  body.appendChild(hint);
  refreshRows().then((rows) => {
    body.innerHTML = "";
    if (!rows.length) {
      hint.textContent = "The local library is empty.";
      body.appendChild(hint);
      return;
    }
    t(rows);
  });
}

function uniqueName(taken, base) {
  if (!taken.has(base)) return base;
  let i = 2;
  while (taken.has(base + "_" + i)) i += 1;
  return base + "_" + i;
}

/* ── ① From library… ─────────────────────────────────────────── */
export function openLibraryDialog() {
  const w = modal("Materials from library");
  const body = w.body;
  const go = btn("Add to model", true, async () => {
    const r = tbl.selected();
    if (!r || !r.entry) return;
    go.disabled = true;
    const snap = getCfg() || {};
    const taken = new Set(((snap.materials) || []).map((m) => m.name));
    const name = uniqueName(taken, r.entry.name);
    const code = "genie.add_material(name=" + py(name) + ", type='library', "
      + "library=" + py(r.entry.name) + ")\n"
      + "genie.set(" + py("material." + name)
      + ", band=(4e-7, 8e-7))";
    try {
      await exec(code, { echo: true });
      w.close();
    } catch (e) {
      go.disabled = false;
    }
  });
  let tbl;
  fill(body, (rows) => {
    tbl = selectTable(
      [{ label: "Material" }, { label: "Color" }],
      rows.map((r) => row([r.name, swatch(r.name)], { entry: r })),
      () => { go.disabled = false; });
    body.appendChild(tbl.el);
  });
  go.disabled = true;
  w.acts.appendChild(btn("Close", false, w.close));
  w.acts.appendChild(go);
  return w;
}

/* ── ② Manage library… ───────────────────────────────────────── */
export function openManageDialog() {
  const w = modal("Manage material library");
  const body = w.body;
  let delPending = null;                 /* 二次确认的目标名 */
  const delBtn = btn("Delete", false, async () => {
    const r = tbl && tbl.selected();
    if (!r || !r.entry || r.entry.source !== "user") return;
    if (delPending !== r.entry.name) {
      delPending = r.entry.name;
      delBtn.textContent = "Delete " + r.entry.name + "?";
      delBtn.classList.add("pri");
      return;
    }
    delBtn.disabled = true;
    try {
      await exec("genie._library_delete(" + py(r.entry.name) + ")",
        { echo: true });
      delPending = null;
      delBtn.textContent = "Delete";
      delBtn.classList.remove("pri");
      rebuild();
    } finally {
      delBtn.disabled = false;
    }
  });
  const impBtn = btn("Import…", true, async () => {
    impBtn.disabled = true;
    try {
      const picked = await postPick();
      if (picked) openImportDialog(picked, () => rebuild());
    } finally {
      impBtn.disabled = false;
    }
  });

  let tbl;
  function rebuild() {
    fill(body, (rows) => {
      tbl = selectTable(
        [{ label: "Material" }, { label: "Color" }, { label: "Source" }],
        rows.map((r) => row(
          [r.name, swatch(r.name),
           r.source === "user" ? "user" : "built-in"],
          { entry: r })),
        () => {
          const r = tbl.selected();
          delPending = null;
          delBtn.textContent = "Delete";
          delBtn.classList.remove("pri");
          delBtn.disabled = !(r && r.entry && r.entry.source === "user");
        });
      body.appendChild(tbl.el);
    });
  }
  rebuild();
  delBtn.disabled = true;
  w.acts.appendChild(btn("Close", false, w.close));
  w.acts.appendChild(delBtn);
  w.acts.appendChild(impBtn);
  return w;
}

/* host 原生文件对话框：唯一职责是拿路径（与文件面同一条通路）。 */
async function postPick() {
  const body = {
    mode: "open",
    title: "Import material data",
    label: "Material data",
    pattern: "*.xlsx;*.csv;*.tsv;*.txt;*.yml",
  };
  const r = await post("/pick", body);
  return (r && r.path) || null;
}

/* 导入参数（名字 + 波长单位）→ `genie._library_import(path, …)` */
function openImportDialog(path, onDone) {
  const w = modal("Import material data");
  const stem = String(path).split(/[\\/]/).pop().replace(/\.[^.]+$/, "");
  const nameIn = document.createElement("input");
  nameIn.className = "dlg-input";
  nameIn.value = stem;
  nameIn.style.width = "220px";
  const unitSel = document.createElement("select");
  unitSel.className = "dlg-select";
  for (const u of ["nm", "um", "m"]) {
    const o = document.createElement("option");
    o.value = u;
    o.textContent = u;
    unitSel.appendChild(o);
  }
  unitSel.value = "nm";
  if (/\.ya?ml$/i.test(path)) {          /* ready-made library file */
    unitSel.disabled = true;
    unitSel.value = "";
  }
  const perRow = (label, el) => {
    const r = document.createElement("div");
    r.className = "dlg-row";
    const l = document.createElement("label");
    l.textContent = label;
    r.appendChild(l);
    r.appendChild(el);
    return r;
  };
  w.body.appendChild(perRow("Material name", nameIn));
  w.body.appendChild(perRow("Wavelength unit", unitSel));
  const note = document.createElement("div");
  note.className = "dlg-note";
  note.textContent = "A non-numeric first row is treated as a header. "
    + "Needs at least 5 rows of wavelength, n[, k].";
  w.body.appendChild(note);
  const err = document.createElement("div");
  err.className = "dlg-err";
  w.body.appendChild(err);

  const go = btn("Import", true, async () => {
    go.disabled = true;
    err.textContent = "";
    const code = "genie._library_import(" + py(path)
      + ", name=" + py(nameIn.value.trim() || stem)
      + (unitSel.value ? ", unit=" + py(unitSel.value) : "") + ")";
    try {
      await exec(code, { echo: true });
      w.close();
      if (onDone) onDone();
    } catch (e) {
      err.textContent = "✗ " + (e && e.message ? e.message : String(e));
    } finally {
      go.disabled = false;
    }
  });
  w.acts.appendChild(btn("Cancel", false, w.close));
  w.acts.appendChild(go);
  return w;
}
