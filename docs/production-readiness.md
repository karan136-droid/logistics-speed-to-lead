# Improvements required before production use

Ordered by priority. None of these are needed for the assessment; they are what I would do before real enquiries flow through the system.

## Must have

1. **Real authentication and authorisation for operations.** Replace the typed name + shared `OPS_API_TOKEN` with SSO (OIDC) behind the reverse proxy, take the audit `actor` from the authenticated identity, and add roles (owner can act on own enquiries, lead can reassign anything).
2. **Production database with database-level duplicate protection.** Move from SQLite (single host) to Postgres. Add a unique constraint on `(fingerprint, dedupe_bucket)` or an advisory lock so duplicate protection holds across multiple app instances, not just within one process lock.
3. **Spam and abuse protection on the public intake endpoint.** Rate limiting per IP, a honeypot field or CAPTCHA on the website form, request size limits at the proxy (64 KB already enforced in the app).
4. **Personal data handling.** Enquiries contain names, emails and phone numbers: define retention (e.g. delete or anonymise after N months), encryption at rest, access logging, and a process for data subject requests. Keep the Google Sheet (if used) in a restricted shared drive.
5. **Backups and restore drill.** Automated daily backups with a tested restore; point-in-time recovery on Postgres.
6. **Monitoring and alerting.** Alert on `/api/health` failures, on `503` rates, on failed notifications, and on SLA breaches that stay unanswered (escalate to a lead after a second threshold).
7. **Durable notification outbox.** Write notifications to an outbox table in the same transaction as the state change and deliver with a worker, so notifications survive a crash between "assigned" and "notified".

## Should have

8. **Business-hours SLAs.** Per-service calendars (working hours, holidays, desk time zone) so an enquiry at 23:00 Friday is not overdue at 00:01 Saturday.
9. **Hot reload of rules with versioned history.** Reload `rules.json` without restart, keep previous versions, and show which version routed each enquiry in the UI (the version is already stored).
10. **Capture incomplete enquiries.** Store rejected API submissions in a separate quarantine table so operations can chase partially-filled leads instead of losing them.
11. **Load-aware assignment.** Optional round-robin or least-open-work within a team, plus out-of-office handling beyond the `active` flag.
12. **Concurrency in the UI.** The API returns `409 conflict` on concurrent edits; the dashboard should explain and auto-refresh the enquiry.
13. **Structured logs and request ids** for tracing one enquiry across logs, storage and notifications.
14. **Automated CI** (run the test suite and `check-config` on every push) and dependency scanning for the optional Sheets extra.

## Nice to have

15. Reporting export (CSV) of response times per service and owner for weekly reviews (kept out of scope here: the brief excludes a full analytics platform).
16. Pagination and search in the dashboard once volumes exceed a few hundred open enquiries.
17. Accessibility audit (keyboard and screen-reader pass) of the dashboard beyond the current semantic markup.

## Known limitations of this submission

- Single process; in-process lock for check-then-write.
- SQLite file on local disk; Google Sheets adapter is not transactional and reads whole worksheets (fine for a test sheet, not for volume).
- Google Sheets: the free per-minute read quota is easy to hit; the adapter retries with backoff (seen in the live run), but a production store should not be a sheet.
- Wall-clock SLA only.
- Keyword classification is English, whole-word, and intentionally simple.
- Dashboard auto-refreshes every 30 seconds rather than pushing updates.
- Config changes require a restart.
- No email/SMS to enquirers by design (out of scope: no automatic customer-facing messages).
