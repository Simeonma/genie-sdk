/* views/codeedit.js — 行号 + 语法高亮镜像的代码编辑器（一处实现，
 * 两处使用：Script 面板 #code-editor（滚动同步模式）与结构卡函数体
 * （自增高模式：textarea 高度 = 内容高、整卡滚动——光标与高亮同层，
 * 不存在两层滚动同步的错位，2026-11-30 站长实测反馈后改））。
 *
 * 两种 DOM：
 *  sync 模式（Script 面板）：.code-card（flex 行）> [.code-gutter, pre.code-hl, textarea]
 *  autoGrow 模式（结构卡）：.code-card（滚动容器）> [.code-gutter, .code-wrap]
 *                            .code-wrap（relative, 高=内容）> pre.code-hl + textarea
 * textarea 文字透明只留光标/选区，颜色由镜像层提供。
 */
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

  if (autoGrow) {
    /* 单滚动容器：textarea 自增高，卡片滚动带动行号/高亮/光标一起走 */
    const grow = () => {
      ta.style.height = "auto";
      ta.style.height = ta.scrollHeight + "px";
    };
    const sync = () => { grow(); paint(); };
    ta.addEventListener("input", sync);
    if (opts.interceptValueSetter) {
      const taVal = Object.getOwnPropertyDescriptor(
        window.HTMLTextAreaElement.prototype, "value");
      Object.defineProperty(ta, "value", {
        get() { return taVal.get.call(this); },
        set(v) { taVal.set.call(this, v); sync(); },
      });
    }
    sync();
    return sync;
  }

  /* 滚动同步模式（Script 面板） */
  const sync = () => {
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
  sync();
  return sync;
}
