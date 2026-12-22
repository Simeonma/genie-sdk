// Toolbar menus are mounted outside the scrolling ribbon. Only the open
// trigger owns the popup, its keyboard navigation and its event listeners.
import { el } from "../modules/util.js";

let current = null;

export function bindMenu(trigger, id, items) {
  trigger.setAttribute("aria-haspopup", "menu");
  trigger.setAttribute("aria-expanded", "false");

  function open(last = false) {
    current?.close();
    const menu = el("div", "tb-menu");
    menu.id = id;
    menu.setAttribute("role", "menu");
    menu.setAttribute("aria-label", trigger.getAttribute("aria-label") || trigger.textContent);
    const events = new AbortController();
    const close = (restore = false) => {
      events.abort();
      menu.remove();
      trigger.setAttribute("aria-expanded", "false");
      trigger.removeAttribute("aria-controls");
      current = null;
      if (restore) trigger.focus({ preventScroll: true });
    };
    current = { trigger, close };
    const buttons = [];
    for (const item of items()) {
      if (!item) {
        const sep = el("div", "tb-menu-sep");
        sep.setAttribute("role", "separator");
        menu.appendChild(sep);
        continue;
      }
      const b = el("button", "tb-menu-item");
      b.type = "button";
      b.tabIndex = -1;
      b.disabled = !!item.disabled;
      b.setAttribute("role", item.checked == null ? "menuitem" : "menuitemradio");
      if (item.checked != null) b.setAttribute("aria-checked", String(item.checked));
      b.appendChild(el("span", "tb-menu-text", item.label));
      if (item.detail) b.appendChild(el("span", "tb-menu-sub", item.detail));
      b.addEventListener("click", () => {
        close(true);
        if (!trigger.disabled) item.pick();
      });
      if (!b.disabled) buttons.push(b);
      menu.appendChild(b);
    }
    trigger.setAttribute("aria-expanded", "true");
    trigger.setAttribute("aria-controls", id);
    document.body.appendChild(menu);
    const position = () => {
      const r = trigger.getBoundingClientRect();
      if (!r.width || trigger.disabled) return close();
      menu.style.left = Math.max(8, Math.min(r.left, innerWidth - menu.offsetWidth - 8)) + "px";
      menu.style.top = (r.bottom + 5) + "px";
      menu.style.maxHeight = Math.max(0, innerHeight - r.bottom - 13) + "px";
    };
    position();
    const { signal } = events;
    window.addEventListener("resize", position, { signal });
    const outside = (e) => {
      if (!menu.contains(e.target) && !trigger.contains(e.target)) close();
    };
    document.addEventListener("pointerdown", outside, { capture: true, signal });
    document.addEventListener("click", outside, { capture: true, signal });
    document.addEventListener("focusin", outside, { signal });
    menu.addEventListener("keydown", (e) => {
      if (e.key === "Tab") { close(true); return; }
      if (!["ArrowDown", "ArrowUp", "Home", "End", "Escape"].includes(e.key)) return;
      e.preventDefault();
      e.stopPropagation();
      if (e.key === "Escape") return close(true);
      const i = buttons.indexOf(document.activeElement);
      const next = e.key === "Home" ? 0 : e.key === "End" ? buttons.length - 1 :
        (i + (e.key === "ArrowDown" ? 1 : -1) + buttons.length) % buttons.length;
      buttons[next]?.focus();
    });
    buttons[last ? buttons.length - 1 : 0]?.focus({ preventScroll: true });
  }

  trigger.addEventListener("click", () => {
    if (current?.trigger === trigger) current.close(true);
    else open();
  });
  trigger.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    e.stopPropagation();
    open(e.key === "ArrowUp");
  });
}
