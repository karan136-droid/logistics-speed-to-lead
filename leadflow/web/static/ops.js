// Operations dashboard: queues (new / assigned / overdue / completed), detail
// panel with SLA and audit history, and the internal actions (start review,
// record response, reassign, retry notification). All text is inserted with
// textContent, never innerHTML, because enquiry content is untrusted input.
(function () {
  "use strict";
  const state = { view: "assigned", selected: null, config: null, owners: [] };
  const $ = (id) => document.getElementById(id);
  const actorInput = $("actor");
  actorInput.value = localStorage.getItem("ops-actor") || "";
  actorInput.addEventListener("change", () => localStorage.setItem("ops-actor", actorInput.value.trim()));

  const LABELS = {
    new: "New", assigned: "Assigned", in_review: "In review", responded: "Completed",
    on_track: "On track", at_risk: "At risk", overdue: "Overdue", met: "SLA met", breached: "SLA breached",
  };

  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    Object.entries(attrs || {}).forEach(([k, v]) => {
      if (v === undefined || v === null || v === false) return;
      if (k === "class") node.className = v; else node.setAttribute(k, v);
    });
    (children || []).forEach((c) => { if (c !== null && c !== undefined) node.append(c instanceof Node ? c : document.createTextNode(String(c))); });
    return node;
  }
  const fmt = (iso) => (iso ? new Date(iso).toLocaleString() : "");
  function minutes(m) {
    if (m === null || m === undefined) return "";
    const a = Math.abs(m);
    const s = a >= 60 ? `${Math.floor(a / 60)}h ${Math.round(a % 60)}m` : `${Math.round(a)}m`;
    return s;
  }

  function toast(text, bad) {
    const t = $("toast");
    t.textContent = text;
    t.className = "toast" + (bad ? " bad" : "");
    clearTimeout(toast._t);
    toast._t = setTimeout(() => t.classList.add("hidden"), 4000);
  }

  function token() { return sessionStorage.getItem("ops-token") || ""; }

  async function api(method, path, body) {
    const headers = { "Content-Type": "application/json" };
    if (token()) headers.Authorization = "Bearer " + token();
    const res = await fetch(path, { method, headers, body: body ? JSON.stringify(body) : undefined });
    if (res.status === 401) {
      askForToken();
      throw new Error("Operations API token required.");
    }
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.message || `Request failed (${res.status})`);
    return data;
  }

  function askForToken() {
    const d = $("detail");
    const input = el("input", { type: "password", id: "token-input", placeholder: "Operations API token" });
    const btn = el("button", { type: "button" }, ["Save token"]);
    btn.addEventListener("click", () => { sessionStorage.setItem("ops-token", input.value.trim()); load(); });
    d.replaceChildren(el("h2", {}, ["Sign in"]), el("p", { class: "muted" }, ["This server requires the OPS_API_TOKEN."]), input,
      el("div", { class: "actions-row" }, [btn]));
  }

  async function load() {
    try {
      if (!state.config) {
        state.config = await api("GET", "/api/config");
        state.owners = state.config.owners.filter((o) => o.active);
      }
      const data = await api("GET", "/api/enquiries?view=" + encodeURIComponent(state.view));
      Object.entries(data.counts).forEach(([k, v]) => {
        const c = document.querySelector(`[data-count="${k}"]`);
        if (c) c.textContent = v;
      });
      renderList(data.items);
      $("last-updated").textContent = "Updated " + new Date().toLocaleTimeString();
      if (state.selected) await openDetail(state.selected, true);
    } catch (e) { toast(e.message, true); }
  }

  function renderList(items) {
    const list = $("list");
    list.replaceChildren();
    if (!items.length) {
      list.append(el("div", { class: "empty" }, [`No ${state.view === "all" ? "" : state.view + " "}enquiries.`]));
      return;
    }
    items.forEach((e) => {
      const row = el("button", { class: "row" + (e.id === state.selected ? " selected" : ""), type: "button", "data-id": e.id }, [
        el("span", { class: "title" }, [`${e.contact_name}${e.company ? " · " + e.company : ""}`]),
        el("span", {}, [el("span", { class: "badge " + e.sla.state }, [LABELS[e.sla.state]])]),
        el("span", { class: "meta" }, [
          `${e.id} · ${e.service_label} · ${LABELS[e.status]} · ${e.owner_name || "Unassigned"} · received ${fmt(e.received_at)}`,
        ]),
      ]);
      row.addEventListener("click", () => openDetail(e.id));
      list.append(row);
    });
  }

  async function openDetail(id, quiet) {
    state.selected = id;
    document.querySelectorAll(".row").forEach((r) => r.classList.toggle("selected", r.dataset.id === id));
    try {
      const { enquiry: e, history } = await api("GET", "/api/enquiries/" + encodeURIComponent(id));
      renderDetail(e, history);
      if (!quiet && window.matchMedia("(max-width: 860px)").matches) $("detail").scrollIntoView({ behavior: "smooth" });
    } catch (err) { toast(err.message, true); }
  }

  function kv(pairs) {
    const dl = el("dl", { class: "kv" });
    pairs.forEach(([k, v]) => { if (v !== null && v !== undefined && v !== "") dl.append(el("dt", {}, [k]), el("dd", {}, [v])); });
    return dl;
  }

  function slaText(e) {
    const s = e.sla;
    if (s.state === "met" || s.state === "breached") return `${LABELS[s.state]}: first response after ${minutes(e.response_minutes)} (target ${minutes(s.sla_minutes)})`;
    if (s.state === "overdue") return `Overdue by ${minutes(s.minutes_remaining)} (target ${minutes(s.sla_minutes)})`;
    return `${minutes(s.minutes_remaining)} left of ${minutes(s.sla_minutes)} (${LABELS[s.state]})`;
  }

  function actor() {
    const a = actorInput.value.trim();
    if (!a) { actorInput.focus(); toast("Enter your name first so the change is audited.", true); return null; }
    localStorage.setItem("ops-actor", a);
    return a;
  }

  async function act(path, body, okText) {
    const a = actor();
    if (!a) return;
    try {
      await api("POST", path, Object.assign({ actor: a }, body));
      toast(okText);
      await load();
    } catch (err) { toast(err.message, true); }
  }

  function renderDetail(e, history) {
    const d = $("detail");
    const overdue = e.sla.state === "overdue";
    const parts = [
      el("h2", {}, [`${e.id}`]),
      el("div", {}, [
        el("span", { class: "badge status" }, [LABELS[e.status]]), " ",
        el("span", { class: "badge " + e.sla.state }, [LABELS[e.sla.state]]), " ",
        e.notification_status === "failed" ? el("span", { class: "badge failed" }, ["Notification failed"]) : null,
      ]),
      el("div", { class: "next-action" + (overdue ? " overdue" : "") }, ["Next action: " + e.next_action]),
      kv([
        ["Contact", e.contact_name], ["Email", e.email], ["Phone", e.phone], ["Company", e.company],
        ["Route", [e.origin, e.destination].filter(Boolean).join(" → ")],
        ["Service", `${e.service_label} (${e.classification_method.replace("_", " ")}: ${e.classification_detail})`],
        ["Owner", e.owner_name ? `${e.owner_name} (rule: ${e.assignment_rule})` : "Unassigned"],
        ["Received", fmt(e.received_at)], ["Respond by", fmt(e.sla.due_at)], ["SLA", slaText(e)],
        ["First response", e.first_response_at ? `${fmt(e.first_response_at)} via ${e.response_channel}` : null],
        ["Response note", e.response_note],
        ["Duplicates blocked", e.duplicate_count || null], ["Source", e.source], ["Config version", e.config_version],
      ]),
      el("h3", {}, ["Message"]),
      el("div", { class: "message-box" }, [(e.subject ? e.subject + "\n\n" : "") + e.message]),
    ];

    if (e.status !== "responded") {
      const forms = el("div", {});
      if (e.status === "assigned") {
        const b = el("button", { type: "button" }, ["Start review"]);
        b.addEventListener("click", () => act(`/api/enquiries/${e.id}/review`, {}, "Review started."));
        forms.append(el("div", { class: "actions-row" }, [b]));
      }
      if (e.notification_status === "failed") {
        const b = el("button", { type: "button", class: "secondary" }, ["Retry owner notification"]);
        b.addEventListener("click", () => act(`/api/enquiries/${e.id}/retry-notification`, {}, "Notification retried."));
        forms.append(el("div", { class: "actions-row" }, [b]));
      }
      if (e.status !== "new") {
        const channel = el("select", { id: "resp-channel" }, ["email", "phone", "meeting", "other"].map((c) => el("option", { value: c }, [c])));
        const note = el("textarea", { id: "resp-note", placeholder: "What was said or sent (internal note)", maxlength: "2000" });
        const b = el("button", { type: "button" }, ["Record first response"]);
        b.addEventListener("click", () => act(`/api/enquiries/${e.id}/response`, { channel: channel.value, note: note.value }, "Response recorded."));
        forms.append(el("div", { class: "action-form" }, [
          el("strong", {}, ["Record first response"]),
          el("label", { for: "resp-channel" }, ["Channel"]), channel,
          el("label", { for: "resp-note" }, ["Note"]), note, el("div", {}, [b]),
        ]));
      }
      const owner = el("select", { id: "re-owner" }, state.owners.filter((o) => o.id !== e.owner_id).map((o) => el("option", { value: o.id }, [o.display_name])));
      const reason = el("input", { id: "re-reason", placeholder: "Why is it moving?", maxlength: "500" });
      const rb = el("button", { type: "button", class: "secondary" }, [e.status === "new" ? "Assign" : "Reassign"]);
      rb.addEventListener("click", () => act(`/api/enquiries/${e.id}/reassign`, { owner_id: owner.value, reason: reason.value }, "Owner changed and audited."));
      forms.append(el("div", { class: "action-form" }, [
        el("strong", {}, [e.status === "new" ? "Assign owner" : "Reassign"]),
        el("label", { for: "re-owner" }, ["New owner"]), owner,
        el("label", { for: "re-reason" }, ["Reason (required)"]), reason, el("div", {}, [rb]),
      ]));
      parts.push(forms);
    }

    const tl = el("ul", { class: "timeline" });
    history.forEach((h) => {
      const details = Object.entries(h.details || {}).filter(([, v]) => v !== null && v !== "" && !(Array.isArray(v) && !v.length))
        .map(([k, v]) => `${k}=${Array.isArray(v) ? v.join(",") : v}`).join("  ");
      tl.append(el("li", {}, [
        el("div", {}, [el("strong", {}, [h.type.replace(/_/g, " ")]), ` by ${h.actor}`]),
        el("div", { class: "when" }, [fmt(h.at)]),
        details ? el("code", {}, [details]) : null,
      ]));
    });
    parts.push(el("h3", {}, ["Audit history"]), tl);
    d.replaceChildren(...parts);
  }

  document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => {
    state.view = t.dataset.view;
    document.querySelectorAll(".tab").forEach((x) => x.setAttribute("aria-selected", String(x === t)));
    load();
  }));
  $("refresh-btn").addEventListener("click", load);
  $("sweep-btn").addEventListener("click", async () => {
    try {
      const r = await api("POST", "/api/sla/sweep");
      toast(r.flagged.length ? `Flagged ${r.flagged.length} new SLA breach(es).` : "No new SLA breaches.");
      load();
    } catch (e) { toast(e.message, true); }
  });
  setInterval(load, 30000);
  load();
})();
