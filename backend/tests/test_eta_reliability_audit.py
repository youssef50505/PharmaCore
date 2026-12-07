"""What happens to a receipt when ETA answers 500, times out, or the process dies mid-send.

Measured, not assumed: every test here drives the real outbox (`process_due`, `ingest`, `queue_summary`) against the
sqlite database the other queue tests use, with a client that fails the way the network fails.
"""
import json
import threading
import time
from datetime import timedelta

import pytest

from app.core.database import SessionLocal
from app.models import EtaOutbox
from app.modules.finance import einvoice_codes as codes
from app.modules.finance import einvoice_queue as q
from app.modules.finance.einvoice_client import EtaRetryableError, SubmitResult
from tests.test_einvoice_queue import NOW, db, make_sale  # noqa: F401  (fixture re-exported for pytest)


def _uuid_in(body: bytes) -> str:
    return json.loads(body)["receipts"][0]["header"]["uuid"]


class Ok:
    def __init__(self, sent, uuid):
        self.sent, self.uuid = sent, uuid

    def submit(self, body):
        self.sent.append(_uuid_in(body))
        return SubmitResult("sub-1", accepted=[{"uuid": self.uuid, "longId": "L"}])

    def get_submission(self, sub):
        return []


def test_the_queue_survives_a_crash_in_the_middle_of_a_send(db):  # noqa: F811
    """Q1: the row is committed before the network call, so a process that dies mid-send leaves it queued."""
    make_sale(db, 1)
    q.ingest(db, NOW)
    row = db.query(EtaOutbox).one()
    uuid0, payload = row.uuid, row.payload

    class Dying:
        def submit(self, body):
            raise KeyboardInterrupt("power cut in the middle of the POST")

        def get_submission(self, sub):
            return []

    with pytest.raises(KeyboardInterrupt):
        q.process_due(db, lambda cfg: Dying(), lambda cfg: None, NOW)
    db.rollback()
    db.close()

    fresh = SessionLocal()  # what a restarted process gets
    try:
        again = fresh.query(EtaOutbox).one()
        assert again.status == "queued"
        assert again.uuid == uuid0 and again.payload == payload
        assert not again.attempts  # the crash is not counted as an attempt
        # the claim the crashed cycle took expires after CLAIM_SECONDS, so nothing else sends it in the meantime
        early = []
        q.process_due(fresh, lambda cfg: Ok(early, uuid0), lambda cfg: None, NOW + timedelta(seconds=1))
        assert early == []
        sent = []
        q.process_due(fresh, lambda cfg: Ok(sent, uuid0), lambda cfg: None, NOW + timedelta(seconds=q.CLAIM_SECONDS + 1))
        assert sent == [uuid0]
        assert fresh.query(EtaOutbox).one().status == "submitted"
    finally:
        fresh.close()


def test_a_timeout_is_retried_with_the_same_document_and_uuid(db):  # noqa: F811
    """Q2: ETA may have received the document and only the reply was lost. The retry must be the same receipt."""
    make_sale(db, 1)
    q.ingest(db, NOW)
    row = db.query(EtaOutbox).one()
    uuid0 = row.uuid

    class Timeout:
        def submit(self, body):
            raise EtaRetryableError("ETA unreachable (ReadTimeout)")

        def get_submission(self, sub):
            return []

    q.process_due(db, lambda cfg: Timeout(), lambda cfg: None, NOW)
    db.refresh(row)
    assert row.status == "queued"
    assert row.attempts == 1
    assert row.next_attempt_at == NOW + timedelta(seconds=60)
    assert row.uuid == uuid0

    sent = []
    q.process_due(db, lambda cfg: Ok(sent, uuid0), lambda cfg: None, NOW + timedelta(seconds=61))
    assert sent == [uuid0]  # the same UUID: ETA treats it as the same document, not a second invoice
    assert db.query(EtaOutbox).one().uuid == uuid0


def test_backoff_grows_and_nothing_is_dead_lettered(db):  # noqa: F811
    """Q3: retry intervals, and what a receipt looks like after ten failures."""
    make_sale(db, 1)
    q.ingest(db, NOW)

    class Fail:
        def submit(self, body):
            raise EtaRetryableError("ETA busy (HTTP 503)")

        def get_submission(self, sub):
            return []

    gaps, t = [], NOW
    for _ in range(10):
        q.process_due(db, lambda cfg: Fail(), lambda cfg: None, t)
        row = db.query(EtaOutbox).one()
        gaps.append(int((row.next_attempt_at - t).total_seconds()))
        t = row.next_attempt_at
    assert gaps == [60, 300, 900, 3600, 10800, 10800, 10800, 10800, 10800, 10800]
    row = db.query(EtaOutbox).one()
    assert row.status == "queued" and row.attempts == 10  # never dead-lettered, never marked invalid
    assert row.last_error.startswith("ETA busy")
    summary = q.queue_summary(db, now=NOW + timedelta(hours=25))
    assert summary["counts"]["queued"] == 1 and summary["at_risk"] == 1


def test_a_sent_receipt_is_never_sent_again(db):  # noqa: F811
    """Q4: after ETA accepts, the row is submitted with its UUID stored, and no later cycle picks it up."""
    make_sale(db, 1)
    q.ingest(db, NOW)
    row = db.query(EtaOutbox).one()
    sent = []
    q.process_due(db, lambda cfg: Ok(sent, row.uuid), lambda cfg: None, NOW)
    db.refresh(row)
    assert row.status == "submitted" and row.submission_uuid == "sub-1" and row.next_attempt_at is None
    again = []
    q.process_due(db, lambda cfg: Ok(again, row.uuid), lambda cfg: None, NOW + timedelta(hours=3))
    assert again == []
    assert db.query(EtaOutbox).one().status == "submitted"


def test_two_overlapping_cycles_do_not_send_the_same_receipt_twice(db):  # noqa: F811
    """The worker loop and the owner's "run now" button are two cycles that can overlap: neither may submit a receipt
    the other is already sending."""
    make_sale(db, 1)
    q.ingest(db, NOW)
    row = db.query(EtaOutbox).one()
    uuid0 = row.uuid
    submitted = []
    release = threading.Event()

    class Slow:
        def submit(self, body):
            submitted.append(_uuid_in(body))
            release.wait(10)
            return SubmitResult("sub-1", accepted=[{"uuid": uuid0, "longId": "L"}])

        def get_submission(self, sub):
            return []

    other = SessionLocal()

    def worker_cycle():
        try:
            q.process_due(other, lambda cfg: Slow(), lambda cfg: None, NOW)
        finally:
            other.close()

    t = threading.Thread(target=worker_cycle)
    t.start()
    time.sleep(0.3)  # the worker is inside its POST now
    try:
        q.process_due(db, lambda cfg: Ok(submitted, uuid0), lambda cfg: None, NOW)
    finally:
        release.set()
        t.join(15)
    assert submitted.count(uuid0) == 1, f"the same receipt was submitted {submitted.count(uuid0)} times"


def test_stuck_is_a_reading_of_the_queue_not_a_status(db):  # noqa: F811
    """The owner's one list: ten tries and still queued is stuck, nine is not, and the row stays queued in the DB."""
    make_sale(db, 1)
    q.ingest(db, NOW)
    assert q.queue_summary(db, now=NOW)["stuck"] == 0  # fresh, nothing wrong

    row = db.query(EtaOutbox).one()
    row.attempts = q.STUCK_ATTEMPTS - 1
    db.commit()
    assert q.queue_summary(db, now=NOW)["stuck"] == 0  # nine tries is slow, not stuck

    row.attempts = q.STUCK_ATTEMPTS
    db.commit()
    summary = q.queue_summary(db, now=NOW)
    assert summary["stuck"] == 1
    assert summary["stuck_rows"][0]["id"] == row.id
    assert summary["stuck_rows"][0]["attempts"] == q.STUCK_ATTEMPTS
    assert summary["stuck_rows"][0]["receipt_number"] == row.receipt_number
    assert summary["counts"]["queued"] == 1  # stuck did not create a new bucket
    assert row.status == "queued"  # stuck is not a status in the database


def test_a_receipt_past_the_deadline_is_stuck_even_with_no_failures(db):  # noqa: F811
    """A blocked receipt that never even got a try still runs out of time, and that has to show up too."""
    make_sale(db, 1)
    q.ingest(db, NOW)
    assert q.queue_summary(db, now=NOW + timedelta(hours=23))["stuck"] == 0
    late = q.queue_summary(db, now=NOW + timedelta(hours=codes.SUBMIT_DEADLINE_HOURS + 1))
    assert late["stuck"] == 1
    assert late["stuck_rows"][0]["attempts"] == 0
    assert late["stuck_rows"][0]["age_hours"] >= codes.SUBMIT_DEADLINE_HOURS


def test_a_sent_receipt_is_never_listed_as_stuck(db):  # noqa: F811
    """Whatever its age or attempts, an accepted receipt is done: it must not clutter the owner's stuck list."""
    make_sale(db, 1)
    q.ingest(db, NOW)
    row = db.query(EtaOutbox).one()
    q.process_due(db, lambda cfg: Ok([], row.uuid), lambda cfg: None, NOW)
    db.refresh(row)
    assert row.status == "submitted"
    row.attempts = 40
    db.commit()
    assert q.queue_summary(db, now=NOW + timedelta(hours=48))["stuck"] == 0


def test_a_cycle_that_outlives_its_claim_cannot_have_its_rows_taken(db, monkeypatch):  # noqa: F811
    """Q5, measured: a batch that falls back to one-by-one runs for hours, far past the 15-minute claim.

    A second cycle (the owner's "run now" button, or a second worker process) that starts while the first is still
    sending must not take rows the first cycle has not finished with: that is a second POST of the same UUID, which
    ETA answers with 422 duplicate submission and which burns the row's attempts.
    """
    from app.modules.finance.einvoice_client import EtaRejectedError

    for n in range(40):
        make_sale(db, n + 1)
    db.commit()
    q.ingest(db, NOW)
    t0 = NOW + timedelta(minutes=5)
    fake = {"now": t0}
    monkeypatch.setattr(q.clock, "now", lambda: fake["now"])

    sent: list[str] = []
    taken_by_second: list[str] = []

    class SlowRejecting:
        def submit(self, body):
            rows = json.loads(body)["receipts"]
            if len(rows) > 1:
                raise EtaRejectedError("400", "batch rejected")
            uuid = rows[0]["header"]["uuid"]
            sent.append(uuid)
            fake["now"] += timedelta(seconds=120)  # two minutes per POST on a slow ETA
            if len(sent) == 10:  # 20 minutes in: the claim from the cycle start is long gone
                class Second:
                    def submit(self, inner):
                        again = json.loads(inner)["receipts"]
                        taken_by_second.extend(r["header"]["uuid"] for r in again)
                        return SubmitResult("sub-2", accepted=[{"uuid": r["header"]["uuid"]} for r in again])

                    def get_submission(self, sub):
                        return []

                q.process_due(db, lambda cfg: Second(), lambda cfg: None, fake["now"])
            return SubmitResult("sub-1", accepted=[{"uuid": uuid, "longId": "L"}])

        def get_submission(self, sub):
            return []

    q.process_due(db, lambda cfg: SlowRejecting(), lambda cfg: None, t0)
    assert len(sent) == 40  # the first cycle sent every receipt once
    assert taken_by_second == []  # and nothing was still up for grabs while it worked
