"""Google Sheets adapter tested against an in-memory fake worksheet that
mimics the subset of the gspread Worksheet API the adapter uses. No network
or credentials needed."""
import unittest

from leadflow import demo_data as d
from leadflow.adapters.storage.google_sheets import GoogleSheetsRepository
from leadflow.core import EventType, Status, StorageError, TransientStorageError
from tests.helpers import make_engine


class FakeResponse:
    def __init__(self, status_code):
        self.status_code = status_code


class FakeAPIError(Exception):
    def __init__(self, status):
        super().__init__(f"HTTP {status}")
        self.response = FakeResponse(status)


class FakeWorksheet:
    def __init__(self):
        self.rows = []
        self.fail_next = None
        self.fail_reads = 0

    def _maybe_fail(self):
        if self.fail_next:
            exc, self.fail_next = self.fail_next, None
            raise exc

    def get_all_values(self):
        if self.fail_reads:
            self.fail_reads -= 1
            raise FakeAPIError(429)
        return [list(r) for r in self.rows]

    def append_rows(self, values, value_input_option=None):
        assert value_input_option == "RAW"
        self._maybe_fail()
        for row in values:
            self.rows.append(["" if v is None else str(v) for v in row])

    def update(self, range_name=None, values=None, value_input_option=None):
        assert value_input_option == "RAW"
        self._maybe_fail()
        row_index = int(range_name.split(":")[0][1:]) - 1
        self.rows[row_index] = ["" if v is None else str(v) for v in values[0]]


class GoogleSheetsAdapterTests(unittest.TestCase):
    def setUp(self):
        self.enq_ws, self.ev_ws = FakeWorksheet(), FakeWorksheet()
        self.repo = GoogleSheetsRepository(self.enq_ws, self.ev_ws, sleep=lambda s: None)
        self.engine, self.clock = make_engine(self.repo)

    def test_headers_written_once(self):
        self.assertEqual(self.enq_ws.rows[0][0], "id")
        GoogleSheetsRepository(self.enq_ws, self.ev_ws, sleep=lambda s: None)
        self.assertEqual(sum(1 for r in self.enq_ws.rows if r[0] == "id"), 1)

    def test_blank_worksheet_reported_as_empty_row_gets_header(self):
        # The live Sheets API returns [[]] for a brand-new worksheet.
        ws, ev = FakeWorksheet(), FakeWorksheet()
        ws.get_all_values = lambda: [[]]
        GoogleSheetsRepository(ws, ev, sleep=lambda s: None)
        self.assertEqual(ws.rows[0][0], "id")

    def test_full_workflow_round_trip(self):
        e = self.engine.submit(d.CUSTOMS, idempotency_key="k").enquiry
        self.assertEqual(self.engine.submit(d.CUSTOMS, idempotency_key="k").outcome, "duplicate")
        self.engine.reassign(e.id, "customs-desk-backup", "Ops", "cover")
        self.clock.advance(minutes=30)
        done = self.engine.record_response(e.id, "Ops", "email")
        stored = self.repo.get(e.id)
        self.assertEqual(len(self.enq_ws.rows), 2)                 # header + one enquiry
        self.assertEqual(stored.status, Status.RESPONDED)
        self.assertEqual(stored.response_minutes, 30.0)
        self.assertEqual(stored.version, done.version)
        self.assertEqual(stored.duplicate_count, 1)
        self.assertIn(EventType.REASSIGNED, [x.type for x in self.repo.events(e.id)])

    def test_formula_like_text_is_stored_raw(self):
        p = dict(d.WAREHOUSING, company='=HYPERLINK("http://x.test","click")')
        e = self.engine.submit(p).enquiry
        self.assertEqual(self.repo.get(e.id).company, p["company"])

    def test_rate_limit_is_transient_and_retry_does_not_duplicate(self):
        self.enq_ws.fail_next = FakeAPIError(429)
        r = self.engine.submit(d.CUSTOMS)
        self.assertEqual(r.outcome, "created")
        self.assertEqual(len(self.enq_ws.rows), 2)

    def test_partial_create_is_completed_by_retry(self):
        # enquiry row lands, events append fails with 503 -> retry adds events, no 2nd row
        self.ev_ws.fail_next = FakeAPIError(503)
        r = self.engine.submit(d.CUSTOMS)
        self.assertEqual(len(self.enq_ws.rows), 2)
        types = [x.type for x in self.repo.events(r.enquiry.id)]
        self.assertEqual(types.count(EventType.RECEIVED), 1)

    def test_read_quota_errors_are_retried(self):
        self.enq_ws.fail_reads = 3
        self.assertEqual(self.engine.submit(d.CUSTOMS).outcome, "created")
        self.assertEqual(len(self.enq_ws.rows), 2)

    def test_reads_give_up_after_bounded_retries(self):
        self.enq_ws.fail_reads = 99
        with self.assertRaises(TransientStorageError):
            self.repo.list()

    def test_permission_error_is_not_retried(self):
        self.enq_ws.fail_next = FakeAPIError(403)
        with self.assertRaises(StorageError) as ctx:
            self.engine.submit(d.CUSTOMS)
        self.assertNotIsInstance(ctx.exception, TransientStorageError)


if __name__ == "__main__":
    unittest.main()
