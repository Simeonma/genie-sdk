"use strict";

import { submitEdit } from "../core/ring.js";
import { modal, btn, selectTable } from "../core/modal.js";
import { getCfg } from "../modules/state.js";
import { el, mintName, py, reservedName } from "../modules/util.js";
import { matColor } from "./scene3d.js";

// The worker publishes a complete list on open, import and deletion.
let _libCtl = null;
export function ingestMatlib(data) {
  if (Array.isArray(data?.materials)) _libCtl?.onRows(data.materials);
}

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

export function openLibraryDialog(addToModel) {
  let editMode = false;
  let editName = null, editType = null, editBody = null;
  let saving = false;
  let loading = false;
  let entries = [];
  const previews = new Map();
  const w = modal("Material library", { wide: true, canClose: () => {
    if (saving) return false;
    if (!editMode) return true;
    const edited = editName.value.trim() || [...editBody.querySelectorAll("input")].some((i) => i.value.trim());
    return !edited || window.confirm("Discard the unsaved material?");
  } });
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
  const controls = el("div", "lib-filters");
  const search = el("input", "dlg-input");
  search.type = "search";
  search.placeholder = "Search materials";
  search.setAttribute("aria-label", "Search materials");
  const source = el("select", "dlg-select");
  source.setAttribute("aria-label", "Filter by source");
  for (const [value, label] of [["", "All sources"], ["builtin", "Built-in"], ["user", "User"]]) {
    source.add(new Option(label, value));
  }
  const count = el("span", "lib-count");
  count.setAttribute("role", "status");
  w.root.querySelector(".dlg-title").after(count);
  controls.append(search, source);
  const list = el("div", "lib-list");
  left.append(controls, list);
  search.addEventListener("input", () => rebuild(currentName));
  source.addEventListener("change", () => rebuild(currentName));
  search.addEventListener("keydown", (event) => {
    if (["ArrowDown", "ArrowUp", "Enter"].includes(event.key)) tbl?.navigate(event);
  });
  w.root.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || event.isComposing || editMode || (!search.value && !source.value)) return;
    event.preventDefault();
    search.value = source.value = "";
    rebuild(currentName);
    search.focus();
  });
  search.focus();

  const COLS = ["Wavelength (µm)", "nx", "kx", "ny", "ky", "nz", "kz"];

  function note(text) {
    return el("div", "lib-empty", text);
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
      inp.setAttribute("aria-label", COLS[c] + ", row " + (r + 1));
      inp.disabled = c >= 3 && editType.value === "isotropic";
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

  // 末尾保底空行：最后一行有值就再长一行（表格"自动向下扩展"）。
  function ensureTrailingRow(tbody) {
    const rows = tbody.children;
    const last = rows[rows.length - 1];
    if (!last) { addEditRow(tbody); return; }
    const filled = [...last.querySelectorAll("input")]
      .some((i) => i.value.trim() !== "");
    if (filled) addEditRow(tbody);
  }

  // Excel 式块粘贴：从当前格开始铺，行列自动扩，已有值覆盖；单行/单列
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

  // 查看 / 添加共用同一套排版：Name + Type + 7 列表。查看只读、添加可编。
  function renderDetail(mode) {
    editMode = mode === "edit";
    left.classList.toggle("locked", editMode);
    left.inert = editMode;
    right.replaceChildren();
    right.scrollTop = 0;
    const pts = editMode ? null : previews.get(currentName);

    const bar = document.createElement("div");
    bar.className = "lib-mode";
    const nl = document.createElement("label");
    nl.textContent = "Name";
    const nameIn = document.createElement("input");
    nameIn.className = "dlg-input";
    nameIn.setAttribute("aria-label", "Material name");
    nameIn.placeholder = editMode ? "e.g. MyFilm" : "";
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
    typeSel.setAttribute("aria-label", "Material type");
    for (const t of ["isotropic", "anisotropic"]) {
      const o = document.createElement("option");
      o.value = t;
      o.textContent = t;
      typeSel.appendChild(o);
    }
    if (editMode) {
      typeSel.value = "isotropic";
    } else {
      typeSel.value = !pts ? "" : pts.fits.length > 1 ? "anisotropic" : "isotropic";
      typeSel.disabled = true;
    }
    bar.appendChild(nl);
    bar.appendChild(nameIn);
    bar.appendChild(tl);
    bar.appendChild(typeSel);
    right.appendChild(bar);
    if (currentName && !editMode) {
      const target = modelName();
      if (target !== currentName)
        right.appendChild(el("div", "lib-hint", "Will be added to the model as " + target + "."));
    }

    const { table, tbody } = makeTable();
    const tableArea = el("div", "dlg-scroll");
    table.setAttribute("aria-label", "Refractive index and extinction coefficient by wavelength");
    tableArea.appendChild(table);
    right.appendChild(tableArea);

    if (editMode) {
      editName = nameIn;
      editType = typeSel;
      editBody = tbody;
      for (let i = 0; i < 5; i++) addEditRow(tbody);
      bindPaste(table, tbody);

      // isotropic：ny/ky/nz/kz 只读灰显，镜像 nx/kx 的值（Q77）。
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
      const hint = el("div", "lib-hint");
      tableArea.before(hint);
      const refreshHint = () => {
        const filled = [...tbody.rows].filter((row) => row.cells[0].firstChild.value.trim()).length;
        hint.textContent = filled && filled < 5
          ? "With fewer than 5 rows, the fit will be nearly constant."
          : "Paste columns from a spreadsheet or type the values below.";
      };
      table.addEventListener("input", () => { mirrorIso(); refreshHint(); });
      refreshHint();
      typeSel.addEventListener("change", () => {
        const iso = typeSel.value === "isotropic";
        lockIsoCols(iso);
        if (iso) mirrorIso();
      });
      nameIn.focus();
      return;
    }

    if (!currentName) {
      tableArea.appendChild(note("Select a material to see its n/k data."));
      return;
    }
    if (!pts) {
      requestPreview();
      tableArea.appendChild(note("Loading n/k data…"));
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

  function showError(message, field) {
    let alert = right.querySelector(".dlg-err");
    if (!alert) {
      alert = el("div", "dlg-err");
      alert.setAttribute("role", "alert");
      right.querySelector(".lib-mode").after(alert);
    }
    alert.textContent = message;
    if (field) {
      field.setAttribute("aria-invalid", "true");
      field.focus();
    }
  }

  right.addEventListener("input", () => {
    if (!editMode) return;
    right.querySelector(".dlg-err")?.remove();
    right.querySelector("[aria-invalid]")?.removeAttribute("aria-invalid");
  });

  async function changeLibrary(code, selectName) {
    if (saving) return;
    setSaving(true);
    try {
      // import_material and _library_delete both emit the new list before done.
      await submitEdit(code, { echo: true });
      if (w.root.isConnected) {
        if (selectName) search.value = source.value = "";
        rebuild(selectName);
      }
    } catch (err) {
      showError(err.message);
    } finally {
      setSaving(false);
    }
  }

  function setSaving(on) {
    saving = on;
    body.inert = w.acts.inert = on;
    w.root.setAttribute("aria-busy", String(on));
  }

  function saveNew() {
    const name = editName.value.trim();
    const iso = editType.value === "isotropic";
    if (!name) return showError("Enter a name for the material.", editName);
    const rows = [];
    for (const tr of editBody.children) {
      const fields = [...tr.querySelectorAll("input")].slice(0, iso ? 3 : 7);
      if (fields.every((i) => !i.value.trim())) continue;
      const nums = fields.map((i) => Number(i.value));
      const bad = fields.findIndex((i, k) => !i.value.trim() || !Number.isFinite(nums[k]));
      const line = "Row " + (tr.sectionRowIndex + 1) + " · ";
      if (bad >= 0) return showError(line + "Enter a number for " + COLS[bad] + ".", fields[bad]);
      if (nums[0] <= 0) return showError(line + "Wavelength must be positive.", fields[0]);
      rows.push(nums);
    }
    if (!rows.length) return showError("Enter at least one row of data.", editBody.querySelector("input"));
    return changeLibrary("genie.import_material(" + py(name) + ", " + py(rows)
      + ", mode=" + py(iso ? "iso" : "aniso") + ", wl_unit='um')", name);
  }

  // A library label is a file name. Only an addressable name may become a model object.
  function modelName() {
    const taken = new Set((getCfg()?.materials || []).map((m) => m.name));
    return /^[A-Za-z][A-Za-z0-9_-]*$/.test(currentName) && !reservedName(currentName)
      ? mintName(currentName, taken) : mintName("mat", taken, false);
  }

  const addBtn = btn("Add to model", true, addEntry);
  async function addEntry() {
    if (saving || !currentName || editMode) return;
    const name = modelName();
    const code = "genie.add_material(name=" + py(name) + ", type='library', "
      + "library=" + py(currentName) + ")\n"
      + "genie.set(" + py("material." + name) + ", band=(4e-7, 8e-7))";
    setSaving(true);
    try {
      if (await addToModel(code, showError)) w.close();
    } finally {
      setSaving(false);
    }
  }

  const delBtn = btn("Delete", false, () => {
    const entry = tbl?.selected()?.entry;
    if (saving || entry?.source !== "user") return;
    if (delPending !== entry.name) {
      delPending = entry.name;
      delBtn.textContent = "Delete " + entry.name + "?";
      delBtn.classList.add("danger");
      return;
    }
    changeLibrary("genie._library_delete(" + py(entry.name) + ")", null);
  });

  function onRow(r) {
    currentName = r?.entry.name || null;
    delPending = null;
    delBtn.textContent = "Delete";
    delBtn.classList.remove("danger");
    delBtn.disabled = r?.entry.source !== "user";
    addBtn.disabled = !currentName;
    renderDetail("view");
    renderActs();
  }

  function rebuild(selectedName) {
    const query = search.value.trim().toLowerCase();
    const matches = entries.filter((entry) => (!source.value || entry.source === source.value)
      && entry.name.toLowerCase().includes(query));
    count.textContent = matches.length === entries.length
      ? entries.length + " materials" : matches.length + " of " + entries.length + " materials";
    tbl = selectTable(
      [{ label: "Material" }, { label: "Color" }, { label: "Source" }],
      matches.map((entry) => ({
        cells: [entry.name, swatch(entry.name), entry.source === "user" ? "User" : "Built-in"],
        entry,
      })), onRow, addEntry);
    tbl.el.querySelector("table").setAttribute("aria-label", "Material library");
    list.replaceChildren(tbl.el);
    if (!matches.length) tbl.el.appendChild(note(entries.length
      ? "No matching materials. Clear the search or change the source." : "The local library is empty."));
    tbl.select(matches.findIndex((e) => e.name === selectedName));
  }

  // 底部按钮行：浏览 = Delete / New material / Add to model；添加 =
  function renderActs() {
    w.acts.innerHTML = "";
    if (editMode) {
      w.acts.appendChild(btn("Cancel", false, () => {
        rebuild(currentName);
        search.focus();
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

  // Read only the latest choice if the user moves through the list while
  // the worker is still fetching a previous preview.
  async function requestPreview() {
    const name = currentName;
    if (loading || !name || editMode || previews.has(name) || !w.root.isConnected) return;
    loading = true;
    try {
      await submitEdit("genie._material_points(" + py(name) + ")");
    } catch (err) {
      if (!editMode && name === currentName) {
        right.querySelector(".lib-empty")?.remove();
        showError(err.message);
      }
    } finally {
      loading = false;
      if (name !== currentName) requestPreview();
    }
  }

  _libCtl = {
    root: w.root,
    onRows(rows) {
      entries = rows;
      for (const name of previews.keys()) {
        if (!entries.some((e) => e.name === name)) previews.delete(name);
      }
      if (!saving && !editMode) rebuild(currentName);
    },
    onPoints(data) {
      previews.set(data.name, data);
      if (!editMode && data.name === currentName) renderDetail("view");
    },
  };
  w.root.addEventListener("close", () => {
    if (_libCtl?.root === w.root) _libCtl = null;
  });
  list.appendChild(note("Loading local material library…"));
  onRow(null);
  submitEdit("genie._material_library()").catch((err) => {
    list.replaceChildren(note(err.message));
  });
  return w;
}

const _fits = new Map();

function _close(a, b) {
  return Math.abs(a - b) <= 1e-9 * Math.max(1, Math.abs(a), Math.abs(b));
}

function _sameParams(p, meta) {
  if (!p || !meta) return false;
  const bandOk = Array.isArray(p.band) && p.band.length === 2
    ? (Array.isArray(meta.band) && meta.band.length === 2
      && _close(p.band[0], meta.band[0]) && _close(p.band[1], meta.band[1]))
    : (p.band == null && meta.band == null);
  return bandOk
    && _close(Number(p.tolerance ?? 0.1), Number(meta.tolerance ?? 0.1))
    && Number(p.max_poles ?? 10) === Number(meta.max_poles ?? 10)
    && (p.make_passive !== false) === (meta.make_passive !== false);
}

// 卡上画什么：参数匹配的缓存 → 有曲线画线、没曲线画散点；还没到货 = null。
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
  if (!data?.name) return;
  // Library previews live with the dialog. They must not replace a fitted
  // material of the same name in the active document.
  if (!data.params) return _libCtl?.onPoints(data);
  _fits.set(data.name, data);
  window.dispatchEvent(new CustomEvent("genie-matfit", { detail: data }));
}

// Retry an unavailable fit on the model card with bounded backoff.
const _pending = new Set();
const _retry = new Map();
function _fetchRetry(key, code, arrived, retry) {
  if (_pending.has(key)) return;
  const tries = _retry.get(key) || 0;
  if (tries > 20) return;
  _pending.add(key);
  // 预览与下一次参数编辑共用一个 worker。等到 done 再判断是否需要重取。
  submitEdit(code)
    .catch(() => {})
    .finally(() => {
      _pending.delete(key);
      if (arrived()) { _retry.delete(key); return; }
      _retry.set(key, tries + 1);
      setTimeout(retry, Math.min(1000 * 2 ** tries, 60000));
    });
}

export function requestMaterialFit(name, meta, addr) {
  const f = _fits.get(name);
  if (f && _sameParams(f.params, meta)) return;
  _fetchRetry(name, "genie.get(" + py(addr || ("material." + name)) + ", 'fit')",
    () => { const now = _fits.get(name); return !!(now && _sameParams(now.params, meta)); },
    () => requestMaterialFit(name, meta, addr));
}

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

// 图版式（像素）：n 上 k 下两面板，左边留刻度与栏名。
const PLOT = { H: 400, L: 46, R: 10, T: 12, B: 28, GAPY: 28 };
const PANEL_H = (PLOT.H - PLOT.T - PLOT.B - PLOT.GAPY) / 2;

// ε = (n+ik)² → ε′ = n²−k²、ε″ = 2nk（与拟合同一口径）；缺 k 的点按 0。
const _epsRe = (ns, ks) => ns.map((n, i) => { const k = ks[i] ?? 0; return n * n - k * k; });
const _epsIm = (ns, ks) => ns.map((n, i) => { const k = ks[i] ?? 0; return 2 * n * k; });

function _blockSvg(f, mode, view, W, quantity) {
  const { H, L, T, B, GAPY } = PLOT;
  const pw = W - L - PLOT.R;
  const panelH = PANEL_H;
  const xs = (f.wl || []).map((v) => v * 1e9);
  const isFit = mode === "fit";
  const perm = quantity === "permittivity";
  const eR = _epsRe(f.n || [], f.k || []), eI = _epsIm(f.n || [], f.k || []);
  const eRf = _epsRe(f.n_fit || [], f.k_fit || []), eIf = _epsIm(f.n_fit || [], f.k_fit || []);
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

// 交互（Q96）：n（上）/ k（下）两面板各自 x 范围与 y 缩放；滚轮 / 框选只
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
  const G = { L: PLOT.L, PW: W - PLOT.L - PLOT.R };
  const ro = new ResizeObserver(() => {
    const w = measure();
    if (Math.abs(w - W) > 2) {
      W = w;
      G.PW = w - PLOT.L - PLOT.R;
      redraw();
    }
  });
  ro.observe(host);
  const panelH = PANEL_H;
  const NY0 = PLOT.T, KY0 = PLOT.T + panelH + PLOT.GAPY;
  let sel = null;
  const clearSel = () => {
    if (sel && sel.box && sel.box.parentNode) sel.box.parentNode.removeChild(sel.box);
    sel = null;
  };
  host.addEventListener("pointerdown", (e) => {
    const svg = e.target.closest("svg");
    if (!svg || e.button !== 0 || !e.isPrimary) return;
    host.setPointerCapture(e.pointerId);
    const { r, scale } = geom(svg);
    sel = {
      id: e.pointerId, scale, left: r.left, top: r.top,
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
  host.addEventListener("pointermove", (e) => {
    if (sel?.id !== e.pointerId) return;
    const x = e.clientX - sel.left, y = e.clientY - sel.top;
    sel.box.style.left = Math.min(sel.x, x) + "px";
    sel.box.style.top = Math.min(sel.y, y) + "px";
    sel.box.style.width = Math.abs(x - sel.x) + "px";
    sel.box.style.height = Math.abs(y - sel.y) + "px";
  });
  host.addEventListener("lostpointercapture", clearSel);
  host.addEventListener("pointerup", (e) => {
    if (sel?.id !== e.pointerId) return;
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
    // 只缩框中心所在的面板（框边缘擦到另一面板不算）。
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
