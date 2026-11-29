# Walkthrough script

Two versions: a **five-minute walkthrough** (live or recorded, user flow plus key technical decisions) and a **2 to 3 minute demo video** cut (running flow plus relevant code) for the README link.

## Preparation (before recording)

Easiest: use the live demo at https://karan136-droid.github.io/logistics-speed-to-lead/ . Click **Load sample data**, then use **Clock +2 h** whenever you want to show an SLA breach. **Reset demo** starts over. The steps below work the same on the demo and on a local server.

Local alternative:

```bash
rm -rf data/                      # clean slate
python3 -m leadflow seed-demo     # synthetic enquiries: on-track, at-risk, overdue, reassigned, completed
python3 -m leadflow serve
```

Open three tabs: `http://127.0.0.1:8000/` (form), `http://127.0.0.1:8000/ops` (dashboard), and the editor on `config/rules.json`. Have a terminal ready in the repo folder. Type a name like "Ops Analyst" into the dashboard's name box.

---

## Five-minute walkthrough

**0:00 to 0:30. The problem and the shape of the solution**

> "Logistics enquiries arrive from the website and need to reach the right desk fast, once, with a measurable response time. This is a small rules-based system: intake, validation, classification, routing, an operations view and SLA tracking. It runs on the Python standard library with SQLite, so it works straight after cloning."

Show the architecture diagram (`docs/architecture.png`) for a few seconds: interface, portable core, adapters, rules file.

**0:30 to 1:30. Happy path (scenarios 1 and 2)**

1. On the form, fill a customs enquiry (e.g. "Export declaration and customs paperwork for a pallet of ceramics"), service "Not sure". Submit.
2. Point at the confirmation: reference number, service **Customs clearance**, assigned to **Customs Desk**, respond-by time. Expand "Workflow steps": validation, stored, classified, assigned, owner notified, all `ok`.
3. Switch to the dashboard, Assigned tab, open it: classification method shows the matched keywords; owner shows the rule that matched (`customs-all`); SLA shows 60 minutes.
4. Mention warehousing is the same flow with a 240-minute SLA, routed to Warehousing Desk (it is in the seeded data, "At risk" badge).

**1:30 to 2:15. Bad data and duplicates (scenarios 3 and 4)**

1. Back on the form, press **Start a new enquiry**, enter only an invalid email and "Need a quote". Submit: fields turn red and the banner lists each problem with its **next action**. Nothing was stored (the "All" count on the dashboard does not change).
2. Fill the customs enquiry from step 1 again and submit: "Already received as ENQ-..., no new record was created". On the dashboard the original enquiry shows "Duplicates blocked: 1" and a `duplicate_submission` entry in the audit history.

> "Two layers: an idempotency key per form fill catches double clicks and retries; a normalised content fingerprint catches the same enquiry retyped within 72 hours, configurable."

**2:15 to 3:15. SLA and reassignment (scenarios 5 and 6)**

1. Overdue tab: the air-freight enquiry is **Overdue**, the next action is red ("OVERDUE: respond now"), and the history shows `sla_breached` detected by the sweep. Mention an internal escalation went to the owner (show one line of `data/notifications.jsonl`).
2. Record first response (channel email). It moves to **Completed**, keeps the **SLA breached** badge, and shows time to first response.
3. Open the Transportation enquiry (Sample Contact D): history shows `reassigned by Ops Lead` with from, to, reason and time. Do a live reassign: try without a reason (refused), then with a reason. The new audit entry appears with your name. Note the SLA due time did not change.

**3:15 to 4:15. Key technical decisions**

- **Configurable without code**: show `config/rules.json`. Change the customs SLA to 30, run `python3 -m leadflow check-config`; then break a rule (`assign_to: "nobody"`) to show the precise error. Revert.
- **Modularity**: `leadflow/core` imports nothing outside the standard library (a test enforces it). Storage and notifications are ports; SQLite and Google Sheets implement the same contract and share tests. `examples/embed_example.py` drops the engine into another app in 30 lines.
- **Honest status and safe retry**: every write is idempotent (enquiry id, version, event id), so retries after a lost acknowledgement do not duplicate. If storage is down the API returns 503 "NOT saved" and the form says it is safe to resend. If assignment fails after storing, the enquiry stays in **New** with "Assign an owner"; it is never shown as assigned.

**4:15 to 5:00. Evidence and handoff**

```bash
python3 -m unittest discover -s tests -t .     # 70 tests
python3 scripts/run_scenarios.py               # 31 checks over HTTP, writes docs/test-evidence.md
```

Close with the production list (`docs/production-readiness.md`): real SSO, Postgres with database-level dedupe, spam protection, data retention, business-hours SLAs. "The README covers setup, configuration, deployment and rollback; HANDOFF.md has the day-to-day operating notes."

---

## 2 to 3 minute demo video cut

| Time | Screen | Say |
|---|---|---|
| 0:00 | Architecture diagram | One sentence on the goal; standard library only; core / adapters / rules file. |
| 0:15 | Form: submit customs enquiry | Classified and routed by rules; every step reported. |
| 0:35 | Form: invalid submission | Flow stops; each field has a next action; nothing stored. |
| 0:50 | Form: resubmit the same enquiry | Duplicate detected, original reference returned. |
| 1:05 | Dashboard: Overdue tab | SLA breach flagged, escalation sent; record response → Completed, breach kept, time measured. |
| 1:30 | Dashboard: reassign with reason | Audit trail shows who, when, from, to, why. |
| 1:50 | Editor: `config/rules.json` + `check-config` | Routing and SLA change without code; bad config fails fast. |
| 2:10 | Editor: `core/engine.py` `submit()` and `ports.py` | Store-then-assign, honest step results, adapter contract with idempotent writes. |
| 2:30 | Terminal: tests + scenario runner | 70 tests, 31/31 scenario checks; evidence file. |

Record at 1280x800 or larger. Free options: OBS Studio, or the screen recorder built into the operating system. Upload as an unlisted video and paste the link in the README table.
