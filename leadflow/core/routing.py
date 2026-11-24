"""Owner assignment from ordered routing rules (first match wins).

Rules are evaluated top to bottom. A rule whose target owner is inactive is
skipped, so marking an owner inactive in config reroutes their work without
editing any rule. If nothing matches, the configured default owner is used.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Assignment:
    owner_id: str
    rule_id: str
    skipped: tuple = ()   # rules that matched but pointed at an inactive owner


def _contains_any(haystack, needles):
    haystack = (haystack or "").lower()
    return any(str(n).lower() in haystack for n in needles)


def rule_matches(when, enquiry_fields, service):
    for cond, value in when.items():
        if cond == "service":
            allowed = value if isinstance(value, list) else [value]
            if service not in allowed:
                return False
        elif cond == "keywords_any":
            text = " ".join(filter(None, [enquiry_fields.get("subject"), enquiry_fields.get("message")]))
            if not _contains_any(text, value):
                return False
        elif cond == "origin_contains":
            if not _contains_any(enquiry_fields.get("origin"), value):
                return False
        elif cond == "destination_contains":
            if not _contains_any(enquiry_fields.get("destination"), value):
                return False
        else:  # config loader rejects unknown conditions; be safe anyway
            return False
    return True


def assign(enquiry_fields, service, rules):
    skipped = []
    for rule in rules.routing_rules:
        if rule_matches(rule.when, enquiry_fields, service):
            owner = rules.owner(rule.assign_to)
            if owner and owner.active:
                return Assignment(owner.id, rule.id, tuple(skipped))
            skipped.append(rule.id)
    return Assignment(rules.default_owner, "default_owner", tuple(skipped))
