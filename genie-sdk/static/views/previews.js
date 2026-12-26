"use strict";

export const GEO_TYPE_LABEL = {
  box: "Box", sphere: "Sphere", cylinder: "Cylinder",
  ngon_z: "N-gon", ellipse_z: "Ellipse", ring_z: "Ring",
  polygon_z: "Polygon", polygon_swept: "Swept",
};

/* key → 素材相对路径（相对 index.html 所在目录）；ellipse_z 借用 cylinder 的素材 */
const PNG = (key) => `/static/assets/icons/${key}.png`;
export const ICON_SRC = Object.fromEntries([
  "materials", "mat_const", "mat_lorentz", "mat_library",
  "mon_time", "mon_freq", "mon_index", "mon_mode",
  "soft_source", "plane_wave", "gaussian_beam", "mode",
  "box", "sphere", "cylinder", "ring_z", "ngon_z", "polygon_z", "polygon_swept",
  "structure", "analysis", "sweep", "parameters", "pso",
  "file_new", "file_open", "file_save", "file_save_as", "file_workspace",
  "play", "switch_back", "build", "edit_mode", "mesh", "solver_fdtd", "solver_mode",
  "view_fit", "view_section", "view_xray", "ellipse_z",
].map((key) => [key, PNG(key === "ellipse_z" ? "cylinder" : key)]));

ICON_SRC.solver_eigen = ICON_SRC.solver_mode;

/* 还没有成品素材、继续用内联 SVG 的 key */
export const PREVIEW_PATHS = {
  solver_dgtd: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" width="28" height="28"><path fill="#e6effc" d="m4 23 10-19 13 15-9 10z"/><path fill="none" stroke="#1f62b0" stroke-width="1.7" stroke-linejoin="round" d="m4 23 10-19 13 15-9 10zM14 4l4 25M4 23l23-4"/><path fill="#36465a" d="m14 1 3 3-3 3-3-3zM1 23l3-3 3 3-3 3zm23-4 3-3 3 3-3 3zM15 29l3-3 3 3-3 3z"/></svg>',
  solver_rcwa: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" width="28" height="28"><path fill="#4e5f75" d="M3 22h3v4h3v-4h4v4h6v-4h4v4h3v-4h3v7H3z"/><path fill="none" stroke="#1f62b0" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" d="M16 22V4m-3 3 3-3 3 3M16 22 4 10m0 5v-5h5m7 12 12-12m-5 0h5v5"/></svg>',
  layout: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" width="28" height="28"><defs></defs><path d="M21.60 6.40 L26.40 6.40 L26.40 25.60 L21.60 25.60 Z" fill="#1f62b0"/><path d="M5.60 7.20 L26.40 7.20 L26.40 24.80 L5.60 24.80 Z" fill="none" stroke="#4e5f75" stroke-width="2.0" stroke-linejoin="round"/><path d="M12.00 7.20 L12.00 24.80" fill="none" stroke="#4e5f75" stroke-width="2.0" stroke-linecap="round" stroke-linejoin="round"/><path d="M21.60 7.20 L21.60 24.80" fill="none" stroke="#4e5f75" stroke-width="2.0" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  params: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" width="28" height="28"><defs></defs><path d="M5.60 10.40 L26.40 10.40" fill="none" stroke="#8e9fb4" stroke-width="2.0" stroke-linecap="round" stroke-linejoin="round"/><path d="M5.60 21.60 L26.40 21.60" fill="none" stroke="#8e9fb4" stroke-width="2.0" stroke-linecap="round" stroke-linejoin="round"/><circle cx="12.0" cy="10.4" r="3.2" fill="#1f62b0"/><circle cx="21.6" cy="21.6" r="3.2" fill="#4e5f75"/></svg>',
  domain: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" width="28" height="28"><defs></defs><path d="M16.00 5.40 L26.00 10.60 L16.00 15.80 L6.00 10.60 Z" fill="#1f62b0" fill-opacity="0.08"/><path d="M16.00 5.40 L16.00 14.80 L6.00 20.00 M16.00 14.80 L26.00 20.00" fill="none" stroke="#36465a" stroke-opacity="0.24" stroke-width="1.3" stroke-linejoin="round"/><path d="M16.00 5.40 L26.00 10.60 L26.00 20.00 L16.00 25.20 L6.00 20.00 L6.00 10.60 Z" fill="none" stroke="#36465a" stroke-opacity="0.68" stroke-width="1.6" stroke-linejoin="round"/><path d="M6.00 10.60 L16.00 15.80" fill="none" stroke="#36465a" stroke-opacity="0.52" stroke-width="1.3" stroke-linejoin="round"/><path d="M16.00 15.80 L26.00 10.60" fill="none" stroke="#36465a" stroke-opacity="0.52" stroke-width="1.3" stroke-linejoin="round"/><path d="M16.00 15.80 L16.00 25.20" fill="none" stroke="#36465a" stroke-opacity="0.52" stroke-width="1.3" stroke-linejoin="round"/><path d="M8.31 9.40 L6.00 10.60 L6.00 13.20 M23.69 9.40 L26.00 10.60 L26.00 13.20 M6.00 17.40 L6.00 20.00 L8.31 21.20 M26.00 17.40 L26.00 20.00 L23.69 21.20" fill="none" stroke="#1f62b0" stroke-opacity="0.95" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  view_proj: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" width="28" height="28"><defs></defs><path d="M9.00 12.00 L9.00 20.00" fill="none" stroke="#4e5f75" stroke-width="2.0" stroke-linecap="round" stroke-linejoin="round"/><path d="M17.00 11.00 L27.00 11.00 L27.00 21.00 L17.00 21.00 Z" fill="none" stroke="#4e5f75" stroke-width="2.0" stroke-linecap="round" stroke-linejoin="round"/><path d="M9.00 12.00 L15.51 11.19" fill="none" stroke="#1f62b0" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/><path d="M9.00 20.00 L15.51 20.81" fill="none" stroke="#1f62b0" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  view_wire: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" width="28" height="28"><defs></defs><path d="M16.00 8.40 L23.20 12.40" fill="none" stroke="#4e5f75" stroke-width="2.0" stroke-linecap="round" stroke-linejoin="round"/><path d="M23.20 12.40 L23.20 19.60" fill="none" stroke="#4e5f75" stroke-width="2.0" stroke-linecap="round" stroke-linejoin="round"/><path d="M23.20 19.60 L16.00 23.60" fill="none" stroke="#4e5f75" stroke-width="2.0" stroke-linecap="round" stroke-linejoin="round"/><path d="M16.00 23.60 L8.80 19.60" fill="none" stroke="#4e5f75" stroke-width="2.0" stroke-linecap="round" stroke-linejoin="round"/><path d="M8.80 19.60 L8.80 12.40" fill="none" stroke="#4e5f75" stroke-width="2.0" stroke-linecap="round" stroke-linejoin="round"/><path d="M8.80 12.40 L16.00 8.40" fill="none" stroke="#4e5f75" stroke-width="2.0" stroke-linecap="round" stroke-linejoin="round"/><path d="M8.80 12.40 L16.00 16.40" fill="none" stroke="#4e5f75" stroke-width="2.0" stroke-linecap="round" stroke-linejoin="round"/><path d="M16.00 16.40 L23.20 12.40" fill="none" stroke="#4e5f75" stroke-width="2.0" stroke-linecap="round" stroke-linejoin="round"/><path d="M16.00 16.40 L16.00 23.60" fill="none" stroke="#4e5f75" stroke-width="2.0" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  view_ruler: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" width="28" height="28"><defs></defs><path d="M24.48 11.76 L20.24 7.52 L7.52 20.24 L11.76 24.48 Z" fill="#ffffff" stroke="#4e5f75" stroke-width="2.0" stroke-linejoin="round"/><path d="M17.70 10.06 L19.54 11.90" fill="none" stroke="#8e9fb4" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/><path d="M14.90 12.86 L16.74 14.70" fill="none" stroke="#8e9fb4" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/><path d="M12.10 15.66 L13.94 17.50" fill="none" stroke="#8e9fb4" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/><path d="M9.30 18.46 L11.14 20.30" fill="none" stroke="#8e9fb4" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/><path d="M24.48 11.76 L20.24 7.52" fill="none" stroke="#1f62b0" stroke-width="2.0" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  view_shot: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" width="28" height="28"><defs></defs><rect x="13.6" y="8.75" width="2.8" height="2.0" rx="0.5" fill="#1f62b0"/><rect x="7.5" y="10.75" width="17.0" height="10.5" rx="1.8" fill="#1f62b0"/><circle cx="16" cy="16" r="4.4" fill="#ffffff"/><circle cx="16" cy="16" r="2.8" fill="#1f62b0"/><rect x="9.0" y="12.0" width="2.2" height="2.2" rx="0.4" fill="#ffffff"/></svg>',
};

export const _previewCache = {};

function _imgEl(key) {
  let el = _previewCache["img:" + key];
  if (!el) {
    el = document.createElement("img");
    el.className = "pv-img";
    el.src = ICON_SRC[key];
    el.alt = "";
    el.draggable = false;
    el.setAttribute("aria-hidden", "true");
    _previewCache["img:" + key] = el;
  }
  return el.cloneNode(false);
}

function _svgEl(key) {
  if (!_previewCache[key]) {
    _previewCache[key] = new DOMParser()
      .parseFromString(PREVIEW_PATHS[key], "image/svg+xml").documentElement;
  }
  const pv = _previewCache[key].cloneNode(true);
  pv.setAttribute("aria-hidden", "true");
  return pv;
}

// 取一个图标元素：优先 PNG 素材，其次内联 SVG，彻底未知才退到 box 的素材。
export function previewEl(key) {
  if (ICON_SRC[key]) return _imgEl(key);
  if (PREVIEW_PATHS[key]) return _svgEl(key);
  return _imgEl("box");
}
