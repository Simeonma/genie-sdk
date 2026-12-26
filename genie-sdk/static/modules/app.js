import { get, post } from "../core/bus.js";
import { pollOnce } from "../core/ring.js";
import { toast } from "./state.js";
/* modules/app.js — 账号 / 扫参账只读清单 / 脚本文档（缓冲 / 落盘 / 头部标签）/ 取消重启 /
 * 启动序列（编辑器缓冲回填 + 首拍轮询）。ES module：依赖经 import。 */
"use strict";

export async function login(username, password) {
  const r = await post("/auth/login", { username, password });
  try { localStorage.setItem("genie_v2_username", username); } catch (e) {}
  return r;
}
export const logout = () => post("/auth/logout", {});
export const status = () => get("/auth");

export async function getSweeps() {
  return get("/sweeps");
}

// Reads, buffered writes and explicit saves all refer to the same editor.
// Changing the draft invalidates every read that started before the edit.
let revision = 0, lastTypedAt = 0, timer = null;
let unsent = false, switching = false, reading = false;
let writes = Promise.resolve();

function refreshScriptChip(s) {
  const el = document.getElementById("script-path");
  if (!el) return;
  const p = s.path ?? el.title;
  const dirty = !!s.dirty;
  el.textContent = (dirty ? "● " : "") + (p?.split(/[\\/]/).pop() || "Untitled script");
  el.title = p;
  el.classList.toggle("dirty", dirty);
}

async function scriptBackfill() {
  const ed = document.getElementById("code-editor");
  const hold = () => !ed || switching || unsent || document.activeElement === ed
    || Date.now() - lastTypedAt < 3000;
  if (reading || hold()) return;
  reading = true;
  const ticket = revision;
  const s = await get("/script?focus=0").catch(() => null);
  reading = false;
  if (!s || ticket !== revision || hold()) return;
  if (typeof s.text === "string" && ed.value !== s.text) ed.value = s.text;
  refreshScriptChip(s);
}

function writeScript(save, path) {
  if (switching) return;
  clearTimeout(timer);
  const ticket = ++revision;
  const text = document.getElementById("code-editor").value;
  unsent = true;
  // Preserve input order even when a buffered write overlaps Ctrl+S.
  writes = writes.then(async () => {
    try {
      const r = await post(save ? "/script/save" : "/script", path ? { text, path } : { text });
      if (ticket === revision) unsent = false;
      if (save) refreshScriptChip({ path: r.path, dirty: ticket !== revision });
      return r;
    } catch (e) {
      toast((save ? "Could not save script. " : "Could not sync draft. ") + e.message, "err");
    }
  });
  return writes;
}

export const scriptSave = (path) => writeScript(true, path);

// The editor can be ahead of the host until its debounced write completes.
export function scriptNeedsSave() {
  return switching || unsent || document.getElementById("script-path").classList.contains("dirty");
}

export async function switchScript(changeTarget) {
  if (switching) return;
  const ed = document.getElementById("code-editor");
  if (unsent) await writeScript(false);
  if (unsent) throw new Error("The current draft is still being edited.");
  switching = true;
  ed.disabled = true;
  ++revision;
  try {
    await changeTarget();
    const s = await get("/script?focus=0");
    ed.value = s.text;
    lastTypedAt = 0;
    refreshScriptChip(s);
  } finally {
    ed.disabled = false;
    switching = false;
  }
}

// Q133：cancel 按作业寻址——ids 省略 = 全停（Cancel job / Stop），传 ids =
export const cancel = (jobIds) =>
  post("/cancel", jobIds && jobIds.length ? { job_ids: jobIds } : {});
export const restart = () => post("/restart", {});

/* ── 启动（DOM 就绪后：脚本载入 + 打字进缓冲 + 首拍）──────────── */
document.addEventListener("DOMContentLoaded", function () {
  const ed = document.getElementById("code-editor");
  if (ed) {
    scriptBackfill();
    setInterval(scriptBackfill, 2000);
    window.__scriptBackfill = scriptBackfill;   /* 测试钩子：确定性驱动一拍 */
    ed.addEventListener("input", () => {
      ++revision;
      unsent = true;
      lastTypedAt = Date.now();
      refreshScriptChip({ dirty: true });               /* 就地标脏（焦点期服务端 tick 不来） */
      clearTimeout(timer);
      timer = setTimeout(() => writeScript(false), 400);
    });
    ed.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        e.stopPropagation();   /* 编辑器里 Ctrl+S = 显式存盘；不冒泡给全局的文档 Save 腿 */
        scriptSave();
      }
    });
  }
  setTimeout(() => { pollOnce().catch(() => {}); }, 0);
});
