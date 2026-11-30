import { $, fdtdConfig, py } from "./util.js";
import { exec } from "../core/bus.js";
import { FormPanel } from "../views/form.js";
import { previewEl } from "../views/previews.js";
import { cfg, inspectorSel, scene, setInspectorSel, setTreeSel, toast } from "./state.js";
import { renderSweepPane } from "./sweep.js";
import { renderTree } from "./tree.js";
/* modules/inspector.js — 检查器（FormPanel 只读驱动 + 参数面板 + 选中路由）
 * G5 拆分（2026-10-14）：自 app.js 机械切出，零行为变化；
 * 经典 script 按序加载，跨模块引用为运行期全局查找。 */
export function renderInspector() {
  let k = inspectorSel.kind, i = inspectorSel.i;
  if (k === "params") { renderParamsPane(); return; }
  /* G182 P6：扫参页（参数页底部入口进来；不是模型节点，故不进树选择） */
  if (k === "sweep") { renderSweepPane(); return; }
  /* 后处理配方（Q11）：模型级具名对象——编辑代码/调用行 + 跑一条 */
  if (k === "analysis") { renderAnalysisPane(i); return; }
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
          onClick: (i) => { if (names[i]) removeParam(names[i]); } },
      },
    ] }] };
}

/* 后处理配方面板（Q11；M7·L-42 接写腿）：代码正本随档（set script，
 * 也收 .py 文件路径）；调用行 = call；Run = run_analysis（只读消费结果，
 * 白名单在 worker：配方只许读结果动词，不碰模型）。保存 = 失焦/回车。 */
export function renderAnalysisPane(i) {
  const c = $("config-content");
  const rec = (cfg && cfg.analysis || [])[i];
  if (!c) return;
  c.textContent = "";
  if (!rec) return;
  const name = rec.name;
  const body = document.createElement("div");
  body.className = "pane-body";

  const head = document.createElement("div");
  head.className = "sec-head";
  head.textContent = "Analysis · " + name;
  body.appendChild(head);
  const hint = document.createElement("div");
  hint.className = "pane-empty";
  hint.textContent = "只读消费已有监视器结果（白名单动词）；不创建模型对象，"
    + "不属于任何求解器。代码正本随档保存。";
  body.appendChild(hint);

  const save = (field, val) => exec(
    "genie.set(" + JSON.stringify("analysis." + name) + ", "
    + field + "=" + py(val) + ")", { echo: false })
    .catch(() => toast("保存失败：见终端", "err"));

  const code = document.createElement("textarea");
  code.className = "analysis-code";
  code.value = rec.script || "";
  code.rows = 14;
  code.spellcheck = false;
  code.title = "Recipe code (def functions; read results via d / results() / get_freq) — "
    + "saved on blur or Enter";
  code.addEventListener("change", () => {
    if (code.value.trim()) save("script", code.value);   /* 空 = 不写（配方残缺态） */
    syncRun();
  });
  body.appendChild(code);

  const callRow = document.createElement("div");
  callRow.className = "frow";
  const callLabel = document.createElement("span");
  callLabel.className = "flabel";
  callLabel.textContent = "调用行";
  const call = document.createElement("input");
  call.className = "param-value";
  call.value = rec.call || "";
  call.placeholder = "e.g. calc_q(a=1e-6); omit to supply at run time";
  call.addEventListener("change", () => {
    if (call.value.trim()) save("call", call.value);
    syncRun();
  });
  callRow.appendChild(callLabel);
  callRow.appendChild(call);
  body.appendChild(callRow);

  /* Run：配方要 script + call 都齐才可跑（worker 同样校验）。 */
  const runRow = document.createElement("div");
  runRow.className = "frow";
  const runLabel = document.createElement("span");
  runLabel.className = "flabel";
  runLabel.textContent = "Run";
  const run = document.createElement("button");
  run.type = "button";
  run.className = "mini tb-add";
  run.textContent = "Run analysis";
  run.title = "Run this recipe on the latest results (genie.run_analysis); output goes to the terminal";
  run.addEventListener("click", () => {
    exec("_analysis_out = genie.run_analysis(" + JSON.stringify(name)
      + ")\nprint(_analysis_out)", { echo: true }).catch(() => {});
  });
  const syncRun = () => {
    const hasCode = !!(rec.script || code.value.trim());
    const hasCall = !!(rec.call || call.value.trim());
    run.disabled = !(hasCode && hasCall);
    run.title = run.disabled
      ? (hasCode ? "缺调用行：先填 call 再保存" : "缺代码：先填配方代码再保存")
      : "Run this recipe on the latest results (genie.run_analysis); output goes to the terminal";
  };
  runRow.appendChild(runLabel);
  runRow.appendChild(run);
  body.appendChild(runRow);
  syncRun();

  c.appendChild(body);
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
