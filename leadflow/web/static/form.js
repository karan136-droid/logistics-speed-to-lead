// Intake form: posts JSON to the enquiry API with an idempotency key that is
// unique per form fill, so double-clicks or "retry after error" never create
// a second record.
(function () {
  "use strict";
  const form = document.getElementById("enquiry-form");
  const result = document.getElementById("result");
  const submitBtn = document.getElementById("submit-btn");
  let idempotencyKey = newKey();

  function newKey() {
    if (window.crypto && crypto.randomUUID) return crypto.randomUUID();
    return "k-" + Date.now() + "-" + Math.random().toString(16).slice(2);
  }

  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    Object.entries(attrs || {}).forEach(([k, v]) => {
      if (k === "class") node.className = v; else node.setAttribute(k, v);
    });
    (children || []).forEach((c) => node.append(c instanceof Node ? c : document.createTextNode(String(c))));
    return node;
  }

  function clearErrors() {
    form.querySelectorAll(".field-error").forEach((f) => f.classList.remove("field-error"));
    form.querySelectorAll(".error-text").forEach((e) => e.remove());
  }

  function showNotice(kind, title, lines, steps) {
    result.replaceChildren();
    const box = el("div", { class: "notice " + kind, role: kind === "bad" ? "alert" : "status" }, [el("strong", {}, [title])]);
    if (lines && lines.length) box.append(el("ul", {}, lines.map((l) => el("li", {}, [l]))));
    if (steps) {
      const list = el("ul", { class: "steps" });
      Object.entries(steps).forEach(([name, s]) => {
        list.append(el("li", {}, [`${name.replace(/_/g, " ")}: ${s.status}${s.detail ? " (" + s.detail + ")" : ""}`]));
      });
      box.append(el("details", {}, [el("summary", {}, ["Workflow steps"]), list]));
    }
    result.append(box);
    result.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  async function loadServices() {
    try {
      const res = await fetch("/api/config");
      const cfg = await res.json();
      const select = document.getElementById("service_requested");
      cfg.services.forEach((s) => select.append(el("option", { value: s.id }, [s.label])));
    } catch (e) { /* form still works; classification will pick the service */ }
  }

  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    clearErrors();
    const payload = { source: "web_form" };
    new FormData(form).forEach((v, k) => { payload[k] = v; });
    submitBtn.disabled = true;
    submitBtn.textContent = "Sending...";
    try {
      const res = await fetch("/api/enquiries", {
        method: "POST",
        headers: { "Content-Type": "application/json", "Idempotency-Key": idempotencyKey },
        body: JSON.stringify(payload),
      });
      const body = await res.json();
      if (res.status === 201) {
        const e = body.enquiry;
        const warn = body.steps.assigned && body.steps.assigned.status !== "ok";
        showNotice(warn ? "warn" : "ok", `${body.message} Reference: ${e.id}`, [
          `Service: ${e.service_label}`,
          e.owner_name ? `Assigned to: ${e.owner_name}` : "Not yet assigned",
          `Target first response by: ${new Date(e.sla.due_at).toLocaleString()}`,
        ], body.steps);
        form.reset();
        idempotencyKey = newKey();
      } else if (res.status === 200 && body.outcome === "duplicate") {
        showNotice("warn", body.message, ["We already have this enquiry, so nothing new was created."], body.steps);
      } else if (res.status === 422) {
        (body.problems || []).forEach((p) => {
          const wrap = p.field && form.querySelector(`[data-field="${p.field}"]`);
          if (wrap) {
            wrap.classList.add("field-error");
            wrap.append(el("div", { class: "error-text" }, [p.message]));
          }
        });
        showNotice("bad", body.message, (body.problems || []).map((p) => `${p.message} Next: ${p.next_action}`));
      } else {
        showNotice("bad", body.message || "The enquiry was not sent.",
          ["Nothing was confirmed. You can press Send again safely; it will not create a duplicate."]);
      }
    } catch (e) {
      showNotice("bad", "Could not reach the server. Your enquiry was NOT confirmed.",
        ["Check your connection and press Send again. Retrying will not create a duplicate."]);
    } finally {
      submitBtn.disabled = false;
      submitBtn.textContent = "Send enquiry";
    }
  });

  document.getElementById("new-btn").addEventListener("click", () => {
    form.reset(); clearErrors(); result.replaceChildren(); idempotencyKey = newKey();
  });

  loadServices();
})();
