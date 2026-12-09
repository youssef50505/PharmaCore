"""Tests for the supplier balance gap and the ETA worker loop (issue #2555).

`balance_gap` is the figure an owner chases when a supplier's balance does not match its documents. `run_cycle`,
`main` and `run_once` are the background loop that drains the e-invoice queue, and a loop that dies on one bad
cycle is the difference between invoices that reach ETA and invoices that sit in the queue until the deadline.
"""
from datetime import datetime
from decimal import Decimal
from unittest import mock

from app.core.database import Base, SessionLocal, engine
from app.core.clock import now as clock_now
from app.models import Customer, Sale, Supplier, SupplierPayment
from app.modules.finance import einvoice_queue, einvoice_worker
from app.modules.purchasing.suppliers_service import balance_gap


def setup_module(module):
    """The schema this module writes to.

    Each case makes the supplier it works on and deletes it again. The suite shares one database, so a supplier left by
    another module, or by the demo seed, is not something this file can count on being there.
    """
    Base.metadata.create_all(bind=engine)


def _a_supplier(db, balance_due=Decimal("500.00")):
    supplier = Supplier(name_en="Balance Gap Co", name_ar="شركة فرق الرصيد", balance_due=balance_due)
    db.add(supplier)
    db.commit()
    return supplier


def test_balance_gap_is_what_the_documents_do_not_explain():
    """A balance typed lower than the documents add up to leaves exactly that much unexplained."""
    db = SessionLocal()
    try:
        supplier = _a_supplier(db)
        original = Decimal(str(supplier.balance_due or 0))
        before = balance_gap(db, supplier)
        supplier.balance_due = original - Decimal("50.00")
        db.commit()
        assert before - balance_gap(db, supplier) == Decimal("50.00")
        supplier.balance_due = original
        db.commit()
        assert balance_gap(db, supplier) == before
    finally:
        db.delete(supplier)
        db.commit()
        db.close()


def test_balance_gap_treats_a_payment_as_a_document_that_explains_the_balance():
    """A payment and the matching drop in the balance cancel out: what the documents explain stays explained."""
    db = SessionLocal()
    try:
        supplier = _a_supplier(db)
        original = Decimal(str(supplier.balance_due or 0))
        before = balance_gap(db, supplier)
        payment = SupplierPayment(supplier_id=supplier.id, amount=Decimal("50.00"),
                                  payment_method="cash", paid_at=clock_now())
        db.add(payment)
        supplier.balance_due = original - Decimal("50.00")
        db.commit()
        assert balance_gap(db, supplier) == before
        db.delete(payment)
        supplier.balance_due = original
        db.commit()
    finally:
        db.delete(supplier)
        db.commit()
        db.close()


def test_run_cycle_hands_back_what_the_queue_answered():
    """One worker cycle is one queue pass, and its summary is what the log prints."""
    summary = {"ingest": {"queued": 1}, "send": {"sent": 2}}
    with mock.patch.object(einvoice_worker, "run_once", return_value=summary) as once:
        assert einvoice_worker.run_cycle() == summary
    assert once.called


def test_run_cycle_survives_a_failing_cycle():
    """A cycle that raises is logged and swallowed: one bad pass must not stop the loop for the rest of the day."""
    with mock.patch.object(einvoice_worker, "run_once", side_effect=RuntimeError("ETA is down")):
        assert einvoice_worker.run_cycle() is None


def test_main_runs_the_number_of_cycles_it_was_asked_for():
    """`main(max_cycles=n)` is the loop: n cycles, no sleeping after the last one."""
    calls = []

    def fake_cycle():
        calls.append(1)
        return {"ingest": {}, "send": {}}

    with mock.patch.object(einvoice_worker, "run_cycle", side_effect=fake_cycle), \
            mock.patch.object(einvoice_worker.time, "sleep") as slept:
        einvoice_worker.main(max_cycles=3)
    assert len(calls) == 3
    assert slept.call_count == 2, "no sleep after the last cycle"


def test_run_once_returns_one_summary_per_stage():
    """A queue pass answers for every stage it ran: ingest, unblocked, send and poll."""
    db = SessionLocal()
    try:
        out = einvoice_queue.run_once(db, now=clock_now())
    finally:
        db.close()
    assert set(out) == {"ingest", "unblocked", "send", "poll"}
