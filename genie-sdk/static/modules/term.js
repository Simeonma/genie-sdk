import { $, el, guiViewOf, buildCommand, py } from "./util.js";
import { pollOnce, runAfterEdits } from "../core/ring.js";
import { cancel, restart } from "./app.js";
import { modal, btn } from "../core/modal.js";
import { FormPanel } from "../views/form.js";
import { renderInspector } from "./inspector.js";
import { updateScene } from "./scene.js";
import { NAMED_SOLVERS, TIME_SOLVERS, cfg, setCfg, setDisplayCfg, timeSolver, toast } from "./state.js";
import { runBtnRefresh } from "./toolbar.js";
import { renderTree } from "./tree.js";
// Script, terminal input and solver actions share the same worker.
// Keep the entered text until the worker accepts that exact command.
// The host decides when execution ends. Another view may already have
// received the output before the next fast poll in this panel.
let submitting = false;
let pollTimer = null;
const termHistory = [];
let termHistIdx = -1, termDraft = "";
// Cancel targets submitted jobs. Restart terminates the Python session.
export const termStopBtn = $("term-stop");
export const termResetBtn = $("term-reset");
export function setStopVisible(v) {
  if (termStopBtn) termStopBtn.hidden = !v;
  if (termResetBtn) termResetBtn.hidden = !v;
  const b = $("submit");
  if (b) b.disabled = v;
  const l = $("submit-label");
  if (v) { if (l) l.textContent = "Running"; }
  else runBtnRefresh();
}

export const SessionSync = {
  lineSeq: 0, cfgSeq: 0, _subs: [],
  onSnapshot(fn) { this._subs.push(fn); },
  ingest(j) {                       /* j = /api/exec/output 增量响应 */
    // 生命周期快照（2026-10 站长裁决「状态监测架构收敛」）：按钮/停止/
    if (typeof j.busy === "boolean") {
      setStopVisible(j.busy);
    }
    for (const l of (j.lines || [])) {
      this.lineSeq = Math.max(this.lineSeq, l.seq);
      const kind = l.kind || "stdout";   /* 兜底：旧服务窗口期无 kind */
      if (kind === "job-progress") {
        continue;
      }
      termAppend(l.text, kindClass(kind));
    }
    if (j.cfg && j.cfg_seq !== this.cfgSeq) {
      this.cfgSeq = j.cfg_seq;
      for (const fn of this._subs)
        fn(j.cfg, j.resolved, j.cfg_seq, j.origin, j.paths);
    }
  },
};

// kind → 着色类（环条目结构化 2026-10-11）：报错/进程级 stderr 红；
export function kindClass(kind) {
  if (kind === "error" || kind === "stderr") return "term-err";
  return null;
}

// input 行渲染（VS Code 式 echo 的服务端形态）：mark 非空先打一行来源
export function renderTermInput(l) {
  const out = $("term-out");
  if (!out) return;
  _termLast = null;          /* 命令回显 = 合并链断开 */
  termCloseBlock();          /* 命令回显 = 上一段输出的封口 */
  if (l.mark) termAppend("⋯ " + l.mark + "\n", "term-note");
  out.appendChild(el("span", "term-prompt-mark", l.mark ? "❯⋯ " : "❯ "));
  out.appendChild(el("span", null, l.text + "\n"));
  termQueueScroll();   /* 与 termAppend 同一 rAF 合批（逐行强读 = 逐行 reflow）*/
}

// 终端滚动合批：一帧至多一次强读排版（大环回放的主线程杀手）
export function termQueueScroll() {
  if (_termScrollQueued) return;
  _termScrollQueued = true;
  requestAnimationFrame(() => {
    _termScrollQueued = false;
    /* 滚动面 = #term-out（唯一 overflow-y:auto 的元素）。#term-dock 自身
     * overflow:hidden 且内容恒等于容器高，对它设 scrollTop 永远钳在 0。 */
    const out = $("term-out");
    if (out) out.scrollTop = out.scrollHeight;
  });
}

export let _termScrollQueued = false;

// A worker event may contain many stdout lines. Keep one DOM fragment
// per event and split the text only once, when the block first folds.
const FOLD_AT = 40;
const FOLD_HEAD = 3;
let _termBlock = null;

function termCloseBlock() {
  _termBlock = null;
}

function termAppendFoldable(text) {
  const out = $("term-out");
  if (!_termBlock) {
    const body = el("div", "term-block");
    out.appendChild(body);
    _termBlock = { body, lines: 0, fold: null };
  }
  const block = _termBlock;
  const chunk = text.replace(/\r\n?/g, "\n");
  for (let at = chunk.indexOf("\n"); at !== -1; at = chunk.indexOf("\n", at + 1))
    block.lines++;
  if (!chunk.endsWith("\n")) block.lines++;
  (block.fold || block.body).appendChild(el("span", null, chunk));
  if (!block.fold && block.lines >= FOLD_AT) {
    const all = block.body.textContent;
    let cut = 0;
    for (let i = 0; i < FOLD_HEAD; i++) cut = all.indexOf("\n", cut) + 1;
    const fold = el("div", "term-fold hidden", all.slice(cut));
    const button = el("button", "term-fold-btn");
    button.type = "button";
    function label() {
      const open = !fold.classList.contains("hidden");
      button.textContent = open ? "▾ Collapse output"
        : "▸ Show " + (block.lines - FOLD_HEAD) + " more lines";
      button.setAttribute("aria-expanded", String(open));
    }
    button.addEventListener("click", () => {
      fold.classList.toggle("hidden");
      label();
    });
    block.body.replaceChildren(el("span", null, all.slice(0, cut)), button, fold);
    block.fold = fold;
    block.label = label;
  }
  if (block.fold) block.label();
  termQueueScroll();
}

let _termLast = null;   // {cls, text, el, n}

export function termAppend(text, cls) {
  const out = $("term-out");
  if (!out || !text) return;
  if (!cls) {                     /* 无着色 = stdout → 可折叠流 */
    _termLast = null;
    termAppendFoldable(text);
    return;
  }
  termCloseBlock();
  const body = text.replace(/\n$/, "");
  if (_termLast && _termLast.cls === cls && _termLast.text === body
      && _termLast.el.parentNode) {
    _termLast.n += 1;
    _termLast.el.textContent = body + "  ×" + _termLast.n + "\n";
    termQueueScroll();
    return;
  }
  const sp = document.createElement("span");
  sp.className = cls;
  sp.textContent = text;
  out.appendChild(sp);
  _termLast = { cls, text: body, el: sp, n: 1 };
  termQueueScroll();
}

async function submitCode(code, { fresh = false, showInput = false, label = "" } = {}) {
  if (!code?.trim()) return false;
  if (submitting) {
    toast("Studio is busy. Try again when the current command finishes.", "warn");
    return false;
  }
  submitting = true;
  try {
    await runAfterEdits(code, { fresh, echo: true });
    if (showInput) renderTermInput({ text: code, mark: label });
    if (pollTimer === null) pollTimer = setTimeout(pollTerminal, 350);
    return true;
  } catch (e) {
    toast(e.message || String(e), "err");
    return false;
  } finally {
    submitting = false;
  }
}

export function termExec(code, opts = {}) {
  return submitCode(code, { fresh: opts.mode === "build", showInput: true, label: opts.label });
}

export function runModel() {
  const sv = timeSolver();
  if (sv?.kind === "dgtd") return submitCode("genie.run_dgtd(" + py(sv.name) + ")");
  return submitCode("genie.run_fdtd()");
}

export function runBuild() {
  const sv = timeSolver();
  if (sv) return submitCode(buildCommand(sv));
}

export function runMode(name) {
  return submitCode("genie.run_mode(name=" + JSON.stringify(name) + ")");
}

export function runRcwa(name) {
  return submitCode("genie.run_rcwa(name=" + JSON.stringify(name) + ")");
}

export function runEigen(name) {
  return submitCode("genie.run_eigen(name=" + JSON.stringify(name) + ")");
}

async function pollTerminal() {
  pollTimer = null;
  try {
    if (await pollOnce() && pollTimer === null)
      pollTimer = setTimeout(pollTerminal, 350);
  } catch (e) {
    termAppend("Output interrupted. " + (e.message || e) + "\n", "term-err");
    setStopVisible(false);
  }
}

// cfg 快照 → 全视图刷新（表单是 f 的只读投影；不重置用户选中位）
export function applyCfgSnapshot(c, resolved, seq, origin, paths) {
  if (!c) return;
  c = guiViewOf(c);
  if (resolved) resolved = guiViewOf(resolved);
  setCfg(c);
  setDisplayCfg(resolved || c);                /* 表达式槽 → 数值副本（3D/小注用） */
  syncSolverTabs(c);
  FormPanel.setCfg(cfg);
  const ae = document.activeElement;
  const typing = ae && (ae.tagName === "TEXTAREA"
    || (ae.tagName === "INPUT" && !ae.readOnly));
  const editing = typing && ae.closest
    && ae.closest(".inspector, #config-content");
  if (!editing) {
    renderInspector();
    renderTree();
  }
  updateScene();
}

SessionSync.onSnapshot(applyCfgSnapshot);   /* 投影订阅同步器（收敛③） */

// 求解器页签显隐（Q44：一个求解器一页，声明了才显示）。
export function syncSolverTabs(c) {
  const kinds = new Set((c && c.solvers || []).map(s => s && s.kind));
  for (const kind of [...TIME_SOLVERS, ...NAMED_SOLVERS]) {
    const t = document.getElementById("tab-" + kind);
    if (t) t.hidden = !kinds.has(kind);
    if (t && t.hidden && t.getAttribute("aria-selected") === "true")
      document.getElementById("tab-design")?.click();
  }
}

/* ── 空闲持续订阅（G13①）：GUI 是 worker 的投影，不是"执行期才睁眼的
 * 观察者"。exec 期间 termExec 的 350ms 轮询在跑；空闲期本 2s 节拍
 * 接力——同一 since 增量机制，两种节奏。外部键盘（另一窗口）
 * 的编辑与输出由此流进本页（含输入 echo）。────────────────────── */
setInterval(async () => {
  if (submitting || pollTimer !== null) return;
  try {
    await pollOnce();               /* v2 环投影：空闲 2s 接力 */
  } catch { /* 网络抖动：下个节拍再试 */ }
}, 2000);

(() => {   /* 输入行：Enter 执行 · ↑↓ 历史 · 点面即聚焦（VS Code 手感） */
  const inp = $("term-in");
  if (!inp) return;
  const out = $("term-out");
  let atEnd = true;
  out.addEventListener("scroll", () => {
    if (out.clientHeight) atEnd = out.scrollHeight - out.scrollTop - out.clientHeight < 2;
  });
  new ResizeObserver(() => {
    if (atEnd && out.clientHeight) termQueueScroll();
  }).observe(out);
  const dock = $("term-dock");
  if (dock) dock.addEventListener("click", (e) => {
    if (!e.target.closest("button, a, textarea") && !window.getSelection().toString()) inp.focus();
  });
  let revision = 0;
  inp.addEventListener("input", () => { revision += 1; termHistIdx = -1; });
  const submit = async () => {
    const code = inp.value;
    const sent = revision;
    if (!await termExec(code)) return;
    if (termHistory.at(-1) !== code) termHistory.push(code);
    if (sent !== revision || inp.value !== code) return;
    inp.value = "";
    termHistIdx = -1;
    termDraft = "";
  };
  inp.addEventListener("keydown", (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      submit();
      return;
    }
    if (e.shiftKey || e.altKey || e.ctrlKey || e.metaKey ||
        inp.selectionStart !== inp.selectionEnd) return;
    if (e.key === "ArrowUp") {
      if (!termHistory.length || inp.value.slice(0, inp.selectionStart).includes("\n")) return;
      if (termHistIdx === -1) {
        termDraft = inp.value;
        termHistIdx = termHistory.length - 1;
      } else if (termHistIdx > 0) termHistIdx -= 1;
    } else if (e.key === "ArrowDown") {
      if (termHistIdx === -1 || inp.value.slice(inp.selectionEnd).includes("\n")) return;
      if (++termHistIdx >= termHistory.length) termHistIdx = -1;
    } else return;
    e.preventDefault();
    inp.value = termHistIdx === -1 ? termDraft : termHistory[termHistIdx];
    inp.setSelectionRange(inp.value.length, inp.value.length);
  });
})();

termStopBtn.addEventListener("click", async () => {
  try {
    const { canceled } = await cancel();
    if (!canceled?.length) toast("No jobs were canceled. Local Python code may still be running.", "warn");
  } catch (e) { toast(e.message, "err"); }
});

termResetBtn.addEventListener("click", () => {
  const dialog = modal("Restart Python session?");
  dialog.body.textContent = "Running code will stop. Unsaved model changes and Python variables will be lost.";
  const keep = btn("Cancel", false, dialog.close);
  const reset = btn("Restart session", false, async () => {
    dialog.close();
    if (termResetBtn.hidden || termResetBtn.disabled) {
      toast("The session state changed. No restart was requested.", "warn");
      return;
    }
    try { await restart(); }
    catch (e) { toast(e.message, "err"); }
  });
  reset.classList.add("danger");
  dialog.acts.append(keep, reset);
  keep.focus();
});

export function clearTerminal() {
  $("term-out").replaceChildren();
  termCloseBlock();
  _termLast = null;
}

$("term-clear").addEventListener("click", clearTerminal);
