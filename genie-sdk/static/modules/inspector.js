import { $, fdtdConfig, py } from "./util.js";
import { exec } from "../core/bus.js";
import { FormPanel } from "../views/form.js";
import { attachCodeEditor } from "../views/codeedit.js";
import { previewEl } from "../views/previews.js";
import { cfg, inspectorSel, scene, setInspectorSel, setTreeSel, toast } from "./state.js";
import { renderSweepPane, sweepState } from "./sweep.js";
import { renderTree } from "./tree.js";
/* modules/inspector.js — 检查器（FormPanel 只读驱动 + 参数面板 + 选中路由）
 * G5 拆分（2026-10-14）：自 app.js 机械切出，零行为变化；
 * 经典 script 按序加载，跨模块引用为运行期全局查找。 */

/* 结构卡 Inputs | Script 页签的激活态（按结构名记忆；面板状态，不落档） */
const STRUCT_TAB = {};
/* 结构卡代码面的拖拽高度（按结构名记忆；面板状态，不落档） */
const STRUCT_CODE_H = {};
export function renderInspector() {
  let k = inspectorSel.kind, i = inspectorSel.i;
  if (k === "params") { renderParamsPane(); return; }
  /* G182 P6：扫参（2026-12-01 改：树里 Study ▸ Sweep 是文件夹，点某个定义
   * 才进卡片——选中的名字由树的 i 定位） */
  if (k === "sweep") {
    const nm = Object.keys((cfg && cfg.sweeps) || {})[i];
    if (nm) sweepState.sel = nm;
    renderSweepPane();
    return;
  }
  /* 后处理配方（Q11）：模型级具名对象——编辑代码/调用行 + 跑一条 */
  if (k === "analysis") { renderAnalysisPane(i); return; }
  /* 参数化结构组（Q12）：脚本正本 + 输入字段 + Build（写即重建是
   * worker 侧规则——script/输入保存走 set；Build = 显式收敛） */
  if (k === "structure") { renderStructurePane(i); return; }
  /* 快照 v2（2026-11-28）：fdtd 子对象（source/monitor/mesh）住
   * solvers[].config，不在顶层——顶层读法会让单实例下标失效退回组视图。 */
  const _list = (k) => (k === "source" || k === "monitor" || k === "mesh")
    ? (fdtdConfig(cfg)[k] || []) : (cfg[k] || []);
  if (i != null && !(_list(k))[i]) i = null;
  setInspectorSel({ kind: k, i });
  if (!cfg) {
    const c = $("config-content");
    c.textContent = "";
    const body = document.createElement("div");
    body.className = "pane-body";
    const es = document.createElement("div");
    es.className = "empty-state pane-empty-state";
    const ic = document.createElement("span");
    ic.className = "empty-ic";
    try { ic.appendChild(previewEl("domain")); } catch { /* 图标缺失忽略 */ }
    es.appendChild(ic);
    const t = document.createElement("div");
    t.className = "empty-title";
    t.textContent = "还没有模型";
    es.appendChild(t);
    const h = document.createElement("div");
    h.className = "empty-hint";
    h.textContent = "写一段脚本（或载入示例），按 Run / Ctrl+Enter 预览——"
      + "树、表单与 3D 会一起出现。";
    es.appendChild(h);
    body.appendChild(es);
    c.appendChild(body);
    return;
  }
  if (i == null) FormPanel.show(k);
  else {
    FormPanel.showInstance(k, i);
    /* 结果态的监视器 Plot 入口已删（L-35，随 M8 重接） */
  }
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
/* 带单位的值（2026-11-29 站长拍：只有方括号一种写法）：`0.5[um]`。
 * 裸后缀 `0.5um` 不收（服务端 expr 语法只认 `primary[unit]`）。 */
export const PARAM_UNIT_SUFFIX_RE =
  /^([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)\s*\[\s*([A-Za-z\u00b5\u03bc]+)\s*\]$/;
/* 裸后缀单独识别 → 就地提示改成方括号（别让它当表达式透传给服务端）。 */
export const PARAM_BARE_UNIT_RE =
  /^[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?\s*[A-Za-z\u00b5\u03bc]+$/;

/* 值文本 → {val: 要存进 cfg 的值, si: 本地可算的 SI 值}；
 * 表达式返回 {val} 无 si；坏单位/裸后缀返回 {err}。 */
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
  const body = document.createElement("div");
  body.className = "pane-body";
  const params = (cfg.parameters && typeof cfg.parameters === "object")
    ? cfg.parameters : {};
  const names = Object.keys(params);
  const setValue = (k, val) => exec(
    "genie.set(" + JSON.stringify("parameter." + k) + ", value="
    + py(val) + ")", { echo: false }).catch(() => {});
  const removeParam = (k) => exec(
    "genie.remove(" + JSON.stringify("parameter." + k) + ")",
    { echo: true }).catch(() => {});
  /* 幽灵行提交：名字可省（自动 param_N）；值必须能解析（解析失败不建，
   * 避免造出 None 值参数——wire 的 parameters 只收 float/int/str）。 */
  const createParam = (name, val) => {
    const nm = String(name || "").trim();
    if (nm) {
      if (!/^[A-Za-z][A-Za-z0-9_-]*$/.test(nm)) return;
      if (names.includes(nm)) return;
    }
    const finalName = nm || (() => {
      let n = 1, cand = "param_" + n;
      while (names.includes(cand)) { n += 1; cand = "param_" + n; }
      return cand;
    })();
    exec("genie.add_parameter(" + JSON.stringify(finalName) + ")\n"
      + "genie.set(" + JSON.stringify("parameter." + finalName)
      + ", value=" + py(val) + ")", { echo: true }).catch(() => {});
  };
  FormPanel.renderPage(PARAM_SCHEMA(names, params, setValue,
    removeParam, createParam), body);
  /* 卡头 = [图标][Parameters]（2026-11-29 站长拍：非对象页卡头写"哪一块"，
   * 且与对象卡头同一套 [预览图标][类型标签]——纯文字行在图标旁是断档）。 */
  c.appendChild(FormPanel._card(
    FormPanel._objHead("params", "Parameters"), body));
}

/* 参数卡（2026-11-29 站长拍）：一张表（Name 只读 / Value 可编 / 行尾 ✕）；
 * 表底**常驻一行空行**——name 可填（空 = 自动 param_N）、value 填完
 * （失焦/回车）就建参数，表格重画后空行自动回到末尾。不显示 SI 列：
 * 单位直接写在值里（0.5[um]）。Name 不改名——改名断引用（删 + 建）。 */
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
  /* 行 = 已有参数（2 格）；表底常驻一行纯空幽灵行（2026-11-29 站长拍：
   * 不带任何提示词）；删除在表格右侧外（kit deleteRow）。 */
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
  /* 卡头 Parameters（页身份）+ 节 Global parameter settings（设置块），
   * 与 FDTD solver 页同构；表题空、无页顶说明（2026-11-29 站长拍）。 */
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

/* 后处理配方面板（Q11；Q67 改形：**签名 = 输入表**、值住文档、写不跑）。
 * 函数文本正本随档（set script，收文本或 .py 路径）；Inputs 表 = 函数头
 * 形参，值是普通数据（字符串 = 表达式，worker 侧按参数表求值）；缺值
 * 不跑。输出 = 返回值（带轴可画图，裸数值/矩阵也能存）。白名单在 worker。 */
export function renderAnalysisPane(i) {
  const c = $("config-content");
  const rec = (cfg && cfg.analysis || [])[i];
  if (!c) return;
  c.textContent = "";
  if (!rec) return;
  const name = rec.name;
  const addr = "analysis." + name;
  const body = document.createElement("div");
  body.className = "pane-body";

  const head = document.createElement("div");
  head.className = "sec-head";
  head.textContent = "Analysis · " + name;
  head.appendChild(FormPanel._plotBtn("analysis", addr, name));
  body.appendChild(head);
  const hint = document.createElement("div");
  hint.className = "pane-empty";
  hint.textContent = "只读消费已有监视器结果（白名单动词）；不创建模型对象。"
    + "函数签名即输入表；输出 = 返回值（带轴的能画图，裸数值/矩阵也能存）。";
  body.appendChild(hint);

  const fail = () => toast("Save failed — see terminal", "err");
  const inputVal = (raw) => {
    const t = String(raw).trim();
    if (t !== "" && !isNaN(Number(t))) return Number(t);
    return t;
  };
  const setInput = (k, v) => exec(
    "genie.set(" + JSON.stringify(addr) + ", "
    + (/^[A-Za-z_]\w*$/.test(k)
      ? k + "=" + py(v)
      : "**{" + JSON.stringify(k) + ": " + py(v) + "}") + ")",
    { echo: false }).catch(fail);
  const saveCode = (text) => exec(
    "genie.set(" + JSON.stringify(addr) + ", script=" + py(text) + ")",
    { echo: false }).catch(fail);

  const sec = FormPanel._msec("an-tabs:" + name, "Analysis settings", false);
  body.appendChild(sec.head);
  body.appendChild(sec.body);

  const tabKey = "analysis:" + name;
  const active = STRUCT_TAB[tabKey] || "inputs";
  const tabs = document.createElement("div");
  tabs.className = "pane-tabs";
  tabs.setAttribute("role", "tablist");
  const mkTab = (id, label) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "pane-tab" + (active === id ? " active" : "");
    b.textContent = label;
    b.setAttribute("role", "tab");
    b.setAttribute("aria-selected", active === id ? "true" : "false");
    b.addEventListener("click", () => {
      STRUCT_TAB[tabKey] = id;
      renderAnalysisPane(i);           /* 本卡重画（不动模型） */
    });
    tabs.appendChild(b);
  };
  mkTab("inputs", "Inputs");
  mkTab("script", "Script");
  sec.body.appendChild(tabs);

  const pane = document.createElement("div");
  pane.className = "pane-tab-body";
  sec.body.appendChild(pane);

  const params = rec.params || [];
  const inputs = rec.inputs || {};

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
    const code = document.createElement("textarea");
    code.className = "analysis-code";
    code.value = rec.script || "";
    code.rows = 16;
    code.spellcheck = false;
    code.title = "Recipe = def " + name + "(genie, ...): — the header is "
      + "the input table; saved on blur";
    code.addEventListener("change", () => { saveCode(code.value); syncRun(); });
    pane.appendChild(code);

    const row = document.createElement("div");
    row.className = "frow";
    const run = document.createElement("button");
    run.type = "button";
    run.className = "mini tb-add";
    run.textContent = "Run analysis";
    run.addEventListener("click", () => {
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
    row.appendChild(run);
    pane.appendChild(row);
    syncRun();
  }

  c.appendChild(body);
}

/* 参数化结构组面板（Q12，A 案 + 2026-11-30 站长拍样式）：
 * - General settings 一节 = **Position**（x/y/z，整组平移：代码坐标 +
 *   position = 真实位置，产物由 worker 自动平移）+ **Inputs** 表（= 函数
 *   形参；增删行即增删参数，函数头随之重写；✕ = set(addr, **{k: None})）；
 * - 代码框 = 函数体，与 Script 面板同一套编辑器（行号 + 高亮 + 同字体/
 *   间距，actions/codeedit.js）；保存走 body=。Build = 显式重建。 */
export function renderStructurePane(i) {
  const c = $("config-content");
  const rec = (cfg && cfg.structures || [])[i];
  if (!c) return;
  c.textContent = "";
  if (!rec) return;
  const name = rec.name;
  const addr = "structure." + name;
  const body = document.createElement("div");
  body.className = "pane-body";

  const fail = () => toast("Save failed — see terminal", "err");
  const inputVal = (raw) => {
    const t = String(raw).trim();
    if (t !== "" && !isNaN(Number(t))) return Number(t);
    return t;
  };
  const setInput = (k, v) => {
    const kw = /^[A-Za-z_]\w*$/.test(k)
      ? k + "=" + (v === null ? "None" : py(v))
      : "**{" + JSON.stringify(k) + ": "
        + (v === null ? "None" : py(v)) + "}";
    return exec("genie.set(" + JSON.stringify(addr) + ", " + kw + ")",
      { echo: false }).catch(fail);
  };

  /* Position：三格一条写腿（镜像整组，避免连改两格互相覆盖） */
  const pos = (rec.position || [0, 0, 0]).slice();
  const setPosCell = (k, v) => {
    pos[k] = v;
    exec("genie.set(" + JSON.stringify(addr) + ", position="
      + py(pos) + ")", { echo: false }).catch(fail);
  };
  const posTable = {
    type: "table", caption: "Position",
    cols: [{ label: "x", unit: "µm" }, { label: "y", unit: "µm" },
           { label: "z", unit: "µm" }],
    rows: [{ cells: [0, 1, 2].map((k) => ({
      kind: "num", unit: "len", path: "st." + name + ".pos." + k,
      value: pos[k], onSet: (v) => setPosCell(k, v),
    })) }],
  };

  FormPanel.renderPage({ sections: [{ type: "section",
    key: "st-general:" + name, title: "General settings", open: true,
    items: [posTable] }] }, body);

  /* Inputs | Script 两个页签（2026-11-30 站长拍：纵向是稀缺轴——Inputs
   * 随参数变长、代码要高度，叠着必然滚；一次只显示一张，另一张一键切换）。
   * 双卡挂在 **Structure settings 一节**下（节头 + 可折叠，与其他节同构）。
   * 激活页签按结构名记忆（panel 状态，不落档）。 */
  const sec = FormPanel._msec("st-tabs:" + name, "Structure settings", false);
  body.appendChild(sec.head);
  body.appendChild(sec.body);

  const tabKey = "structure:" + name;
  const active = STRUCT_TAB[tabKey] || "inputs";
  const tabs = document.createElement("div");
  tabs.className = "pane-tabs";
  tabs.setAttribute("role", "tablist");
  const mkTab = (id, label) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "pane-tab" + (active === id ? " active" : "");
    b.textContent = label;
    b.setAttribute("role", "tab");
    b.setAttribute("aria-selected", active === id ? "true" : "false");
    b.addEventListener("click", () => {
      STRUCT_TAB[tabKey] = id;
      renderStructurePane(i);           /* 本卡重画（不动模型） */
    });
    tabs.appendChild(b);
  };
  mkTab("inputs", "Inputs");
  mkTab("script", "Script");
  sec.body.appendChild(tabs);

  const pane = document.createElement("div");
  pane.className = "pane-tab-body";
  let scrollTarget = null;              /* 报错日志：挂上文档后再滚 */
  let editorSync = null;                /* 自增高编辑器：挂上文档后再量高 */
  sec.body.appendChild(pane);

  if (active === "inputs") {
    const tabBody = document.createElement("div");
    tabBody.setAttribute("role", "tabpanel");
    const inputs = rec.inputs || {};
    const params = rec.params || [];
    const keys = params.length ? params : Object.keys(inputs);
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
    const tabBody = document.createElement("div");
    tabBody.setAttribute("role", "tabpanel");
    const row = document.createElement("div");
    row.className = "frow";
    const build = document.createElement("button");
    build.type = "button";
    build.className = "mini tb-add";
    build.textContent = "Build structure";
    build.title = "Rebuild this structure's products "
      + "(genie.build_structure)";
    build.addEventListener("click", () => {
      exec("genie.build_structure(" + JSON.stringify(name) + ")",
        { echo: true }).catch(() => {});
    });
    row.appendChild(build);
    tabBody.appendChild(row);

    /* Build 日志：终端样式的只读输出区（代码框下方、抓手之后；没有
     * 输入行——它不是终端）。worker 记录每次 build 的结果行（成功 =
     * 产物数；失败 = 错误行），快照带回。 */
    const logLines = rec.log || [];
    const logBox = document.createElement("div");
    logBox.className = "struct-log";
    logBox.setAttribute("role", "log");
    logBox.setAttribute("aria-live", "polite");
    for (const ln of logLines) {
      const d = document.createElement("div");
      d.className = "struct-log-line"
        + (String(ln).startsWith("build failed") ? " err" : "");
      d.textContent = ln;
      logBox.appendChild(d);
    }
    if (!logLines.length) {
      const d = document.createElement("div");
      d.className = "struct-log-line muted";
      d.textContent = "build output";
      logBox.appendChild(d);
    }

    const codeCard = document.createElement("div");
    codeCard.className = "code-card struct-code-card";
    const savedH = STRUCT_CODE_H[name];
    if (savedH) codeCard.style.height = savedH + "px";
    const codeWrap = document.createElement("div");
    codeWrap.className = "code-wrap";
    const ta = document.createElement("textarea");
    ta.className = "code-editor";
    ta.spellcheck = false;
    ta.setAttribute("aria-label", "Structure function body");
    ta.value = rec.body || "";
    ta.addEventListener("change", () => {
      exec("genie.set(" + JSON.stringify(addr) + ", body="
        + py(ta.value) + ")", { echo: false }).catch(fail);
    });
    codeWrap.appendChild(ta);
    codeCard.appendChild(codeWrap);
    tabBody.appendChild(codeCard);
    editorSync = attachCodeEditor(ta, { autoGrow: true });

    /* 竖直拖高（2026-11-30 站长拍）：代码面高度可拖，按结构名记住。
     * mousedown 抓手 + document 级 move/up（WebView2 的 pointer capture
     * 在拖拽态不稳，document 监听是可靠路）。 */
    const grip = document.createElement("div");
    grip.className = "struct-code-grip";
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

export function selectObj(kind, i) {  setTreeSel(i == null ? { kind } : { kind, i: +i });
  renderTree();
  setInspectorSel({ kind, i: i == null ? null : +i });
  renderInspector();
  /* 3D 联动高亮（2026-10-21 用户需求）：选中什么，3D 里就圈出什么。
   * 组/单例面板（domain/mesh/run/params）没有 3D 对象 → 清掉高亮。 */
  if (typeof scene !== "undefined" && scene && scene.highlightSelection) {
    const OBJ_KINDS = ["geometry", "source", "monitor", "materials"];
    if (i != null && OBJ_KINDS.indexOf(kind) >= 0) scene.highlightSelection(kind, i);
    else scene.clearHighlight();
  }
}

/* ══ 3D（v1 initScene 同款：WebGL→2D 降级 + 显示工具钮接线） ══ */
