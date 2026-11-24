"""Interfaces (ports) the engine depends on. Adapters implement these.

Any storage backend (SQLite, Google Sheets, Postgres, an ORM, ...) can be
plugged in by implementing EnquiryRepository; any notification channel by
implementing Notifier. The engine never imports an adapter.
"""
from typing import Iterable, List, Optional, Protocol

from .models import Enquiry, Event


class EnquiryRepository(Protocol):
    def create(self, enquiry: Enquiry, events: Iterable[Event]) -> Enquiry:
        """Insert a new enquiry and its events atomically.

        MUST be idempotent on enquiry.id: if a record with the same id already
        exists (e.g. the first attempt committed but the acknowledgement was
        lost), return the stored record instead of inserting a second row.
        Raise TransientStorageError for retryable failures.
        """

    def update(self, enquiry: Enquiry, events: Iterable[Event], expected_version: int) -> Enquiry:
        """Replace the stored enquiry if its version equals expected_version.

        Store `enquiry` (whose version is expected_version + 1) and append
        events atomically. Raise ConflictError if the version moved on, and
        NotFoundError if the id does not exist. MUST be idempotent: if the
        stored version already equals enquiry.version AND the first event of
        this update is already stored (event ids are unique per update), the
        update landed on an earlier attempt: return success. A matching
        version without that event is a genuine conflict.
        """

    def get(self, enquiry_id: str) -> Optional[Enquiry]: ...

    def find_by_idempotency_key(self, key: str) -> Optional[Enquiry]: ...

    def find_by_fingerprint(self, fingerprint: str, received_since_iso: str) -> Optional[Enquiry]:
        """Most recent enquiry with this fingerprint received at/after the time."""

    def list(self, statuses: Optional[Iterable[str]] = None) -> List[Enquiry]: ...

    def events(self, enquiry_id: str) -> List[Event]: ...


class Notifier(Protocol):
    def notify(self, kind: str, enquiry: Enquiry, recipient: dict, details: dict) -> None:
        """Deliver an INTERNAL notification (never customer-facing).

        Raise NotificationError on failure; the engine records the failure
        honestly on the enquiry instead of pretending it was sent.
        """
