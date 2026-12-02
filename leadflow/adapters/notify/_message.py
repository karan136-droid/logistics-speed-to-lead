"""Shared formatting of notification text (internal alerts and the enquirer
acknowledgement)."""

TITLES = {
    "assigned": "New enquiry assigned to you",
    "reassigned": "Enquiry reassigned to you",
    "sla_breached": "SLA breached: enquiry still has no first response",
    "acknowledgement": "We have received your enquiry",
}


def build_message(kind, enquiry, recipient, details):
    if kind == "acknowledgement":
        return build_acknowledgement(enquiry)
    title = TITLES.get(kind, kind)
    who = recipient.get("display_name") or recipient.get("id")
    lines = [
        f"{title} ({who})",
        f"{enquiry.id} | service: {enquiry.service} | from: {enquiry.contact_name}"
        + (f" ({enquiry.company})" if enquiry.company else ""),
        f"Respond by {enquiry.sla_due_at} (SLA {enquiry.sla_minutes} min)",
    ]
    if details.get("overdue_by_minutes") is not None:
        lines.append(f"Overdue by {details['overdue_by_minutes']} min")
    return "\n".join(lines)


def build_subject(kind, enquiry, recipient):
    if kind == "acknowledgement":
        return f"We received your enquiry ({enquiry.id})"
    return f"[{enquiry.service or 'enquiry'}] {TITLES.get(kind, kind)}: {enquiry.id}"


def build_acknowledgement(enquiry):
    """Plain, factual confirmation. It promises only what the system knows:
    the reference and the target time for a first response."""
    route = " to ".join(p for p in (enquiry.origin, enquiry.destination) if p)
    lines = [
        f"Hello {enquiry.contact_name},",
        "",
        "Thank you for contacting us. Your enquiry has been received and passed to the right team.",
        "",
        f"Reference: {enquiry.id}",
        f"Service: {enquiry.service}" + (f" ({route})" if route else ""),
        f"A specialist aims to reply by {enquiry.sla_due_at} (UTC).",
        "",
        "If you need to add anything, reply to this email and quote your reference.",
        "",
        "This is an automatic confirmation.",
    ]
    return "\n".join(lines)
