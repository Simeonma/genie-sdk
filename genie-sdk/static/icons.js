/* 16px 线稿图标（icons.js）——只剩 5 个键，全是 previews.js 覆盖不到的落点：
 *   chev_down = 树的折叠箭头（modules/tree.js）；
 *   run / stop / refresh = index.html 三颗 [data-icon] 动作钮（#run-py /
 *     #term-stop / #term-reset，modules/boot.js 注入）；
 *   geometry = 未知 key 的兜底。
 * 全站其余图标走 views/previews.js 的 previewEl()（PNG 素材 / 内联 SVG 回退）。
 *
 * 统一 16×16 viewBox、fill=none、stroke=currentColor。零 innerHTML——iconEl()
 * 用 DOMParser 安全解析（XML），解析结果缓存、cloneNode 复用。
 */
"use strict";

export const ICON_PATHS = {
  /* 未知 key 的兜底 */
  geometry: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M8 2.8 L13.8 11.8 L2.2 11.8 Z"/></svg>',
  /* 脚本头 Run（#run-py 的 data-icon） */
  run: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M5.5 3.5 L11.5 8 L5.5 12.5 Z"/></svg>',
  /* 树行折叠箭头（modules/tree.js；收起时 CSS 旋转 -90°） */
  chev_down: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M4.1 6.3 L8 10.2 L11.9 6.3"/></svg>',
  /* stop：■ 圆角方块——停止（运行停止钮；与 run 三角成对） */
  stop: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><rect x="3.5" y="3.5" width="9" height="9" rx="1.3"/></svg>',
  /* 清理重启钮（#term-reset 的 data-icon） */
  refresh: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M2.2 8 A5.9 5.9 0 0 1 8.1 2.2 A6 6 0 0 1 13.9 5.5 M13.9 2.3 V5.5 L10.7 5.5"/></svg>',
};

export const _iconCache = {};

// 取一个图标元素（克隆自缓存；未知 key 回退 geometry）。
export function iconEl(key) {
  const svg = ICON_PATHS[key] || ICON_PATHS.geometry;
  if (!_iconCache[key]) {
    _iconCache[key] = new DOMParser()
      .parseFromString(svg, "image/svg+xml").documentElement;
  }
  const ic = _iconCache[key].cloneNode(true);
  ic.setAttribute("aria-hidden", "true");
  return ic;
}
