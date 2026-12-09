"""Tests for three money-path functions nothing exercised (issue #2555).

The duplicate-phone guard keeps two customer cards from sharing one number, the credit-return split decides how much
cash a return on a credit sale actually handed back, and the opening-party list is what the owner reads on the first
day of the books. Each was only reached through a whole screen or a whole return.
"""
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

from app.core.database import Base, SessionLocal, engine
from app.models import Customer, PartyOpeningBalance, Sale, SaleReturn, Supplier
from app.modules.customers.customers_service import _phone_taken
from app.modules.finance.opening_parties import party_list
from app.modules.pos.shift_read_model import credit_return_cash_part


def setup_module(module):
    """The schema this module writes to.

    Every case makes the row it needs and deletes it again. Nothing here borrows a customer or a supplier from the demo
    seed: the suite shares one database, so a row another module happened to leave behind is not something this file
    can rely on.
    """
    Base.metadata.create_all(bind=engine)


def _db():
    return SessionLocal()


def _a_customer(db, phone, name_en="Gap Test Customer"):
    customer = Customer(name_en=name_en, phone=phone)
    db.add(customer)
    db.commit()
    return customer


def _drop_customer(db, phone):
    db.query(Customer).filter(Customer.phone == phone).delete()
    db.commit()


def test_phone_taken_sees_the_number_already_on_file():
    """The guard that stops two customer cards sharing one phone number."""
    db = _db()
    try:
        customer = _a_customer(db, "010000009101")
        assert _phone_taken(db, customer.phone) is True
    finally:
        _drop_customer(db, "010000009101")
        db.close()


def test_phone_taken_leaves_an_unused_number_alone():
    """A number nobody carries is free."""
    db = _db()
    try:
        assert _phone_taken(db, "0100000000099") is False
    finally:
        db.close()


def test_phone_taken_excludes_the_customer_being_edited():
    """Editing a card without changing its number is not a duplicate of itself."""
    db = _db()
    try:
        customer = _a_customer(db, "010000009102")
        assert _phone_taken(db, customer.phone, own_id=customer.id) is False
    finally:
        _drop_customer(db, "010000009102")
        db.close()


def test_credit_return_cash_part_is_zero_when_no_cash_left_the_drawer():
    """A cash return and a stand-alone return (no invoice) hand back no drawer cash on the credit rail."""
    db = _db()
    try:
        cash = SimpleNamespace(refund_method="cash", sale_id=1, refund_amount=Decimal("100"), debt_part=None)
        assert credit_return_cash_part(db, cash) == Decimal("0")
        standalone = SimpleNamespace(refund_method="credit", sale_id=None, refund_amount=Decimal("100"), debt_part=None)
        assert credit_return_cash_part(db, standalone) == Decimal("0")
    finally:
        db.close()


def test_credit_return_cash_part_reads_the_split_stored_with_the_return():
    """A credit-sale return stored its debt part: the rest is the cash the customer had already paid."""
    db = _db()
    try:
        ret = SimpleNamespace(refund_method="credit", sale_id=1, refund_amount=Decimal("100.00"),
                              debt_part=Decimal("40.00"))
        assert credit_return_cash_part(db, ret) == Decimal("60.00")
        all_debt = SimpleNamespace(refund_method="credit", sale_id=1, refund_amount=Decimal("100.00"),
                                   debt_part=Decimal("100.00"))
        assert credit_return_cash_part(db, all_debt) == Decimal("0.00")
    finally:
        db.close()


def test_party_list_shows_an_opening_balance_with_the_party_name():
    """The first-day list: the party's opening amount appears with its name, and the supplier total carries it."""
    db = _db()
    try:
        supplier = Supplier(name_en="Opening Balance Co", name_ar="شركة الرصيد الافتتاحي")
        db.add(supplier)
        db.commit()
        before = party_list(db)
        db.query(PartyOpeningBalance).filter_by(kind="supplier", party_id=supplier.id).delete()
        db.add(PartyOpeningBalance(kind="supplier", party_id=supplier.id, as_of=date(2026, 1, 1),
                                   amount=Decimal("1250.00")))
        db.commit()
        after = party_list(db)
        row = next((p for p in after["parties"] if p["kind"] == "supplier" and p["party_id"] == supplier.id), None)
        assert row is not None, "the opening row has to be in the list"
        assert Decimal(str(row["amount"])) == Decimal("1250.00")
        assert row["name_en"] == supplier.name_en
        assert (Decimal(str(after["suppliers_total"])) - Decimal(str(before["suppliers_total"]))
                == Decimal("1250.00") - Decimal(str(sum(
                    Decimal(str(p["amount"])) for p in before["parties"]
                    if p["kind"] == "supplier" and p["party_id"] == supplier.id))))
    finally:
        db.query(PartyOpeningBalance).filter_by(kind="supplier", party_id=supplier.id).delete()
        db.delete(supplier)
        db.commit()
        db.close()
