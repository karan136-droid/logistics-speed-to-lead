"""Error types raised by the workflow engine and its adapters.

Adapters translate their own failures into these types so the engine never
needs to know which database or notification channel is behind a port.
"""


class LeadflowError(Exception):
    """Base class for all errors in this package."""


class ConfigError(LeadflowError):
    """The rules configuration is missing, malformed or inconsistent."""


class StorageError(LeadflowError):
    """A storage operation failed and the outcome is unknown or negative."""


class TransientStorageError(StorageError):
    """A storage failure that is safe to retry (timeout, lock, network)."""


class ConflictError(StorageError):
    """Optimistic-concurrency check failed: the record changed underneath us."""


class NotFoundError(LeadflowError):
    """The requested enquiry does not exist."""


class InvalidTransitionError(LeadflowError):
    """The requested action is not allowed from the enquiry's current status."""


class ActionValidationError(LeadflowError):
    """An operator action (reassign, respond, ...) had invalid input."""

    def __init__(self, message, field=None):
        super().__init__(message)
        self.field = field


class NotificationError(LeadflowError):
    """An internal notification could not be delivered."""
