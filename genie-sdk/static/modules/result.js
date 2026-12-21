import { renderInspector } from "./inspector.js";
import { cancel } from "./app.js";
import { toast } from "./state.js";
import { runBtnRefresh } from "./toolbar.js";
import { post } from "../core/bus.js";
import { pollOnce } from "../core/ring.js";
import { el } from "./util.js";
export let resultMode = false;

/* 结果态锁：输入件 disabled 防键盘 + 工具栏加对象按钮 disabled；
 * CSS(body.result-mode) 补 pointer-events+视觉降权；MutationObserver
 * 兜表单重渲染（树上点对象→FormPanel 重建→新输入件再上锁） */
export let __resultLockMO = null;
export const __RESULT_LOCK_TB = ["tb-mat-btns", "tb-geo-btns", "tb-src-btns",
  "tb-mon-btns", "tb-mesh-btns", "tb-solver-btns", "tb-fdtd-run-btns",
  "tb-study-btns", "tb-ana-box"];

// 结果态锁得住的工具栏钮逐个走一遍（#submit 除外：Run⇄Edit 是钥匙，runBtnRefresh 管它）。
function _resultTbButtons(fn) {
  for (const id of __RESULT_LOCK_TB) {
    const g = document.getElementById(id);
    if (g) g.querySelectorAll("button").forEach(fn);
  }
}

// 上结果态锁：全禁用，本来可按的记号（解锁只解记了号的）。
function _lockResultToolbar() {
  _resultTbButtons((b) => {
    if (b.id === "submit") return;
    if (!b.disabled) b.dataset.resultLocked = "1";
    b.disabled = true;
  });
}
export function __lockConfigInputs() {
  const c = document.getElementById("config-content");
  if (c) {
    /* 扫参面（参数页底部的入口 + 扫参页本身）是**只读模型上的新动作**：
     * 扫描不写当前 cfg，所以结果态的读锁不该锁它。 */
    c.querySelectorAll("input, select, textarea").forEach(el => {
      if (el.closest(".sweep-page")) return;
      el.disabled = true;
    });
    c.querySelectorAll("button").forEach(b => {
      if (b.closest(".plot-open-btn")) return;
      if (b.closest(".sweep-page")) return;
      b.disabled = true;
    });
  }
  _lockResultToolbar();
}
export function __startResultLock() {
  __lockConfigInputs();
  const c = document.getElementById("config-content");
  if (!c || __resultLockMO) return;
  __resultLockMO = new MutationObserver(__lockConfigInputs);
  __resultLockMO.observe(c, { childList: true, subtree: true });
}
export function __stopResultLock() {
  if (__resultLockMO) { __resultLockMO.disconnect(); __resultLockMO = null; }
  renderInspector();   // 重建当前表单 → 恢复各控件的本来 disabled 逻辑
  /* 只解我们锁上的：本来就 disabled 的（PSO 占位钮等）保持原样 */
  _resultTbButtons((b) => {
    if (!b.hasAttribute("data-result-locked")) return;
    b.disabled = false;
    delete b.dataset.resultLocked;
  });
}

// 进 / 出的唯一调用方 = boot 的每拍投影（host 的事实）；这里只管锁与按钮文案。
export function enterResult() {
  if (resultMode) return;   /* 已在结果态：直接返回 */
  document.body.classList.add("result-mode");
  resultMode = true;
  renderInspector();
  __startResultLock();
  runBtnRefresh();          /* 模式状态由按钮文案(Run⇄Edit) + 工具栏灰锁表达 */
}

export function exitResult() {
  document.body.classList.remove("result-mode");
  resultMode = false;
  __stopResultLock();
  runBtnRefresh();
}

// Edit 钮（工具栏 #submit / 脚本头 #run-py 的结果态形态）：事实住 host——
export function requestEdit() {
  return post("/edit", {})
    .then(() => pollOnce())
    .catch((e) => toast("Edit failed: " + (e && e.message || e), "err"));
}

const RUN_TOOLBAR_BOXES = ["tb-file-box", "tb-mat-box", "tb-geo-box",
  "tb-solver-box", "tb-study-box", "tb-mesh-box", "tb-src-box",
  "tb-mon-box", "tb-run-box", "tb-fdtd-run-box", "tb-mode-run-box", "tb-rcwa-run-box"];
const RUN_LOCK_IDS = ["file-new-btn", "file-open-btn", "file-save-btn",
  "file-saveas-btn", "file-setdir-btn", "script-open-btn",
  "script-save-btn", "script-saveas-btn", "term-reset"];
let _runPanel = null, _runLock = false, _cancelPending = false;
let _runObs = null, _runJob = "";
let _runDone = false, _runClosed = false;
let _rowsExpanded = false, _lastRollup = null;

function _ensureRunPanel() {
  if (_runPanel) return _runPanel;
  const root = el("div", "run-panel hidden");
  root.id = "run-panel";
  root.setAttribute("role", "dialog");
  root.setAttribute("aria-live", "polite");
  const head = el("div", "run-panel-head");
  head.appendChild(el("span", "run-panel-title", "Running"));
  head.appendChild(el("span", "run-panel-counts", ""));
  const min = el("button", "run-panel-min", "–");
  min.type = "button";
  min.title = "Minimize";
  min.addEventListener("click", () => {
    const on = root.classList.toggle("min");
    min.textContent = on ? "＋" : "–";
    min.title = on ? "Restore" : "Minimize";
  });
  head.appendChild(min);
  const body = el("div", "run-panel-body");
  body.appendChild(el("div", "run-panel-rows"));
  body.appendChild(el("div", "run-panel-note",
    "Editing is locked while running · 3D and terminal stay available"));
  const acts = el("div", "run-panel-acts");
  const cb = el("button", "mini run-cancel", "Cancel job");
  cb.type = "button";
  cb.addEventListener("click", () => {
    if (_runDone) { closeRun(); return; }
    if (_cancelPending) return;
    _cancelPending = true;
    cb.disabled = true;
    cb.textContent = "Cancelling…";
    cancel()
      .then(() => { cb.textContent = "Waiting for the job to finish…"; })
      .catch(() => {
        _cancelPending = false;
        cb.disabled = false;
        cb.textContent = "Cancel job (retry)";
      });
  });
  acts.appendChild(cb);
  root.appendChild(head);
  root.appendChild(body);
  root.appendChild(acts);
  document.body.appendChild(root);
  _runPanel = root;
  return root;
}

function _lockConfigNow() {
  const c = document.getElementById("config-content");
  if (!c) return;
  c.querySelectorAll("input, select, textarea").forEach((el) => {
    el.disabled = true;
  });
  c.querySelectorAll("button").forEach((b) => {
    if (b.closest(".plot-open-btn")) return;   /* Plot = 只读动作 */
    b.disabled = true;
  });
}

function _lockEditSurfaces() {
  if (_runLock) return;
  _runLock = true;
  document.body.classList.add("run-lock");
  const ed = document.getElementById("code-editor");
  if (ed) ed.readOnly = true;
  const ti = document.getElementById("term-in");
  if (ti) ti.disabled = true;
  _lockConfigNow();
  for (const id of RUN_TOOLBAR_BOXES) {
    const box = document.getElementById(id);
    if (box) box.querySelectorAll("button").forEach((b) => { b.disabled = true; });
  }
  for (const id of RUN_LOCK_IDS) {
    const b = document.getElementById(id);
    if (b) b.disabled = true;
  }
  if (!_runObs) {
    const c = document.getElementById("config-content");
    if (c) {
      _runObs = new MutationObserver(_lockConfigNow);
      _runObs.observe(c, { childList: true, subtree: true });
    }
  }
}

function _unlockEditSurfaces() {
  document.body.classList.remove("run-lock");
  const ed = document.getElementById("code-editor");
  if (ed) ed.readOnly = false;
  const ti = document.getElementById("term-in");
  if (ti) ti.disabled = false;
  if (_runObs) { _runObs.disconnect(); _runObs = null; }
  renderInspector();          /* 恢复表单的本来 disabled 逻辑 */
  for (const id of RUN_TOOLBAR_BOXES) {
    const box = document.getElementById(id);
    if (box) box.querySelectorAll("button").forEach((b) => { b.disabled = false; });
  }
  for (const id of RUN_LOCK_IDS) {
    const b = document.getElementById(id);
    if (b) b.disabled = false;
  }
  // 批 allTerminal 收窗时结果态可能已上锁：这里只解运行锁，结果态的锁重新上。
  if (resultMode) _lockResultToolbar();
  runBtnRefresh();
}

export function runLocked() { return _runLock; }

function _completeRun(status) {
  if (_runClosed) return;
  const wasCancel = _cancelPending;
  _runDone = true;
  _cancelPending = false;
  if (_runLock) { _runLock = false; _unlockEditSurfaces(); }
  const root = _ensureRunPanel();
  root.classList.remove("hidden", "is-done", "is-failed", "is-canceled");
  const kind = wasCancel ? "canceled" : (status || "done");
  root.classList.add("is-done");
  if (kind === "failed") root.classList.add("is-failed");
  if (kind === "canceled") root.classList.add("is-canceled");
  const q = (s) => root.querySelector(s);
  q(".run-panel-title").textContent =
    kind === "failed" ? "Failed" : kind === "canceled" ? "Canceled" : "Finished";
  q(".run-panel-note").textContent =
    kind === "failed" ? "Result mode — check the terminal for the error"
      : "Result mode — Press Edit to return";
  const cb = q(".run-cancel");
  cb.classList.remove("hidden");
  cb.classList.add("is-close");
  cb.disabled = false;
  cb.textContent = "Close";
  _renderRows();
}

export function closeRun() {
  _runClosed = true;
  _runDone = false;
  if (_runPanel) {
    _runPanel.classList.add("hidden");
    _runPanel.classList.remove("min");
    const min = _runPanel.querySelector(".run-panel-min");
    if (min) { min.textContent = "–"; min.title = "Minimize"; }
  }
}

// 批 allTerminal：只有终态集合包含当前作业时才收窗（旧 rollup 不干扰）。
export function finishRunForJobs(ids, failed) {
  if (_runJob && ids && ids.length && !ids.includes(_runJob)) return;
  _completeRun(failed ? "failed" : "done");
}

const _TERMINAL = new Set(["done", "failed", "killed", "canceled"]);
const _STATE_LABEL = { queued: "Queued", submitting: "Queued",
                       pending: "Queued", running: "Running",
                       done: "Done", failed: "Failed", killed: "Killed",
                       canceled: "Canceled" };

function _etaText(etaS) {
  const eta = Number(etaS);
  if (!isFinite(eta) || eta < 0) return "";
  return "~" + (eta >= 90 ? Math.round(eta / 60) + " min left"
                          : Math.round(eta) + " s left");
}

function _reasonText(reason) {
  const r = String(reason || "");
  if (!r) return "";
  if (/^Resources/i.test(r)) return "waiting for free GPUs";
  if (/^Priority/i.test(r)) return "behind higher-priority jobs";
  if (/^(QOS|Assoc|MaxSubmitJob|MaxJobPrio)/i.test(r)) return "account limit reached";
  if (/^Dependency/i.test(r)) return "waiting for another job to finish";
  if (/^JobHeld/i.test(r)) return "held";
  return r;
}

function _rowDetail(s) {
  const parts = [];
  if (s.state === "running") {
    const m = /^(\d+)\/(\d+)$/.exec(String(s.progress || ""));
    if (m) {
      const pct = Math.min(100, Math.round(+m[1] / +m[2] * 100));
      parts.push(pct + "% · " + m[1] + "/" + m[2] + " steps");
    } else {
      parts.push("starting…");
    }
    parts.push(_etaText(s.eta_s));
    const er = Number(s.energy_ratio);
    if (isFinite(er) && er > 0 && er < 1) {
      parts.push("energy " + (er < 0.001 ? er.toExponential(0) : er.toFixed(2)));
    }
  } else if (s.state === "queued" || s.state === "pending") {
    if (s.queue_pos) parts.push("#" + s.queue_pos + " in queue");
    const why = _reasonText(s.queue_reason);
    if (why) parts.push(why);
  } else if (s.state === "failed" || s.state === "killed") {
    if (s.error) parts.push(String(s.error).slice(0, 60));
  }
  return parts.filter(Boolean).join(" · ");
}

function _runRow(id, s) {
  const row = el("div", "run-row st-" + s.state
                  + (s.kind === "build" ? " kind-build" : ""));
  row.appendChild(el("span", "run-row-id", id.slice(0, 8)));
  // the row says what the job is: Run = a simulation, Build = a measurement
  const label = (s.kind === "build" ? "Build" : _STATE_LABEL[s.state] || s.state);
  row.appendChild(el("span", "run-row-state", label
                      + (s.kind === "build" ? " · "
                         + (_STATE_LABEL[s.state] || s.state) : "")));
  row.appendChild(el("span", "run-row-detail", _rowDetail(s)));
  if (s.state === "running") {
    const bar = el("div", "jobprog-bar");
    const m = /^(\d+)\/(\d+)$/.exec(String(s.progress || ""));
    bar.classList.toggle("ind", !m);
    const i = el("i");
    if (m) i.style.width =
      Math.min(100, Math.round(+m[1] / +m[2] * 100)) + "%";
    bar.appendChild(i);
    row.appendChild(bar);
  }
  if (!_TERMINAL.has(s.state)) {
    const x = el("button", "run-row-x", "✕");
    x.type = "button";
    x.title = "Cancel this job";
    x.addEventListener("click", (e) => {
      e.stopPropagation();
      x.disabled = true;
      cancel([id]).catch((err) => toast("Cancel failed: " + (err && err.message || err), "err"));
    });
    row.appendChild(x);
  }
  return row;
}

function _renderRows() {
  if (!_runPanel || !_lastRollup) return;
  const jobs = _lastRollup.jobs;
  const ids = Object.keys(jobs);
  let done = 0, bad = 0, act = 0;
  for (const id of ids) {
    const st = jobs[id].state;
    if (st === "done") done += 1;
    else if (_TERMINAL.has(st)) bad += 1;
    else act += 1;
  }
  const q = (s) => _runPanel.querySelector(s);
  q(".run-panel-counts").textContent =
    [act ? act + " running" : "",
     done ? done + " finished" : "", bad ? bad + " failed" : ""]
      .filter(Boolean).join(" · ");
  const box = q(".run-panel-rows");
  box.textContent = "";
  for (const id of ids) {
    if (!_TERMINAL.has(jobs[id].state)) box.appendChild(_runRow(id, jobs[id]));
  }
  if (done + bad) {
    const sum = el("button", "run-row-sum",
      (_rowsExpanded ? "▾ " : "▸ ") + done + " finished"
      + (bad ? " · " + bad + " failed" : ""));
    sum.type = "button";
    sum.title = _rowsExpanded ? "Collapse finished jobs"
                              : "Expand finished jobs";
    sum.addEventListener("click", () => {
      _rowsExpanded = !_rowsExpanded;
      _renderRows();
    });
    box.appendChild(sum);
    if (_rowsExpanded) {
      for (const id of ids) {
        if (_TERMINAL.has(jobs[id].state)) {
          box.appendChild(_runRow(id, jobs[id]));
        }
      }
    }
  }
}

// 唯一入口（boot 每拍喂最新一帧 rollup）。首拍立面板 + 上锁（Q126：
export function runRows(data) {
  if (!data || !data.jobs) return;
  const ids = Object.keys(data.jobs);
  if (!ids.length) return;
  _lastRollup = data;
  const active = ids.filter((id) => !_TERMINAL.has(data.jobs[id].state));
  if (!active.length && _runJob && !ids.includes(_runJob)) return;
  if (active.length && !_runClosed) {
    const root = _ensureRunPanel();
    root.classList.remove("hidden", "is-done", "is-failed", "is-canceled");
    _runDone = false;
    _runJob = active[0];
    const q = (s) => root.querySelector(s);
    q(".run-panel-title").textContent = "Running";
    q(".run-panel-note").textContent =
      "Editing is locked while running · 3D and terminal stay available";
    const cb = q(".run-cancel");
    cb.classList.remove("is-close", "hidden");
    if (!_cancelPending) { cb.disabled = false; cb.textContent = "Cancel job"; }
    if (!_runLock) _lockEditSurfaces();
  }
  _renderRows();
  if (!active.length) {
    finishRunForJobs(ids, Number(data.failed) > 0);
  }
}
