import { $, el, guiViewOf } from "./util.js";
import { exec } from "../core/bus.js";
import { pollOnce } from "../core/ring.js";
import { cancel, restart } from "./app.js";
import { FormPanel } from "../views/form.js";
import { renderInspector } from "./inspector.js";
import { updateScene } from "./scene.js";
import { cfg, setCfg, setDisplayCfg, toast } from "./state.js";
import { runBtnRefresh } from "./toolbar.js";
import { renderTree } from "./tree.js";
/* modules/term.js — Terminal + 模型同步器（SessionSync/termExec/空闲订阅/busy 排队）。ES module：依赖经 import。 */
/* ══ Terminal（terminal 战役）：worker 命令面 ═══════════════════
 * 三条命令腿同汇 /api/exec：①输入行逐条指令 ②脚本「运行」整体 exec
 * ③工具栏 Run = genie.run()。输出唯一滚在这里；cfg 快照驱动
 * 表单/树/3D 刷新。SDK/agent 与 terminal 同一执行层（一步到位）。 */
export let termBusy = false;
export let termPollTimer = null;
export const termHistory = [];
export let termHistIdx = -1, termDraft = "";
/* 停止钮（A2「长任务必须能掐」）：busy 期可见，点击 = POST /api/exec/stop
 * （服务端向 worker 发 SIGINT）——⏹/done 经输出环自然滚出，本地零状态。 */
export const termStopBtn = $("term-stop");
export const termResetBtn = $("term-reset");
export function setStopVisible(v) {
  if (termStopBtn) termStopBtn.hidden = !v;
  /* R31：清理重启钮与停止钮同显同隐（busy 期可见）——死循环卡 exec
   * 时 busy 恒 true，两钮都在场；先试 ⏹，投不进（无控制台）再 ↻。 */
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

/* ── 长输出折叠（G45）──
 * 终端是 append-only 的流；跑一次仿真会灌几百行 stdout，把上面的
 * 命令/报错顶出视野。策略：把**连续的无着色 stdout 行**攒成一块
 * `.term-block`；块内超过 FOLD_AT 行时，只留头 FOLD_HEAD 行可见，
 * 其余塞进 `.term-block-body`（默认收起），并插一个「展开 N 行」按钮。
 * 非 stdout（note/job/err/input）一律先把当前块封口——折叠块不跨语义。 */
export const FOLD_AT = 40;
export const FOLD_HEAD = 3;      /* 终端面板常常只有 ~6 行高：留 3 行就够看出上下文，
                           * 再多会把「展开」按钮顶到可视区外 */
export let _termBlock = null;      /* {el, body, btn, lines} 当前 stdout 块 */

export function termCloseBlock() {
  _termBlock = null;
}

export function termAppendFoldable(text) {
  const out = $("term-out");
  if (!out) return;
  if (!_termBlock) {
    const el = document.createElement("div");
    el.className = "term-block";
    const body = document.createElement("div");
    body.className = "term-block-body";
    el.appendChild(body);
    out.appendChild(el);
    _termBlock = { el, body, btn: null, fold: null, lines: 0 };
  }
  const b = _termBlock;
  const line = document.createElement("span");
  line.textContent = text;
  b.lines += 1;
  if (b.fold) {
    /* 已折叠：新行直接进折叠体（展开时能看到全部），收着时刷新计数 */
    b.fold.appendChild(line);
    if (b.fold.classList.contains("hidden")) {
      b.btn.textContent = "▸ 展开其余 " + b.fold.children.length + " 行";
    }
    termQueueScroll();
    return;
  }
  b.body.appendChild(line);
  if (b.lines === FOLD_AT) {
    /* 到阈值：第 FOLD_HEAD 行之后的全收进折叠体，并给一个开关 */
    const fold = document.createElement("div");
    fold.className = "term-fold hidden";
    while (b.body.children.length > FOLD_HEAD) {
      fold.appendChild(b.body.children[FOLD_HEAD]);
    }
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "term-fold-btn";
    const setLabel = (open) => {
      btn.textContent = open
        ? "▾ 收起输出"
        : "▸ 展开其余 " + fold.children.length + " 行";
      btn.setAttribute("aria-expanded", String(open));
    };
    setLabel(false);
    btn.addEventListener("click", () => {
      const open = fold.classList.toggle("hidden") === false;
      setLabel(open);
      termQueueScroll();
    });
    b.body.appendChild(fold);
    b.body.appendChild(btn);
    b.btn = btn;
    b.fold = fold;
  }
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

let _pendingExec = null;
function setPendingExec(v) { _pendingExec = v; }

export async function _execFlow(label, submit) {
  if (termBusy) {
    setPendingExec({ label, submit });
    termAppend("… 上一段还在执行——已排队，跑完自动运行\n", "term-note");
    return;
  }
  termBusy = true;   /* 同步置位（防连点竞态）：置位前不得有任何 await */
  try {
    await submit();
  } catch (e) {
    termAppend("✗ " + (e && e.message ? e.message : e) + "\n", "term-err");
    termBusy = false;
    setStopVisible(false);
    return;
  }
  _startPolling();
}

export function termExec(code, opts = {}) {
  code = code || "";
  if (!code.trim()) { setStopVisible(false); return; }
  // 用户代码腿（终端输入行 / 脚本编辑器 Run）：mode=build = fresh 整份
  const fresh = (opts.mode || "run") === "build";
  const send = () => exec(code, { fresh, echo: true });
  return _execFlow("exec", async () => {
    renderTermInput({ text: code, mark: opts.label || "" });
    const r = await send();
    // 宿主忙（刷新过页面后本地 termBusy 已丢）：不丢这一次点击——
    if (r && r.busy) {
      setPendingExec({ label: "exec", submit: send });
      termAppend("… 上一段还在执行——已排队，跑完自动运行\n", "term-note");
    }
  });
}

// 一条作业腿（Run / Build / MODE Run）：回显进终端，由轮询收尾。
const _job = (label, code) =>
  _execFlow(label, () => exec(code, { fresh: false, echo: true }));

// FDTD 页 Run：提交当前 fdtd 模型（不改模型）。
export function runModel() { return _job("run", "genie.run_fdtd()"); }

// FDTD 页 Build：本地预演（网格/步数，不提交云端）。
export function runBuild() { return _job("build", "genie.build_fdtd()"); }

// MODE 页 Run：mode 求解（缺省实例名 mode；多实例走脚本）。
export function runMode() { return _job("run", "genie.run_mode()"); }

export function _startPolling() {
  if (termPollTimer) clearInterval(termPollTimer);
  termPollTimer = setInterval(async () => {
    let busy;
    try {
      busy = await pollOnce();   /* v2 环投影一拍（/events?since=） */
    } catch (e) {
      /* 输出通道断了：显性报错并停轮。绝不静默。 */
      termAppend("✗ 输出通道 " + (e && e.message ? e.message : e) + "\n", "term-err");
      clearInterval(termPollTimer); termPollTimer = null; termBusy = false;
      setStopVisible(false);
      return;
    }
    setStopVisible(!!busy);         /* 停止钮可见性 = worker 忙闲 */
    if (!busy) {
      clearInterval(termPollTimer);
      termPollTimer = null;
      termBusy = false;
      if (_pendingExec) {                            /* 排队命令自动续跑 */
        const p = _pendingExec; setPendingExec(null);
        _execFlow(p.label, p.submit);
      }
    }
  }, 350);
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
  const fdtdTab = document.getElementById("tab-fdtd");
  const modeTab = document.getElementById("tab-mode");
  if (fdtdTab) fdtdTab.hidden = !kinds.has("fdtd");
  if (modeTab) modeTab.hidden = !kinds.has("mode");
  for (const t of [fdtdTab, modeTab]) {
    if (t && t.hidden && t.getAttribute("aria-selected") === "true")
      document.getElementById("tab-design")?.click();
  }
}

/* ── 空闲持续订阅（G13①）：GUI 是 worker 的投影，不是"执行期才睁眼的
 * 观察者"。exec 期间 termExec 的 350ms 轮询在跑；空闲期本 2s 节拍
 * 接力——同一 since 增量机制，两种节奏。外部键盘（另一窗口）
 * 的编辑与输出由此流进本页（含输入 echo）。────────────────────── */
setInterval(async () => {
  if (termBusy || termPollTimer) return;   /* exec 轮询在管，不抢线 */
  try {
    await pollOnce();               /* v2 环投影：空闲 2s 接力 */
  } catch { /* 网络抖动：下个节拍再试 */ }
}, 2000);

(() => {   /* 输入行：Enter 执行 · ↑↓ 历史 · 点面即聚焦（VS Code 手感） */
  const inp = $("term-in");
  if (!inp) return;
  const dock = $("term-dock");
  if (dock) dock.addEventListener("click", () => {
    if (!window.getSelection().toString()) inp.focus();
  });
  const submit = () => {
    const code = inp.value;
    if (!code.trim()) return;
    inp.value = "";
    termHistIdx = -1; termDraft = "";
    if (termHistory[termHistory.length - 1] !== code) termHistory.push(code);
    termExec(code);
    inp.focus();
  };
  inp.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); submit(); }
    else if (e.key === "ArrowUp") {
      if (!termHistory.length) return;
      if (termHistIdx === -1) { termDraft = inp.value; termHistIdx = termHistory.length - 1; }
      else if (termHistIdx > 0) termHistIdx -= 1;
      inp.value = termHistory[termHistIdx];
    } else if (e.key === "ArrowDown") {
      if (termHistIdx === -1) return;
      termHistIdx += 1;
      if (termHistIdx >= termHistory.length) { termHistIdx = -1; inp.value = termDraft; }
      else inp.value = termHistory[termHistIdx];
    }
  });
})();

/* 停止当前执行（A2）：即时动作、无本地状态变更——worker 的 ⏹ 提示与
 * done 由输出环自然滚出并收尾（busy 翻 false 后停止钮随轮询自隐）。
 * stopPropagation：dock 点击有聚焦逻辑，点停止钮不把焦点抢回输入行。 */
$("term-stop").addEventListener("click", (e) => {
  e.stopPropagation();
  cancel().catch(() => {});   /* 取消在飞作业（genie.cancel 同门） */
});

if (termResetBtn) termResetBtn.addEventListener("click", (e) => {
  e.stopPropagation();
  restart().catch(() => {});   /* 重启 worker */
});

const termClearBtn = $("term-clear");
if (termClearBtn) termClearBtn.addEventListener("click", (e) => {
  e.stopPropagation();
  const out = $("term-out");
  if (out) out.textContent = "";
  termCloseBlock();
  _termLast = null;
});
