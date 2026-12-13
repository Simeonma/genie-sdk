import { $ } from "./util.js";
import { Scene2D } from "../views/scene2d.js";
import { Scene3D } from "../views/scene3d.js";
import { cfg, displayCfg, scene, setScene } from "./state.js";
// modules/scene.js — 3D 场景（WebGL→2D 降级 + 显示工具钮 + 渲染循环）。ES module：依赖经 import。
export function initScene() {
  try {
    setScene(new Scene3D("three-container"));
    scene.init();
  } catch (e1) {
    console.warn("WebGL 不可用，降级 Canvas 2D 等距投影:", e1);
    if (scene && scene.renderer && scene.renderer.domElement
        && scene.renderer.domElement.parentNode)
      scene.renderer.domElement.parentNode.removeChild(scene.renderer.domElement);
    try { if (scene && scene.renderer && scene.renderer.dispose) scene.renderer.dispose(); }
    catch { /* 清场尽力而为 */ }
    setScene(null);
    try {
      setScene(new Scene2D("three-container"));
      scene.init();
    } catch (e2) {
      console.error("Scene2D init failed:", e2);
      const tip = document.createElement("div");
      tip.className = "scene-fatal";
      tip.textContent = "3D/2D 预览均初始化失败。页面其余功能不受影响。错误: "
        + (e2 && e2.message ? e2.message : e2);
      $("three-container").appendChild(tip);
      return;
    }
  }
  $("btn-fitcam").addEventListener("click", () => scene.resetCamera());
  const rulerBtn = $("btn-ruler");
  if (rulerBtn) rulerBtn.addEventListener("click", (e) => {
    scene.setRulers(!scene.showRulers);
    e.currentTarget.classList.toggle("active", scene.showRulers);
    e.currentTarget.setAttribute("aria-pressed", String(scene.showRulers));
  });
  const xrayBtn = $("btn-xray");
  if (xrayBtn) xrayBtn.addEventListener("click", (e) => {
    scene.setXray(!scene.showXray);
    e.currentTarget.classList.toggle("active", scene.showXray);
    e.currentTarget.setAttribute("aria-pressed", String(scene.showXray));
  });
  const projBtn = $("btn-proj");
  if (projBtn) projBtn.addEventListener("click", (e) => {
    const next = scene.projection === "persp" ? "ortho" : "persp";
    scene.setProjection(next);
    const on = scene.projection === "persp";
    e.currentTarget.classList.toggle("active", on);
    e.currentTarget.setAttribute("aria-pressed", String(on));
  });
  /* 剖面切片：开启时浮出轴 + 位置控制板 */
  const secBtn = $("btn-sec");
  const secPanel = $("sec-panel");
  const secPos = $("sec-pos");
  const syncSecPanel = () => {
    const on = !!scene.showClip;
    if (secBtn) {
      secBtn.classList.toggle("active", on);
      secBtn.setAttribute("aria-pressed", String(on));
    }
    if (secPanel) {
      if (on && secBtn) secPanel.style.top = (secBtn.offsetTop || 0) + "px";
      secPanel.classList.toggle("hidden", !on);
    }
  };
  if (secBtn) secBtn.addEventListener("click", (e) => {
    if (e.currentTarget.disabled) return;
    scene.setSection(!scene.showClip);
    syncSecPanel();
  });
  if (secPanel) {
    secPanel.querySelectorAll(".sec-ax").forEach((b) => {
      b.addEventListener("click", () => {
        scene.setClipAxis(b.dataset.axis);
        secPanel.querySelectorAll(".sec-ax").forEach((o) => {
          const on = o === b;
          o.classList.toggle("is-on", on);
          o.setAttribute("aria-pressed", String(on));
        });
      });
    });
  }
  if (secPos) secPos.addEventListener("input", () => {
    scene.setClipPos(Number(secPos.value) / 100);
  });

  /* 结构着色：实体 → 实体+棱线 → 纯线框（三态循环） */
  const wireBtn = $("btn-wire");
  const WIRE_LABEL = { solid: "实体", edges: "实体 + 线框", wire: "纯线框" };
  const syncWireBtn = () => {
    if (!wireBtn) return;
    const mode = scene.wireMode || "edges";
    const on = mode !== "solid";
    wireBtn.classList.toggle("active", on);
    wireBtn.setAttribute("aria-pressed", String(on));
    wireBtn.setAttribute("data-mode", mode);
    wireBtn.title = "Structure shading: " + WIRE_LABEL[mode] + " (click to cycle)";
    wireBtn.setAttribute("aria-label", "Structure shading: " + WIRE_LABEL[mode]);
    /* G38：纯线框下没有面，剖面盖板无处可填 → 自动收掉剖面并禁用按钮 */
    const wireOnly = mode === "wire";
    if (secBtn && !secBtn.dataset.capOff) {
      const blocked = wireOnly && !!scene.setSection;
      if (blocked && scene.showClip) {
        scene.setSection(false);
        if (typeof toast === "function") {
          toast("纯线框模式下已关闭剖面（没有面可截）", "warn");
        }
      }
      secBtn.disabled = !!blocked;
      secBtn.classList.toggle("is-disabled", !!blocked);
      secBtn.title = blocked ? "Section cut (unavailable in wire mode)" : "Section cut";
      if (blocked) syncSecPanel();
    }
  };
  if (wireBtn) wireBtn.addEventListener("click", () => {
    if (wireBtn.disabled) return;
    const seq = (wireBtn.dataset.seq || "edges,wire,solid").split(",");
    const cur = scene.wireMode || "edges";
    const next = seq[(seq.indexOf(cur) + 1) % seq.length] || "edges";
    scene.setWireframeMode(next);
    syncWireBtn();
  });
  /* btn-shot：3D 画布导出 PNG（对称批接线）。 */
  const shotBtn = $("btn-shot");
  if (shotBtn) shotBtn.addEventListener("click", () => {
    const cv = document.querySelector("#three-container canvas");
    if (!cv) { toast("无 3D 画布", "warn"); return; }
    const a = document.createElement("a");
    a.download = "genie_3d_" + new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-") + ".png";
    a.href = cv.toDataURL("image/png");
    a.click();
    toast("已导出 3D 截图", "ok");
  });

  const cap = scene.capabilities || {};
  const gate = (id, ok, why) => {
    const b = $(id);
    if (!b || ok) return;
    b.disabled = true;
    b.classList.add("is-disabled");
    b.dataset.capOff = "1";
    if (why) b.title = b.title + "（" + why + "）";
  };
  const no3D = "2D 降级不可用";
  gate("btn-xray", cap.xray !== false, no3D);
  gate("btn-ruler", cap.rulers !== false, no3D);
  gate("btn-proj", cap.projection !== false, no3D);
  gate("btn-sec", cap.section !== false, no3D);
  if (cap.wireModes && cap.wireModes.indexOf("wire") < 0 && wireBtn) {
    /* 2D 只有实体/线框两态：循环序列砍掉纯线框 */
    wireBtn.dataset.seq = "edges,solid";
  }
  syncWireBtn();
}

export function updateScene() {
  if (!scene) return;
  try { scene.updateScene(displayCfg || cfg || { domain: {}, mesh: {} }); } catch { /* 渲染失败不拦主流程 */ }
}

// 渲染循环（每帧一拍；场景自己按脏标决定要不要重画）。
export function animate() {
  if (scene) {
    scene.render();
  }
  requestAnimationFrame(animate);
}
