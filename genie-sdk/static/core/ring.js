import { exec, forgetExec, get } from "./bus.js";

const S = { epoch: null, since: 0, busy: false };
let _onBatch = null;

export function onBatch(fn) { _onBatch = fn; }

const nl = (t) => {
  const s = String(t == null ? "" : t);
  return /[\r\n]$/.test(s) ? s : s + "\n";
};

// 一批事件 → 显示层要的形状。
export function snapshot(batch) {
  const evs = batch.events || [];
  const base = (batch.since || 0) - evs.length;
  const lines = [], done = [];
  const datasets = [];
  const matfits = [];
  let cfg = null, resolved = null, cfgSeq = (batch.since || 0),
      lastProgress = null, matlib = null, matfit = null;
  for (let i = 0; i < evs.length; i++) {
    const ev = evs[i], seq = base + i;
    if (ev.ev === "out") {
      const kind = ev.kind || null;
      // 材料面事件：matlib = 库行，matfit = 库材的 n/k 数据 + 拟合曲线
      if (kind === "matlib") {
        matlib = ev.data || null;
        continue;
      }
      if (kind === "matfit") {
        matfit = ev.data || null;
        if (matfit) matfits.push(matfit);
        continue;
      }
      // 画图取数（Q68）：结构化数据不走终端，只交给 Visualize 面板
      if (kind === "dataset") {
        datasets.push(ev.data || {});
        continue;
      }
      if (kind === "progress") {
        lastProgress = ev.data || {};
        lines.push({ seq, kind: "job-progress", text: ev.text || "",
                     data: lastProgress });
        continue;
      }
      if (kind === "error") {
        lines.push({ seq, kind: "stderr", text: nl(ev.text) });
        continue;
      }
      lines.push({ seq, kind: "stdout", text: nl(ev.text) });
    } else if (ev.ev === "done") {
      done.push(ev);
      if (!ev.ok && ev.err) lines.push({ seq, kind: "stderr", text: nl(ev.err) });
    } else if (ev.ev === "cfg") {
      cfg = ev.cfg;
      resolved = ev.resolved || null;
      cfgSeq = seq;
    }
  }
  return {
    lines, done,
    busy: !!batch.busy,
    result: !!batch.result,
    cfg,
    resolved,
    cfg_seq: cfg ? cfgSeq : (batch.since || 0),
    job_progress: lastProgress,
    datasets,
    matlib,
    matfit,
    matfits,
  };
}

async function _pollOnce() {
  let batch = await get("/events?since=" + S.since);
  if (!batch) return S.busy;
  // The old cursor belongs to the previous host and may be past the new ring's end.
  const epochChanged = S.epoch !== null && batch.epoch !== S.epoch;
  if (epochChanged && S.since) batch = await get("/events?since=0");
  S.epoch = batch.epoch;
  S.since = batch.since;
  S.busy = !!batch.busy;
  const snap = snapshot(batch);
  if (_onBatch) _onBatch(snap, epochChanged);
  return S.busy;
}

/* 串行化：同一 since 被并发拉取会把同一批渲染两遍。 */
let _inFlight = null;
export function pollOnce() {
  if (_inFlight) return _inFlight;
  _inFlight = _pollOnce().finally(() => { _inFlight = null; });
  return _inFlight;
}

// Only short local edits are serialized. A busy worker or a new session must
// refuse the edit, never replay it later against a different model.
let pendingEdit = null;

export function submitEdit(code, { echo = false } = {}) {
  const epoch = S.epoch;
  const task = (pendingEdit || Promise.resolve()).then(async () => {
    // An output (e.g. a material preview) may precede its completion by one poll.
    if (S.busy) {
      if (_inFlight) await _inFlight;
      await pollOnce();
    }
    if (epoch !== S.epoch) throw new Error("Studio restarted. Check the current document.");
    if (S.busy) throw new Error("Studio is busy. Try again when it is idle.");
    return execChecked(code, { echo, ifCurrent: [epoch, S.since] });
  });
  pendingEdit = task;
  const clear = () => { if (pendingEdit === task) pendingEdit = null; };
  task.then(clear, clear);
  return task;
}

export async function flushEdits() {
  while (pendingEdit) await pendingEdit;
}

// A click can blur a field and start a write in the same event loop turn.
export async function runAfterEdits(code, opts) {
  await flushEdits();
  const reply = await exec(code, opts);
  if (reply?.busy) throw new Error("Studio is busy. The action was not started.");
  return reply;
}

// File decisions must include edits completed while a dialog was open.
// Never reuse a poll sent before that edit. The host verifies the cursor
// again under the same lock used to dispatch the action.
export async function currentCursor() {
  await flushEdits();
  if (_inFlight) await _inFlight;
  if (await pollOnce()) throw new Error("Studio is busy. Wait for the current action to finish.");
  return [S.epoch, S.since];
}

export async function execChecked(code, opts = {}) {
  let done = null;
  const r = await exec(code, { ...opts, onDone: (event) => { done = event; } });
  if (r?.id == null) throw new Error("Studio is busy. The action was not started.");
  try {
    let idle = false;
    while (!done) {
      const busy = await pollOnce();
      if (done) break;
      // A poll can read the ring just before done and busy just after it.
      if (idle && !busy) throw new Error("No completion received. Check the current document.");
      idle = !busy;
      await new Promise((resolve) => setTimeout(resolve, 60));
    }
    if (!done.ok) {
      const lines = String(done.err || "The action failed.").trim().split("\n");
      // Pydantic reports the reason before input metadata and its documentation link.
      const reason = lines.find((line) => line.includes(" [type="));
      const message = reason ? reason.split(" [type=")[0].trim().replace(/^Value error, /, "")
        : lines.at(-1);
      throw new Error(message);
    }
    return done;
  } finally {
    forgetExec(r.id);
  }
}

// Pull the acknowledgement even when the terminal is idle.
if (typeof window !== "undefined") {
  window.addEventListener("genie-exec-settled", () => {
    pollOnce().catch(() => {});
  });
}
