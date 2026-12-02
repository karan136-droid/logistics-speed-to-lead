"""The six scenarios required by the brief, run against BOTH the in-memory
reference repository and the SQLite adapter."""
import os
import tempfile
import unittest

from leadflow import demo_data as d
from leadflow.adapters.storage.memory import InMemoryRepository
from leadflow.adapters.storage.sqlite import SQLiteRepository
from leadflow.core import EventType, Status
from tests.helpers import make_engine, payload


class ScenarioMixin:
    def make_repo(self):
        raise NotImplementedError

    def setUp(self):
        self.repo = self.make_repo()
        self.engine, self.clock = make_engine(self.repo)

    # 1 -------------------------------------------------------------------
    def test_1_valid_customs_enquiry_routed_correctly(self):
        r = self.engine.submit(d.CUSTOMS, source="web_form")
        self.assertEqual(r.outcome, "created")
        e = self.repo.get(r.enquiry.id)
        self.assertEqual(e.service, "customs")
        self.assertEqual(e.owner_id, "customs-desk")
        self.assertEqual(e.assignment_rule, "customs-all")
        self.assertEqual(e.status, Status.ASSIGNED)
        self.assertEqual(e.sla_minutes, 60)
        self.assertEqual(e.notification_status, "sent")
        self.assertTrue(all(s["status"] in ("ok", "skipped") for s in r.steps.values()))
        self.assertEqual(r.steps["owner_notified"]["status"], "ok")
        # stored accurately
        self.assertEqual(e.email, d.CUSTOMS["email"])
        self.assertEqual(e.phone, "+15550100001")
        types = [ev.type for ev in self.repo.events(e.id)]
        self.assertEqual(types, [EventType.RECEIVED, EventType.CLASSIFIED, EventType.ASSIGNED, EventType.NOTIFIED])

    # 2 -------------------------------------------------------------------
    def test_2_valid_warehousing_enquiry_routed_correctly(self):
        r = self.engine.submit(d.WAREHOUSING)
        e = self.repo.get(r.enquiry.id)
        self.assertEqual((e.service, e.classification_method), ("warehousing", "keywords"))
        self.assertEqual(e.owner_id, "warehousing-desk")
        self.assertEqual(e.sla_minutes, 240)

    # 3 -------------------------------------------------------------------
    def test_3_missing_information_stops_the_flow(self):
        r = self.engine.submit(d.MISSING_INFO)
        self.assertEqual(r.outcome, "rejected")
        self.assertEqual({p["field"] for p in r.problems}, {"contact_name", "email", "message"})
        self.assertTrue(all(p["next_action"] for p in r.problems))
        self.assertEqual(r.steps["stored"]["status"], "skipped")
        self.assertEqual(self.repo.list(), [])

    # 4 -------------------------------------------------------------------
    def test_4_duplicate_does_not_create_second_record(self):
        first = self.engine.submit(d.CUSTOMS, idempotency_key="form-123")
        self.clock.advance(minutes=2)
        same_key = self.engine.submit(d.CUSTOMS, idempotency_key="form-123")
        self.clock.advance(minutes=2)
        # retyped: different case/spacing/punctuation, no key
        retyped = payload(d.CUSTOMS, message=d.CUSTOMS["message"].upper() + "  ", email=d.CUSTOMS["email"].upper())
        content_dup = self.engine.submit(retyped)
        self.assertEqual(same_key.outcome, "duplicate")
        self.assertEqual(content_dup.outcome, "duplicate")
        self.assertEqual(same_key.enquiry.id, first.enquiry.id)
        self.assertEqual(content_dup.enquiry.id, first.enquiry.id)
        self.assertEqual(len(self.repo.list()), 1)
        self.assertEqual(self.repo.get(first.enquiry.id).duplicate_count, 2)
        dups = [ev for ev in self.repo.events(first.enquiry.id) if ev.type == EventType.DUPLICATE_SUBMISSION]
        self.assertEqual(len(dups), 2)

    def test_4b_same_content_after_window_is_a_new_enquiry(self):
        self.engine.submit(d.CUSTOMS)
        self.clock.advance(hours=73)
        r = self.engine.submit(d.CUSTOMS)
        self.assertEqual(r.outcome, "created")
        self.assertEqual(len(self.repo.list()), 2)

    # 5 -------------------------------------------------------------------
    def test_5_sla_breach_is_flagged(self):
        r = self.engine.submit(d.SLA_BREACH)          # freight, 120 min SLA
        e = r.enquiry
        self.assertEqual((e.service, e.owner_id, e.sla_minutes), ("freight", "freight-air-desk", 120))
        self.clock.advance(minutes=119)
        self.assertEqual(self.engine.sweep_sla(), [])
        self.assertEqual(self.engine.describe(self.repo.get(e.id))["sla"]["state"], "at_risk")
        self.clock.advance(minutes=2)                  # 121 min, past due
        flagged = self.engine.sweep_sla()
        self.assertEqual([x.id for x in flagged], [e.id])
        self.assertEqual(self.engine.sweep_sla(), [])  # flagged once only
        stored = self.repo.get(e.id)
        self.assertEqual(stored.sla_breached_at, "2026-01-05T11:01:00Z")
        view = self.engine.describe(stored)
        self.assertEqual(view["sla"]["state"], "overdue")
        self.assertTrue(view["next_action"].startswith("OVERDUE"))
        self.assertEqual([x["id"] for x in self.engine.list_view("overdue")], [e.id])
        # late response: completed, time-to-first-response measured, still marked breached
        self.clock.advance(minutes=9)
        self.engine.record_response(e.id, "Desk Analyst", "email", "Quote sent")
        done = self.engine.describe(self.repo.get(e.id))
        self.assertEqual(done["response_minutes"], 130.0)
        self.assertEqual(done["sla"]["state"], "breached")
        self.assertEqual(self.engine.list_view("overdue"), [])
        self.assertEqual([x["id"] for x in self.engine.list_view("completed")], [e.id])

    def test_5b_response_within_sla_is_met(self):
        e = self.engine.submit(d.CUSTOMS).enquiry
        self.clock.advance(minutes=5)
        self.engine.start_review(e.id, "Desk Analyst")
        self.clock.advance(minutes=20)
        done = self.engine.record_response(e.id, "Desk Analyst", "phone")
        self.assertEqual(done.response_minutes, 25.0)
        self.assertIsNone(done.sla_breached_at)
        self.assertEqual(self.engine.describe(done)["sla"]["state"], "met")

    # 6 -------------------------------------------------------------------
    def test_6_manual_reassignment_is_audited(self):
        e = self.engine.submit(d.REASSIGN).enquiry
        self.assertEqual(e.owner_id, "transport-desk")
        self.engine.start_review(e.id, "Transport Analyst")
        self.clock.advance(minutes=15)
        updated = self.engine.reassign(e.id, "freight-desk", "Ops Lead", "Cross-border leg; freight desk owns it")
        self.assertEqual(updated.owner_id, "freight-desk")
        self.assertEqual(updated.status, Status.ASSIGNED)   # new owner has not reviewed yet
        self.assertEqual(updated.assignment_rule, "manual")
        ev = [x for x in self.repo.events(e.id) if x.type == EventType.REASSIGNED]
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0].actor, "Ops Lead")
        self.assertEqual(ev[0].at, "2026-01-05T09:15:00Z")
        self.assertEqual(ev[0].details["from_owner"], "transport-desk")
        self.assertEqual(ev[0].details["to_owner"], "freight-desk")
        self.assertEqual(ev[0].details["previous_status"], "in_review")
        self.assertIn("Cross-border", ev[0].details["reason"])
        # SLA clock is NOT reset by reassignment
        self.assertEqual(updated.sla_due_at, e.sla_due_at)

    def test_6b_reassignment_input_is_validated(self):
        from leadflow.core import ActionValidationError, InvalidTransitionError
        e = self.engine.submit(d.REASSIGN).enquiry
        with self.assertRaises(ActionValidationError):
            self.engine.reassign(e.id, "freight-desk", "", "reason")
        with self.assertRaises(ActionValidationError):
            self.engine.reassign(e.id, "freight-desk", "Ops", "")
        with self.assertRaises(ActionValidationError):
            self.engine.reassign(e.id, "former-owner", "Ops", "inactive owner")
        with self.assertRaises(ActionValidationError):
            self.engine.reassign(e.id, "nobody", "Ops", "unknown owner")
        self.engine.record_response(e.id, "Ops", "email")
        with self.assertRaises(InvalidTransitionError):
            self.engine.reassign(e.id, "freight-desk", "Ops", "too late")
        self.assertEqual(len([x for x in self.repo.events(e.id) if x.type == EventType.REASSIGNED]), 0)

    def test_operational_views(self):
        a = self.engine.submit(d.CUSTOMS).enquiry
        b = self.engine.submit(d.WAREHOUSING).enquiry
        self.engine.record_response(b.id, "Ops", "email")
        self.clock.advance(minutes=61)    # customs (60 min) now overdue
        counts = self.engine.counts()
        self.assertEqual(counts, {"new": 0, "assigned": 1, "overdue": 1, "completed": 1, "all": 2})
        self.assertEqual([x["id"] for x in self.engine.list_view("overdue")], [a.id])


class InMemoryScenarios(ScenarioMixin, unittest.TestCase):
    def make_repo(self):
        return InMemoryRepository()


class SQLiteScenarios(ScenarioMixin, unittest.TestCase):
    def make_repo(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        return SQLiteRepository(os.path.join(self.tmp.name, "test.db"))


if __name__ == "__main__":
    unittest.main()
