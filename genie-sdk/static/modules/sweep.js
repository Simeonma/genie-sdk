import { $, py } from "./util.js";
import { exec } from "../core/bus.js";
import { cfg, toast } from "./state.js";
import { getSweeps } from "./app.js";
import { FormPanel } from "../views/form.js";
"use strict";
/* modules/sweep.js — 扫参卡（Q10 三动词的面；L-37/M2 接线）
 *
 * 数据源 = 快照 `cfg.sweeps`（具名定义 `{name: {parameters, mode,
 * on_failure}}`，exec.py gui_snapshot 提供）——GUI 零业务事实：
 *  - 读：定义与点值只来自快照；**选择在树里**（Study ▸ Sweep ▸ <名>，
 *    点定义才进本卡）；名字树上双击改（走 `set(addr, name=…)`）。
 *  - 写：唯一写腿 `genie.set('sweep.<name>', parameters=…, mode=…,
 *    on_failure=…)`；新建归工具栏 Study ▸ Sweep、删除归树上 ✕
 *    ——一个动作一个入口，本卡开第二个就算重复。
 *  - 跑：Run 把「当前表里的值」+ 定义合成一条 exec
 *    → `genie.run_sweep(name)`。中途进度 = 右下运行浮窗的行长
 *    （result.js runRows——一行一个作业，2026-12-06 起扫参不再有
 *    本页自己的状态行）；本页状态行只留提交回执/错误。
 * 值口径（唯一）：逗号分隔的数字列表；`起始:结束:点数` 是**输入糖**，
 * 就地展开成列表再写——文档里永远只有列表（不制造第二种数据形态）。
 * 扫参曲线（按点取数画图）已由 Q68 接上：卡片 Plot → Visualize 面板。 */

export const sweepState = {
  sel: "",              // 当前编辑的扫参名（面板态，不落档）
  status: "",
  values: {},           // {name: "输入框里的值文本"} —— 录入即更，Run 的真相
  ghost: { param: "", text: "" },   // 表底新建行的两格草稿
  _statusEl: null,
};

export function sweepUpdateControls() {
  const st = sweepState._statusEl;
  if (st) st.textContent = sweepState.status || "";
}

/* ── 值文本 → 列表（唯一入口；`a:b:n` = 等分糖，就地展开）── */
export function parseSweepValues(text) {
  const t = String(text == null ? "" : text).trim();
  if (!t) return { err: "empty" };
  if (t.split(":").length === 3) {
    const p = t.split(":").map((s) => Number(String(s).trim()));
    if (p.some((x) => !isFinite(x))) return { err: "range needs 3 numbers" };
    const [a, b, n0] = p;
    const n = Math.round(n0);
    if (!(n >= 1)) return { err: "point count must be >= 1" };
    const out = [];
    for (let i = 0; i < n; i++) out.push(n === 1 ? a : a + (b - a) * i / (n - 1));
    return { values: out };
  }
  const parts = t.split(",").map((s) => Number(s.trim()));
  if (!parts.length || parts.some((x) => !isFinite(x)))
    return { err: "comma-separated numbers" };
  return { values: parts };
}

function fmtValues(v) {
  return (v || []).join(", ");
}

function sweepDefs() {
  return (cfg && cfg.sweeps) || {};
}

function writeDef(name, def) {
  return exec("genie.set(" + py("sweep." + name) + ", parameters="
    + py(def.parameters) + ", mode=" + py(def.mode)
    + ", on_failure=" + py(def.on_failure) + ")", { echo: false });
}

function currentDef() {
  const defs = sweepDefs();
  const d = defs[sweepState.sel];
  if (!d) return null;
  const parameters = {};
  for (const k of Object.keys(d.parameters || {})) {
    const raw = sweepState.values[k];
    if (raw != null) {
      const p = parseSweepValues(raw);
      if (p.err) return null;          /* 表里有非法值：Run 响亮拒（下面）
                                          ——这里只回 null 让调用方说 */
      parameters[k] = p.values;
    } else {
      parameters[k] = d.parameters[k];
    }
  }
  return { parameters,
           mode: d.mode || "product",
           on_failure: d.on_failure || "continue" };
}

/* ── 页面 ─────────────────────────────────────────────────────────── */

export function renderSweepPane() {
  const c = $("config-content");
  if (!c) return;
  c.textContent = "";
  const body = document.createElement("div");
  body.className = "pane-body";
  const defs = sweepDefs();
  const names = Object.keys(defs);
  if (!sweepState.sel || !Object.prototype.hasOwnProperty
      .call(defs, sweepState.sel)) {
    sweepState.sel = names[0] || "";
    sweepState.values = {};
    sweepState.ghost = { param: "", text: "" };
  }
  const params = Object.keys((cfg && cfg.parameters) || {});
  const sections = [];
  const cur = defs[sweepState.sel] || null;

  /* 卡头 = 选中的定义名（选择在树里：Study ▸ Sweep ▸ <名>） */
  const head = document.createElement("div");
  head.className = "sec-head";
  head.textContent = cur ? "Sweep · " + sweepState.sel : "Sweep";
  if (cur) head.appendChild(FormPanel._plotBtn(
    "sweep", "sweep." + sweepState.sel, sweepState.sel));
  body.appendChild(head);

  if (!cur) {
    const note = document.createElement("div");
    note.className = "pane-empty";
    note.textContent = names.length
      ? "在左边的 Study ▸ Sweep 里选一个定义"
      : "还没有扫参定义——工具栏 Study ▸ Sweep 建一个，名字在树上双击可改";
    body.appendChild(note);
    c.appendChild(body);
    _renderSweepAccounts(body, sweepState.sel);
    return;
  }

  /* 2) 轴表（已有轴 + 表底一行空行；空行两格都填好即建轴） */
  const axes = (defs[sweepState.sel] || {}).parameters || {};
  const axisKeys = Object.keys(axes);
  const rows = axisKeys.map((k) => ({
    cells: [
      { kind: "select", value: k, options: params, aria: "Axis parameter " + k,
        onPick: (v) => {
          const defs2 = sweepDefs()[sweepState.sel];
          const cur = (defs2 && defs2.parameters) || {};
          if (!v || v === k) return;
          if (Object.prototype.hasOwnProperty.call(cur, v)) {
            toast("参数 " + v + " 已经是另一条轴", "err");
            return;
          }
          const next = {};
          for (const kk of Object.keys(cur))
            next[kk === k ? v : kk] = cur[kk];
          writeDef(sweepState.sel, {
            parameters: next,
            mode: defs2.mode || "product",
            on_failure: defs2.on_failure || "continue",
          }).catch((e) => toast(String(e.message || e), "err"));
        } },
      { kind: "str", value: fmtValues(axes[k]),
        hint: "逗号列表，或 起始:结束:点数",
        aria: "Values of " + k,
        validate: (t) => parseSweepValues(t).err || null,
        onSet: (t) => {
          const p = parseSweepValues(t);
          if (p.err) return;
          const defs2 = sweepDefs()[sweepState.sel];
          const cur = Object.assign({}, (defs2 && defs2.parameters) || {});
          cur[k] = p.values;
          sweepState.values[k] = t;
          writeDef(sweepState.sel, {
            parameters: cur,
            mode: defs2.mode || "product",
            on_failure: defs2.on_failure || "continue",
          }).catch((e) => toast(String(e.message || e), "err"));
        } },
    ],
  }));
  rows.push({
    cells: [
      { kind: "select", value: sweepState.ghost.param,
        options: [""].concat(params), aria: "New axis parameter",
        onPick: (v) => {
          sweepState.ghost.param = v || "";
          maybeAddAxis();
        } },
      { kind: "str", value: sweepState.ghost.text,
        hint: "逗号列表，或 起始:结束:点数",
        aria: "New axis values",
        validate: (t) => (String(t || "").trim()
          ? parseSweepValues(t).err || null : null),
        onSet: (t) => {
          sweepState.ghost.text = String(t || "");
          maybeAddAxis();
        } },
    ],
  });
  function maybeAddAxis() {
    const g = sweepState.ghost;
    if (!g.param) return;
    const p = parseSweepValues(g.text);
    if (p.err) return;
    const defs2 = sweepDefs()[sweepState.sel];
    if (!defs2) return;
    const cur = Object.assign({}, defs2.parameters || {});
    if (Object.prototype.hasOwnProperty.call(cur, g.param)) {
      toast("参数 " + g.param + " 已经是另一条轴", "err");
      return;
    }
    cur[g.param] = p.values;
    sweepState.ghost = { param: "", text: "" };
    writeDef(sweepState.sel, {
      parameters: cur,
      mode: defs2.mode || "product",
      on_failure: defs2.on_failure || "continue",
    }).catch((e) => toast(String(e.message || e), "err"));
  }
  if (sweepState.sel) {
    sections.push({ type: "section", key: "sweep-axes", title: "Axes",
      open: true, items: [{
        type: "table",
        caption: "Parameters swept · values: comma list, or start:stop:count",
        cols: [{ label: "Parameter" }, { label: "Values" }],
        rows,
        min: 90,
        deleteRow: {
          max: axisKeys.length - 1,     /* 最后一条轴不给 ✕（空定义非法） */
          title: "Remove this axis",
          onClick: (i) => {
            const k = axisKeys[i];
            if (!k) return;
            const defs2 = sweepDefs()[sweepState.sel];
            const cur = Object.assign({}, (defs2 && defs2.parameters) || {});
            delete cur[k];
            delete sweepState.values[k];
            writeDef(sweepState.sel, {
              parameters: cur,
              mode: defs2.mode || "product",
              on_failure: defs2.on_failure || "continue",
            }).catch((e) => toast(String(e.message || e), "err"));
          },
        },
      }] });
    const d = defs[sweepState.sel];
    sections.push({ type: "section", key: "sweep-mode", title: "Definition",
      open: true, items: [
        { type: "row", label: "Mode",
          controls: [{ kind: "select", value: d.mode || "product",
            options: ["product", "zip"],
            onPick: (v) => writeDef(sweepState.sel, {
              parameters: d.parameters || {}, mode: v,
              on_failure: d.on_failure || "continue" })
              .catch((e) => toast(String(e.message || e), "err")) }] },
        { type: "row", label: "On failure",
          controls: [{ kind: "select", value: d.on_failure || "continue",
            options: ["continue", "abort"],
            onPick: (v) => writeDef(sweepState.sel, {
              parameters: d.parameters || {}, mode: d.mode || "product",
              on_failure: v })
              .catch((e) => toast(String(e.message || e), "err")) }] },
      ] });
  }

  /* 3) Run（新建归工具栏 Study ▸ Sweep；删除归树上 ✕ ——一个动作一个入口） */
  sections.push({ type: "section", key: "sweep-run", title: "Run",
    open: true, items: [{ type: "row",
      controls: [
        { kind: "button", text: "▶ Run sweep", cls: "mini",
          onClick: () => runSelected() },
      ] }] });

  FormPanel.renderPage({ sections }, body);
  c.appendChild(body);

  const status = document.createElement("div");
  status.className = "note";
  status.style.marginTop = "8px";
  body.appendChild(status);
  sweepState._statusEl = status;
  sweepUpdateControls();

  _renderSweepAccounts(body, sweepState.sel);
}

/* Run：表里的值 + 定义合成一条 exec（只 set + run——定义不存在就拒，
 * 新建归工具栏 Study ▸ Sweep 一个入口）。失败上终端红行 + 本页状态行。 */
function runSelected() {
  const name = sweepState.sel;
  if (!name) { toast("先选一个扫参", "err"); return; }
  if (!Object.prototype.hasOwnProperty.call(sweepDefs(), name)) {
    toast("扫参定义不存在——先在工具栏 Study ▸ Sweep 建一个", "err");
    return;
  }
  const def = currentDef();
  if (!def) { toast("轴值有非法项（逗号列表 / 起始:结束:点数）", "err"); return; }
  if (!Object.keys(def.parameters).length) {
    toast("至少一条轴", "err");
    return;
  }
  const code = "genie.set(" + py("sweep." + name) + ", parameters="
    + py(def.parameters) + ", mode=" + py(def.mode)
    + ", on_failure=" + py(def.on_failure) + ")\n"
    + "genie.run_sweep(" + py(name) + ")";
  sweepState.status = "已提交…";
  sweepUpdateControls();
  exec(code, { echo: true }).catch((e) => {
    sweepState.status = "✗ " + String(e.message || e);
    sweepUpdateControls();
  });
}

/* 这个定义的盘上账（目录名 = 定义名；`GET /sweeps` 只读 index.json）。
 * 按名过滤：卡片只说自己那一次/几次跑的结果，不当全局库存。 */
export function _renderSweepAccounts(body, name) {
  const wrap = document.createElement("div");
  wrap.className = "sweep-accounts";
  const head = document.createElement("div");
  head.className = "sec-head";
  head.textContent = "Runs on disk";
  wrap.appendChild(head);
  const bar = document.createElement("div");
  bar.className = "tbl-actions";
  const refresh = document.createElement("button");
  refresh.className = "mini";
  refresh.type = "button";
  refresh.textContent = "刷新";
  bar.appendChild(refresh);
  wrap.appendChild(bar);
  const list = document.createElement("div");
  list.className = "sweep-acc-list";
  wrap.appendChild(list);
  body.appendChild(wrap);

  async function load() {
    list.textContent = "";
    try {
      const r = await getSweeps();
      const sweeps = ((r && r.sweeps) || []).filter(
        (sw) => !name || sw.name === name);
      if (!sweeps.length) {
        list.className = "pane-empty";
        list.textContent = name
          ? "这个扫参还没有跑过——parameter_sweep_" + name + "/ 跑完才出现"
          : "还没有扫参账——跑一次扫参后 parameter_sweep_<名>/ 出现在这里";
        return;
      }
      list.className = "sweep-acc-list";
      for (const sw of sweeps) {
        const row = document.createElement("div");
        row.className = "sweep-acc-row";
        const nm = document.createElement("span");
        nm.className = "sweep-acc-name";
        nm.textContent = sw.name;
        const cnt = document.createElement("span");
        cnt.className = "sweep-acc-cnt";
        cnt.textContent = sw.total + " 点 · ✓" + sw.done
          + (sw.failed ? " · ✗" + sw.failed : "");
        /* 每点一格（状态住点档跑史，Q133）：✓ done · ✗ failed/killed ·
         * – 未跑/在跑。失败格可点 = 重跑该点（run_sweep(name, points=[i])，
         * 不是新动词）。 */
        const pts = document.createElement("span");
        pts.className = "sweep-acc-pts";
        const jobs = (sw.jobs || []).slice().sort((a, b) => (a.i || 0) - (b.i || 0));
        for (const j of jobs) {
          const cell = document.createElement(j.state === "done" ? "span" : "button");
          cell.className = "sweep-pt st-" + (j.state || "none");
          cell.textContent = j.state === "done" ? "✓"
            : (j.state === "failed" || j.state === "killed" || j.state === "canceled") ? "✗" : "–";
          cell.title = "point " + j.i + " · " + (j.state || "not run")
            + (j.state !== "done" ? "\nclick to re-run this point" : "");
          if (cell.tagName === "BUTTON") {
            cell.type = "button";
            cell.addEventListener("click", () => {
              const code = "genie.run_sweep(" + py(sw.name) + ", points=[" + (j.i) + "])";
              exec(code, { echo: true }).catch((e) =>
                toast("✗ " + String(e.message || e), "err"));
            });
          }
          pts.appendChild(cell);
        }
        row.appendChild(nm);
        row.appendChild(cnt);
        row.appendChild(pts);
        list.appendChild(row);
      }
    } catch (e) {
      list.className = "pane-empty";
      list.textContent = "读扫参账失败：" + (e && e.message ? e.message : e);
    }
  }
  refresh.addEventListener("click", load);
  load();
}
