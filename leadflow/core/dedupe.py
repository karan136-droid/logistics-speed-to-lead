"""Duplicate detection.

Two layers protect against storing the same enquiry twice:
1. Idempotency key: if the caller sends one (the web form sends a random key
   per form render), a repeat with the same key always returns the original
   enquiry, regardless of time.
2. Content fingerprint: SHA-256 of the normalised email + subject + message.
   A repeat within the configured duplicate window returns the original.

The fingerprint deliberately ignores whitespace, case and punctuation so
"resubmit after an error page" and double-clicks are caught.
"""
import hashlib
import re


def _norm(text):
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def fingerprint(clean):
    basis = "|".join([
        (clean.get("email") or "").lower(),
        _norm(clean.get("subject")),
        _norm(clean.get("message")),
    ])
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()
