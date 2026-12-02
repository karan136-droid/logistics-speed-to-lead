"""Optional enquirer acknowledgement (notifications.acknowledge_enquirer)."""
import unittest

from leadflow import demo_data as d
from leadflow.adapters.notify.memory import RecordingNotifier
from leadflow.core import EventType, parse_rules
from tests.helpers import make_engine, raw_rules


def rules_with_ack(on=True):
    data = raw_rules()
    data["notifications"]["acknowledge_enquirer"] = on
    return parse_rules(data)


class AcknowledgementTests(unittest.TestCase):
    def test_off_by_default_in_engine_semantics(self):
        engine, _ = make_engine(rules_obj=rules_with_ack(False))
        r = engine.submit(d.CUSTOMS)
        self.assertEqual(r.steps["enquirer_acknowledged"]["status"], "skipped")
        self.assertNotIn("acknowledgement", [n["kind"] for n in engine.notifier.sent])

    def test_sent_once_and_audited(self):
        engine, _ = make_engine(rules_obj=rules_with_ack(True))
        r = engine.submit(d.CUSTOMS, idempotency_key="k")
        engine.submit(d.CUSTOMS, idempotency_key="k")      # duplicate must not re-send
        acks = [n for n in engine.notifier.sent if n["kind"] == "acknowledgement"]
        self.assertEqual(len(acks), 1)
        self.assertEqual(acks[0]["recipient"]["email"], d.CUSTOMS["email"])
        self.assertEqual(r.steps["enquirer_acknowledged"]["status"], "ok")
        types = [e.type for e in engine.repo.events(r.enquiry.id)]
        self.assertIn(EventType.ENQUIRER_ACKNOWLEDGED, types)

    def test_failure_is_reported_not_hidden(self):
        engine, _ = make_engine(notifier=RecordingNotifier(fail=True), rules_obj=rules_with_ack(True))
        r = engine.submit(d.CUSTOMS)
        self.assertEqual(r.outcome, "created")            # the enquiry itself is safe
        self.assertEqual(r.steps["enquirer_acknowledged"]["status"], "failed")
        types = [e.type for e in engine.repo.events(r.enquiry.id)]
        self.assertIn(EventType.ACKNOWLEDGEMENT_FAILED, types)


if __name__ == "__main__":
    unittest.main()
