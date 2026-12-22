import { el } from "../modules/util.js";

function inline(text, parent) {
  const parts = String(text).split(
    /(\*\*(?:`[^`]*`|[^*`])+\*\*|`[^`]+`|\[[^\]]+\]\([^)]+\)|~~[^~]+~~|\*[^*]+\*)/g);
  for (const part of parts) {
    if (!part) continue;
    if (part.startsWith("**") && part.endsWith("**")) {
      const strong = el("strong");
      inline(part.slice(2, -2), strong);
      parent.appendChild(strong);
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
        inline((isCjk(cur.textContent.slice(-1)) ? "" : " ") + line.trim(), cur);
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
export function markdown(text) {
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
      const node = el("h" + h[1].length, "md-h md-h" + h[1].length);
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
        rows.push(lines[i].trim().slice(1, -1).split(/(?<!\\)\|/)
          .map((cell) => cell.replace(/\\\|/g, "|")));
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
