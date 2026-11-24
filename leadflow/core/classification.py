"""Rules-based service classification.

Order of precedence:
1. The service the enquirer selected on the form (if it is a configured service).
2. Keyword scoring over subject + message: the service with the most keyword
   hits wins; ties go to the service listed first in the config.
3. The configured fallback service.

The result always says *how* it was decided so operators can trust or
correct it.
"""
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Classification:
    service: str
    method: str      # "form_selection" | "keywords" | "fallback"
    detail: str


def _keyword_hits(text, keywords):
    hits = []
    for kw in keywords:
        pattern = r"(?<![a-z0-9])" + re.escape(kw) + r"(?![a-z0-9])"
        if re.search(pattern, text):
            hits.append(kw)
    return hits


def classify(clean, rules):
    selected = clean.get("service_requested")
    if selected and rules.service(selected):
        return Classification(selected, "form_selection", f"enquirer selected '{selected}'")

    text = " ".join(filter(None, [clean.get("subject"), clean.get("message")])).lower()
    best, best_hits = None, []
    for svc in rules.services:
        hits = _keyword_hits(text, svc.keywords)
        if len(hits) > len(best_hits):
            best, best_hits = svc, hits
    if best is not None:
        return Classification(best.id, "keywords", "matched: " + ", ".join(best_hits))

    return Classification(rules.fallback_service, "fallback", "no keywords matched")
