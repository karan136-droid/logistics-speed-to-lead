"""Bounded retry with exponential backoff for transient storage failures.

Only TransientStorageError is retried. Everything else (conflicts, bad data,
programming errors) surfaces immediately. Retrying is safe because every
repository write is idempotent on the enquiry id / version (see ports.py).
"""
import logging
import time
from dataclasses import dataclass

from .errors import TransientStorageError

log = logging.getLogger("leadflow.retry")


@dataclass(frozen=True)
class RetryPolicy:
    attempts: int = 3
    base_delay_seconds: float = 0.2
    max_delay_seconds: float = 2.0


def call_with_retry(fn, policy, sleep=time.sleep, on_retry=None):
    attempt = 0
    while True:
        attempt += 1
        try:
            return fn()
        except TransientStorageError as exc:
            if attempt >= policy.attempts:
                log.error("write failed after %d attempts: %s", attempt, exc)
                raise
            delay = min(policy.base_delay_seconds * (2 ** (attempt - 1)), policy.max_delay_seconds)
            log.warning("transient write failure (attempt %d/%d): %s; retrying in %.2fs",
                        attempt, policy.attempts, exc, delay)
            if on_retry:
                on_retry(attempt, exc)
            sleep(delay)
