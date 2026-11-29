"""Glue that runs the real workflow engine inside the browser (Pyodide).

The browser demo uses the SAME leadflow package and the SAME JSON API
(leadflow.web.api.handle) as the server. Only the adapters differ:
  * storage: InMemoryRepository, persisted to localStorage as a JSON snapshot
  * notifier: RecordingNotifier (internal notifications listed in the demo bar)
  * clock: real time plus a demo offset, so reviewers can fast-forward to
    see SLA breaches without waiting
"""
import json
from datetime import timedelta
from urllib.parse import parse_qs

from leadflow import demo_data as d
from leadflow.adapters.notify.memory import RecordingNotifier
from leadflow.adapters.storage.memory import InMemoryRepository
from leadflow.core import RetryPolicy, WorkflowEngine, load_rules, system_clock
from leadflow.core.clock import to_iso
from leadflow.web.api import handle


class DemoClock:
    def __init__(self, offset_minutes=0.0):
        self.offset_minutes = float(offset_minutes)

    def __call__(self):
        return system_clock() + timedelta(minutes=self.offset_minutes)


class Demo:
    def __init__(self, state_json):
        state = json.loads(state_json) if state_json else {}
        self.clock = DemoClock(state.get("offset_minutes", 0))
        self.notifier = RecordingNotifier()
        self.notifier.sent = state.get("notifications", [])
        repo = InMemoryRepository.from_snapshot(state.get("repo"))
        self.engine = WorkflowEngine(repo, self.notifier, load_rules("config/rules.json"), clock=self.clock,
                                     retry_policy=RetryPolicy(attempts=3, base_delay_seconds=0), sleep=lambda s: None)
        self._wrap_notifier()

    def _wrap_notifier(self):
        original = self.notifier.notify
        clock = self.clock

        def notify(kind, enquiry, recipient, details):
            original(kind, enquiry, recipient, details)
            self.notifier.sent[-1]["at"] = to_iso(clock())
            self.notifier.sent[-1]["recipient"] = recipient.get("display_name") or recipient.get("id")
        self.notifier.notify = notify

    def state(self):
        return json.dumps({"offset_minutes": self.clock.offset_minutes,
                           "notifications": self.notifier.sent[-50:],
                           "repo": self.engine.repo.snapshot()})

    def api(self, method, path, query_string, body_json, headers_json):
        body = json.loads(body_json) if body_json else None
        status, payload = handle(self.engine, method, path, parse_qs(query_string or ""), body,
                                 json.loads(headers_json or "{}"))
        return json.dumps({"status": status, "body": payload})

    def advance(self, minutes):
        self.clock.offset_minutes += float(minutes)
        flagged = self.engine.sweep_sla()
        return json.dumps({"now": to_iso(self.clock()), "flagged": [e.id for e in flagged]})

    def info(self):
        return json.dumps({"now": to_iso(self.clock()), "offset_minutes": self.clock.offset_minutes,
                           "notifications": list(reversed(self.notifier.sent[-20:]))})

    def seed(self):
        """Synthetic sample data covering the six scenarios."""
        e = self.engine
        base = self.clock.offset_minutes

        def at(minutes_ago):
            self.clock.offset_minutes = base - minutes_ago

        at(300)
        breach = e.submit(d.SLA_BREACH, source="api").enquiry
        at(190)
        e.submit(d.WAREHOUSING, source="web_form")
        at(400)
        g = e.submit(d.GENERAL, source="web_form").enquiry
        at(100)
        e.start_review(g.id, "Sales Triage (demo)")
        e.record_response(g.id, "Sales Triage (demo)", "email", "Sent intro deck and booked a call (synthetic)")
        at(60)
        r = e.submit(d.REASSIGN, source="web_form").enquiry
        at(45)
        e.reassign(r.id, "freight-desk", "Ops Lead (demo)", "Includes a cross-border leg; freight desk owns it")
        at(10)
        c = e.submit(d.CUSTOMS, source="web_form", idempotency_key="demo-customs").enquiry
        at(8)
        e.submit(d.CUSTOMS, source="web_form", idempotency_key="demo-customs")   # duplicate, blocked
        e.submit(d.MISSING_INFO, source="web_form")                               # rejected, not stored
        self.clock.offset_minutes = base
        e.sweep_sla()
        return json.dumps({"seeded": True, "breach": breach.id, "customs": c.id})
