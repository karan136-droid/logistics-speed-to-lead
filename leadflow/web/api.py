"""Transport-independent JSON API.

`handle()` turns (method, path, query, body, headers) into (status, body)
by calling the workflow engine. The stdlib HTTP server uses it, and so does
the in-browser demo (Pyodide), which is how both stay identical. No business
rules live here: only request parsing and outcome-to-status mapping.

Status codes are honest:
  201 created          enquiry stored (see `steps` for each workflow step)
  200 duplicate        nothing new stored; returns the original enquiry id
  422 rejected         validation failed; `problems[].next_action` says what to do
  503 not stored       storage failed after retries; safe to resubmit
"""
import logging
import re

from ..core.errors import (ActionValidationError, ConflictError, InvalidTransitionError, NotFoundError,
                           StorageError)

log = logging.getLogger("leadflow.api")

PUBLIC_API = {("POST", "/api/enquiries"), ("GET", "/api/health"), ("GET", "/api/config")}
ENQUIRY_ACTION = re.compile(r"^/api/enquiries/(ENQ-[A-Z0-9]+)(?:/(review|response|reassign|retry-notification))?$")


class ApiError(Exception):
    def __init__(self, status, error, message, **extra):
        super().__init__(message)
        self.status, self.error, self.message, self.extra = status, error, message, extra


def handle(engine, method, path, query=None, body=None, headers=None):
    """Return (status, json_body). Never raises for expected failures."""
    query = query or {}
    headers = {k.lower(): v for k, v in (headers or {}).items()}
    try:
        return _route(engine, method, path, query, body if body is not None else {}, headers)
    except ApiError as exc:
        return exc.status, {"error": exc.error, "message": exc.message, **exc.extra}
    except NotFoundError as exc:
        return 404, {"error": "not_found", "message": str(exc)}
    except ActionValidationError as exc:
        return 422, {"error": "invalid_input", "field": exc.field, "message": str(exc)}
    except InvalidTransitionError as exc:
        return 409, {"error": "invalid_transition", "message": str(exc)}
    except ConflictError:
        return 409, {"error": "conflict", "message": "The enquiry was changed by someone else. Reload and try again."}
    except StorageError as exc:
        log.error("storage failure on %s %s: %s", method, path, exc)
        return 503, {"error": "storage_unavailable",
                     "message": "The change was NOT saved because storage is unavailable. "
                                "It is safe to retry; retries will not create duplicates."}
    except Exception:
        log.exception("unhandled error on %s %s", method, path)
        return 500, {"error": "internal_error", "message": "Unexpected error. Nothing was confirmed."}


def _route(engine, method, path, query, body, headers):
    if method == "GET" and path == "/api/health":
        engine.repo.list(statuses=["__healthcheck__"])  # proves storage is readable
        return 200, {"status": "ok", "config_version": engine.rules.version}
    if method == "GET" and path == "/api/config":
        return 200, engine.rules.public_view()
    if method == "GET" and path == "/api/summary":
        return 200, {"counts": engine.counts()}
    if method == "POST" and path == "/api/sla/sweep":
        return 200, {"flagged": [e.id for e in engine.sweep_sla()]}
    if path == "/api/enquiries":
        if method == "POST":
            return _submit(engine, body, headers)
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
            return _action(engine, enquiry_id, action, body)
    raise ApiError(404, "not_found", "Unknown endpoint.")


def _submit(engine, body, headers):
    if not isinstance(body, dict):
        raise ApiError(400, "invalid_json", "Request body must be a JSON object.")
    body = dict(body)
    key = headers.get("idempotency-key") or body.pop("idempotency_key", None)
    body.pop("idempotency_key", None)
    source = body.pop("source", None) or "api"
    source = source if source in ("web_form", "api") else "api"
    result = engine.submit(body, source=source, idempotency_key=key)
    if result.outcome == "rejected":
        return 422, {"outcome": "rejected", "message": result.message,
                     "problems": result.problems, "steps": result.steps}
    payload = {"outcome": result.outcome, "message": result.message, "steps": result.steps,
               "enquiry": engine.describe(result.enquiry)}
    return (201 if result.outcome == "created" else 200), payload


def _action(engine, enquiry_id, action, body):
    if not isinstance(body, dict):
        raise ApiError(400, "invalid_json", "Request body must be a JSON object.")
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
