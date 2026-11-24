"""Notification adapters implementing core.ports.Notifier.

All notifications are INTERNAL (to the assigned owner / ops team). The brief
rules out automatic customer-facing messages, so no adapter ever contacts the
enquirer.
"""
from .outbox import OutboxFileNotifier
from .memory import RecordingNotifier
from .webhook import WebhookNotifier

__all__ = ["OutboxFileNotifier", "RecordingNotifier", "WebhookNotifier"]
