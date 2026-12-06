"""pg_serialize waits for a real concurrent writer, and gives up loudly instead of waiting forever.

The money writers serialize on a transaction-scoped advisory lock. That lock is released at commit or rollback,
so a session that never comes back (an abandoned connection, a killed worker mid-request) holds it for good, and
the blocking `pg_advisory_xact_lock` made every later writer on the same key wait with no ceiling: a shard sat
for 21 minutes with nothing in its log. The wait is now bounded by SERIALIZE_WAIT_SECONDS and a hit ceiling
raises the named 503 `serialize_lock_timeout`, so a stuck lock surfaces as an error. Ordinary contention is
unchanged: a writer that is really working still gets the lock and its transaction runs as before.

Runs only when PHARMACORE_TEST_PG points at a scratch PostgreSQL (same convention as the other PG tests); on
SQLite pg_serialize is a no-op and there is no lock to wait on."""
import os
import sys
import threading
import time
import unittest
import zlib
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import text  # noqa: E402

from app.core.database import SessionLocal, engine  # noqa: E402
from app.core.errors import ApiError  # noqa: E402
from app.shared import dedupe  # noqa: E402

CEILING = 2.0  # the production ceiling is 60s; the test shortens it so the proof takes seconds
KEY = "serialize-lock-test"


def take_lock(db, key):
    db.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": dedupe.lock_key(key)})


@unittest.skipUnless(os.environ.get("PHARMACORE_TEST_PG"), "set PHARMACORE_TEST_PG to a scratch postgres URL")
class SerializeLockCeilingTests(unittest.TestCase):
    def setUp(self):
        self.holder = engine.connect()  # stands in for a worker that took the lock and never came back

    def tearDown(self):
        self.holder.rollback()
        self.holder.close()

    def test_01_the_key_is_the_one_the_blocking_call_used(self):
        # no caller's serialization changes: the same key string maps to the same advisory lock as before
        self.assertEqual(dedupe.lock_key("advances-write"), zlib.crc32(b"advances-write") - 2 ** 31)
        self.assertEqual(dedupe.lock_key("advance:1:2"), zlib.crc32(b"advance:1:2") - 2 ** 31)

    def test_02_a_lock_held_by_an_abandoned_session_fails_loudly_instead_of_waiting_forever(self):
        take_lock(self.holder, KEY)  # abandoned: this connection never commits or rolls back on its own
        outcome = {}

        def call():
            db = SessionLocal()
            try:
                dedupe.pg_serialize(db, KEY)
                outcome["ok"] = True
            except ApiError as exc:  # the named ceiling error, not a hang and not a 500
                outcome["error"] = exc
            finally:
                db.close()

        with mock.patch.object(dedupe, "SERIALIZE_WAIT_SECONDS", CEILING):
            worker = threading.Thread(target=call, daemon=True)
            started = time.monotonic()
            worker.start()
            worker.join(CEILING + 4)
            elapsed = time.monotonic() - started
            if worker.is_alive():
                # the old blocking call is still waiting on the abandoned session: release it, then fail
                self.holder.rollback()
                worker.join(10)
                self.fail(f"pg_serialize waited {elapsed:.1f}s on an abandoned lock instead of giving up "
                          f"at the {CEILING}s ceiling")

        self.assertNotIn("ok", outcome, "a lock held by someone else must never be handed out")
        error = outcome.get("error")
        self.assertIsNotNone(error, f"expected the named ceiling error, got {outcome}")
        self.assertEqual(error.code, "serialize_lock_timeout")
        self.assertEqual(error.status_code, 503)
        self.assertLess(elapsed, CEILING + 3, "the ceiling must hold, with room for scheduling")

    def test_03_a_real_concurrent_writer_still_waits_and_succeeds(self):
        # the first writer does real work inside its transaction; the second must wait for it and then go through
        order = []
        first_committed = {}
        second_entered = {}

        def first():
            db = SessionLocal()
            try:
                dedupe.pg_serialize(db, KEY)
                order.append("first-in")
                time.sleep(0.4)
                db.commit()
                first_committed["at"] = time.monotonic()
            finally:
                db.close()

        def second():
            db = SessionLocal()
            try:
                time.sleep(0.05)  # arrive while the first writer is inside its transaction
                dedupe.pg_serialize(db, KEY)
                second_entered["at"] = time.monotonic()
                order.append("second-in")
                db.commit()
            finally:
                db.close()

        with mock.patch.object(dedupe, "SERIALIZE_WAIT_SECONDS", CEILING):
            workers = [threading.Thread(target=first), threading.Thread(target=second)]
            started = time.monotonic()
            [w.start() for w in workers]
            [w.join(CEILING + 5) for w in workers]
            elapsed = time.monotonic() - started
            self.assertFalse(any(w.is_alive() for w in workers), "ordinary contention must not hit the ceiling")

        self.assertIn("at", first_committed)
        self.assertLess(order.index("first-in"), order.index("second-in"), "the second writer must come second")
        # the second writer only got the lock once the first transaction had ended: that is the serialization
        self.assertGreaterEqual(second_entered["at"], first_committed["at"])
        self.assertGreaterEqual(elapsed, 0.4, "the second writer must have waited for the first transaction")
