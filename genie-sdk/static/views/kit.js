"use strict";

import { el } from "../modules/util.js";
import { selection, toast } from "../modules/state.js";
import { submitEdit } from "../core/ring.js";

// A schema callback may build a vector or write several fields. Remember the
// initiating control only for this synchronous change, before the POST.
let field = null;
let errorId = 0;
function fromField(control, send, ...args) {
  const previous = field;
  field = control;
  try { return send(...args); }
  finally { field = previous; }
}

export function edit(code, { echo = false, input = field } = {}) {
  const owner = selection;
  const path = input?.dataset.path;
  const value = input?.value;
  return submitEdit(code, { echo }).catch((err) => {
    // A worker emits the actual snapshot before done, even for rejected edits.
    // Reattach only to the same object and field. Never mark a new selection.
    let target = input;
    if (path && !target.isConnected && owner === selection) {
      target = document.querySelector('#config-content [data-path="' + CSS.escape(path) + '"]');
    }
    const msg = "Not applied. " + err.message;
    if (target?.isConnected && owner === selection && !target.disabled
        && (target !== input || input.value === value) && KIT._errHost(target)) {
      if (target !== input && target !== document.activeElement && target.tagName !== "SELECT")
        target.value = value;
      KIT._reject(target, msg);
      if (/busy/i.test(err.message)) toast(msg, "warn");
    } else {
      toast(msg, "err");
    }
    return null;
  });
}

const BAD_NUM = "Enter a number such as 0.5[µm] or 500[nm].";
const SVG_X = '<svg viewBox="0 0 16 16" width="12" height="12" fill="none" '
  + 'stroke="currentColor" stroke-width="1.5" stroke-linecap="round">'
  + '<path d="M3.5 3.5 L12.5 12.5 M12.5 3.5 L3.5 12.5"/></svg>';
const SVG_PLUS = '<svg viewBox="0 0 16 16" width="12" height="12" fill="none" '
  + 'stroke="currentColor" stroke-width="1.5" stroke-linecap="round">'
  + '<path d="M8 3 L8 13 M3 8 L13 8"/></svg>';

export const KIT = {
  _errHost(i) { return i.closest(".frow, .mtx-scroll"); },

  _clearFieldError(i) {
    i.classList.remove("field-err");
    i.removeAttribute("aria-invalid");
    i.removeAttribute("aria-describedby");
    /* 不擦 title：单位换算提示（_input 的 "x µm → cfg y m"）住在那儿 */
    i._errEl?.remove();
    i._errEl = null;
  },

  _reject(inp, msg) {
    if (!inp) return;
    inp.classList.add("field-err");
    inp.setAttribute("aria-invalid", "true");
    const host = this._errHost(inp);
    if (!host) return;
    if (!inp._errEl) {
      const m = el("div", "field-err-msg");
      m.id = "field-error-" + (++errorId);
      m.setAttribute("role", "alert");
      inp._errEl = m;
      inp.setAttribute("aria-describedby", m.id);
      host.parentNode.insertBefore(m, host.nextSibling);
    }
    inp._errEl.textContent = msg;
  },

  _msec(key, title, collapsedDefault) {
    const stored = (this._msecOpen && key in this._msecOpen)
      ? this._msecOpen[key] : collapsedDefault;
    const open = !stored;
    const head = el("div", "sec-head", title);
    const body = el("div", "sec-body");
    if (!open) { head.classList.add("collapsed"); body.style.display = "none"; }
    head.setAttribute("role", "button");
    head.tabIndex = 0;
    head.setAttribute("aria-expanded", open ? "true" : "false");
    const toggle = () => {
      head.classList.toggle("collapsed");
      const now = !head.classList.contains("collapsed");
      body.style.display = now ? "" : "none";
      head.setAttribute("aria-expanded", now ? "true" : "false");
      this._msecOpen[key] = !now;
  };
    head.addEventListener("click", toggle);
    head.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); }
    });
    return { head, body };
  },

  _row(label, ...rest) {
    const controls = rest.filter((c) => c && c.nodeType);
    const tip = rest.find((c) => typeof c === "string");
    const row = el("div", "frow");
    const lab = label
      ? this._fillLabel(el("label", "flabel"), label)
      : null;
    const unitWraps = controls.filter(
      (c) => c.querySelector && c.querySelector("input[data-unit]"));
    const labelHasUnit = !!(lab && lab.querySelector(".unit"));
    if (unitWraps.length >= 3 && labelHasUnit) {
      for (const w of unitWraps) {
        const u = w.querySelector(".unit");
        if (u) u.remove();
      }
    } else if (unitWraps.length >= 1) {
      const u = lab.querySelector(".unit");
      if (u) u.remove();
    }
    if (lab) {
      lab.title = tip && tip !== label ? tip + " · " + label : label;
      row.appendChild(lab);
    }
    /* 控件组：铺满第二栏（.fctl），窄面板下输入框按 flex 让宽不碎行 */
    const fctl = el("span", "fctl");
    for (const c of controls) fctl.appendChild(c);
    row.appendChild(fctl);
    /* 可访问名称：label for → 第一个控件；其余控件 aria-label（向量槽）。
     * 控件可能是裸 select/button，也可能包在 .inwrap span 里 */
    const focusables = [];
    for (const c of controls) {
      if (["SELECT", "BUTTON", "INPUT", "TEXTAREA"].includes(c.tagName))
        focusables.push(c);
      else if (c.querySelectorAll)
        focusables.push(...c.querySelectorAll("input, select, textarea"));
    }
    focusables.forEach((ctl, idx) => {
      if (!ctl.id) ctl.id = "fld-" + (++this._fldSeq);
      if (idx === 0) { if (lab) lab.htmlFor = ctl.id; }
      else if (label && !ctl.getAttribute("aria-label"))
        ctl.setAttribute("aria-label", label + " " + (idx + 1));
    });
    return row;
  },

  _edit(i) {
    if (!i) return i;
    i.readOnly = false;
    i.tabIndex = 0;
    i.addEventListener("input", () => this._clearFieldError(i));
    return i;
  },

  // aria / hint 落到输入框；disabled 置灰，有 onSet 才打开编辑，否则保持只读。
  _wire(c, inp, bind) {
    if (c.aria) inp.setAttribute("aria-label", c.aria);
    if (c.hint) inp.title = c.hint;
    if (c.disabled) {
      inp.disabled = true;
      inp.placeholder = "—";
    } else if (c.onSet) {
      this._edit(inp);
      bind();
    } else {
      inp.readOnly = true;
      inp.tabIndex = -1;
    }
  },

  // 文本写腿：先校验，失败就地报错；过了才写模型。
  _bindText(c, inp) {
    inp.addEventListener("change", () => {
      const msg = c.validate ? c.validate(inp.value) : null;
      if (msg) { this._reject(inp, msg); return; }
      this._clearFieldError(inp);
      fromField(inp, c.onSet, inp.value, inp);
    });
  },

  _card(headChildren, bodyEl) {
    const card = el("div", "card");
    const head = el("div", "card-head");
    for (const c of headChildren) if (c) head.appendChild(c);
    card.appendChild(head);
    const body = el("div", "card-body");
    body.appendChild(bodyEl);
    card.appendChild(body);
    return card;
  },

  // 迷你按钮：文字或内联 SVG，title / aria-label 可省；点击不冒泡（不触发节头折叠）。
  _mini({ text, html, cls, title, aria, onClick }) {
    const b = el("button", cls || "mini");
    b.type = "button";
    if (html) b.innerHTML = html; else b.textContent = text || "";
    if (title) b.title = title;
    if (aria) b.setAttribute("aria-label", aria);
    if (onClick) b.addEventListener("click", (e) => { e.stopPropagation(); onClick(b); });
    return b;
  },

  _plotBtn(kind, addr, name) {
    const title = "Plot the result of " + (name || addr) + " in Visualize";
    return this._mini({ cls: "mini plot-open-btn", text: "Plot", title, aria: title,
      onClick: () => window.dispatchEvent(new CustomEvent("genie-plot",
        { detail: { kind, addr, name } })) });
  },

  _matrix(spec) {
    // 行头列只在"有行名"时存在：全空行名的表（如 Boundary 的 Kind 单行）
    const hasLab = (spec.rows || []).some((r) => r.label);
    const scroll = el("div", "mtx-scroll");
    const grid = el("div", "mtx" + (hasLab ? "" : " mtx-nolab"));
    const cols = spec.cols || [];
    grid.style.setProperty("--n", String(cols.length));
    if (spec.min) grid.style.setProperty("--min", spec.min + "px");
    if (cols.some((c) => c.w)) {
      grid.style.gridTemplateColumns =
        (hasLab ? "minmax(44px, auto) " : "")
        + cols.map((c) => (c.w ? c.w + "px"
          : "minmax(var(--min, 44px), 1fr)")).join(" ");
    }
    if (hasLab) grid.appendChild(el("span", "mtx-corner"));
    for (const c of cols) {
      grid.appendChild(el("span", "mtx-h" + (c.action ? " mtx-h-action" : ""),
        c.unit ? `${c.label} (${c.unit})` : String(c.label)));
    }
    for (const r of spec.rows || []) {
      if (hasLab) {
        const lab = el("span", "mtx-l", r.label || "");
        if (r.unit) lab.appendChild(el("span", "unit", `(${r.unit})`));
        grid.appendChild(lab);
      }
      for (const cell of r.cells || []) grid.appendChild(cell);
    }
    scroll.appendChild(grid);
    return scroll;
  },

  // spec 是数据（section / row / table / pills / note）；DOM 只在这里生成。
  renderPage(spec, body) {
    for (const it of (spec && spec.sections) || []) this._item(spec, it, body);
  },

  _item(spec, it, host) {
    if (it.type === "section") {
      const s = this._msec(it.key, it.title, it.open === false);
      if (!it.headless) {          /* 无节头（标题/折叠三角都不要） */
        host.appendChild(s.head);
      }
      host.appendChild(s.body);
      for (const sub of it.items || []) this._item(spec, sub, s.body);
      return;
    }
    if (it.type === "table") { host.appendChild(this._table(spec, it)); return; }
    if (it.type === "note") {
      host.appendChild(el("div", "note", it.text)); return;
    }
    if (it.type === "row") {
      const built = (it.controls || []).map((c) => this._ctl(spec, c, false));
      host.appendChild(this._row(it.label, ...built.map((b) => b.el)));
      if (it.onRow) this._bindRowChange(built, it);
    }
  },

  _ctl(spec, c, inTable) {
    if (c.kind === "text") return { el: el("span", "note", c.text), desc: c };
    if (c.kind === "button") {
      /* 表格里的动作格（参数表行尾 ✕ / 页内 Add）：按钮是动词，值不带字段 */
      return { el: this._mini(c), desc: c };
    }
    if (c.kind === "area") {
      /* 多行文本（几何顶点表）：一行一点 "x, y"，空行 = 子多边形分隔 */
      const ta = document.createElement("textarea");
      ta.className = c.cls || "verts-editor";
      if (c.path) {
        ta.dataset.path = c.path;
        this._tagField(ta, c.path);
      }
      ta.rows = c.rows || 6;
      ta.setAttribute("autocomplete", "off");
      ta.spellcheck = false;
      ta.value = c.value == null ? "" : String(c.value);
      if (c.aria) ta.setAttribute("aria-label", c.aria);
      if (c.onSet) {
        /* textarea 的写腿用 change（失焦/回车外），避免逐键写模型 */
        this._edit(ta);
        this._bindText(c, ta);
      } else {
        ta.readOnly = true;
        ta.tabIndex = -1;
      }
      return { el: ta, input: ta, desc: c };
    }
    if (c.kind === "str") {
      // 可编辑文本（多值、枚举字符串）：校验失败就地报错，不惊动 worker
      let wrap, inp;
      if (inTable) {
        /* 表格格（如 mode 波长）：裸输入贴格，左对齐，无框 */
        inp = document.createElement("input");
        inp.type = "text";
        inp.className = "mtx-in mtx-in-str";
        if (c.path) inp.dataset.path = c.path;
        inp.value = c.value == null ? "" : String(c.value);
        if (c.placeholder) inp.placeholder = c.placeholder;
        wrap = inp;
      } else {
        wrap = this._input(c.path || "x.str", c.value, "str");
        inp = wrap.querySelector("input");
      }
      this._wire(c, inp, () => this._bindText(c, inp));
      return { el: wrap, input: inp, desc: c };
    }
    if (c.kind === "select") {
      const sel = this._select(c.path, c.value, c.options || []);
      if (inTable) sel.classList.add("mtx-sel");   /* 表格格：与行内下拉共用一套长相 */
      if (c.unsetLabel && sel.options[0]) sel.options[0].textContent = c.unsetLabel;
      if (c.aria) sel.setAttribute("aria-label", c.aria);
      if (c.disabled) sel.disabled = true;
      /* flatLocked（Polarization 表 all=on 的锁定格）：去 chevron 的纯文本
       * 长相；解锁走 DOM（monitor 卡 lockComps）。 */
      if (c.flatLocked) sel.classList.add("flat-locked");
      // 监听照挂（disabled 元素不触发 change）：monitor Polarization 表的
      if (c.onSet || c.onPick) {
        sel.disabled = !!c.disabled;
        sel.addEventListener("change", () => {
          if (c.confirm && !window.confirm(c.confirm)) {
            sel.value = c.value;                 /* 取消 → 显示回当前值 */
            return;
          }
          this._clearFieldError(sel);
          fromField(sel, c.onPick || c.onSet, sel.value, sel);
          if (c.rerender) this._rerender();
        });
      }
      return { el: sel, input: sel, desc: c };
    }
    // num（默认）：表格格 = _mtxInput（无框紧贴格）；行内 = _input（框内后缀）
    const wrap = inTable ? this._mtxInput(c.value, c.unit)
      : this._input(c.path, c.value, "num", c.unit);
    const inp = inTable ? wrap : wrap.querySelector("input");
    if (inTable && c.path) inp.dataset.path = c.path;
    this._wire(c, inp, () => this._bindNum(c, inp));
    return { el: wrap, input: inp, desc: c };
  },

  _bindNum(c, inp) {
    inp.addEventListener("change", () => {
      const v = this._numFromInput(inp, this._fieldUnit(c.unit));
      if (v == null) {
        if (String(inp.value).trim()) this._reject(inp, c.badMsg || BAD_NUM);
        else if (c.onClear) fromField(inp, c.onClear, inp);
        return;
      }
      this._clearFieldError(inp);
      fromField(inp, c.onSet, v, inp);
    });
  },

  _bindRowChange(built, it) {
    const ins = built.filter((b) => b.desc && b.desc.kind === "num"
      && b.desc.group !== false).map((b) => b.input);
    if (!ins.length) return;
    for (const i of ins) this._edit(i);   /* 行级槽由这里打开写腿 */
    const unit = this._fieldUnit(it.unit);
    const fire = (event) => {
      const vals = ins.map((i) => this._numFromInput(i, unit));
      if (vals.some((v) => v == null)) {
        ins.forEach((i) => {
          if (String(i.value).trim() && this._numFromInput(i, unit) == null)
            this._reject(i, it.badMsg || BAD_NUM);
        });
        return;
      }
      /* 行级写回（多格合成一个字段/向量）要求数字；表达式只走单值格。 */
      const exprIdx = vals.findIndex((v) => typeof v === "string");
      if (exprIdx >= 0) {
        this._reject(ins[exprIdx], "Enter numbers in this row. Use a single value field for an expression.");
        return;
      }
      const bad = it.validate ? it.validate(vals) : null;
      if (bad) { this._reject(ins[bad.index], bad.msg); return; }
      fromField(event.currentTarget, it.onRow, vals, ins);
  };
    for (const i of ins) i.addEventListener("change", fire);
  },

  _table(spec, t) {
    const hasDel = !!t.deleteRow;
    const cols = (t.cols || []).slice();
    if (hasDel) cols.push({ label: "", w: 44, action: true });
    const dr = t.deleteRow || {};
    const delCell = (i) => {
      const cell = el("div", "mtx-action");
      // 末尾占位行（i >= max）显示 +（Add row），其余显示 ✕（删除）。
      const btn = dr.max == null || i < dr.max
        ? this._mini({ html: SVG_X,
          title: (dr.title || "Delete this row") + " (row " + (i + 1) + ")",
          aria: "Delete row " + (i + 1), onClick: () => dr.onClick(i) })
        : (dr.onInsert ? this._mini({ html: SVG_PLUS,
          title: dr.insertTitle || "Add row", aria: dr.insertTitle || "Add row",
          onClick: dr.onInsert }) : null);
      if (btn) cell.appendChild(btn);
      return cell;
    };
    const rows = (t.rows || []).map((r, i) => {
      // 单元格可以是 spec，也可以是现成 DOM（占位空格）；DOM 格无写腿。
      const built = (r.cells || []).map((c) =>
        (c && c.nodeType) ? { el: c, desc: { kind: "text" } }
          : this._ctl(spec, c, true));
      if (r.onRow) this._bindRowChange(built, Object.assign({ unit: r.unit }, r));
      const cells = built.map((b) => b.el);
      if (hasDel) cells.push(delCell(i));
      return { label: r.label, unit: r.unitLabel, cells };
    });
    // 空表也有一行"完全空"的占位行（2026-11-29 站长拍：无字、无灰底）。
    if (!rows.length) {
      rows.push({ cells: cols.map(() => el("div", "mtx-empty")) });
    }
    const mtx = this._matrix({ cols, rows, min: t.min });
    const hasActions = !!(t.actions && t.actions.length);
    if (!t.caption && !t.captionHtml && !hasActions && !hasDel) return mtx;
    const wrap = el("div", "tbl");
    if (t.captionHtml) {
      /* 显式 HTML 表题（常量：如 ε<sub>∞</sub>），只此一路 */
      const c = el("div", "mtx-cap");
      c.innerHTML = t.captionHtml;
      wrap.appendChild(c);
    } else if (t.caption) {
      wrap.appendChild(el("div", "mtx-cap", t.caption));
    }
    wrap.appendChild(mtx);
    if (hasActions) {
      const bar = el("div", "tbl-actions");
      for (const a of t.actions) bar.appendChild(this._mini(a));
      wrap.appendChild(bar);
    }
    return wrap;
  },
};
