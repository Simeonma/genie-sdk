import { $ } from "./util.js";
import { Scene3D } from "../views/scene3d.js";
import { cfg, displayCfg, scene, selection, setScene, toast } from "./state.js";
// 只在完整初始化后发布场景，避免编辑和布局访问半初始化的渲染器。
export function initScene() {
  let view;
  try {
    if (!window.THREE) throw new Error("The 3D library did not load.");
    view = new Scene3D("three-container");
    view.init();
    setScene(view);
  } catch (error) {
    setScene(null);
    console.error("3D preview failed to start", error);
    for (const renderer of [view?.axesRenderer, view?.renderer]) {
      try { renderer?.dispose(); } catch (cleanup) { console.warn(cleanup); }
    }
    const tip = document.createElement("div");
    tip.className = "scene-fatal";
    tip.setAttribute("role", "status");
    const title = document.createElement("strong");
    title.textContent = "3D preview unavailable";
    const reason = document.createElement("span");
    reason.textContent = error?.message || String(error);
    const help = document.createElement("span");
    help.textContent = "You can still edit the model, run simulations and view results.";
    tip.append(title, reason, help);
    $("scene-tools").classList.add("hidden");
    $("three-container").replaceChildren(tip);
    return;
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
    if (secPanel) secPanel.classList.toggle("hidden", !on);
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
    const position = secPos.value + "%";
    secPos.setAttribute("aria-valuetext", position);
    secPanel.querySelector("output").value = position;
  });

  /* 结构着色：实体 → 实体+棱线 → 纯线框（三态循环） */
  const wireBtn = $("btn-wire");
  const WIRE_LABEL = { solid: "Solid", edges: "Solid with edges", wire: "Wireframe" };
  const syncWireBtn = () => {
    if (!wireBtn) return;
    const mode = scene.wireMode;
    const on = mode !== "solid";
    wireBtn.classList.toggle("active", on);
    wireBtn.setAttribute("aria-pressed", String(on));
    wireBtn.setAttribute("data-mode", mode);
    wireBtn.title = "Structure shading: " + WIRE_LABEL[mode] + " (click to cycle)";
    wireBtn.setAttribute("aria-label", "Structure shading: " + WIRE_LABEL[mode]);
    /* G38：纯线框下没有面，剖面盖板无处可填 → 自动收掉剖面并禁用按钮 */
    if (secBtn) {
      const blocked = mode === "wire";
      if (blocked && scene.showClip) {
        scene.setSection(false);
        toast("Section cut is off in wireframe view.", "warn");
      }
      secBtn.disabled = blocked;
      secBtn.classList.toggle("is-disabled", blocked);
      secBtn.title = blocked ? "Section cut (unavailable in wire mode)" : "Section cut";
      if (blocked) syncSecPanel();
    }
  };
  if (wireBtn) wireBtn.addEventListener("click", () => {
    if (wireBtn.disabled) return;
    const seq = ["edges", "wire", "solid"];
    scene.setWireframeMode(seq[(seq.indexOf(scene.wireMode) + 1) % seq.length]);
    syncWireBtn();
  });
  /* btn-shot：3D 画布导出 PNG（对称批接线）。 */
  const shotBtn = $("btn-shot");
  if (shotBtn) shotBtn.addEventListener("click", () => {
    const cv = document.querySelector("#three-container canvas");
    if (!cv || !cv.width || !cv.height) { toast("The scene is not ready to export.", "warn"); return; }
    try {
      // WebGL can clear the drawing buffer after presenting a frame.
      scene.markDirty();
      scene.render();
      const a = document.createElement("a");
      a.download = "genie_3d_" + new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-") + ".png";
      a.href = cv.toDataURL("image/png");
      a.click();
      toast("Scene PNG exported.", "ok");
    } catch (e) {
      toast("Could not export the scene. " + e.message, "err");
    }
  });

  syncWireBtn();
  requestAnimationFrame(animate);
}

export function highlightSelection() {
  if (!scene) return;
  const { kind, i } = selection;
  if (i != null && ["geometry", "source", "monitor", "port", "materials"].includes(kind)) {
    scene.highlightSelection(kind, i);
  } else {
    scene.clearHighlight();
  }
}

export function updateScene() {
  if (!scene) return;
  try {
    scene.updateScene(displayCfg || cfg || { domain: {}, mesh: {} });
    highlightSelection();
  } catch { /* 渲染失败不拦主流程 */ }
}

// 渲染循环（每帧一拍；场景自己按脏标决定要不要重画）。
function animate() {
  scene.render();
  requestAnimationFrame(animate);
}
