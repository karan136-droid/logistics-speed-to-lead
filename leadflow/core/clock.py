"""Time helpers. All timestamps are timezone-aware UTC and stored as ISO-8601.

The engine takes a clock callable so tests and demos can control time
(e.g. to prove SLA breaches) without sleeping.
"""
from datetime import datetime, timedelta, timezone


def system_clock():
    return datetime.now(timezone.utc)


class FixedClock:
    """A controllable clock for tests and scenario demos."""

    def __init__(self, start):
        if start.tzinfo is None:
            raise ValueError("FixedClock needs a timezone-aware datetime")
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, **kwargs):
        self.now = self.now + timedelta(**kwargs)
        return self.now


def to_iso(dt):
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def from_iso(value):
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def minutes_between(start, end):
    """Whole-and-fractional minutes between two datetimes, rounded to 0.1."""
    return round((end - start).total_seconds() / 60.0, 1)
