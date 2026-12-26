import { selectObj } from "../modules/inspector.js";
import { timeConfig, timeSolver } from "../modules/state.js";
import { SCENE_PALETTE } from "./scene_palette.js";
import { edgesOf, outlineGeometry, resolveGeometry, resolveNum,
         structureRotation, structureShape } from "./scene_geometry.js";
"use strict";

const PX_CLAMP = { MIN: 12, MAX: 48 };
const PX_POINT = { SRC: 10, MON: 7 };

function _lin(hex) {
  return new THREE.Color(hex).convertSRGBToLinear();
}

function _worldPerPx(cam, dist, h) {
  return cam.isPerspectiveCamera
    ? (2 * dist * Math.tan(THREE.MathUtils.degToRad(cam.fov) / 2)) / h
    : (cam.top - cam.bottom) / cam.zoom / h;
}

function _fmtUm(um) {
  const a = Math.abs(um);
  if (a < 1e-9) return "0";
  return um.toFixed(Math.max(0, 2 - Math.floor(Math.log10(a) + 1e-9)));
}

// 为什么不用 OrbitControls：它把球坐标的 phi 夹在 [0, π]，绕到俯/仰视就
class ViewControl {
  constructor(object, dom) {
    this.object = object;
    this.dom = dom;
    this.target = new THREE.Vector3();
    this.quat = object.quaternion.clone();
    this.dist = Math.max(object.position.distanceTo(this.target), 1e-9);
    this.rotateSpeed = 0.6;
    this.zoomSpeed = 1.2;
    this._listeners = [];
    this._drag = null;
    const el = dom;
    el.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 && e.button !== 1 && e.button !== 2) return;
      this._drag = { x: e.clientX, y: e.clientY,
                     mode: (e.button === 0 && !e.shiftKey) ? "rotate" : "pan" };
      if (el.setPointerCapture) el.setPointerCapture(e.pointerId);
    });
    el.addEventListener("pointermove", (e) => {
      const d = this._drag;
      if (!d) return;
      const dx = e.clientX - d.x, dy = e.clientY - d.y;
      d.x = e.clientX; d.y = e.clientY;
      if (d.mode === "rotate") this._rotate(dx, dy);
      else this._pan(dx, dy, el);
      this.update();
      this._emit();
    });
    const end = (e) => {
      this._drag = null;
      if (el.releasePointerCapture && el.hasPointerCapture
          && el.hasPointerCapture(e.pointerId)) {
        el.releasePointerCapture(e.pointerId);
      }
    };
    el.addEventListener("pointerup", end);
    el.addEventListener("pointercancel", end);
    el.addEventListener("wheel", (e) => {
      e.preventDefault();
      this._zoom(e.deltaY);
      this.update();
      this._emit();
    }, { passive: false });
    el.addEventListener("contextmenu", (e) => e.preventDefault());
  }

  addEventListener(name, fn) {
    if (name === "change") this._listeners.push(fn);
  }
  _emit() { for (const fn of this._listeners) fn(); }

  _rotate(dx, dy) {
    /* 屏幕空间增量 → 绕"当前视图的 right / up"各转一点；premultiply 在
     * 世界系里累乘，所以上下翻越极点、左右连转都不会被夹住。 */
    const k = this.rotateSpeed * 0.0045;
    const m = this.object.matrixWorld;
    const right = new THREE.Vector3().setFromMatrixColumn(m, 0);
    const up = new THREE.Vector3().setFromMatrixColumn(m, 1);
    const q = new THREE.Quaternion()
      .setFromAxisAngle(up, -dx * k)
      .multiply(new THREE.Quaternion().setFromAxisAngle(right, -dy * k));
    this.quat.premultiply(q).normalize();
  }

  _pan(dx, dy, el) {
    const h = el.clientHeight || 300;
    const m = this.object.matrixWorld;
    const right = new THREE.Vector3().setFromMatrixColumn(m, 0);
    const up = new THREE.Vector3().setFromMatrixColumn(m, 1);
    const perPx = _worldPerPx(this.object, this.dist, h);
    this.target.addScaledVector(right, -dx * perPx)
               .addScaledVector(up, dy * perPx);
  }

  _zoom(deltaY) {
    const s = Math.pow(1.0015, deltaY * this.zoomSpeed);
    if (this.object.isPerspectiveCamera) {
      this.dist = Math.max(this.dist * s, 1e-9);
    } else {
      this.object.zoom = THREE.MathUtils.clamp(this.object.zoom / s, 0.05, 60);
    }
    this.object.updateProjectionMatrix();
  }

  // 取景 / 换投影之后：从相机当前位姿重建控制状态（旋转从此处的朝向起算）
  syncFromCamera() {
    this.quat.copy(this.object.quaternion).normalize();
    this.dist = Math.max(this.object.position.distanceTo(this.target), 1e-9);
  }

  update() {
    const dir = new THREE.Vector3(0, 0, 1)
      .applyQuaternion(this.quat).normalize();
    this.object.position.copy(this.target).addScaledVector(dir, this.dist);
    this.object.quaternion.copy(this.quat);
    this.object.updateMatrixWorld();
  }
}

export const MAT_PALETTE = SCENE_PALETTE.MATERIALS;
export function matColor(name) {
  let h = 0;
  const s = String(name || "mat");
  for (let i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) >>> 0;
  return MAT_PALETTE[h % MAT_PALETTE.length];
}
// const 材料（eps 为数值）→ 明度带；否则散列。rec = cfg.materials 条目。
export function matAutoColor(rec) {
  if (rec && (rec.type || rec.kind) === "const") {
    const eps = Number(rec.eps);
    if (isFinite(eps) && eps > 0) {
      const t = Math.min(1, Math.max(0, (Math.sqrt(eps) - 1) / 3));
      const lerp = (a, b) => Math.round(a + (b - a) * t);
      return (lerp(0xF2, 0x1D) << 16) | (lerp(0xF5, 0x2E) << 8)
        | lerp(0xF8, 0x6E);
    }
  }
  return matColor(rec && rec.name);
}
// "#RRGGBB" / "RRGGBB" → 0xRRGGBB；非法返回 null
export function parseHexColor(v) {
  if (typeof v !== "string") return null;
  const s = v.trim().replace(/^#/, "");
  return /^[0-9a-fA-F]{6}$/.test(s) ? parseInt(s, 16) : null;
}

// 0xRRGGBB → css rgba 串。
function cssRgba(hex, alpha) {
  return "rgba(" + ((hex >> 16) & 255) + "," + ((hex >> 8) & 255)
    + "," + (hex & 255) + "," + alpha + ")";
}

// PML 外扩范围：各 pml 面 layers × 该轴名义格距；没有 pml 面 = null。
function pmlExtent(cfg, d) {
  const dom = timeConfig(cfg).domain || {};
  const dx = dom.dx || 20e-9;
  const hs = { x_min: dx, x_max: dx, y_min: dom.dy || dx, y_max: dom.dy || dx,
               z_min: dom.dz || dx, z_max: dom.dz || dx };
  const bnd = dom.boundary || {};
  let any = false;
  const out = { xmin: d.xmin, xmax: d.xmax, ymin: d.ymin, ymax: d.ymax,
                zmin: d.zmin, zmax: d.zmax };
  for (const f of ["x_min", "x_max", "y_min", "y_max", "z_min", "z_max"]) {
    const b = bnd[f];
    if (b && b.kind === "pml") {
      const t = (b.layers || 12) * hs[f];
      if (f.endsWith("_min")) out[f[0] + "min"] -= t;
      else out[f[0] + "max"] += t;
      any = true;
    }
  }
  return any ? out : null;
}

// A null port size spans the domain. Only a literal zero denotes the normal.
function portPlane(port, d) {
  const { center, size } = port;
  if (port.enabled === false || center?.length !== 3 || size?.length !== 3 ||
      !center.every(Number.isFinite) || size.filter(s => s === 0).length !== 1) return null;
  const axis = size.indexOf(0), pos = center.slice(), t = size.slice();
  for (let i = 0; i < 3; i++) {
    if (size[i] === null) {
      const lo = d["xyz"[i]+"min"], hi = d["xyz"[i]+"max"];
      pos[i] = (hi + lo) / 2;
      t[i] = hi - lo;
    }
    if (i !== axis && !(Number.isFinite(t[i]) && t[i] > 0)) return null;
  }
  const k = [0, 0, 0];
  k[axis] = port.direction === "-" ? -1 : 1;
  const col = port.excitation ? SCENE_PALETTE.MARKERS.SOURCE : SCENE_PALETTE.MARKERS.MONITOR;
  return {axis, pos, t, k, col};
}

export class Scene3D {
  constructor(containerId) {
    this.container = document.getElementById(containerId);
    this.scene = null; this.camera = null; this.renderer = null; this.controls = null;
    this.domainGroup = null; this.structureGroup = null; this.markerGroup = null;
    this.meshGroup = null;
    this.showPml = true; this.showWireframe = true;
    this.wireMode = "edges";     /* solid | edges | wire —— 结构着色三态 */
    this.showRulers = true;      /* 边框坐标尺（刻度 + µm 读数） */
    this.showXray = false;       /* X 光：结构半透明，看穿嵌套体 */
    this.projection = "ortho";   /* ortho | persp —— 透视/正交切换 */
    this.showClip = false;       /* 剖面切片 */
    this.clipAxis = "z";         /* 剖切法轴 */
    this.clipT = 0.5;            /* 剖切位置（0..1 沿该轴） */
    this._clipPlane = null;
    this._capUnits = [];         /* 相邻同色结构共用一个剖面模板 */
    this._capPlaneGeo = null;    /* 自建的盖板平面几何（共享，重建时释放） */
    this._sel = null;            /* 当前选中 {kind, index} → 3D 高亮 */
    this._srcGroups = {}; this._monGroups = {}; this._portGroups = {};
    this._pxClamped = [];
    this.structureMeshes = [];
    this._geoIdxMeshes = {};
    this.axesRenderer = null; this.axesScene = null; this.axesCamera = null;
    this._cfg = null;
    this._dirty = true;
    /* 简化渲染（裁决 D）：对象数超阈值 → InstancedMesh 合批（裁决 B），
     * 线框/标签/拾取高亮让位性能，徽标示警 */
    this._simThreshold = 600;
    this._simplified = false; this._simCount = 0; this._structureBox = null;
    this._simBadge = null;
  }

  markDirty() { this._dirty = true; }

  init() {
    const w = this.container.clientWidth || 400;
    const h = this.container.clientHeight || 300;

    this.renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    this.renderer.setSize(w, h);
    this.renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    this.renderer.setClearColor(SCENE_PALETTE.BLACK, 0);
    this.renderer.outputEncoding = THREE.sRGBEncoding;
    this.renderer.toneMapping = THREE.NoToneMapping;
    this.renderer.toneMappingExposure = 1.0;
    this.renderer.localClippingEnabled = true;
    this.container.appendChild(this.renderer.domElement);

    this.scene = new THREE.Scene();
    this.scene.background = null;
    try {
      const envCanvas = document.createElement("canvas");
      envCanvas.width = 256; envCanvas.height = 128;
      const ectx = envCanvas.getContext("2d");
      const egrd = ectx.createLinearGradient(0, 0, 0, 128);
      egrd.addColorStop(0.0, "#ffffff");
      egrd.addColorStop(0.42, "#eaf1f9");
      egrd.addColorStop(0.55, "#ccd9e8");
      egrd.addColorStop(1.0, "#93a6bb");
      ectx.fillStyle = egrd; ectx.fillRect(0, 0, 256, 128);
      const espot = ectx.createRadialGradient(70, 30, 2, 70, 30, 46);
      espot.addColorStop(0, "rgba(255,255,255,0.95)");
      espot.addColorStop(1, "rgba(255,255,255,0)");
      ectx.fillStyle = espot; ectx.fillRect(0, 0, 140, 90);
      const envTex = new THREE.CanvasTexture(envCanvas);
      envTex.encoding = THREE.sRGBEncoding;
      envTex.mapping = THREE.EquirectangularReflectionMapping;
      const pmrem = new THREE.PMREMGenerator(this.renderer);
      this.scene.environment = pmrem.fromEquirectangular(envTex).texture;
      pmrem.dispose(); envTex.dispose();
    } catch (err) { /* 环境贴图失败不阻塞渲染 */ }

    const aspect = w / h;
    const size0 = 8e-7;
    this.camera = new THREE.OrthographicCamera(
      -size0 * aspect, size0 * aspect, size0, -size0, 1e-9, 1e-2);
    this.camera.up.set(0, 0, 1);
    this.camera.position.set(8e-7, 6e-7, 1.2e-6);
    this.camera.lookAt(0, 0, 0);

    this.controls = new ViewControl(this.camera, this.renderer.domElement);
    this.controls.rotateSpeed = 0.6;
    this.controls.zoomSpeed = 1.2;
    this.controls.target.set(0, 0, 0);
    this.controls.syncFromCamera();
    this.controls.update();
    /* 相机一动（含阻尼收敛期）→ 标脏 → 下一帧重画；静止即停画。
     * 坐标尺依附相机：换面后要换到最靠相机的棱上（12 次点积，极廉） */
    this.controls.addEventListener("change", () => {
      this._updateRulers();
      this.markDirty();
    });
    const cv = this.renderer.domElement;
    this._pickDown = null;
    cv.addEventListener("pointerdown", (ev) => {
      this._pickDown = { x: ev.clientX, y: ev.clientY };
    });
    cv.addEventListener("pointerup", (ev) => {
      const d = this._pickDown;
      this._pickDown = null;
      if (!d) return;
      if (Math.hypot(ev.clientX - d.x, ev.clientY - d.y) > 4) return;
      this.pickAt(ev.clientX, ev.clientY);
    });
    this._simBadge = document.createElement("div");
    this._simBadge.className = "sim-badge hidden";
    this.container.appendChild(this._simBadge);

    this.scene.add(new THREE.HemisphereLight(
      SCENE_PALETTE.LIGHTS.HEMI_SKY, SCENE_PALETTE.LIGHTS.HEMI_GROUND, 0.24));
    this.scene.add(new THREE.AmbientLight(SCENE_PALETTE.LIGHTS.AMBIENT, 0.06));
    const dl1 = new THREE.DirectionalLight(SCENE_PALETTE.LIGHTS.KEY, 0.82);
    dl1.position.set(6e-7, 9e-7, 7e-7); this.scene.add(dl1);
    const dl2 = new THREE.DirectionalLight(SCENE_PALETTE.LIGHTS.RIM, 0.16);
    dl2.position.set(-7e-7, -3e-7, -6e-7); this.scene.add(dl2);
    const dl3 = new THREE.DirectionalLight(SCENE_PALETTE.LIGHTS.FILL, 0.18);
    dl3.position.set(-6e-7, 4e-7, -8e-7); this.scene.add(dl3);

    this.domainGroup = new THREE.Group();
    this.structureGroup = new THREE.Group();
    this.markerGroup = new THREE.Group();
    this.meshGroup = new THREE.Group();
    // 直接 Three.js 坐标：用户 X→X、Y→Y、Z→Z（Y-up）
    this.scene.add(this.domainGroup);
    this.scene.add(this.meshGroup);
    this.scene.add(this.structureGroup);
    this.scene.add(this.markerGroup);

    // ── HUD 坐标轴（第二渲染器，跟随主视角方向）──
    this.axesRenderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    this.axesRenderer.setSize(88, 88);
    this.axesRenderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    this.axesRenderer.setClearColor(SCENE_PALETTE.BLACK, 0);
    this.axesRenderer.domElement.className = "scene-axes";
    this.axesRenderer.domElement.setAttribute("aria-hidden", "true");
    this.container.appendChild(this.axesRenderer.domElement);

    this.axesScene = new THREE.Scene();
    const axLen = 22, axFov = 37;
    this.axesCamera = new THREE.OrthographicCamera(-axFov, axFov, axFov, -axFov, 0.1, 300);
    this.axesCamera.up.set(0, 0, 1);
    this.axesCamera.position.set(70, 85, 95);
    this.axesCamera.lookAt(0, 0, 0);
    const axColor = SCENE_PALETTE.MARKERS.AXIS;
    const axMat = new THREE.MeshBasicMaterial(
      { color: axColor, transparent: true, opacity: 0.8 });
    const AX_UP = new THREE.Vector3(0, 1, 0);
    for (const dir of [[1, 0, 0], [0, 1, 0], [0, 0, 1]]) {
      const d = new THREE.Vector3(dir[0], dir[1], dir[2]);
      const q = new THREE.Quaternion().setFromUnitVectors(AX_UP, d);
      const shaft = new THREE.Mesh(new THREE.CylinderGeometry(0.72, 0.72, axLen - 7, 8), axMat);
      shaft.quaternion.copy(q);
      shaft.position.copy(d.clone().multiplyScalar((axLen - 7) / 2));
      this.axesScene.add(shaft);
      const head = new THREE.Mesh(new THREE.ConeGeometry(3.0, 7.5, 14), axMat);
      head.quaternion.copy(q);
      head.position.copy(d.clone().multiplyScalar(axLen - 3.7));
      this.axesScene.add(head);
    }
    this.axesScene.add(new THREE.Mesh(
      new THREE.SphereGeometry(2.1, 16, 16),
      new THREE.MeshBasicMaterial({ color: axColor })));
    const labelDist = axLen + 6;
    this._addAxisLabelHUD("X", new THREE.Vector3(labelDist, 0, 0), axColor);
    this._addAxisLabelHUD("Y", new THREE.Vector3(0, labelDist, 0), axColor);
    this._addAxisLabelHUD("Z", new THREE.Vector3(0, 0, labelDist), axColor);
  }

  _addAxisLabelHUD(text, pos, color) {
    const canvas = document.createElement("canvas");
    canvas.width = 72; canvas.height = 64;
    const ctx = canvas.getContext("2d");
    ctx.textAlign = "center"; ctx.textBaseline = "middle";
    ctx.font = "600 32px 'Cascadia Mono', Consolas, ui-monospace, monospace";
    ctx.shadowColor = "rgba(255,255,255,0.9)";
    ctx.shadowBlur = 3;
    ctx.fillStyle = cssRgba(SCENE_PALETTE.MARKERS.AXIS, 0.92);
    ctx.fillText(text, 36, 34);
    const texture = new THREE.CanvasTexture(canvas);
    texture.needsUpdate = true;
    const sprite = new THREE.Sprite(
      new THREE.SpriteMaterial({ map: texture, transparent: true, depthTest: false }));
    sprite.position.copy(pos);
    sprite.scale.set(24, 21, 1);
    this.axesScene.add(sprite);
  }

  _pxClampRegister(o, size, axes, px) {
    o.userData.pxClamp = { size, axes: axes || null, px: px || null, base: o.scale.clone() };
    this._pxClamped.push(o);
    return o;
  }
  _pxPerWorld(o) {
    const cam = this.camera, h = this.renderer.domElement.clientHeight || 1;
    const p = o.getWorldPosition(new THREE.Vector3()).applyMatrix4(cam.matrixWorldInverse);
    return 1 / _worldPerPx(cam, Math.max(-p.z, 1e-30), h);
  }
  _applyPxClamp() {
    for (const o of this._pxClamped) {
      const c = o.userData.pxClamp;
      if (!c) continue;
      const px = c.size * this._pxPerWorld(o);
      if (!(px > 0)) continue;
      const s = (c.px != null ? c.px : THREE.MathUtils.clamp(px, PX_CLAMP.MIN, PX_CLAMP.MAX)) / px;
      o.scale.copy(c.base);
      if (c.axes) for (const a of c.axes) o.scale.setComponent(a, c.base.getComponent(a) * s);
      else o.scale.multiplyScalar(s);
    }
  }

  _materialColor(name) {
    const rec = ((this._cfg && this._cfg.materials) || [])
      .find((m) => m && m.name === name) || null;
    if (rec) {
      const over = parseHexColor(rec.color);
      if (over !== null) return over;
    }
    return matAutoColor(rec);
  }

  // 盒的 12 条棱：给中心、尺寸与线材质。
  _boxWire(c, size, mat) {
    const box = new THREE.BoxGeometry(size[0], size[1], size[2]);
    const geo = edgesOf(box);
    box.dispose();
    const line = new THREE.LineSegments(geo, mat);
    line.position.set(c[0], c[1], c[2]);
    return line;
  }

  _edgeBars(cx, cy, cz, sx, sy, sz, color, opacity) {
    return this._boxWire([cx, cy, cz], [sx, sy, sz], new THREE.LineBasicMaterial(
      { color, transparent: true, opacity, depthWrite: false }));
  }

  _buildAxisRulers(cx, cy, cz, sx, sy, sz) {
    const half = [sx / 2, sy / 2, sz / 2];
    const center = [cx, cy, cz];
    const maxDim = Math.max(sx, sy, sz);
    this._rulerCenter = new THREE.Vector3(cx, cy, cz);
    // 覆盖层：随窗口尺寸自动拉伸，pointer-events 关掉（不挡拾取）
    if (!this._rulerLayer) {
      this._rulerLayer = document.createElement("div");
      this._rulerLayer.className = "ruler-layer";
      this.container.appendChild(this._rulerLayer);
    }
    this._rulerLayer.textContent = "";
    this._rulerLabels = [];
    this._rulerPick = [-1, -1, -1];      /* 选棱迟滞记忆（新场景重来） */
    const tickLen = maxDim * 0.022;      /* 初值；_updateRulers 改成固定像素长 */
    const tickMat = new THREE.LineBasicMaterial({
      color: SCENE_PALETTE.DOMAIN.EDGE, transparent: true, opacity: 0.72,
      depthWrite: false,
    });
    const sets = [];
    for (let a = 0; a < 3; a++) {
      const p1 = (a + 1) % 3, p2 = (a + 2) % 3;
      const variants = [];
      for (const s1 of [-1, 1]) for (const s2 of [-1, 1]) {
        const g = new THREE.Group();
        const mid = center.slice();
        mid[p1] += s1 * half[p1];
        mid[p2] += s2 * half[p2];
        const nDiv = 6;
        const pts = [];                    /* 7 根刻度线 = 7 个线段，1px 屏幕固定 */
        const tickBases = [];
        for (let k = 0; k <= nDiv; k++) {
          const p = mid.slice();
          p[a] = center[a] - half[a] + (2 * half[a]) * k / nDiv;
          const q = p.slice();
          q[p1] += s1 * tickLen;
          pts.push(p[0], p[1], p[2], q[0], q[1], q[2]);
          tickBases.push(new THREE.Vector3(p[0], p[1], p[2]));
        }
        const tickGeo = new THREE.BufferGeometry();
        tickGeo.setAttribute("position",
          new THREE.Float32BufferAttribute(pts, 3));
        const tickLine = new THREE.LineSegments(tickGeo, tickMat);
        tickLine.frustumCulled = false;    /* 顶点每帧按屏幕长改写 */
        g.add(tickLine);
        const tickDir = [0, 0, 0];
        tickDir[p1] = s1;                 /* 刻度朝向 = 这条棱所在盒面的外法向 */
        const tickDirV = new THREE.Vector3(tickDir[0], tickDir[1], tickDir[2]);
        const labels = [];
        const tickLabels = [];
        const mkLabel = (cls, build, base, prio) => {
          const el = document.createElement("span");
          el.className = "ruler-lbl" + (cls ? " " + cls : "");
          build(el);
          this._rulerLayer.appendChild(el);
          const item = { el, prio, base: base.clone(),
                         anchor: new THREE.Vector3(), sdx: 0, sdy: 0 };
          labels.push(item);
          this._rulerLabels.push(item);
          return item;
        };
        for (let k = 0; k <= nDiv; k++) {
          const w = center[a] - half[a] + (2 * half[a]) * k / nDiv;
          const end = (k === 0 || k === nDiv);
          tickLabels.push(mkLabel(null, (el) => {
            el.textContent = _fmtUm(w * 1e6);
          }, tickBases[k], end ? 1 : 2 + Math.min(k, nDiv - k)));
        }
        const axisBase = mid.slice();
        axisBase[a] = center[a];
        const axisLabel = mkLabel("axis", (el) => {
          const ax = document.createElement("i");
          ax.textContent = "xyz"[a];
          el.appendChild(ax);
          el.appendChild(document.createTextNode(" (µm)"));
        }, new THREE.Vector3(axisBase[0], axisBase[1], axisBase[2]), 0);
        this.domainGroup.add(g);
        variants.push({ group: g, labels, mid: new THREE.Vector3(mid[0], mid[1], mid[2]),
                        tickGeo, tickBases, tickDir: tickDirV, tickLabels,
                        axisLabel });
      }
      sets.push(variants);
    }
    this._rulerSets = sets;
    this._updateRulers();
  }

  _fitRulerTicks(v, toPx, W, H) {
    const tickPx = Math.max(4, Math.min(8,
      Math.round(Math.min(W, H) * 0.009)));
    const pos = v.tickGeo.attributes.position;
    const tmp = new THREE.Vector3();
    const lenAt = (base) => {
      const p = toPx(base);
      const e = toPx(tmp.copy(base).add(v.tickDir));
      const dx = e[0] - p[0], dy = e[1] - p[1];
      const d = Math.hypot(dx, dy);
      return { dx, dy, len: d > 0.01 ? tickPx / d : 0 };
    };
    let o = 0;
    for (let i = 0; i < v.tickBases.length; i++) {
      const base = v.tickBases[i];
      const m = lenAt(base);
      const q = base.clone().addScaledVector(v.tickDir, m.len);
      pos.setXYZ(o++, base.x, base.y, base.z);
      pos.setXYZ(o++, q.x, q.y, q.z);
      const lb = v.tickLabels[i];
      lb.anchor.copy(q);
      lb.sdx = m.dx;
      lb.sdy = m.dy;
    }
    const ab = v.axisLabel;
    const am = lenAt(ab.base);
    ab.anchor.copy(ab.base).addScaledVector(v.tickDir, am.len);
    ab.sdx = am.dx;
    ab.sdy = am.dy;
    pos.needsUpdate = true;
    v.tickGeo.computeBoundingSphere();
  }

  _updateRulers() {
    const sets = this._rulerSets;
    if (!sets || !this.camera || !this._rulerLayer) return;
    /* project() 读的是 matrixWorldInverse，渲染前它是上一帧的——先刷新，否则
     * 读数牌按旧相机落位（滚轮一串事件下来牌就脱开刻度）。 */
    this.camera.updateMatrixWorld();
    const W = this.container.clientWidth || 400;
    const H = this.container.clientHeight || 300;
    const toPx = (v) => {
      const p = v.clone().project(this.camera);
      return [(p.x * 0.5 + 0.5) * W, (-p.y * 0.5 + 0.5) * H];
    };
    const cS = toPx(this._rulerCenter || new THREE.Vector3());
    const shown = [];
    if (!this._rulerPick) this._rulerPick = [-1, -1, -1];
    sets.forEach((variants, ai) => {
      const scores = variants.map((v) => {
        const p = toPx(v.mid);
        return Math.hypot(p[0] - cS[0], p[1] - cS[1]);
      });
      let bestIdx = 0;
      for (let i = 1; i < scores.length; i++) {
        if (scores[i] > scores[bestIdx]) bestIdx = i;
      }
      const prev = this._rulerPick[ai];
      if (prev >= 0 && prev < scores.length && prev !== bestIdx
          && scores[prev] > scores[bestIdx] * 0.9) bestIdx = prev;
      this._rulerPick[ai] = bestIdx;
      variants.forEach((v, i) => {
        const on = (i === bestIdx);
        v.group.visible = on;
        for (const lb of v.labels) lb.el.style.display = on ? "" : "none";
      });
      const v = variants[bestIdx];
      this._fitRulerTicks(v, toPx, W, H);
      shown.push(...v.labels);
    });
    /* 锚点 → 像素，沿**这条棱自己的刻度方向**外推：数字 14px、轴名 34px（两排，
     * 字母永不压数字）。刻度方向投影退化（正对相机）时退回"远离框心"。
     * 锚点跑到画布外的牌隐藏（24px 滞回带，贴边时不会闪）。 */
    const cands = [];
    for (const lb of shown) {
      const p = toPx(lb.anchor);
      if (p[0] < -24 || p[0] > W + 24 || p[1] < -24 || p[1] > H + 24) {
        lb.el.style.display = "none";
        continue;
      }
      let dx = lb.sdx, dy = lb.sdy;
      if (Math.hypot(dx, dy) < 0.5) { dx = p[0] - cS[0]; dy = p[1] - cS[1]; }
      const len = Math.hypot(dx, dy) || 1;
      const push = lb.prio === 0 ? 34 : 14;
      cands.push({ lb, x: p[0] + (dx / len) * push, y: p[1] + (dy / len) * push });
    }
    cands.sort((a, b) => a.lb.prio - b.lb.prio);
    const placed = [];
    for (const c of cands) {
      const w = c.lb.el.offsetWidth || 44;
      /* 贴边裁剪：读数不允许被画布边界吃掉（"−1.00" 半截最扎眼） */
      c.left = Math.min(Math.max(c.x - w / 2, 4), Math.max(4, W - w - 4));
      c.y = Math.min(Math.max(c.y, 12), H - 6);
      const rect = { l: c.left, r: c.left + w, t: c.y - 7, b: c.y + 7 };
      const hit = placed.some((r) => rect.l < r.r + 2 && rect.r > r.l - 2
                                     && rect.t < r.b && rect.b > r.t);
      c.lb.el.style.display = hit ? "none" : "";
      if (!hit) placed.push(rect);
    }
    for (const c of cands) {
      if (c.lb.el.style.display === "none") continue;
      c.lb.el.style.transform =
        "translate(" + Math.round(c.left) + "px," + Math.round(c.y) + "px)";
    }
  }

  updateScene(cfg) {
    this.updateCount = (this.updateCount || 0) + 1;
    this._cfg = cfg;
    this.clearGroup(this.domainGroup);
    this.clearGroup(this.structureGroup);
    this.clearGroup(this.markerGroup);
    this.clearGroup(this.meshGroup);
    this.structureMeshes = [];
    this._pxClamped = [];            /* 符号标记随重建重新注册 */
    this._buildStructures(cfg.geometry || []);

    const conf = timeConfig(cfg);
    const dom = conf.domain || {};
    // 放置词汇 v2（2.0.6a1）：域 = center + size → min/max 视图盒
    const cs = (i) => {
      const c = Array.isArray(dom.center) ? Number(dom.center[i]) : NaN;
      const s = Array.isArray(dom.size) ? Number(dom.size[i]) : NaN;
      return isFinite(c) && isFinite(s) ? [c - s / 2, c + s / 2] : [NaN, NaN];
    };
    const d = {
      xmin: cs(0)[0], xmax: cs(0)[1],
      ymin: cs(1)[0], ymax: cs(1)[1],
      zmin: cs(2)[0], zmax: cs(2)[1],
    };
    let hasDomain = true;
    for (const ax of ["x", "y", "z"]) {
      if (!(d[ax + "max"] > d[ax + "min"])) { hasDomain = false; break; }
    }
    // 空态即空（2026-12-01 站长拍）：域没定义时中间不放解释文案，纯留白。
    if (!hasDomain) {
      const { min, max } = this._structureBox;
      for (const axis of ["x", "y", "z"]) {
        const valid = min[axis] < max[axis];
        d[axis + "min"] = valid ? min[axis] : -5e-7;
        d[axis + "max"] = valid ? max[axis] : 5e-7;
      }
      if (this._rulerLayer) this._rulerLayer.textContent = "";
    }
    const cx = (d.xmin + d.xmax) / 2, cy = (d.ymin + d.ymax) / 2, cz = (d.zmin + d.zmax) / 2;
    const sx = d.xmax - d.xmin, sy = d.ymax - d.ymin, sz = d.zmax - d.zmin;
    this._domRanges = d;            /* 剖面平面按域范围换算位置 */
    const half = { x: sx / 2, y: sy / 2, z: sz / 2 };

    // ── PML 扩展域（前端本地计算：各 pml 面 layers × 该轴名义格距）──
    const pmlBox = pmlExtent(cfg, d);
    if (this.showPml && pmlBox) {
      const pcx = (pmlBox.xmin + pmlBox.xmax) / 2, pSx = pmlBox.xmax - pmlBox.xmin;
      const pcy = (pmlBox.ymin + pmlBox.ymax) / 2, pSy = pmlBox.ymax - pmlBox.ymin;
      const pcz = (pmlBox.zmin + pmlBox.zmax) / 2, pSz = pmlBox.zmax - pmlBox.zmin;
      const pmlCol = _lin(SCENE_PALETTE.BC.pml);
      this.domainGroup.add(this._edgeBars(pcx, pcy, pcz, pSx, pSy, pSz, pmlCol, 0.45));
      this.domainGroup.add(this._edgeBars(cx, cy, cz, sx, sy, sz, pmlCol, 0.3));
    }

    if (hasDomain) {
      this.domainGroup.add(this._edgeBars(cx, cy, cz, sx, sy, sz,
        SCENE_PALETTE.DOMAIN.EDGE, 0.5));
      /* 边框坐标尺（刻度 + µm 读数）：随域存在，用户没定义域就不画。 */
      this._buildAxisRulers(cx, cy, cz, sx, sy, sz);
    }

    this.fitCamera();
    this._applyWireMode();   /* 重建后按当前三态上色/显隐（新对象默认全可见） */

    // ── 源与监视器标记 ──
    const domainSz = Math.max(sx, sy, sz);
    const markerR = domainSz * 0.02;
    this._srcGroups = {};
    this._monGroups = {};
    this._portGroups = {};
    (conf.source || []).forEach((s, i) => {
      if (s.enabled !== false) this._buildSourceMarker(s, i, markerR, d);
    });
    (conf.monitor || []).forEach((m, i) => {
      if (m.enabled !== false) this._buildMonitorMarker(m, i, markerR, d);
    });
    (conf.port || []).forEach((p, i) => this._buildPortMarker(p, i, markerR, d));

    (conf.mesh || []).forEach((m, i) => {
      if (!m || m.enabled === false) return;
      const c = Array.isArray(m.center) ? m.center.map((v) => resolveNum(v, "mesh[" + i + "].center")) : null;
      const s = Array.isArray(m.size) ? m.size.map((v) => resolveNum(v, "mesh[" + i + "].size")) : null;
      if (!c || !s || !(s[0] > 0) || !(s[1] > 0) || !(s[2] > 0)) return;
      this.markerGroup.add(this._meshRangeBox(c, s));
    });

    // 简化模式徽标
    if (this._simBadge) {
      this._simBadge.classList.toggle("hidden", !this._simplified);
      if (this._simplified) {
        this._simBadge.textContent = "";
        this._simBadge.appendChild(document.createTextNode("Simplified view · " + this._simCount + " objects"));
      }
    }

    /* 重建后：显示模式（X 光）与选中描边都要重新落到新对象上——
     * 否则改一次参数，选中高亮就消失了 */
    if (this.showXray) this.setXray(true);
    if (this.showRulers === false) this.setRulers(false);
    /* 剖面/裁剪挂在材质上，重建后必须重新挂一遍 */
    this._applyClipPlane();
    if (this.showClip) this._applyClipping();
    this._applyHighlight();
    this.markDirty();   /* 结构重建必重画（相机不动也要） */
  }

  // geometry 节点（数值数组，新 schema 形状）→ three.js mesh
  buildStructureMesh(g) {
    const color = _lin(this._materialColor(g.material));
    const shape = structureShape(g);
    if (!shape) return null;
    const { geo, position, rotation } = shape;
    const mat = new THREE.MeshStandardMaterial({
      color, metalness: 0.03, roughness: 0.42,
      envMapIntensity: 0.42,
      transparent: false, opacity: 1, side: THREE.DoubleSide,
    });
    const mesh = new THREE.Mesh(geo, mat);
    mesh.position.copy(position);
    mesh.rotation.copy(rotation);
    const wire = this._edgeLines(edgesOf(geo), this._wireOp);
    wire.visible = this.showWireframe;
    wire.userData.edgeLines = true;
    mesh.add(wire);
    const outlineGeo = outlineGeometry(g);
    if (outlineGeo) {
      const outline = this._edgeLines(outlineGeo, this._wireOp);
      outline.userData.outline = true;
      outline.visible = this.wireMode === "wire";
      mesh.add(outline);
    }
    if (this.wireMode === "wire") mat.visible = false;   /* 纯线框：面不画 */
    return mesh;
  }

  // 棱线层：结构墨色，按不透明度决定是否透明。
  _edgeLines(geo, opacity) {
    return new THREE.LineSegments(geo, new THREE.LineBasicMaterial({
      color: _lin(SCENE_PALETTE.STRUCTURE.EDGE),
      transparent: opacity < 1, opacity }));
  }

  // 棱线不透明度：纯线框里棱线是唯一可见的东西 → 全不透明。
  get _wireOp() {
    return this.wireMode === "wire"
      ? SCENE_PALETTE.STRUCTURE.EDGE_OPACITY_WIRE
      : SCENE_PALETTE.STRUCTURE.EDGE_OPACITY;
  }

  clearGroup(group) {
    while (group.children.length > 0) {
      const child = group.children[0];
      group.remove(child);
      // r128 的 material.dispose() 不释放 map（CanvasTexture）——
      const disposeObj = (o) => {
        if (o.isInstancedMesh) o.dispose();
        if (o.geometry) o.geometry.dispose();
        if (o.material) {
          if (o.material.map && o.material.map.dispose) o.material.map.dispose();
          o.material.dispose();
        }
      };
      disposeObj(child);
      if (child.children) {
        for (let i = child.children.length - 1; i >= 0; i--) {
          const gc = child.children[i];
          child.remove(gc);
          disposeObj(gc);
        }
      }
    }
  }

  _buildStructures(geometry) {
    this._geoIdxMeshes = {};
    this._structureBox = new THREE.Box3();
    const geoms = geometry.map((g, idx) => ({ g, idx }))
      .filter(({ g }) => g.enabled !== false)
      .sort((a, b) => (a.g.priority || 0) - (b.g.priority || 0));
    this._simCount = geoms.length;
    this._simplified = geoms.length > this._simThreshold;
    const boxes = [], spheres = [];
    for (const [order, {g, idx}] of geoms.entries()) {
      const rg = resolveGeometry(g);
      if (!rg) continue;
      if (this._simplified && (rg.type === "box" || rg.type === "sphere")) {
        (rg.type === "box" ? boxes : spheres).push({ g: rg, order });
        continue;
      }
      const mesh = this.buildStructureMesh(rg);
      if (!mesh) continue;
      mesh.userData.geoIndex = idx;
      mesh.userData.order = order;
      this.structureGroup.add(mesh);
      this.structureMeshes.push(mesh);
      this._geoIdxMeshes[idx] = mesh;
      mesh.updateMatrix();
      this._structureBox.union(mesh.geometry.boundingBox.clone().applyMatrix4(mesh.matrix));
    }
    if (boxes.length) this._buildStructureInstanced(boxes);
    if (spheres.length) this._buildStructureInstanced(spheres);
  }

  _buildStructureInstanced(list) {
    const sphere = list[0].g.type === "sphere";
    const geo = sphere ? new THREE.SphereGeometry(1, 16, 12) : new THREE.BoxGeometry(1, 1, 1);
    const mat = new THREE.MeshStandardMaterial({
      metalness: 0, roughness: 0.55, envMapIntensity: 0.12, side: THREE.DoubleSide,
    });
    const im = new THREE.InstancedMesh(geo, mat, list.length);
    im.frustumCulled = false;    // r128 的包围球只覆盖基础几何
    im.userData.sim = true;
    im.userData.orders = list.map(it => it.order);
    const matrix = new THREE.Matrix4(), q = new THREE.Quaternion();
    const center = new THREE.Vector3(), scale = new THREE.Vector3();
    const point = new THREE.Vector3(), box = new THREE.Box3();
    geo.computeBoundingBox();
    const edges = sphere ? outlineGeometry({type:"sphere", radius:1}, 16) : edgesOf(geo);
    const attr = edges.attributes.position;
    const pts = new Float32Array(list.length * attr.count * 3);
    list.forEach(({g}, i) => {
      center.fromArray(g.center || [0, 0, 0]);
      if (sphere) scale.setScalar(Math.abs(g.radius || 1e-7));
      else scale.fromArray(g.size || [2e-7, 2e-7, 2e-7]);
      q.setFromEuler(structureRotation(g));
      matrix.compose(center, q, scale);
      im.setMatrixAt(i, matrix);
      im.setColorAt(i, _lin(this._materialColor(g.material)));
      // 实体、线框和取景共用实例位姿。球的 scale 是半径，旋转不改变包围盒。
      if (sphere) box.set(center, center).expandByVector(scale);
      else box.copy(geo.boundingBox).applyMatrix4(matrix);
      this._structureBox.union(box);
      for (let j = 0; j < attr.count; ++j) {
        point.fromBufferAttribute(attr, j).multiplyScalar(1.06).applyMatrix4(matrix)
          .toArray(pts, (i * attr.count + j) * 3);
      }
    });
    edges.dispose();
    im.instanceMatrix.needsUpdate = true;
    im.instanceColor.needsUpdate = true;
    this.structureGroup.add(im);
    this.structureMeshes.push(im);
    const eg = new THREE.BufferGeometry();
    eg.setAttribute("position", new THREE.BufferAttribute(pts, 3));
    const line = this._edgeLines(eg, SCENE_PALETTE.STRUCTURE.EDGE_OPACITY);
    line.userData.simLine = true;
    this.structureGroup.add(line);
  }

  // 取景。``force=true`` = 用户主动复位/换投影；否则**只在场景尺寸真的变了**
  fitCamera(force = false) {
    const box = this._structureBox ? this._structureBox.clone() : new THREE.Box3();
    box.union(new THREE.Box3().setFromObject(this.domainGroup));
    box.union(new THREE.Box3().setFromObject(this.markerGroup));
    const aspect = (this.container.clientWidth || 400) / (this.container.clientHeight || 300);
    /* 尺寸未变且不是强制 → 保留用户当前视角（不 reset zoom、不重新摆相机） */
    const key = box.isEmpty() ? null : (() => {
      const c = new THREE.Vector3(), s = new THREE.Vector3();
      box.getCenter(c); box.getSize(s);
      return [c.x, c.y, c.z, s.x, s.y, s.z];
    })();
    const near = (a, b) => Math.abs(a - b) <= 0.05 * Math.max(
      Math.abs(a), Math.abs(b), 1e-12);
    if (!force && this._fitKey && key
        && key.every((v, i) => near(v, this._fitKey[i]))) {
      return;
    }
    this._fitKey = key;
    if (box.isEmpty()) {
      this._fitFrame = null;
      const size = 8e-7;
      this.camera.zoom = 1;                    /* 见下：复位必须清掉滚轮缩放 */
      this.camera.left = -size * aspect; this.camera.right = size * aspect;
      this.camera.top = size; this.camera.bottom = -size;
      this.camera.near = 1e-9; this.camera.far = 1e-4;
      this.camera.position.set(8e-7, 6e-7, 1.2e-6);
      this.camera.lookAt(0, 0, 0);
      this.camera.updateProjectionMatrix();
      if (this.controls) {
        this.controls.target.set(0, 0, 0);
        this.controls.syncFromCamera();
        this.controls.update();
      }
      return;
    }
    const center = new THREE.Vector3();
    box.getCenter(center);
    const size = new THREE.Vector3();
    box.getSize(size);
    const UP = new THREE.Vector3(0, 0, 1);
    const viewDir = new THREE.Vector3(1.15, 1.05, 1.35).normalize();  // 相机方位
    const right = new THREE.Vector3().crossVectors(UP, viewDir).normalize();
    const up = new THREE.Vector3().crossVectors(viewDir, right).normalize();
    let halfW = 0, halfH = 0;
    for (const ix of [-1, 1]) for (const iy of [-1, 1]) for (const iz of [-1, 1]) {
      const c = new THREE.Vector3(
        center.x + ix * size.x / 2,
        center.y + iy * size.y / 2,
        center.z + iz * size.z / 2).sub(center);
      halfW = Math.max(halfW, Math.abs(c.dot(right)));
      halfH = Math.max(halfH, Math.abs(c.dot(up)));
    }
    // 记住投影到默认取景方向后的两个半跨度。改面板宽度时只改视锥，保留手调的视角。
    this._fitFrame = { halfW: halfW * 1.2, halfH: halfH * 1.2 };
    const halfHFit = this._fitHeight(aspect);
    const maxDim = Math.max(size.x, size.y, size.z, 1e-9);
    if (this.camera.isPerspectiveCamera) {
      /* 透视：可见高度 = 2·d·tan(fov/2) → 反解相机距离 */
      const fov = THREE.MathUtils.degToRad(this.camera.fov);
      const dist = (halfHFit / Math.tan(fov / 2)) * 1.02;
      this.camera.aspect = aspect;
      this.camera.near = dist * 0.05;
      this.camera.far = dist * 3 + maxDim * 2;
      this.camera.position.set(
        center.x + viewDir.x * dist,
        center.y + viewDir.y * dist,
        center.z + viewDir.z * dist);
    } else {
      const viewDist = maxDim * 3.2;
      this.camera.near = Math.max(viewDist - maxDim * 2, maxDim * 1e-3);
      this.camera.far = viewDist + maxDim * 2;
      this.camera.left = -halfHFit * aspect; this.camera.right = halfHFit * aspect;
      this.camera.top = halfHFit; this.camera.bottom = -halfHFit;
      this.camera.position.set(
        center.x + viewDir.x * viewDist,
        center.y + viewDir.y * viewDist,
        center.z + viewDir.z * viewDist);
    }
    this.camera.lookAt(center);
    this.camera.zoom = 1;
    this.camera.updateProjectionMatrix();
    if (this.controls) {
      this.controls.target.copy(center);
      this.controls.syncFromCamera();   /* 旋转状态从这次取景的朝向起算 */
      this.controls.update();
    }
    /* 取景变了 → 坐标尺的屏幕等大换算与"最近棱"选择都要重算 */
    this._updateRulers();
    this.markDirty();
  }

  // 换的是相机实例，ViewControl 直接换 object；位置/朝向保持，随后按新
  setProjection(kind) {
    const next = (kind === "persp") ? "persp" : "ortho";
    if (next === this.projection && this.camera) return;
    this.projection = next;
    const aspect = (this.container.clientWidth || 400)
      / (this.container.clientHeight || 300);
    const target = this.controls ? this.controls.target.clone() : new THREE.Vector3();
    const pos = this.camera.position.clone();
    let cam;
    if (next === "persp") {
      cam = new THREE.PerspectiveCamera(36, aspect, 1e-9, 1e-2);
    } else {
      cam = new THREE.OrthographicCamera(-1e-6 * aspect, 1e-6 * aspect,
        1e-6, -1e-6, 1e-9, 1e-2);
    }
    cam.position.copy(pos);
    cam.up.copy(this.camera.up);
    cam.lookAt(target);
    cam.updateProjectionMatrix();
    this.camera = cam;
    if (this.controls) {
      this.controls.object = cam;
      this.controls.target.copy(target);
    }
    this.fitCamera(true);   /* 换投影要按新视锥重算取景（强制） */
    this.markDirty();
  }

  // three 局部裁剪面：开关时给场景所有材质挂/摘 clippingPlanes；轴与位置
  setSection(on) {
    this.showClip = !!on;
    if (!this.showClip) this._clipPlane = null;
    this._applyClipPlane();
    this._applyClipping();
    this.markDirty();
  }
  setClipAxis(axis) {
    if (!"xyz".includes(axis)) return;
    this.clipAxis = axis;
    this._applyClipPlane();
    this._applyClipping();
    this.markDirty();
  }
  setClipPos(t) {
    this.clipT = Math.max(0, Math.min(1, Number(t)));
    this._applyClipPlane();
    this.markDirty();
  }
  _applyClipPlane() {
    if (!this.showClip) { this._clipPlane = null; return; }
    const d = this._domRanges;
    if (!d) return;
    const a = "xyz".indexOf(this.clipAxis);
    const lo = [d.xmin, d.ymin, d.zmin][a], hi = [d.xmax, d.ymax, d.zmax][a];
    const at = lo + (hi - lo) * this.clipT;
    /* 就地改同一个 Plane 对象：材质里的 clippingPlanes 持有的是对象引用，
     * 每帧 new 一个会让拖动滑杆"不生效"（只有重建材质时才吃到新值）——
     * 这就是"必须点一下 X/Y/Z 才更新"的根因。 */
    if (!this._clipPlane) this._clipPlane = new THREE.Plane(new THREE.Vector3(0, 0, -1), 0);
    this._clipPlane.normal.set(0, 0, 0);
    this._clipPlane.normal.setComponent(a, -1);   /* 保留 坐标 < at 的一侧 */
    this._clipPlane.constant = at;
    // 各材料按绘制次序覆盖，盖板始终位于真实剖切位置。
    for (const u of this._capUnits) u.userData.cap.position.setComponent(a, at);
  }
  _applyClipping() {
    const planes = this.showClip && this._clipPlane ? [this._clipPlane] : null;
    this.scene.traverse((o) => {
      const mats = o.material
        ? (Array.isArray(o.material) ? o.material : [o.material]) : null;
      if (!mats) return;
      for (const m of mats) {
        if (o.userData && o.userData.capHelper) continue;   /* 盖板/模板件不裁剪 */
        m.clippingPlanes = planes;
        m.clipIntersection = false;
        m.needsUpdate = true;
      }
    });
    this._rebuildSectionCaps();
  }

  _rebuildSectionCaps() {
    // 模板共享主体几何，只释放自己的实例缓冲、材质和盖板平面。
    for (const group of this._capUnits) {
      const materials = new Set();
      for (const child of group.children) {
        if (child.isInstancedMesh) child.dispose();
        materials.add(child.material);
      }
      for (const material of materials) material.dispose();
    }
    this._capUnits.length = 0;
    if (this._capPlaneGeo) { this._capPlaneGeo.dispose(); this._capPlaneGeo = null; }
    if (!this.showClip || !this._clipPlane) return;
    const d = this._domRanges;
    if (!d) return;
    const a = "xyz".indexOf(this.clipAxis);
    const span = Math.max(d.xmax - d.xmin, d.ymax - d.ymin, d.zmax - d.zmin);
    const size = span * 1.6;
    const planeGeo = new THREE.PlaneGeometry(size, size);
    this._capPlaneGeo = planeGeo;
    // 合批打散了 priority 和同优先级的录入次序。恢复后只合并连续的同色项，
    // 避免低优先级的同色基底越过中间的材料，覆盖整个剖面。
    const parts = [];
    for (const m of this.structureMeshes) {
      if (!m.isInstancedMesh) {
        parts.push({m, order:m.userData.order, color:m.material.color});
        continue;
      }
      m.userData.orders.forEach((order, i) => {
        const color = new THREE.Color();
        m.getColorAt(i, color);
        parts.push({m, order, color, i});
      });
    }
    parts.sort((a,b) => a.order - b.order);
    const units = [];
    let unit;
    for (const {m, color, i} of parts) {
      if (!unit || !unit.color.equals(color)) {
        unit = { color, meshes: new Map() };
        units.push(unit);
      }
      if (!unit.meshes.has(m)) unit.meshes.set(m, []);
      if (m.isInstancedMesh) unit.meshes.get(m).push(i);
    }
    const transform = new THREE.Matrix4();
    for (const unit of units) {
      const sc = new THREE.Scene();      /* 单元独立 pass：零共享 */
      const mkStencil = (side, op) => new THREE.MeshBasicMaterial({
        colorWrite: false, depthWrite: false, depthTest: false,
        side, stencilWrite: true,
        stencilFunc: THREE.AlwaysStencilFunc,
        stencilFail: op, stencilZFail: op, stencilZPass: op,
        /* 模板件本身也要被同一个平面裁剪：否则闭合实体的正/背面都过一遍
         * 模板（+1 再 −1 抵消），盖板永远得不到非零模板 → 一片都不画。 */
        clippingPlanes: [this._clipPlane], clipIntersection: false,
      });
      const backMat = mkStencil(THREE.BackSide, THREE.IncrementWrapStencilOp);
      const frontMat = mkStencil(THREE.FrontSide, THREE.DecrementWrapStencilOp);
      for (const [m, indices] of unit.meshes) {
        m.updateWorldMatrix(true, false);
        for (const mat of [backMat, frontMat]) {
          const sm = m.isInstancedMesh
            ? new THREE.InstancedMesh(m.geometry, mat, indices.length)
            : new THREE.Mesh(m.geometry, mat);
          indices.forEach((index, j) => {
            m.getMatrixAt(index, transform);
            sm.setMatrixAt(j, transform);
          });
          sm.userData.capHelper = true;
          sm.matrixAutoUpdate = false;
          sm.matrix.copy(m.matrixWorld);
          sm.renderOrder = 1;          /* 先建模板 */
          sm.frustumCulled = false;
          sc.add(sm);
        }
      }
      const capMat = new THREE.MeshBasicMaterial({
        /* 平涂：截面 = 材料色（无光照），读作"切开的一层料"*/
        color: unit.color, depthFunc: THREE.LessEqualDepth,
        side: THREE.DoubleSide,
        stencilWrite: true, stencilRef: 0,
        stencilFunc: THREE.NotEqualStencilFunc,
        stencilFail: THREE.KeepStencilOp,
        stencilZFail: THREE.KeepStencilOp,
        stencilZPass: THREE.KeepStencilOp,
      });
      const cap = new THREE.Mesh(planeGeo, capMat);
      cap.userData.capHelper = true;
      cap.userData.isCap = true;
      cap.renderOrder = 2;             /* 模板建好后再上色 */
      if (a === 0) cap.rotation.y = Math.PI / 2;
      else if (a === 1) cap.rotation.x = Math.PI / 2;
      cap.position.set(
        a === 0 ? 0 : (d.xmin + d.xmax) / 2,
        a === 1 ? 0 : (d.ymin + d.ymax) / 2,
        a === 2 ? 0 : (d.zmin + d.zmax) / 2);
      sc.add(cap);
      sc.userData.cap = cap;
      this._capUnits.push(sc);
    }
    this._applyClipPlane();            /* 把盖板放到当前切面位置 */
  }

  _meshRangeBox(c, s) {
    const box = this._boxWire(c, s, new THREE.LineBasicMaterial({
      color: SCENE_PALETTE.GRID.MESH_PREVIEW,
      transparent: true, opacity: 0.9,
      depthTest: false, depthWrite: false }));   /* 区域内标记：实心体里也看得见 */
    box.renderOrder = 3;                  /* 压在盖板/结构之上（同 source 光晕语言） */
    box.userData.meshMarker = true;
    return box;
  }

  // 屏幕坐标 → 拾取：结构体 → 源 → 监视器（就近优先）；命中即调 selectObj
  pickAt(clientX, clientY) {
    if (!this.renderer || !this.camera) return;
    const rect = this.renderer.domElement.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    const ndc = new THREE.Vector2(
      ((clientX - rect.left) / rect.width) * 2 - 1,
      -((clientY - rect.top) / rect.height) * 2 + 1);
    if (!this._ray) {
      this._ray = new THREE.Raycaster();
      this._ray.params.Line.threshold = 0;
    }
    this._ray.setFromCamera(ndc, this.camera);
    const hits = this._ray.intersectObjects(
      [...this.structureGroup.children, ...Object.values(this._portGroups)], true);
    for (const h of hits) {
      let o = h.object;
      while (o && o.parent && o.parent !== this.structureGroup && o.parent !== this.markerGroup)
        o = o.parent;
      if (o?.userData.portIndex != null) {
        selectObj("port", o.userData.portIndex);
        return;
      }
      if (o && o.userData && o.userData.geoIndex != null) {
        if (typeof selectObj === "function")
          selectObj("geometry", o.userData.geoIndex);
        return;
      }
    }
    for (const pair of [["source", this._srcGroups], ["monitor", this._monGroups]]) {
      const map = pair[1] || {};
      for (const idx of Object.keys(map)) {
        if (this._ray.intersectObject(map[idx], true).length) {
          if (typeof selectObj === "function") selectObj(pair[0], +idx);
          return;
        }
      }
    }
    if (this.clearHighlight) this.clearHighlight();
  }

  // 只做"强调"，不做"其余变暗"。
  highlightSelection(kind, index) {
    this._sel = (index == null || index < 0) ? null : { kind, index: +index };
    this._applyHighlight();
  }
  clearHighlight() {
    this._sel = null;
    this._applyHighlight();
  }
  _applyHighlight() {
    // 复位上一轮：棱线颜色/可见性、自发光
    if (this._hlWires) {
      for (const w of this._hlWires) {
        if (!w.material) continue;
        /* 回各自的底色（几何体 = STRUCTURE.EDGE；监视器/源的框是 1px 线
         * 后也走这条路——它们的底色是各自标记色，不能一律刷成几何边色） */
        w.material.color.setHex(w.userData.baseColor != null
          ? w.userData.baseColor : SCENE_PALETTE.STRUCTURE.EDGE);
        w.visible = w.userData.baseVisible === true;
      }
      this._hlWires = null;
    }
    for (const m of this.structureMeshes) {
      if (m && m.material && m.material.emissive) {
        m.material.emissive.setHex(0x000000);
        m.material.emissiveIntensity = 0;
        m.material.polygonOffset = false;      /* 复位推面（见下） */
        m.material.needsUpdate = true;
      }
    }
    const sel = this._sel;
    if (!sel) { this.markDirty(); return; }
    const targets = [];
    if (sel.kind === "geometry") {
      const mesh = this._geoIdxMeshes && this._geoIdxMeshes[sel.index];
      if (mesh) targets.push(mesh);
    } else if (sel.kind === "materials") {
      const mt = ((this._cfg && this._cfg.materials) || [])[sel.index];
      if (mt) {
        ((this._cfg && this._cfg.geometry) || []).forEach((g, i) => {
          if (g.material === mt.name && this._geoIdxMeshes[i])
            targets.push(this._geoIdxMeshes[i]);
        });
      }
    } else {
      const map = {source:this._srcGroups, monitor:this._monGroups, port:this._portGroups}[sel.kind];
      if (map && map[sel.index]) targets.push(map[sel.index]);
    }
    if (!targets.length) { this.markDirty(); return; }
    const col = SCENE_PALETTE.HIGHLIGHT.SELECT;
    /* 选中体：棱线亮成强调色 + 强制可见，材质加一档自发光提亮本色。
     * 棱线就贴在实体表面上（同 geometry、同深度），不推面会被面挡住——
     * polygonOffset 把选中体的面往后推一点，棱线才浮得出来（标准做法，
     * 不改几何、不做放大外壳）。 */
    this._hlWires = [];
    for (const t of targets) {
      t.traverse((o) => {
        if (o.isLineSegments && o.material && !o.userData.outline) {
          o.userData.baseVisible = o.visible;
          o.userData.baseColor = o.material.color.getHex();
          o.material.color.setHex(col);
          o.visible = true;
          this._hlWires.push(o);
        }
        if (o.isMesh && o.material && o.material.emissive) {
          o.material.emissive.setHex(col);
          o.material.emissiveIntensity = 0.12;
        }
        if (o.isMesh && o.material) {
          o.material.polygonOffset = true;
          o.material.polygonOffsetFactor = 1;
          o.material.polygonOffsetUnits = 1;
          o.material.needsUpdate = true;
        }
      });
    }
    this.markDirty();
  }

  setRulers(v) {
    this.showRulers = !!v;
    if (this._rulerLayer) this._rulerLayer.style.display = this.showRulers ? "" : "none";
    if (this._rulerSets) {
      for (const variants of this._rulerSets) {
        for (const vv of variants) if (!this.showRulers) vv.group.visible = false;
      }
      if (this.showRulers) this._updateRulers();
    }
    this.markDirty();
  }

  // X 光：结构半透明（能看穿嵌套体）。只改结构体材质，不动源/监视器/域框。
  setXray(v) {
    this.showXray = !!v;
    for (const mesh of this.structureMeshes) {
      if (!mesh || !mesh.material) continue;
      if (mesh.userData && mesh.userData.sim) continue;   /* 合批实例自带半透明 */
      mesh.material.transparent = this.showXray || false;
      mesh.material.opacity = this.showXray ? 0.34 : 1;
      mesh.material.depthWrite = !this.showXray;
      mesh.material.needsUpdate = true;
    }
    this.markDirty();
  }

  setPmlVisible(v) { this.showPml = v; if (this._cfg) this.updateScene(this._cfg); }
  // solid = 纯实体；edges = 实体 + 深色棱线（默认）；wire = 纯线框（面隐藏）。
  setWireframeMode(mode) {
    this.wireMode = (mode === "solid" || mode === "wire") ? mode : "edges";
    this.showWireframe = this.wireMode !== "solid";
    this._applyWireMode();
    this.markDirty();
  }
  _applyWireMode() {
    const wire = this.wireMode === "wire";
    const showEdges = this.showWireframe;
    const op = this._wireOp;
    for (const mesh of this.structureMeshes) {
      if (!mesh) continue;
      if (mesh.material) {
        mesh.material.visible = !wire;      /* 纯线框：只留子层棱线 */
        mesh.material.needsUpdate = true;
      }
      mesh.traverse(function (child) {
        if (child.isLineSegments) {
          /* 轮廓线只在纯线框出现；普通棱线在 edges/wire 两态出现 */
          child.visible = child.userData.outline === true ? wire : showEdges;
          if (child.material) {
            child.material.opacity = op;
            child.material.transparent = op < 1;
            child.material.needsUpdate = true;
          }
        }
      });
    }
    /* 合批线框层（简化渲染）：不在 structureMeshes 的子树里，单独管 */
    this.structureGroup.traverse(function (child) {
      if (!child.userData || !child.userData.simLine) return;
      child.visible = showEdges;
      if (child.material) {
        child.material.opacity = wire ? 0.95 : 0.55;
        child.material.transparent = true;
        child.material.needsUpdate = true;
      }
    });
  }
  resetCamera() { this.fitCamera(true); }
  takeScreenshot() {
    this._dirty = true;
    this.render();
    const link = document.createElement("a");
    link.download = (timeSolver()?.kind || "genie") + "_scene.png";
    link.href = this.renderer.domElement.toDataURL("image/png");
    link.click();
  }

  _arrow(dir, origin, L, col, headL, headW) {
    const g = new THREE.Group();
    const d = new THREE.Vector3(dir[0], dir[1], dir[2]).normalize();
    g.position.set(origin[0], origin[1], origin[2]);
    g.quaternion.setFromUnitVectors(new THREE.Vector3(0, 1, 0), d);
    g.userData.arrow = true;
    const mat = new THREE.MeshBasicMaterial({ color: _lin(col) });
    const shaftLen = Math.max(L - headL, L * 0.5);
    const shaft = new THREE.Mesh(
      new THREE.CylinderGeometry(L * 0.015, L * 0.015, shaftLen, 6), mat);
    shaft.position.y = shaftLen / 2;
    const cone = new THREE.Mesh(
      new THREE.ConeGeometry(headW, headL, 12), mat);
    cone.position.y = shaftLen + headL / 2;
    g.add(shaft);
    g.add(cone);
    return this._pxClampRegister(g, L);
  }

  // 槽位求值成数值副本：未解析的槽记 0（size 的空槽保留 null），标量字段按 scalars 逐个求值。
  _resolveNums(obj, kind, scalars) {
    const out = Object.assign({}, obj);
    for (const k of ["center", "size"]) {
      if (!Array.isArray(out[k])) continue;
      out[k] = out[k].map((x, i) => {
        if (x == null && k === "size") return null;
        const n = resolveNum(x, kind + "." + k + "[" + i + "]");
        return n === null ? 0 : n;
      });
    }
    for (const k of scalars) {
      if (out[k] == null) continue;
      const n = resolveNum(out[k], kind + "." + k);
      out[k] = n === null ? 0 : n;
    }
    return out;
  }

  _fillPlane(axis, dim, pos, col, opacity) {
    const W = [2, 0, 0][axis], H = [1, 2, 1][axis];   /* 面的两根横向世界轴 */
    const m = new THREE.Mesh(new THREE.PlaneGeometry(dim[W], dim[H]),
      new THREE.MeshBasicMaterial({ color: _lin(col), transparent: true, opacity,
                                    side: THREE.DoubleSide, depthWrite: false }));
    if (axis === 0) m.rotation.y = Math.PI / 2;        /* 法向 +z → +x */
    else if (axis === 1) m.rotation.x = -Math.PI / 2;  /* 法向 +z → +y */
    m.position.set(pos[0], pos[1], pos[2]);
    return m;
  }

  _planeFrame(pos, dims, axis, color, opacity) {
    const h = [dims[0] / 2, dims[1] / 2, dims[2] / 2];
    const [u, v] = [0, 1, 2].filter((i) => i !== axis);
    const at = (su, sv) => { const p = [0, 0, 0]; p[u] = su * h[u]; p[v] = sv * h[v]; return p; };
    const ring = [[-1, -1], [1, -1], [1, 1], [-1, 1]];
    const pts = [];
    for (let i = 0; i < 4; i++) {
      const p1 = at(ring[i][0], ring[i][1]);
      const p2 = at(ring[(i + 1) % 4][0], ring[(i + 1) % 4][1]);
      pts.push(p1[0], p1[1], p1[2], p2[0], p2[1], p2[2]);
    }
    const geo = new THREE.BufferGeometry();
    geo.setAttribute("position", new THREE.Float32BufferAttribute(pts, 3));
    const line = new THREE.LineSegments(geo, new THREE.LineBasicMaterial(
      { color: _lin(color), transparent: true, opacity, depthWrite: false }));
    line.position.set(pos[0], pos[1], pos[2]);
    return line;
  }

  _directedPlane(g, {axis, k, pos, t}, radius, col) {
    g.add(this._fillPlane(axis, t, pos, col, 0.18));
    g.add(this._planeFrame(pos, t, axis, col, 0.85));
    const L = radius * 6.5;
    g.add(this._arrow(k, pos, L, col, L * 0.26, L * 0.10));
  }

  _buildPortMarker(port, index, radius, d) {
    const plane = portPlane(port, d);
    if (!plane) return;
    const g = new THREE.Group();
    g.userData.portIndex = index;
    this._directedPlane(g, plane, radius, plane.col);
    this.markerGroup.add(g);
    this._portGroups[index] = g;
  }

  _buildSourceMarker(src, index, radius, d) {
    src = this._resolveNums(src, "source", ["radius", "theta", "phi", "psi"]);
    const col = SCENE_PALETTE.MARKERS.SOURCE;
    const planar = src.type === "plane_wave" || src.type === "gaussian_beam";
    const size = src.size || [];
    const g = new THREE.Group();

    if (planar) {
      this._directedPlane(g, this._injectionPlane(src, d), radius, col);
      this.markerGroup.add(g);
      this._srcGroups[index] = g;
      return;
    }

    /* soft_source：无 size = 点偶极子 → 发光小球（原样）；有 size =
     * 电流贴片 → 半透明琥珀盒（正槽=实际跨度, 非正槽=薄层 0.3×,
     * 与 monitor 面标记同款瘦身约定, 08-31av3）。 */
    const c = src.center || [0, 0, 0];
    const hasSize = size.some((s) => s > 0);
    if (hasSize) {
      const dims = [0, 1, 2].map((i) => (size[i] > 0 ? size[i] : radius * 0.3));
      const patch = new THREE.Mesh(
        new THREE.BoxGeometry(dims[0], dims[1], dims[2]),
        new THREE.MeshPhysicalMaterial({
          color: _lin(col), emissive: _lin(col), emissiveIntensity: 0.2,
          transparent: true, opacity: 0.25 }));
      patch.position.set(c[0], c[1], c[2]);
      g.add(patch);
    } else {
      const core = new THREE.Mesh(
        new THREE.SphereGeometry(radius * 0.5, 20, 14),
        new THREE.MeshBasicMaterial({ color: _lin(col) }));
      core.position.set(c[0], c[1], c[2]);
      g.add(this._pxClampRegister(core, radius, null, PX_POINT.SRC));
    }

    // polarization: [1,0,0] 或 [[re,im]×3] —— 取实部画箭头（仅软源：
    // 平面波无 polarization 字段, E 方向由 theta/phi/psi 隐含, 不画,
    // 防止被误读成传播方向）
    let p = src.polarization || null;
    if (p && Array.isArray(p[0])) p = p.map((pair) => (pair ? pair[0] : 0));
    if (p && p.length === 3) {
      const len = Math.hypot(p[0], p[1], p[2]);
      if (len > 1e-9) {
        const arrowLen = radius * 2.5;
        g.add(this._arrow(
          [p[0] / len, p[1] / len, p[2] / len], c, arrowLen, col,
          arrowLen * 0.3, arrowLen * 0.15));
      }
    }
    this.markerGroup.add(g);
    this._srcGroups[index] = g;
  }

  _injectionPlane(src, d) {
    const spans = [d.xmax - d.xmin, d.ymax - d.ymin, d.zmax - d.zmin];
    const mid = [(d.xmin + d.xmax) / 2, (d.ymin + d.ymax) / 2, (d.zmin + d.zmax) / 2];
    const size = src.size || [null, null, null];
    let axis = { x: 0, y: 1, z: 2 }[src.propagation_axis] ?? null;
    let sign = src.direction === "-" ? -1 : 1;
    const pos = (src.center || mid).slice(0, 3);
    if (axis == null) {
      const nonPos = [0, 1, 2].filter((i) => !(size[i] > 0));
      axis = nonPos.length === 1 ? nonPos[0] : 2;
    }
    let k = [0, 0, 0];
    k[axis] = sign;
    const th = (src.theta || 0) * Math.PI / 180, ph = (src.phi || 0) * Math.PI / 180;
    if (th || ph) {
      k = [Math.sin(th) * Math.cos(ph), Math.sin(th) * Math.sin(ph), Math.cos(th)];
      if (sign < 0) k = k.map((v) => -v);
    }
    const t = [0, 1, 2].map((i) =>
      i === axis ? 0 : (size[i] > 0 ? size[i] : spans[i]));
    // Round C 语义修正：无显式中心时，把注入面贴到传播方向对应的域面
    if (!src.center) {
      const key = "xyz"[axis];
      const off = spans[axis] * 0.03;
      pos[axis] = (k[axis] < 0) ? d[key + "max"] - off : d[key + "min"] + off;
      pos[(axis + 1) % 3] = mid[(axis + 1) % 3];
      pos[(axis + 2) % 3] = mid[(axis + 2) % 3];
    }
    return { axis, k, pos, t };
  }

  _buildMonitorMarker(mon, index, radius, d) {
    mon = this._resolveNums(mon, "monitor", []);
    const col = SCENE_PALETTE.MARKERS.MONITOR;
    const c = mon.center || [0, 0, 0];
    const sz = mon.size || [0, 0, 0];
    const spans = [d.xmax - d.xmin, d.ymax - d.ymin, d.zmax - d.zmin];
    const domMid = [(d.xmin + d.xmax) / 2, (d.ymin + d.ymax) / 2, (d.zmin + d.zmax) / 2];
    const nSpan = sz.filter((s) => s > 0).length;      // 0=点 2=面 3=体
    const thin = radius * (nSpan === 0 ? 1.0 : 0.22);  // 点=方块边长; 面=法向厚
    const dim = [0, 0, 0], pos = [c[0], c[1], c[2]], thinAxes = [];   // thinAxes = 画出来的"薄"维（非用户尺寸）
    for (let i = 0; i < 3; i++) {
      const s = sz[i];
      if (s == null) { dim[i] = spans[i]; pos[i] = domMid[i]; }
      else if (s > 0) { dim[i] = s; }
      else { dim[i] = thin; thinAxes.push(i); }
    }
    const g = new THREE.Group();
    if (nSpan === 0) {
      const sq = new THREE.Sprite(new THREE.SpriteMaterial({ color: _lin(col) }));
      sq.scale.set(radius, radius, 1);
      sq.position.set(pos[0], pos[1], pos[2]);
      g.add(this._pxClampRegister(sq, radius, null, PX_POINT.MON));
    } else if (nSpan === 2 && thinAxes.length === 1) {
      g.add(this._fillPlane(thinAxes[0], dim, pos, col, 0.16));
      g.add(this._edgeBars(
        pos[0], pos[1], pos[2], dim[0], dim[1], dim[2], _lin(col), 0.5));
    } else {
      /* 体 / 线监视器：半透明盒（体更淡）+ 1px 框；盒是拾取靶子，只有"薄"的
       * 那几维按屏幕夹取——真实尺寸的维不动。 */
      const mesh = new THREE.Mesh(
        new THREE.BoxGeometry(dim[0], dim[1], dim[2]),
        new THREE.MeshBasicMaterial({
          color: _lin(col), transparent: true, depthWrite: false,
          opacity: nSpan === 3 ? 0.08 : 0.12, side: THREE.DoubleSide }));
      mesh.position.set(pos[0], pos[1], pos[2]);
      g.add(thinAxes.length
        ? this._pxClampRegister(mesh, thin, thinAxes) : mesh);
      g.add(this._edgeBars(
        pos[0], pos[1], pos[2], dim[0], dim[1], dim[2], _lin(col), 0.5));
    }
    this.markerGroup.add(g);
    this._monGroups[index] = g;
  }

  // 标签卡纵横比（画布 200×90，与 sprite scale.y = s×_labelAspect 同源）

  render() {
    this.controls.update();          /* 阻尼平滑：动 → change → markDirty → 下一帧画 */
    if (!this._dirty) return;        /* 按需渲染：场景无变化，零开销返回 */
    this.camera.updateMatrixWorld();
    this._applyPxClamp();
    this.renderer.render(this.scene, this.camera);
    // 剖面盖板：一对象一 pass（清模板 → 该对象 +1/−1 → 上色），见
    if (this.showClip && this._capUnits && this._capUnits.length) {
      const ac = this.renderer.autoClear;
      this.renderer.autoClear = false;
      for (const u of this._capUnits) {
        this.renderer.clear(false, false, true);      /* 只清 stencil */
        this.renderer.render(u, this.camera);
      }
      this.renderer.autoClear = ac;
    }
    // HUD 轴：反向跟随主视角方向，正交视锥固定（标签不随缩放变大小）
    const dir = new THREE.Vector3();
    this.camera.getWorldDirection(dir);
    this.axesCamera.position.copy(dir.clone().multiplyScalar(-140));
    this.axesCamera.quaternion.copy(this.camera.quaternion);
    this.axesRenderer.render(this.axesScene, this.axesCamera);
    this._dirty = false;
  }

  _fitHeight(aspect) {
    const { halfW, halfH } = this._fitFrame;
    return Math.max(halfH, halfW / Math.max(aspect, 1e-6));
  }

  onResize() {
    const w = this.container.clientWidth, h = this.container.clientHeight;
    if (!w || !h) return;
    const aspect = w / h;
    if (this.camera.isPerspectiveCamera) {
      if (this._fitFrame) this.camera.zoom *= this._fitHeight(this.camera.aspect) / this._fitHeight(aspect);
      this.camera.aspect = aspect;
    } else {
      const top = this._fitFrame ? this._fitHeight(aspect) : this.camera.top;
      this.camera.top = top;
      this.camera.bottom = -top;
      this.camera.left = -top * aspect;
      this.camera.right = top * aspect;
    }
    this.camera.updateProjectionMatrix();
    this.renderer.setSize(w, h);
    /* 画布尺寸变了 → 坐标尺读数要重新投影（否则平移/拉宽后数字错位） */
    this._updateRulers();
    this.markDirty();
  }
}
