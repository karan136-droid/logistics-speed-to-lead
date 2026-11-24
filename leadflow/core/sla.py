"""SLA calculations. Pure functions of an enquiry and "now".

States:
  on_track  open, less than warning_ratio of the SLA used
  at_risk   open, warning_ratio or more of the SLA used, not yet due
  overdue   open and past the due time
  met       first response recorded at or before the due time
  breached  first response recorded after the due time
"""
from datetime import timedelta

from .clock import from_iso, to_iso, minutes_between
from .models import Status

ON_TRACK, AT_RISK, OVERDUE, MET, BREACHED = "on_track", "at_risk", "overdue", "met", "breached"


def due_at(received_at, sla_minutes):
    return to_iso(from_iso(received_at) + timedelta(minutes=sla_minutes))


def sla_state(enquiry, now, warning_ratio):
    received = from_iso(enquiry.received_at)
    due = from_iso(enquiry.sla_due_at)
    if enquiry.status == Status.RESPONDED and enquiry.first_response_at:
        responded = from_iso(enquiry.first_response_at)
        return MET if responded <= due else BREACHED
    if now > due:
        return OVERDUE
    total = (due - received).total_seconds()
    used = (now - received).total_seconds()
    if total > 0 and used / total >= warning_ratio:
        return AT_RISK
    return ON_TRACK


def sla_summary(enquiry, now, warning_ratio):
    """Derived, never-stored SLA view for APIs and dashboards."""
    state = sla_state(enquiry, now, warning_ratio)
    due = from_iso(enquiry.sla_due_at)
    received = from_iso(enquiry.received_at)
    if enquiry.first_response_at:
        elapsed = enquiry.response_minutes
    else:
        elapsed = minutes_between(received, now)
    return {
        "state": state,
        "due_at": enquiry.sla_due_at,
        "sla_minutes": enquiry.sla_minutes,
        "elapsed_minutes": elapsed,
        "minutes_remaining": None if enquiry.first_response_at else minutes_between(now, due),
        "is_breach": state in (OVERDUE, BREACHED),
    }
