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

  // Full-page confirmation that replaces the form, so a successful send can't
  // be missed. It only states what the server actually reported.
  function showConfirmation(kind, heading, intro, rows, steps) {
    result.replaceChildren();
    const panel = el("section", { class: "confirm " + kind, role: "status", tabindex: "-1", id: "confirmation" }, [
      el("div", { class: "confirm-icon", "aria-hidden": "true" }, [kind === "ok" ? "\u2713" : "!"]),
      el("h2", {}, [heading]),
      el("p", { class: "confirm-intro" }, [intro]),
    ]);
    const dl = el("dl", { class: "confirm-facts" });
    rows.filter(Boolean).forEach(([k, v, cls]) => {
      dl.append(el("dt", {}, [k]), el("dd", cls ? { class: cls } : {}, [v]));
    });
    panel.append(dl);
    if (steps) {
      const list = el("ul", { class: "steps" });
      Object.entries(steps).forEach(([name, st]) => {
        list.append(el("li", {}, [`${name.replace(/_/g, " ")}: ${st.status}${st.detail ? " (" + st.detail + ")" : ""}`]));
      });
      panel.append(el("details", {}, [el("summary", {}, ["Technical detail: every workflow step"]), list]));
    }
    const again = el("button", { type: "button", id: "again-btn" }, ["Send another enquiry"]);
    again.addEventListener("click", resetAll);
    panel.append(el("div", { class: "actions-row" }, [again]));
    result.append(panel);
    form.hidden = true;
    window.scrollTo({ top: 0, behavior: "smooth" });
    panel.focus({ preventScroll: true });
  }

  function emailRow(step, email) {
    if (!step || step.status === "skipped") return null;
    if (step.status === "ok") return ["Confirmation email", `Sent to ${email}`];
    return ["Confirmation email", "Not sent. Your enquiry is saved and the team will still reply.", "warn-text"];
  }

  function resetAll() {
    form.reset(); clearErrors(); result.replaceChildren(); form.hidden = false;
    idempotencyKey = newKey();
    document.getElementById("contact_name").focus();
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
    const slow = setTimeout(() => {
      submitBtn.textContent = "Still sending...";
      showNotice("warn", "This is taking longer than usual.",
        ["The server may be waking up after a quiet period, which can take up to a minute. Please keep this page open."]);
    }, 5000);
    try {
      const res = await fetch("/api/enquiries", {
        method: "POST",
        headers: { "Content-Type": "application/json", "Idempotency-Key": idempotencyKey },
        body: JSON.stringify(payload),
      });
      const body = await res.json();
      if (res.status === 201) {
        const e = body.enquiry;
        const assigned = body.steps.assigned && body.steps.assigned.status === "ok";
        showConfirmation("ok", "Thank you, your enquiry has been received",
          "It is saved and has been passed to the right team. Keep your reference in case you need to follow up.", [
            ["Reference", e.id, "ref"],
            ["Service", e.service_label],
            ["Handled by", assigned && e.owner_name ? e.owner_name : "Our sales team (being assigned)"],
            ["Reply expected by", new Date(e.sla.due_at).toLocaleString()],
            emailRow(body.steps.enquirer_acknowledged, e.email),
          ], body.steps);
        idempotencyKey = newKey();
      } else if (res.status === 200 && body.outcome === "duplicate") {
        const e = body.enquiry || {};
        showConfirmation("warn", "We already have this enquiry",
          "You sent the same enquiry a moment ago, so nothing new was created. The team already has it.", [
            e.id ? ["Reference", e.id, "ref"] : null,
            e.owner_name ? ["Handled by", e.owner_name] : null,
          ], body.steps);
      } else if (res.status === 422) {
        result.replaceChildren();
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
      clearTimeout(slow);
      submitBtn.disabled = false;
      submitBtn.textContent = "Send enquiry";
    }
  });

  document.getElementById("new-btn").addEventListener("click", resetAll);

  loadServices();
})();
