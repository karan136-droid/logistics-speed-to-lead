"""Shared formatting of internal notification text."""

TITLES = {
    "assigned": "New enquiry assigned to you",
    "reassigned": "Enquiry reassigned to you",
    "sla_breached": "SLA breached: enquiry still has no first response",
}


def build_message(kind, enquiry, recipient, details):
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
