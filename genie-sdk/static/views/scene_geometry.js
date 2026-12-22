// WebGL 场景中结构的局部网格、棱线和旋转规则。
// 各几何类型要求值的字段：[字段名, 是否槽位数组]。
const GEO_NUM_FIELDS = {
  box: [["center", true], ["size", true]],
  sphere: [["center", true], ["radius", false]],
  cylinder: [["center", true], ["radius", false], ["height", false]],
  ngon_z: [["center", true], ["circumradius", false], ["n_sides", false], ["height", false]],
  ellipse_z: [["center", true], ["rx", false], ["ry", false], ["height", false]],
  ring_z: [["center", true], ["inner_radius", false], ["outer_radius", false], ["height", false]],
};

export function resolveNum(v, fieldName) {
  if (typeof v === "number") return Number.isFinite(v) ? v : null;
  if (typeof v === "string" && v.trim())
    console.warn("[scene] 字段", fieldName,
      "表达式槽未解析（resolved 副本缺失）:", v);
  return null;
}

// 表达式槽求值成数值副本；任一槽未解析 → 整只跳过（null）。
export function resolveGeometry(g) {
  const out = Object.assign({}, g);
  if (!_tuple(out, "rotation", "rotation")) return null;
  const fields = GEO_NUM_FIELDS[out.type];
  if (!fields) {
    return out.type === "polygon_z" || out.type === "polygon_swept"
      ? _resolvePolygon(out) : out;
  }
  for (const [k, isTuple] of fields) {
    const ok = isTuple ? _tuple(out, k, k) : _scalar(out, k, k);
    if (!ok) return null;
  }
  return out;
}

// 槽位数组逐项求值并写回：缺失 = 成立；非数组或含未解析 = 不成立。
function _tuple(obj, k, name) {
  if (obj[k] == null) return true;
  if (!Array.isArray(obj[k])) return false;
  const r = obj[k].map((x, i) => resolveNum(x, name + "[" + i + "]"));
  if (r.some((x) => x === null)) return false;
  obj[k] = r;
  return true;
}

function _scalar(obj, k, name) {
  if (obj[k] == null) return true;
  const r = resolveNum(obj[k], name);
  if (r === null) return false;
  obj[k] = r;
  return true;
}

function _resolvePolygon(g) {
  if (Array.isArray(g.vertices)) {
    const verts = [];
    for (const v of g.vertices) {
      if (v == null) { verts.push([null, null]); continue; }
      const x = v[0] == null ? null : resolveNum(v[0], "vertices");
      const y = v[1] == null ? null : resolveNum(v[1], "vertices");
      if (x === null || y === null) { verts.push([null, null]); continue; }
      verts.push([x, y]);
    }
    g.vertices = verts;
  }
  return _tuple(g, "z_range", "z_range") && _tuple(g, "tilt", "tilt") ? g : null;
}

// SDK 以度为单位，绕局部形体中心依次施加 Rx、Ry、Rz。
export function structureRotation(g) {
  const [x = 0, y = 0, z = 0] = g.rotation || [];
  const rad = Math.PI / 180;
  return new THREE.Euler(x * rad, y * rad, z * rad, "ZYX");
}

export function structureShape(g) {
  let geo = null;
  const c = g.center || [0, 0, 0];
  const position = new THREE.Vector3().fromArray(c);
  switch (g.type) {
    case "box": {
      /* 放置词汇 v2（2.0.6a1）：box = center + size */
      const sz = g.size || [2e-7, 2e-7, 2e-7];
      geo = new THREE.BoxGeometry(
        Math.abs(sz[0]), Math.abs(sz[1]), Math.abs(sz[2]));
      break;
    }
    case "sphere":
      geo = new THREE.SphereGeometry(Math.abs(g.radius || 1e-7), 32, 24);
      break;
    case "cylinder": {
      // 沿 z 拉伸的圆盘（THREE.CylinderGeometry 是 Y 轴向，用 extrude 保 z 对齐）
      const shape = new THREE.Shape();
      shape.absarc(0, 0, Math.abs(g.radius || 1e-7), 0, Math.PI * 2, false);
      geo = _extrude(shape, Math.abs(g.height || 2e-7), 48);
      break;
    }
    case "ngon_z": {
      const n = Math.max(3, Math.floor(g.n_sides || 6));
      const r = Math.abs(g.circumradius || 1e-7);
      const shape = new THREE.Shape();
      for (let i = 0; i < n; i++) {
        const a = (i / n) * Math.PI * 2;
        const x = Math.cos(a) * r, y = Math.sin(a) * r;
        if (i === 0) shape.moveTo(x, y); else shape.lineTo(x, y);
      }
      shape.closePath();
      geo = _extrude(shape, Math.abs(g.height || 2e-7), 1);
      break;
    }
    case "ellipse_z": {
      const shape = new THREE.Shape();
      shape.absellipse(0, 0, Math.abs(g.rx || 1e-7), Math.abs(g.ry || 1e-7), 0, Math.PI * 2, false, 0);
      geo = _extrude(shape, Math.abs(g.height || 2e-7), 48);
      break;
    }
    case "ring_z": {
      const ri = Math.abs(g.inner_radius || 0);
      const ro = Math.abs(g.outer_radius || 1e-7);
      const shape = new THREE.Shape();
      shape.absarc(0, 0, Math.max(ro, ri + 1e-30), 0, Math.PI * 2, false);
      const hole = new THREE.Path();
      hole.absarc(0, 0, Math.min(ri, ro), 0, Math.PI * 2, true);
      shape.holes.push(hole);
      geo = _extrude(shape, Math.abs(g.height || 2e-7), 48);
      break;
    }
    case "polygon_z":
    case "polygon_swept": {
      const polygon = _polygonShape(g.vertices);
      if (!polygon) return null;
      const { shapes, cx, cy } = polygon;
      const zr = g.z_range || [-1e-7, 1e-7];
      const hgt = Math.abs(zr[1] - zr[0]);
      // 多实体分别挤出后合并为单一 geometry（一次绘制）
      const parts = shapes.map((sh) => _extrude(sh, hgt, 1));
      geo = parts.length === 1 ? parts[0] : _mergeGeoms(parts);
      const zc = (zr[0] + zr[1]) / 2;
      if (g.type === "polygon_swept") {
        /* tilt = 截面随 (z − z_center) 平移斜率 → z 轴剪切；
         * 先绕 z=0 剪切，再补常量平移使截面在 z_center 处居中。 */
        const tx = Number(g.tilt && g.tilt[0]) || 0;
        const ty = Number(g.tilt && g.tilt[1]) || 0;
        if (tx || ty) {
          const m = new THREE.Matrix4();
          m.set(1, 0, tx, 0, 0, 1, ty, 0, 0, 0, 1, 0, 0, 0, 0, 1);
          geo.applyMatrix4(m);
          geo.translate(-tx * hgt / 2, -ty * hgt / 2, -hgt / 2);
        }
      }
      /* polygon_z 不补第二次平移：map 里已按 -hgt/2 居中（z ∈ [-h/2, +h/2]），
       * 再平移一次会让整块下沉 hgt/2，看着孔没穿透平板，而 z_range 是对的。 */
      position.set(cx, cy, zc);
      break;
    }
    default:
      return null;
  }
  geo.computeBoundingBox();
  const bb = geo.boundingBox;
  if (!bb || ![bb.min.x, bb.min.y, bb.min.z,
               bb.max.x, bb.max.y, bb.max.z].every(Number.isFinite)) {
    return null;
  }
  return { geo, position, rotation: structureRotation(g) };
}

// 沿 z 挤出并居中：z ∈ [−hgt/2, +hgt/2]。
function _extrude(shape, hgt, curveSegments) {
  const geo = new THREE.ExtrudeGeometry(shape, { depth: hgt, bevelEnabled: false, curveSegments });
  geo.translate(0, 0, -hgt / 2);
  return geo;
}

export function edgesOf(geo, threshold) {
  if (!geo || !geo.attributes || !geo.attributes.position) return new THREE.BufferGeometry();
  const bb = new THREE.Box3().setFromBufferAttribute(geo.attributes.position);
  const size = new THREE.Vector3();
  bb.getSize(size);
  const m = Math.max(size.x, size.y, size.z) || 1;
  const k = 1 / m;
  const g2 = geo.clone();
  g2.scale(k, k, k);
  const edges = new THREE.EdgesGeometry(g2, threshold == null ? 28 : threshold);
  g2.dispose();
  edges.scale(m, m, m);
  return edges;
}

export function outlineGeometry(g, segments = 48) {
  const v = [];
  const seg = (a, b) => v.push(a[0], a[1], a[2], b[0], b[1], b[2]);
  if (g.type === "cylinder" || g.type === "ellipse_z") {
    const rx = g.type === "cylinder" ? Math.abs(g.radius || 1e-7)
                                     : Math.abs(g.rx || 1e-7);
    const ry = g.type === "cylinder" ? rx : Math.abs(g.ry || 1e-7);
    const h = Math.abs(g.height || 2e-7);
    for (let i = 0; i < 4; i++) {
      const a = (Math.PI / 2) * i;
      const x = Math.cos(a) * rx, y = Math.sin(a) * ry;
      seg([x, y, -h / 2], [x, y, h / 2]);
    }
  } else if (g.type === "ring_z") {
    const ri = Math.abs(g.inner_radius || 0);
    const ro = Math.abs(g.outer_radius || 1e-7);
    const h = Math.abs(g.height || 2e-7);
    for (let i = 0; i < 4; i++) {
      const a = (Math.PI / 2) * i;
      const c = Math.cos(a), s = Math.sin(a);
      seg([c * ro, s * ro, -h / 2], [c * ro, s * ro, h / 2]);
      if (ri > 0) seg([c * ri, s * ri, -h / 2], [c * ri, s * ri, h / 2]);
    }
  } else if (g.type === "sphere") {
    const r = Math.abs(g.radius || 1e-7);
    const N = segments;
    const circles = [
      (t) => [Math.cos(t) * r, Math.sin(t) * r, 0],
      (t) => [Math.cos(t) * r, 0, Math.sin(t) * r],
      (t) => [0, Math.cos(t) * r, Math.sin(t) * r],
    ];
    for (const f of circles) {
      for (let i = 0; i < N; i++) {
        const t1 = (i / N) * Math.PI * 2, t2 = ((i + 1) / N) * Math.PI * 2;
        seg(f(t1), f(t2));
      }
    }
  } else {
    return null;                      /* 棱柱/棱锥/方块：EdgesGeometry 已够 */
  }
  if (!v.length) return null;
  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.Float32BufferAttribute(v, 3));
  return geo;
}

function _pointInPoly(pt, poly) {
  let inside = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const xi = poly[i][0], yi = poly[i][1], xj = poly[j][0], yj = poly[j][1];
    if ((yi > pt[1]) !== (yj > pt[1])
        && pt[0] < (xj - xi) * (pt[1] - yi) / (yj - yi) + xi) inside = !inside;
  }
  return inside;
}

function _mergeGeoms(geos) {
  if (geos.length === 1) return geos[0];
  const flat = geos.map((g) => (g.index ? g.toNonIndexed() : g));
  const pos = [], norm = [], uv = [];
  for (const g of flat) {
    for (const v of g.attributes.position.array) pos.push(v);
    if (g.attributes.normal)
      for (const v of g.attributes.normal.array) norm.push(v);
    if (g.attributes.uv)
      for (const v of g.attributes.uv.array) uv.push(v);
  }
  const out = new THREE.BufferGeometry();
  out.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  if (norm.length) out.setAttribute("normal", new THREE.Float32BufferAttribute(norm, 3));
  if (uv.length) out.setAttribute("uv", new THREE.Float32BufferAttribute(uv, 2));
  return out;
}

function _polygonShape(vertices) {
  const groups = [[]];
  for (const v of (vertices || [])) {
    if (v == null || v[0] == null || v[1] == null
        || !isFinite(Number(v[0])) || !isFinite(Number(v[1]))) {
      groups.push([]);
      continue;
    }
    groups[groups.length - 1].push([Number(v[0]), Number(v[1])]);
  }
  const valid = groups.filter((g) => g.length >= 3);
  if (!valid.length) return null;
  // 包含深度：p 在哪些轮廓内部 → 最近包含者（面积最小）+ 深度
  const area = (g) => Math.abs(g.reduce((a, p, i) => {
    const q = g[(i + 1) % g.length]; return a + (p[0] * q[1] - q[0] * p[1]);
  }, 0)) / 2;
  const depth = new Array(valid.length).fill(0);
  const parent = new Array(valid.length).fill(-1);
  for (let i = 0; i < valid.length; i++) {
    let best = -1, bestArea = Infinity;
    for (let j = 0; j < valid.length; j++) {
      if (j === i) continue;
      if (_pointInPoly(valid[i][0], valid[j])) {
        const a = area(valid[j]);
        if (a < bestArea) { bestArea = a; best = j; }
      }
    }
    if (best >= 0) { depth[i] = depth[best] + 1; parent[i] = best; }
  }
  // SDK 中多环共用全部顶点的包围盒中心，重复闭合点不应改变转轴。
  const { x: cx, y: cy } = polygonCenter(vertices);
  // 实体（偶深度）+ 洞（奇深度挂到其父实体形状）
  const openShapes = new Map();   // valid 索引 → Shape（洞挂靠用）
  const shapes = [];
  for (let i = 0; i < valid.length; i++) {
    const mkPath = () => {
      const pa = new THREE.Path();
      pa.moveTo(valid[i][0][0] - cx, valid[i][0][1] - cy);
      for (let k = 1; k < valid[i].length; k++)
        pa.lineTo(valid[i][k][0] - cx, valid[i][k][1] - cy);
      pa.closePath();
      return pa;
    };
    if (depth[i] % 2 === 0) {
      const sh = new THREE.Shape();
      sh.moveTo(valid[i][0][0] - cx, valid[i][0][1] - cy);
      for (let k = 1; k < valid[i].length; k++)
        sh.lineTo(valid[i][k][0] - cx, valid[i][k][1] - cy);
      sh.closePath();
      openShapes.set(i, sh); shapes.push(sh);
    } else if (parent[i] >= 0) {
      const ps = openShapes.get(parent[i]);
      if (ps) ps.holes.push(mkPath());
    }
  }
  return { shapes, cx, cy };
}

function polygonCenter(vertices) {
  const bounds = new THREE.Box2();
  for (const v of vertices) {
    if (v && Number.isFinite(v[0]) && Number.isFinite(v[1])) {
      bounds.expandByPoint(new THREE.Vector2(v[0], v[1]));
    }
  }
  return bounds.getCenter(new THREE.Vector2());
}
