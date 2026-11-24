"""Writes internal notifications to a local JSON-lines outbox file.

This is the default, zero-dependency notifier: it proves the notification
step without sending anything outside the machine. Swap it for the webhook
notifier (or an email/Slack adapter) via NOTIFIER=... in the environment.
"""
import json
import logging
import os
import threading

from ...core.clock import system_clock, to_iso
from ...core.errors import NotificationError
from ._message import build_message

log = logging.getLogger("leadflow.notify")


class OutboxFileNotifier:
    def __init__(self, path, clock=system_clock):
        self.path = path
        self.clock = clock
        self._lock = threading.Lock()
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)

    def notify(self, kind, enquiry, recipient, details):
        record = {
            "at": to_iso(self.clock()),
            "kind": kind,
            "enquiry_id": enquiry.id,
            "recipient": recipient,
            "text": build_message(kind, enquiry, recipient, details),
        }
        try:
            with self._lock, open(self.path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(record) + "\n")
        except OSError as exc:
            raise NotificationError(f"could not write notification outbox: {exc}") from exc
        log.info("internal notification %s -> %s for %s", kind, recipient.get("id"), enquiry.id)
