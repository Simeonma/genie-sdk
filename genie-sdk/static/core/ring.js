/* core/ring.js — 环投影（2026-11-23 从 app.js 下沉）
 *
 * 只做两件事：按 since 拉 /events；把一批事件归一化成
 * {lines, cfg, cfg_seq, job_progress, busy, result, epochChanged}。
 * **零显示层依赖**——拿到批次后交给注册的回调（boot 里注册），
 * 由回调喂终端/表单/树/3D。没有 origin/回声抑制（纯投影后不需要）。
 */
import { get } from "./bus.js";

const S = { epoch: null, since: 0, busy: false };
let _onBatch = null;

export function onBatch(fn) { _onBatch = fn; }

const nl = (t) => {
  const s = String(t == null ? "" : t);
  return /[\r\n]$/.test(s) ? s : s + "\n";
};

/* 一批事件 → 显示层要的形状。 */
export function snapshot(batch) {
  const evs = batch.events || [];
  const base = (batch.since || 0) - evs.length;
  const lines = [];
  const datasets = [];
  let cfg = null, resolved = null, cfgSeq = (batch.since || 0),
      lastProgress = null, matlib = null, matfit = null, matpoints = null;
  for (let i = 0; i < evs.length; i++) {
    const ev = evs[i], seq = base + i;
    if (ev.ev === "out") {
      const kind = ev.kind || null;
      /* 材料面事件（Q70/Q71）：matlib = 库行，matpoints = 拟合前的原始
       * 数据点，matfit = 拟合结果（数据点 + 拟合线）。三者都进材料卡。 */
      if (kind === "matlib") {
        matlib = ev.data || null;
        continue;
      }
      if (kind === "matfit") {
        matfit = ev.data || null;
        continue;
      }
      if (kind === "matpoints") {
        matpoints = ev.data || null;
        continue;
      }
      /* 画图取数（Q68）：结构化数据不走终端，只交给 Visualize 面板 */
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
      /* 求值孪生（2026-11-29）：worker 随 cfg 发来的同形状视图，表达式槽
       * 已解成数值——3D/派生读数吃 displayCfg，不吃文档形状。 */
      resolved = ev.resolved || null;
      cfgSeq = seq;
    }
  }
  return {
    lines,
    busy: !!batch.busy,
    result: !!batch.result,   /* 结果态 = host 的事实（Q131），每拍随 busy 一起投影 */
    cfg,
    resolved,
    cfg_seq: cfg ? cfgSeq : (batch.since || 0),
    job_progress: lastProgress,
    datasets,
    matlib,
    matfit,
    matpoints,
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

/* 写完成 → 立即读一拍（2026-11-28，站长拍）：表单写腿（bus.exec）只把
 * 命令交给 worker，结果在环里；这一拍把"写的结果"当场投影回来，回显
 * 延迟从 2s 空闲节拍降到一次往返。_inFlight 去重，连写只拍一次。
 * 2s 节拍保留——它只负责传播"不是我改的"改动（终端/另一窗口/agent）。 */
if (typeof window !== "undefined") {
  window.addEventListener("genie-exec-settled", () => {
    pollOnce().catch(() => {});
  });
}
