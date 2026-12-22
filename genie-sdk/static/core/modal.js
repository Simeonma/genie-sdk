"use strict";

const DLG_CSS = `
.dlg-mask{position:fixed;inset:0;width:100%;height:100%;max-width:none;max-height:none;
  margin:0;border:0;background:transparent;color:inherit;padding:clamp(8px,3vw,24px)}
.dlg-mask[open]{display:flex;align-items:center;justify-content:center}
.dlg-mask::backdrop{background:rgba(16,21,26,.34)}
.dlg-box{background:var(--bg-elevated,#fff);border:1px solid var(--border,#DCE0E6);
  border-radius:var(--radius-lg,6px);box-shadow:var(--shadow-3);min-width:min(420px,100%);
  max-width:min(860px,92vw);max-height:min(84vh,720px);display:flex;flex-direction:column}
.dlg-box:not(.wide){width:min(420px,100%)}
.dlg-btn.danger{color:var(--danger);border-color:currentColor}
.dlg-mask button:focus-visible{outline:2px solid var(--border-active);outline-offset:2px}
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
.dlg-table tbody tr:not([aria-disabled]){cursor:pointer}
.dlg-table tbody tr:not([aria-disabled]):hover td{background:var(--bg-hover,#EDF0F4)}
.dlg-table tr[aria-disabled] td{color:var(--text-muted,#5E6A76);cursor:not-allowed}
.dlg-table tbody tr.sel td{background:var(--bg-active,#E7EFFA)}
.dlg-swatch{display:inline-block;width:14px;height:14px;border-radius:3px;
  border:1px solid rgba(0,0,0,.12);vertical-align:-2px}
.dlg-swatch + span{margin-left:8px;color:var(--text-muted,#5E6A76);font-size:11px}
.dlg-scroll{max-height:46vh;overflow:auto;border-radius:var(--radius-sm,3px)}
/* Shared controls stay in place while the two material tables scroll independently. */
.lib-wrap{display:flex;gap:16px;min-height:0;padding-top:6px}
.lib-count{font-size:12px;font-variant-numeric:tabular-nums;color:var(--text-muted)}
.lib-left,.lib-right,.lib-list{display:flex;flex-direction:column;min-width:0;min-height:0}
.lib-left{flex:0 0 37%}
.lib-left.locked{opacity:.55}
.lib-list,.lib-right{flex:1}
.lib-right{border-left:1px solid var(--border-soft);padding-left:16px}
.lib-mode,.lib-filters{display:flex;align-items:center;gap:8px;margin-bottom:12px}
.lib-mode label{font-size:12px;color:var(--text-secondary)}
.lib-wrap :is(.dlg-input,.dlg-select){height:32px;font-size:13px;min-width:0}
.lib-filters .dlg-input{flex:1}
.lib-filters .dlg-select{width:112px}
.lib-mode .dlg-input,.lib-mode .dlg-select{width:170px;flex:0 1 170px}
.lib-mode .dlg-input:disabled,.lib-mode .dlg-select:disabled,.lib-cell:disabled{
  background:var(--bg-tertiary);color:var(--text-muted);opacity:1}
.lib-wrap .dlg-scroll{
  flex:1;min-height:0;max-height:none;overflow:auto;scroll-padding-top:40px;
  border:1px solid var(--border);border-radius:var(--radius)}
.lib-wrap .dlg-table{border:0;border-collapse:separate;border-spacing:0;overflow:visible;font-size:13px}
.lib-wrap .dlg-table th{height:36px;font-weight:600;color:var(--text-secondary)}
.lib-left .dlg-table td{padding:7px 10px}
.lib-left .dlg-table td:first-child{overflow-wrap:anywhere}
.lib-left .dlg-table :is(th,td):not(:first-child){width:1%;white-space:nowrap}
.lib-left tr.sel td:first-child{box-shadow:inset 3px 0 var(--accent);font-weight:600;color:var(--accent-2)}
.lib-left tr:focus-visible{outline:2px solid var(--accent);outline-offset:-2px}
.lib-right .dlg-table{min-width:472px;font-variant-numeric:tabular-nums}
.lib-right .dlg-table:has(.lib-cell){table-layout:fixed}
.lib-right .dlg-table :is(th,td){text-align:center;padding:4px 3px}
.lib-right .dlg-table th:first-child{width:116px}
.lib-right .dlg-table tr:not([aria-disabled]){cursor:auto}
.lib-right .dlg-table tbody tr:not([aria-disabled]):hover td{background:transparent}
.lib-cell-ro{height:28px;user-select:text;white-space:nowrap}
.lib-cell{width:100%;height:25px;border:1px solid transparent;background:transparent;
  color:var(--text-primary);font:12px var(--font-mono);text-align:center;
  border-radius:2px;outline:none;padding:0 3px}
.lib-cell:hover:not(:disabled){border-color:var(--border)}
.lib-cell:focus{border-color:var(--border-active)}
.lib-wrap [aria-invalid=true]{border-color:var(--danger);box-shadow:inset 0 0 0 1px var(--danger)}
.lib-wrap .dlg-err,.lib-hint{margin:0 0 10px;line-height:18px;font-size:12px;overflow-wrap:anywhere}
.lib-wrap .dlg-err{max-height:56px;overflow:auto}
.lib-hint,.lib-empty{color:var(--text-muted)}
.lib-empty{font-size:13px;padding:22px 16px;text-align:center}
.lib-wrap + .dlg-acts{padding-top:12px;border-top:1px solid var(--border-soft);flex-wrap:wrap}
.lib-wrap + .dlg-acts .dlg-btn{font-size:13px;height:32px}
.lib-wrap + .dlg-acts .dlg-btn:first-child:nth-last-child(3){margin-right:auto}
@media(max-width:1050px) {
  .lib-wrap{gap:12px;padding-inline:12px}
  .lib-right{padding-left:12px}
  .lib-left .dlg-table :is(th,td){padding-inline:7px}
  .lib-right .dlg-table{font-size:12px}
  .lib-right .dlg-table th:first-child{width:106px}
}
@media(max-width:880px) {
  .lib-wrap{flex-direction:column}
  .lib-left{flex:0 0 39%}
  .lib-right{border:0;padding-left:0}
  .lib-mode,.lib-filters{margin-bottom:7px}
  .lib-left.locked{display:none}
}
`;

// 样式只注入一次：同 id 的 <style> 已在就不重复。
export function styleOnce(id, css) {
  if (document.getElementById(id)) return;
  const st = document.createElement("style");
  st.id = id;
  st.textContent = css;
  document.head.appendChild(st);
}

// 造一个浮层：{root, body, acts, close}；opts.wide = 加宽版
export function modal(title, opts) {
  styleOnce("dlg-css", DLG_CSS);
  const mask = document.createElement("dialog");
  mask.className = "dlg-mask";
  mask.setAttribute("aria-label", title);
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
  const close = () => { mask.close(); mask.remove(); };
  const dismiss = () => { if (!opts?.canClose || opts.canClose()) close(); };
  x.addEventListener("click", dismiss);
  mask.addEventListener("click", (e) => { if (e.target === mask) dismiss(); });
  mask.addEventListener("cancel", (e) => { e.preventDefault(); dismiss(); });
  mask.addEventListener("keydown", (e) => e.stopPropagation());
  document.body.appendChild(mask);
  mask.showModal();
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

// 选择表：cols = [{label, cls?}]，rows = [{cells:[…], key, disabled?}]。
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
  t.setAttribute("role", "grid");
  const available = rows.map((r, i) => r.disabled ? -1 : i).filter((i) => i >= 0);
  function select(i, focus = false) {
    if (i !== -1 && (!rows[i] || rows[i].disabled)) return;
    const previous = tbody.rows[sel < 0 ? available[0] : sel];
    if (previous) {
      previous.tabIndex = -1;
      previous.classList.remove("sel");
      previous.setAttribute("aria-selected", "false");
    }
    sel = i;
    const target = tbody.rows[sel < 0 ? available[0] : sel];
    if (target) target.tabIndex = 0;
    if (sel >= 0) {
      target.classList.add("sel");
      target.setAttribute("aria-selected", "true");
      if (focus) target.focus({ preventScroll: true });
      target.scrollIntoView({ block: "nearest" });
    }
    onPick?.(rows[sel] || null);
  }
  function navigate(event) {
    if (!available.length || event.isComposing || event.altKey || event.ctrlKey || event.metaKey) return;
    const index = available.indexOf(sel);
    let next;
    switch (event.key) {
      case "Home": next = 0; break;
      case "End": next = available.length - 1; break;
      case "ArrowDown": next = Math.min(index + 1, available.length - 1); break;
      case "ArrowUp": next = index < 0 ? available.length - 1 : Math.max(0, index - 1); break;
      case "Enter": case " ": next = Math.max(0, index); break;
      default: return;
    }
    event.preventDefault();
    select(available[next], true);
  }
  t.addEventListener("keydown", navigate);
  rows.forEach((r, i) => {
    const tr = document.createElement("tr");
    tr.tabIndex = i === available[0] ? 0 : -1;
    tr.setAttribute("aria-selected", "false");
    if (r.disabled) tr.setAttribute("aria-disabled", "true");
    for (const cell of r.cells) {
      const td = document.createElement("td");
      if (cell instanceof Node) td.appendChild(cell);
      else td.textContent = String(cell);
      tr.appendChild(td);
    }
    tr.addEventListener("click", () => select(i, true));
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
    el: wrap, select, navigate,
    selected: () => (sel >= 0 ? rows[sel] : null),
  };
}
