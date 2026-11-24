"""Notifier that records calls in memory; can be told to fail (tests/demos)."""
from ...core.errors import NotificationError


class RecordingNotifier:
    def __init__(self, fail=False):
        self.sent = []
        self.fail = fail

    def notify(self, kind, enquiry, recipient, details):
        if self.fail:
            raise NotificationError("simulated notification outage")
        self.sent.append({"kind": kind, "enquiry_id": enquiry.id, "recipient": recipient, "details": details})
