"""Notification adapters implementing core.ports.Notifier.

Internal alerts go to the assigned owner or ops team. A confirmation to the
enquirer is sent only when notifications.acknowledge_enquirer is true in
config/rules.json (off by default).
"""
from .outbox import OutboxFileNotifier
from .memory import RecordingNotifier
from .webhook import WebhookNotifier

__all__ = ["OutboxFileNotifier", "RecordingNotifier", "WebhookNotifier"]
