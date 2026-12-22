// The material color is committed once on release. Editing the hue, the
// preview or an invalid hex value must never queue model updates.
import { el } from "../modules/util.js";

function hsv(hex) {
  const [r, g, b] = hex.slice(1).match(/../g).map((s) => parseInt(s, 16) / 255);
  const v = Math.max(r, g, b);
  const d = v - Math.min(r, g, b);
  const h = !d ? 0 : v === r ? (g - b) / d : v === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return [(h + 6) % 6 * 60, v ? d / v : 0, v];
}

function hexColor(h, s, v) {
  const channel = (n) => {
    const k = (n + h / 60) % 6;
    const value = v * (1 - s * Math.max(0, Math.min(k, 4 - k, 1)));
    return Math.round(255 * value).toString(16).padStart(2, "0");
  };
  return "#" + channel(5) + channel(3) + channel(1);
}

let dismiss = null;

export function materialSwatch(name, color, commit) {
  const dot = el("button", "tree-swatch");
  dot.type = "button";
  dot.style.backgroundColor = color;
  dot.title = "Display color for " + name + " · Double-click for Auto";
  dot.setAttribute("aria-label", "Display color for " + name);
  dot.setAttribute("aria-haspopup", "dialog");
  dot.setAttribute("aria-expanded", "false");
  const editable = () => dot.isConnected && !dot.disabled;
  dot.addEventListener("dblclick", (e) => {
    e.stopPropagation();
    dismiss?.();
    if (editable()) commit(null);
  });
  dot.addEventListener("click", (e) => {
    e.stopPropagation();
    const open = dot.getAttribute("aria-expanded") === "true";
    dismiss?.();
    if (!open && editable()) show(dot, name, color, (value) => {
      if (editable()) commit(value);
    });
  });
  return dot;
}

function show(dot, name, color, commit) {
  const pop = el("div", "swatch-pop");
  pop.setAttribute("role", "dialog");
  pop.setAttribute("aria-label", "Display color for " + name);
  dot.setAttribute("aria-expanded", "true");
  const events = new AbortController();
  const close = (restore = false) => {
    events.abort();
    pop.remove();
    dot.setAttribute("aria-expanded", "false");
    dismiss = null;
    if (restore) dot.focus({ preventScroll: true });
  };
  dismiss = close;
  function save(value) {
    close(true);
    commit(value);
  }

  let [h, s, v] = hsv(color);
  const hue = el("canvas", "swatch-hue");
  const sv = el("canvas", "swatch-sv");
  hue.width = sv.width = 156;
  hue.height = 12;
  sv.height = 80;
  const code = el("input", "swatch-code");
  code.setAttribute("aria-label", "Hex color");
  code.title = "Enter a six-digit RGB hex color and press Enter";
  code.spellcheck = false;
  const actions = el("div", "swatch-actions");
  const auto = el("button", "mini", "Auto");
  const apply = el("button", "mini", "Set");
  auto.type = apply.type = "button";
  auto.addEventListener("click", () => save(null));
  apply.addEventListener("click", () => save(hexColor(h, s, v)));
  actions.append(auto, code, apply);
  pop.append(hue, sv, actions);
  document.body.appendChild(pop);

  const draw = () => {
    const bar = hue.getContext("2d");
    const rainbow = bar.createLinearGradient(0, 0, hue.width, 0);
    for (let i = 0; i <= 6; i++) rainbow.addColorStop(i / 6, hexColor(i * 60, 1, 1));
    bar.fillStyle = rainbow;
    bar.fillRect(0, 0, hue.width, hue.height);
    const x = h / 360 * (hue.width - 4);
    bar.fillStyle = "#fff";
    bar.fillRect(x, 0, 4, hue.height);
    bar.strokeStyle = "rgba(0,0,0,.65)";
    bar.strokeRect(x, .5, 4, hue.height - 1);
    const ctx = sv.getContext("2d");
    const sat = ctx.createLinearGradient(0, 0, sv.width, 0);
    sat.addColorStop(0, "white");
    sat.addColorStop(1, hexColor(h, 1, 1));
    const val = ctx.createLinearGradient(0, 0, 0, sv.height);
    val.addColorStop(0, "transparent");
    val.addColorStop(1, "black");
    for (const fill of [sat, val]) {
      ctx.fillStyle = fill;
      ctx.fillRect(0, 0, sv.width, sv.height);
    }
    ctx.beginPath();
    ctx.arc(s * (sv.width - 1), (1 - v) * (sv.height - 1), 4, 0, Math.PI * 2);
    ctx.strokeStyle = "rgba(0,0,0,.6)";
    ctx.lineWidth = 4;
    ctx.stroke();
    ctx.strokeStyle = "white";
    ctx.lineWidth = 2;
    ctx.stroke();
  };

  function valid() {
    const ok = /^#?[0-9a-f]{6}$/i.test(code.value.trim());
    apply.disabled = !ok;
    code.setAttribute("aria-invalid", String(!ok));
    return ok;
  }
  code.addEventListener("input", () => {
    if (!valid()) return;
    [h, s, v] = hsv("#" + code.value.trim().replace(/^#/, ""));
    draw();
  });
  code.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" && valid()) apply.click();
  });
  const drag = (canvas, update) => {
    const clamp = (x) => Math.min(1, Math.max(0, x));
    function move(e) {
      const r = canvas.getBoundingClientRect();
      update(clamp((e.clientX - r.left) / r.width), clamp((e.clientY - r.top) / r.height));
      code.value = hexColor(h, s, v);
      valid();
      draw();
    }
    canvas.addEventListener("pointerdown", (e) => {
      if (e.button || !e.isPrimary) return;
      canvas.setPointerCapture(e.pointerId);
      move(e);
    });
    canvas.addEventListener("pointermove", (e) => {
      if (canvas.hasPointerCapture(e.pointerId)) move(e);
    });
    canvas.addEventListener("pointerup", (e) => {
      if (!canvas.hasPointerCapture(e.pointerId)) return;
      move(e);
      if (canvas === sv) save(code.value);
    });
  };
  drag(hue, (x) => { h = x * 360; });
  drag(sv, (x, y) => { s = x; v = 1 - y; });
  code.value = hexColor(h, s, v);
  draw();
  const r = dot.getBoundingClientRect();
  pop.style.left = Math.max(8, Math.min(r.left - 40, innerWidth - pop.offsetWidth - 8)) + "px";
  pop.style.top = Math.max(8, r.bottom + pop.offsetHeight + 14 <= innerHeight
    ? r.bottom + 6 : r.top - pop.offsetHeight - 6) + "px";
  const { signal } = events;
  const outside = (ev) => {
    if (!pop.contains(ev.target) && !dot.contains(ev.target)) close();
  };
  document.addEventListener("pointerdown", outside, { signal });
  document.addEventListener("focusin", outside, { signal });
  document.addEventListener("keydown", (ev) => { if (ev.key === "Escape") close(true); }, { signal });
  window.addEventListener("resize", () => close(), { signal });
  window.addEventListener("scroll", outside, { signal, capture: true });
  code.focus({ preventScroll: true });
  code.select();
}
