"""Email notifier (both transports' contracts), the Apps Script relay client
against a local fake relay, CORS for the static site, and env wiring."""
import json
import os
import tempfile
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from leadflow import demo_data as d
from leadflow.adapters.notify.email import AppsScriptTransport, EmailNotifier, FanOutNotifier
from leadflow.adapters.notify.memory import RecordingNotifier
from leadflow.core.errors import NotificationError
from leadflow.adapters.storage.memory import InMemoryRepository
from leadflow.settings import Settings, build_engine, build_notifier
from leadflow.web.server import make_handler
from tests.helpers import make_engine


class FakeTransport:
    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    def send(self, to, subject, body, reply_to=None):
        if self.fail:
            raise NotificationError("relay down")
        self.sent.append({"to": to, "subject": subject, "body": body, "reply_to": reply_to})


class EmailNotifierTests(unittest.TestCase):
    def setUp(self):
        engine, _ = make_engine()
        self.enquiry = engine.submit(d.CUSTOMS).enquiry
        self.owner = {"id": "customs-desk", "display_name": "Customs desk", "email": "customs@example.test"}

    def test_internal_alert_goes_to_owner_with_customer_reply_to(self):
        t = FakeTransport()
        EmailNotifier(t).notify("assigned", self.enquiry, self.owner, {})
        self.assertEqual(t.sent[0]["to"], "customs@example.test")
        self.assertEqual(t.sent[0]["reply_to"], d.CUSTOMS["email"])
        self.assertIn(self.enquiry.id, t.sent[0]["subject"])
        self.assertIn(d.CUSTOMS["message"][:20], t.sent[0]["body"])

    def test_override_redirects_internal_alerts_and_keeps_owner_visible(self):
        t = FakeTransport()
        EmailNotifier(t, internal_override="demo@inbox.test").notify("assigned", self.enquiry, self.owner, {})
        self.assertEqual(t.sent[0]["to"], "demo@inbox.test")
        self.assertIn("for Customs desk", t.sent[0]["subject"])

    def test_acknowledgement_goes_to_enquirer_not_override(self):
        t = FakeTransport()
        recipient = {"id": "enquirer", "email": self.enquiry.email}
        EmailNotifier(t, internal_override="demo@inbox.test").notify("acknowledgement", self.enquiry, recipient, {})
        self.assertEqual(t.sent[0]["to"], self.enquiry.email)
        self.assertIn(self.enquiry.id, t.sent[0]["body"])
        self.assertNotIn("Customer:", t.sent[0]["body"])     # no internal detail leaks to the customer

    def test_fan_out_reports_primary_failure_only(self):
        backup = RecordingNotifier(fail=True)
        FanOutNotifier(EmailNotifier(FakeTransport()), backup).notify("assigned", self.enquiry, self.owner, {})
        with self.assertRaises(NotificationError):
            FanOutNotifier(EmailNotifier(FakeTransport(fail=True)), RecordingNotifier()).notify(
                "assigned", self.enquiry, self.owner, {})


class _Relay(BaseHTTPRequestHandler):
    received = []

    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        _Relay.received.append(body)
        ok = body.get("secret") == "s3cret"
        # Mimic Apps Script: answer POST with a redirect to the output URL.
        self.send_response(302)
        self.send_header("Location", "/out?ok=" + ("1" if ok else "0"))
        self.end_headers()

    def do_GET(self):
        ok = self.path.endswith("ok=1")
        data = json.dumps({"ok": True} if ok else {"ok": False, "error": "unauthorised"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class AppsScriptTransportTests(unittest.TestCase):
    def setUp(self):
        _Relay.received = []
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Relay)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/exec"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def test_follows_redirect_and_succeeds(self):
        AppsScriptTransport(self.url, "s3cret").send("a@b.test", "Hi", "Body", reply_to="c@d.test")
        self.assertEqual(_Relay.received[0]["replyTo"], "c@d.test")

    def test_refusal_raises(self):
        with self.assertRaisesRegex(NotificationError, "unauthorised"):
            AppsScriptTransport(self.url, "wrong").send("a@b.test", "Hi", "Body")

    def test_unreachable_raises(self):
        with self.assertRaises(NotificationError):
            AppsScriptTransport("http://127.0.0.1:9/exec", "x", timeout_seconds=2).send("a@b.test", "Hi", "B")


class CorsTests(unittest.TestCase):
    def setUp(self):
        engine, _ = make_engine(InMemoryRepository())
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0),
                                         make_handler(engine, "", ("https://site.example",)))
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def headers(self, method, origin):
        req = urllib.request.Request(self.base + "/api/health", method=method, headers={"Origin": origin})
        with urllib.request.urlopen(req) as resp:
            return resp.status, resp.headers

    def test_allowed_origin_gets_cors_headers_and_preflight(self):
        status, h = self.headers("OPTIONS", "https://site.example")
        self.assertEqual(status, 204)
        self.assertEqual(h["Access-Control-Allow-Origin"], "https://site.example")
        self.assertIn("Idempotency-Key", h["Access-Control-Allow-Headers"])
        _, h = self.headers("GET", "https://site.example")
        self.assertEqual(h["Access-Control-Allow-Origin"], "https://site.example")

    def test_other_origin_gets_none(self):
        _, h = self.headers("GET", "https://evil.example")
        self.assertIsNone(h["Access-Control-Allow-Origin"])


class SettingsWiringTests(unittest.TestCase):
    def env(self, **values):
        base = {"SQLITE_PATH": ":memory:", "NOTIFICATION_OUTBOX_PATH": os.path.join(tempfile.mkdtemp(), "o.jsonl")}
        return mock.patch.dict(os.environ, {**base, **values}, clear=False)

    def test_email_notifier_needs_relay_settings(self):
        with self.env(NOTIFIER="email", EMAIL_TRANSPORT="apps_script", EMAIL_RELAY_URL="", EMAIL_RELAY_SECRET=""):
            with self.assertRaises(ValueError):
                build_notifier(Settings.from_env("/nonexistent"))

    def test_email_notifier_built_with_outbox_record(self):
        with self.env(NOTIFIER="email", EMAIL_RELAY_URL="https://relay.test/exec", EMAIL_RELAY_SECRET="x"):
            n = build_notifier(Settings.from_env("/nonexistent"))
        self.assertIsInstance(n, FanOutNotifier)

    def test_acknowledge_override_and_cors_list(self):
        with self.env(ACKNOWLEDGE_ENQUIRER="true", CORS_ORIGINS="https://a.test/, https://b.test"):
            s = Settings.from_env("/nonexistent")
            self.assertTrue(build_engine(s).rules.acknowledge_enquirer)
        self.assertEqual(s.cors_origins, ("https://a.test", "https://b.test"))


if __name__ == "__main__":
    unittest.main()


class SheetsKeyFromEnvTests(unittest.TestCase):
    def test_json_key_contents_are_used_when_no_file(self):
        import sys
        import types
        from leadflow.adapters.storage import google_sheets as gs
        fake = types.ModuleType("gspread")
        fake.WorksheetNotFound = KeyError
        seen = {}

        class FakeWs:
            def __init__(self):
                self.rows = [[]]

            def get_all_values(self, **kw):
                return self.rows

            def update(self, *a, **kw):
                self.rows = [a[0][0] if isinstance(a[0], list) else a[1][0]]

        sheet = types.SimpleNamespace(worksheet=lambda title: FakeWs())

        def from_dict(info):
            seen["info"] = info
            return types.SimpleNamespace(open_by_key=lambda key: sheet)
        fake.service_account_from_dict = from_dict
        with mock.patch.dict(sys.modules, {"gspread": fake}), \
                mock.patch.object(gs.GoogleSheetsRepository, "__init__", lambda self, a, b: None):
            gs.GoogleSheetsRepository.from_settings("", "sheet-id", service_account_json='{"type": "service_account"}')
        self.assertEqual(seen["info"], {"type": "service_account"})

    def test_bad_json_is_a_clear_error(self):
        import sys
        import types
        from leadflow.adapters.storage import google_sheets as gs
        from leadflow.core.errors import StorageError
        with mock.patch.dict(sys.modules, {"gspread": types.ModuleType("gspread")}):
            with self.assertRaisesRegex(StorageError, "not valid JSON"):
                gs.GoogleSheetsRepository.from_settings("", "id", service_account_json="{not json")
