"""In-memory repository. Used by unit tests and as the reference
implementation of the EnquiryRepository contract."""
import copy
import threading

from ...core.errors import ConflictError, NotFoundError


class InMemoryRepository:
    def __init__(self):
        self._enquiries = {}
        self._events = []
        self._event_ids = set()
        self._lock = threading.RLock()

    def _add_events(self, events):
        for ev in events:
            if ev.id not in self._event_ids:
                self._event_ids.add(ev.id)
                self._events.append(copy.deepcopy(ev))

    def create(self, enquiry, events):
        with self._lock:
            if enquiry.id in self._enquiries:
                return copy.deepcopy(self._enquiries[enquiry.id])
            self._enquiries[enquiry.id] = copy.deepcopy(enquiry)
            self._add_events(events)
            return copy.deepcopy(enquiry)

    def update(self, enquiry, events, expected_version):
        with self._lock:
            stored = self._enquiries.get(enquiry.id)
            if stored is None:
                raise NotFoundError(enquiry.id)
            events = list(events)
            if stored.version == enquiry.version and events and events[0].id in self._event_ids:
                # this exact update already landed (retry after a lost acknowledgement)
                self._add_events(events)
                return copy.deepcopy(stored)
            if stored.version != expected_version:
                raise ConflictError(f"{enquiry.id}: expected version {expected_version}, found {stored.version}")
            self._enquiries[enquiry.id] = copy.deepcopy(enquiry)
            self._add_events(events)
            return copy.deepcopy(enquiry)

    def get(self, enquiry_id):
        with self._lock:
            e = self._enquiries.get(enquiry_id)
            return copy.deepcopy(e) if e else None

    def find_by_idempotency_key(self, key):
        with self._lock:
            for e in self._enquiries.values():
                if e.idempotency_key == key:
                    return copy.deepcopy(e)
        return None

    def find_by_fingerprint(self, fingerprint, received_since_iso):
        with self._lock:
            matches = [e for e in self._enquiries.values()
                       if e.fingerprint == fingerprint and e.received_at >= received_since_iso]
        if not matches:
            return None
        return copy.deepcopy(max(matches, key=lambda e: e.received_at))

    def list(self, statuses=None):
        with self._lock:
            items = [copy.deepcopy(e) for e in self._enquiries.values()
                     if statuses is None or e.status in statuses]
        return sorted(items, key=lambda e: e.received_at)

    # -- snapshot support (used by the in-browser demo to persist state) --
    def snapshot(self):
        with self._lock:
            return {"enquiries": [e.to_dict() for e in self._enquiries.values()],
                    "events": [e.to_dict() for e in self._events]}

    @classmethod
    def from_snapshot(cls, data):
        from ...core.models import Enquiry, Event
        repo = cls()
        for d in (data or {}).get("enquiries", []):
            e = Enquiry.from_dict(d)
            repo._enquiries[e.id] = e
        repo._add_events(Event.from_dict(d) for d in (data or {}).get("events", []))
        return repo

    def events(self, enquiry_id):
        with self._lock:
            return [copy.deepcopy(e) for e in self._events if e.enquiry_id == enquiry_id]
