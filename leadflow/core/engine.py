"""The workflow engine.

New enquiry -> Validation -> Service classification -> Owner assignment ->
Internal review -> Response recorded -> SLA tracked

The engine is framework-free: it receives plain dicts, talks to storage and
notifications only through the ports in ports.py, and returns plain results.
Drop it into any Python application by constructing it with your own
repository, notifier and rules.

Honest status handling: every step reports what actually happened. If a
write fails after retries, the engine raises (nothing is reported as stored)
or reports that step as failed and leaves the enquiry in the last state that
was really persisted.
"""
import logging
import threading
import uuid
from dataclasses import dataclass, field, replace
from datetime import timedelta
from typing import List, Optional

from . import sla as sla_mod
from .classification import classify
from .clock import system_clock, to_iso, from_iso, minutes_between
from .dedupe import fingerprint
from .errors import (ActionValidationError, InvalidTransitionError, NotFoundError,
                     NotificationError, StorageError)
from .models import Enquiry, Event, EventType, NotificationStatus, Status
from .retry import RetryPolicy, call_with_retry
from .routing import assign
from .validation import validate_and_normalise

log = logging.getLogger("leadflow.engine")

SYSTEM_ACTOR = "system"

VIEWS = {
    "new": lambda e, s: e.status == Status.NEW,
    "assigned": lambda e, s: e.status in (Status.ASSIGNED, Status.IN_REVIEW),
    "overdue": lambda e, s: s["state"] == sla_mod.OVERDUE,
    "completed": lambda e, s: e.status == Status.RESPONDED,
    "all": lambda e, s: True,
}


@dataclass
class StepResult:
    status: str                 # "ok" | "failed" | "skipped"
    detail: Optional[str] = None

    def to_dict(self):
        return {"status": self.status, "detail": self.detail}


@dataclass
class SubmissionResult:
    outcome: str                            # "created" | "duplicate" | "rejected"
    enquiry: Optional[Enquiry] = None
    problems: List[dict] = field(default_factory=list)
    steps: dict = field(default_factory=dict)
    message: str = ""


class WorkflowEngine:
    def __init__(self, repository, notifier, rules, clock=system_clock,
                 retry_policy=RetryPolicy(), sleep=None):
        self.repo = repository
        self.notifier = notifier
        self.rules = rules
        self.clock = clock
        self.retry_policy = retry_policy
        self._sleep = sleep
        # Serialises check-then-write sequences (duplicate check + insert,
        # read-modify-write of one enquiry) inside this process.
        self._lock = threading.RLock()

    # ------------------------------------------------------------------ utils
    def _now(self):
        return self.clock()

    def _event(self, enquiry_id, type_, actor, at, **details):
        return Event(id="EVT-" + uuid.uuid4().hex[:16], enquiry_id=enquiry_id,
                     at=to_iso(at), type=type_, actor=actor, details=details)

    def _retry(self, fn):
        kwargs = {"sleep": self._sleep} if self._sleep else {}
        return call_with_retry(fn, self.retry_policy, **kwargs)

    def _save_update(self, current, changes, events, now):
        """Persist `changes` on top of `current` with optimistic concurrency."""
        updated = replace(current, **changes, version=current.version + 1, updated_at=to_iso(now))
        return self._retry(lambda: self.repo.update(updated, events, expected_version=current.version))

    def _load(self, enquiry_id):
        enquiry = self.repo.get(enquiry_id)
        if enquiry is None:
            raise NotFoundError(f"enquiry {enquiry_id} not found")
        return enquiry

    @staticmethod
    def _require_actor(actor):
        actor = (actor or "").strip()
        if not actor:
            raise ActionValidationError("Enter your name so the change can be audited.", field="actor")
        if len(actor) > 80:
            raise ActionValidationError("Name must be 80 characters or fewer.", field="actor")
        return actor

    # ------------------------------------------------------------- intake
    def submit(self, payload, source="api", idempotency_key=None):
        """Run a new enquiry through validation, dedupe, classification,
        storage, assignment and owner notification."""
        clean, problems = validate_and_normalise(payload, self.rules)
        if problems:
            return SubmissionResult(
                outcome="rejected", problems=problems,
                steps={"validation": StepResult("failed", f"{len(problems)} problem(s)").to_dict(),
                       "stored": StepResult("skipped", "flow stopped at validation").to_dict()},
                message="Enquiry not accepted. Fix the listed fields and resubmit.")

        if idempotency_key is not None:
            idempotency_key = str(idempotency_key).strip()[:128] or None

        fp = fingerprint(clean)
        with self._lock:
            now = self._now()
            existing = None
            if idempotency_key:
                existing = self.repo.find_by_idempotency_key(idempotency_key)
            if existing is None:
                since = to_iso(now - timedelta(hours=self.rules.duplicate_window_hours))
                existing = self.repo.find_by_fingerprint(fp, since)
            if existing is not None:
                return self._handle_duplicate(existing, source, idempotency_key, now)

            result = classify(clean, self.rules)
            sla_minutes = self.rules.sla_minutes_for(result.service)
            received_at = to_iso(now)
            enquiry = Enquiry(
                id="ENQ-" + uuid.uuid4().hex[:12].upper(),
                received_at=received_at,
                source=source,
                fingerprint=fp,
                idempotency_key=idempotency_key,
                contact_name=clean.get("contact_name", ""),
                email=clean.get("email", ""),
                message=clean.get("message", ""),
                phone=clean.get("phone"),
                company=clean.get("company"),
                subject=clean.get("subject"),
                origin=clean.get("origin"),
                destination=clean.get("destination"),
                service_requested=clean.get("service_requested"),
                service=result.service,
                classification_method=result.method,
                classification_detail=result.detail,
                status=Status.NEW,
                sla_minutes=sla_minutes,
                sla_due_at=sla_mod.due_at(received_at, sla_minutes),
                config_version=self.rules.version,
                updated_at=received_at,
            )
            events = [
                self._event(enquiry.id, EventType.RECEIVED, SYSTEM_ACTOR, now, source=source),
                self._event(enquiry.id, EventType.CLASSIFIED, SYSTEM_ACTOR, now,
                            service=result.service, method=result.method, detail=result.detail),
            ]
            # If this raises, nothing was stored and the caller is told so.
            stored = self._retry(lambda: self.repo.create(enquiry, events))

        steps = {
            "validation": StepResult("ok").to_dict(),
            "stored": StepResult("ok", stored.id).to_dict(),
            "classified": StepResult("ok", f"{result.service} ({result.method})").to_dict(),
        }
        stored, steps["assigned"] = self._auto_assign(stored)
        stored, steps["owner_notified"] = self._notify_assignment(stored, SYSTEM_ACTOR)
        stored, steps["enquirer_acknowledged"] = self._acknowledge_enquirer(stored)

        message = "Enquiry received."
        if steps["assigned"]["status"] != "ok":
            message = "Enquiry stored, but automatic assignment did not complete. It is waiting in the 'new' queue."
        return SubmissionResult(outcome="created", enquiry=stored, steps=steps, message=message)

    def _handle_duplicate(self, existing, source, idempotency_key, now):
        steps = {"validation": StepResult("ok").to_dict(),
                 "stored": StepResult("skipped", f"duplicate of {existing.id}").to_dict()}
        event = self._event(existing.id, EventType.DUPLICATE_SUBMISSION, SYSTEM_ACTOR, now,
                            source=source, idempotency_key=idempotency_key)
        try:
            existing = self._save_update(existing, {"duplicate_count": existing.duplicate_count + 1},
                                         [event], now)
            steps["duplicate_logged"] = StepResult("ok").to_dict()
        except StorageError as exc:
            log.warning("could not log duplicate on %s: %s", existing.id, exc)
            steps["duplicate_logged"] = StepResult("failed", str(exc)).to_dict()
        return SubmissionResult(outcome="duplicate", enquiry=existing, steps=steps,
                                message=f"Already received as {existing.id}. No new record was created.")

    def _auto_assign(self, enquiry):
        fields = enquiry.to_dict()
        try:
            assignment = assign(fields, enquiry.service, self.rules)
        except Exception as exc:  # defensive: a routing bug must not lose the enquiry
            log.exception("routing failed for %s", enquiry.id)
            return enquiry, StepResult("failed", f"routing error: {exc}").to_dict()
        now = self._now()
        events = [self._event(enquiry.id, EventType.ASSIGNED, SYSTEM_ACTOR, now,
                              owner_id=assignment.owner_id, rule_id=assignment.rule_id,
                              skipped_rules=list(assignment.skipped))]
        try:
            with self._lock:
                current = self._load(enquiry.id)
                updated = self._save_update(current, {
                    "status": Status.ASSIGNED,
                    "owner_id": assignment.owner_id,
                    "assignment_rule": assignment.rule_id,
                    "notification_status": NotificationStatus.PENDING if self.rules.notify_on_assignment else None,
                }, events, now)
            return updated, StepResult("ok", f"{assignment.owner_id} via rule {assignment.rule_id}").to_dict()
        except StorageError as exc:
            log.error("assignment write failed for %s: %s", enquiry.id, exc)
            return enquiry, StepResult("failed", f"assignment not saved: {exc}").to_dict()

    def _notify_assignment(self, enquiry, actor, kind="assigned"):
        if enquiry.status == Status.NEW or not enquiry.owner_id:
            return enquiry, StepResult("skipped", "no owner assigned").to_dict()
        if not self.rules.notify_on_assignment:
            return enquiry, StepResult("skipped", "owner notifications disabled in config").to_dict()
        owner = self.rules.owner(enquiry.owner_id)
        recipient = {"id": owner.id, "display_name": owner.display_name, "email": owner.email} if owner else {"id": enquiry.owner_id}
        now = self._now()
        try:
            self.notifier.notify(kind, enquiry, recipient, {})
            changes = {"notification_status": NotificationStatus.SENT, "notification_error": None}
            events = [self._event(enquiry.id, EventType.NOTIFIED, actor, now, owner_id=enquiry.owner_id, kind=kind)]
            step = StepResult("ok", f"notified {enquiry.owner_id}")
        except NotificationError as exc:
            changes = {"notification_status": NotificationStatus.FAILED, "notification_error": str(exc)[:500]}
            events = [self._event(enquiry.id, EventType.NOTIFICATION_FAILED, actor, now,
                                  owner_id=enquiry.owner_id, error=str(exc)[:500])]
            step = StepResult("failed", f"notification failed: {exc}")
        try:
            with self._lock:
                current = self._load(enquiry.id)
                enquiry = self._save_update(current, changes, events, now)
        except StorageError as exc:
            log.error("could not record notification outcome for %s: %s", enquiry.id, exc)
            step = StepResult("failed", f"{step.detail}; outcome not recorded: {exc}")
        return enquiry, step.to_dict()

    def _acknowledge_enquirer(self, enquiry):
        """Optional acknowledgement to the enquirer (config: notifications.acknowledge_enquirer).

        Off by default because the brief rules out automatic customer-facing
        messages; it only confirms receipt and the reference number, never
        quotes or commitments. The outcome is recorded honestly as an event.
        """
        if not self.rules.acknowledge_enquirer:
            return enquiry, StepResult("skipped", "enquirer acknowledgement disabled in config").to_dict()
        now = self._now()
        recipient = {"id": "enquirer", "display_name": enquiry.contact_name, "email": enquiry.email}
        try:
            self.notifier.notify("acknowledgement", enquiry, recipient, {})
            event = self._event(enquiry.id, EventType.ENQUIRER_ACKNOWLEDGED, SYSTEM_ACTOR, now, to=enquiry.email)
            step = StepResult("ok", f"confirmation sent to {enquiry.email}")
        except NotificationError as exc:
            event = self._event(enquiry.id, EventType.ACKNOWLEDGEMENT_FAILED, SYSTEM_ACTOR, now,
                                to=enquiry.email, error=str(exc)[:500])
            step = StepResult("failed", f"confirmation email not sent: {exc}")
        try:
            with self._lock:
                current = self._load(enquiry.id)
                enquiry = self._save_update(current, {}, [event], now)
        except StorageError as exc:
            log.error("could not record acknowledgement outcome for %s: %s", enquiry.id, exc)
            step = StepResult(step.status, f"{step.detail}; outcome not recorded: {exc}")
        return enquiry, step.to_dict()

    # --------------------------------------------------------- operator actions
    def start_review(self, enquiry_id, actor):
        actor = self._require_actor(actor)
        with self._lock:
            current = self._load(enquiry_id)
            if current.status != Status.ASSIGNED:
                raise InvalidTransitionError(f"Cannot start review: enquiry is '{current.status}'.")
            now = self._now()
            return self._save_update(current, {"status": Status.IN_REVIEW, "review_started_at": to_iso(now)},
                                     [self._event(current.id, EventType.REVIEW_STARTED, actor, now,
                                                  owner_id=current.owner_id)], now)

    def record_response(self, enquiry_id, actor, channel, note=""):
        actor = self._require_actor(actor)
        channel = (channel or "").strip().lower()
        if channel not in ("email", "phone", "meeting", "other"):
            raise ActionValidationError("Choose how the enquirer was responded to: email, phone, meeting or other.",
                                        field="channel")
        note = (note or "").strip()[:2000]
        with self._lock:
            current = self._load(enquiry_id)
            if current.status == Status.RESPONDED:
                raise InvalidTransitionError("A first response is already recorded for this enquiry.")
            if current.status == Status.NEW or not current.owner_id:
                raise InvalidTransitionError("Assign an owner before recording a response.")
            now = self._now()
            minutes = minutes_between(from_iso(current.received_at), now)
            late = now > from_iso(current.sla_due_at)
            changes = {
                "status": Status.RESPONDED,
                "first_response_at": to_iso(now),
                "response_minutes": minutes,
                "response_channel": channel,
                "response_note": note or None,
            }
            events = [self._event(current.id, EventType.RESPONSE_RECORDED, actor, now, channel=channel,
                                  response_minutes=minutes, within_sla=not late)]
            if late and not current.sla_breached_at:
                changes["sla_breached_at"] = to_iso(now)
                events.append(self._event(current.id, EventType.SLA_BREACHED, SYSTEM_ACTOR, now,
                                          due_at=current.sla_due_at, detected="at_response"))
            return self._save_update(current, changes, events, now)

    def reassign(self, enquiry_id, new_owner_id, actor, reason):
        actor = self._require_actor(actor)
        reason = (reason or "").strip()
        if len(reason) < 3:
            raise ActionValidationError("Give a short reason for the reassignment.", field="reason")
        owner = self.rules.owner(new_owner_id)
        if owner is None:
            raise ActionValidationError(f"Unknown owner '{new_owner_id}'.", field="owner_id")
        if not owner.active:
            raise ActionValidationError(f"Owner '{new_owner_id}' is inactive.", field="owner_id")
        with self._lock:
            current = self._load(enquiry_id)
            if current.status == Status.RESPONDED:
                raise InvalidTransitionError("Completed enquiries cannot be reassigned.")
            if current.owner_id == new_owner_id:
                raise ActionValidationError("The enquiry is already assigned to that owner.", field="owner_id")
            now = self._now()
            event = self._event(current.id, EventType.REASSIGNED, actor, now,
                                from_owner=current.owner_id, to_owner=new_owner_id,
                                previous_status=current.status, reason=reason[:500])
            updated = self._save_update(current, {
                "owner_id": new_owner_id,
                "status": Status.ASSIGNED,
                "assignment_rule": "manual",
                "review_started_at": None,
                "notification_status": NotificationStatus.PENDING if self.rules.notify_on_assignment else None,
                "notification_error": None,
            }, [event], now)
        updated, _ = self._notify_assignment(updated, actor, kind="reassigned")
        return updated

    def retry_notification(self, enquiry_id, actor):
        actor = self._require_actor(actor)
        current = self._load(enquiry_id)
        if current.notification_status != NotificationStatus.FAILED:
            raise InvalidTransitionError("Only failed notifications can be retried.")
        updated, step = self._notify_assignment(current, actor)
        return updated, step

    # ---------------------------------------------------------------- SLA
    def sweep_sla(self):
        """Flag open enquiries that have passed their due time (once each) and
        send an internal escalation. Safe to run repeatedly."""
        flagged = []
        now = self._now()
        for enquiry in self.repo.list(statuses=Status.OPEN):
            if enquiry.sla_breached_at or now <= from_iso(enquiry.sla_due_at):
                continue
            with self._lock:
                current = self._load(enquiry.id)
                if current.sla_breached_at or current.status not in Status.OPEN:
                    continue
                overdue_by = minutes_between(from_iso(current.sla_due_at), now)
                try:
                    updated = self._save_update(current, {"sla_breached_at": to_iso(now)}, [
                        self._event(current.id, EventType.SLA_BREACHED, SYSTEM_ACTOR, now,
                                    due_at=current.sla_due_at, overdue_by_minutes=overdue_by,
                                    detected="sweep")], now)
                except StorageError as exc:
                    log.error("could not flag SLA breach on %s: %s", current.id, exc)
                    continue
            flagged.append(updated)
            if self.rules.notify_on_sla_breach and updated.owner_id:
                owner = self.rules.owner(updated.owner_id)
                recipient = ({"id": owner.id, "display_name": owner.display_name, "email": owner.email}
                             if owner else {"id": updated.owner_id})
                try:
                    self.notifier.notify("sla_breached", updated, recipient,
                                         {"overdue_by_minutes": overdue_by})
                except NotificationError as exc:
                    log.error("SLA escalation for %s not delivered: %s", updated.id, exc)
        return flagged

    # -------------------------------------------------------------- queries
    def describe(self, enquiry, now=None):
        """API/dashboard view of an enquiry with derived SLA and next action."""
        now = now or self._now()
        summary = sla_mod.sla_summary(enquiry, now, self.rules.sla_warning_ratio)
        owner = self.rules.owner(enquiry.owner_id) if enquiry.owner_id else None
        service = self.rules.service(enquiry.service)
        data = enquiry.to_dict()
        data.pop("fingerprint", None)
        data["owner_name"] = owner.display_name if owner else None
        data["service_label"] = service.label if service else enquiry.service
        data["sla"] = summary
        data["next_action"] = self._next_action(enquiry, summary)
        return data

    @staticmethod
    def _next_action(enquiry, summary):
        if enquiry.status == Status.NEW:
            action = "Assign an owner (automatic assignment did not complete)."
        elif enquiry.status == Status.ASSIGNED:
            action = "Owner to start internal review."
        elif enquiry.status == Status.IN_REVIEW:
            action = "Contact the enquirer and record the first response."
        else:
            return "None. First response recorded."
        if enquiry.notification_status == NotificationStatus.FAILED:
            action = "Retry the owner notification. " + action
        if summary["state"] == sla_mod.OVERDUE:
            action = "OVERDUE: respond now. " + action
        return action

    def list_view(self, view="all"):
        if view not in VIEWS:
            raise ActionValidationError(f"Unknown view '{view}'. Use one of: {', '.join(VIEWS)}.", field="view")
        now = self._now()
        items = []
        for enquiry in self.repo.list():
            summary = sla_mod.sla_summary(enquiry, now, self.rules.sla_warning_ratio)
            if VIEWS[view](enquiry, summary):
                items.append(self.describe(enquiry, now))
        items.sort(key=lambda d: d["received_at"], reverse=True)
        return items

    def counts(self):
        now = self._now()
        counts = {k: 0 for k in VIEWS}
        for enquiry in self.repo.list():
            summary = sla_mod.sla_summary(enquiry, now, self.rules.sla_warning_ratio)
            for name, pred in VIEWS.items():
                if pred(enquiry, summary):
                    counts[name] += 1
        return counts

    def history(self, enquiry_id):
        self._load(enquiry_id)
        return [e.to_dict() for e in self.repo.events(enquiry_id)]
