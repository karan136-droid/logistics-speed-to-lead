"""Environment-driven settings and wiring (composition root).

This is the only module that knows which adapters exist. Every environment
variable is documented in .env.example and the README.
"""
import logging
import os
from dataclasses import dataclass

from .core import RetryPolicy, WorkflowEngine, load_rules

log = logging.getLogger("leadflow.settings")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_dotenv(path):
    """Minimal .env loader (KEY=VALUE lines) so no extra dependency is needed.
    Real environment variables always win over the file."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


@dataclass(frozen=True)
class Settings:
    host: str
    port: int
    rules_path: str
    storage_backend: str
    sqlite_path: str
    google_service_account_file: str
    google_sheet_id: str
    notifier: str
    outbox_path: str
    internal_webhook_url: str
    ops_api_token: str
    sla_sweep_seconds: int
    retry_attempts: int
    simulate_write_failures: int
    log_level: str

    @classmethod
    def from_env(cls, env_file=None):
        _load_dotenv(env_file or os.path.join(ROOT, ".env"))
        e = os.environ.get

        def path(value):
            return value if os.path.isabs(value) or value == ":memory:" else os.path.join(ROOT, value)

        return cls(
            host=e("HOST", "127.0.0.1"),
            port=int(e("PORT", "8000")),
            rules_path=path(e("RULES_PATH", "config/rules.json")),
            storage_backend=e("STORAGE_BACKEND", "sqlite").lower(),
            sqlite_path=path(e("SQLITE_PATH", "data/leadflow.db")),
            google_service_account_file=e("GOOGLE_SERVICE_ACCOUNT_FILE", ""),
            google_sheet_id=e("GOOGLE_SHEET_ID", ""),
            notifier=e("NOTIFIER", "outbox").lower(),
            outbox_path=path(e("NOTIFICATION_OUTBOX_PATH", "data/notifications.jsonl")),
            internal_webhook_url=e("INTERNAL_WEBHOOK_URL", ""),
            ops_api_token=e("OPS_API_TOKEN", ""),
            sla_sweep_seconds=int(e("SLA_SWEEP_SECONDS", "60")),
            retry_attempts=int(e("WRITE_RETRY_ATTEMPTS", "3")),
            simulate_write_failures=int(e("SIMULATE_WRITE_FAILURES", "0")),
            log_level=e("LOG_LEVEL", "INFO").upper(),
        )


def build_repository(settings):
    if settings.storage_backend == "sqlite":
        from .adapters.storage.sqlite import SQLiteRepository
        repo = SQLiteRepository(settings.sqlite_path)
    elif settings.storage_backend == "google_sheets":
        from .adapters.storage.google_sheets import GoogleSheetsRepository
        repo = GoogleSheetsRepository.from_settings(settings.google_service_account_file,
                                                    settings.google_sheet_id)
    else:
        raise ValueError(f"Unknown STORAGE_BACKEND {settings.storage_backend!r} (use sqlite or google_sheets)")
    if settings.simulate_write_failures:
        from .adapters.storage.fault_injection import FaultInjectingRepository
        log.warning("SIMULATE_WRITE_FAILURES=%d: demo mode, first writes will fail transiently",
                    settings.simulate_write_failures)
        repo = FaultInjectingRepository(repo, failures=settings.simulate_write_failures)
    return repo


def build_notifier(settings):
    if settings.notifier == "outbox":
        from .adapters.notify.outbox import OutboxFileNotifier
        return OutboxFileNotifier(settings.outbox_path)
    if settings.notifier == "webhook":
        from .adapters.notify.webhook import WebhookNotifier
        return WebhookNotifier(settings.internal_webhook_url)
    raise ValueError(f"Unknown NOTIFIER {settings.notifier!r} (use outbox or webhook)")


def build_engine(settings, clock=None):
    rules = load_rules(settings.rules_path)
    kwargs = {"retry_policy": RetryPolicy(attempts=max(1, settings.retry_attempts))}
    if clock is not None:
        kwargs["clock"] = clock
    return WorkflowEngine(build_repository(settings), build_notifier(settings), rules, **kwargs)
