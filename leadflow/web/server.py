"""HTTP interface: JSON API + static intake form and operations dashboard.

Standard library only (http.server), so the project runs after a clean clone
with no installs. The interface is a thin layer: it parses requests, calls
the engine and maps outcomes to HTTP status codes. No business rules here.

Status codes are honest:
  201 created          enquiry stored (see `steps` for each workflow step)
  200 duplicate        nothing new stored; returns the original enquiry id
  422 rejected         validation failed; `problems[].next_action` says what to do
  503 not stored       storage failed after retries; safe to resubmit
"""
import hmac
import json
import logging
import mimetypes
import os
import re
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from ..core.errors import (ActionValidationError, ConflictError, InvalidTransitionError, NotFoundError,
                           StorageError)

log = logging.getLogger("leadflow.web")
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
MAX_BODY_BYTES = 64 * 1024
PUBLIC_API = {("POST", "/api/enquiries"), ("GET", "/api/health"), ("GET", "/api/config")}

ENQUIRY_ACTION = re.compile(r"^/api/enquiries/(ENQ-[A-Z0-9]+)(?:/(review|response|reassign|retry-notification))?$")


class ApiError(Exception):
    def __init__(self, status, error, message, **extra):
        super().__init__(message)
        self.status, self.error, self.message, self.extra = status, error, message, extra


def make_handler(engine, ops_token=""):
    class Handler(BaseHTTPRequestHandler):
        server_version = "leadflow"
        sys_version = ""

        # ------------------------------------------------------------ helpers
        def log_message(self, fmt, *args):
            log.info("%s %s", self.address_string(), fmt % args)

        def _send(self, status, body, content_type="application/json; charset=utf-8"):
            data = body if isinstance(body, bytes) else json.dumps(body, indent=2).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; style-src 'self'; script-src 'self'; frame-ancestors 'none'")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _body(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY_BYTES:
                raise ApiError(413, "payload_too_large", f"Request body must be under {MAX_BODY_BYTES} bytes.")
            raw = self.rfile.read(length) if length else b""
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype == "application/x-www-form-urlencoded":
                return {k: v[0] for k, v in parse_qs(raw.decode("utf-8")).items()}
            if not raw:
                return {}
            try:
                return json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise ApiError(400, "invalid_json", "Request body is not valid JSON.")

        def _authorise(self, method, path):
            if not ops_token or (method, path) in PUBLIC_API or not path.startswith("/api/"):
                return
            supplied = (self.headers.get("Authorization") or "").removeprefix("Bearer ").strip()
            if not hmac.compare_digest(supplied, ops_token):
                raise ApiError(401, "unauthorised", "Operations API token required.")

        def _static(self, rel):
            full = os.path.realpath(os.path.join(STATIC_DIR, rel))
            if not full.startswith(os.path.realpath(STATIC_DIR) + os.sep) or not os.path.isfile(full):
                return self._send(404, {"error": "not_found", "message": "Not found."})
            ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
            if ctype.startswith("text/") or ctype in ("application/javascript",):
                ctype += "; charset=utf-8"
            with open(full, "rb") as fh:
                self._send(200, fh.read(), ctype)

        def _dispatch(self, method):
            url = urlparse(self.path)
            path = url.path.rstrip("/") or "/"
            try:
                if method == "GET" and path == "/":
                    return self._static("index.html")
                if method == "GET" and path == "/ops":
                    return self._static("ops.html")
                if method == "GET" and path.startswith("/static/"):
                    return self._static(path[len("/static/"):])
                self._authorise(method, path)
                status, body = self._route(method, path, parse_qs(url.query))
                return self._send(status, body)
            except ApiError as exc:
                return self._send(exc.status, {"error": exc.error, "message": exc.message, **exc.extra})
            except NotFoundError as exc:
                return self._send(404, {"error": "not_found", "message": str(exc)})
            except ActionValidationError as exc:
                return self._send(422, {"error": "invalid_input", "field": exc.field, "message": str(exc)})
            except InvalidTransitionError as exc:
                return self._send(409, {"error": "invalid_transition", "message": str(exc)})
            except ConflictError:
                return self._send(409, {"error": "conflict",
                                        "message": "The enquiry was changed by someone else. Reload and try again."})
            except StorageError as exc:
                log.error("storage failure on %s %s: %s", method, path, exc)
                return self._send(503, {"error": "storage_unavailable",
                                        "message": "The change was NOT saved because storage is unavailable. "
                                                   "It is safe to retry; retries will not create duplicates."})
            except Exception:
                log.exception("unhandled error on %s %s", method, path)
                return self._send(500, {"error": "internal_error", "message": "Unexpected error. Nothing was confirmed."})

        # ------------------------------------------------------------- routes
        def _route(self, method, path, query):
            if method == "GET" and path == "/api/health":
                engine.repo.list(statuses=["__healthcheck__"])  # proves storage is readable
                return 200, {"status": "ok", "config_version": engine.rules.version}
            if method == "GET" and path == "/api/config":
                return 200, engine.rules.public_view()
            if method == "GET" and path == "/api/summary":
                return 200, {"counts": engine.counts()}
            if method == "POST" and path == "/api/sla/sweep":
                flagged = engine.sweep_sla()
                return 200, {"flagged": [e.id for e in flagged]}
            if path == "/api/enquiries":
                if method == "POST":
                    return self._submit()
                if method == "GET":
                    view = (query.get("view") or ["all"])[0]
                    return 200, {"view": view, "items": engine.list_view(view), "counts": engine.counts()}
            m = ENQUIRY_ACTION.match(path)
            if m:
                enquiry_id, action = m.groups()
                if method == "GET" and action is None:
                    enquiry = engine.repo.get(enquiry_id)
                    if enquiry is None:
                        raise NotFoundError(f"enquiry {enquiry_id} not found")
                    return 200, {"enquiry": engine.describe(enquiry), "history": engine.history(enquiry_id)}
                if method == "POST" and action:
                    return self._action(enquiry_id, action, self._body())
            raise ApiError(404, "not_found", "Unknown endpoint.")

        def _submit(self):
            body = self._body()
            if not isinstance(body, dict):
                raise ApiError(400, "invalid_json", "Request body must be a JSON object.")
            key = self.headers.get("Idempotency-Key") or body.pop("idempotency_key", None)
            source = body.pop("source", None) or "api"
            source = source if source in ("web_form", "api") else "api"
            result = engine.submit(body, source=source, idempotency_key=key)
            if result.outcome == "rejected":
                return 422, {"outcome": "rejected", "message": result.message,
                             "problems": result.problems, "steps": result.steps}
            payload = {"outcome": result.outcome, "message": result.message, "steps": result.steps,
                       "enquiry": engine.describe(result.enquiry)}
            return (201 if result.outcome == "created" else 200), payload

        def _action(self, enquiry_id, action, body):
            actor = body.get("actor")
            if action == "review":
                enquiry = engine.start_review(enquiry_id, actor)
            elif action == "response":
                enquiry = engine.record_response(enquiry_id, actor, body.get("channel"), body.get("note", ""))
            elif action == "reassign":
                enquiry = engine.reassign(enquiry_id, body.get("owner_id"), actor, body.get("reason"))
            else:
                enquiry, step = engine.retry_notification(enquiry_id, actor)
                return 200, {"enquiry": engine.describe(enquiry), "step": step}
            return 200, {"enquiry": engine.describe(enquiry)}

        def do_GET(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

    return Handler


class SlaSweeper(threading.Thread):
    """Background thread that flags SLA breaches every N seconds."""

    def __init__(self, engine, interval_seconds):
        super().__init__(daemon=True, name="sla-sweeper")
        self.engine, self.interval = engine, interval_seconds
        self._stop = threading.Event()

    def run(self):
        while not self._stop.wait(self.interval):
            try:
                flagged = self.engine.sweep_sla()
                if flagged:
                    log.warning("SLA breached: %s", ", ".join(e.id for e in flagged))
            except Exception:
                log.exception("SLA sweep failed; will retry next interval")

    def stop(self):
        self._stop.set()


def serve(engine, host, port, ops_token="", sweep_seconds=60):
    httpd = ThreadingHTTPServer((host, port), make_handler(engine, ops_token))
    sweeper = SlaSweeper(engine, sweep_seconds) if sweep_seconds > 0 else None
    if sweeper:
        sweeper.start()
    log.info("serving on http://%s:%d  (form: /  operations: /ops)", host, port)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if sweeper:
            sweeper.stop()
        httpd.server_close()
