"""End-to-end tests through the real HTTP server on an ephemeral port."""
import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from leadflow import demo_data as d
from leadflow.adapters.storage.fault_injection import FaultInjectingRepository
from leadflow.adapters.storage.memory import InMemoryRepository
from leadflow.web.server import make_handler
from tests.helpers import make_engine


class ServerCase(unittest.TestCase):
    token = ""

    def setUp(self):
        self.inner = InMemoryRepository()
        self.repo = FaultInjectingRepository(self.inner)
        self.engine, self.clock = make_engine(self.repo)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(self.engine, self.token))
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def call(self, method, path, body=None, headers=None, raw=None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(self.base + path, data=data, method=method,
                                     headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(req) as resp:
                return resp.status, json.loads(resp.read() or b"{}"), resp.headers
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read() or b"{}"), exc.headers


class HttpApiTests(ServerCase):
    def test_create_duplicate_and_reject_status_codes(self):
        s, body, _ = self.call("POST", "/api/enquiries", dict(d.CUSTOMS, source="web_form"), {"Idempotency-Key": "abc"})
        self.assertEqual(s, 201)
        self.assertEqual(body["enquiry"]["owner_id"], "customs-desk")
        self.assertNotIn("fingerprint", body["enquiry"])
        s, dup, _ = self.call("POST", "/api/enquiries", d.CUSTOMS, {"Idempotency-Key": "abc"})
        self.assertEqual((s, dup["outcome"], dup["enquiry"]["id"]), (200, "duplicate", body["enquiry"]["id"]))
        s, bad, _ = self.call("POST", "/api/enquiries", d.MISSING_INFO)
        self.assertEqual((s, bad["outcome"]), (422, "rejected"))
        self.assertTrue(all("next_action" in p for p in bad["problems"]))
        self.assertEqual(len(self.inner.list()), 1)

    def test_storage_outage_returns_503_and_retry_is_safe(self):
        self.repo.fail_next(0, permanent=True)
        s, body, _ = self.call("POST", "/api/enquiries", d.CUSTOMS, {"Idempotency-Key": "k"})
        self.assertEqual(s, 503)
        self.assertIn("NOT saved", body["message"])
        self.repo.fail_next(0)
        self.assertEqual(self.call("POST", "/api/enquiries", d.CUSTOMS, {"Idempotency-Key": "k"})[0], 201)
        self.assertEqual(self.call("POST", "/api/enquiries", d.CUSTOMS, {"Idempotency-Key": "k"})[0], 200)
        self.assertEqual(len(self.inner.list()), 1)

    def test_operator_actions_and_history(self):
        _, body, _ = self.call("POST", "/api/enquiries", d.REASSIGN)
        eid = body["enquiry"]["id"]
        s, err, _ = self.call("POST", f"/api/enquiries/{eid}/reassign", {"owner_id": "freight-desk", "reason": "x y z"})
        self.assertEqual((s, err["field"]), (422, "actor"))
        s, _, _ = self.call("POST", f"/api/enquiries/{eid}/reassign",
                            {"actor": "Ops", "owner_id": "freight-desk", "reason": "cross-border"})
        self.assertEqual(s, 200)
        self.assertEqual(self.call("POST", f"/api/enquiries/{eid}/review", {"actor": "Ops"})[0], 200)
        self.assertEqual(self.call("POST", f"/api/enquiries/{eid}/response",
                                   {"actor": "Ops", "channel": "carrier pigeon"})[0], 422)
        self.assertEqual(self.call("POST", f"/api/enquiries/{eid}/response",
                                   {"actor": "Ops", "channel": "email"})[0], 200)
        self.assertEqual(self.call("POST", f"/api/enquiries/{eid}/review", {"actor": "Ops"})[0], 409)
        s, detail, _ = self.call("GET", f"/api/enquiries/{eid}")
        types = [h["type"] for h in detail["history"]]
        self.assertIn("reassigned", types)
        self.assertEqual(detail["enquiry"]["status"], "responded")

    def test_views_summary_and_sweep(self):
        self.call("POST", "/api/enquiries", d.CUSTOMS)
        self.clock.advance(minutes=61)
        s, body, _ = self.call("POST", "/api/sla/sweep")
        self.assertEqual(len(body["flagged"]), 1)
        s, body, _ = self.call("GET", "/api/enquiries?view=overdue")
        self.assertEqual(len(body["items"]), 1)
        self.assertEqual(body["counts"]["overdue"], 1)
        self.assertEqual(self.call("GET", "/api/enquiries?view=bogus")[0], 422)

    def test_errors_and_headers(self):
        self.assertEqual(self.call("POST", "/api/enquiries", raw=b"{not json")[0], 400)
        self.assertEqual(self.call("GET", "/api/enquiries/ENQ-NOPE")[0], 404)
        self.assertEqual(self.call("GET", "/api/unknown")[0], 404)
        s, _, headers = self.call("GET", "/api/health")
        self.assertEqual(s, 200)
        self.assertIn("default-src 'self'", headers["Content-Security-Policy"])
        with urllib.request.urlopen(self.base + "/ops") as resp:
            self.assertIn(b"Enquiry operations", resp.read())

    def test_form_urlencoded_submission(self):
        from urllib.parse import urlencode
        raw = urlencode(d.WAREHOUSING).encode()
        s, body, _ = self.call("POST", "/api/enquiries", raw=raw,
                               headers={"Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual((s, body["enquiry"]["service"]), (201, "warehousing"))


class TokenTests(ServerCase):
    token = "test-token"

    def test_ops_endpoints_need_token_but_intake_does_not(self):
        self.assertEqual(self.call("POST", "/api/enquiries", d.CUSTOMS)[0], 201)
        self.assertEqual(self.call("GET", "/api/enquiries")[0], 401)
        self.assertEqual(self.call("GET", "/api/enquiries", headers={"Authorization": "Bearer wrong"})[0], 401)
        self.assertEqual(self.call("GET", "/api/enquiries", headers={"Authorization": "Bearer test-token"})[0], 200)


if __name__ == "__main__":
    unittest.main()
