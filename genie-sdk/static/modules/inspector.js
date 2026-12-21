// modules/inspector.js — 检查器（FormPanel 只读驱动 + 参数面板 + 选中路由）。ES module：依赖经 import。
import { $, el, fdtdConfig, mintName, py } from "./util.js";
import { exec } from "../core/bus.js";
import { FormPanel } from "../views/form.js";
import { attachCodeEditor } from "../views/codeedit.js";
import { cfg, inspectorSel, scene, setInspectorSel, setTreeSel, toast } from "./state.js";
import { renderSweepPane, sweepState } from "./sweep.js";
import { renderTree } from "./tree.js";

/* 代码卡 Inputs | Script 页签的激活态（按卡记忆；面板状态，不落档） */
const STRUCT_TAB = {};
/* 结构卡代码面的拖拽高度（按结构名记忆；面板状态，不落档） */
const STRUCT_CODE_H = {};

// 配方 / 结构组两张代码卡共用的写腿：存不下只报 toast；键名是标识符走关键字参数，否则 **{"k": v}。
const fail = () => toast("Save failed — see terminal", "err");
const inputVal = (raw) => {
  const t = String(raw).trim();
  if (t !== "" && !isNaN(Number(t))) return Number(t);
  return t;
};
const commitTo = (addr) => (k, v) => exec(
  "genie.set(" + JSON.stringify(addr) + ", "
  + (/^[A-Za-z_]\w*$/.test(k)
    ? k + "=" + py(v)
    : "**{" + JSON.stringify(k) + ": " + py(v) + "}") + ")",
  { echo: false }).catch(fail);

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
  let k = inspectorSel.kind, i = inspectorSel.i;
  if (k === "params") { renderParamsPane(); return; }
  // 扫参：树里 Study ▸ Sweep 是文件夹，点某个定义行才进卡
  if (k === "sweep") {
    const nm = Object.keys((cfg && cfg.sweeps) || {})[i];
    if (nm) sweepState.sel = nm;
    renderSweepPane();
    return;
  }
  if (k === "analysis") { renderAnalysisPane(i); return; }     // 后处理配方：模型级具名对象
  if (k === "structure") { renderStructurePane(i); return; }   // 参数化结构组
  // 多实例按稳定的求解器 ID 选中。删除或重排其他实例不会改写选中的地址。
  if (k === "rcwa") { FormPanel.showInstance(k, i); return; }
  const _list = (k) => (k === "source" || k === "monitor" || k === "port" || k === "mesh")
    ? (fdtdConfig(cfg)[k] || []) : (cfg[k] || []);
  if (i != null && !(_list(k))[i]) i = null;
  setInspectorSel({ kind: k, i });
  if (!cfg) {
    const c = $("config-content");
    c.textContent = "";
    const body = el("div", "pane-body");
    body.appendChild(FormPanel._paneEmpty("domain", "还没有模型",
      "写一段脚本（或载入示例），按 Run / Ctrl+Enter 预览——树、表单与 3D 会一起出现。"));
    c.appendChild(body);
    return;
  }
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
  if (t === "") return { err: "值不能为空" };
  const m = t.match(PARAM_UNIT_SUFFIX_RE);
  if (m) {
    const num = m[1];
    const unit = m[2].replace(/[\u00b5\u03bc]/g, "u");
    const scale = PARAM_UNIT_SCALE[unit];
    if (scale == null) {
      return { err: "未知单位 " + unit + "（支持 "
               + Object.keys(PARAM_UNIT_SCALE).join("/") + "）" };
    }
    return { val: num + "[" + unit + "]", si: Number(num) * scale };
  }
  if (PARAM_BARE_UNIT_RE.test(t)) {
    return { err: "单位写成方括号：0.5[um]（不要 0.5um）" };
  }
  if (PARAM_NUM_RE.test(t)) return { val: Number(t), si: Number(t) };
  return { val: t };                    /* 表达式：单位写进字面量 */
}

export function renderParamsPane() {
  const c = $("config-content");
  if (!cfg) return;
  c.textContent = "";
  const body = el("div", "pane-body");
  const params = (cfg.parameters && typeof cfg.parameters === "object")
    ? cfg.parameters : {};
  const names = Object.keys(params);
  const setValue = (k, val) => exec(
    "genie.set(" + JSON.stringify("parameter." + k) + ", value="
    + py(val) + ")", { echo: false }).catch(() => {});
  const removeParam = (k) => exec(
    "genie.remove(" + JSON.stringify("parameter." + k) + ")",
    { echo: true }).catch(() => {});
  // 幽灵行提交：名字可省（自动 param_N）；值解析不了就不建
  const createParam = (name, val) => {
    const nm = String(name || "").trim();
    if (nm) {
      if (!/^[A-Za-z][A-Za-z0-9_-]*$/.test(nm)) return;
      if (names.includes(nm)) return;
    }
    const finalName = nm || mintName("param", new Set(names), false);
    exec("genie.add_parameter(" + JSON.stringify(finalName) + ")\n"
      + "genie.set(" + JSON.stringify("parameter." + finalName)
      + ", value=" + py(val) + ")", { echo: true }).catch(() => {});
  };
  FormPanel.renderPage(PARAM_SCHEMA(names, params, setValue,
    removeParam, createParam), body);
  c.appendChild(FormPanel._card(
    FormPanel._objHead("params", "Parameters"), body));
}

// 参数卡：一张表（Name 只读 / Value 可编 / 行尾 ✕）。
export function PARAM_SCHEMA(names, params, setValue, removeParam,
                             createParam) {
  const ghost = { name: "", value: "" };
  const maybeCreate = () => {
    const t = String(ghost.value || "").trim();
    if (!t) return;
    const p = _parseParamInput(t);
    if (p.err) return;
    const nm = ghost.name;
    /* 立刻清本地（不等重画）：焦点在输入框时快照不重建面板，闭包不重置
     * 会让下一次"填值"复用上一次的名字（实测 ~ parameter.L2 已存在）。 */
    ghost.name = "";
    ghost.value = "";
    createParam(nm, p.val);
  };
  const rows = names.map((k) => ({ cells: [
    { kind: "str", path: "param." + k + ".name", value: k },
    { kind: "str", path: "param." + k + ".value",
      value: params[k] == null ? "" : String(params[k]),
      hint: "数字 / 带单位（0.5[um]）/ 表达式（d/4）",
      validate: (t) => _parseParamInput(t).err || null,
      onSet: (t) => {
        const p = _parseParamInput(t);
        if (!p.err) setValue(k, p.val);
      } },
  ] }));
  rows.push({ cells: [
    { kind: "str", path: "param.new.name", value: "",
      hint: "参数名：字母开头；留空 → 自动 param_N",
      onSet: (t) => { ghost.name = t; maybeCreate(); } },
    { kind: "str", path: "param.new.value", value: "",
      hint: "填完这个格子就建参数（失焦或回车）",
      validate: (t) => (String(t || "").trim()
        ? _parseParamInput(t).err || null : null),
      onSet: (t) => { ghost.value = t; maybeCreate(); } },
  ] });
  return { sections: [{ type: "section", key: "params",
    title: "Global parameter settings", open: true, items: [
      { type: "table", caption: "",
        cols: [{ label: "name" }, { label: "value" }],
        rows,
        deleteRow: { title: "Delete parameter (expressions using it need separate handling)",
          max: names.length,
          insertTitle: "Add parameter",
          onClick: (i) => { if (names[i]) removeParam(names[i]); },
          onInsert: () => createParam("", 1) },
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
  const saveCode = (text) => exec(
    "genie.set(" + JSON.stringify(addr) + ", script=" + py(text) + ")",
    { echo: false }).catch(fail);
  const body = el("div", "pane-body");

  const head = el("div", "sec-head", "Analysis · " + name);
  head.appendChild(FormPanel._plotBtn("analysis", addr, name));
  body.appendChild(head);
  body.appendChild(el("div", "pane-empty",
    "只读消费已有监视器结果（白名单动词）；不创建模型对象。"
    + "函数签名即输入表；输出 = 返回值（带轴的能画图，裸数值/矩阵也能存）。"));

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
      exec("_analysis_out = genie.run_analysis(" + JSON.stringify(name)
        + ")\nprint(_analysis_out)", { echo: true }).catch(() => {});
    });
    const syncRun = () => {
      const typed = code.value.trim();
      const hasCode = !!typed;
      const missing = params.filter((k) => inputs[k] == null);
      run.disabled = !hasCode || missing.length > 0;
      run.title = run.disabled
        ? (!hasCode ? "缺代码：先写 def " + name + "(genie, ...)"
          : "缺输入：" + missing.join(", ") + "（先填 Inputs 表）")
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
    exec("genie.set(" + JSON.stringify(addr) + ", position="
      + py(pos) + ")", { echo: false }).catch(fail);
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
      exec("genie.build_structure(" + JSON.stringify(name) + ")",
        { echo: true }).catch(() => {});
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
      exec("genie.set(" + JSON.stringify(addr) + ", body="
        + py(ta.value) + ")", { echo: false }).catch(fail);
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

export function selectObj(kind, i) {
  setTreeSel(i == null ? { kind } : { kind, i: +i });
  renderTree();
  setInspectorSel({ kind, i: i == null ? null : +i });
  renderInspector();
  // 3D 联动高亮：选中什么，3D 里就圈出什么。
  if (typeof scene !== "undefined" && scene && scene.highlightSelection) {
    const OBJ_KINDS = ["geometry", "source", "monitor", "port", "materials"];
    if (i != null && OBJ_KINDS.indexOf(kind) >= 0) scene.highlightSelection(kind, i);
    else scene.clearHighlight();
  }
}
