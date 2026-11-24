#!/usr/bin/env python3
"""Run the workflow against a REAL Google Sheet and verify what lands in it.

Prerequisites (see README section 3.3):
    pip install -r requirements-sheets.txt
    export GOOGLE_SERVICE_ACCOUNT_FILE=/path/outside/repo/key.json
    export GOOGLE_SHEET_ID=<id from the sheet URL>

    python scripts/sheets_live_check.py [--out docs/sheets-live-evidence.md]

Uses the worksheets "enquiries" and "events" (created if missing). Each run
tags its enquiries with a unique run id, so it can be repeated on the same
sheet. All data is synthetic. Nothing is sent to anyone.
"""
import argparse
import json
import os
import sys
import time
import uuid
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from leadflow import demo_data as d  # noqa: E402
from leadflow.adapters.notify.memory import RecordingNotifier  # noqa: E402
from leadflow.adapters.storage.fault_injection import FaultInjectingRepository  # noqa: E402
from leadflow.adapters.storage.google_sheets import GoogleSheetsRepository  # noqa: E402
from leadflow.core import FixedClock, RetryPolicy, WorkflowEngine, load_rules  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default=os.path.join(ROOT, "docs", "sheets-live-evidence.md"))
    parser.add_argument("--pause", type=float, default=1.0, help="seconds between steps (stay under Sheets quota)")
    args = parser.parse_args()

    key_file = os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE")
    sheet_id = os.environ.get("GOOGLE_SHEET_ID")
    if not key_file or not sheet_id:
        print("Set GOOGLE_SERVICE_ACCOUNT_FILE and GOOGLE_SHEET_ID first.", file=sys.stderr)
        return 2

    repo = GoogleSheetsRepository.from_settings(key_file, sheet_id)
    run = uuid.uuid4().hex[:6]
    clock = FixedClock(datetime.now(timezone.utc).replace(microsecond=0))
    engine = WorkflowEngine(repo, RecordingNotifier(), load_rules(os.path.join(ROOT, "config", "rules.json")),
                            clock=clock, retry_policy=RetryPolicy(attempts=5, base_delay_seconds=2, max_delay_seconds=20))
    results = []

    def check(name, ok, detail=""):
        results.append((name, bool(ok), detail))
        print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail}")
        time.sleep(args.pause)

    def tagged(p):
        q = dict(p)
        q["email"] = q["email"].replace("@", f"+{run}@") if q.get("email") and "@" in q["email"] else q.get("email")
        return q

    def rows():
        return len(repo.ws.get_all_values()) - 1

    start_rows = rows()

    r1 = engine.submit(tagged(d.CUSTOMS), source="web_form", idempotency_key=f"live-{run}-1")
    check("1. customs enquiry stored and routed", r1.outcome == "created" and r1.enquiry.owner_id == "customs-desk",
          f"{r1.enquiry.id} -> {r1.enquiry.owner_id}")

    r2 = engine.submit(tagged(d.WAREHOUSING), source="web_form")
    check("2. warehousing enquiry stored and routed", r2.outcome == "created" and r2.enquiry.owner_id == "warehousing-desk",
          f"{r2.enquiry.id} -> {r2.enquiry.owner_id}")

    before = rows()
    r3 = engine.submit(d.MISSING_INFO)
    check("3. missing information rejected, no row written", r3.outcome == "rejected" and rows() == before,
          ", ".join(p["field"] for p in r3.problems))

    before = rows()
    r4a = engine.submit(tagged(d.CUSTOMS), idempotency_key=f"live-{run}-1")
    r4b = engine.submit(tagged(d.CUSTOMS))
    check("4. duplicates return the original, no new row",
          r4a.outcome == r4b.outcome == "duplicate" and r4a.enquiry.id == r1.enquiry.id and rows() == before,
          f"duplicate_count={repo.get(r1.enquiry.id).duplicate_count}")

    r5 = engine.submit(tagged(d.SLA_BREACH))
    clock.advance(minutes=121)
    flagged = [e.id for e in engine.sweep_sla()]
    stored5 = repo.get(r5.enquiry.id)
    check("5. SLA breach flagged and written to the sheet",
          r5.enquiry.id in flagged and stored5.sla_breached_at is not None, f"sla_breached_at={stored5.sla_breached_at}")

    r6 = engine.submit(tagged(d.REASSIGN))
    engine.reassign(r6.enquiry.id, "freight-desk", "Ops Lead (live check)", "Cross-border leg; freight desk owns it")
    ev = [e for e in repo.events(r6.enquiry.id) if e.type == "reassigned"]
    check("6. reassignment stored with audit event",
          repo.get(r6.enquiry.id).owner_id == "freight-desk" and len(ev) == 1 and ev[0].actor == "Ops Lead (live check)",
          json.dumps(ev[0].details) if ev else "")

    clock.advance(minutes=5)
    done = engine.record_response(r1.enquiry.id, "Customs Analyst (live check)", "email", "Synthetic reply")
    check("Response recorded, time to first response stored",
          repo.get(r1.enquiry.id).response_minutes == done.response_minutes, f"{done.response_minutes} min")

    flaky = FaultInjectingRepository(repo, failures=1, mode="after")
    engine.repo = flaky
    before = rows()
    r7 = engine.submit(tagged(d.GENERAL), idempotency_key=f"live-{run}-7")
    engine.repo = repo
    check("Lost write acknowledgement retried without a duplicate row", r7.outcome == "created" and rows() == before + 1,
          f"write attempts={flaky.attempts}")

    passed = sum(ok for _, ok, _ in results)
    lines = ["# Google Sheets live check", "",
             f"Run `{run}` at {datetime.now(timezone.utc).isoformat(timespec='seconds')} against a real Google Sheet "
             f"(id not recorded here). Rows before: {start_rows}, after: {rows()}.", "",
             f"**Result: {passed}/{len(results)} checks passed.**", "", "| Check | Result | Detail |", "|---|---|---|"]
    lines += [f"| {n} | {'PASS' if ok else 'FAIL'} | {det.replace('|', '/')} |" for n, ok, det in results]
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print(f"\n{passed}/{len(results)} passed. Evidence written to {os.path.relpath(args.out, ROOT)}")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
