import { renderPythonHighlight } from "../modules/script.js";

export function attachCodeEditor(ta, opts = {}) {
  const autoGrow = !!opts.autoGrow;
  const wrap = ta.parentNode;                 /* relative 容器 */
  const card = autoGrow ? wrap.parentNode : wrap;  /* flex 行 */

  const gutter = document.createElement("div");
  gutter.className = "code-gutter";
  gutter.setAttribute("aria-hidden", "true");
  const inner = document.createElement("div");
  inner.className = "gutter-inner";
  gutter.appendChild(inner);
  card.insertBefore(gutter, autoGrow ? wrap : ta);

  const hl = document.createElement("pre");
  hl.className = "code-hl";
  hl.setAttribute("aria-hidden", "true");
  wrap.insertBefore(hl, ta);

  let lastLines = -1;
  const paint = () => {
    const n = ta.value.split("\n").length;
    if (n !== lastLines) {
      const frag = document.createDocumentFragment();
      for (let i = 1; i <= n; i++) {
        const d = document.createElement("div");
        d.textContent = i;
        frag.appendChild(d);
      }
      inner.replaceChildren(frag);
      lastLines = n;
    }
    try { renderPythonHighlight(hl, ta.value); } catch { /* 着色失败不影响编辑 */ }
  };

  let sync;
  if (autoGrow) {
    // 单滚动容器：textarea 自增高，卡片滚动带动行号/高亮/光标一起走
    const grow = () => {
      ta.style.height = "auto";
      ta.style.height = ta.scrollHeight + "px";
    };
    sync = () => { grow(); paint(); };
    ta.addEventListener("input", sync);
  } else {
    // 滚动同步模式（Script 面板）
    sync = () => {
      paint();
      inner.style.transform = "translateY(" + (-ta.scrollTop) + "px)";
      hl.scrollTop = ta.scrollTop;
      hl.scrollLeft = ta.scrollLeft;
    };
    ta.addEventListener("scroll", sync, { passive: true });
    ta.addEventListener("input", sync);
    if (opts.interceptValueSetter) {
      /* 程序化赋值（示例载入 / 放弃编辑恢复）不触发 input——拦 value setter */
      const taVal = Object.getOwnPropertyDescriptor(
        window.HTMLTextAreaElement.prototype, "value");
      Object.defineProperty(ta, "value", {
        get() { return taVal.get.call(this); },
        set(v) { taVal.set.call(this, v); sync(); },
      });
    }
  }
  sync();
  return sync;
}
