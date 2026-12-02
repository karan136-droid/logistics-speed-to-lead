"""Plain data records used by the engine and every adapter.

Records are dataclasses with JSON-friendly fields (strings, numbers, bools,
dicts) so any storage adapter can persist them without custom serialisers.
"""
from dataclasses import dataclass, field, asdict, fields
from typing import Optional


class Status:
    NEW = "new"                # stored and validated, not yet assigned
    ASSIGNED = "assigned"      # owner assigned, waiting for internal review
    IN_REVIEW = "in_review"    # owner has picked it up
    RESPONDED = "responded"    # first response recorded (completed)

    ALL = (NEW, ASSIGNED, IN_REVIEW, RESPONDED)
    OPEN = (NEW, ASSIGNED, IN_REVIEW)


class NotificationStatus:
    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"


class EventType:
    RECEIVED = "received"
    CLASSIFIED = "classified"
    ASSIGNED = "assigned"
    ASSIGNMENT_FAILED = "assignment_failed"
    NOTIFIED = "owner_notified"
    NOTIFICATION_FAILED = "notification_failed"
    DUPLICATE_SUBMISSION = "duplicate_submission"
    REVIEW_STARTED = "review_started"
    REASSIGNED = "reassigned"
    RESPONSE_RECORDED = "response_recorded"
    SLA_BREACHED = "sla_breached"
    ENQUIRER_ACKNOWLEDGED = "enquirer_acknowledged"
    ACKNOWLEDGEMENT_FAILED = "acknowledgement_failed"


@dataclass
class Enquiry:
    id: str
    received_at: str
    source: str
    fingerprint: str
    contact_name: str
    email: str
    message: str
    phone: Optional[str] = None
    company: Optional[str] = None
    subject: Optional[str] = None
    origin: Optional[str] = None
    destination: Optional[str] = None
    service_requested: Optional[str] = None
    idempotency_key: Optional[str] = None

    service: Optional[str] = None
    classification_method: Optional[str] = None
    classification_detail: Optional[str] = None

    status: str = Status.NEW
    owner_id: Optional[str] = None
    assignment_rule: Optional[str] = None

    sla_minutes: Optional[int] = None
    sla_due_at: Optional[str] = None
    sla_breached_at: Optional[str] = None

    review_started_at: Optional[str] = None
    first_response_at: Optional[str] = None
    response_minutes: Optional[float] = None
    response_channel: Optional[str] = None
    response_note: Optional[str] = None

    notification_status: Optional[str] = None
    notification_error: Optional[str] = None

    duplicate_count: int = 0
    config_version: Optional[str] = None
    version: int = 1
    updated_at: Optional[str] = None

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, data):
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in names})


@dataclass
class Event:
    id: str
    enquiry_id: str
    at: str
    type: str
    actor: str
    details: dict = field(default_factory=dict)

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, data):
        names = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in names})
