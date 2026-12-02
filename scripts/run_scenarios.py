#!/usr/bin/env python3
"""Run the six required scenarios end to end through the HTTP API and write
an evidence report.

    python scripts/run_scenarios.py                 # prints report, writes docs/test-evidence.md
    python scripts/run_scenarios.py --out other.md

It starts the real server in-process on a free port, backed by a fresh
temporary SQLite database and the shipped config/rules.json. A controllable
clock is injected so the SLA-breach scenario runs instantly instead of
waiting two hours. Every scenario asserts its expected outcome; the script
exits non-zero if any check fails.
"""
import argparse
import json
import os
import sqlite3
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from leadflow import demo_data as d  # noqa: E402
from leadflow.adapters.notify.outbox import OutboxFileNotifier  # noqa: E402
from leadflow.adapters.storage.sqlite import SQLiteRepository  # noqa: E402
from leadflow.core import FixedClock, RetryPolicy, WorkflowEngine, load_rules  # noqa: E402
from leadflow.web.server import make_handler  # noqa: E402


class Runner:
    def __init__(self, workdir):
        self.clock = FixedClock(datetime(2026, 1, 5, 9, 0, 0, tzinfo=timezone.utc))
        self.db_path = os.path.join(workdir, "evidence.db")
        self.repo = SQLiteRepository(self.db_path)
        self.outbox_path = os.path.join(workdir, "outbox.jsonl")
        self.engine = WorkflowEngine(self.repo, OutboxFileNotifier(self.outbox_path, self.clock),
                                     load_rules(os.path.join(ROOT, "config", "rules.json")), clock=self.clock,
                                     retry_policy=RetryPolicy(attempts=3, base_delay_seconds=0.01))
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.engine))
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.sections, self.failures = [], 0

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()

    def call(self, method, path, body=None, headers=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(req) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def db_count(self, sql, params=()):
        conn = sqlite3.connect(self.db_path)
        try:
            return conn.execute(sql, params).fetchone()[0]
        finally:
            conn.close()

    # -------------------------------------------------------------- reporting
    def scenario(self, title):
        self.current = {"title": title, "lines": [], "checks": []}
        self.sections.append(self.current)

    def log(self, text):
        self.current["lines"].append(text)

    def show(self, label, method, path, status, body, keep=None):
        if keep:
            body = {k: body[k] for k in keep if k in body}
        self.log(f"**{label}**: `{method} {path}` -> HTTP {status}\n\n```json\n{json.dumps(body, indent=2)}\n```")

    def check(self, description, condition):
        self.current["checks"].append((description, bool(condition)))
        if not condition:
            self.failures += 1

    # ------------------------------------------------------------- scenarios
    def run(self):
        self.s1_customs()
        self.s2_warehousing()
        self.s3_missing()
        self.s4_duplicate()
        self.s5_sla_breach()
        self.s6_reassign()
        self.extra_retry()
        return self.failures == 0

    @staticmethod
    def brief(e):
        keys = ["id", "status", "service", "classification_method", "classification_detail", "owner_id",
                "owner_name", "assignment_rule", "sla_minutes", "received_at", "notification_status",
                "duplicate_count", "first_response_at", "response_minutes", "sla_breached_at", "next_action"]
        out = {k: e.get(k) for k in keys}
        out["sla"] = {k: e["sla"][k] for k in ("state", "due_at", "elapsed_minutes", "minutes_remaining")}
        return out

    def s1_customs(self):
        self.scenario("1. Valid customs enquiry routed correctly")
        s, body = self.call("POST", "/api/enquiries", dict(d.CUSTOMS, source="web_form"), {"Idempotency-Key": "s1"})
        self.show("Submit", "POST", "/api/enquiries", s, {"outcome": body.get("outcome"), "steps": body.get("steps"),
                                                          "enquiry": self.brief(body["enquiry"])})
        e = body["enquiry"]
        self.check("HTTP 201 created", s == 201)
        self.check("classified as customs", e["service"] == "customs")
        self.check("assigned to customs-desk by rule customs-all", (e["owner_id"], e["assignment_rule"]) == ("customs-desk", "customs-all"))
        self.check("60-minute SLA from config, due 10:00Z", e["sla"]["due_at"] == "2026-01-05T10:00:00Z")
        self.check("no workflow step failed (each is ok or explicitly skipped)",
                   all(v["status"] in ("ok", "skipped") for v in body["steps"].values()))
        self.check("exactly one row stored", self.db_count("SELECT COUNT(*) FROM enquiries WHERE id=?", (e["id"],)) == 1)
        self.s1_id = e["id"]

    def s2_warehousing(self):
        self.scenario("2. Valid warehousing enquiry routed correctly")
        self.clock.advance(minutes=1)
        s, body = self.call("POST", "/api/enquiries", d.WAREHOUSING)
        e = body["enquiry"]
        self.show("Submit (no service selected, so keywords decide)", "POST", "/api/enquiries", s,
                  {"outcome": body.get("outcome"), "enquiry": self.brief(e)})
        self.check("HTTP 201 created", s == 201)
        self.check("classified as warehousing from keywords", (e["service"], e["classification_method"]) == ("warehousing", "keywords"))
        self.check("assigned to warehousing-desk", e["owner_id"] == "warehousing-desk")
        self.check("240-minute SLA from config", e["sla_minutes"] == 240)

    def s3_missing(self):
        self.scenario("3. Enquiry with missing / invalid information")
        before = self.db_count("SELECT COUNT(*) FROM enquiries")
        s, body = self.call("POST", "/api/enquiries", d.MISSING_INFO)
        self.log(f"Payload sent:\n\n```json\n{json.dumps(d.MISSING_INFO, indent=2)}\n```")
        self.show("Submit", "POST", "/api/enquiries", s, body)
        self.check("HTTP 422 rejected", s == 422 and body["outcome"] == "rejected")
        self.check("names the three problem fields", {p["field"] for p in body["problems"]} == {"contact_name", "email", "message"})
        self.check("every problem has a next action", all(p["next_action"] for p in body["problems"]))
        self.check("nothing was stored", self.db_count("SELECT COUNT(*) FROM enquiries") == before)

    def s4_duplicate(self):
        self.scenario("4. Duplicate enquiry does not create a second record")
        before = self.db_count("SELECT COUNT(*) FROM enquiries")
        self.clock.advance(minutes=1)
        s1, b1 = self.call("POST", "/api/enquiries", d.CUSTOMS, {"Idempotency-Key": "s1"})
        self.show("Resubmit with the same idempotency key (double-click / browser retry)", "POST", "/api/enquiries",
                  s1, {"outcome": b1["outcome"], "message": b1["message"], "steps": b1["steps"]})
        retyped = dict(d.CUSTOMS, email=d.CUSTOMS["email"].upper(), message="  " + d.CUSTOMS["message"].upper() + "!!")
        s2, b2 = self.call("POST", "/api/enquiries", retyped)
        self.show("Resubmit retyped (upper case, extra spaces/punctuation, no key)", "POST", "/api/enquiries",
                  s2, {"outcome": b2["outcome"], "message": b2["message"]})
        self.check("both return HTTP 200 duplicate", (s1, b1["outcome"], s2, b2["outcome"]) == (200, "duplicate", 200, "duplicate"))
        self.check("both point to the original enquiry", b1["enquiry"]["id"] == b2["enquiry"]["id"] == self.s1_id)
        self.check("no new rows in enquiries table", self.db_count("SELECT COUNT(*) FROM enquiries") == before)
        self.check("duplicate attempts are counted and audited",
                   self.db_count("SELECT COUNT(*) FROM events WHERE enquiry_id=? AND type='duplicate_submission'", (self.s1_id,)) == 2)

    def s5_sla_breach(self):
        self.scenario("5. Enquiry that breaches the response-time SLA")
        s, body = self.call("POST", "/api/enquiries", d.SLA_BREACH)
        e = body["enquiry"]
        self.log(f"Submitted at {e['received_at']}: service `{e['service']}`, owner `{e['owner_id']}`, "
                 f"SLA {e['sla_minutes']} min, due {e['sla']['due_at']}.")
        self.clock.advance(minutes=119)
        _, sweep1 = self.call("POST", "/api/sla/sweep")
        _, at119 = self.call("GET", f"/api/enquiries/{e['id']}")
        self.log(f"Clock +119 min: SLA sweep flagged {sweep1['flagged']} (earlier scenarios' enquiries with shorter SLAs, "
                 f"not this one); this enquiry's SLA state is `{at119['enquiry']['sla']['state']}`.")
        self.check("not flagged before due time (state at_risk at 119 of 120 min)",
                   e["id"] not in sweep1["flagged"] and at119["enquiry"]["sla"]["state"] == "at_risk")
        self.clock.advance(minutes=2)
        _, sweep2 = self.call("POST", "/api/sla/sweep")
        s, overdue = self.call("GET", "/api/enquiries?view=overdue")
        self.log(f"Clock +121 min: sweep flagged {sweep2['flagged']}.")
        item = next(i for i in overdue["items"] if i["id"] == e["id"])
        self.show("Overdue queue", "GET", "/api/enquiries?view=overdue", s,
                  {"counts": overdue["counts"], "item": self.brief(item)})
        _, sweep3 = self.call("POST", "/api/sla/sweep")
        self.check("flagged once when overdue", e["id"] in sweep2["flagged"] and e["id"] not in sweep3["flagged"])
        self.check("appears in the overdue view with OVERDUE next action",
                   item["sla"]["state"] == "overdue" and item["next_action"].startswith("OVERDUE"))
        self.clock.advance(minutes=9)
        s, resp = self.call("POST", f"/api/enquiries/{e['id']}/response",
                            {"actor": "Air Freight Analyst", "channel": "email", "note": "Quote sent (synthetic)"})
        r = resp["enquiry"]
        self.show("Late first response recorded at +130 min", "POST", f"/api/enquiries/{e['id']}/response", s,
                  {"enquiry": self.brief(r)})
        self.check("time to first response measured as 130.0 min", r["response_minutes"] == 130.0)
        self.check("completed but marked SLA breached", r["status"] == "responded" and r["sla"]["state"] == "breached")
        with open(self.outbox_path, encoding="utf-8") as fh:
            escalations = [json.loads(line) for line in fh if json.loads(line)["kind"] == "sla_breached"
                           and json.loads(line)["enquiry_id"] == e["id"]]
        if escalations:
            self.log("Internal escalation written to the notification outbox:\n\n```\n" + escalations[0]["text"] + "\n```")
        self.check("one sla_breached audit event and one internal escalation to the owner",
                   self.db_count("SELECT COUNT(*) FROM events WHERE enquiry_id=? AND type='sla_breached'", (e["id"],)) == 1
                   and len(escalations) == 1)

    def s6_reassign(self):
        self.scenario("6. Manually reassigned enquiry with the change recorded")
        s, body = self.call("POST", "/api/enquiries", d.REASSIGN)
        e = body["enquiry"]
        self.log(f"Auto-assigned to `{e['owner_id']}` by rule `{e['assignment_rule']}`.")
        self.call("POST", f"/api/enquiries/{e['id']}/review", {"actor": "Transport Analyst"})
        self.clock.advance(minutes=15)
        s_bad, bad = self.call("POST", f"/api/enquiries/{e['id']}/reassign", {"actor": "Ops Lead", "owner_id": "freight-desk"})
        self.show("Reassign without a reason is refused", "POST", f"/api/enquiries/{e['id']}/reassign", s_bad, bad)
        s, body = self.call("POST", f"/api/enquiries/{e['id']}/reassign",
                            {"actor": "Ops Lead", "owner_id": "freight-desk",
                             "reason": "Includes a cross-border leg; freight desk owns it"})
        _, detail = self.call("GET", f"/api/enquiries/{e['id']}")
        hist = [h for h in detail["history"] if h["type"] == "reassigned"]
        self.show("Reassign", "POST", f"/api/enquiries/{e['id']}/reassign", s, {"enquiry": self.brief(body["enquiry"])})
        self.log("Audit entry:\n\n```json\n" + json.dumps(hist, indent=2) + "\n```")
        self.check("refused without reason (HTTP 422)", s_bad == 422)
        self.check("owner changed to freight-desk", body["enquiry"]["owner_id"] == "freight-desk")
        self.check("audit records who, when, from, to, why",
                   len(hist) == 1 and hist[0]["actor"] == "Ops Lead" and hist[0]["at"] == self.engine.clock().isoformat().replace("+00:00", "Z")
                   and hist[0]["details"]["from_owner"] == "transport-desk" and hist[0]["details"]["to_owner"] == "freight-desk"
                   and "cross-border" in hist[0]["details"]["reason"])
        self.check("SLA due time unchanged by reassignment", body["enquiry"]["sla"]["due_at"] == e["sla"]["due_at"])

    def extra_retry(self):
        self.scenario("Extra: failed write is retried without creating a duplicate")
        from leadflow.adapters.storage.fault_injection import FaultInjectingRepository
        flaky = FaultInjectingRepository(self.repo, failures=1, mode="after")
        self.engine.repo = flaky
        before = self.db_count("SELECT COUNT(*) FROM enquiries")
        s, body = self.call("POST", "/api/enquiries", d.GENERAL, {"Idempotency-Key": "retry-1"})
        self.log("The first write is committed and then reported as failed (lost acknowledgement); "
                 f"the engine retried. Repository write attempts: {flaky.attempts}.")
        self.show("Submit", "POST", "/api/enquiries", s, {"outcome": body["outcome"], "steps": body["steps"]})
        flaky.fail_next(0, permanent=True)
        s2, b2 = self.call("POST", "/api/enquiries", dict(d.GENERAL, message=d.GENERAL["message"] + " Second, different enquiry."))
        self.show("Storage down for every attempt", "POST", "/api/enquiries", s2, b2)
        self.engine.repo = self.repo
        self.check("first submission created exactly one record despite the failure",
                   s == 201 and self.db_count("SELECT COUNT(*) FROM enquiries") == before + 1)
        self.check("permanent outage reported honestly as HTTP 503 not saved", s2 == 503 and "NOT saved" in b2["message"])
        self.check("nothing half-stored after the outage", self.db_count("SELECT COUNT(*) FROM enquiries") == before + 1)

    def report(self):
        total = sum(len(s["checks"]) for s in self.sections)
        passed = total - self.failures
        out = ["# Scenario test evidence", "",
               "Generated by `python scripts/run_scenarios.py` against the real HTTP API, a fresh SQLite database and "
               "the shipped `config/rules.json`. The clock is controlled so the SLA scenario runs instantly. "
               "All data is synthetic.", "",
               f"**Result: {passed}/{total} checks passed.**", "",
               "| Scenario | Checks | Result |", "|---|---|---|"]
        for s in self.sections:
            ok = all(c[1] for c in s["checks"])
            out.append(f"| {s['title']} | {sum(c[1] for c in s['checks'])}/{len(s['checks'])} | {'PASS' if ok else 'FAIL'} |")
        for s in self.sections:
            out += ["", f"## {s['title']}", ""]
            out += [f"- [{'x' if ok else ' '}] {desc}" for desc, ok in s["checks"]]
            out.append("")
            out += [line + "\n" for line in s["lines"]]
        return "\n".join(out) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default=os.path.join(ROOT, "docs", "test-evidence.md"))
    args = parser.parse_args()
    import logging
    logging.disable(logging.CRITICAL)   # the expected simulated failures would otherwise clutter output
    with tempfile.TemporaryDirectory() as tmp:
        runner = Runner(tmp)
        try:
            ok = runner.run()
        finally:
            runner.close()
        report = runner.report()
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write(report)
    for s in runner.sections:
        status = "PASS" if all(c[1] for c in s["checks"]) else "FAIL"
        print(f"{status}  {s['title']}")
        for desc, c in s["checks"]:
            print(f"      [{'x' if c else ' '}] {desc}")
    print(f"\nEvidence written to {os.path.relpath(args.out, ROOT)}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
