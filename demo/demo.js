// In-browser demo runtime.
// Loads Pyodide (CPython compiled to WebAssembly), installs the real leadflow
// package into its virtual filesystem, and answers the pages' fetch("/api/...")
// calls with leadflow.web.api.handle(), the same function the Python server
// uses. State is kept in this browser's localStorage only.
(function () {
  "use strict";
  // Self-hosted copy (added by scripts/build_site.py --pyodide) is preferred;
  // the public CDN is the fallback.
  const CDN = "https://cdn.jsdelivr.net/pyodide/v0.27.2/full/";
  let PYODIDE = CDN;
  const STORE = "leadflow-demo-state-v1";
  const realFetch = window.fetch.bind(window);
  let demo = null;

  // ---------- UI: banner + loading overlay ----------
  const bar = document.createElement("div");
  bar.className = "demo-bar";
  bar.innerHTML =
    '<div class="demo-row">' +
    '<strong>Live demo</strong><span class="demo-muted">The real Python workflow runs in your browser. Data stays on this device.</span>' +
    '<span class="demo-clock" id="demo-clock">Starting...</span></div>' +
    '<div class="demo-row demo-actions">' +
    '<button type="button" data-adv="30">Clock +30 min</button>' +
    '<button type="button" data-adv="120">Clock +2 h</button>' +
    '<button type="button" id="demo-seed">Load sample data</button>' +
    '<button type="button" id="demo-notes">Internal notifications</button>' +
    '<button type="button" id="demo-reset" class="demo-danger">Reset demo</button></div>' +
    '<div id="demo-panel" class="demo-panel" hidden></div>';
  const overlay = document.createElement("div");
  overlay.className = "demo-overlay";
  overlay.innerHTML = '<div class="demo-card"><div class="demo-spinner"></div><strong>Loading the workflow engine</strong>' +
    '<span>Downloads Python for the browser once (about 10 MB), then it is cached.</span></div>';
  document.addEventListener("DOMContentLoaded", () => {
    document.body.prepend(bar);
    document.body.append(overlay);
  });

  function setClock(info) {
    const el = document.getElementById("demo-clock");
    if (!el) return;
    const off = info.offset_minutes || 0;
    el.textContent = "Demo clock: " + new Date(info.now).toLocaleString() +
      (off ? `  (+${off >= 60 ? (off / 60).toFixed(1) + " h" : off + " min"} ahead)` : "");
  }

  // ---------- engine boot ----------
  const ready = (async () => {
    try {
      const local = new URL("pyodide/", location.href).href;
      if ((await realFetch(local + "pyodide.js", { method: "HEAD" })).ok) PYODIDE = local;
    } catch (e) { /* use CDN */ }
    await new Promise((res) => {
      const s = document.createElement("script");
      s.src = PYODIDE + "pyodide.js";
      s.onload = res;
      s.onerror = () => res();
      document.head.append(s);
    });
    if (!window.loadPyodide) throw new Error("Could not load Python runtime (check your connection).");
    const py = await window.loadPyodide({ indexURL: PYODIDE });
    const bundle = await (await realFetch("bundle.json", { cache: "no-cache" })).json();
    for (const [path, text] of Object.entries(bundle)) {
      const dir = path.split("/").slice(0, -1).join("/");
      if (dir) py.FS.mkdirTree("/app/" + dir);
      py.FS.writeFile("/app/" + path, text);
    }
    py.runPython("import os, sys; os.chdir('/app'); sys.path.insert(0, '/app'); sys.path.insert(0, '/app/demo')");
    py.globals.set("STATE", localStorage.getItem(STORE) || "");
    demo = py.runPython("from demo_engine import Demo\nDemo(STATE)");
    overlay.remove();
    setClock(JSON.parse(demo.info()));
    return demo;
  })().catch((err) => {
    overlay.querySelector(".demo-card").innerHTML = "<strong>Demo could not start</strong><span></span>";
    overlay.querySelector("span").textContent = String(err.message || err);
    throw err;
  });

  function save() { localStorage.setItem(STORE, demo.state()); }

  // ---------- fetch interception ----------
  window.fetch = async function (input, init) {
    const url = new URL(typeof input === "string" ? input : input.url, location.href);
    const i = url.pathname.indexOf("/api/");
    if (i === -1) return realFetch(input, init);
    await ready;
    const method = ((init && init.method) || "GET").toUpperCase();
    const path = url.pathname.slice(i).replace(/\/$/, "");
    const headers = {};
    new Headers((init && init.headers) || {}).forEach((v, k) => { headers[k] = v; });
    const out = JSON.parse(demo.api(method, path, url.search.slice(1), (init && init.body) || "", JSON.stringify(headers)));
    if (method !== "GET") save();
    return new Response(JSON.stringify(out.body), { status: out.status, headers: { "Content-Type": "application/json" } });
  };

  // ---------- demo controls ----------
  function refreshPage() {
    const r = document.getElementById("refresh-btn");
    if (r) r.click();
  }
  async function showNotes() {
    const panel = document.getElementById("demo-panel");
    const info = JSON.parse((await ready).info());
    panel.replaceChildren();
    const h = document.createElement("strong");
    h.textContent = "Internal notifications (newest first). Sent to owners only, never to customers.";
    panel.append(h);
    if (!info.notifications.length) {
      const p = document.createElement("div"); p.textContent = "None yet."; panel.append(p);
    }
    info.notifications.forEach((n) => {
      const row = document.createElement("div");
      row.textContent = `${new Date(n.at).toLocaleString()}  ${n.kind.replace("_", " ")} → ${n.recipient}  (${n.enquiry_id})`;
      panel.append(row);
    });
  }
  document.addEventListener("click", async (ev) => {
    const t = ev.target;
    if (!(t instanceof HTMLElement) || !t.closest(".demo-bar")) return;
    const d = await ready;
    if (t.dataset.adv) {
      const r = JSON.parse(d.advance(Number(t.dataset.adv)));
      save(); setClock(JSON.parse(d.info())); refreshPage();
      if (r.flagged.length) flash(`SLA breach flagged: ${r.flagged.join(", ")}`);
    } else if (t.id === "demo-seed") {
      d.seed(); save(); refreshPage(); flash("Sample data loaded. Open Operations to see it.");
    } else if (t.id === "demo-reset") {
      localStorage.removeItem(STORE); location.reload();
    } else if (t.id === "demo-notes") {
      const panel = document.getElementById("demo-panel");
      panel.hidden = !panel.hidden;
      if (!panel.hidden) showNotes();
    }
  });
  function flash(text) {
    const el = document.getElementById("toast");
    if (el) { el.textContent = text; el.className = "toast"; setTimeout(() => el.classList.add("hidden"), 4000); return; }
    const c = document.getElementById("demo-clock"); if (c) c.title = text;
    alertless(text);
  }
  function alertless(text) {
    const n = document.createElement("div"); n.className = "toast"; n.textContent = text;
    document.body.append(n); setTimeout(() => n.remove(), 4000);
  }
})();
