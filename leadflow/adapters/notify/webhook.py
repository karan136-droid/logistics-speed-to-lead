"""Posts internal notifications to a team chat incoming-webhook URL.

Works with any endpoint that accepts JSON {"text": "..."} (Slack and Google
Chat incoming webhooks, or your own internal service). Uses only the Python
standard library. The URL is a secret: keep it in the environment
(INTERNAL_WEBHOOK_URL), never in the repository.
"""
import json
import urllib.error
import urllib.request

from ...core.errors import NotificationError
from ._message import build_message


class WebhookNotifier:
    def __init__(self, url, timeout_seconds=5):
        if not url:
            raise ValueError("WebhookNotifier needs INTERNAL_WEBHOOK_URL")
        self.url = url
        self.timeout = timeout_seconds

    def notify(self, kind, enquiry, recipient, details):
        body = json.dumps({"text": build_message(kind, enquiry, recipient, details)}).encode("utf-8")
        req = urllib.request.Request(self.url, data=body, headers={"Content-Type": "application/json"},
                                     method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                if resp.status >= 300:
                    raise NotificationError(f"webhook returned HTTP {resp.status}")
        except urllib.error.URLError as exc:
            raise NotificationError(f"webhook delivery failed: {exc}") from exc
