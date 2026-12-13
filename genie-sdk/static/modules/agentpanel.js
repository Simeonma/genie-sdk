import { get, post } from "../core/bus.js";
import { $, el } from "./util.js";
import { toast } from "./state.js";
import { Dock } from "./dock.js";
"use strict";

const POLL_MS = 1200;
let timer = null;
let sig = "";
let pinned = true;
const reading = new Map();     /* session id → {top, pinned}（切回来时恢复） */
let shownSession = null;
let hasTalk = false;           /* 现在有没有一条对话（预设存在它身上） */
let wantedPreset = "standard";  /* 还没有对话时本地选的预设 */
let modelCfg = null;           /* GET /model 的投影：configured / base_url / model / key_mask / env */

/* 提供商 = 一张"把 base_url 填好"的快捷表（DSH 的目录提供商在这里只剩三家：
   契约只有 OpenAI 兼容三键，多一个下拉只是省一次手抄地址）。 */
const PROVIDERS = [
  { id: "deepseek", label: "DeepSeek", url: "https://api.deepseek.com/v1" },
  { id: "openai", label: "OpenAI", url: "https://api.openai.com/v1" },
  { id: "custom", label: "自定义（OpenAI 兼容）", url: "" },
];

// 面板的线稿字形（一根 path，描边随字色）。
const GLYPHS = {
  chevron: "M5.5 6.5L8 9l2.5-2.5",
  arrow: "M8 13V3M4 7l4-4 4 4",
  exec: "M3 4l3 4-3 4M9 12h4",
  read: "M4 3h6l2 2v8H4zM6 7h5M6 9.5h5",
  stop: "M6 4.5h4v7H6z",
  error: "M4.5 4.5l7 7M11.5 4.5l-7 7",
  think: "M8 2.5a4.5 4.5 0 100 9 4.5 4.5 0 000-9zM6.5 8h3",
};

// DSH 的 16px 图标盒 / 14px 字形：viewBox 16，描边圆头。
function svgIcon(d, size, stroke, cls) {
  const NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("width", size);
  svg.setAttribute("height", size);
  svg.setAttribute("aria-hidden", "true");
  if (cls) svg.setAttribute("class", cls);
  const p = document.createElementNS(NS, "path");
  p.setAttribute("d", d);
  p.setAttribute("fill", "none");
  p.setAttribute("stroke", "currentColor");
  p.setAttribute("stroke-width", stroke);
  p.setAttribute("stroke-linecap", "round");
  p.setAttribute("stroke-linejoin", "round");
  svg.appendChild(p);
  return svg;
}

const glyph = (kind) => svgIcon(GLYPHS[kind] || GLYPHS.read, "14", "1.4");

function iconBox(kind) {
  const box = el("span", "ag-icon");
  box.appendChild(glyph(kind));
  box.appendChild(svgIcon(GLYPHS.chevron, "14", "1.4", "ag-chevron"));
  return box;
}

function inline(text, parent) {
  const parts = String(text).split(
    /(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\([^)]+\)|~~[^~]+~~|\*[^*]+\*)/g);
  for (const part of parts) {
    if (!part) continue;
    if (part.startsWith("**") && part.endsWith("**")) {
      parent.appendChild(el("strong", null, part.slice(2, -2)));
    } else if (part.startsWith("`") && part.endsWith("`")) {
      parent.appendChild(el("code", "md-code", part.slice(1, -1)));
    } else if (part.startsWith("[") && part.includes("](")) {
      const m = part.match(/^\[([^\]]+)\]\(([^)]+)\)$/);
      const a = el("a", "md-link", m ? m[1] : part);
      if (m) { a.href = m[2]; a.rel = "noreferrer"; }
      parent.appendChild(a);
    } else if (part.startsWith("~~") && part.endsWith("~~")) {
      parent.appendChild(el("del", null, part.slice(2, -2)));
    } else if (part.startsWith("*") && part.endsWith("*") && part.length > 2) {
      parent.appendChild(el("em", null, part.slice(1, -1)));
    } else {
      parent.appendChild(document.createTextNode(part));
    }
  }
}

function codeBlock(lang, body) {
  const card = el("div", "md-codeblock");
  const banner = el("div", "md-codebanner");
  banner.appendChild(el("span", "md-codelang", lang || "text"));
  card.appendChild(banner);
  const pre = el("pre", "md-pre");
  for (const line of body.split("\n")) pre.appendChild(el("span", "md-line", line + "\n"));
  card.appendChild(pre);
  return card;
}

function isCjk(ch) {
  return /[\u3000-\u9fff\uff00-\uffef]/.test(ch || "");
}

// Markdown 的软换行：英文用空格连，中文直接连（DSH 也是按 visual line 折行）。
function joinSoft(lines) {
  let out = "";
  for (const raw of lines) {
    const piece = raw.trim();
    if (!out) { out = piece; continue; }
    out += (isCjk(out.slice(-1)) || isCjk(piece[0]) ? "" : " ") + piece;
  }
  return out;
}

function blockStart(line) {
  return /^```/.test(line) || /^#{1,6}\s+/.test(line) || /^\s*>\s?/.test(line)
    || /^(\s*)([-*]|\d+[.)])\s+/.test(line) || /^\s*([-*_])\s*\1\s*\1\s*$/.test(line)
    || /^\s*\|.*\|\s*$/.test(line);
}

function mdTable(rows) {
  const head = rows[0].map((c) => c.trim());
  const sep = (rows[1] || []).map((c) => c.trim());
  const aligns = sep.map((c) =>
    /^:-+:$/.test(c) ? "center" : /^:-+$/.test(c) ? "left" : /^-+:$/.test(c) ? "right" : "");
  const body = rows.slice(2).map((r) => r.map((c) => c.trim()));
  const table = el("table", "md-table");
  const thead = el("thead");
  const htr = el("tr");
  head.forEach((c, k) => {
    const th = el("th");
    if (aligns[k]) th.style.textAlign = aligns[k];
    inline(c, th);
    htr.appendChild(th);
  });
  thead.appendChild(htr);
  table.appendChild(thead);
  const tbody = el("tbody");
  for (const r of body) {
    const tr = el("tr");
    r.forEach((c, k) => {
      const td = el("td");
      if (aligns[k]) td.style.textAlign = aligns[k];
      inline(c, td);
      tr.appendChild(td);
    });
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
  return table;
}

function mdList(lines, start) {
  const box = el("div", "md-listbox");
  const stack = [];   /* {indent, list, tag, li} */
  let i = start;
  while (i < lines.length) {
    const raw = lines[i];
    const line = raw.replace(/\s+$/, "");
    const m = line.match(/^(\s*)([-*]|\d+[.)])\s+(.*)$/);
    if (!m) {
      /* 续行：比当前条目缩进更深的普通行，接在那一行文字后面 */
      if (stack.length && line.trim() && /^\s{2,}/.test(line)) {
        const cur = stack[stack.length - 1].li;
        cur.lastChild.textContent += (isCjk(cur.lastChild.textContent.slice(-1)) ? "" : " ")
          + line.trim();
        i += 1;
        continue;
      }
      break;
    }
    const indent = m[1].length;
    const tag = /\d/.test(m[2]) ? "ol" : "ul";
    while (stack.length && indent < stack[stack.length - 1].indent) stack.pop();
    let level = stack[stack.length - 1];
    if (!level || indent > level.indent) {
      const parent = level ? (level.li || level.list) : box;
      const list = el(tag, "md-list md-" + tag);
      list.dataset.tag = tag;
      parent.appendChild(list);
      level = { indent, list, tag, li: null };
      stack.push(level);
    } else if (level.tag !== tag) {
      const list = el(tag, "md-list md-" + tag);
      list.dataset.tag = tag;
      level.list.parentNode.appendChild(list);
      stack[stack.length - 1] = { indent, list, tag, li: null };
      level = stack[stack.length - 1];
    }
    const item = el("li");
    inline(m[3], item);
    level.list.appendChild(item);
    level.li = item;
    i += 1;
  }
  return { node: box, next: i };
}

/* 块级解析：索引式。段落合并软换行；引用合并相邻行；列表按缩进嵌套 + 续行；
 * 表格读对齐行（:---:/---:/:---）；围栏代码块整段消费。 */
function markdown(text) {
  const box = el("div", "md");
  const lines = String(text).replace(/\r\n/g, "\n").split("\n");
  let i = 0;
  while (i < lines.length) {
    const line = lines[i].replace(/\s+$/, "");
    if (!line.trim()) { i += 1; continue; }
    if (line.startsWith("```")) {
      const lang = line.slice(3).trim();
      i += 1;
      const body = [];
      while (i < lines.length && !lines[i].startsWith("```")) { body.push(lines[i]); i += 1; }
      i += 1;
      box.appendChild(codeBlock(lang, body.join("\n")));
      continue;
    }
    const h = line.match(/^(#{1,6})\s+(.*)$/);
    if (h) {
      const node = el("div", "md-h md-h" + h[1].length);
      inline(h[2], node);
      box.appendChild(node);
      i += 1;
      continue;
    }
    if (/^\s*([-*_])\s*\1\s*\1\s*$/.test(line)) {
      box.appendChild(el("hr", "md-hr"));
      i += 1;
      continue;
    }
    if (/^\s*\|.*\|\s*$/.test(line)
        && i + 1 < lines.length && /^\s*\|?[\s:|-]+\|[\s:|-]*$/.test(lines[i + 1])) {
      const rows = [];
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) {
        rows.push(lines[i].trim().replace(/^\||\|$/g, "").split("|"));
        i += 1;
      }
      box.appendChild(mdTable(rows));
      continue;
    }
    if (/^\s*>\s?/.test(line)) {
      const quote = el("blockquote", "md-quote");
      const parts = [];
      while (i < lines.length && /^\s*>\s?/.test(lines[i])) {
        parts.push(lines[i].replace(/^\s*>\s?/, ""));
        i += 1;
      }
      const p = el("p", "md-p");
      inline(joinSoft(parts), p);
      quote.appendChild(p);
      box.appendChild(quote);
      continue;
    }
    if (/^(\s*)([-*]|\d+[.)])\s+/.test(line)) {
      const out = mdList(lines, i);
      box.appendChild(out.node);
      i = out.next;
      continue;
    }
    const para = [line];
    i += 1;
    while (i < lines.length && lines[i].trim() && !blockStart(lines[i])) {
      para.push(lines[i]);
      i += 1;
    }
    const p = el("p", "md-p");
    inline(joinSoft(para), p);
    box.appendChild(p);
  }
  if (!box.childNodes.length) box.appendChild(el("p", "md-p", ""));
  return box;
}

function userBubble(text, at) {
  const row = el("div", "ag-user");
  const stack = el("div", "ag-user-stack");
  const b = el("div", "ag-bubble");
  b.textContent = text;
  stack.appendChild(b);
  if (at) {
    const t = el("time", "ag-usertime");
    const d = new Date(at * 1000);
    t.textContent = [d.getHours(), d.getMinutes()]
      .map((n) => String(n).padStart(2, "0")).join(":");
    stack.appendChild(t);
  }
  row.appendChild(stack);
  return row;
}

// ReasoningRow：折叠头 + compact 展开体，无卡片无边框
function thinkRow(a) {
  const det = el("details", "ag-think");
  det.dataset.key = "think-" + a.key;
  const head = el("summary", "ag-row ag-think-head");
  head.appendChild(iconBox("think"));
  head.appendChild(el("span", "ag-title", "思考"));
  head.appendChild(el("span", "ag-dot"));
  head.appendChild(el("span", "ag-summary",
    String(a.text || "").replace(/\s+/g, " ").slice(0, 120)));
  det.appendChild(head);
  const body = el("div", "ag-think-body");
  const md = markdown(a.text || "");
  md.classList.add("compact");
  body.appendChild(md);
  det.appendChild(body);
  return det;
}

// ToolRow：同一折叠骨架；展开体 = GenericCommandCard 的样子
function toolRow(a) {
  const det = el("details", "ag-tool" + (a.ok === false ? " err" : ""));
  det.dataset.key = "tool-" + a.key;
  const head = el("summary", "ag-row");
  head.appendChild(iconBox(a.ev));
  head.appendChild(el("span", "ag-title", { exec: "执行", read: "读取" }[a.ev] || a.ev));
  head.appendChild(el("span", "ag-dot"));
  const sum = el("span", "ag-summary");
  sum.textContent = a.ev === "exec"
    ? String(a.code || "").trim().split("\n")[0] : (a.path || "");
  head.appendChild(sum);
  det.appendChild(head);

  const body = el("div", "ag-card");
  if (a.code) body.appendChild(el("pre", "ag-pre", a.code));
  if (a.output) body.appendChild(el("pre", "ag-pre", a.output));
  if (a.error) body.appendChild(el("pre", "ag-pre err", a.error));
  if (!body.childNodes.length) body.appendChild(el("div", "ag-empty", "no output"));
  det.appendChild(body);
  return det;
}

// 状态行（已停止 / 失败）：一句话，不可展开
function statusRow(a) {
  const row = el("div", "ag-status" + (a.ev === "error" ? " err" : ""));
  const icon = el("span", "ag-icon");
  icon.appendChild(glyph(a.ev));
  row.appendChild(icon);
  row.appendChild(el("span", null, a.ev === "error"
    ? "失败：" + (a.error || "") : "已停止"));
  return row;
}

// 回复正文：一条 markdown 渲染的助手消息
function replyBlock(text) {
  const md = markdown(text);
  md.classList.add("assistant");
  return md;
}

// 记录流的每一行 = 用户气泡 / 思考行 / 工具行 / 回复正文 / 状态行
function flowItem(a) {
  if (a.ev === "user") return userBubble(a.text || "", a.at);
  if (a.ev === "think") return thinkRow(a);
  if (a.ev === "reply") return replyBlock(a.text || "");
  if (a.ev === "stopped" || a.ev === "error") return statusRow(a);
  return toolRow(a);
}

function ago(ts) {
  if (!ts) return "";
  const t = ts > 1e12 ? ts / 1000 : ts;
  const d = (Date.now() / 1000 - t);
  if (d < 60) return "刚刚";
  if (d < 3600) return Math.floor(d / 60) + " 分钟前";
  if (d < 86400) return Math.floor(d / 3600) + " 小时前";
  const dt = new Date(t * 1000);
  return (dt.getMonth() + 1) + "-" + dt.getDate();
}

function _renderRail(body, data) {
  const list = body.querySelector("#ag-sessions");
  if (!list) return;
  const items = data.sessions || [];
  const railSig = items.map((x) => [x.id, x.title, x.running, x.error,
    x.updated].join("·")).join("|") + "|" + (data.session || "");
  if (list.dataset.sig === railSig) return;
  list.dataset.sig = railSig;
  list.textContent = "";
  if (!items.length) {
    list.appendChild(el("div", "ag-rail-empty", "还没有对话"));
    return;
  }
  for (const it of items) {
    const row = el("button", "ag-session" + (it.id === data.session ? " active" : ""));
    row.type = "button";
    const slot = el("span", "ag-session-slot");
    const state = it.running ? "ongoing"
      : (it.error ? "error" : (it.title ? "idle" : ""));
    if (state === "ongoing") slot.appendChild(el("span", "ag-state-spin"));
    else if (state) slot.appendChild(el("span", "ag-state-dot " + state));
    const title = el("div", "ag-session-title", it.title || "新会话");
    title.title = it.title || "新会话";
    const when = el("span", "ag-session-when",
      it.title ? ago(it.updated) : "");
    const acts = el("span", "ag-session-acts");
    const ren = el("button", "ag-session-act", "✎");
    ren.type = "button";
    ren.title = "重命名";
    ren.addEventListener("click", async (e) => {
      e.stopPropagation();
      const name = window.prompt("给这条对话起个名字", it.title || "");
      if (name === null) return;
      try {
        await post("/sessions/rename", { session: it.id, title: name });
        sig = "";
        refresh();
      } catch (err) { toast("重命名失败：" + (err && err.message || err), "err"); }
    });
    const del = el("button", "ag-session-act", "×");
    del.type = "button";
    del.title = "删除这条对话（只删账，不动模型）";
    del.addEventListener("click", async (e) => {
      e.stopPropagation();
      if (!window.confirm("删除这条对话？只删它的记录，模型和文件不动。")) return;
      try {
        await post("/sessions/delete", { session: it.id });
        sig = "";
        refresh();
      } catch (err) { toast("删除失败：" + (err && err.message || err), "err"); }
    });
    acts.appendChild(ren);
    acts.appendChild(del);
    row.appendChild(slot);
    row.appendChild(title);
    row.appendChild(acts);
    row.appendChild(when);
    row.addEventListener("click", async () => {
      if (it.id === data.session) return;
      try {
        await post("/sessions/select", { session: it.id });
        sig = "";
        refresh();
      } catch (e) { toast("切换失败：" + (e && e.message || e), "err"); }
    });
    list.appendChild(row);
    if (it.id === data.session) {
      requestAnimationFrame(() => {
        const r = row.getBoundingClientRect(), l = list.getBoundingClientRect();
        if (r.top < l.top) list.scrollTop -= (l.top - r.top) + 4;
        else if (r.bottom > l.bottom) list.scrollTop += (r.bottom - l.bottom) + 4;
      });
    }
  }
}

function render(body, data) {
  const scroll = body.querySelector("#ag-scroll");
  const column = body.querySelector("#ag-column");
  const ta = body.querySelector("#ag-input");
  const send = body.querySelector("#ag-send");
  const running = !!data.running;

  const switched = shownSession !== data.session;
  if (switched) {
    if (shownSession !== null) {
      reading.set(shownSession, { top: scroll.scrollTop, pinned: pinned });
    }
    shownSession = data.session;
    const saved = reading.get(data.session);
    pinned = saved ? saved.pinned : true;     /* 第一次看这条 = 贴底 */
    ta.value = "";
    ta.style.height = "";
  } else {
    const nearBottom = scroll.scrollTop + scroll.clientHeight >= scroll.scrollHeight - 24;
    if (nearBottom) pinned = true;
  }
  const openKeys = new Set([...column.querySelectorAll("details[open]")]
    .map((d) => d.dataset.key).filter(Boolean));
  column.textContent = "";

  const feed = data.feed || [];
  const hero = !data.exists || !feed.length;
  if (hero) {
    const h = el("div", "ag-hero");
    h.appendChild(el("div", "ag-hero-title", "新对话"));
    h.appendChild(el("div", "ag-hero-sub",
      "在下面说一句话，agent 会在这个 case 里动手。"));
    column.appendChild(h);
  }
  for (const a of feed) column.appendChild(flowItem(a));
  if (running) {
    const st = el("div", "ag-running");
    st.appendChild(el("span", "ag-spinner"));
    st.appendChild(el("span", null, "运行中"));
    column.appendChild(st);
  }
  if (openKeys.size) {
    column.querySelectorAll("details[data-key]").forEach((d) => {
      if (openKeys.has(d.dataset.key)) d.open = true;
    });
  }
  if (pinned) {
    scroll.scrollTop = scroll.scrollHeight;
    requestAnimationFrame(() => { if (pinned) scroll.scrollTop = scroll.scrollHeight; });
  } else if (switched && reading.has(data.session)) {
    const saved = reading.get(data.session);
    scroll.scrollTop = saved ? saved.top : scroll.scrollHeight;
  }
  _renderRail(body, data);
  _syncPreset(data);
  const jump = body.querySelector("#ag-jump");
  if (jump) {
    jump.hidden = pinned;
    const seat = body.querySelector(".ag-seat");
    if (seat) jump.style.bottom = (seat.offsetHeight + 12) + "px";
  }

  send.disabled = !running && !String(ta.value || "").trim();
  send.setAttribute("aria-label", running ? "停止生成" : "发送消息");
  send.classList.toggle("stop", running);
  ta.placeholder = running
    ? "给 agent 说点什么（它在两步之间读）…"
    : "说点什么…";
}

function _syncPreset(data) {
  const pick = $("ag-preset");
  if (!pick) return;
  const list = data.presets || [];
  const listSig = list.map((p) => p.id + "|" + p.name).join(",");
  if (pick.dataset.sig !== listSig) {
    pick.dataset.sig = listSig;
    pick.textContent = "";
    for (const p of list) {
      const o = document.createElement("option");
      o.value = p.id;
      o.textContent = p.name;
      pick.appendChild(o);
    }
  }
  hasTalk = !!data.exists;
  const id = hasTalk ? (data.preset || "standard") : wantedPreset;
  if ([...pick.options].some((o) => o.value === id)) pick.value = id;
  if (!hasTalk) wantedPreset = pick.value;
  const cur = list.find((p) => p.id === pick.value) || {};
  pick.title = cur.description || "";
}

async function refresh() {
  const body = $("agent-body");
  if (!body || body.offsetParent === null) return;
  try {
    const data = await get("/chat");
    const last = (data.feed || []).slice(-1)[0];
    /* 一行的 key 是它在文件里的行号，永不移动：流超过上限（只回最新一段）时
     * 条数不变、内容在变，靠末行 key 才看得出该重画。 */
    const s = JSON.stringify([data.session, data.exists, data.running, data.preset,
      (data.feed || []).length, last && last.key, last && last.at,
      (data.title || "").length, (data.sessions || []).length,
      (data.presets || []).map((p) => p.id + p.name).join()]);
    if (s !== sig) { sig = s; render(body, data); }
  } catch (e) { /* keep the last view; next tick retries */ }
}

function build() {
  const body = $("agent-body");
  if (!body || body.dataset.built === "1") return;
  body.dataset.built = "1";
  body.className = "agent-chat";

  const rail = el("aside", "ag-rail");
  const railHead = el("div", "ag-rail-head");
  railHead.appendChild(el("span", "ag-rail-title", "对话"));
  const gear = el("button", "ag-rail-set", "设置");
  gear.id = "ag-rail-set";
  gear.type = "button";
  gear.title = "模型接入：填你自己的 API key";
  gear.setAttribute("aria-label", "模型接入设置");
  gear.addEventListener("click", () => openModel());
  railHead.appendChild(gear);
  const fresh = el("button", "ag-rail-new", "＋ 新会话");
  fresh.classList.add("ag-rail-newbar");
  fresh.type = "button";
  fresh.title = "新建对话";
  fresh.setAttribute("aria-label", "新建对话");
  fresh.addEventListener("click", async () => {
    try {
      await post("/sessions/new", {});
      sig = "";
      pinned = true;
      refresh();
    } catch (e) { toast("新建失败：" + (e && e.message || e), "err"); }
  });

  const list = el("div", "ag-sessions");
  list.id = "ag-sessions";
  rail.appendChild(railHead);
  rail.appendChild(fresh);
  rail.appendChild(list);

  const split = el("div", "ag-rail-split");
  split.setAttribute("role", "separator");
  split.setAttribute("aria-orientation", "vertical");
  const RAIL_KEY = "genie.agent.railWidth";
  const clampW = (w) => Math.max(264, Math.min(420, Math.round(w)));
  const savedW = Number(localStorage.getItem(RAIL_KEY) || 0);
  if (savedW) rail.style.flexBasis = clampW(savedW) + "px";
  split.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    const startX = e.clientX;
    const railEl = split.previousElementSibling;     /* 就是这个 split 左边的栏 */
    const startW = railEl.getBoundingClientRect().width;
    let want = clampW(startW);
    const move = (ev) => {
      want = clampW(startW + ev.clientX - startX);
      railEl.style.flex = "0 0 " + want + "px";
    };
    const up = () => {
      split.removeEventListener("pointermove", move);
      split.removeEventListener("pointerup", up);
      /* 别读 rect：全局 transition:all 会让它还是旧值（实测） */
      try { localStorage.setItem(RAIL_KEY, String(want)); } catch { /* private mode */ }
    };
    split.addEventListener("pointermove", move);
    split.addEventListener("pointerup", up);
    try { split.setPointerCapture(e.pointerId); } catch { /* synthetic pointer */ }
  });

  const main = el("div", "ag-main");
  const scroll = el("div", "ag-scroll");
  scroll.id = "ag-scroll";
  scroll.addEventListener("scroll", () => {
    pinned = scroll.scrollTop + scroll.clientHeight >= scroll.scrollHeight - 24;
    if (shownSession !== null) reading.set(shownSession, { top: scroll.scrollTop, pinned });
    const j = $("ag-jump");
    if (j) j.hidden = pinned;
  });
  const column = el("div", "ag-column");
  column.id = "ag-column";
  scroll.appendChild(column);

  const seat = el("div", "ag-seat");
  const card = el("div", "ag-composer");
  const presetRow = el("div", "ag-preset");
  presetRow.appendChild(el("span", null, "预设"));
  const pick = el("select", "mtx-sel ag-preset-sel");
  pick.id = "ag-preset";
  pick.setAttribute("aria-label", "预设");
  pick.addEventListener("change", async () => {
    wantedPreset = pick.value;          /* 先记住人的选择：重画时不弹回 */
    try {
      if (hasTalk) await post("/sessions/preset", { session: shownSession, preset: pick.value });
      else await post("/sessions/new", { preset: pick.value });
      sig = "";
      refresh();
    } catch (e) { toast("预设没换成：" + (e && e.message || e), "err"); sig = ""; refresh(); }
  });
  presetRow.appendChild(pick);
  const ta = document.createElement("textarea");
  ta.id = "ag-input";
  ta.rows = 1;
  ta.spellcheck = false;
  const tools = el("div", "ag-tools");
  const send = document.createElement("button");
  send.id = "ag-send";
  send.type = "button";
  send.className = "ag-sendbtn";
  send.disabled = true;
  send.setAttribute("aria-label", "发送消息");
  send.appendChild(svgIcon(GLYPHS.arrow, "16", "1.6", "ag-sendicon"));
  const sq = document.createElement("span");
  sq.className = "ag-stopicon";
  sq.setAttribute("aria-hidden", "true");
  send.appendChild(sq);
  tools.appendChild(send);
  card.appendChild(presetRow);
  card.appendChild(ta);
  card.appendChild(tools);
  seat.appendChild(card);

  const jump = el("button", "ag-jump", "回到底部");
  jump.id = "ag-jump";
  jump.type = "button";
  jump.hidden = true;
  jump.addEventListener("click", () => {
    pinned = true;
    scroll.scrollTop = scroll.scrollHeight;
    jump.hidden = true;
  });
  main.appendChild(scroll);
  main.appendChild(jump);
  main.appendChild(seat);
  body.appendChild(rail);
  body.appendChild(split);
  body.appendChild(main);

  const autosize = () => {
    ta.style.height = "auto";
    ta.style.height = Math.min(ta.scrollHeight || 36, 336) + "px";
  };
  ta.addEventListener("input", () => {
    autosize();
    if (!$("ag-send").classList.contains("stop")) {
      $("ag-send").disabled = !ta.value.trim();
    }
  });
  const submit = async () => {
    const text = String(ta.value || "").trim();
    if (!text) return;
    const running = $("ag-send").classList.contains("stop");
    /* 只有"起一轮"需要模型接入；已经在跑时这句只是插话，不再查 key。 */
    if (!running && (!modelCfg || !modelCfg.configured)) {
      openModel("先填模型接入（你自己的 key），再开始对话");
      return;
    }
    try {
      /* 一个入口：在跑 = host 把它排进收件箱（两步之间读）；不在跑 = host 起一轮。 */
      await post("/chat/say", { text });
      toast("已发送", "ok");
      ta.value = "";
      sig = "";
      pinned = true;
      setTimeout(refresh, 300);
    } catch (e) { toast("失败：" + (e && e.message || e), "err"); }
  };
  send.addEventListener("click", () => {
    if (!send.classList.contains("stop")) { submit(); return; }
    post("/chat/stop", {}).then(() => toast("已请求停止", "ok"))
      .catch((e) => toast("不能停止：" + (e && e.message || e), "err"));
  });
  ta.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || e.shiftKey) return;      /* Shift+Enter 换行 */
    if (e.isComposing || e.keyCode === 229) return;   /* 输入法组字中不发送 */
    e.preventDefault();
    submit();
  });

  if (!timer) {
    timer = setInterval(refresh, POLL_MS);
    document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
  }
  refresh();
  loadModel();
}

// 唯一主人还是 `~/.genie/model.json`（host 的 cred 写，0600）；这里只是入口：
async function loadModel() {
  try { modelCfg = await get("/model"); } catch (e) { modelCfg = null; }
  const gear = $("ag-rail-set");
  if (gear) gear.classList.toggle("warn", !(modelCfg && modelCfg.configured));
}

function openModel(reason) {
  if ($("ag-model")) return;
  const env = (modelCfg && modelCfg.env) || [];
  const mask = modelCfg && modelCfg.key_mask;

  const wrap = el("div", "ag-modal");
  wrap.id = "ag-model";
  const card = el("div", "ag-modal-card");
  card.setAttribute("role", "dialog");
  card.setAttribute("aria-modal", "true");
  card.setAttribute("aria-label", "模型接入");
  card.appendChild(el("h2", "ag-modal-title", "模型接入"));
  card.appendChild(el("p", "ag-modal-hint",
    "用你自己的 API key。它只写进本机的 ~/.genie/model.json（0600），不回显，也不进任何日志。"));
  if (reason) card.appendChild(el("p", "ag-modal-hint warn", reason));
  if (env.length) card.appendChild(el("p", "ag-modal-hint warn",
    "环境变量正在覆盖：" + env.join(" / ") + " —— 改文件不会生效，先去掉它。"));

  const field = (label, id, type, value, placeholder) => {
    const lab = el("label", "ag-modal-field");
    lab.appendChild(el("span", "", label));
    const inp = document.createElement("input");
    inp.id = id;
    inp.type = type;
    inp.value = value || "";
    if (placeholder) inp.placeholder = placeholder;
    inp.spellcheck = false;
    lab.appendChild(inp);
    return lab;
  };
  /* DSH 的顺序：主字段是密钥，连接参数在下面。提供商只负责把 base_url 填好，
     改打法是改地址，不是多一个"注册"动作。 */
  card.appendChild(field("API Key", "ag-m-key", "password", "",
    mask ? "已保存 " + mask + "（留空 = 不改）" : "sk-…"));
  card.appendChild(el("div", "ag-modal-sec", "连接"));

  const provLab = el("label", "ag-modal-field");
  provLab.appendChild(el("span", "", "提供商"));
  const prov = document.createElement("select");
  prov.id = "ag-m-provider";
  for (const p of PROVIDERS) {
    const o = document.createElement("option");
    o.value = p.id;
    o.textContent = p.label;
    prov.appendChild(o);
  }
  const known = PROVIDERS.find((p) => p.url && modelCfg && p.url === modelCfg.base_url);
  prov.value = known ? known.id : "custom";
  prov.addEventListener("change", () => {
    const p = PROVIDERS.find((x) => x.id === prov.value);
    const urlEl = $("ag-m-url");
    if (!p || !p.url || !urlEl) return;
    const cur = urlEl.value.trim();
    /* 只在"空着、或还是某个预设"时覆盖——人手填过的地址不被下拉清掉 */
    if (!cur || PROVIDERS.some((x) => x.url && x.url === cur)) urlEl.value = p.url;
  });
  provLab.appendChild(prov);
  card.appendChild(provLab);

  card.appendChild(field("Base URL", "ag-m-url", "text",
    modelCfg && modelCfg.base_url, "https://api.deepseek.com/v1"));

  const modelLab = el("label", "ag-modal-field");
  modelLab.appendChild(el("span", "", "模型"));
  const modelRow = el("div", "ag-modal-inline");
  const nameIn = document.createElement("input");
  nameIn.id = "ag-m-name";
  nameIn.type = "text";
  nameIn.value = (modelCfg && modelCfg.model) || "";
  nameIn.placeholder = "deepseek-flash";
  nameIn.spellcheck = false;
  const fetchBtn = el("button", "ag-modal-btn", "获取可用模型");
  fetchBtn.id = "ag-m-fetch";
  fetchBtn.type = "button";
  fetchBtn.title = "问端点它提供哪些模型，并从列表里挑一个";
  fetchBtn.addEventListener("click", async () => {
    fetchBtn.disabled = true;
    fetchBtn.textContent = "获取中…";
    try {
      const res = await post("/model/discover", {
        base_url: $("ag-m-url").value.trim(),
        api_key: $("ag-m-key").value.trim(),
      });
      const models = (res && res.models) || [];
      if (!models.length) toast("端点没返回可用模型", "err");
      else openPicker(models);
    } catch (e) {
      toast("获取失败：" + (e && e.message || e), "err");
    } finally {
      fetchBtn.disabled = false;
      fetchBtn.textContent = "获取可用模型";
    }
  });
  modelRow.appendChild(nameIn);
  modelRow.appendChild(fetchBtn);
  modelLab.appendChild(modelRow);
  card.appendChild(modelLab);

  const row = el("div", "ag-modal-actions");
  const cancel = el("button", "ag-modal-btn", "取消");
  cancel.id = "ag-m-cancel";
  cancel.type = "button";
  const save = el("button", "ag-modal-btn primary", "保存");
  save.id = "ag-m-save";
  save.type = "button";
  row.appendChild(cancel);
  row.appendChild(save);
  card.appendChild(row);
  wrap.appendChild(card);

  const close = () => wrap.remove();
  cancel.addEventListener("click", close);
  wrap.addEventListener("click", (e) => { if (e.target === wrap) close(); });
  document.addEventListener("keydown", function esc(e) {
    if (e.key !== "Escape") return;
    document.removeEventListener("keydown", esc);
    close();
  });

  save.addEventListener("click", async () => {
    save.disabled = true;
    try {
      modelCfg = await post("/model", {
        base_url: $("ag-m-url").value.trim(),
        model: $("ag-m-name").value.trim(),
        api_key: $("ag-m-key").value.trim(),
      });
      const ok = modelCfg && modelCfg.configured;
      close();
      const gear = $("ag-rail-set");
      if (gear) gear.classList.toggle("warn", !ok);
      toast(ok ? "模型接入已保存" : "还差字段没填（三项都要）", ok ? "ok" : "err");
      if (ok) sig = "";               /* 下一拍重画（失败行会消失） */
    } catch (e) {
      save.disabled = false;
      toast("保存失败：" + (e && e.message || e), "err");
    }
  });

  $("agent-body").appendChild(wrap);
  const first = $("ag-m-key");
  if (first) first.focus();
}

// "获取可用模型"的回复 = 可搜索列表（DSH: 回复开选择器，点一下才写进草稿）。
function openPicker(models) {
  if ($("ag-model-pick")) return;
  const wrap = el("div", "ag-modal");
  wrap.id = "ag-model-pick";
  const card = el("div", "ag-modal-card ag-pick-card");
  card.appendChild(el("h2", "ag-modal-title", "可用模型（" + models.length + "）"));
  const q = document.createElement("input");
  q.id = "ag-pick-q";
  q.className = "ag-pick-q";
  q.placeholder = "搜索模型 id";
  q.spellcheck = false;
  card.appendChild(q);
  const list = el("div", "ag-pick-list");
  const paint = () => {
    const needle = q.value.trim().toLowerCase();
    list.innerHTML = "";
    let n = 0;
    for (const id of models) {
      if (needle && !id.toLowerCase().includes(needle)) continue;
      n += 1;
      const row = el("button", "ag-pick-row", id);
      row.type = "button";
      row.title = id;
      row.addEventListener("click", () => {
        const target = $("ag-m-name");
        if (target) target.value = id;
        wrap.remove();
      });
      list.appendChild(row);
    }
    if (!n) list.appendChild(el("div", "ag-pick-empty", "没有匹配的模型"));
  };
  q.addEventListener("input", paint);
  paint();
  card.appendChild(list);
  const row = el("div", "ag-modal-actions");
  const cancel = el("button", "ag-modal-btn", "取消");
  cancel.type = "button";
  cancel.addEventListener("click", () => wrap.remove());
  row.appendChild(cancel);
  card.appendChild(row);
  wrap.appendChild(card);
  wrap.addEventListener("click", (e) => { if (e.target === wrap) wrap.remove(); });
  $("agent-body").appendChild(wrap);
  q.focus();
}

// 进页面时：这个 case 里有对话就把它露出来（站长 2026-12-08：刷新后
export async function maybeShowAgentPanel() {
  initAgentPanel();
  try {
    const data = await get("/chat");
    if (data && (data.exists || (data.sessions || []).length)) showAgentPanel();
  } catch (e) { /* no conversation: leave the default layout alone */ }
}

document.addEventListener("dock-panel-activated", (e) => {
  if (!e.detail || e.detail.id !== "agent-panel") return;
  if (!pinned) return;
  const scroll = $("ag-scroll");
  if (!scroll) return;
  requestAnimationFrame(() => {
    const saved = shownSession !== null ? reading.get(shownSession) : null;
    scroll.scrollTop = saved ? saved.top : scroll.scrollHeight;
  });
});

export function initAgentPanel() {
  build();
}

export function showAgentPanel() {
  build();
  Dock.activatePanel("agent-panel");
  pinned = true;
  const scroll = $("ag-scroll");
  if (scroll) {
    scroll.scrollTop = scroll.scrollHeight;
    requestAnimationFrame(() => { scroll.scrollTop = scroll.scrollHeight; });
  }
  refresh();
}
