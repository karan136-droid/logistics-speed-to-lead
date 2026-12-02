"""Sends notifications as real emails.

Two transports, chosen with EMAIL_TRANSPORT:

* ``apps_script`` (default): HTTPS POST to a Google Apps Script web app that
  calls MailApp.sendEmail from the owner's Google account. Works on hosts that
  block outbound SMTP (most free hosting tiers do). The script and its shared
  secret are in deploy/apps_script_mailer.gs.
* ``smtp``: standard SMTP with STARTTLS (any provider, e.g. a Gmail app
  password, SendGrid, SES).

Both use only the Python standard library. Secrets (the relay secret, SMTP
password) come from the environment, never the repository.

INTERNAL_EMAIL_OVERRIDE sends every internal alert to one real inbox (for a
demo, where owners in config/rules.json use placeholder addresses). The
intended owner is kept in the subject so routing stays visible.
"""
import json
import smtplib
import ssl
import urllib.error
import urllib.request
from email.message import EmailMessage

from ...core.errors import NotificationError
from ._message import build_message, build_subject


class AppsScriptTransport:
    def __init__(self, url, secret, timeout_seconds=15):
        if not url or not secret:
            raise ValueError("EMAIL_TRANSPORT=apps_script needs EMAIL_RELAY_URL and EMAIL_RELAY_SECRET")
        self.url, self.secret, self.timeout = url, secret, timeout_seconds

    def send(self, to, subject, body, reply_to=None):
        payload = {"secret": self.secret, "to": to, "subject": subject, "body": body}
        if reply_to:
            payload["replyTo"] = reply_to
        req = urllib.request.Request(self.url, data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            # Apps Script answers with a 302 to googleusercontent.com; urllib
            # follows it with GET, which returns the script's JSON output.
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise NotificationError(f"email relay unreachable: {exc}") from exc
        try:
            result = json.loads(raw)
        except json.JSONDecodeError:
            raise NotificationError(f"email relay gave an unexpected answer: {raw[:200]!r}")
        if not result.get("ok"):
            raise NotificationError(f"email relay refused: {result.get('error', 'unknown error')}")


class SmtpTransport:
    def __init__(self, host, port, username, password, sender, timeout_seconds=15):
        if not host or not sender:
            raise ValueError("EMAIL_TRANSPORT=smtp needs SMTP_HOST and EMAIL_FROM")
        self.host, self.port = host, int(port or 587)
        self.username, self.password, self.sender = username, password, sender
        self.timeout = timeout_seconds

    def send(self, to, subject, body, reply_to=None):
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = self.sender, to, subject
        if reply_to:
            msg["Reply-To"] = reply_to
        msg.set_content(body)
        try:
            with smtplib.SMTP(self.host, self.port, timeout=self.timeout) as smtp:
                smtp.starttls(context=ssl.create_default_context())
                if self.username:
                    smtp.login(self.username, self.password)
                smtp.send_message(msg)
        except (smtplib.SMTPException, OSError) as exc:
            raise NotificationError(f"SMTP delivery failed: {exc}") from exc


class EmailNotifier:
    def __init__(self, transport, internal_override="", reply_to=""):
        self.transport = transport
        self.internal_override = internal_override.strip()
        self.reply_to = reply_to.strip() or None

    def notify(self, kind, enquiry, recipient, details):
        subject = build_subject(kind, enquiry, recipient)
        body = build_message(kind, enquiry, recipient, details)
        if kind == "acknowledgement":
            to, reply_to = recipient.get("email"), self.reply_to
        else:
            to = self.internal_override or recipient.get("email")
            reply_to = enquiry.email  # owner can reply straight to the customer
            if self.internal_override:
                who = recipient.get("display_name") or recipient.get("id")
                subject = f"{subject} (for {who})"
            body += (f"\n\nCustomer: {enquiry.contact_name} <{enquiry.email}>"
                     + (f", {enquiry.phone}" if enquiry.phone else "")
                     + f"\nMessage:\n{enquiry.message}")
        if not to:
            raise NotificationError(f"no email address for recipient {recipient.get('id')!r}")
        self.transport.send(to, subject, body, reply_to=reply_to)


class FanOutNotifier:
    """Delivers through a primary notifier and also keeps a local record.
    Only the primary's failure counts: the record is best-effort."""

    def __init__(self, primary, *secondary):
        self.primary, self.secondary = primary, secondary

    def notify(self, kind, enquiry, recipient, details):
        self.primary.notify(kind, enquiry, recipient, details)
        for extra in self.secondary:
            try:
                extra.notify(kind, enquiry, recipient, details)
            except NotificationError:
                pass
