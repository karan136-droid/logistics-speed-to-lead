# Logistics Enquiry & Speed-to-Lead Automation

A small, modular system that takes a logistics enquiry from a website form or API call, validates and normalises it, classifies the service (customs, freight, warehousing, transportation, or general), assigns an internal owner using configurable rules, stores it once, measures the time to first response and flags enquiries that breach a configurable SLA.

```
New enquiry → Validation → Service classification → Owner assignment → Internal review → Response recorded → SLA tracked
```

- **Zero third-party dependencies** for the default setup (Python standard library + SQLite). Clone and run.
- **Workflow core is portable**: `leadflow/core` has no I/O, no framework and no third-party imports (a test enforces this).
- **All business rules live in [`config/rules.json`](config/rules.json)**: services, keywords, owners, routing rules, SLA thresholds, required fields, duplicate window.
- **Honest status**: every response reports each workflow step as `ok`, `failed` or `skipped`. A failed step is never shown as successful.
- **Synthetic data only** (`*.example.test` addresses, "Sample Contact A", "Example Importer Ltd").

**Live demo (no install): https://karan136-droid.github.io/logistics-speed-to-lead/** — the form and dashboard talk to the deployed Python server, so each submission is written to the Google Sheet below, the enquirer gets a confirmation email and the assigned desk gets an alert. An offline sandbox with a time-travel clock is linked from the demo bar (see [section 1.1](#11-live-browser-demo)).

| | |
|---|---|
| Architecture and data flow (one page) | [docs/architecture.png](docs/architecture.png) ([SVG](docs/architecture.svg), [notes](docs/architecture.md)) |
| Test evidence for the six scenarios | [docs/test-evidence.md](docs/test-evidence.md) |
| Five-minute walkthrough script | [docs/walkthrough.md](docs/walkthrough.md) |
| Improvements before production | [docs/production-readiness.md](docs/production-readiness.md) |
| Handoff notes for the next developer | [HANDOFF.md](HANDOFF.md) |
| Third-party libraries, licences, generated code | [THIRD_PARTY.md](THIRD_PARTY.md) |
| Live test Google Sheet (written by the app) | https://docs.google.com/spreadsheets/d/1NYHvCHO-ySmfYQLC_KjACNRSA3tjGSFPRWZAkU6RKFw/edit?usp=sharing ([live check evidence](docs/sheets-live-evidence.md)) |
| Demo video | _Add link here after recording_ (script in [docs/walkthrough.md](docs/walkthrough.md)) |

![Operations dashboard showing an overdue enquiry](docs/screenshots/ops-overdue-detail.png)

---

Live server: https://logistics-speed-to-lead.onrender.com (form at `/`, operations at `/ops`).

## 1. Quick start (local, about 2 minutes)

Requirements: **Python 3.10 or newer**. Nothing to install.

```bash
git clone https://github.com/karan136-droid/logistics-speed-to-lead.git
cd logistics-speed-to-lead

python3 -m leadflow check-config      # validates config/rules.json and prints the routing table
python3 -m unittest discover -s tests -t .   # 70 tests, about 5 seconds
python3 scripts/run_scenarios.py      # the six required scenarios through the HTTP API, writes docs/test-evidence.md

python3 -m leadflow seed-demo         # optional: synthetic enquiries incl. one overdue and one completed
python3 -m leadflow serve             # http://127.0.0.1:8000
```

Open:

- **http://127.0.0.1:8000/**: sample website enquiry form
- **http://127.0.0.1:8000/ops**: operations dashboard (new / assigned / overdue / completed)

On Windows use `py` instead of `python3`. To start again from an empty database, stop the server and delete the `data/` folder.

Optional: `cp .env.example .env` to change port, storage, notifier or token. Defaults work without a `.env`.

### 1.1 Live browser demo

https://karan136-droid.github.io/logistics-speed-to-lead/ is a static GitHub Pages site built by `scripts/build_site.py` and deployed by `.github/workflows/ci-pages.yml` on every push to `main` (after the tests pass). It has two parts:

**Live system (site root).** When [`deploy/site.json`](deploy/site.json) has an `api_base`, the pages send their `/api/...` calls to the deployed server ([section 7.1](#71-free-live-demo-render--google-sheets--email)). Submissions go to the real Google Sheet, emails really go out, and after sending the form is replaced by a confirmation screen with the reference, the desk, the reply-by time and whether the confirmation email was sent. Free hosting sleeps when idle; the demo bar says so while it wakes, and `.github/workflows/keepalive.yml` pings it every 10 minutes.

**Offline sandbox (`sandbox/`, or the site root when no `api_base` is set).**

- It serves the same form and dashboard, and runs the **unmodified `leadflow` package** in the browser with [Pyodide](https://pyodide.org) (CPython compiled to WebAssembly). The pages' `/api/...` calls are answered by `leadflow.web.api.handle`, the same function the Python server uses.
- Adapters differ only: in-memory storage saved to the visitor's `localStorage`, and a recording notifier (shown under **Internal notifications**). Each visitor has a private sandbox; nothing is sent anywhere.
- A demo bar adds **Clock +30 min / +2 h** (fast-forward to see SLA breaches), **Load sample data** (covers all six scenarios) and **Reset demo**.
- Build locally: `python3 scripts/build_site.py` then `python3 -m http.server -d site 8080` (loads Pyodide from the jsDelivr CDN; CI self-hosts it with `--pyodide`).

The demo is for showing the workflow. The deployable service is the Python server above (SQLite or Google Sheets).

---

## 2. How it works

| Step | What happens | Where |
|---|---|---|
| Intake | Form or API posts JSON (or `application/x-www-form-urlencoded`) to `POST /api/enquiries`. The form sends an `Idempotency-Key` that is unique per form fill. | `web/server.py`, `web/static/form.js` |
| Validation | Trims and normalises text, lower-cases email, normalises phone to `+digits`, checks required fields, lengths, email/phone format and service choice. **Any problem stops the flow**: HTTP 422, nothing stored, each problem has a `next_action`. | `core/validation.py` |
| Duplicate protection | Same idempotency key → always the original. Otherwise SHA-256 fingerprint of email + subject + message (case, spacing and punctuation ignored) within `duplicate_window_hours`. Duplicates return HTTP 200 with the original id, increment `duplicate_count` and add an audit event. | `core/dedupe.py`, `core/engine.py` |
| Classification | Form selection wins; otherwise keyword scoring (whole-word matches, most hits wins, ties go to the first service in config); otherwise the fallback service. The method and matched keywords are stored. | `core/classification.py` |
| Store | Enquiry saved with status `new`, received time, SLA minutes and due time, config version. Enquiry and its audit events are written in one transaction. | `adapters/storage/*` |
| Assignment | Ordered routing rules, first match wins; rules pointing at an inactive owner are skipped; otherwise `default_owner`. Status becomes `assigned`. | `core/routing.py` |
| Owner notification | Internal only (outbox file by default, optional team-chat webhook). Outcome stored as `sent` or `failed`; failed ones can be retried from the dashboard. Never contacts the enquirer. | `adapters/notify/*` |
| Internal review | Owner clicks **Start review** (`in_review`). | dashboard / `POST .../review` |
| Response recorded | **Record first response** (channel + note). Stores `first_response_at` and `response_minutes`; status `responded` (= completed). | `POST .../response` |
| Reassignment | Any open enquiry, by a named person, with a required reason. Audit event stores who, when, from, to, previous status and reason. The SLA clock is not reset. | `POST .../reassign` |
| SLA tracking | `due = received_at + service sla_minutes`. States: `on_track`, `at_risk` (past `warning_ratio`), `overdue` (open and past due), `met`, `breached`. A sweeper (every `SLA_SWEEP_SECONDS`, or `python -m leadflow sweep` from cron) flags each breach once and sends an internal escalation. | `core/sla.py`, `engine.sweep_sla` |

Statuses: `new → assigned → in_review → responded`. "Overdue" is calculated from the clock and never stored, so it cannot go stale.

### Safe retry and honest status

- Transient storage errors (SQLite lock, Sheets 429/5xx, network) are retried with exponential backoff (`WRITE_RETRY_ATTEMPTS`, default 3).
- Writes are **idempotent**: `create` is keyed by the enquiry id generated before the first attempt, `update` uses an optimistic version number plus the unique id of the update's first audit event. If a write committed but the acknowledgement was lost, the retry recognises it and does not write again.
- If storing fails after all retries, the API returns **HTTP 503 "NOT saved"** and the form tells the user it is safe to press Send again. The idempotency key then makes the resubmission land exactly once.
- If the enquiry is stored but the **assignment** write fails, the response says so (`steps.assigned.status = "failed"`), the enquiry stays in the **New** queue with next action "Assign an owner", and an operator can assign it from the dashboard.
- Tests prove each of these paths (`tests/test_reliability.py`, `tests/test_http_api.py`, scenario "Extra" in the evidence).

---

## 3. Configuration

### 3.1 Rules (`config/rules.json`), no code changes needed

```jsonc
{
  "version": "2026-11-24.1",                 // stored on each enquiry for traceability
  "intake": {
    "required_fields": ["contact_name", "email", "message"],
    "min_message_length": 20,
    "max_field_lengths": { "message": 5000, "...": 0 },
    "duplicate_window_hours": 72
  },
  "services": [
    { "id": "customs", "label": "Customs clearance", "keywords": ["customs", "duty", "hs code"], "sla_minutes": 60 }
  ],
  "fallback_service": "general",             // used when no keyword matches
  "owners": [
    { "id": "customs-desk", "display_name": "Customs Desk", "email": "customs-desk@example.test", "active": true }
  ],
  "routing_rules": [                         // evaluated top to bottom, first match wins
    { "id": "freight-air", "when": { "service": "freight", "keywords_any": ["air", "awb"] }, "assign_to": "freight-air-desk" },
    { "id": "customs-all", "when": { "service": "customs" }, "assign_to": "customs-desk" }
  ],
  "default_owner": "sales-triage",           // when no rule matches; must be active
  "sla": { "default_minutes": 240, "warning_ratio": 0.75 },
  "notifications": { "notify_owner_on_assignment": true, "notify_on_sla_breach": true }
}
```

Routing conditions (all conditions in a rule must match): `service` (id or list of ids), `keywords_any` (in subject or message), `origin_contains`, `destination_contains` (case-insensitive substring lists). An empty `when` matches everything.

Common changes:

| Want to... | Edit |
|---|---|
| Change the customs SLA to 30 minutes | `services[customs].sla_minutes` |
| Send customs enquiries from one port to a different desk | add a rule above `customs-all` with `"origin_contains": ["port a"]` |
| Take an owner out of rotation | set the owner's `"active": false` (their rules are skipped and fall through) |
| Add a new service | add to `services`, add a rule, optionally add to the form (it loads services from `/api/config`) |

After editing, run `python3 -m leadflow check-config` (it fails with a precise message, e.g. `routing_rules[customs-all]: assign_to 'x' is not a configured owner`) and restart the server. Existing enquiries keep the SLA they were created with.

### 3.2 Environment variables

All are optional; defaults give a local SQLite setup. See [`.env.example`](.env.example).

| Variable | Default | Purpose |
|---|---|---|
| `HOST` | `127.0.0.1` | Bind address. Use `0.0.0.0` only behind a reverse proxy with `OPS_API_TOKEN` set. |
| `PORT` | `8000` | HTTP port. |
| `RULES_PATH` | `config/rules.json` | Rules file (relative to repo root or absolute). |
| `STORAGE_BACKEND` | `sqlite` | `sqlite` or `google_sheets`. |
| `SQLITE_PATH` | `data/leadflow.db` | SQLite database file (created automatically, git-ignored). |
| `GOOGLE_SERVICE_ACCOUNT_FILE` | | Path to a Google service-account JSON key (**secret**, keep outside the repo). Sheets only. |
| `GOOGLE_SHEET_ID` | | Spreadsheet id of the test sheet. Sheets only. |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | | The key file's JSON **contents**, for hosts without a persistent disk (**secret**). Used instead of the file when set. |
| `NOTIFIER` | `outbox` | `outbox` (local JSON-lines file), `webhook`, or `email` (real emails, plus a local outbox copy). |
| `NOTIFICATION_OUTBOX_PATH` | `data/notifications.jsonl` | Outbox file for internal notifications. |
| `INTERNAL_WEBHOOK_URL` | | Internal team-chat incoming webhook (**secret**). Webhook only. |
| `EMAIL_TRANSPORT` | `apps_script` | Email only. `apps_script` (HTTPS relay, [`deploy/apps_script_mailer.gs`](deploy/apps_script_mailer.gs); works where SMTP is blocked) or `smtp`. |
| `EMAIL_RELAY_URL`, `EMAIL_RELAY_SECRET` | | Apps Script web-app URL and shared secret (**secret**). |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `EMAIL_FROM` | `587` | SMTP with STARTTLS (password is **secret**). |
| `EMAIL_REPLY_TO` | | Reply-to address on the customer confirmation. |
| `INTERNAL_EMAIL_OVERRIDE` | | Demo: send every desk alert to this inbox (owners in `rules.json` use placeholder addresses). The intended desk stays in the subject. |
| `ACKNOWLEDGE_ENQUIRER` | | `true`/`false` overrides `notifications.acknowledge_enquirer` (confirmation email to the enquirer, off by default). |
| `CORS_ORIGINS` | | Comma-separated browser origins allowed to call the API (e.g. `https://<user>.github.io`). |
| `OPS_API_TOKEN` | | When set, operations endpoints require `Authorization: Bearer <token>`; the dashboard asks for it. Intake, health and config stay public. |
| `SLA_SWEEP_SECONDS` | `60` | Background SLA check interval; `0` disables it (then run `python -m leadflow sweep` on a schedule). |
| `WRITE_RETRY_ATTEMPTS` | `3` | Attempts per storage write before reporting failure. |
| `SIMULATE_WRITE_FAILURES` | `0` | **Demo only.** First N writes fail transiently, to show safe retry live. |
| `LOG_LEVEL` | `INFO` | Python logging level. |

### 3.3 Mock and provider configuration

| Concern | Default (mock, no accounts) | Real provider |
|---|---|---|
| Storage | SQLite file `data/leadflow.db` | Google Sheets: `pip install -r requirements-sheets.txt`, create a test spreadsheet, create a service account in a Google Cloud project, share the sheet with the service-account email (Editor), set `STORAGE_BACKEND=google_sheets`, `GOOGLE_SERVICE_ACCOUNT_FILE`, `GOOGLE_SHEET_ID`. Worksheets `enquiries` and `events` are created with headers on first run. Google Sheets API usage at this scale is free; no paid infrastructure needed. |
| Notifications | Outbox file `data/notifications.jsonl` | `NOTIFIER=webhook` + `INTERNAL_WEBHOOK_URL` (any endpoint accepting `{"text": "..."}`, e.g. a Slack or Google Chat incoming webhook), or `NOTIFIER=email` with the Apps Script relay or SMTP. Desk alerts carry the customer's details and use the customer as reply-to. The optional enquirer confirmation contains only the reference, service and reply-by time. |
| Clock | System UTC clock | Tests and the scenario runner inject `FixedClock` to make SLA timing deterministic. |
| Failure injection | Off | `SIMULATE_WRITE_FAILURES=N` or `FaultInjectingRepository` in tests. |

The Google Sheets adapter is covered by tests against a fake worksheet (`tests/test_google_sheets_adapter.py`), including 429 retry, partial writes, permission errors and formula-injection safety. It has also been run against a real Google Sheet (8/8 checks passed, including recovery from a real Sheets `429` read-quota error); see [docs/sheets-live-evidence.md](docs/sheets-live-evidence.md). To repeat the check, run `python3 scripts/sheets_live_check.py` with the two variables set; it runs the scenarios against the live sheet and writes `docs/sheets-live-evidence.md`.

---

## 4. API and module interface

### 4.1 HTTP API

| Method & path | Body | Success | Errors |
|---|---|---|---|
| `POST /api/enquiries` | enquiry fields (below), header `Idempotency-Key` optional | `201` created, `200` duplicate | `422` rejected with `problems[]`, `503` not stored |
| `GET /api/enquiries?view=new\|assigned\|overdue\|completed\|all` | | list + counts | `422` unknown view |
| `GET /api/enquiries/{id}` | | enquiry + audit history | `404` |
| `POST /api/enquiries/{id}/review` | `{actor}` | `200` | `409` wrong status, `422` missing actor |
| `POST /api/enquiries/{id}/response` | `{actor, channel: email\|phone\|meeting\|other, note?}` | `200` | `409`, `422` |
| `POST /api/enquiries/{id}/reassign` | `{actor, owner_id, reason}` | `200` | `409` completed, `422` unknown/inactive owner or missing reason |
| `POST /api/enquiries/{id}/retry-notification` | `{actor}` | `200` | `409` not failed |
| `POST /api/sla/sweep` | | `{flagged: [ids]}` | |
| `GET /api/summary` | | queue counts | |
| `GET /api/config` | | services, owners, SLA (public view) | |
| `GET /api/health` | | `{status: ok}` (proves storage is readable) | `503` |

Enquiry fields: `contact_name`, `email`, `phone`, `company`, `subject`, `message`, `origin`, `destination`, `service_requested` (a service id, or blank / `not_sure` to auto-classify). Unknown fields are ignored.

Example:

```bash
curl -s -X POST http://127.0.0.1:8000/api/enquiries \
  -H 'Content-Type: application/json' -H 'Idempotency-Key: crm-lead-0001' \
  --data @examples/payloads/customs_valid.json
```

More in [`examples/curl_demo.sh`](examples/curl_demo.sh) and [`examples/payloads/`](examples/payloads/).

### 4.2 Python module interface (embedding the core)

```python
from leadflow.core import WorkflowEngine, load_rules

engine = WorkflowEngine(repository=my_repo, notifier=my_notifier, rules=load_rules("rules.json"))

result = engine.submit(payload_dict, source="api", idempotency_key="optional")
#   result.outcome  -> "created" | "duplicate" | "rejected"
#   result.enquiry  -> Enquiry dataclass (None when rejected)
#   result.problems -> [{field, code, message, next_action}]
#   result.steps    -> {"validation": {"status": "ok"}, "stored": ..., "assigned": ..., "owner_notified": ...}

engine.start_review(enquiry_id, actor)
engine.record_response(enquiry_id, actor, channel, note="")
engine.reassign(enquiry_id, new_owner_id, actor, reason)
engine.retry_notification(enquiry_id, actor)
engine.sweep_sla()                     # -> newly flagged enquiries
engine.list_view("overdue")            # -> dicts with derived SLA + next_action
engine.describe(enquiry); engine.history(enquiry_id); engine.counts()
```

Ports to implement (see [`leadflow/core/ports.py`](leadflow/core/ports.py) for the exact contract):

- `EnquiryRepository`: `create`, `update` (optimistic version, idempotent), `get`, `find_by_idempotency_key`, `find_by_fingerprint`, `list`, `events`. Raise `TransientStorageError` for retryable failures.
- `Notifier`: `notify(kind, enquiry, recipient, details)`; raise `NotificationError` on failure.

Errors: `ActionValidationError` (bad operator input, has `.field`), `InvalidTransitionError`, `NotFoundError`, `ConflictError`, `StorageError`, `ConfigError`.

### 4.3 Integration steps into another application

1. Copy `leadflow/core/` (and optionally `leadflow/adapters/`) into the host project. No dependencies to add.
2. Copy `config/rules.json` and replace services, owners and rules with the host's own.
3. Use an existing adapter or implement `EnquiryRepository` over the host database (the in-memory adapter, about 80 lines, is the reference implementation; run `RepositoryContractTests` against yours).
4. Implement `Notifier` over the host's internal messaging.
5. Call `engine.submit(...)` from the host's form handler or webhook, and map `outcome` to the host's responses (`rejected` → show `problems`, `duplicate` → show the original reference).
6. Schedule `engine.sweep_sla()` (cron, Celery beat, etc.).
7. Build the host's own UI on `list_view`, `describe`, `history` and the action methods, or reuse the bundled HTTP layer.

[`examples/embed_example.py`](examples/embed_example.py) shows this in 30 lines.

---

## 5. Project layout

```
config/rules.json              routing, owners, services, SLA (the only business config)
leadflow/core/                 portable workflow engine (no I/O, stdlib only)
  engine.py                    orchestration, operator actions, SLA sweep, views
  validation.py classification.py routing.py sla.py dedupe.py retry.py config.py models.py ports.py errors.py clock.py
leadflow/adapters/storage/     sqlite.py (default), google_sheets.py (optional), memory.py, fault_injection.py
leadflow/adapters/notify/      outbox.py (default), webhook.py, memory.py
leadflow/web/                  server.py (stdlib HTTP) + static/ (form, dashboard; no build step)
leadflow/web/api.py            transport-independent JSON API (used by server and browser demo)
demo/                          browser demo runtime (Pyodide glue + demo bar)
scripts/build_site.py          builds the GitHub Pages demo into site/
.github/workflows/ci-pages.yml CI (tests on Python 3.10 and 3.12) + Pages deploy
leadflow/settings.py           env vars → adapter wiring (composition root)
leadflow/__main__.py           CLI: serve | check-config | sweep | seed-demo
scripts/run_scenarios.py       six-scenario evidence run → docs/test-evidence.md
tests/                         70 unit, adapter, reliability and HTTP tests
examples/                      payloads, curl demo, embedding example
docs/                          architecture, evidence, walkthrough, production readiness, screenshots
```

---

## 6. Testing

```bash
python3 -m unittest discover -s tests -t .     # all tests
python3 -m unittest tests.test_scenarios       # the six scenarios, against memory AND SQLite repositories
python3 scripts/run_scenarios.py               # six scenarios end to end over HTTP, writes the evidence report
```

| Test file | Covers |
|---|---|
| `test_rules_units.py` | config validation errors, normalisation, validation problems, classification precedence and word boundaries, routing order and inactive owners, SLA boundaries (exactly at due is not late) |
| `test_scenarios.py` | the six required scenarios + duplicate window expiry, SLA met, reassignment validation, queue counts; run against both repositories |
| `test_reliability.py` | retries before/after commit, permanent outage, failed assignment write, notification failure and retry, 8 concurrent identical submissions → 1 record, repository contract, locked SQLite, core portability, no assignment-specific names in code |
| `test_google_sheets_adapter.py` | Sheets adapter against a fake worksheet: round trip, 429 retry, partial write completion, 403 not retried, RAW (no formula evaluation) |
| `test_http_api.py` | status codes, 503 + safe resubmit, operator actions, views, sweep, malformed JSON, security headers, form-encoded intake, ops token |

---

## 7. Deployment

The brief excludes production deployment, so this is the path for a **private preview** on a single small VM or container. It needs no paid services beyond the host itself (do not provision paid infrastructure without approval).

1. Provision a host with Python 3.10+ (or a `python:3.12-slim` container).
2. `git clone` the repository at a **tagged release** (e.g. `git checkout v1.0.0`).
3. Create `.env` from `.env.example`: set `HOST=127.0.0.1`, a long random `OPS_API_TOKEN`, and an absolute `SQLITE_PATH` on persistent disk (e.g. `/var/lib/leadflow/leadflow.db`).
4. `python3 -m leadflow check-config` must succeed.
5. Run `python3 -m leadflow serve` under a process manager (systemd unit with `Restart=on-failure`, or the container's restart policy).
6. Put a TLS reverse proxy (Caddy or nginx) in front and restrict `/ops` and `/api/*` (except `POST /api/enquiries`) to staff (VPN, IP allow-list or SSO proxy) in addition to the token.
7. Point the website form at `POST https://<host>/api/enquiries` with an `Idempotency-Key` header.
8. Monitor `GET /api/health` and alert on non-200.
9. Back up the SQLite file daily (`sqlite3 leadflow.db ".backup '/backups/leadflow-$(date +%F).db'"`), or use the Google Sheet as the store during the trial.

Example systemd unit:

```ini
[Unit]
Description=leadflow enquiry service
After=network.target

[Service]
WorkingDirectory=/opt/leadflow
EnvironmentFile=/opt/leadflow/.env
ExecStart=/usr/bin/python3 -m leadflow serve
Restart=on-failure
User=leadflow

[Install]
WantedBy=multi-user.target
```

### 7.1 Free live demo (Render + Google Sheets + email)

[`render.yaml`](render.yaml) describes the demo server as a Render free web service: Google Sheets storage, email notifications through the Apps Script relay, the enquirer confirmation on, CORS for the Pages site and a generated `OPS_API_TOKEN`.

1. **Mail relay:** create an Apps Script project from [`deploy/apps_script_mailer.gs`](deploy/apps_script_mailer.gs) in the Google account that should send mail, set the `RELAY_SECRET` script property, deploy it as a web app (execute as me, anyone can access) and copy the `/exec` URL.
2. **Server:** Render dashboard, New, Blueprint, choose this repository. Fill in the secret values when asked: `GOOGLE_SERVICE_ACCOUNT_JSON` (paste the key file's contents), `EMAIL_RELAY_URL`, `EMAIL_RELAY_SECRET`, `INTERNAL_EMAIL_OVERRIDE`.
3. **Site:** put the service URL in `deploy/site.json` as `api_base` and push. CI rebuilds the Pages site in live mode.
4. The operations page asks for the token: copy `OPS_API_TOKEN` from the Render dashboard (Environment).

Render's free tier sleeps after about 15 idle minutes and wakes on the next request (up to a minute). Its disk is temporary, which is why storage is the Google Sheet and the key is an environment variable.

## 8. Rollback

The schema is created with `CREATE TABLE IF NOT EXISTS` and this release has no migrations, so code rollback is safe.

| What went wrong | Rollback |
|---|---|
| Bad code release | `git checkout <previous-tag>` then restart the service. Data is untouched. |
| Bad rules edit (mis-routing) | `git checkout <previous-tag> -- config/rules.json` (or revert the commit), run `check-config`, restart. Enquiries record the `config_version` they were routed with, so affected ones can be found and reassigned from the dashboard (each reassignment is audited). |
| Corrupted / wrong data | Stop the service, copy the current DB aside, restore the last backup (`cp /backups/leadflow-YYYY-MM-DD.db $SQLITE_PATH`), start. Enquiries received since the backup must be re-entered from the website's own logs. |
| Switching back from Google Sheets to SQLite | Set `STORAGE_BACKEND=sqlite` and restart. The two stores are independent; no data is migrated automatically. |
| Notifier misbehaving | Set `NOTIFIER=outbox` and restart; failed notifications show in the dashboard and can be retried later. |

Always tag before deploying (`git tag v1.0.1 && git push --tags`) so there is a known-good point to return to.

---

## 9. Known limitations

Summary (full list with recommended fixes in [docs/production-readiness.md](docs/production-readiness.md)):

- Single process. Duplicate checks are serialised with an in-process lock plus a unique index on the idempotency key; running several app instances needs a database-level unique constraint on the content fingerprint too (e.g. Postgres).
- Operator identity is a typed name plus an optional shared token, not real authentication.
- SLA is measured in wall-clock minutes; no business hours, holidays or time zones per desk.
- Rejected (invalid) submissions are not stored, so there is no queue of incomplete enquiries to chase.
- Keyword classification is simple and English-only by design (the brief asks for rules, not AI).
- The Google Sheets adapter is not transactional and reads whole worksheets, so it suits a test sheet, not production volumes.
- Config changes need a restart.
- The confirmation email is plain text and sent once per enquiry. A failed send is shown on the confirmation screen and audited (`acknowledgement_failed`), but it is not retried automatically.

---

## 10. Time spent and AI tools used

- **AI tools used**: this project was built with **Claude (Anthropic), using Claude Code**. All source code, tests, configuration and documentation in this repository were generated with AI assistance from the assignment brief and then executed and verified (test suite, scenario runner, headless browser screenshots on desktop and mobile widths). See [THIRD_PARTY.md](THIRD_PARTY.md).
- **Time spent**: _fill in your own total before submitting_ (the brief's timebox is 12 focused hours).

## 11. Licence and ownership

No licence is granted by default. Code ownership and reuse terms are to be agreed with the reviewing company, as the brief states. Third-party components are listed in [THIRD_PARTY.md](THIRD_PARTY.md).
