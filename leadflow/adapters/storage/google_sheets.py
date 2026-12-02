"""Google Sheets repository (optional).

Keeps Google Sheets behind the same EnquiryRepository contract as SQLite, so
switching storage is a one-line environment change (STORAGE_BACKEND).

Layout of the test spreadsheet (created automatically if missing):
  worksheet "enquiries": header row = Enquiry field names, one row per enquiry
  worksheet "events":    id | enquiry_id | at | type | actor | details(JSON)

Requires the optional dependency `gspread` (MIT licence) and a Google
service-account JSON key whose path is in GOOGLE_SERVICE_ACCOUNT_FILE. Share
the test sheet with the service account's email address.

Limitations (documented in docs/production-readiness.md):
  * Sheets has no transactions. The enquiry row is written before its events
    and each write is idempotent by id/version, so a retry completes a
    partially-applied write instead of duplicating it.
  * Every lookup reads the worksheet; fine for a test sheet with hundreds of
    rows, not for production volumes.
  * Values are written with valueInputOption=RAW so user text such as
    "=HYPERLINK(...)" is stored as text, never evaluated as a formula.
"""
import json
import logging
import threading
import time
from dataclasses import fields

from ...core.errors import ConflictError, NotFoundError, StorageError, TransientStorageError
from ...core.models import Enquiry, Event

ENQUIRY_COLUMNS = [f.name for f in fields(Enquiry)]
EVENT_COLUMNS = ["id", "enquiry_id", "at", "type", "actor", "details"]
_INT_FIELDS = {"sla_minutes", "duplicate_count", "version"}
_REAL_FIELDS = {"response_minutes"}


def _col_letter(n):
    letters = ""
    while n:
        n, rem = divmod(n - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def _to_cell(value):
    if value is None:
        return ""
    return value


def _from_cell(name, value):
    if value == "" or value is None:
        return None if name not in ("duplicate_count", "version") else 0
    if name in _INT_FIELDS:
        return int(float(value))
    if name in _REAL_FIELDS:
        return float(value)
    return str(value)


def _is_transient(exc):
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if status is not None:
        return status == 429 or status >= 500
    name = type(exc).__name__
    return name in ("ConnectionError", "Timeout", "ReadTimeout", "ConnectTimeout", "TransportError")


log = logging.getLogger("leadflow.sheets")


class GoogleSheetsRepository:
    def __init__(self, enquiries_ws, events_ws, read_retries=5, read_backoff_seconds=2.0, sleep=time.sleep):
        """Construct from two gspread-like worksheet objects (see from_settings).

        Reads are retried here on quota/5xx errors because they are always
        safe to repeat; writes are retried by the engine's RetryPolicy
        because only the engine knows the write is idempotent.
        """
        self.ws = enquiries_ws
        self.events_ws = events_ws
        self.read_retries = read_retries
        self.read_backoff = read_backoff_seconds
        self._sleep = sleep
        self._lock = threading.RLock()
        self._ensure_header(self.ws, ENQUIRY_COLUMNS)
        self._ensure_header(self.events_ws, EVENT_COLUMNS)

    @classmethod
    def from_settings(cls, service_account_file, spreadsheet_id, service_account_json=""):
        try:
            import gspread  # optional dependency
        except ImportError as exc:
            raise StorageError("STORAGE_BACKEND=google_sheets needs `pip install -r requirements-sheets.txt`") from exc
        if not (service_account_file or service_account_json) or not spreadsheet_id:
            raise StorageError("Set GOOGLE_SHEET_ID and either GOOGLE_SERVICE_ACCOUNT_FILE or "
                               "GOOGLE_SERVICE_ACCOUNT_JSON for the Sheets backend")
        if service_account_json:
            # Hosts with no persistent disk keep the key's contents in a
            # secret environment variable instead of a file.
            try:
                info = json.loads(service_account_json)
            except json.JSONDecodeError as exc:
                raise StorageError("GOOGLE_SERVICE_ACCOUNT_JSON is not valid JSON") from exc
            client = gspread.service_account_from_dict(info)
        else:
            client = gspread.service_account(filename=service_account_file)
        sheet = client.open_by_key(spreadsheet_id)

        def worksheet(title, cols):
            try:
                return sheet.worksheet(title)
            except gspread.WorksheetNotFound:
                return sheet.add_worksheet(title=title, rows=1000, cols=len(cols))

        return cls(worksheet("enquiries", ENQUIRY_COLUMNS), worksheet("events", EVENT_COLUMNS))

    # ---------------------------------------------------------------- plumbing
    def _call(self, fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (StorageError, NotFoundError):
            raise
        except Exception as exc:  # gspread / requests / google-auth errors
            if _is_transient(exc):
                raise TransientStorageError(f"google sheets: {exc}") from exc
            raise StorageError(f"google sheets: {exc}") from exc

    def _read(self, ws):
        """get_all_values with bounded retry on transient errors (reads are idempotent)."""
        attempt = 0
        while True:
            try:
                return self._call(ws.get_all_values)
            except TransientStorageError as exc:
                attempt += 1
                if attempt > self.read_retries:
                    raise
                delay = min(self.read_backoff * (2 ** (attempt - 1)), 30)
                log.warning("sheets read failed (%s); retry %d/%d in %.1fs", exc, attempt, self.read_retries, delay)
                self._sleep(delay)

    def _ensure_header(self, ws, columns):
        values = self._read(ws)
        # A blank worksheet comes back from the real API as [[]], not [].
        if not any(any(cell for cell in row) for row in values):
            self._call(ws.append_rows, [columns], value_input_option="RAW")
        elif values[0][:len(columns)] != columns:
            raise StorageError(f"worksheet header does not match expected columns {columns}")

    def _enquiry_rows(self):
        values = self._read(self.ws)
        out = []
        for idx, row in enumerate(values[1:], start=2):
            row = list(row) + [""] * (len(ENQUIRY_COLUMNS) - len(row))
            data = {name: _from_cell(name, row[i]) for i, name in enumerate(ENQUIRY_COLUMNS)}
            out.append((idx, Enquiry.from_dict(data)))
        return out

    def _event_ids(self):
        values = self._read(self.events_ws)
        return {row[0] for row in values[1:] if row}

    def _append_events(self, events):
        existing = self._event_ids()
        rows = [[e.id, e.enquiry_id, e.at, e.type, e.actor, json.dumps(e.details, sort_keys=True)]
                for e in events if e.id not in existing]
        if rows:
            self._call(self.events_ws.append_rows, rows, value_input_option="RAW")

    def _find_row(self, enquiry_id):
        for idx, e in self._enquiry_rows():
            if e.id == enquiry_id:
                return idx, e
        return None, None

    # -------------------------------------------------------------- contract
    def create(self, enquiry, events):
        with self._lock:
            _, existing = self._find_row(enquiry.id)
            if existing is None:
                data = enquiry.to_dict()
                self._call(self.ws.append_rows, [[_to_cell(data[c]) for c in ENQUIRY_COLUMNS]],
                           value_input_option="RAW")
                existing = enquiry
            self._append_events(events)   # completes a half-applied earlier attempt too
            return existing

    def update(self, enquiry, events, expected_version):
        with self._lock:
            idx, stored = self._find_row(enquiry.id)
            if stored is None:
                raise NotFoundError(enquiry.id)
            events = list(events)
            if stored.version == enquiry.version and events and events[0].id in self._event_ids():
                # this exact update already landed (retry after a lost acknowledgement)
                self._append_events(events)
                return stored
            if stored.version != expected_version:
                raise ConflictError(f"{enquiry.id}: expected version {expected_version}, found {stored.version}")
            data = enquiry.to_dict()
            rng = f"A{idx}:{_col_letter(len(ENQUIRY_COLUMNS))}{idx}"
            self._call(self.ws.update, range_name=rng, values=[[_to_cell(data[c]) for c in ENQUIRY_COLUMNS]],
                       value_input_option="RAW")
            self._append_events(events)
            return enquiry

    def get(self, enquiry_id):
        with self._lock:
            return self._find_row(enquiry_id)[1]

    def find_by_idempotency_key(self, key):
        with self._lock:
            for _, e in self._enquiry_rows():
                if e.idempotency_key == key:
                    return e
        return None

    def find_by_fingerprint(self, fingerprint, received_since_iso):
        with self._lock:
            matches = [e for _, e in self._enquiry_rows()
                       if e.fingerprint == fingerprint and e.received_at >= received_since_iso]
        return max(matches, key=lambda e: e.received_at) if matches else None

    def list(self, statuses=None):
        with self._lock:
            items = [e for _, e in self._enquiry_rows() if statuses is None or e.status in statuses]
        return sorted(items, key=lambda e: e.received_at)

    def events(self, enquiry_id):
        with self._lock:
            values = self._read(self.events_ws)
        out = []
        for row in values[1:]:
            if row and len(row) >= 6 and row[1] == enquiry_id:
                out.append(Event(id=row[0], enquiry_id=row[1], at=row[2], type=row[3], actor=row[4],
                                 details=json.loads(row[5] or "{}")))
        return sorted(out, key=lambda e: e.at)
