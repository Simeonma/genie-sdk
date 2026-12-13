import { get, post } from "../core/bus.js";
import { pollOnce } from "../core/ring.js";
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

export const getScript = () => get("/script?focus=0");
export const saveScript = (text) => post("/script", { text: String(text || "") });
export const saveScriptFile = (text, path) =>
  post("/script/save", path ? { text: String(text || ""), path } : { text: String(text || "") });

export function refreshScriptChip(s) {
  const el = document.getElementById("script-path");
  if (!el) return;
  const p = (s && s.path) || "";
  const dirty = !!(s && s.dirty);
  el.textContent = (dirty ? "● " : "") + (p || "（未绑定）");
  el.title = p;
  el.classList.toggle("dirty", dirty);
}

// Q133：cancel 按作业寻址——ids 省略 = 全停（Cancel job / Stop），传 ids =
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
      }
      refreshScriptChip(s);
    }).catch(() => {});
    let lastTypedAt = 0;
    const scriptBackfill = () => {
      if (document.activeElement === ed) return;      /* 焦点纪律 */
      if (Date.now() - lastTypedAt < 3000) return;    /* 防抖在飞 */
      getScript().then((s) => {
        if (s && typeof s.text === "string" && s.text !== ed.value) {
          ed.value = s.text;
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
