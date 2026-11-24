# Architecture and data flow

![Architecture and data flow](architecture.png)

## Layers

| Layer | Package | Depends on | Replaceable by |
|---|---|---|---|
| Interface | `leadflow/web` (stdlib HTTP server, static form and dashboard) | core | any web framework, a CRM webhook handler, a CLI |
| Workflow core | `leadflow/core` | Python standard library only | (this is the reusable part) |
| Storage adapter | `leadflow/adapters/storage` | core ports | Postgres, an ORM, another SaaS sheet/table |
| Notification adapter | `leadflow/adapters/notify` | core ports | email, Slack, Teams, a task queue |
| Composition root | `leadflow/settings.py`, `leadflow/__main__.py` | all of the above | host application's own wiring |
| Rules | `config/rules.json` | nothing | a Sheet tab or admin UI that produces the same JSON |

The engine never imports an adapter. `tests/test_reliability.py::PortabilityTests` fails the build if anything in `core/` imports a non-stdlib module or an adapter.

## Sequence: new enquiry

```mermaid
sequenceDiagram
    participant F as Form / API caller
    participant H as HTTP layer
    participant E as WorkflowEngine
    participant R as Repository
    participant N as Notifier
    F->>H: POST /api/enquiries (+ Idempotency-Key)
    H->>E: submit(payload, source, key)
    E->>E: validate + normalise
    alt problems
        E-->>H: rejected + problems[next_action]
        H-->>F: 422 (nothing stored)
    end
    E->>R: find_by_idempotency_key / find_by_fingerprint
    alt already exists
        E->>R: update(duplicate_count+1, event duplicate_submission)
        H-->>F: 200 duplicate (original id)
    end
    E->>E: classify, compute SLA due
    E->>R: create(enquiry status=new, events received+classified)  [retry on transient]
    alt fails after retries
        H-->>F: 503 NOT saved, safe to retry
    end
    E->>E: routing rules -> owner
    E->>R: update(status=assigned, event assigned)  [retry]
    E->>N: notify owner (internal)
    E->>R: update(notification sent/failed, event)
    H-->>F: 201 created + steps{validation, stored, classified, assigned, owner_notified}
```

## Data model

`enquiries` (one row per enquiry; SQLite columns or Sheet columns, same names):

| Group | Fields |
|---|---|
| Identity | `id` (ENQ-xxxxxxxxxxxx), `received_at` (UTC), `source`, `idempotency_key` (unique), `fingerprint` |
| Submitted (normalised) | `contact_name`, `email`, `phone`, `company`, `subject`, `message`, `origin`, `destination`, `service_requested` |
| Classification | `service`, `classification_method` (form_selection / keywords / fallback), `classification_detail` |
| Workflow | `status` (new / assigned / in_review / responded), `owner_id`, `assignment_rule` (rule id, default_owner or manual), `review_started_at` |
| SLA | `sla_minutes`, `sla_due_at`, `sla_breached_at` |
| Response | `first_response_at`, `response_minutes`, `response_channel`, `response_note` |
| Notification | `notification_status` (pending / sent / failed), `notification_error` |
| Bookkeeping | `duplicate_count`, `config_version`, `version` (optimistic concurrency), `updated_at` |

`events` (append-only audit log): `id`, `enquiry_id`, `at`, `type`, `actor`, `details` (JSON). Types: `received`, `classified`, `assigned`, `assignment_failed`, `owner_notified`, `notification_failed`, `duplicate_submission`, `review_started`, `reassigned`, `response_recorded`, `sla_breached`.

## Key decisions

1. **Python standard library only.** The strongest submission is the simplest one that runs after a clean clone. No package install, no build step, no framework lock-in. Google Sheets support is an optional extra (`gspread`).
2. **Ports and adapters.** The brief requires the workflow to be separable from interface, data and notifications, and Sheets to be swappable. The engine talks to two small protocols; SQLite, Sheets and in-memory implement the same contract and share tests.
3. **Idempotency at two levels.** Client idempotency key (exact replays, double-clicks) plus a normalised content fingerprint within a configurable window (retyped resubmissions). Storage writes are idempotent by id/version/event id so that retries after a lost acknowledgement cannot duplicate.
4. **Store first, then assign.** The enquiry is persisted before routing. If assignment fails, the lead is not lost and is honestly shown as `new` with "Assign an owner" as the next action.
5. **Derived overdue state.** Overdue is computed from `sla_due_at` and the clock, not stored, so it can never be stale. The sweeper only records *when* a breach was first detected (`sla_breached_at`) and escalates once.
6. **Reassignment does not reset the SLA.** The enquirer's wait time is what matters for speed-to-lead.
7. **Rules engine is ordered, first-match-wins, with data validation at start-up.** Easy to read, easy to explain to operations, and misconfiguration fails fast instead of mis-routing live leads.
8. **Injectable clock.** SLA behaviour is tested deterministically and the scenario runner proves a two-hour breach in milliseconds.
