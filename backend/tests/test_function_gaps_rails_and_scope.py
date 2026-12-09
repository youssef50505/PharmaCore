"""Tests for the return/refund rail helpers, the pay-setting reader and the report scope (issue #2555).

Each of these turns stored money into the figure a report or a drawer counts, and none of them had a test of
its own: they were only reached through a whole invoice, a whole day or a whole report.
"""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

from app.models import Sale, SystemSetting
from app.modules.analytics.reports_schemas import _Scope
from app.modules.hr.attendance_report_service import setting_float
from app.modules.pos.daily_closing_service import _refund_rails, _return_rails
from app.core.database import Base, SessionLocal, engine
from app.modules.platform.seed import seed_database


def setup_module(module):
    """One seeded shop: the scope tests need real invoices, and the setting tests need the settings table."""
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        if db.query(Sale).count() == 0:
            seed_database(db)
    finally:
        db.close()


def _db():
    SystemSetting.__table__.create(bind=engine, checkfirst=True)
    return SessionLocal()


def test_return_rails_reads_the_stored_split_and_drops_the_zero_legs():
    """A return stored with its per-rail split pays back on exactly the rails that carried money."""
    ret = SimpleNamespace(rails='{"cash": "60.00", "card": "40.00", "wallet": "0"}',
                          refund_method="cash", refund_amount=Decimal("100.00"),
                          company_part=Decimal("0"), debt_part=Decimal("0"))
    assert _return_rails(ret) == {"cash": Decimal("60.00"), "card": Decimal("40.00")}


def test_return_rails_falls_back_to_the_single_method_minus_the_parts_that_were_not_money():
    """Without a stored split: the refund method carries what is left after the company share and the debt part."""
    ret = SimpleNamespace(rails=None, refund_method="cash", refund_amount=Decimal("100.00"),
                          company_part=Decimal("30.00"), debt_part=Decimal("20.00"))
    assert _return_rails(ret) == {"cash": Decimal("50.00")}


def test_return_rails_with_nothing_left_hands_back_nothing():
    """A return that only cancelled debt or a company share paid no rail at all: an empty split, not a zero row."""
    ret = SimpleNamespace(rails=None, refund_method="cash", refund_amount=Decimal("100.00"),
                          company_part=Decimal("60.00"), debt_part=Decimal("40.00"))
    assert _return_rails(ret) == {}


def test_return_rails_treats_unreadable_json_as_no_split():
    """A stored split that cannot be parsed is not a crash in the daily closing: the single rail decides."""
    ret = SimpleNamespace(rails="{not json", refund_method="card", refund_amount=Decimal("25.00"),
                          company_part=Decimal("0"), debt_part=Decimal("0"))
    assert _return_rails(ret) == {"card": Decimal("25.00")}


def test_refund_rails_on_a_single_tender_sale_returns_the_rail_it_was_paid_on():
    """A whole-invoice refund gives the money back the way it came in: one tender, one rail."""
    sale = SimpleNamespace(payments=[], refund_debt_cancelled=None, cash_at_door=False,
                           payment_method="card", total_amount=Decimal("114.00"))
    assert _refund_rails(sale) == {"card": Decimal("114.00")}


def test_setting_float_reads_the_stored_number():
    db = _db()
    try:
        db.query(SystemSetting).filter(SystemSetting.key == "test_function_gaps_rate").delete()
        db.add(SystemSetting(key="test_function_gaps_rate", value="2.5"))
        db.commit()
        assert setting_float(db, "test_function_gaps_rate", 1.0) == 2.5
    finally:
        db.close()


def test_setting_float_falls_back_on_a_missing_or_unusable_value():
    """Pay settings are free text: a missing, empty, non-numeric or non-finite value is the default, never NaN pay."""
    db = _db()
    try:
        for value in ("", "abc", "nan"):
            db.query(SystemSetting).filter(SystemSetting.key == "test_function_gaps_bad").delete()
            db.add(SystemSetting(key="test_function_gaps_bad", value=value))
            db.commit()
            assert setting_float(db, "test_function_gaps_bad", 7.0) == 7.0
        db.query(SystemSetting).filter(SystemSetting.key == "test_function_gaps_absent").delete()
        db.commit()
        assert setting_float(db, "test_function_gaps_absent", 3.0) == 3.0
    finally:
        db.close()


def test_setting_float_refuses_a_value_outside_its_bounds():
    """A multiplier below its floor or above its ceiling is the default, so a typo cannot pay overtime at 500x."""
    db = _db()
    try:
        db.query(SystemSetting).filter(SystemSetting.key == "test_function_gaps_bounds").delete()
        db.add(SystemSetting(key="test_function_gaps_bounds", value="500"))
        db.commit()
        assert setting_float(db, "test_function_gaps_bounds", 1.5, lo=0.5, hi=3) == 1.5
    finally:
        db.close()


def test_scope_with_no_narrowing_is_the_completed_sales_query():
    """An unscoped report counts exactly the completed invoices, no more and no fewer."""
    db = _db()
    try:
        plain = db.query(Sale).filter(Sale.status == "completed").count()
        scoped = _Scope(None, None, None).apply(db.query(Sale)).count()
        assert scoped == plain
    finally:
        db.close()


def test_scope_narrows_to_one_branch_and_one_window():
    """A branch-and-window scope returns only completed invoices of that branch inside the window."""
    db = _db()
    try:
        sale = db.query(Sale).filter(Sale.status == "completed", Sale.branch_id.isnot(None)).first()
        if sale is None:
            return  # nothing to narrow: the unscoped case above already exercises the function
        start = sale.created_at - timedelta(minutes=1)
        end = sale.created_at + timedelta(minutes=1)
        rows = _Scope(sale.branch_id, start, end).apply(db.query(Sale)).all()
        assert rows, "the invoice that set the window has to be in it"
        assert all(r.status == "completed" and r.branch_id == sale.branch_id for r in rows)
        assert all(start <= r.created_at < end for r in rows)
    finally:
        db.close()
