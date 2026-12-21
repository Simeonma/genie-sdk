import { fdtdConfig } from "../modules/util.js";
import { selectObj } from "../modules/inspector.js";
import { cssRgba, matAutoColor, parseHexColor, pmlExtent, portPlane } from "./scene3d.js";
import { SCENE_PALETTE } from "./scene_palette.js";
"use strict";

export class Scene2D {
  constructor(containerId) {
    this.container = document.getElementById(containerId);
    this.showPml = true; this.showWireframe = true;
    this.wireMode = "edges";
    /* 能力表（G39）：2D 降级只有等距投影 + 线框叠加，其余显示模式没有实现；
     * scene.js 依此把对应浮条按钮置灰，避免"能点但不生效"的假按钮。 */
    this.capabilities = {
      rulers: false, xray: false, projection: false,
      section: false, highlight: false,
      wireModes: ["solid", "edges"],
    };
    this._cfg = null;
    this._portPaths = [];
    this._selectedPort = null;
    this._yaw = Math.PI / 6;      // 绕 Y 旋转角（拖拽改）
    this._scale = 1; this._cx = 0; this._cy = 0;
    this._dirty = true;
  }

  init() {
    this.canvas = document.createElement("canvas");
    this.canvas.style.width = "100%";
    this.canvas.style.height = "100%";
    this.canvas.style.display = "block";
    this.canvas.style.cursor = "grab";
    this.container.appendChild(this.canvas);
    this.ctx = this.canvas.getContext("2d");
    if (!this.ctx) throw new Error("Canvas 2D 不可用");

    let drag = null;
    this.canvas.addEventListener("mousedown", (e) => {
      drag = { x: e.clientX, y: e.clientY, yaw: this._yaw };
      this.canvas.style.cursor = "grabbing";
    });
    window.addEventListener("mousemove", (e) => {
      if (!drag) return;
      this._yaw = drag.yaw + (e.clientX - drag.x) * 0.008;
      this._dirty = true;
    });
    window.addEventListener("mouseup", (e) => {
      if (drag && e.button === 0 && Math.hypot(e.clientX-drag.x, e.clientY-drag.y) < 4) {
        const rect = this.canvas.getBoundingClientRect();
        const i = this._portAt((e.clientX-rect.left) * this.canvas.width / rect.width,
                               (e.clientY-rect.top) * this.canvas.height / rect.height);
        if (i != null) selectObj("port", i);
      }
      drag = null;
      this.canvas.style.cursor = "grab";
    });
    this.canvas.addEventListener("wheel", (e) => {
      e.preventDefault();
      this._scale *= e.deltaY < 0 ? 1.12 : 1 / 1.12;
      this._dirty = true;
    }, { passive: false });

    this._resizeTimer = null;
    window.addEventListener("resize", () => {
      if (this._resizeTimer) clearTimeout(this._resizeTimer);
      this._resizeTimer = setTimeout(() => this.onResize(), 100);
    });
    this.onResize();
  }

  onResize() {
    const w = this.container.clientWidth || 400;
    const h = this.container.clientHeight || 300;
    this.canvas.width = w * Math.min(window.devicePixelRatio || 1, 2);
    this.canvas.height = h * Math.min(window.devicePixelRatio || 1, 2);
    this._dirty = true;
  }

  _proj(p) {
    const c = Math.cos(this._yaw), s = Math.sin(this._yaw);
    const xr = p[0] * c - p[2] * s;
    const zr = p[0] * s + p[2] * c;
    return [this._cx + (xr - zr) * this._scale,
            this._cy + (xr + zr) * 0.5 * this._scale - p[1] * this._scale];
  }

  _cssHex(hex) { return "#" + hex.toString(16).padStart(6, "0"); }

  // 边界色与 3D 同一张色板（SCENE_PALETTE.BC）。
  _bcColor(kind) {
    return this._cssHex(SCENE_PALETTE.BC[kind] || SCENE_PALETTE.BC.fallback);
  }

  _boxCorners(x0, x1, y0, y1, z0, z1) {
    return [
      [x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
      [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1],
    ];
  }

  _edgesOf(corners) {
    return [[0, 1], [1, 2], [2, 3], [3, 0], [4, 5], [5, 6], [6, 7], [7, 4],
            [0, 4], [1, 5], [2, 6], [3, 7]];
  }

  _strokeBox(x0, x1, y0, y1, z0, z1, color, width, dash) {
    const cs = this._boxCorners(x0, x1, y0, y1, z0, z1).map((p) => this._proj(p));
    this.ctx.strokeStyle = color;
    this.ctx.lineWidth = width || 1;
    this.ctx.setLineDash(dash || []);
    this.ctx.beginPath();
    for (const [a, b] of this._edgesOf()) {
      this.ctx.moveTo(cs[a][0], cs[a][1]);
      this.ctx.lineTo(cs[b][0], cs[b][1]);
    }
    this.ctx.stroke();
    this.ctx.setLineDash([]);
  }

  updateScene(cfg) {
    this.updateCount = (this.updateCount || 0) + 1;   // 重渲计数（UI 同步批 1 e2e 场景标志）
    this._cfg = cfg;
    const dom = fdtdConfig(cfg).domain || {};
    // 放置词汇 v2（2.0.6a1）：域 = center + size → min/max 视图盒
    const cs = (i) => {
      const c = Array.isArray(dom.center) ? Number(dom.center[i]) : 0;
      const s = Array.isArray(dom.size) ? Number(dom.size[i]) : 2e-6;
      return isFinite(c) && isFinite(s) && s > 0
        ? [c - s / 2, c + s / 2] : [-1e-6, 1e-6];
    };
    const d = {
      xmin: cs(0)[0], xmax: cs(0)[1],
      ymin: cs(1)[0], ymax: cs(1)[1],
      zmin: cs(2)[0], zmax: cs(2)[1],
    };
    this._d = d;
    this._fitView();
    this._dirty = true;
  }

  _fitView() {
    const d = this._d;
    const w = this.container.clientWidth || 400;
    const h = this.container.clientHeight || 300;
    // 包络：等距投影下 bbox 宽 ≈ (sx+sz)，高 ≈ (sx+sz)/2 + sy
    const ew = (d.xmax - d.xmin) + (d.zmax - d.zmin);
    const eh = ew / 2 + (d.ymax - d.ymin);
    this._scale = Math.min(w / (ew * 1.25), h / (eh * 1.35)) || 1;
    const c3 = [(d.xmin + d.xmax) / 2, (d.ymin + d.ymax) / 2, (d.zmin + d.zmax) / 2];
    const pc = this._projRaw(c3);
    this._cx = w / 2 - pc[0] * this._scale;
    this._cy = h / 2 - pc[1] * this._scale;
  }

  _projRaw(p) {
    const c = Math.cos(this._yaw), s = Math.sin(this._yaw);
    const xr = p[0] * c - p[2] * s;
    const zr = p[0] * s + p[2] * c;
    return [xr - zr, (xr + zr) * 0.5 - p[1]];
  }

  render() {
    if (!this._dirty || !this._cfg || !this._d) return;
    this._dirty = false;
    const d = this._d;
    const cfg = this._cfg;
    const conf = fdtdConfig(cfg);
    const ctx = this.ctx;
    const W = this.canvas.width, H = this.canvas.height;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.fillStyle = this._cssHex(SCENE_PALETTE.BG.CANVAS_2D);
    ctx.fillRect(0, 0, W, H);

    // PML 外框（虚线琥珀）
    if (this.showPml) {
      const pb = pmlExtent(cfg, d);
      if (pb) this._strokeBox(pb.xmin, pb.xmax, pb.ymin, pb.ymax,
                              pb.zmin, pb.zmax, cssRgba(SCENE_PALETTE.BC.pml, 0.35), 1, [4, 4]);
    }

    // 域框（六面 BC 色分着 12 条边：顶/底环 + 竖棱按所属面着色）
    const bnd = (conf.domain || {}).boundary || {};
    const bc = (f) => (bnd[f] && bnd[f].kind) || "pec";
    // 简化：整个域框按主色（z_min 面）+ 四条竖棱按 x/y 面色
    this._strokeBox(d.xmin, d.xmax, d.ymin, d.ymax, d.zmin, d.zmax,
                    this._bcColor(bc("z_min")), 1.4);
    const cs = this._boxCorners(d.xmin, d.xmax, d.ymin, d.ymax, d.zmin, d.zmax)
      .map((p) => this._proj(p));
    // 四条竖棱按各自贴合的 x/y 边界面着色
    ctx.lineWidth = 1.6;
    for (const [i, face] of [[0, "x_min"], [1, "x_max"], [2, "y_max"], [3, "y_min"]]) {
      ctx.strokeStyle = this._bcColor(bc(face));
      ctx.beginPath();
      ctx.moveTo(cs[i][0], cs[i][1]);
      ctx.lineTo(cs[i + 4][0], cs[i + 4][1]);
      ctx.stroke();
    }

    // 结构线框（材料色与 3D 同源：显式 color > const-eps 明度带 > 名字散列）
    for (const g of (cfg.geometry || [])) {
      const rec = ((cfg.materials || []).find(
        (m) => m && m.name === g.material)) || null;
      const mc = rec && parseHexColor(rec.color) !== null
        ? parseHexColor(rec.color) : matAutoColor(rec);
      const color = this._cssHex(mc);
      if (g.type === "box") {
        /* 放置词汇 v2：box = center + size（画线框转 min/max） */
        const c = g.center || [0, 0, 0], sz = g.size || [2e-7, 2e-7, 2e-7];
        this._strokeBox(c[0] - sz[0] / 2, c[0] + sz[0] / 2,
                        c[1] - sz[1] / 2, c[1] + sz[1] / 2,
                        c[2] - sz[2] / 2, c[2] + sz[2] / 2, color, 1.3);
      } else if (g.type === "sphere" || g.type === "cylinder") {
        const c = g.center || [0, 0, 0];
        const r = Math.abs(g.radius || 1e-7);
        const pc = this._proj(c);
        ctx.strokeStyle = color;
        ctx.lineWidth = 1.3;
        if (g.type === "sphere") {
          ctx.beginPath();
          ctx.ellipse(pc[0], pc[1], r * this._scale * 1.25, r * this._scale * 0.8, 0, 0, Math.PI * 2);
          ctx.stroke();
        } else {
          const h = Math.abs(g.height || 2e-7);
          const rx = r * this._scale * 1.25, ry = r * this._scale * 0.55;
          const top = this._proj([c[0], c[1] + h / 2, c[2]]);
          const bot = this._proj([c[0], c[1] - h / 2, c[2]]);
          for (const [cc, dir] of [[top, 1], [bot, -1]]) {
            ctx.beginPath();
            ctx.ellipse(cc[0], cc[1], rx, ry, 0, 0, Math.PI * 2);
            ctx.stroke();
          }
          ctx.beginPath();
          ctx.moveTo(top[0] - rx, top[1]); ctx.lineTo(bot[0] - rx, bot[1]);
          ctx.moveTo(top[0] + rx, top[1]); ctx.lineTo(bot[0] + rx, bot[1]);
          ctx.stroke();
        }
      }
      // 材料名标签
      if (g.material) {
        const pc2 = this._proj(g.center || [0, 0, 0]);
        ctx.fillStyle = color;
        ctx.font = "11px ui-monospace, monospace";
        ctx.fillText(String(g.material).slice(0, 12), pc2[0] + 4, pc2[1] - 4);
      }
    }

    // 源 / 监视器标记
    for (const s of (conf.source || [])) {
      const p = this._proj(s.center || [0, 0, 0]);
      ctx.fillStyle = this._cssHex(SCENE_PALETTE.MARKERS.SOURCE);
      ctx.beginPath();
      ctx.arc(p[0], p[1], 4, 0, Math.PI * 2);
      ctx.fill();
      if (s.name) {
        ctx.font = "10px ui-monospace, monospace";
        ctx.fillText(String(s.name).slice(0, 10), p[0] + 6, p[1] + 3);
      }
    }
    for (const m of (conf.monitor || [])) {
      const p = this._proj(m.center || [0, 0, 0]);
      ctx.strokeStyle = this._cssHex(SCENE_PALETTE.MARKERS.MONITOR);
      ctx.lineWidth = 1.4;
      ctx.strokeRect(p[0] - 4, p[1] - 4, 8, 8);
      if (m.name) {
        ctx.fillStyle = this._cssHex(SCENE_PALETTE.MARKERS.MONITOR);
        ctx.font = "10px ui-monospace, monospace";
        ctx.fillText(String(m.name).slice(0, 10), p[0] + 7, p[1] + 3);
      }
    }

    this._portPaths = [];
    (conf.port || []).forEach((port, index) => this._drawPort(port, index, d));

    // 角落轴向指示（随 yaw 旋转）
    const ox = 46, oy = H - 40, L = 26;
    ctx.lineWidth = 1.6;
    const axisCol = this._cssHex(SCENE_PALETTE.MARKERS.AXIS);
    for (const [v, lab] of [
      [[1, 0, 0], "X"], [[0, 1, 0], "Y"], [[0, 0, 1], "Z"],
    ]) {
      const pv = this._projRaw(v);
      const len = Math.hypot(pv[0], pv[1]) || 1;
      ctx.strokeStyle = axisCol;
      ctx.beginPath();
      ctx.moveTo(ox, oy);
      ctx.lineTo(ox + pv[0] / len * L, oy + pv[1] / len * L);
      ctx.stroke();
      ctx.fillStyle = axisCol;
      ctx.font = "bold 10px sans-serif";
      ctx.fillText(lab, ox + pv[0] / len * (L + 5) - 3, oy + pv[1] / len * (L + 5) + 3);
    }
  }

  setPmlVisible(v) { this.showPml = v; this._dirty = true; }
  setWireframeMode(m) {
    this.wireMode = m;
    this.showWireframe = m !== "solid";
    this._dirty = true;
  }
  _drawPort(port, index, domain) {
    const plane = portPlane(port, domain);
    if (!plane) return;
    const {axis, pos, t, k, col} = plane;
    const u = (axis + 1) % 3, v = (axis + 2) % 3;
    const ctx = this.ctx, face = new Path2D();
    for (const [a, b] of [[-1,-1], [1,-1], [1,1], [-1,1]]) {
      const p = pos.slice();
      p[u] += a * t[u] / 2; p[v] += b * t[v] / 2;
      face.lineTo(...this._proj(p));
    }
    face.closePath();
    const selected = index === this._selectedPort;
    ctx.save();
    ctx.fillStyle = cssRgba(col, selected ? 0.32 : 0.14);
    ctx.strokeStyle = this._cssHex(selected ? SCENE_PALETTE.HIGHLIGHT.SELECT : col);
    ctx.lineWidth = selected ? 3 : 1.5;
    ctx.fill(face); ctx.stroke(face);
    const [x, y] = this._proj(pos), [dx, dy] = this._projRaw(k);
    const angle = Math.atan2(dy, dx), arrow = new Path2D();
    const tip = [x + 28*Math.cos(angle), y + 28*Math.sin(angle)];
    arrow.moveTo(x, y); arrow.lineTo(...tip);
    for (const a of [angle-.5, angle+.5]) {
      arrow.moveTo(...tip); arrow.lineTo(tip[0] - 8*Math.cos(a), tip[1] - 8*Math.sin(a));
    }
    ctx.stroke(arrow);
    ctx.fillStyle = ctx.strokeStyle;
    ctx.font = "bold 11px ui-monospace, monospace";
    ctx.fillText(port.name, x + 5, y - 5);
    ctx.restore();
    this._portPaths.push({index, face, arrow});
  }

  _portAt(x, y) {
    const ctx = this.ctx;
    ctx.save();
    ctx.lineWidth = 8;
    const hit = this._portPaths.findLast(({face, arrow}) =>
      ctx.isPointInPath(face, x, y) || ctx.isPointInStroke(face, x, y) ||
      ctx.isPointInStroke(arrow, x, y));
    ctx.restore();
    return hit?.index ?? null;
  }

  highlightSelection(kind, index) {
    this._selectedPort = kind === "port" ? index : null;
    this._dirty = true;
  }
  clearHighlight() { this.highlightSelection(null, null); }
  resetCamera() { this._yaw = Math.PI / 6; if (this._d) this._fitView(); this._dirty = true; }
  takeScreenshot() {
    const link = document.createElement("a");
    link.download = "fdtd_scene_2d.png";
    link.href = this.canvas.toDataURL("image/png");
    link.click();
  }
}
