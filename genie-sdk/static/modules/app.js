import { get, post } from "../core/bus.js";
import { pollOnce } from "../core/ring.js";
/* modules/app.js — 账号 / 脚本文档 / 启动
 *
 * L-35 拔线（2026-11-23）：结果读桥（resultMeta/resultSeries）、扫参
 * （runSweep/expandAxes）、自动网格（autoGrid）全部移除，随各自模块
 * 重接（LEDGER L-37/L-38；L-43 已由 Q68 落地）。存活面 = 账号、脚本文档、取消/重启、
 * 启动序列（脚本回填 + 首拍轮询）。
 */
"use strict";

/* ── 账号 ────────────────────────────────────────────────────── */
export async function login(username, password) {
  const r = await post("/auth/login", { username, password });
  try { localStorage.setItem("genie_v2_username", username); } catch (e) {}
  return r;
}
export const logout = () => post("/auth/logout", {});
export const status = () => get("/auth");

/* ── 扫参账（REST 只读清单，非拼码）──────────────────────────── */
export async function getSweeps() {
  return get("/sweeps");
}

/* ── 脚本文档（编辑器缓冲，Q57：打字只进缓冲，磁盘走显式 Save）────── */
export const getScript = () => get("/script?focus=0");
export const saveScript = (text) => post("/script", { text: String(text || "") });
export const saveScriptFile = (text, path) =>
  post("/script/save", path ? { text: String(text || ""), path } : { text: String(text || "") });

/* ── 脚本头部标签（绑定路径 + 脏标；● = 缓冲 ≠ 上次落盘）──────────── */
export function refreshScriptChip(s) {
  const el = document.getElementById("script-path");
  if (!el) return;
  const p = (s && s.path) || "";
  const dirty = !!(s && s.dirty);
  el.textContent = (dirty ? "● " : "") + (p || "（未绑定）");
  el.title = p;
  el.classList.toggle("dirty", dirty);
}

/* ── 取消/重启（会话级动作）──────────────────────────────────── */
/* Q133：cancel 按作业寻址——ids 省略 = 全停（Cancel job / Stop），传 ids =
 * 只停那些（行上的 ✕）。与 run 的寻址对称，不另造词。 */
export const cancel = (jobIds) =>
  post("/cancel", jobIds && jobIds.length ? { job_ids: jobIds } : {});
export const restart = () => post("/restart", {});

/* ── 启动（DOM 就绪后：脚本载入 + 打字进缓冲 + 首拍）──────────── */
document.addEventListener("DOMContentLoaded", function () {
  const ed = document.getElementById("code-editor");
  if (ed) {
    getScript().then((s) => {
      if (s && typeof s.text === "string" && s.text && document.activeElement !== ed) {
        ed.value = s.text;
        if (typeof hlRefresh === "function") hlRefresh();
      }
      refreshScriptChip(s);
    }).catch(() => {});
    /* L-95 收口（2026-12-07 站长拍 B）：编辑器跟随缓冲——agent / 终端 /
     * 另一窗口改了脚本文本，空闲拍回填可见（与环的 2s 节拍同频）。
     * 双守卫：焦点中（activeElement）不回填；刚打过字 3s 内不回填
     * （防抖还在飞，用户的字没到缓冲——盖了就丢字）。 */
    let lastTypedAt = 0;
    const scriptBackfill = () => {
      if (document.activeElement === ed) return;      /* 焦点纪律 */
      if (Date.now() - lastTypedAt < 3000) return;    /* 防抖在飞 */
      getScript().then((s) => {
        if (s && typeof s.text === "string" && s.text !== ed.value) {
          ed.value = s.text;
          if (typeof hlRefresh === "function") hlRefresh();
        }
        refreshScriptChip(s);
      }).catch(() => {});
    };
    setInterval(scriptBackfill, 2000);
    window.__scriptBackfill = scriptBackfill;   /* 测试钩子：确定性驱动一拍 */
    let timer = null;
    ed.addEventListener("input", () => {
      lastTypedAt = Date.now();
      refreshScriptChip({ dirty: true });               /* 就地标脏（焦点期服务端 tick 不来） */
      if (timer) clearTimeout(timer);
      timer = setTimeout(() => { saveScript(ed.value).catch(() => {}); }, 400);
    });
    ed.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
        e.preventDefault();
        e.stopPropagation();   /* 编辑器里 Ctrl+S = 显式存盘；不冒泡给全局的文档 Save 腿 */
        saveScriptFile(ed.value).then(refreshScriptChip).catch(() => {});
      }
    });
  }
  setTimeout(() => { pollOnce().catch(() => {}); }, 0);
});
