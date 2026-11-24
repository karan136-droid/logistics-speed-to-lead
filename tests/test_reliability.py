"""Safe retry, honest status handling and repository contract tests."""
import ast
import os
import sqlite3
import tempfile
import threading
import unittest

from leadflow import demo_data as d
from leadflow.adapters.notify.memory import RecordingNotifier
from leadflow.adapters.storage.fault_injection import FaultInjectingRepository
from leadflow.adapters.storage.memory import InMemoryRepository
from leadflow.adapters.storage.sqlite import SQLiteRepository
from leadflow.core import (ConflictError, EventType, NotificationStatus, Status, StorageError,
                           TransientStorageError)
from tests.helpers import ROOT, make_engine


def sqlite_repo(testcase):
    tmp = tempfile.TemporaryDirectory()
    testcase.addCleanup(tmp.cleanup)
    return SQLiteRepository(os.path.join(tmp.name, "r.db"))


class RetryTests(unittest.TestCase):
    def setUp(self):
        self.inner = sqlite_repo(self)
        self.repo = FaultInjectingRepository(self.inner)
        self.engine, self.clock = make_engine(self.repo, attempts=3)

    def test_transient_failure_before_write_is_retried_and_stored_once(self):
        self.repo.fail_next(2, mode="before")
        r = self.engine.submit(d.CUSTOMS)
        self.assertEqual(r.outcome, "created")
        self.assertEqual(len(self.inner.list()), 1)
        self.assertEqual(len([e for e in self.inner.events(r.enquiry.id) if e.type == EventType.RECEIVED]), 1)

    def test_lost_acknowledgement_does_not_duplicate(self):
        # write commits, then the "network" drops the ack; engine retries the same id
        self.repo.fail_next(1, mode="after")
        r = self.engine.submit(d.CUSTOMS)
        self.assertEqual(r.outcome, "created")
        self.assertEqual(len(self.inner.list()), 1)
        events = self.inner.events(r.enquiry.id)
        self.assertEqual(len([e for e in events if e.type == EventType.RECEIVED]), 1)

    def test_lost_ack_on_update_is_idempotent(self):
        r = self.engine.submit(d.CUSTOMS)
        self.repo.fail_next(1, mode="after")
        self.engine.start_review(r.enquiry.id, "Ops")
        stored = self.inner.get(r.enquiry.id)
        self.assertEqual(stored.status, Status.IN_REVIEW)
        self.assertEqual(len([e for e in self.inner.events(r.enquiry.id) if e.type == EventType.REVIEW_STARTED]), 1)

    def test_permanent_failure_is_reported_and_nothing_is_stored(self):
        self.repo.fail_next(0, permanent=True)
        with self.assertRaises(StorageError):
            self.engine.submit(d.CUSTOMS)
        self.assertEqual(self.inner.list(), [])
        # storage recovers; the client resubmits the same form (same key) -> one record
        self.repo.fail_next(0)
        first = self.engine.submit(d.CUSTOMS, idempotency_key="k1")
        again = self.engine.submit(d.CUSTOMS, idempotency_key="k1")
        self.assertEqual((first.outcome, again.outcome), ("created", "duplicate"))
        self.assertEqual(len(self.inner.list()), 1)

    def test_failed_assignment_write_is_honest_and_recoverable(self):
        # create succeeds (1 write), then assignment write fails all 3 attempts
        calls = {"n": 0}
        original = self.inner.update

        def flaky_update(*a, **kw):
            calls["n"] += 1
            if calls["n"] <= 3:
                raise TransientStorageError("sheet quota exceeded")
            return original(*a, **kw)

        self.inner.update = flaky_update
        r = self.engine.submit(d.CUSTOMS)
        self.assertEqual(r.outcome, "created")
        self.assertEqual(r.steps["stored"]["status"], "ok")
        self.assertEqual(r.steps["assigned"]["status"], "failed")
        self.assertEqual(r.steps["owner_notified"]["status"], "skipped")
        self.assertIn("did not complete", r.message)
        stored = self.inner.get(r.enquiry.id)
        self.assertEqual(stored.status, Status.NEW)        # not shown as assigned
        self.assertIsNone(stored.owner_id)
        self.assertEqual([x["id"] for x in self.engine.list_view("new")], [stored.id])
        self.assertIn("Assign an owner", self.engine.describe(stored)["next_action"])
        # operator recovers it from the "new" queue
        fixed = self.engine.reassign(stored.id, "customs-desk", "Ops", "auto-assignment failed")
        self.assertEqual((fixed.status, fixed.owner_id), (Status.ASSIGNED, "customs-desk"))

    def test_notification_failure_is_recorded_and_retryable(self):
        notifier = RecordingNotifier(fail=True)
        engine, _ = make_engine(InMemoryRepository(), notifier=notifier)
        r = engine.submit(d.CUSTOMS)
        self.assertEqual(r.steps["assigned"]["status"], "ok")
        self.assertEqual(r.steps["owner_notified"]["status"], "failed")
        e = engine.repo.get(r.enquiry.id)
        self.assertEqual(e.notification_status, NotificationStatus.FAILED)
        self.assertIn("Retry the owner notification", engine.describe(e)["next_action"])
        notifier.fail = False
        e, step = engine.retry_notification(e.id, "Ops")
        self.assertEqual(step["status"], "ok")
        self.assertEqual(e.notification_status, NotificationStatus.SENT)
        types = [x.type for x in engine.repo.events(e.id)]
        self.assertIn(EventType.NOTIFICATION_FAILED, types)
        self.assertIn(EventType.NOTIFIED, types)

    def test_concurrent_identical_submissions_store_one_record(self):
        results = []

        def go():
            results.append(self.engine.submit(d.WAREHOUSING, idempotency_key="same").outcome)

        threads = [threading.Thread(target=go) for _ in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sorted(results), ["created"] + ["duplicate"] * 7)
        self.assertEqual(len(self.inner.list()), 1)


class RepositoryContractTests(unittest.TestCase):
    """Behaviour every EnquiryRepository adapter must share."""

    def repos(self):
        return [InMemoryRepository(), sqlite_repo(self)]

    def test_create_is_idempotent_and_update_is_versioned(self):
        for repo in self.repos():
            with self.subTest(repo=type(repo).__name__):
                engine, _ = make_engine(repo)
                e = engine.submit(d.CUSTOMS).enquiry
                self.assertEqual(repo.create(e, []).id, e.id)
                self.assertEqual(len(repo.list()), 1)
                stale = repo.get(e.id)
                engine.start_review(e.id, "Ops")
                from dataclasses import replace
                with self.assertRaises(ConflictError):
                    repo.update(replace(stale, version=stale.version + 1, status="responded"), [],
                                expected_version=stale.version)

    def test_sqlite_unique_index_blocks_duplicate_idempotency_keys(self):
        repo = sqlite_repo(self)
        engine, _ = make_engine(repo)
        e = engine.submit(d.CUSTOMS, idempotency_key="dup-key").enquiry
        from dataclasses import replace
        clone = replace(e, id="ENQ-OTHER", fingerprint="different")
        stored = repo.create(clone, [])
        self.assertEqual(stored.id, e.id)          # returns the original, no second row
        self.assertEqual(len(repo.list()), 1)

    def test_sqlite_locked_database_maps_to_transient_error(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "lock.db")
        repo = SQLiteRepository(path)
        engine, _ = make_engine(repo)
        engine.retry_policy = type(engine.retry_policy)(attempts=1, base_delay_seconds=0)
        blocker = sqlite3.connect(path, timeout=0, isolation_level=None)
        blocker.execute("BEGIN EXCLUSIVE")
        try:
            import leadflow.adapters.storage.sqlite as mod
            orig = mod.SQLiteRepository._connect

            def fast(self_):
                c = orig(self_)
                c.execute("PRAGMA busy_timeout=50")
                return c
            mod.SQLiteRepository._connect = fast
            try:
                with self.assertRaises(TransientStorageError):
                    engine.submit(d.CUSTOMS)
            finally:
                mod.SQLiteRepository._connect = orig
        finally:
            blocker.execute("ROLLBACK")
            blocker.close()
        self.assertEqual(repo.list(), [])


class PortabilityTests(unittest.TestCase):
    def test_core_has_no_adapter_framework_or_third_party_imports(self):
        core_dir = os.path.join(ROOT, "leadflow", "core")
        allowed_stdlib = {"dataclasses", "datetime", "hashlib", "json", "logging", "re", "threading",
                          "time", "typing", "uuid"}
        for name in os.listdir(core_dir):
            if not name.endswith(".py"):
                continue
            with open(os.path.join(core_dir, name), encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    mods = [a.name.split(".")[0] for a in node.names]
                elif isinstance(node, ast.ImportFrom):
                    if node.level:      # relative import inside core
                        self.assertNotIn("adapters", node.module or "", name)
                        continue
                    mods = [node.module.split(".")[0]]
                else:
                    continue
                for m in mods:
                    self.assertIn(m, allowed_stdlib, f"core/{name} imports {m}")

    def test_no_assignment_specific_names_in_code_or_config(self):
        banned = ["totem", "karan"]
        for folder in ("leadflow", "config"):
            for dirpath, _, files in os.walk(os.path.join(ROOT, folder)):
                for f in files:
                    if f.endswith((".py", ".json", ".js", ".html", ".css")):
                        with open(os.path.join(dirpath, f), encoding="utf-8") as fh:
                            text = fh.read().lower()
                        for word in banned:
                            self.assertNotIn(word, text, f"{f} mentions {word!r}")


if __name__ == "__main__":
    unittest.main()
