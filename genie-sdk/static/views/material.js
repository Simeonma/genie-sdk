/* views/material.js — 材料库面（2026-12-03 站长拍；重接 L-38 / 解 L-30）
 *
 * 一个入口（工具栏 MATERIALS 组的 Library）：左侧材料列表 → 选中 → Add to
 * model：`genie.add_material(type='library', library=<名>)` + 默认拟合窗口
 * 400–800 nm 写进材料 meta；拟合结果在材料卡里看/重拟。
 * 同一弹窗：Delete（只删用户库；内置库只读）与 New material（手工录 n/k 进
 * `GENIE_HOME/library/`，唯一的新增入口）。
 * 列表数据 = worker `genie._material_library()` 的 matlib 事件（唯一来源，
 * 与脚本面同一条：库文件就是事实）。GUI 不算颜色以外的任何东西。
 * 材料卡的 n/k 图 = 公开读面 `genie.get('material.<name>', 'fit')`（Q139：
 * 与脚本读到的是同一份）；弹窗里未入模材料的原始表才走 `_material_points`。
 */
"use strict";

import { exec } from "../core/bus.js";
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

/* ── Library…（Q72 一个入口；Q73 两栏 + 右侧 n/k 数值面）──
 * 左：材料列表（名字 / 颜色 / 来源）→ 选中 → Add to model（主）/ Delete
 * （仅 user 行、二次确认）；New material 手工录入 → 用户库。
 * 右：选中材料的原始 n/k 数据表（波长 µm / n / k；各向异性按唯一轴分块）。
 * 列表 = worker 的 matlib 事件；数值 = `_material_points` 的 matfit 事件
 * （与卡片 / `get(…,'fit')` 同一份形状，Q139；库文件唯一真相，GUI 不算数）。
 * 双击行 = Add。 */
let _libCtl = null;                      /* 打开的 Library 弹窗（matfit 到达时重绘） */

export function openLibraryDialog() {
  const w = modal("Material library", { wide: true });
  const body = w.body;
  body.classList.add("lib-wrap");
  const left = document.createElement("div");
  left.className = "lib-left";
  const right = document.createElement("div");
  right.className = "lib-right";
  body.appendChild(left);
  body.appendChild(right);
  let currentName = null;
  let delPending = null;                 /* 二次确认的目标名 */
  let tbl;                               /* 左列表 */
  let editMode = false;                  /* 右栏 = 添加（可编辑） */
  let editName = null, editType = null, editBody = null;

  const COLS = ["Wavelength (µm)", "nx", "kx", "ny", "ky", "nz", "kz"];

  function note(text) {
    const d = document.createElement("div");
    d.className = "lib-empty";
    d.textContent = text;
    return d;
  }

  function fmtNum(v) {
    return Number(v).toPrecision(6);
  }

  function makeTable() {
    const table = document.createElement("table");
    table.className = "dlg-table";
    const thead = document.createElement("thead");
    const htr = document.createElement("tr");
    for (const label of COLS) {
      const th = document.createElement("th");
      th.textContent = label;
      htr.appendChild(th);
    }
    thead.appendChild(htr);
    table.appendChild(thead);
    const tbody = document.createElement("tbody");
    table.appendChild(tbody);
    return { table, tbody };
  }

  function addEditRow(tbody) {
    const tr = document.createElement("tr");
    const r = tbody.children.length;
    for (let c = 0; c < COLS.length; c++) {
      const td = document.createElement("td");
      const inp = document.createElement("input");
      inp.type = "text";
      inp.className = "lib-cell";
      inp.inputMode = "decimal";
      inp.dataset.r = String(r);
      inp.dataset.c = String(c);
      td.appendChild(inp);
      tr.appendChild(td);
    }
    tbody.appendChild(tr);
    return tr;
  }

  function setCell(tbody, r, c, text) {
    const tr = tbody.children[r];
    if (!tr) return;
    const inp = tr.children[c] && tr.children[c].querySelector("input");
    if (inp) inp.value = text;
  }

  /* 末尾保底空行：最后一行有值就再长一行（表格"自动向下扩展"）。 */
  function ensureTrailingRow(tbody) {
    const rows = tbody.children;
    const last = rows[rows.length - 1];
    if (!last) { addEditRow(tbody); return; }
    const filled = [...last.querySelectorAll("input")]
      .some((i) => i.value.trim() !== "");
    if (filled) addEditRow(tbody);
  }

  /* Excel 式块粘贴：从当前格开始铺，行列自动扩，已有值覆盖；单行/单列
   * 一样按矩阵语义（一列多行 = 纵向）。单个值不拦截（走浏览器默认）。 */
  function bindPaste(table, tbody) {
    table.addEventListener("paste", (e) => {
      const txt = (e.clipboardData
        && e.clipboardData.getData("text/plain")) || "";
      if (!/[\t\n]/.test(txt)) return;
      const target = e.target;
      if (!(target instanceof HTMLInputElement)) return;
      e.preventDefault();
      const r0 = Number(target.dataset.r) || 0;
      const c0 = Number(target.dataset.c) || 0;
      const lines = txt.replace(/\r/g, "").split("\n");
      while (lines.length && lines[lines.length - 1] === "") lines.pop();
      if (!lines.length) return;
      const grid = lines.map((line) => line.split("\t"));
      while (tbody.children.length < r0 + grid.length) addEditRow(tbody);
      grid.forEach((vals, i) => {
        vals.forEach((v, j) => {
          const c = c0 + j;
          if (c >= COLS.length) return;
          setCell(tbody, r0 + i, c, v.trim());
        });
      });
      ensureTrailingRow(tbody);
      /* 让 isotropic 的镜像监听看到粘贴后的值 */
      table.dispatchEvent(new Event("input", { bubbles: true }));
    });
    table.addEventListener("input", () => ensureTrailingRow(tbody));
  }

  function materialType(pts) {
    const groups = (pts && pts.axes) || [];
    return groups.length > 1 ? "anisotropic" : "isotropic";
  }

  /* 查看 / 添加共用同一套排版：Name + Type + 7 列表。查看只读、添加可编。 */
  function renderDetail(mode) {
    editMode = mode === "edit";
    left.classList.toggle("locked", editMode);
    right.innerHTML = "";
    const pts = editMode ? null : _fits.get("lib:" + (currentName || ""));

    const bar = document.createElement("div");
    bar.className = "lib-mode";
    const nl = document.createElement("label");
    nl.textContent = "Name";
    const nameIn = document.createElement("input");
    nameIn.className = "dlg-input";
    nameIn.placeholder = "e.g. MyFilm";
    if (editMode) {
      nameIn.value = "";
    } else {
      nameIn.value = currentName || "";
      nameIn.disabled = true;
    }
    const tl = document.createElement("label");
    tl.textContent = "Type";
    const typeSel = document.createElement("select");
    typeSel.className = "dlg-select";
    for (const t of ["isotropic", "anisotropic"]) {
      const o = document.createElement("option");
      o.value = t;
      o.textContent = t;
      typeSel.appendChild(o);
    }
    if (editMode) {
      typeSel.value = "isotropic";
    } else {
      typeSel.value = materialType(pts);
      typeSel.disabled = true;
    }
    bar.appendChild(nl);
    bar.appendChild(nameIn);
    bar.appendChild(tl);
    bar.appendChild(typeSel);
    right.appendChild(bar);

    const { table, tbody } = makeTable();
    right.appendChild(table);

    if (editMode) {
      editName = nameIn;
      editType = typeSel;
      editBody = tbody;
      for (let i = 0; i < 5; i++) addEditRow(tbody);
      bindPaste(table, tbody);

      /* isotropic：ny/ky/nz/kz 只读灰显，镜像 nx/kx 的值（Q77）。 */
      const lockIsoCols = (iso) => {
        for (const tr of tbody.children) {
          const ins = tr.querySelectorAll("input");
          for (let c = 3; c < 7; c++) ins[c].disabled = iso;
        }
      };
      const mirrorIso = () => {
        if (typeSel.value !== "isotropic") return;
        for (const tr of tbody.children) {
          const ins = tr.querySelectorAll("input");
          ins[3].value = ins[1].value;
          ins[4].value = ins[2].value;
          ins[5].value = ins[1].value;
          ins[6].value = ins[2].value;
        }
      };
      table.addEventListener("input", mirrorIso);
      typeSel.addEventListener("change", () => {
        const iso = typeSel.value === "isotropic";
        lockIsoCols(iso);
        if (iso) mirrorIso();
      });
      lockIsoCols(true);
      return;
    }

    if (!currentName) {
      right.appendChild(note("Select a material to see its n/k data."));
      return;
    }
    if (!pts) {
      requestLibraryPoints(currentName);
      right.appendChild(note("Loading n/k data…"));
      return;
    }
    const groups = pts.fits || [];
    const byAxis = {};
    for (const g of groups) {
      for (const a of (g.axes || [])) byAxis[a] = g;
    }
    const hasAniso = groups.length > 1;
    const first = groups[0] || null;
    const data = {
      x: hasAniso ? (byAxis.x || null) : first,
      y: hasAniso ? (byAxis.y || null) : first,
      z: hasAniso ? (byAxis.z || null) : first,
    };
    let nRows = 0;
    for (const a of ["x", "y", "z"]) {
      const n = data[a] && data[a].wl ? data[a].wl.length : 0;
      if (n > nRows) nRows = n;
    }
    const wlSrc = data.x || data.y || data.z;
    for (let i = 0; i < nRows; i++) {
      const tr = document.createElement("tr");
      const cells = [];
      const wl = wlSrc && wlSrc.wl && i < wlSrc.wl.length
        ? wlSrc.wl[i] * 1e6 : null;
      cells.push(wl);
      for (const a of ["x", "y", "z"]) {
        const g = data[a];
        const has = g && g.wl && i < g.wl.length;
        cells.push(has ? g.n[i] : null, has ? g.k[i] : null);
      }
      for (const v of cells) {
        const td = document.createElement("td");
        td.className = "lib-cell-ro";
        td.textContent = v == null ? "" : fmtNum(v);
        tr.appendChild(td);
      }
      tbody.appendChild(tr);
    }
  }

  async function saveNew() {
    const name = editName.value.trim();
    const mode = editType.value === "isotropic" ? "iso" : "aniso";
    if (!name) { toastErr("name is required"); return; }
    const rows = [];
    for (const tr of editBody.children) {
      const vals = [...tr.querySelectorAll("input")]
        .map((i) => i.value.trim());
      if (vals.every((v) => v === "")) continue;
      const need = mode === "iso" ? 3 : 7;   /* iso: wl/nx/kx；y/z 可空 */
      const head = vals.slice(0, need);
      if (head.some((v) => v === "")) {
        toastErr("incomplete row — fill wavelength, n and k (x axis)");
        return;
      }
      const nums = head.map(Number);
      if (nums.some((v) => !isFinite(v))) { toastErr("non-numeric value"); return; }
      rows.push(nums);
    }
    if (!rows.length) { toastErr("no data rows"); return; }
    try {
      await exec("genie.import_material(" + py(name) + ", " + py(rows)
        + ", mode=" + py(mode) + ", wl_unit=" + py("um") + ")",
        { echo: true });
      toastErr("");
      editMode = false;
      currentName = name;
      rebuild();
      renderDetail("view");
      renderActs();
    } catch (e) {
      toastErr(e && e.message ? e.message : String(e));
    }
  }

  function toastErr(msg) {
    let el = right.querySelector(".dlg-err");
    if (!el) {
      el = document.createElement("div");
      el.className = "dlg-err";
      right.appendChild(el);
    }
    el.textContent = msg ? "✗ " + msg : "";
  }

  const addBtn = btn("Add to model", true, () => {
    const r = tbl && tbl.selected();
    if (!r || !r.entry) return;
    addEntry(r.entry.name);
  });
  addBtn.disabled = true;

  async function addEntry(libName) {
    addBtn.disabled = true;
    const snap = getCfg() || {};
    const taken = new Set(((snap.materials) || []).map((m) => m.name));
    const name = uniqueName(taken, libName);
    const code = "genie.add_material(name=" + py(name) + ", type='library', "
      + "library=" + py(libName) + ")\n"
      + "genie.set(" + py("material." + name)
      + ", band=(4e-7, 8e-7))";
    try {
      await exec(code, { echo: true });
      w.close();
    } catch (e) {
      addBtn.disabled = false;
    }
  }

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
  delBtn.disabled = true;

  function onRow(r) {
    currentName = r && r.entry ? r.entry.name : null;
    editMode = false;
    delPending = null;
    delBtn.textContent = "Delete";
    delBtn.classList.remove("pri");
    delBtn.disabled = !(r && r.entry && r.entry.source === "user");
    addBtn.disabled = !(r && r.entry);
    renderDetail("view");
    renderActs();
  }

  function rebuild() {
    fill(left, (rows) => {
      tbl = selectTable(
        [{ label: "Material" }, { label: "Color" }, { label: "Source" }],
        rows.map((r) => row(
          [r.name, swatch(r.name),
           r.source === "user" ? "user" : "built-in"],
          { entry: r })),
        onRow,
        (r0) => { if (r0 && r0.entry) addEntry(r0.entry.name); });
      left.appendChild(tbl.el);
    });
  }

  /* 底部按钮行：浏览 = Delete / New material / Add to model；添加 =
   * Cancel / Save new material。 */
  function renderActs() {
    w.acts.innerHTML = "";
    if (editMode) {
      w.acts.appendChild(btn("Cancel", false, () => {
        editMode = false;
        renderDetail("view");
        renderActs();
      }));
      w.acts.appendChild(btn("Save new material", true, saveNew));
      return;
    }
    w.acts.appendChild(delBtn);
    w.acts.appendChild(btn("New material", false, () => {
      renderDetail("edit");
      renderActs();
    }));
    w.acts.appendChild(addBtn);
  }

  rebuild();
  renderDetail("view");
  renderActs();

  _libCtl = { root: w.root, onPoints: () => {
    if (document.body.contains(w.root)) renderDetail("view");
    else _libCtl = null;
  } };
  return w;
}

/* ── 材料卡图（Q71/Q139）：拟合前 = 数据散点，拟合后 = 散点 + 拟合线 ──
 * 数据 = 公开读面 `genie.get('material.<name>', 'fit')` 的 matfit 事件
 * （与脚本读到的同一份 payload，按 name 缓存）；图只画事实，不猜。
 * 散点抽到 ≤600 点（Si 那种 4001 点全画会卡渲染）。 */
const _fits = new Map();         // name → {params, fits: [...]}（Q139：
                                 // 未拟合时 fits 条目无 *_fit 键）

function _close(a, b) {
  return Math.abs(a - b) <= 1e-9 * Math.max(1, Math.abs(a), Math.abs(b));
}

/* 缓存里的曲线只在参数与卡上 meta 完全一致时才算数（改参数 = 作废）。 */
function _sameParams(p, meta) {
  if (!p || !meta) return false;
  const bandOk = Array.isArray(p.band) && p.band.length === 2
    ? (Array.isArray(meta.band) && meta.band.length === 2
      && _close(p.band[0], meta.band[0]) && _close(p.band[1], meta.band[1]))
    : (p.band == null && meta.band == null);
  return bandOk
    && _close(Number(p.tolerance ?? 0.1), Number(meta.tolerance ?? 0.1))
    && Number(p.max_poles ?? 10) === Number(meta.max_poles ?? 10)
    && !!p.make_passive === !!meta.make_passive;
}

/* 卡上画什么：参数匹配的缓存 → 有曲线画线、没曲线画散点；还没到货 = null。 */
export function materialPlot(name, meta) {
  const f = _fits.get(name);
  if (f && _sameParams(f.params, meta)) {
    const fits = f.fits || [];
    const hasCurve = fits.some((x) => x.wl_fit && x.wl_fit.length);
    return { mode: hasCurve ? "fit" : "points", fits, band: f.params.band };
  }
  return null;
}

export function ingestMatfit(data) {
  if (data && data.name) {
    /* 弹窗条目（未入模，params=null）与卡片条目分 key——库名可以与
     * 模型里的材料名相同，共用一个 key 会互相覆盖、来回重拉。 */
    _fits.set(data.params ? data.name : "lib:" + data.name, data);
    if (!data.params && _libCtl && _libCtl.onPoints) _libCtl.onPoints();
  }
}

/* 弹窗打开某材料时拉一次原始表（每个 name 一次）；exec 被丢就退避重试。 */
const _libPending = new Set();
const _libRetry = new Map();
function requestLibraryPoints(name) {
  const key = "lib:" + name;
  if (_fits.has(key) || _libPending.has(name)) return;
  const tries = _libRetry.get(name) || 0;
  if (tries > 20) return;
  _libPending.add(name);
  exec("genie._material_points(" + py(name) + ")", { echo: false })
    .catch(() => {})
    .finally(() => {
      _libPending.delete(name);
      if (!_fits.has(key)) {
        _libRetry.set(name, tries + 1);
        setTimeout(() => requestLibraryPoints(name),
                   Math.min(1000 * 2 ** tries, 60000));
      } else {
        _libRetry.delete(name);
      }
    });
}

/* 打开库材卡时读一次 `get(…,'fit')`（每个 name 一次；只读、不重拟，worker
 * 回 matfit 事件后重画）。host 在 worker 忙时可能把 exec 静默丢弃（L-50）
 * ——没拿到数据就退避重试几次（总量有限，不无限打）。 */
/* 卡片取数：缓存与卡上 meta 一致就不重读；参数改了（缓存作废）再读一次
 * ——worker 回的未拟合 payload 就是散点。 */
const _pending = new Set();
const _retry = new Map();
export function requestMaterialFit(name, meta, addr) {
  const f = _fits.get(name);
  if (f && _sameParams(f.params, meta)) return;
  if (_pending.has(name)) return;
  const tries = _retry.get(name) || 0;
  if (tries > 20) return;
  _pending.add(name);
  exec("genie.get(" + py(addr || ("material." + name)) + ", 'fit')",
       { echo: false })
    .catch(() => {})
    .finally(() => {
      _pending.delete(name);
      const now = _fits.get(name);
      if (!(now && _sameParams(now.params, meta))) {
        _retry.set(name, tries + 1);
        setTimeout(() => requestMaterialFit(name, meta, addr),
                   Math.min(1000 * 2 ** tries, 60000));
      } else {
        _retry.delete(name);
      }
    });
}

/* ── 拟合图（Q86）：每唯一轴一块，块内 n | k 两栏并排；共享 x 轴
 * （波长 nm，刻度规整）；交互 = 滚轮缩放（以光标为中心）/ 拖拽平移 /
 * 双击复位，事件挂在 host 上（重画只换 innerHTML，不重复绑定）。 */

function _fmtTick(v) {
  if (!Number.isFinite(v)) return "";
  const a = Math.abs(v);
  if (a >= 10000 || (a > 0 && a < 0.01)) return v.toPrecision(2);
  return String(parseFloat(v.toPrecision(3)));
}

function _ticks(lo, hi, n) {
  if (!(hi > lo)) return [lo];
  const step0 = (hi - lo) / Math.max(1, n);
  const mag = Math.pow(10, Math.floor(Math.log10(step0)));
  const norm = step0 / mag;
  const mul = norm <= 1 ? 1 : norm <= 2 ? 2 : norm <= 5 ? 5 : 10;
  const step = mul * mag;
  const out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + step * 1e-6; v += step) {
    out.push(v);
  }
  return out;
}

let _plotSeq = 0;

function _blockSvg(f, mode, view, W, quantity) {
  const H = 400, L = 46, R = 10, T = 12, B = 28, GAPY = 28;
  const pw = W - L - R;
  const panelH = (H - T - B - GAPY) / 2;
  const xs = (f.wl || []).map((v) => v * 1e9);
  const isFit = mode === "fit";
  const perm = quantity === "permittivity";
  /* permittivity 视图：ε = (n+ik)² → ε′ = n²−k²，ε″ = 2nk（与拟合同一口径） */
  const eR = (f.n || []).map((n, i) => {
    const k = (f.k || [])[i] ?? 0;
    return n * n - k * k;
  });
  const eI = (f.n || []).map((n, i) => {
    const k = (f.k || [])[i] ?? 0;
    return 2 * n * k;
  });
  const eRf = (f.n_fit || []).map((n, i) => {
    const k = (f.k_fit || [])[i] ?? 0;
    return n * n - k * k;
  });
  const eIf = (f.n_fit || []).map((n, i) => {
    const k = (f.k_fit || [])[i] ?? 0;
    return 2 * n * k;
  });
  const cols = [
    { label: "n", vals: f.n || [], fits: isFit ? (f.n_fit || null) : null,
      y0: T, xr: view.xn, yz: view.yn },
    { label: "k", vals: f.k || [], fits: isFit ? (f.k_fit || null) : null,
      y0: T + panelH + GAPY, xr: view.xk, yz: view.yk },
  ];
  const uid = "pc" + (++_plotSeq);
  let defs = "";
  let body = "";
  for (const c of cols) {
    const isNCol = c.label === "n";
    const vals = perm ? (isNCol ? eR : eI) : c.vals;
    const fvals = isFit
      ? (perm ? (isNCol ? eRf : eIf) : c.fits) : null;
    let lo = Infinity, hi = -Infinity;
    for (const v of vals) if (Number.isFinite(v)) { lo = Math.min(lo, v); hi = Math.max(hi, v); }
    for (const v of fvals || []) if (Number.isFinite(v)) { lo = Math.min(lo, v); hi = Math.max(hi, v); }
    if (!Number.isFinite(lo)) { lo = 0; hi = 1; }
    if (hi - lo < 1e-9) { const d = Math.max(Math.abs(lo), 1) * 1e-3; lo -= d; hi += d; }
    const pad = (hi - lo) * 0.08;
    lo -= pad; hi += pad;
    const mid = (lo + hi) / 2;
    const yz = Number.isFinite(c.yz) && c.yz > 0 ? c.yz : 1;
    const half = ((hi - lo) / 2) * yz;
    const ylo = mid - half, yhi = mid + half;
    const px = (v) => L + (v - c.xr[0]) / (c.xr[1] - c.xr[0]) * pw;
    const py = (v) => c.y0 + (yhi - v) / (yhi - ylo) * panelH;
    let frame = "";
    for (const v of _ticks(ylo, yhi, 4)) {
      const yy = py(v).toFixed(1);
      frame += "<line x1=\"" + L + "\" y1=\"" + yy + "\" x2=\"" + (L + pw)
        + "\" y2=\"" + yy + "\"/>";
      frame += "<text x=\"" + (L - 4) + "\" y=\"" + (Number(yy) + 3)
        + "\" text-anchor=\"end\">" + _fmtTick(v) + "</text>";
    }
    frame += "<rect x=\"" + L + "\" y=\"" + c.y0 + "\" width=\"" + pw
      + "\" height=\"" + panelH + "\"/>";
    /* 栏名 = y 轴标题：正立在刻度数字左侧（不旋转、不压图）。 */
    const yc = c.y0 + panelH / 2;
    frame += "<text x=\"" + (L - 34) + "\" y=\"" + yc + "\" "
      + "text-anchor=\"middle\" class=\"mat-lab\">"
      + (perm ? (isNCol ? "ε′" : "ε″") : c.label) + "</text>";
    /* 每面板自己的 x 刻度（独立缩放）。 */
    for (const v of _ticks(c.xr[0], c.xr[1], 5)) {
      const xx = (L + (v - c.xr[0]) / (c.xr[1] - c.xr[0]) * pw).toFixed(1);
      frame += "<line x1=\"" + xx + "\" y1=\"" + (c.y0 + panelH) + "\" x2=\"" + xx
        + "\" y2=\"" + (c.y0 + panelH + 4) + "\"/>";
      frame += "<text x=\"" + xx + "\" y=\"" + (c.y0 + panelH + 14) + "\" "
        + "text-anchor=\"middle\">" + _fmtTick(v) + "</text>";
    }
    let content = "";
    const stride = Math.max(1, Math.ceil(xs.length / 600));
    for (let k = 0; k < xs.length; k += stride) {
      if (Number.isFinite(vals[k]) && xs[k] >= c.xr[0] && xs[k] <= c.xr[1]) {
        content += "<circle cx=\"" + px(xs[k]).toFixed(1) + "\" cy=\""
          + py(vals[k]).toFixed(1) + "\" r=\"1.8\" fill=\"#D97706\"/>";
      }
    }
    if (isFit && f.wl_fit && f.wl_fit.length && fvals) {
      const pts = f.wl_fit.map((w, n) =>
        px(w * 1e9).toFixed(1) + "," + py(fvals[n]).toFixed(1)).join(" ");
      content += "<polyline fill=\"none\" stroke=\"#1F62B0\" stroke-width=\"1.6\" "
        + "points=\"" + pts + "\"/>";
    }
    defs += "<clipPath id=\"" + uid + c.label + "\"><rect x=\"" + L
      + "\" y=\"" + c.y0 + "\" width=\"" + pw + "\" height=\"" + panelH
      + "\"/></clipPath>";
    body += frame + "<g clip-path=\"url(#" + uid + c.label + ")\">" + content + "</g>";
  }
  const xl = "<text x=\"" + (L + pw / 2) + "\" y=\"" + (H - 2) + "\" "
    + "text-anchor=\"middle\">wavelength (nm)</text>";
  return "<svg width=\"" + W + "\" height=\"" + H + "\" viewBox=\"0 0 " + W + " " + H
    + "\" xmlns=\"http://www.w3.org/2000/svg\" class=\"mat-svg\" data-axes=\""
    + (f.axes || []).join("/") + "\"><defs>" + defs + "</defs>" + body + xl + "</svg>";
}

export function plotSvg(fits, mode, band, view, width, quantity) {
  const W = width || 520;
  const parts = [];
  for (const f of fits || []) {
    const xs = (f.wl || []).map((w) => w * 1e9);
    const dmin = xs.length ? Math.min(...xs) : 0;
    const dmax = xs.length ? Math.max(...xs) : 1;
    let v = view;
    if (!v) {
      let xr = Array.isArray(band) && band.length === 2
        ? [band[0] * 1e9, band[1] * 1e9] : [dmin, dmax];
      if (xr[1] < dmin || xr[0] > dmax) xr = [dmin, dmax];
      if (!(xr[1] > xr[0])) xr = [xr[0] - 1, xr[0] + 1];
      v = { xn: [xr[0], xr[1]], xk: [xr[0], xr[1]], yn: 1, yk: 1 };
    }
    parts.push(_blockSvg(f, mode, v, W, quantity));
  }
  return parts.join("");
}

/* 交互（Q96）：n（上）/ k（下）两面板各自 x 范围与 y 缩放；滚轮 / 框选只
 * 作用光标（框）所在面板；双击复位。 */
export function bindPlot(host, plot) {
  if (!host || host.dataset.plotBound) return;
  host.dataset.plotBound = "1";
  const base = () => {
    const f0 = (plot.fits || [])[0];
    const xs = ((f0 && f0.wl) || []).map((w) => w * 1e9);
    const b = Array.isArray(plot.band) ? plot.band : null;
    let lo = b ? b[0] * 1e9 : (xs.length ? Math.min(...xs) : 0);
    let hi = b ? b[1] * 1e9 : (xs.length ? Math.max(...xs) : 1);
    if (!(hi > lo)) hi = lo + 1;
    return { xn: [lo, hi], xk: [lo, hi], yn: 1, yk: 1 };
  };
  let view = base();
  const measure = () => Math.max(320, Math.floor(host.clientWidth || 520));
  let W = measure();
  const redraw = () => {
    host.innerHTML = plotSvg(plot.fits, plot.mode, plot.band, view, W,
      plot.quantity);
  };
  const geom = (svg) => {
    const r = svg.getBoundingClientRect();
    return { r, scale: (W || 520) / r.width };
  };
  const G = { L: 46, PW: W - 56, H: 400, T: 12, B: 28, GAPY: 28 };
  const ro = new ResizeObserver(() => {
    const w = measure();
    if (Math.abs(w - W) > 2) {
      W = w;
      G.PW = w - 56;
      redraw();
    }
  });
  ro.observe(host);
  const panelH = (G.H - G.T - G.B - G.GAPY) / 2;
  const NY0 = G.T, KY0 = G.T + panelH + G.GAPY;
  let sel = null;
  const clearSel = () => {
    if (sel && sel.box && sel.box.parentNode) sel.box.parentNode.removeChild(sel.box);
    sel = null;
  };
  host.addEventListener("mousedown", (e) => {
    const svg = e.target.closest("svg");
    if (!svg || e.button !== 0) return;
    const { r, scale } = geom(svg);
    sel = {
      svg, scale, left: r.left, top: r.top,
      x: e.clientX - r.left, y: e.clientY - r.top,
      box: document.createElement("div"),
    };
    sel.box.className = "plot-sel";
    sel.box.style.position = "absolute";
    sel.box.style.left = sel.x + "px";
    sel.box.style.top = sel.y + "px";
    sel.box.style.width = "0px";
    sel.box.style.height = "0px";
    host.appendChild(sel.box);
    e.preventDefault();
  });
  window.addEventListener("mousemove", (e) => {
    if (!sel) return;
    const x = e.clientX - sel.left, y = e.clientY - sel.top;
    sel.box.style.left = Math.min(sel.x, x) + "px";
    sel.box.style.top = Math.min(sel.y, y) + "px";
    sel.box.style.width = Math.abs(x - sel.x) + "px";
    sel.box.style.height = Math.abs(y - sel.y) + "px";
  });
  window.addEventListener("mouseup", (e) => {
    if (!sel) return;
    const { x: sx, y: sy, scale } = sel;
    const x1 = e.clientX - sel.left, y1 = e.clientY - sel.top;
    const w = Math.abs(x1 - sx), h = Math.abs(y1 - sy);
    clearSel();
    if (w < 8 || h < 8) return;
    const gx = Math.min(sx, x1) * scale, gx2 = Math.max(sx, x1) * scale;
    const gy = Math.min(sy, y1) * scale, gy2 = Math.max(sy, y1) * scale;
    const yr = Math.max(0.05, Math.min(4, (h * scale) / panelH));
    const setCol = (c) => {
      const xr = c === "n" ? view.xn : view.xk;
      const f0 = Math.min(1, Math.max(0, (gx - G.L) / G.PW));
      const f1 = Math.min(1, Math.max(0, (gx2 - G.L) / G.PW));
      if (f1 - f0 < 0.01) return;
      const nx0 = xr[0] + (xr[1] - xr[0]) * f0;
      const nx1 = xr[0] + (xr[1] - xr[0]) * f1;
      xr[0] = nx0;
      xr[1] = nx1;
      if (c === "n") view.yn = yr;
      else view.yk = yr;
    };
    /* 只缩框中心所在的面板（框边缘擦到另一面板不算）。 */
    const gyMid = (gy + gy2) / 2;
    if (gyMid >= NY0 && gyMid <= NY0 + panelH) setCol("n");
    else if (gyMid >= KY0 && gyMid <= KY0 + panelH) setCol("k");
    redraw();
  });
  host.addEventListener("dblclick", () => {
    view = base();
    redraw();
  });
}
