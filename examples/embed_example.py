"""Embedding the workflow core in another Python application.

Shows that the engine is independent of the bundled web UI, SQLite and file
notifier: here we plug in our own repository and notifier in a few lines.

    python examples/embed_example.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from leadflow.adapters.storage.memory import InMemoryRepository  # or your own EnquiryRepository
from leadflow.core import WorkflowEngine, load_rules


class PrintNotifier:
    """Any object with notify(kind, enquiry, recipient, details) works."""

    def notify(self, kind, enquiry, recipient, details):
        print(f"[notify] {kind}: {enquiry.id} -> {recipient['id']}")


rules = load_rules(os.path.join(os.path.dirname(__file__), "..", "config", "rules.json"))
engine = WorkflowEngine(InMemoryRepository(), PrintNotifier(), rules)

result = engine.submit({
    "contact_name": "Sample Contact Z",
    "email": "z@example.test",
    "message": "We need bonded warehouse storage and customs clearance for 40 pallets.",
}, source="api", idempotency_key="crm-lead-0001")

print(result.outcome, result.enquiry.id, result.enquiry.service, result.enquiry.owner_id)
print({k: v["status"] for k, v in result.steps.items()})
print(engine.describe(result.enquiry)["sla"])
