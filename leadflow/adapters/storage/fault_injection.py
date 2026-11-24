"""A repository wrapper that injects write failures.

Used by tests and the scenario runner to prove that retries are safe, and
optionally in a local demo via SIMULATE_WRITE_FAILURES. Never enable in
production.

mode="before": the write fails before reaching storage (nothing written).
mode="after":  the write reaches storage, then the acknowledgement is "lost"
               (the hardest case for duplicate protection).
"""
from ...core.errors import TransientStorageError


class FaultInjectingRepository:
    def __init__(self, inner, failures=0, mode="before", permanent=False):
        self.inner = inner
        self.remaining = failures
        self.mode = mode
        self.permanent = permanent
        self.attempts = 0

    def fail_next(self, failures, mode="before", permanent=False):
        self.remaining, self.mode, self.permanent = failures, mode, permanent

    def _write(self, fn, *args, **kwargs):
        self.attempts += 1
        if self.permanent or self.remaining > 0:
            if not self.permanent:
                self.remaining -= 1
            if self.mode == "after":
                fn(*args, **kwargs)
                raise TransientStorageError("simulated failure after write (acknowledgement lost)")
            raise TransientStorageError("simulated failure before write")
        return fn(*args, **kwargs)

    def create(self, enquiry, events):
        return self._write(self.inner.create, enquiry, events)

    def update(self, enquiry, events, expected_version):
        return self._write(self.inner.update, enquiry, events, expected_version)

    def __getattr__(self, name):   # reads pass straight through
        return getattr(self.inner, name)
