// modules/inspector.js — 检查器（FormPanel 只读驱动 + 参数面板 + 选中路由）。ES module：依赖经 import。
import { $, el, mintName, py, reservedName } from "./util.js";
import { edit } from "../views/kit.js";
import { FormPanel } from "../views/form.js";
import { attachCodeEditor } from "../views/codeedit.js";
import { cfg, selection, setSelection, treeGroupOpen, timeSolver, toast } from "./state.js";
import { highlightSelection, updateScene } from "./scene.js";
import { Dock } from "./dock.js";
import { renderSweepPane } from "./sweep.js";
import { renderTree } from "./tree.js";
import { modelStart, syncSolverTargets } from "./toolbar.js";

/* 代码卡 Inputs | Script 页签的激活态（按卡记忆；面板状态，不落档） */
const STRUCT_TAB = {};
/* 结构卡代码面的拖拽高度（按结构名记忆；面板状态，不落档） */
const STRUCT_CODE_H = {};

// 输入表的键名是标识符走关键字参数，否则 **{"k": v}。
const inputVal = (raw) => {
  const t = String(raw).trim();
  if (t !== "" && !isNaN(Number(t))) return Number(t);
  return t;
};
const commitTo = (addr) => (k, v) => edit(
  "genie.set(" + JSON.stringify(addr) + ", "
  + (/^[A-Za-z_]\w*$/.test(k)
    ? k + "=" + py(v)
    : "**{" + JSON.stringify(k) + ": " + py(v) + "}") + ")");

// 代码卡的 Inputs | Script 页签：激活态按 tabKey 记忆；返回当前页签与页签体。
function codeTabs(body, secKey, secTitle, tabKey, rerender) {
  const sec = FormPanel._msec(secKey, secTitle, false);
  body.appendChild(sec.head);
  body.appendChild(sec.body);
  const active = STRUCT_TAB[tabKey] || "inputs";
  const tabs = el("div", "pane-tabs");
  tabs.setAttribute("role", "tablist");
  for (const [id, label] of [["inputs", "Inputs"], ["script", "Script"]]) {
    const b = el("button", "pane-tab" + (active === id ? " active" : ""), label);
    b.type = "button";
    b.setAttribute("role", "tab");
    b.setAttribute("aria-selected", active === id ? "true" : "false");
    b.addEventListener("click", () => {
      STRUCT_TAB[tabKey] = id;
      rerender();                      /* 本卡重画（不动模型） */
    });
    tabs.appendChild(b);
  }
  sec.body.appendChild(tabs);
  const pane = el("div", "pane-tab-body");
  sec.body.appendChild(pane);
  return { active, pane };
}

// 代码页的动作行：一条 .frow 只装一颗 button.mini。
function actionRow(host, text, onClick) {
  const row = el("div", "frow");
  const b = el("button", "mini tb-add", text);
  b.type = "button";
  b.addEventListener("click", onClick);
  row.appendChild(b);
  host.appendChild(row);
  return b;
}

export function renderInspector() {
  syncSolverTargets();
  const { kind: k, i } = selection;
  if (!cfg || !k) {
    $("config-content").replaceChildren(modelStart());
    return;
  }
  if (k === "params") { renderParamsPane(); return; }
  // 扫参：树里 Study ▸ Sweep 是文件夹，点某个定义行才进卡
  if (k === "sweep") {
    const nm = Object.keys((cfg && cfg.sweeps) || {})[i];
    renderSweepPane(nm);
    return;
  }
  if (k === "analysis") { renderAnalysisPane(i); return; }     // 后处理配方：模型级具名对象
  if (k === "structure") { renderStructurePane(i); return; }   // 参数化结构组
  if (i == null) FormPanel.show(k);
  else FormPanel.showInstance(k, i);
}

export const PARAM_NUM_RE = /^[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$/;
/* 单位 SI 尺度（与协议 ``genie_protocol.expr._UNITS`` 的长度/时间/频率
 * 三族对齐）。GUI 要**立刻**给出 "0.5 µm = 5e-7"，不能等 resolved 回声
 * （displayCfg 是快照里的 resolved 副本）。 */
export const PARAM_UNIT_SCALE = {
  m: 1, mm: 1e-3, um: 1e-6, nm: 1e-9, pm: 1e-12,
  s: 1, ms: 1e-3, us: 1e-6, ns: 1e-9, ps: 1e-12, fs: 1e-15,
  Hz: 1, kHz: 1e3, MHz: 1e6, GHz: 1e9, THz: 1e12, PHz: 1e15,
};
export const PARAM_UNIT_SUFFIX_RE =
  /^([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*\[\s*([A-Za-z\u00b5\u03bc]+)\s*\]$/;
/* 裸后缀单独识别 → 就地提示改成方括号（别让它当表达式透传给服务端）。 */
export const PARAM_BARE_UNIT_RE =
  /^[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?\s*[A-Za-z\u00b5\u03bc]+$/;

export function _parseParamInput(text) {
  const t = String(text).trim();
  if (t === "") return { err: "Enter a value." };
  const m = t.match(PARAM_UNIT_SUFFIX_RE);
  if (m) {
    const num = m[1];
    const unit = m[2].replace(/[\u00b5\u03bc]/g, "u");
    const scale = PARAM_UNIT_SCALE[unit];
    if (scale == null) {
      return { err: "Unknown unit " + m[2] + ". Choose from "
               + Object.keys(PARAM_UNIT_SCALE).map((u) => u.replace(/^u/, "µ")).join(", ") + "." };
    }
    const si = Number(num) * scale;
    if (!Number.isFinite(si)) return { err: "Enter a finite value." };
    return { val: num + "[" + unit + "]", si };
  }
  if (PARAM_BARE_UNIT_RE.test(t)) {
    return { err: "Put units in brackets, for example 0.5[µm]." };
  }
  if (PARAM_NUM_RE.test(t)) {
    const n = Number(t);
    return Number.isFinite(n) ? { val: n, si: n } : { err: "Enter a finite value." };
  }
  return { val: t };                    /* 表达式：单位写进字面量 */
}

// Parameter addresses and expression identifiers must both accept the name.
function parameterNameError(name, names) {
  if (!name) return null;
  if (!/^[A-Za-z][A-Za-z0-9_]{0,63}$/.test(name))
    return "Start with a letter. Use up to 64 letters, digits or underscores.";
  if (reservedName(name))
    return name + " is reserved. Choose another name.";
  if (names.includes(name)) return "Parameter " + name + " already exists. Edit its value above.";
  return null;
}

export function renderParamsPane() {
  const c = $("config-content");
  if (!cfg) return;
  c.textContent = "";
  const body = el("div", "pane-body");
  const params = (cfg.parameters && typeof cfg.parameters === "object")
    ? cfg.parameters : {};
  const names = Object.keys(params);
  const setValue = (k, val) => edit(
    "genie.set(" + JSON.stringify("parameter." + k) + ", value="
    + py(val) + ")");
  const removeParam = (k) => edit(
    "genie.remove(" + JSON.stringify("parameter." + k) + ")",
    { echo: true });
  const createParam = (name, val, input) => {
    const key = name || mintName("param", new Set(names), false);
    return edit("genie.add_parameter(" + py(key) + ")\n"
      + "genie.set(" + py("parameter." + key) + ", value=" + py(val) + ")",
      { echo: true, input });
  };
  FormPanel.renderPage(PARAM_SCHEMA(names, params, setValue,
    removeParam, createParam), body);
  c.appendChild(FormPanel._card(
    FormPanel._objHead("params", "Parameters"), body));
}

// 参数卡：一张表（Name 只读 / Value 可编 / 行尾 ✕）。
export function PARAM_SCHEMA(names, params, setValue, removeParam,
                             createParam) {
  // One draft row. A pointer click on + can also commit the active input
  // before click fires. Keep the row locked until the worker acknowledges it.
  const submit = async (control, explicit = false) => {
    const grid = control.closest(".mtx");
    const name = grid.querySelector('[data-path="param.new.name"]');
    const value = grid.querySelector('[data-path="param.new.value"]');
    if (value.readOnly) return;
    const key = name.value.trim();
    const problem = parameterNameError(key, names);
    if (problem) return FormPanel._reject(name, problem);
    const text = value.value.trim();
    if (!text && !explicit) return;
    const parsed = _parseParamInput(text || "1");
    if (parsed.err) return FormPanel._reject(value, parsed.err);
    name.readOnly = value.readOnly = true;
    const done = await createParam(key, parsed.val, value);
    if (!grid.isConnected) return;
    name.readOnly = value.readOnly = false;
    if (done) name.value = value.value = "";
  };
  const commitDraft = (_, input) => submit(input);
  const rows = names.map((k) => ({ cells: [
    { kind: "str", path: "parameter." + k + ".name", value: k, aria: "Parameter " + k },
    { kind: "str", path: "parameter." + k + ".value", aria: "Value of " + k,
      value: params[k] == null ? "" : String(params[k]),
      hint: "Enter a number, a value with units such as 0.5[µm], or an expression such as d/4.",
      validate: (t) => _parseParamInput(t).err || null,
      onSet: (t) => {
        const p = _parseParamInput(t);
        if (!p.err) setValue(k, p.val);
      } },
  ] }));
  rows.push({ cells: [
    { kind: "str", path: "param.new.name", value: "",
      aria: "New parameter name", placeholder: "Name (optional)",
      hint: "Start with a letter or leave blank for an automatic name.",
      onSet: commitDraft },
    { kind: "str", path: "param.new.value", value: "",
      aria: "New parameter value", placeholder: "Enter value",
      hint: "Press Enter or leave the cell to add. Use + with an empty value for 1.",
      onSet: commitDraft },
  ] });
  return { sections: [{ type: "section", key: "params",
    title: "Global parameter settings", open: true, items: [
      { type: "table", caption: "",
        cols: [{ label: "Name" }, { label: "Value" }],
        rows,
        deleteRow: { title: "Delete parameter (expressions using it need separate handling)",
          max: names.length,
          insertTitle: "Add parameter",
          onClick: (i) => { if (names[i]) removeParam(names[i]); },
          onInsert: (button) => submit(button, true) },
      },
    ] }] };
}

// 后处理配方面板：签名 = 输入表，值住文档，写不跑。
export function renderAnalysisPane(i) {
  const c = $("config-content");
  const rec = (cfg && cfg.analysis || [])[i];
  if (!c) return;
  c.textContent = "";
  if (!rec) return;
  const name = rec.name;
  const addr = "analysis." + name;
  const setInput = commitTo(addr);
  const params = rec.params || [];
  const inputs = rec.inputs || {};
  const saveCode = (text) => edit(
    "genie.set(" + JSON.stringify(addr) + ", script=" + py(text) + ")");
  const body = el("div", "pane-body");

  const head = el("div", "sec-head", "Analysis · " + name);
  head.appendChild(FormPanel._plotBtn("analysis", addr, name));
  body.appendChild(head);
  body.appendChild(el("div", "pane-empty",
    "Define " + name + "(genie, …) to read existing results. Arguments appear in Inputs. "
    + "Return data with axes to plot it."));

  const { active, pane } = codeTabs(body, "an-tabs:" + name, "Analysis settings",
    "analysis:" + name, () => renderAnalysisPane(i));

  if (active === "inputs") {
    const rows = params.map((k) => ({ cells: [
      { kind: "str", path: "an." + name + "." + k + ".name", value: k },
      { kind: "str", path: "an." + name + "." + k + ".value",
        value: inputs[k] == null ? "" : String(inputs[k]),
        onSet: (t) => { setInput(k, inputVal(t)); } },
    ] }));
    FormPanel.renderPage({ sections: [{ type: "section",
      key: "an-inputs:" + name, title: "", headless: true, open: true,
      items: params.length ? [{
        type: "table", caption: "",
        cols: [{ label: "input" }, { label: "value" }],
        rows,
      }] : [{
        type: "note",
        text: "No inputs — the signature declares none.",
      }] }] }, pane);
  } else {
    const code = el("textarea", "analysis-code");
    code.value = rec.script || "";
    code.rows = 16;
    code.spellcheck = false;
    code.title = "Recipe = def " + name + "(genie, ...): — the header is "
      + "the input table; saved on blur";
    code.addEventListener("change", () => { saveCode(code.value); syncRun(); });
    pane.appendChild(code);
    const run = actionRow(pane, "Run analysis", () => {
      edit("_analysis_out = genie.run_analysis(" + JSON.stringify(name)
        + ")\nprint(_analysis_out)", { echo: true });
    });
    const syncRun = () => {
      const typed = code.value.trim();
      const hasCode = !!typed;
      const missing = params.filter((k) => inputs[k] == null);
      run.disabled = !hasCode || missing.length > 0;
      run.title = run.disabled
        ? (!hasCode ? "Add a function beginning with def " + name + "(genie, ...)"
          : "Enter values for " + missing.join(", ") + " in the Inputs tab.")
        : "Run this recipe on the latest results (genie.run_analysis)";
    };
    syncRun();
  }

  c.appendChild(body);
}

// 参数化结构组面板。
export function renderStructurePane(i) {
  const c = $("config-content");
  const rec = (cfg && cfg.structures || [])[i];
  if (!c) return;
  c.textContent = "";
  if (!rec) return;
  const name = rec.name;
  const addr = "structure." + name;
  const setInput = commitTo(addr);
  const body = el("div", "pane-body");

  // Position：三格一条写腿（镜像整组，避免连改两格互相覆盖）
  const pos = (rec.position || [0, 0, 0]).slice();
  const setPosCell = (k, v) => {
    pos[k] = v;
    edit("genie.set(" + JSON.stringify(addr) + ", position="
      + py(pos) + ")");
  };
  FormPanel.renderPage({ sections: [{ type: "section",
    key: "st-general:" + name, title: "General settings", open: true,
    items: [{
      type: "table", caption: "Position",
      cols: [{ label: "x", unit: "µm" }, { label: "y", unit: "µm" },
             { label: "z", unit: "µm" }],
      rows: [{ cells: [0, 1, 2].map((k) => ({
        kind: "num", unit: "len", path: "st." + name + ".pos." + k,
        value: pos[k], onSet: (v) => setPosCell(k, v),
      })) }],
    }] }] }, body);

  let scrollTarget = null;              /* 报错日志：挂上文档后再滚 */
  let editorSync = null;                /* 自增高编辑器：挂上文档后再量高 */
  const { active, pane } = codeTabs(body, "st-tabs:" + name, "Structure settings",
    "structure:" + name, () => renderStructurePane(i));

  if (active === "inputs") {
    const tabBody = el("div");
    tabBody.setAttribute("role", "tabpanel");
    const inputs = rec.inputs || {};
    const keys = (rec.params || []).length ? rec.params : Object.keys(inputs);
    const ghost = { name: "", value: "" };
    const maybeCreate = () => {
      if (!ghost.name || ghost.value === "") return;
      const k = ghost.name, v = ghost.value;
      ghost.name = "";
      ghost.value = "";
      setInput(k, inputVal(v));
    };
    const rows = keys.map((k) => ({ cells: [
      { kind: "str", path: "st." + name + "." + k + ".name", value: k },
      { kind: "str", path: "st." + name + "." + k + ".value",
        value: inputs[k] == null ? "" : String(inputs[k]),
        onSet: (t) => { setInput(k, inputVal(t)); } },
    ] }));
    rows.push({ cells: [
      { kind: "str", path: "st." + name + ".new.name", value: "",
        onSet: (t) => { ghost.name = t; maybeCreate(); } },
      { kind: "str", path: "st." + name + ".new.value", value: "",
        onSet: (t) => { ghost.value = t; maybeCreate(); } },
    ] });
    FormPanel.renderPage({ sections: [{ type: "section",
      key: "st-inputs:" + name, title: "", headless: true, open: true,
      items: [{
        type: "table", caption: "",
        cols: [{ label: "name" }, { label: "value" }],
        rows,
        deleteRow: { title: "Delete this parameter", max: keys.length,
          onClick: (j) => { if (keys[j]) setInput(keys[j], null); } },
      }] }] }, tabBody);
    pane.appendChild(tabBody);
  } else {
    const tabBody = el("div");
    tabBody.setAttribute("role", "tabpanel");
    const build = actionRow(tabBody, "Build structure", () => {
      edit("genie.build_structure(" + JSON.stringify(name) + ")",
        { echo: true });
    });
    build.title = "Rebuild this structure's products (genie.build_structure)";

    /* Build 日志：终端样式的只读输出区（代码框下方、抓手之后；没有
     * 输入行——它不是终端）。worker 记录每次 build 的结果行（成功 =
     * 产物数；失败 = 错误行），快照带回。 */
    const logLines = rec.log || [];
    const logBox = el("div", "struct-log");
    logBox.setAttribute("role", "log");
    logBox.setAttribute("aria-live", "polite");
    for (const ln of logLines) {
      logBox.appendChild(el("div", "struct-log-line"
        + (String(ln).startsWith("build failed") ? " err" : ""), ln));
    }
    if (!logLines.length) logBox.appendChild(el("div", "struct-log-line muted", "build output"));

    const codeCard = el("div", "code-card struct-code-card");
    const savedH = STRUCT_CODE_H[name];
    if (savedH) codeCard.style.height = savedH + "px";
    const ta = el("textarea", "code-editor");
    ta.spellcheck = false;
    ta.setAttribute("aria-label", "Structure function body");
    ta.value = rec.body || "";
    ta.addEventListener("change", () => {
      edit("genie.set(" + JSON.stringify(addr) + ", body="
        + py(ta.value) + ")", { input: ta });
    });
    codeCard.appendChild(el("div", "code-wrap")).appendChild(ta);
    tabBody.appendChild(codeCard);
    editorSync = attachCodeEditor(ta, { autoGrow: true });

    const grip = el("div", "struct-code-grip");
    grip.title = "Drag to resize the code area";
    grip.setAttribute("role", "separator");
    grip.setAttribute("aria-orientation", "horizontal");
    tabBody.appendChild(grip);
    grip.addEventListener("mousedown", (e) => {
      e.preventDefault();
      const startY = e.clientY;
      const startH = codeCard.getBoundingClientRect().height;
      const move = (ev) => {
        const h = Math.max(160, Math.min(900, startH + (ev.clientY - startY)));
        codeCard.style.height = h + "px";
      };
      const up = () => {
        document.removeEventListener("mousemove", move);
        document.removeEventListener("mouseup", up);
        STRUCT_CODE_H[name] =
          Math.round(codeCard.getBoundingClientRect().height);
      };
      document.addEventListener("mousemove", move);
      document.addEventListener("mouseup", up);
    });

    tabBody.appendChild(logBox);
    logBox.scrollTop = logBox.scrollHeight;
    /* 报错必须看得见：最后一行是失败时把日志滚进视口（等卡片挂上文档
     * 之后再滚——detached 元素 scrollIntoView 无效）。 */
    const lastLine = logLines[logLines.length - 1] || "";
    if (String(lastLine).startsWith("build failed")) scrollTarget = logBox;

    pane.appendChild(tabBody);
  }

  c.appendChild(FormPanel._card(
    FormPanel._objHead("structure", "Structure · " + name), body));
  if (editorSync) editorSync();   /* 挂上文档后再量高度 */
  if (scrollTarget) scrollTarget.scrollIntoView({ block: "nearest" });
}

export function selectObj(kind, i = null, reveal = false, owner) {
  const previous = timeSolver()?.id;
  setSelection(kind, i, owner);
  const timed = timeSolver();
  if (previous !== timed?.id) {
    const otherTab = document.querySelector("#tab-fdtd[aria-selected=true], #tab-dgtd[aria-selected=true]");
    if (otherTab && otherTab.dataset.page !== timed?.kind) $("tab-" + timed.kind)?.click();
    updateScene();
  }
  if (reveal) {
    if (kind === "materials" || kind === "geometry" || kind === "structure") {
      treeGroupOpen.models = true;
      treeGroupOpen[kind === "materials" ? "setup" : "structs"] = true;
    } else if (kind === "analysis") {
      treeGroupOpen.study = treeGroupOpen.analysis = true;
    } else {
      treeGroupOpen.solvers = true;
      if (timed) treeGroupOpen["solver:" + timed.name] = true;
    }
    if (!$("struct-panel").getClientRects().length) Dock.activatePanel("struct-panel");
  }
  renderTree(reveal);
  renderInspector();
  highlightSelection();
}
