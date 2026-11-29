# Google Sheets live check

Run `b8492a` at 2026-11-29T04:10:10+00:00 against a real Google Sheet (id not recorded here). Rows before: 0, after: 5.

**Result: 8/8 checks passed.**

| Check | Result | Detail |
|---|---|---|
| 1. customs enquiry stored and routed | PASS | ENQ-394C658F29CB -> customs-desk |
| 2. warehousing enquiry stored and routed | PASS | ENQ-1B0D5FD44421 -> warehousing-desk |
| 3. missing information rejected, no row written | PASS | contact_name, email, message |
| 4. duplicates return the original, no new row | PASS | duplicate_count=2 |
| 5. SLA breach flagged and written to the sheet | PASS | sla_breached_at=2026-11-29T06:10:21Z |
| 6. reassignment stored with audit event | PASS | {"from_owner": "transport-desk", "previous_status": "assigned", "reason": "Cross-border leg; freight desk owns it", "to_owner": "freight-desk"} |
| Response recorded, time to first response stored | PASS | 126.0 min |
| Lost write acknowledgement retried without a duplicate row | PASS | write attempts=4 |
