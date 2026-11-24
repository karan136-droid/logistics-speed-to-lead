"""Unit tests for the pure rule modules: config, validation, classification,
routing and SLA."""
import unittest
from datetime import timedelta

from leadflow.core import ConfigError, Enquiry, Status, parse_rules
from leadflow.core.classification import classify
from leadflow.core.clock import to_iso
from leadflow.core.routing import assign
from leadflow.core import sla
from leadflow.core.validation import validate_and_normalise
from tests.helpers import T0, raw_rules, rules


class ConfigTests(unittest.TestCase):
    def test_shipped_config_is_valid(self):
        r = rules()
        self.assertEqual(r.sla_minutes_for("customs"), 60)
        self.assertEqual(r.default_owner, "sales-triage")

    def _bad(self, mutate, fragment):
        data = raw_rules()
        mutate(data)
        with self.assertRaises(ConfigError) as ctx:
            parse_rules(data)
        self.assertIn(fragment, str(ctx.exception))

    def test_rule_pointing_to_unknown_owner_is_rejected(self):
        self._bad(lambda d: d["routing_rules"][0].update(assign_to="nobody"), "not a configured owner")

    def test_unknown_condition_is_rejected(self):
        self._bad(lambda d: d["routing_rules"][0]["when"].update(colour="red"), "unknown condition")

    def test_unknown_service_in_rule_is_rejected(self):
        self._bad(lambda d: d["routing_rules"][0]["when"].update(service="space"), "unknown service")

    def test_non_positive_sla_is_rejected(self):
        self._bad(lambda d: d["services"][0].update(sla_minutes=0), "positive number")

    def test_missing_fallback_service_is_rejected(self):
        self._bad(lambda d: d.update(fallback_service="nope"), "fallback_service")

    def test_inactive_default_owner_is_rejected(self):
        self._bad(lambda d: d.update(default_owner="former-owner"), "must be active")

    def test_duplicate_owner_ids_rejected(self):
        self._bad(lambda d: d["owners"].append(dict(d["owners"][0])), "duplicate id")


class ValidationTests(unittest.TestCase):
    def setUp(self):
        self.rules = rules()

    def test_valid_payload_is_normalised(self):
        clean, problems = validate_and_normalise({
            "contact_name": "  Sample   Person ", "email": " Person@Example.TEST ",
            "phone": "+44 (0) 20-7946 0000", "message": "Need   pallet storage\r\n\r\n\r\nfor 3 months please",
            "service_requested": "Warehousing",
        }, self.rules)
        self.assertEqual(problems, [])
        self.assertEqual(clean["contact_name"], "Sample Person")
        self.assertEqual(clean["email"], "person@example.test")
        self.assertEqual(clean["phone"], "+4402079460000")
        self.assertEqual(clean["message"], "Need pallet storage\n\nfor 3 months please")
        self.assertEqual(clean["service_requested"], "warehousing")

    def test_missing_and_invalid_fields_each_have_next_action(self):
        clean, problems = validate_and_normalise({"email": "nope", "message": "hi"}, self.rules)
        by_field = {p["field"]: p for p in problems}
        self.assertEqual(set(by_field), {"contact_name", "email", "message"})
        self.assertEqual(by_field["contact_name"]["code"], "missing")
        self.assertEqual(by_field["email"]["code"], "invalid")
        self.assertEqual(by_field["message"]["code"], "too_short")
        for p in problems:
            self.assertTrue(p["next_action"])

    def test_whitespace_only_counts_as_missing(self):
        _, problems = validate_and_normalise({"contact_name": "   ", "email": "a@b.test",
                                              "message": "x" * 30}, self.rules)
        self.assertEqual([p["field"] for p in problems], ["contact_name"])

    def test_bad_phone_unknown_service_and_wrong_types(self):
        _, problems = validate_and_normalise({
            "contact_name": "A", "email": "a@b.test", "message": "x" * 30,
            "phone": "12", "service_requested": "rockets", "company": ["list"],
        }, self.rules)
        codes = {(p["field"], p["code"]) for p in problems}
        self.assertIn(("phone", "invalid"), codes)
        self.assertIn(("service_requested", "invalid"), codes)
        self.assertIn(("company", "invalid_type"), codes)

    def test_not_sure_service_is_dropped_for_auto_classification(self):
        clean, problems = validate_and_normalise({"contact_name": "A", "email": "a@b.test",
                                                  "message": "x" * 30, "service_requested": "not_sure"},
                                                 self.rules)
        self.assertEqual(problems, [])
        self.assertNotIn("service_requested", clean)

    def test_too_long_field(self):
        _, problems = validate_and_normalise({"contact_name": "A" * 500, "email": "a@b.test",
                                              "message": "x" * 30}, self.rules)
        self.assertEqual(problems[0]["code"], "too_long")

    def test_non_object_payload(self):
        _, problems = validate_and_normalise(["not", "a", "dict"], self.rules)
        self.assertEqual(problems[0]["code"], "invalid_payload")


class ClassificationTests(unittest.TestCase):
    def setUp(self):
        self.rules = rules()

    def test_form_selection_wins_over_keywords(self):
        c = classify({"service_requested": "warehousing", "message": "customs duty question"}, self.rules)
        self.assertEqual((c.service, c.method), ("warehousing", "form_selection"))

    def test_keywords_pick_the_service_with_most_hits(self):
        c = classify({"subject": "Customs", "message": "clearance and duty for one container"}, self.rules)
        self.assertEqual((c.service, c.method), ("customs", "keywords"))
        self.assertIn("duty", c.detail)

    def test_keywords_respect_word_boundaries(self):
        # "dutyfree" and "storages" must not match "duty" / "storage"
        c = classify({"message": "Our brand dutyfree storages"}, self.rules)
        self.assertEqual(c.method, "fallback")

    def test_fallback_when_nothing_matches(self):
        c = classify({"message": "Hello, can we talk next week?"}, self.rules)
        self.assertEqual((c.service, c.method), ("general", "fallback"))


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.rules = rules()

    def test_first_matching_rule_wins(self):
        a = assign({"message": "air cargo to the airport"}, "freight", self.rules)
        self.assertEqual((a.owner_id, a.rule_id), ("freight-air-desk", "freight-air"))
        a = assign({"message": "sea freight"}, "freight", self.rules)
        self.assertEqual((a.owner_id, a.rule_id), ("freight-desk", "freight-other"))

    def test_inactive_owner_is_skipped(self):
        data = raw_rules()
        data["owners"][0]["active"] = False   # customs-desk off duty
        r = parse_rules(data)
        a = assign({"message": "customs"}, "customs", r)
        self.assertEqual(a.owner_id, "sales-triage")
        self.assertEqual(a.rule_id, "default_owner")
        self.assertEqual(a.skipped, ("customs-all",))

    def test_origin_and_destination_conditions(self):
        data = raw_rules()
        data["routing_rules"].insert(0, {"id": "port-a", "when": {"service": "customs", "origin_contains": ["port a"]},
                                         "assign_to": "customs-desk-backup"})
        r = parse_rules(data)
        self.assertEqual(assign({"origin": "Port A"}, "customs", r).owner_id, "customs-desk-backup")
        self.assertEqual(assign({"origin": "Port Z"}, "customs", r).owner_id, "customs-desk")


class SlaTests(unittest.TestCase):
    def _enq(self, minutes=60, **kw):
        received = to_iso(T0)
        e = Enquiry(id="ENQ-X", received_at=received, source="api", fingerprint="f", contact_name="A",
                    email="a@b.test", message="m", status=Status.ASSIGNED, sla_minutes=minutes,
                    sla_due_at=sla.due_at(received, minutes))
        for k, v in kw.items():
            setattr(e, k, v)
        return e

    def test_due_at(self):
        self.assertEqual(sla.due_at("2026-01-05T09:00:00Z", 60), "2026-01-05T10:00:00Z")

    def test_states_over_time(self):
        e = self._enq(60)
        self.assertEqual(sla.sla_state(e, T0 + timedelta(minutes=10), 0.75), sla.ON_TRACK)
        self.assertEqual(sla.sla_state(e, T0 + timedelta(minutes=45), 0.75), sla.AT_RISK)
        self.assertEqual(sla.sla_state(e, T0 + timedelta(minutes=60), 0.75), sla.AT_RISK)  # exactly due: not late
        self.assertEqual(sla.sla_state(e, T0 + timedelta(minutes=60, seconds=1), 0.75), sla.OVERDUE)

    def test_met_and_breached(self):
        met = self._enq(60, status=Status.RESPONDED, first_response_at=to_iso(T0 + timedelta(minutes=60)),
                        response_minutes=60.0)
        late = self._enq(60, status=Status.RESPONDED, first_response_at=to_iso(T0 + timedelta(minutes=61)),
                         response_minutes=61.0)
        later = T0 + timedelta(days=3)
        self.assertEqual(sla.sla_state(met, later, 0.75), sla.MET)
        self.assertEqual(sla.sla_state(late, later, 0.75), sla.BREACHED)
        self.assertTrue(sla.sla_summary(late, later, 0.75)["is_breach"])
        self.assertEqual(sla.sla_summary(late, later, 0.75)["elapsed_minutes"], 61.0)


if __name__ == "__main__":
    unittest.main()
