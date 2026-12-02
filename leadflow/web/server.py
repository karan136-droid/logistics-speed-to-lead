"""HTTP interface: serves the JSON API (see api.py) plus the static intake
form and operations dashboard.

Standard library only (http.server), so the project runs after a clean clone
with no installs. This layer only does HTTP concerns: body parsing, the
optional ops token, static files and security headers.
"""
import hmac
import json
import logging
import mimetypes
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from .api import PUBLIC_API, ApiError, handle

log = logging.getLogger("leadflow.web")
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
MAX_BODY_BYTES = 64 * 1024


def make_handler(engine, ops_token="", cors_origins=()):
    allowed_origins = {o.rstrip("/") for o in cors_origins}

    class Handler(BaseHTTPRequestHandler):
        server_version = "leadflow"
        sys_version = ""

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
            self._cors_headers()
            self.end_headers()
            self.wfile.write(data)

        def _cors_headers(self):
            # Lets the static site (e.g. GitHub Pages) call this API from the
            # browser. Only origins listed in CORS_ORIGINS are allowed.
            origin = (self.headers.get("Origin") or "").rstrip("/")
            if origin and origin in allowed_origins:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers", "Content-Type, Idempotency-Key, Authorization")
                self.send_header("Access-Control-Max-Age", "600")

        def do_OPTIONS(self):
            self.send_response(204)
            self._cors_headers()
            self.send_header("Content-Length", "0")
            self.end_headers()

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
            if method == "GET" and path == "/":
                return self._static("index.html")
            if method == "GET" and path == "/ops":
                return self._static("ops.html")
            if method == "GET" and path.startswith("/static/"):
                return self._static(path[len("/static/"):])
            try:
                self._authorise(method, path)
                body = self._body() if method == "POST" else None
            except ApiError as exc:
                return self._send(exc.status, {"error": exc.error, "message": exc.message, **exc.extra})
            status, payload = handle(engine, method, path, parse_qs(url.query), body, dict(self.headers.items()))
            return self._send(status, payload)

        def do_GET(self):
            self._dispatch("GET")

        def do_POST(self):
            self._dispatch("POST")

        def do_HEAD(self):
            # Uptime checks (e.g. the hosting platform) probe with HEAD.
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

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


def serve(engine, host, port, ops_token="", sweep_seconds=60, cors_origins=()):
    httpd = ThreadingHTTPServer((host, port), make_handler(engine, ops_token, cors_origins))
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
