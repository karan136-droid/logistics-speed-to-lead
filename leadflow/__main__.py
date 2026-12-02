"""Command line entry point.

    python -m leadflow serve          start the API, intake form and dashboard
    python -m leadflow check-config   validate config/rules.json and print a summary
    python -m leadflow sweep          flag SLA breaches once (e.g. from cron)
    python -m leadflow seed-demo      load synthetic demo enquiries into the configured store
"""
import argparse
import json
import logging
import sys
from datetime import timedelta

from .core import ConfigError, FixedClock, system_clock
from .settings import Settings, build_engine


def _seed(engine):
    from . import demo_data as d
    now = system_clock()

    def at(minutes_ago):
        engine.clock = FixedClock(now - timedelta(minutes=minutes_ago))

    at(10)
    engine.submit(d.CUSTOMS, source="web_form")
    at(190)
    engine.submit(d.WAREHOUSING, source="web_form")
    at(300)
    breach = engine.submit(d.SLA_BREACH, source="api").enquiry
    at(60)
    r = engine.submit(d.REASSIGN, source="web_form").enquiry
    at(45)
    engine.reassign(r.id, "freight-desk", "Ops Lead (demo)", "Includes a cross-border leg; freight desk owns it")
    at(400)
    g = engine.submit(d.GENERAL, source="web_form").enquiry
    at(100)
    engine.start_review(g.id, "Sales Triage (demo)")
    engine.record_response(g.id, "Sales Triage (demo)", "email", "Sent intro deck and booked a call (synthetic)")
    engine.clock = system_clock
    flagged = engine.sweep_sla()
    print(f"Seeded demo data. SLA breaches flagged: {[e.id for e in flagged]} (expected to include {breach.id})")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="leadflow", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["serve", "check-config", "sweep", "seed-demo"])
    args = parser.parse_args(argv)

    settings = Settings.from_env()
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    try:
        engine = build_engine(settings)
    except ConfigError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    if args.command == "check-config":
        r = engine.rules
        print(json.dumps({
            "rules_file": settings.rules_path, "version": r.version,
            "services": {s.id: f"{s.sla_minutes} min SLA" for s in r.services},
            "routing_rules": [f"{x.id}: {x.when or 'always'} -> {x.assign_to}" for x in r.routing_rules],
            "default_owner": r.default_owner, "storage": settings.storage_backend, "notifier": settings.notifier,
        }, indent=2))
        return 0
    if args.command == "sweep":
        flagged = engine.sweep_sla()
        print(f"Flagged {len(flagged)} SLA breach(es): {[e.id for e in flagged]}")
        return 0
    if args.command == "seed-demo":
        _seed(engine)
        return 0

    from .web.server import serve
    if settings.host not in ("127.0.0.1", "localhost") and not settings.ops_api_token:
        logging.getLogger("leadflow").warning(
            "Listening on %s without OPS_API_TOKEN: the operations API is open to your network.", settings.host)
    serve(engine, settings.host, settings.port, settings.ops_api_token, settings.sla_sweep_seconds,
          settings.cors_origins)
    return 0


if __name__ == "__main__":
    sys.exit(main())
