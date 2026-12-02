// Live-mode shim for the static site: sends the pages' fetch("/api/...")
// calls to the real deployed server (window.LEADFLOW_LIVE.apiBase), so every
// submission is stored in the real storage (Google Sheet) and real emails go
// out. Written by scripts/build_site.py when deploy/site.json has an api_base.
(function () {
  "use strict";
  const cfg = window.LEADFLOW_LIVE || {};
  const base = String(cfg.apiBase || "").replace(/\/$/, "");
  const realFetch = window.fetch.bind(window);

  window.fetch = function (input, init) {
    const url = new URL(typeof input === "string" ? input : input.url, location.href);
    const i = url.pathname.indexOf("/api/");
    if (i === -1 || url.origin !== location.origin) return realFetch(input, init);
    return realFetch(base + url.pathname.slice(i) + url.search, Object.assign({ mode: "cors" }, init || {}));
  };

  function link(href, text) {
    const a = document.createElement("a");
    a.href = href; a.textContent = text; a.target = "_blank"; a.rel = "noopener";
    return a;
  }

  document.addEventListener("DOMContentLoaded", () => {
    const bar = document.createElement("div");
    bar.className = "demo-bar";
    const row = document.createElement("div");
    row.className = "demo-row";
    const title = document.createElement("strong");
    title.textContent = "Live system";
    const text = document.createElement("span");
    text.className = "demo-muted";
    text.textContent = "Submissions are saved to the shared Google Sheet and trigger real emails.";
    const status = document.createElement("span");
    status.className = "demo-clock";
    status.textContent = "Connecting to server...";
    row.append(title, text);
    if (cfg.sheetUrl) row.append(link(cfg.sheetUrl, "Open the Google Sheet"));
    if (cfg.sandboxUrl) {
      const a = document.createElement("a"); a.href = cfg.sandboxUrl; a.textContent = "Offline sandbox (time travel)";
      row.append(a);
    }
    row.append(status);
    bar.append(row);
    document.body.prepend(bar);

    // Free hosting sleeps when idle; ping early so it is awake by the time
    // the form is sent, and tell the user honestly while it wakes.
    const started = Date.now();
    const slow = setTimeout(() => { status.textContent = "Waking the server up (can take up to a minute)..."; }, 3000);
    (function ping(attempt) {
      realFetch(base + "/api/health", { mode: "cors", cache: "no-store" })
        .then((r) => {
          if (!r.ok) throw new Error("HTTP " + r.status);
          clearTimeout(slow);
          status.textContent = `Server connected (${((Date.now() - started) / 1000).toFixed(1)} s)`;
        })
        .catch(() => {
          if (attempt < 6) return setTimeout(() => ping(attempt + 1), 5000);
          clearTimeout(slow);
          status.textContent = "Server unreachable right now. Submissions will show an error, nothing is lost silently.";
        });
    })(0);
  });
})();
