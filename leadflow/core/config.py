"""Load and validate the rules configuration.

Everything business-specific (service categories, keywords, owners, routing
rules, SLA thresholds, required fields, duplicate window) lives in a JSON
file, so behaviour changes without touching application code. The loader
fails fast with a precise message when the file is inconsistent, so a bad
edit is caught at start-up instead of mis-routing live enquiries.
"""
import json
from dataclasses import dataclass, field
from typing import Optional

from .errors import ConfigError

KNOWN_FIELDS = (
    "contact_name", "email", "phone", "company", "subject",
    "message", "origin", "destination", "service_requested",
)

ALLOWED_CONDITIONS = ("service", "keywords_any", "origin_contains", "destination_contains")


@dataclass(frozen=True)
class Service:
    id: str
    label: str
    keywords: tuple
    sla_minutes: int


@dataclass(frozen=True)
class Owner:
    id: str
    display_name: str
    email: Optional[str]
    active: bool


@dataclass(frozen=True)
class RoutingRule:
    id: str
    when: dict
    assign_to: str


@dataclass(frozen=True)
class Rules:
    version: str
    required_fields: tuple
    min_message_length: int
    max_field_lengths: dict
    duplicate_window_hours: float
    services: tuple
    fallback_service: str
    owners: tuple
    routing_rules: tuple
    default_owner: str
    sla_default_minutes: int
    sla_warning_ratio: float
    notify_on_assignment: bool
    notify_on_sla_breach: bool
    acknowledge_enquirer: bool = False
    raw: dict = field(default_factory=dict, compare=False, repr=False)

    def service(self, service_id):
        for s in self.services:
            if s.id == service_id:
                return s
        return None

    def owner(self, owner_id):
        for o in self.owners:
            if o.id == owner_id:
                return o
        return None

    def sla_minutes_for(self, service_id):
        svc = self.service(service_id)
        return svc.sla_minutes if svc else self.sla_default_minutes

    def public_view(self):
        """Config safe to expose to the UI (no secrets live here anyway)."""
        return {
            "version": self.version,
            "required_fields": list(self.required_fields),
            "services": [
                {"id": s.id, "label": s.label, "sla_minutes": s.sla_minutes}
                for s in self.services
            ],
            "owners": [
                {"id": o.id, "display_name": o.display_name, "active": o.active}
                for o in self.owners
            ],
            "duplicate_window_hours": self.duplicate_window_hours,
            "sla_warning_ratio": self.sla_warning_ratio,
        }


def _require(cond, message):
    if not cond:
        raise ConfigError(message)


def _positive_number(value, name):
    _require(isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0,
             f"{name} must be a positive number, got {value!r}")
    return value


def parse_rules(data):
    _require(isinstance(data, dict), "rules config must be a JSON object")

    version = str(data.get("version") or "unversioned")

    intake = data.get("intake", {})
    required = tuple(intake.get("required_fields", ["contact_name", "email", "message"]))
    for f in required:
        _require(f in KNOWN_FIELDS, f"intake.required_fields: unknown field {f!r}")
    min_len = int(intake.get("min_message_length", 0))
    _require(min_len >= 0, "intake.min_message_length must be >= 0")
    max_lengths = dict(intake.get("max_field_lengths", {}))
    for k, v in max_lengths.items():
        _require(k in KNOWN_FIELDS, f"intake.max_field_lengths: unknown field {k!r}")
        _positive_number(v, f"intake.max_field_lengths.{k}")
    dup_window = _positive_number(intake.get("duplicate_window_hours", 72),
                                  "intake.duplicate_window_hours")

    sla = data.get("sla", {})
    sla_default = int(_positive_number(sla.get("default_minutes", 240), "sla.default_minutes"))
    warning_ratio = float(sla.get("warning_ratio", 0.75))
    _require(0 < warning_ratio < 1, "sla.warning_ratio must be between 0 and 1")

    services = []
    seen = set()
    for i, s in enumerate(data.get("services", [])):
        sid = s.get("id")
        _require(isinstance(sid, str) and sid, f"services[{i}] needs an 'id'")
        _require(sid not in seen, f"services: duplicate id {sid!r}")
        seen.add(sid)
        keywords = tuple(str(k).lower().strip() for k in s.get("keywords", []) if str(k).strip())
        sla_m = s.get("sla_minutes", sla_default)
        _positive_number(sla_m, f"services[{sid}].sla_minutes")
        services.append(Service(sid, s.get("label", sid), keywords, int(sla_m)))
    _require(services, "at least one service must be configured")

    fallback = data.get("fallback_service")
    _require(fallback in seen, f"fallback_service {fallback!r} must be one of the configured services")

    owners = []
    owner_ids = set()
    for i, o in enumerate(data.get("owners", [])):
        oid = o.get("id")
        _require(isinstance(oid, str) and oid, f"owners[{i}] needs an 'id'")
        _require(oid not in owner_ids, f"owners: duplicate id {oid!r}")
        owner_ids.add(oid)
        owners.append(Owner(oid, o.get("display_name", oid), o.get("email"), bool(o.get("active", True))))
    _require(owners, "at least one owner must be configured")

    default_owner = data.get("default_owner")
    _require(default_owner in owner_ids, f"default_owner {default_owner!r} is not a configured owner")
    _require(next(o for o in owners if o.id == default_owner).active,
             "default_owner must be active, otherwise unmatched enquiries cannot be assigned")

    rules = []
    rule_ids = set()
    for i, r in enumerate(data.get("routing_rules", [])):
        rid = r.get("id") or f"rule-{i + 1}"
        _require(rid not in rule_ids, f"routing_rules: duplicate id {rid!r}")
        rule_ids.add(rid)
        when = r.get("when", {}) or {}
        _require(isinstance(when, dict), f"routing_rules[{rid}].when must be an object")
        for cond, value in when.items():
            _require(cond in ALLOWED_CONDITIONS,
                     f"routing_rules[{rid}]: unknown condition {cond!r} (allowed: {', '.join(ALLOWED_CONDITIONS)})")
            if cond == "service":
                values = value if isinstance(value, list) else [value]
                for v in values:
                    _require(v in seen, f"routing_rules[{rid}]: unknown service {v!r}")
            else:
                _require(isinstance(value, list) and value, f"routing_rules[{rid}].{cond} must be a non-empty list")
        target = r.get("assign_to")
        _require(target in owner_ids, f"routing_rules[{rid}]: assign_to {target!r} is not a configured owner")
        rules.append(RoutingRule(rid, when, target))

    notif = data.get("notifications", {})

    return Rules(
        version=version,
        required_fields=required,
        min_message_length=min_len,
        max_field_lengths=max_lengths,
        duplicate_window_hours=float(dup_window),
        services=tuple(services),
        fallback_service=fallback,
        owners=tuple(owners),
        routing_rules=tuple(rules),
        default_owner=default_owner,
        sla_default_minutes=sla_default,
        sla_warning_ratio=warning_ratio,
        notify_on_assignment=bool(notif.get("notify_owner_on_assignment", True)),
        notify_on_sla_breach=bool(notif.get("notify_on_sla_breach", True)),
        acknowledge_enquirer=bool(notif.get("acknowledge_enquirer", False)),
        raw=data,
    )


def load_rules(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except FileNotFoundError:
        raise ConfigError(f"rules file not found: {path}")
    except json.JSONDecodeError as exc:
        raise ConfigError(f"rules file {path} is not valid JSON: {exc}")
    return parse_rules(data)
