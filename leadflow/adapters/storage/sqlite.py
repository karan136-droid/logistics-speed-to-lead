"""SQLite repository (default local test database).

* One row per enquiry in `enquiries`, append-only audit log in `events`.
* Every write runs in a single IMMEDIATE transaction: the enquiry and its
  events are stored together or not at all.
* Writes are idempotent (see ports.py), so the engine can retry safely.
* `idempotency_key` has a UNIQUE index as a second line of defence against
  duplicates from concurrent processes.
* Lock / I/O errors are translated to TransientStorageError (retryable).
"""
import json
import os
import sqlite3
from dataclasses import fields

from ...core.errors import ConflictError, NotFoundError, StorageError, TransientStorageError
from ...core.models import Enquiry, Event

_INT_FIELDS = {"sla_minutes", "duplicate_count", "version"}
_REAL_FIELDS = {"response_minutes"}
ENQUIRY_COLUMNS = [f.name for f in fields(Enquiry)]


def _column_type(name):
    if name in _INT_FIELDS:
        return "INTEGER"
    if name in _REAL_FIELDS:
        return "REAL"
    return "TEXT"


def _schema():
    cols = []
    for name in ENQUIRY_COLUMNS:
        if name == "id":
            cols.append("id TEXT PRIMARY KEY")
        else:
            cols.append(f"{name} {_column_type(name)}")
    return [
        f"CREATE TABLE IF NOT EXISTS enquiries ({', '.join(cols)})",
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_enquiries_idem ON enquiries(idempotency_key) WHERE idempotency_key IS NOT NULL",
        "CREATE INDEX IF NOT EXISTS ix_enquiries_fp ON enquiries(fingerprint, received_at)",
        "CREATE INDEX IF NOT EXISTS ix_enquiries_status ON enquiries(status)",
        """CREATE TABLE IF NOT EXISTS events (
               id TEXT PRIMARY KEY,
               enquiry_id TEXT NOT NULL REFERENCES enquiries(id),
               at TEXT NOT NULL,
               type TEXT NOT NULL,
               actor TEXT NOT NULL,
               details TEXT NOT NULL
           )""",
        "CREATE INDEX IF NOT EXISTS ix_events_enquiry ON events(enquiry_id, at)",
    ]


class SQLiteRepository:
    def __init__(self, path):
        self.path = path
        if path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._memory_conn = sqlite3.connect(":memory:", check_same_thread=False, isolation_level=None) if path == ":memory:" else None
        with self._tx() as conn:
            for stmt in _schema():
                conn.execute(stmt)

    # ---------------------------------------------------------------- plumbing
    def _connect(self):
        if self._memory_conn is not None:
            return self._memory_conn
        conn = sqlite3.connect(self.path, timeout=5, isolation_level=None)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    class _Tx:
        def __init__(self, repo):
            self.repo = repo

        def __enter__(self):
            try:
                self.conn = self.repo._connect()
            except sqlite3.OperationalError as exc:
                raise TransientStorageError(f"sqlite: {exc}") from exc
            self.conn.row_factory = sqlite3.Row
            try:
                self.conn.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as exc:
                if self.repo._memory_conn is None:
                    self.conn.close()
                raise TransientStorageError(f"sqlite: could not start transaction: {exc}") from exc
            return self.conn

        def __exit__(self, exc_type, exc, tb):
            try:
                if exc_type is None:
                    self.conn.execute("COMMIT")
                else:
                    self.conn.execute("ROLLBACK")
            finally:
                if self.repo._memory_conn is None:
                    self.conn.close()
            if exc_type is not None and issubclass(exc_type, sqlite3.OperationalError):
                raise TransientStorageError(f"sqlite: {exc}") from exc
            if exc_type is not None and issubclass(exc_type, sqlite3.DatabaseError) \
                    and not issubclass(exc_type, sqlite3.IntegrityError):
                raise StorageError(f"sqlite: {exc}") from exc
            return False

    def _tx(self):
        return SQLiteRepository._Tx(self)

    def _read(self, sql, params=()):
        try:
            conn = self._connect()
            conn.row_factory = sqlite3.Row
            try:
                return conn.execute(sql, params).fetchall()
            finally:
                if self._memory_conn is None:
                    conn.close()
        except sqlite3.OperationalError as exc:
            raise TransientStorageError(f"sqlite: {exc}") from exc

    @staticmethod
    def _row_to_enquiry(row):
        return Enquiry.from_dict(dict(row)) if row else None

    @staticmethod
    def _insert_events(conn, events):
        conn.executemany(
            "INSERT OR IGNORE INTO events (id, enquiry_id, at, type, actor, details) VALUES (?,?,?,?,?,?)",
            [(e.id, e.enquiry_id, e.at, e.type, e.actor, json.dumps(e.details, sort_keys=True)) for e in events])

    # -------------------------------------------------------------- contract
    def create(self, enquiry, events):
        data = enquiry.to_dict()
        try:
            with self._tx() as conn:
                row = conn.execute("SELECT * FROM enquiries WHERE id=?", (enquiry.id,)).fetchone()
                if row is not None:
                    return self._row_to_enquiry(row)
                placeholders = ",".join("?" for _ in ENQUIRY_COLUMNS)
                conn.execute(f"INSERT INTO enquiries ({','.join(ENQUIRY_COLUMNS)}) VALUES ({placeholders})",
                             [data[c] for c in ENQUIRY_COLUMNS])
                self._insert_events(conn, events)
            return enquiry
        except sqlite3.IntegrityError as exc:
            # Another process stored the same idempotency key first.
            if enquiry.idempotency_key:
                existing = self.find_by_idempotency_key(enquiry.idempotency_key)
                if existing:
                    return existing
            raise StorageError(f"sqlite integrity error: {exc}") from exc

    def update(self, enquiry, events, expected_version):
        data = enquiry.to_dict()
        with self._tx() as conn:
            row = conn.execute("SELECT version FROM enquiries WHERE id=?", (enquiry.id,)).fetchone()
            if row is None:
                raise NotFoundError(enquiry.id)
            events = list(events)
            applied = events and conn.execute("SELECT 1 FROM events WHERE id=?", (events[0].id,)).fetchone()
            if row["version"] == enquiry.version and applied:
                # this exact update already landed (retry after a lost acknowledgement)
                self._insert_events(conn, events)
                stored = conn.execute("SELECT * FROM enquiries WHERE id=?", (enquiry.id,)).fetchone()
                return self._row_to_enquiry(stored)
            if row["version"] != expected_version:
                raise ConflictError(f"{enquiry.id}: expected version {expected_version}, found {row['version']}")
            cols = [c for c in ENQUIRY_COLUMNS if c != "id"]
            conn.execute(f"UPDATE enquiries SET {', '.join(c + '=?' for c in cols)} WHERE id=? AND version=?",
                         [data[c] for c in cols] + [enquiry.id, expected_version])
            self._insert_events(conn, events)
        return enquiry

    def get(self, enquiry_id):
        rows = self._read("SELECT * FROM enquiries WHERE id=?", (enquiry_id,))
        return self._row_to_enquiry(rows[0]) if rows else None

    def find_by_idempotency_key(self, key):
        rows = self._read("SELECT * FROM enquiries WHERE idempotency_key=?", (key,))
        return self._row_to_enquiry(rows[0]) if rows else None

    def find_by_fingerprint(self, fingerprint, received_since_iso):
        rows = self._read("SELECT * FROM enquiries WHERE fingerprint=? AND received_at>=? "
                          "ORDER BY received_at DESC LIMIT 1", (fingerprint, received_since_iso))
        return self._row_to_enquiry(rows[0]) if rows else None

    def list(self, statuses=None):
        if statuses:
            statuses = list(statuses)
            rows = self._read(f"SELECT * FROM enquiries WHERE status IN ({','.join('?' for _ in statuses)}) "
                              "ORDER BY received_at", statuses)
        else:
            rows = self._read("SELECT * FROM enquiries ORDER BY received_at")
        return [self._row_to_enquiry(r) for r in rows]

    def events(self, enquiry_id):
        rows = self._read("SELECT * FROM events WHERE enquiry_id=? ORDER BY at, rowid", (enquiry_id,))
        out = []
        for r in rows:
            d = dict(r)
            d["details"] = json.loads(d["details"])
            out.append(Event.from_dict(d))
        return out
