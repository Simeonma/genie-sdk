import { renderInspector } from "./inspector.js";
import { cancel } from "./app.js";
import { toast } from "./state.js";
import { runBtnRefresh } from "./toolbar.js";
import { post } from "../core/bus.js";
import { pollOnce } from "../core/ring.js";
/* modules/result.js — 结果模式 + 行长进度（纯投影）
 *
 * Plot 多卡/折线/热图机器已删（站长拍 2026-11-23）；Q68 重做为独立
 * Visualize 面板（modules/visualize.js）。存活面：结果态显示与只读锁、
 * 行长进度浮窗（站长拍 2026-12-06：一行 = 一个作业的真相，单跑 = 一行、
 * 扫参 = N 行；批汇总 n/N 降级为头部派生计数；终态行折叠成合计、可展开）。
 * 结果态**事实住 host**（Q131）：进 = 一批作业了结，出 = Edit 或新一批
 * 进场；GUI 不从回放或批汇总里推它，boot 每拍按 /events 的 result 投影。 */
export let resultMode = false;

/* 结果态锁：输入件 disabled 防键盘 + 工具栏加对象按钮 disabled；
 * CSS(body.result-mode) 补 pointer-events+视觉降权；MutationObserver
 * 兜表单重渲染（树上点对象→FormPanel 重建→新输入件再上锁） */
export let __resultLockMO = null;
/* 结果态锁的功能区组：改模型的一切入口——材料 / 几何 / 源 / 监视器 / 网格
 * * / 求解器（Build、Auto mesh）/ 扫参与分析的新建。Run 钮自己变 Edit
 * * （钥匙），不在锁内；Plot 是只读动作（Q68）。站长实机 2026-12-06：
 * * 跑完还能按 Build / Mesh 是漏洞——build(auto_grid) 回填段表 = 改模型。*/
export const __RESULT_LOCK_TB = ["tb-mat-btns", "tb-geo-btns", "tb-src-btns",
  "tb-mon-btns", "tb-mesh-btns", "tb-solver-btns", "tb-fdtd-run-btns",
  "tb-study-btns", "tb-ana-box"];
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
      /* Plot 是只读动作（Q68）：结果态正是它该可用的时候，不锁。 */
      if (b.closest(".plot-open-btn")) return;
      if (b.closest(".sweep-page")) return;
      b.disabled = true;
    });
  }
  for (const id of __RESULT_LOCK_TB) {
    const g = document.getElementById(id);
    if (!g) continue;
    g.querySelectorAll("button").forEach((b) => {
      if (b.id === "submit") return;     /* Run→Edit 是钥匙，runBtnRefresh 管它 */
      if (!b.disabled) b.dataset.resultLocked = "1";   /* 记住本来可按的 */
      b.disabled = true;
    });
  }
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
  for (const id of __RESULT_LOCK_TB) {
    const g = document.getElementById(id);
    if (!g) continue;
    /* 只解我们锁上的：本来就 disabled 的（PSO 占位钮等）保持原样 */
    g.querySelectorAll("button[data-result-locked]").forEach((b) => {
      b.disabled = false; delete b.dataset.resultLocked;
    });
  }
}

/* 进 / 出的唯一调用方 = boot 的每拍投影（host 的事实，Q131）；这里只管
 * 显示：body.result-mode + 表单与工具栏只读锁 + 按钮文案（Run ⇄ Edit）。 */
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

/* Edit 钮（工具栏 #submit / 脚本头 #run-py 的结果态形态）：事实住 host——
 * 这里只告诉主人，显示随下一拍投影跟上（主动读一拍，不等 2s 空闲节拍）。 */
export function requestEdit() {
  return post("/edit", {})
    .then(() => pollOnce())
    .catch((e) => toast("Edit failed: " + (e && e.message || e), "err"));
}

/* ── Q125 运行浮窗 + 编辑锁（B 案）────────────────────────────────
 * 进度不再写 Script 卡头：运行时右下角浮出小窗（可最小化）；
 * 运行中锁编辑面（脚本编辑器/表单/工具栏编辑组/文件与脚本动作/
 * 终端输入/重启），3D 视图、终端输出滚动、树选中/Plot 只读动作照常。
 * Run 不锁：点了 = 排队（term.js 的 _pendingExec），当前作业跑完自动
 * 续跑——这是 Q125 之前就有的手感，别再把 Run 禁成死键（2026-12-05）。
 * 作业结束/失败/取消自动收起；页面刷新/重连时由 worker 状态恢复。 */
const RUN_TOOLBAR_BOXES = ["tb-file-box", "tb-mat-box", "tb-geo-box",
  "tb-solver-box", "tb-study-box", "tb-mesh-box", "tb-src-box",
  "tb-mon-box", "tb-run-box", "tb-fdtd-run-box", "tb-mode-run-box"];
const RUN_LOCK_IDS = ["file-new-btn", "file-open-btn", "file-save-btn",
  "file-saveas-btn", "file-setdir-btn", "script-open-btn",
  "script-save-btn", "script-saveas-btn", "term-reset"];
let _runPanel = null, _runLock = false, _cancelPending = false;
let _runObs = null, _runJob = "";
let _runDone = false, _runClosed = false;
let _rowsExpanded = false, _lastRollup = null;

function _rn(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

function _ensureRunPanel() {
  if (_runPanel) return _runPanel;
  const root = _rn("div", "run-panel hidden");
  root.id = "run-panel";
  root.setAttribute("role", "dialog");
  root.setAttribute("aria-live", "polite");
  const head = _rn("div", "run-panel-head");
  head.appendChild(_rn("span", "run-panel-title", "Running"));
  head.appendChild(_rn("span", "run-panel-counts", ""));
  const min = _rn("button", "run-panel-min", "–");
  min.type = "button";
  min.title = "Minimize";
  min.addEventListener("click", () => {
    const on = root.classList.toggle("min");
    min.textContent = on ? "＋" : "–";
    min.title = on ? "Restore" : "Minimize";
  });
  head.appendChild(min);
  const body = _rn("div", "run-panel-body");
  body.appendChild(_rn("div", "run-panel-rows"));
  body.appendChild(_rn("div", "run-panel-note",
    "Editing is locked while running · 3D and terminal stay available"));
  const acts = _rn("div", "run-panel-acts");
  const cb = _rn("button", "mini run-cancel", "Cancel job");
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
  /* 批 allTerminal 收窗时结果态可能已上锁（Q125）：别把结果态的
   * toolbar 组解锁——释放只恢复运行锁自己的那层。走同一个上锁函数
   * （它豁免 #submit：Edit 是钥匙；站长实机 2026-12-06 抓出这里曾把
   * Edit 一起锁死）。 */
  if (resultMode) {
    for (const id of __RESULT_LOCK_TB) {
      const g = document.getElementById(id);
      if (!g) continue;
      g.querySelectorAll("button").forEach((b) => {
        if (b.id === "submit") return;
        if (!b.disabled) b.dataset.resultLocked = "1";
        b.disabled = true;
      });
    }
  }
  runBtnRefresh();
}

export function runLocked() { return _runLock; }
/* 当前批的活动锚（首帧活动作业；旧批终态帧拦截用）。 */

/* 运行结束 → 浮窗留在“完成态”（Q126：不再自动消失），解锁编辑面；
 * 关窗 = 用户点 Close（或下一次运行把它复用回 Running）。行照常显示
 * （终态合计 + 可展开）。 */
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

/* 批 allTerminal：只有终态集合包含当前作业时才收窗（旧 rollup 不干扰）。
 * 结果态不在这里进——那是 host 的事实，boot 每拍投影（Q131）。 */
export function finishRunForJobs(ids, failed) {
  if (_runJob && ids && ids.length && !ids.includes(_runJob)) return;
  _completeRun(failed ? "failed" : "done");
}

/* ── 行长进度（站长拍 2026-12-06）：一行 = 一个作业的真相 ──────────
 * 数据 = 环里最新一帧 rollup（boot 每拍喂 snap.job_progress）：
 * {total, done, failed, jobs: {id: {state, queue_pos?, progress?,
 * eta_s?, energy_ratio?, error?}}}。单跑 = 一行（N=1 的退化）、扫参 =
 * N 行；头部的派生计数（n done · m failed）取代批汇总 n/N；终态行
 * 折叠成合计行（可展开——设计 A）。Queued/Pending（L-97：排队不再冒
 * 充 running）/Running 行常驻顶部，各带自己的位次/步数/ETA。
 * 相位浮窗（Submitting/Queued/Downloading 三个标签——审计实锤从未
 * 显示过）、样本外推 ETA 与扫参页状态行（哑喂）随本设计退役；
 * worker 的 rollup 也不再整份携带 digest（L-98③，worker/chain.py）。 */
const _TERMINAL = new Set(["done", "failed", "killed", "canceled"]);
/* 显示词折叠（站长拍 2026-12-06）：线词表 queued/submitting/pending 必须精确
 * （pending 回落 queued = dispatcher 重复提交），但对用户它们是一件事——
 * "提交了，在等"。显示层合一个 Queued（带位次 + 原因），投影不造词。 */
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

/* 排队原因 → 用户话（站长 2026-12-06：文案要读得懂、全英文）。认不出的
 * 家族原样透出——诚实优先于好看，未知原因不编。 */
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
  const row = _rn("div", "run-row st-" + s.state
                  + (s.kind === "build" ? " kind-build" : ""));
  row.appendChild(_rn("span", "run-row-id", id.slice(0, 8)));
  /* the row says what the job is: Run = a simulation, Build = a measurement
   * of the document (Q133) — queued/running/done all carry the kind */
  const label = (s.kind === "build" ? "Build" : _STATE_LABEL[s.state] || s.state);
  row.appendChild(_rn("span", "run-row-state", label
                      + (s.kind === "build" ? " · "
                         + (_STATE_LABEL[s.state] || s.state) : "")));
  row.appendChild(_rn("span", "run-row-detail", _rowDetail(s)));
  if (s.state === "running") {
    const bar = _rn("div", "jobprog-bar");
    const m = /^(\d+)\/(\d+)$/.exec(String(s.progress || ""));
    bar.classList.toggle("ind", !m);
    const i = _rn("i");
    if (m) i.style.width =
      Math.min(100, Math.round(+m[1] / +m[2] * 100)) + "%";
    bar.appendChild(i);
    row.appendChild(bar);
  }
  if (!_TERMINAL.has(s.state)) {
    const x = _rn("button", "run-row-x", "✕");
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
    const sum = _rn("button", "run-row-sum",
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

/* 唯一入口（boot 每拍喂最新一帧 rollup）。首拍立面板 + 上锁（Q126：
 * 完成态被下一次运行复用回 Running）；运行中 Close 后不重开（用户主动
 * 收起，作业照跑）。allTerminal → 收完成态；结果态本身仍归 host 投影
 * （Q131），这里不碰。 */
export function runRows(data) {
  if (!data || !data.jobs) return;
  const ids = Object.keys(data.jobs);
  if (!ids.length) return;
  _lastRollup = data;
  const active = ids.filter((id) => !_TERMINAL.has(data.jobs[id].state));
  /* 旧批的**终态**帧不干扰新运行（新批首帧 = 活动帧，照常接管——
   * 2026-12-06 走查抓出：旧守卫把同会话第二跑的活动帧也丢了）；
   * 刷新后 _runJob 为空，回放的完成帧照常恢复完成态（Q126）。 */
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
