"""Validate and normalise a raw enquiry payload.

Returns the cleaned fields plus a list of problems. Every problem carries a
`next_action` sentence so the form, the API caller or an operator knows
exactly what to do to unblock the enquiry. If there are any problems the
engine stops the flow and stores nothing.
"""
import re

from .config import KNOWN_FIELDS

EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$")
NOT_SURE_VALUES = ("", "not_sure", "unsure", "other", "unknown")

FIELD_LABELS = {
    "contact_name": "Contact name",
    "email": "Email",
    "phone": "Phone",
    "company": "Company",
    "subject": "Subject",
    "message": "Message",
    "origin": "Origin",
    "destination": "Destination",
    "service_requested": "Service",
}


def _problem(field, code, message, next_action):
    return {"field": field, "code": code, "message": message, "next_action": next_action}


def _clean_text(value, multiline=False):
    value = value.replace("\x00", "").strip()
    if multiline:
        # normalise line endings and squeeze runs of spaces, keep paragraphs
        value = value.replace("\r\n", "\n").replace("\r", "\n")
        value = "\n".join(re.sub(r"[ \t]+", " ", line).strip() for line in value.split("\n"))
        value = re.sub(r"\n{3,}", "\n\n", value)
    else:
        value = re.sub(r"\s+", " ", value)
    return value


def normalise_phone(value):
    has_plus = value.strip().startswith("+")
    digits = re.sub(r"\D", "", value)
    return ("+" if has_plus else "") + digits, len(digits)


def validate_and_normalise(payload, rules):
    """Return (clean: dict, problems: list[dict])."""
    problems = []
    clean = {}

    if not isinstance(payload, dict):
        return {}, [_problem(None, "invalid_payload", "The enquiry must be a JSON object.",
                             "Send the enquiry as a JSON object with named fields.")]

    for name in KNOWN_FIELDS:
        raw = payload.get(name)
        if raw is None:
            continue
        if isinstance(raw, (int, float)) and not isinstance(raw, bool) and name == "phone":
            raw = str(raw)
        if not isinstance(raw, str):
            problems.append(_problem(name, "invalid_type", f"{FIELD_LABELS[name]} must be text.",
                                     f"Re-send {FIELD_LABELS[name].lower()} as plain text."))
            continue
        value = _clean_text(raw, multiline=(name == "message"))
        if value:
            clean[name] = value

    for name in rules.required_fields:
        if not clean.get(name) and not any(p["field"] == name for p in problems):
            problems.append(_problem(name, "missing", f"{FIELD_LABELS[name]} is required.",
                                     f"Ask the enquirer for their {FIELD_LABELS[name].lower()} and resubmit."))

    for name, limit in rules.max_field_lengths.items():
        if name in clean and len(clean[name]) > limit:
            problems.append(_problem(name, "too_long",
                                     f"{FIELD_LABELS[name]} is {len(clean[name])} characters; the limit is {limit}.",
                                     f"Shorten {FIELD_LABELS[name].lower()} to {limit} characters or fewer."))

    if "email" in clean:
        clean["email"] = clean["email"].lower()
        if not EMAIL_RE.match(clean["email"]):
            problems.append(_problem("email", "invalid", "Email address is not valid.",
                                     "Correct the email address (e.g. name@company.example) and resubmit."))

    if "phone" in clean:
        normalised, digit_count = normalise_phone(clean["phone"])
        if digit_count < 7 or digit_count > 15:
            problems.append(_problem("phone", "invalid", "Phone number must contain 7 to 15 digits.",
                                     "Correct the phone number including country code, or leave it blank."))
        else:
            clean["phone"] = normalised

    if "message" in clean and rules.min_message_length and len(clean["message"]) < rules.min_message_length:
        problems.append(_problem("message", "too_short",
                                 f"Message must be at least {rules.min_message_length} characters.",
                                 "Ask the enquirer to describe the goods, route or service needed."))

    if "service_requested" in clean:
        value = clean["service_requested"].lower().replace(" ", "_")
        if value in NOT_SURE_VALUES:
            clean.pop("service_requested")
        elif rules.service(value) is None:
            allowed = ", ".join(s.id for s in rules.services)
            problems.append(_problem("service_requested", "invalid",
                                     f"Service {clean['service_requested']!r} is not offered.",
                                     f"Choose one of: {allowed}, or leave it blank to auto-classify."))
        else:
            clean["service_requested"] = value

    return clean, problems
