/* core/modal.js — 通用浮层（2026-12-03 重建；旧暗色 gm-* 随 L-35 拔线删除）
 *
 * 只造壳：遮罩 + 白卡 + 标题 + 正文 + 按钮行，外加材料库用的
 * 选择表（名字/颜色/来源）。零业务知识——材料业务住 views/material.js。
 * 视觉走全局 CSS 变量（style.css :root），与 Studio 其余浮层同族。
 */
"use strict";

const DLG_CSS = `
.dlg-mask{position:fixed;inset:0;z-index:10000;background:rgba(16,21,26,.34);
  display:flex;align-items:center;justify-content:center;padding:24px}
.dlg-box{background:var(--bg-elevated,#fff);border:1px solid var(--border,#DCE0E6);
  border-radius:var(--radius-lg,6px);box-shadow:var(--shadow-3);min-width:420px;
  max-width:min(860px,92vw);max-height:min(84vh,720px);display:flex;flex-direction:column}
.dlg-box.wide{max-width:min(1180px,94vw);width:94vw;height:min(80vh,720px)}
.dlg-head{display:flex;align-items:center;gap:10px;padding:14px 18px 10px}
.dlg-title{font-size:var(--fs-lg,14px);font-weight:600;color:var(--text-primary,#000);flex:1}
.dlg-x{width:24px;height:24px;border:0;border-radius:var(--radius-sm,3px);background:none;
  color:var(--text-muted,#5E6A76);font-size:15px;line-height:1;cursor:pointer}
.dlg-x:hover{background:var(--bg-hover,#EDF0F4);color:var(--text-primary,#000)}
.dlg-body{padding:2px 18px 10px;overflow:auto;flex:1}
.dlg-acts{display:flex;justify-content:flex-end;gap:8px;padding:10px 18px 14px}
.dlg-btn{height:30px;padding:0 14px;border-radius:var(--radius-sm,3px);font-size:12px;
  cursor:pointer;border:1px solid var(--border-raise,#C3CAD3);
  background:var(--bg-secondary,#fff);color:var(--text-secondary,#39434E)}
.dlg-btn:hover{background:var(--bg-tertiary,#F6F7F9);color:var(--text-primary,#000)}
.dlg-btn.pri{background:var(--accent,#1F62B0);border-color:var(--accent,#1F62B0);color:#fff}
.dlg-btn.pri:hover{background:var(--accent-2,#1A518F);border-color:var(--accent-2,#1A518F)}
.dlg-btn:disabled{opacity:.5;cursor:default}
.dlg-row{display:flex;align-items:center;gap:10px;margin:10px 0}
.dlg-row > label{min-width:110px;font-size:12px;color:var(--text-muted,#5E6A76)}
.dlg-input,.dlg-select{height:28px;padding:0 8px;font-size:12px;border-radius:var(--radius-sm,3px);
  border:1px solid var(--border-raise,#C3CAD3);background:var(--bg-input,#fff);
  color:var(--text-primary,#000);outline:none}
.dlg-input:focus,.dlg-select:focus{border-color:var(--border-active,#1F62B0);
  box-shadow:0 0 0 3px var(--accent-glow,rgba(31,98,176,.18))}
.dlg-note{font-size:11px;color:var(--text-muted,#5E6A76);margin:6px 0 0}
.dlg-err{font-size:12px;color:var(--danger,#C0392B);margin-top:8px}
.dlg-table{width:100%;border-collapse:collapse;font-size:12px;
  border:1px solid var(--border,#DCE0E6);border-radius:var(--radius-sm,3px);overflow:hidden}
.dlg-table th{background:var(--bg-tertiary,#F6F7F9);color:var(--text-muted,#5E6A76);
  font-weight:500;text-align:left;padding:6px 10px;border-bottom:1px solid var(--border,#DCE0E6);
  position:sticky;top:0;z-index:1}
.dlg-table td{padding:6px 10px;border-bottom:1px solid var(--border-soft,#EDEFF2);
  color:var(--text-primary,#000)}
.dlg-table tr:last-child td{border-bottom:0}
.dlg-table tbody tr{cursor:pointer}
.dlg-table tbody tr:hover td{background:var(--bg-hover,#EDF0F4)}
.dlg-table tbody tr.sel td{background:var(--bg-active,#E7EFFA)}
.dlg-table td.muted{color:var(--text-muted,#5E6A76)}
.dlg-swatch{display:inline-block;width:14px;height:14px;border-radius:3px;
  border:1px solid rgba(0,0,0,.12);vertical-align:-2px}
.dlg-swatch + span{margin-left:8px;color:var(--text-muted,#5E6A76);font-size:11px}
.dlg-scroll{max-height:46vh;overflow:auto;border-radius:var(--radius-sm,3px)}
/* 材料库两栏：左列表 / 右 n-k 数值面 */
.lib-wrap{display:flex;gap:14px;align-items:flex-start;min-height:0}
.lib-left{flex:0 0 42%;min-width:0}
.lib-left .dlg-scroll{max-height:56vh}
.lib-right{flex:1 1 0;min-width:0;max-height:58vh;overflow:auto;
  border-left:1px solid var(--border-soft,#EDEFF2);padding-left:14px}
.lib-mode{display:flex;align-items:center;gap:8px;margin:0 0 8px}
.lib-mode label{font-size:11px;color:var(--text-muted,#5E6A76)}
.lib-mode .dlg-input,.lib-mode .dlg-select{width:170px}
.lib-mode .dlg-input:disabled,.lib-mode .dlg-select:disabled{
  background:var(--bg-tertiary,#F6F7F9);color:var(--text-muted,#5E6A76);opacity:1}
.lib-left.locked{pointer-events:none;opacity:.55}
.lib-new{margin-left:auto}
.lib-cell{width:100%;height:22px;border:1px solid transparent;background:transparent;
  color:var(--text-primary,#000);font:12px var(--font-mono,monospace);text-align:center;
  border-radius:2px;outline:none;padding:0 4px}
.lib-cell:hover{border-color:var(--border,#DCE0E6)}
.lib-cell:focus{border-color:var(--border-active,#1F62B0)}
.lib-new-actions{display:flex;justify-content:flex-end;gap:8px;margin-top:8px}
.lib-ax + .lib-ax{margin-top:10px}
.lib-ax .ax-title{font-size:11px;color:var(--text-muted,#5E6A76);margin-bottom:4px}
.lib-right .dlg-table td,.lib-right .dlg-table th{text-align:center;padding:3px 6px}
.lib-right .dlg-table th:nth-child(1),.lib-right .dlg-table td:nth-child(1){width:92px}
.lib-right .dlg-table tbody tr:hover td{background:transparent}
.lib-empty{font-size:12px;color:var(--text-muted,#5E6A76);padding:10px 2px}
`;

function _css() {
  if (document.getElementById("dlg-css")) return;
  const st = document.createElement("style");
  st.id = "dlg-css";
  st.textContent = DLG_CSS;
  document.head.appendChild(st);
}

/* 造一个浮层：{root, body, acts, close}；opts.wide = 加宽版 */
export function modal(title, opts) {
  _css();
  const mask = document.createElement("div");
  mask.className = "dlg-mask";
  const box = document.createElement("div");
  box.className = "dlg-box" + (opts && opts.wide ? " wide" : "");
  const head = document.createElement("div");
  head.className = "dlg-head";
  const h = document.createElement("div");
  h.className = "dlg-title";
  h.textContent = title;
  const x = document.createElement("button");
  x.className = "dlg-x";
  x.type = "button";
  x.textContent = "✕";
  x.setAttribute("aria-label", "Close");
  head.appendChild(h);
  head.appendChild(x);
  const body = document.createElement("div");
  body.className = "dlg-body";
  const acts = document.createElement("div");
  acts.className = "dlg-acts";
  box.appendChild(head);
  box.appendChild(body);
  box.appendChild(acts);
  mask.appendChild(box);
  document.body.appendChild(mask);
  const close = () => { mask.remove(); };
  x.addEventListener("click", close);
  mask.addEventListener("mousedown", (e) => {
    if (e.target === mask) close();
  });
  const onKey = (e) => {
    if (e.key === "Escape") { close(); document.removeEventListener("keydown", onKey); }
  };
  document.addEventListener("keydown", onKey);
  return { root: mask, body, acts, close };
}

export function btn(label, primary, onclick) {
  const b = document.createElement("button");
  b.className = "dlg-btn" + (primary ? " pri" : "");
  b.type = "button";
  b.textContent = label;
  if (onclick) b.addEventListener("click", onclick);
  return b;
}

/* 选择表：cols = [{label, cls?}]，rows = [{cells:[…], key, disabled?}]。
 * 行点击 = 单选；onPick(row) 在选中时调用；双击 = onDouble(row)
 * （缺省回落 onPick）。返回 {el, rows, selected}。 */
export function selectTable(cols, rows, onPick, onDouble) {
  const wrap = document.createElement("div");
  wrap.className = "dlg-scroll";
  const t = document.createElement("table");
  t.className = "dlg-table";
  const thead = document.createElement("thead");
  const htr = document.createElement("tr");
  for (const c of cols) {
    const th = document.createElement("th");
    th.textContent = c.label;
    htr.appendChild(th);
  }
  thead.appendChild(htr);
  t.appendChild(thead);
  const tbody = document.createElement("tbody");
  let sel = -1;
  rows.forEach((r, i) => {
    const tr = document.createElement("tr");
    if (r.disabled) tr.classList.add("muted");
    for (const cell of r.cells) {
      const td = document.createElement("td");
      if (cell instanceof Node) td.appendChild(cell);
      else td.textContent = String(cell);
      tr.appendChild(td);
    }
    tr.addEventListener("click", () => {
      if (r.disabled) return;
      sel = i;
      tbody.querySelectorAll("tr").forEach((x, j) =>
        x.classList.toggle("sel", j === i));
      if (onPick) onPick(r);
    });
    tr.addEventListener("dblclick", () => {
      if (r.disabled) return;
      if (onDouble) onDouble(r);
      else if (onPick) onPick(r);
    });
    tbody.appendChild(tr);
  });
  t.appendChild(tbody);
  wrap.appendChild(t);
  return {
    el: wrap,
    selected: () => (sel >= 0 ? rows[sel] : null),
  };
}
