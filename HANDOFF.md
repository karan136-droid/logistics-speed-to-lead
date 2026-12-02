# Handoff notes

Everything another developer needs to run, operate and change the system without the original author.

## 1. Run it

```bash
python3 --version                       # 3.10+
python3 -m leadflow check-config
python3 -m unittest discover -s tests -t .
python3 -m leadflow serve               # form at /, dashboard at /ops
```

No dependencies. Data lives in `data/` (git-ignored): `leadflow.db` (SQLite) and `notifications.jsonl` (internal notification outbox). Delete `data/` for a clean start.

## 2. Day-to-day operations

| Task | How |
|---|---|
| See what needs attention | `/ops`, **Overdue** tab first, then **New** (auto-assignment did not complete), then **Assigned**. |
| Pick up an enquiry | Open it, **Start review**. |
| Log the first reply to the customer | **Record first response** with channel and a short note. This stops the SLA clock. |
| Move work to another desk | **Reassign** with a reason. Audited. SLA clock keeps running from receipt. |
| Notification failed | Red "Notification failed" badge: **Retry owner notification**. |
| Force an SLA check | **Run SLA check now** (the server also checks every `SLA_SWEEP_SECONDS`). |
| Inspect raw data | `sqlite3 data/leadflow.db "select id,status,service,owner_id,sla_due_at from enquiries"`; audit trail in `events`. |
| Health check | `curl http://127.0.0.1:8000/api/health` |
| Live demo server | Render dashboard (service `logistics-speed-to-lead`): logs, secrets, redeploy. Setup in README section 7.1. Emails send from the Google account that owns the Apps Script relay (MailApp daily quota applies). |
| Confirmation email not sent | The confirmation screen says so and the audit trail has `acknowledgement_failed`. Check Render logs and the Apps Script executions page, then contact the customer manually. |

## 3. Change business rules

Edit `config/rules.json`, run `python3 -m leadflow check-config`, restart. See README section 3.1 for the schema and common changes. Bump `version` on each edit so enquiries record which rules routed them.

## 4. Change code safely

- Business logic: `leadflow/core/`. Keep it free of I/O and third-party imports (`PortabilityTests` enforces this).
- New storage: implement `EnquiryRepository` (`core/ports.py`); add your repo to `RepositoryContractTests.repos()` and make `tests/test_scenarios.py` run against it (copy the `SQLiteScenarios` class).
- New notifier: implement `Notifier.notify`; raise `NotificationError` on failure, never swallow it.
- New adapters are wired in one place: `leadflow/settings.py`.
- After any change: `python3 -m unittest discover -s tests -t .` and `python3 scripts/run_scenarios.py`.

Invariants to preserve:

1. A failed step must be reported as failed (`steps[...]`, `notification_status`, HTTP 503). Do not catch `StorageError` and return success.
2. Every repository write must stay idempotent (create by id; update by version + first event id).
3. Every operator action needs an `actor` and writes an event.
4. Overdue is derived from the clock, never stored.
5. The only automatic customer-facing message is the optional confirmation email (`acknowledge_enquirer`, off by default, on for the live demo). It states only the reference, service and reply-by time. Anything else to customers is sent by a person.

## 5. Troubleshooting

| Symptom | Likely cause / fix |
|---|---|
| `Configuration error: ...` on start | The message names the field. Fix `rules.json`, rerun `check-config`. |
| `503 storage_unavailable` | SQLite file locked or disk full, or Sheets quota / credentials. Check logs; the client can resubmit safely. |
| Enquiries stuck in **New** | Assignment write failed after retries. Assign from the dashboard; check storage health. |
| Dashboard asks for a token | `OPS_API_TOKEN` is set; paste it (kept in the browser session only). |
| Port in use | `PORT=8010 python3 -m leadflow serve` |
| Want to demo the retry path | `SIMULATE_WRITE_FAILURES=2 python3 -m leadflow serve`, submit an enquiry: logs show two retries, one record stored. |

## 6. Where things are documented

- README: setup, configuration, API, integration, deployment, rollback, limitations.
- `docs/architecture.md` + diagram: layers, sequence, data model, decisions.
- `docs/test-evidence.md`: scenario evidence (regenerate with `scripts/run_scenarios.py`).
- `docs/production-readiness.md`: what to do before production.
- `docs/walkthrough.md`: demo script.
- `THIRD_PARTY.md`: dependencies, licences, generated-code disclosure.
