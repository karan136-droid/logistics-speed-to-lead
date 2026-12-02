"""Environment-driven settings and wiring (composition root).

This is the only module that knows which adapters exist. Every environment
variable is documented in .env.example and the README.
"""
import dataclasses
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
    google_service_account_json: str
    notifier: str
    outbox_path: str
    internal_webhook_url: str
    ops_api_token: str
    sla_sweep_seconds: int
    retry_attempts: int
    simulate_write_failures: int
    log_level: str
    cors_origins: tuple = ()
    email_transport: str = "apps_script"
    email_relay_url: str = ""
    email_relay_secret: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    email_from: str = ""
    email_reply_to: str = ""
    internal_email_override: str = ""
    acknowledge_enquirer: str = ""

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
            google_service_account_json=e("GOOGLE_SERVICE_ACCOUNT_JSON", ""),
            notifier=e("NOTIFIER", "outbox").lower(),
            outbox_path=path(e("NOTIFICATION_OUTBOX_PATH", "data/notifications.jsonl")),
            internal_webhook_url=e("INTERNAL_WEBHOOK_URL", ""),
            ops_api_token=e("OPS_API_TOKEN", ""),
            sla_sweep_seconds=int(e("SLA_SWEEP_SECONDS", "60")),
            retry_attempts=int(e("WRITE_RETRY_ATTEMPTS", "3")),
            simulate_write_failures=int(e("SIMULATE_WRITE_FAILURES", "0")),
            log_level=e("LOG_LEVEL", "INFO").upper(),
            cors_origins=tuple(o.strip().rstrip("/") for o in e("CORS_ORIGINS", "").split(",") if o.strip()),
            email_transport=e("EMAIL_TRANSPORT", "apps_script").lower(),
            email_relay_url=e("EMAIL_RELAY_URL", ""),
            email_relay_secret=e("EMAIL_RELAY_SECRET", ""),
            smtp_host=e("SMTP_HOST", ""),
            smtp_port=int(e("SMTP_PORT", "587")),
            smtp_username=e("SMTP_USERNAME", ""),
            smtp_password=e("SMTP_PASSWORD", ""),
            email_from=e("EMAIL_FROM", ""),
            email_reply_to=e("EMAIL_REPLY_TO", ""),
            internal_email_override=e("INTERNAL_EMAIL_OVERRIDE", ""),
            acknowledge_enquirer=e("ACKNOWLEDGE_ENQUIRER", "").strip().lower(),
        )


def build_repository(settings):
    if settings.storage_backend == "sqlite":
        from .adapters.storage.sqlite import SQLiteRepository
        repo = SQLiteRepository(settings.sqlite_path)
    elif settings.storage_backend == "google_sheets":
        from .adapters.storage.google_sheets import GoogleSheetsRepository
        repo = GoogleSheetsRepository.from_settings(settings.google_service_account_file,
                                                    settings.google_sheet_id,
                                                    service_account_json=settings.google_service_account_json)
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
    if settings.notifier == "email":
        from .adapters.notify.email import (AppsScriptTransport, EmailNotifier, FanOutNotifier,
                                            SmtpTransport)
        from .adapters.notify.outbox import OutboxFileNotifier
        if settings.email_transport == "apps_script":
            transport = AppsScriptTransport(settings.email_relay_url, settings.email_relay_secret)
        elif settings.email_transport == "smtp":
            transport = SmtpTransport(settings.smtp_host, settings.smtp_port, settings.smtp_username,
                                      settings.smtp_password, settings.email_from)
        else:
            raise ValueError(f"Unknown EMAIL_TRANSPORT {settings.email_transport!r} (use apps_script or smtp)")
        email = EmailNotifier(transport, settings.internal_email_override, settings.email_reply_to)
        return FanOutNotifier(email, OutboxFileNotifier(settings.outbox_path))
    raise ValueError(f"Unknown NOTIFIER {settings.notifier!r} (use outbox, webhook or email)")


def build_engine(settings, clock=None):
    rules = load_rules(settings.rules_path)
    if settings.acknowledge_enquirer in ("true", "1", "yes", "false", "0", "no"):
        # Deployment-level override of notifications.acknowledge_enquirer.
        rules = dataclasses.replace(rules, acknowledge_enquirer=settings.acknowledge_enquirer in ("true", "1", "yes"))
    kwargs = {"retry_policy": RetryPolicy(attempts=max(1, settings.retry_attempts))}
    if clock is not None:
        kwargs["clock"] = clock
    return WorkflowEngine(build_repository(settings), build_notifier(settings), rules, **kwargs)
