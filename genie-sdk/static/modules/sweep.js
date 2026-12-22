import { $, el, py } from "./util.js";
import { runAfterEdits } from "../core/ring.js";
import { edit } from "../views/kit.js";
import { cfg, selection, toast } from "./state.js";
import { getSweeps } from "./app.js";
import { FormPanel } from "../views/form.js";

const valuesHint = "Enter a comma-separated list or start:stop:count.";
// Only the unfinished insertion row survives a repaint of the same card.
// Existing values come from the current definition and its visible fields.
let draft = null;

function parseSweepValues(text) {
  const t = String(text ?? "").trim();
  const range = t.includes(":");
  const tokens = t.split(range ? ":" : ",").map((v) => v.trim());
  if (tokens.some((v) => !v || !Number.isFinite(Number(v)))) return { err: valuesHint };
  if (!range) {
    if (tokens.length > cfg.sweep_point_limit)
      return { err: "Use at most " + cfg.sweep_point_limit + " values." };
    return { values: tokens.map(Number) };
  }
  if (tokens.length !== 3) return { err: valuesHint };
  const [a, b, n] = tokens.map(Number);
  if (!Number.isInteger(n) || n < 1 || n > cfg.sweep_point_limit)
    return { err: "Use a whole number of points from 1 to " + cfg.sweep_point_limit + "." };
  const values = Array.from({ length: n }, (_, i) =>
    i === 0 ? a : i === n - 1 ? b : a + (b - a) * i / (n - 1));
  return values.every(Number.isFinite) ? { values } : { err: "Use a smaller range." };
}

export function renderSweepPane(name) {
  const c = $("config-content");
  if (!c) return;
  c.replaceChildren();
  const current = cfg?.sweeps?.[name];
  if (!current) {
    c.appendChild(el("div", "pane-empty", "Select a sweep in Study."));
    return;
  }

  const body = el("div", "pane-body");
  const head = el("div", "sec-head", "Sweep · " + name);
  head.appendChild(FormPanel._plotBtn("sweep", "sweep." + name, name));
  body.appendChild(head);
  if (draft?.owner !== selection || draft.name !== name || draft.path !== cfg.doc?.path)
    draft = { owner: selection, name, path: cfg.doc?.path, param: "", text: "" };
  const ghost = draft;
  const params = Object.keys(cfg.parameters || {});
  let axes = { ...current.parameters };
  const keys = Object.keys(axes);
  const available = params.filter((p) => !keys.includes(p));
  const addr = py("sweep." + name);
  const commit = (field, value) => edit("genie.set(" + addr + ", " + field + "=" + py(value) + ")");
  function valuesCell(k) {
    const cell = { kind: "str", path: "sweep.values." + k, aria: "Values of " + k };
    // A vector or string is a single point. Joining then parsing it as
    // comma-separated numbers changes both the data and the job count.
    if (!axes[k].every(Number.isFinite))
      return { ...cell, value: py(axes[k]), hint: "Edit vector or text values in the script." };
    return { ...cell, value: axes[k].join(", "), hint: valuesHint,
      validate: (t) => parseSweepValues(t).err,
      onSet: (t) => {
        axes[k] = parseSweepValues(t).values;
        commit("parameters", axes);
      } };
  }
  const rows = keys.map((k) => ({
    cells: [
      { kind: "select", path: "sweep.axis." + k, value: k,
        options: [k, ...available], aria: "Axis parameter " + k,
        onPick: (v) => {
          if (!v || v === k) return;
          axes = Object.fromEntries(Object.entries(axes).map(([key, values]) =>
            [key === k ? v : key, values]));
          commit("parameters", axes);
        } },
      valuesCell(k),
    ],
  }));

  function addAxis() {
    if (!ghost.param || !ghost.text) return;
    const p = parseSweepValues(ghost.text);
    if (p.err) return;
    axes[ghost.param] = p.values;
    ghost.param = ghost.text = "";
    commit("parameters", axes);
  }

  if (available.length) rows.push({ cells: [
    { kind: "select", path: "sweep.new.param", value: ghost.param,
      options: [""].concat(available), unsetLabel: "Add parameter…", aria: "New axis parameter",
      onPick: (v) => { ghost.param = v; addAxis(); } },
    { kind: "str", path: "sweep.new.values", value: ghost.text,
      hint: valuesHint, aria: "New axis values",
      validate: (t) => t.trim() ? parseSweepValues(t).err : null,
      onSet: (t) => { ghost.text = t.trim(); addAxis(); } },
  ] });

  const table = {
    type: "table", caption: "Values can be a list or start:stop:count.",
    cols: [{ label: "Parameter" }, { label: "Values" }], rows, min: 90,
    deleteRow: keys.length > 1 ? {
      max: keys.length, title: "Remove this axis",
      onClick: (i) => {
        delete axes[keys[i]];
        commit("parameters", axes);
      },
    } : null,
  };
  const sections = [
    { type: "section", key: "sweep-axes", title: "Axes", open: true,
      items: [rows.length ? table : { type: "note", text: "Add a parameter under Models → Parameters to create an axis." }] },
    { type: "section", key: "sweep-mode", title: "Definition", open: true, items: [
      { type: "row", label: "Mode", controls: [{
        kind: "select", path: "sweep.mode", value: current.mode, options: ["product", "zip"],
        onPick: (v) => commit("mode", v) }] },
      { type: "row", label: "On failure", controls: [{
        kind: "select", path: "sweep.on_failure", value: current.on_failure, options: ["continue", "abort"],
        onPick: (v) => commit("on_failure", v) }] },
    ] },
    { type: "section", key: "sweep-run", title: "Run", open: true, items: [
      { type: "row", controls: [{ kind: "button", text: "Run sweep", cls: "mini",
        onClick: runSelected }] },
    ] },
  ];

  FormPanel.renderPage({ sections }, body);
  c.appendChild(body);
  _renderSweepAccounts(body, name);

  // Capture this card before blur acknowledgements can repaint it. Set and
  // run still share one exec. A draft for another sweep is never consulted.
  function runSelected() {
    const invalid = body.querySelector('[aria-invalid="true"]');
    if (invalid) {
      invalid.focus();
      toast("Correct the highlighted value before running.", "err");
      return;
    }
    if (ghost.param || ghost.text) {
      toast("Complete the new axis or clear both cells.", "warn");
      return;
    }
    if (!Object.keys(axes).length) {
      toast("Add at least one axis to run this sweep.", "warn");
      return;
    }
    const fields = Object.fromEntries([...body.querySelectorAll("[data-path]")]
      .map((f) => [f.dataset.path, f]));
    const parameters = { ...axes };
    for (const k of keys) {
      const parameter = fields["sweep.axis." + k].value;
      if (!Object.hasOwn(parameters, parameter)) continue;
      const input = fields["sweep.values." + k];
      if (input.readOnly) continue;
      const parsed = parseSweepValues(input.value);
      if (parsed.err) {
        FormPanel._reject(input, parsed.err);
        input.focus();
        return;
      }
      parameters[parameter] = parsed.values;
    }
    const code = "genie.set(" + addr + ", parameters=" + py(parameters)
      + ", mode=" + py(fields["sweep.mode"].value)
      + ", on_failure=" + py(fields["sweep.on_failure"].value) + ")\n"
      + "genie.run_sweep(" + py(name) + ")";
    runAfterEdits(code, { echo: true }).catch((e) => toast(e.message, "err"));
  }
}

function _renderSweepAccounts(body, name) {
  const wrap = document.createElement("div");
  wrap.className = "sweep-accounts";
  const head = document.createElement("div");
  head.className = "sec-head";
  head.textContent = "Runs on disk";
  wrap.appendChild(head);
  const refresh = document.createElement("button");
  refresh.className = "mini";
  refresh.type = "button";
  refresh.textContent = "Refresh";
  head.appendChild(refresh);
  const list = document.createElement("div");
  list.className = "sweep-acc-list";
  wrap.appendChild(list);
  body.appendChild(wrap);

  async function load() {
    list.textContent = "";
    try {
      const r = await getSweeps();
      const sweeps = ((r && r.sweeps) || []).filter(
        (sw) => sw.name === name);
      if (!sweeps.length) {
        list.className = "pane-empty";
        list.textContent = "No saved runs for this sweep.";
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
        cnt.textContent = sw.done + " of " + sw.total + " finished"
          + (sw.failed ? " · " + sw.failed + " failed" : "");
        const pts = document.createElement("span");
        pts.className = "sweep-acc-pts";
        const jobs = (sw.jobs || []).slice().sort((a, b) => (a.i || 0) - (b.i || 0));
        for (const j of jobs) {
          const retry = ["none", "failed", "killed", "canceled"].includes(j.state || "none");
          const cell = document.createElement(retry ? "button" : "span");
          cell.className = "sweep-pt st-" + (j.state || "none");
          cell.textContent = j.state === "done" ? "✓"
            : (j.state === "failed" || j.state === "killed" || j.state === "canceled") ? "✗" : "–";
          cell.title = "Point " + j.i + " · " + (j.state || "not run")
            + (retry ? " · Run this point" : "");
          cell.setAttribute("aria-label", cell.title);
          if (cell.tagName === "BUTTON") {
            cell.type = "button";
            cell.addEventListener("click", () => {
              const code = "genie.run_sweep(" + py(sw.name) + ", points=[" + (j.i) + "])";
              runAfterEdits(code, { echo: true }).catch((e) =>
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
      list.textContent = "Could not load saved runs. " + (e && e.message ? e.message : e);
    }
  }
  refresh.addEventListener("click", load);
  load();
}
