"use strict";

  const _realFetch = window.fetch.bind(window);
  window.fetch = function (input, init) {
    let url;
    try {
      url = (typeof input === "string") ? input : (input && input.url) || String(input);
      const u = new URL(url, location.href);
      if (u.origin === location.origin && u.pathname.indexOf("/api/") === 0) {
        return Promise.resolve(new Response(
          JSON.stringify({ detail: "v1 connector severed" }),
          { status: 404, headers: { "Content-Type": "application/json" } }));
      }
    } catch (e) { /* 解析失败照常放行 */ }
    return _realFetch(input, init);
  };

  async function request(path, opts) {
    const r = await _realFetch(path, opts);
    let body = null;
    try { body = await r.json(); } catch (e) { body = null; }
    if (!r.ok) {
      throw new Error((body && (body.detail || body.error)) || ("HTTP " + r.status));
    }
    return body;
  }
  const get = (p) => request(p, { method: "GET" });
  const post = (p, body) => request(p, {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {}) });

  // A completion may be delivered before the POST carrying its id returns.
  // Keep early events only while a local request is waiting for that id.
  const pending = new Set();
  function finishExec(events, reset) {
    for (const req of pending) {
      if (reset) {
        pending.delete(req);
        req.done({ ok: false, err: "Studio restarted. Check the current document." });
      } else if (req.id == null) {
        req.early.push(...events);
      } else {
        const event = events.find((e) => e.id === req.id);
        if (event) {
          pending.delete(req);
          req.done(event);
        }
      }
    }
  }

  async function exec(code, opts = {}) {
    const req = opts.onDone && { done: opts.onDone, early: [] };
    if (req) pending.add(req);
    try {
      const r = await post("/exec", {
        code: String(code == null ? "" : code),
        fresh: !!opts.fresh,
        echo: opts.echo !== false,
        if_current: opts.ifCurrent,
      });
      if (req && r?.id != null && pending.has(req)) {
        req.id = r.id;
        const early = req.early.find((e) => e.id === req.id);
        if (early) { pending.delete(req); req.done(early); }
        req.early = null;
      }
      return r;
    } finally {
      if (req && req.id == null) pending.delete(req);
      window.dispatchEvent(new CustomEvent("genie-exec-settled"));
    }
  }

  function forgetExec(id) {
    for (const req of pending) if (req.id === id) pending.delete(req);
  }

  export { exec, finishExec, forgetExec, get, post };
