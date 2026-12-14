import { get } from "./bus.js";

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
  const lines = [];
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
      if (!ev.ok && ev.err) lines.push({ seq, kind: "stderr", text: nl(ev.err) });
    } else if (ev.ev === "cfg") {
      cfg = ev.cfg;
      resolved = ev.resolved || null;
      cfgSeq = seq;
    }
  }
  return {
    lines,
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
  const batch = await get("/events?since=" + S.since);
  if (!batch) return S.busy;
  let epochChanged = false;
  if (S.epoch !== null && batch.epoch !== S.epoch) {
    S.epoch = batch.epoch;
    S.since = 0;
    epochChanged = true;
  }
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

// 写完成 → 立即读一拍（2026-11-28，站长拍）：表单写腿（bus.exec）只把
if (typeof window !== "undefined") {
  window.addEventListener("genie-exec-settled", () => {
    pollOnce().catch(() => {});
  });
}
