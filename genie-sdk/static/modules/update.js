import { get } from "../core/bus.js";
import { modal, btn } from "../core/modal.js";
import { scriptNeedsSave } from "./app.js";
import { toast } from "./state.js";

// The replacement host reuses this port, but its session has a new epoch.
async function reconnect([epoch, since], progress) {
  for (let i = 0; i < 180; i++) {
    await new Promise((resolve) => setTimeout(resolve, 1000));
    try {
      const next = await get("/events?since=" + since);
      if (next?.epoch && next.epoch !== epoch) {
        location.reload();
        return;
      }
    } catch { /* The port is closed during installation. */ }
  }
  progress.textContent = "Studio hasn’t reconnected. Reopen Studio and refresh this tab.";
}

export function initUpdate(button, install) {
  let release;

  function retry(reason) {
    release = null;
    button.hidden = false;
    button.classList.remove("available");
    button.textContent = "Retry update check";
    button.title = reason;
  }

  async function check(manual = false) {
    button.disabled = true;
    button.textContent = "Checking…";
    try {
      release = await get("/update");
      button.hidden = !release.supported;
      if (release.notice) toast(release.notice);
      if (release.unavailable) return retry("Could not reach the release service.");
      if (button.hidden) return;
      const { current, latest } = release;
      button.classList.toggle("available", !!latest);
      button.textContent = latest ? "Update to " + latest : "Check for updates";
      button.title = "Genie SDK " + current + (latest ? " installed" : " is up to date");
      if (manual && !latest) toast(button.title, "ok");
    } catch (error) {
      retry(error.message);
      if (manual) toast("Could not check for updates. " + error.message, "err");
    } finally {
      button.disabled = false;
    }
  }

  button.addEventListener("click", () => {
    if (!release?.latest) return check(true);
    if (scriptNeedsSave()) {
      toast("Save your Python script before updating.", "warn");
      return;
    }
    const { current, latest, native } = release;
    let pending = false;
    const dialog = modal("Update Genie SDK", { canClose: () => !pending });
    dialog.body.setAttribute("role", "status");
    dialog.body.textContent = "Update from " + current + " to " + latest
      + "? Studio will save your project and restart. Python session variables will be cleared.";
    const confirm = btn("Update and restart", true, async () => {
      pending = true;
      confirm.disabled = true;
      dialog.acts.hidden = true;
      dialog.root.querySelector(".dlg-x").hidden = true;
      dialog.body.textContent = "Downloading and verifying Genie SDK " + latest + "…";
      const cursor = await install(latest, dialog.body);
      if (!cursor) {
        dialog.close();
        check();
        return;
      }
      dialog.body.textContent = "Installing Genie SDK " + latest + " and restarting Studio…";
      if (!native) reconnect(cursor, dialog.body);
    });
    dialog.acts.append(btn("Not now", false, dialog.close), confirm);
  });
  check();
}
