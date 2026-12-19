"""The refunded-sale receipt shows the paid-then-refunded split: cash handed back and debt cancelled (no database)."""
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.shared.services import _return_receipt_rows, _sale_receipt_rows  # noqa: E402


def sale(**kw):
    base = dict(items=[], subtotal=100.0, discount_amount=0.0, tax_amount=0.0, total_amount=100.0,
                amount_paid=20.0, change_amount=0.0, payment_method="credit", status="refunded",
                refund_debt_cancelled=None, invoice_number="INV-2026-0001",
                created_at=datetime(2026, 12, 1, 12, 0))
    base.update(kw)
    return SimpleNamespace(**base)


class TestReceiptRefundSplit:

    def test_refunded_sale_with_a_stored_split_shows_cash_back_and_debt_cancelled(self):
        rows = _sale_receipt_rows(sale(refund_debt_cancelled=30.0))
        assert ["", "", "", "Refunded in cash", "70.00"] in rows
        assert ["", "", "", "Debt cancelled", "30.00"] in rows

    def test_fully_paid_refund_shows_only_the_cash_row(self):
        rows = _sale_receipt_rows(sale(refund_debt_cancelled=0.0))
        assert ["", "", "", "Refunded in cash", "100.00"] in rows
        assert not any(r[3] == "Debt cancelled" for r in rows)

    def test_older_refunded_sale_without_a_stored_split_stays_as_before(self):
        rows = _sale_receipt_rows(sale(refund_debt_cancelled=None))
        assert not any(r[3] in ("Refunded in cash", "Debt cancelled") for r in rows)

    def test_completed_sale_has_no_refund_rows(self):
        rows = _sale_receipt_rows(sale(status="completed", refund_debt_cancelled=None))
        assert not any(r[3] in ("Refunded in cash", "Debt cancelled") for r in rows)


def ret(**kw):
    base = dict(items=[], refund_amount=80.0, company_part=0.0, debt_part=None, refund_method="credit", id=7)
    base.update(kw)
    return SimpleNamespace(**base)


class TestReturnReceiptSplit:

    def test_return_with_a_stored_split_shows_cash_back_and_the_settled_balance(self):
        rows = _return_receipt_rows(ret(debt_part=30.0))
        assert ["", "", "", "", "Refund total", "80.00 EGP"] in rows
        assert ["", "", "", "", "Paid in cash", "50.00"] in rows
        assert ["", "", "", "", "Settled against balance", "30.00"] in rows

    def test_fully_paid_return_shows_only_the_cash_row(self):
        rows = _return_receipt_rows(ret(debt_part=0.0))
        assert ["", "", "", "", "Paid in cash", "80.00"] in rows
        assert not any(r[4] == "Settled against balance" for r in rows)

    def test_insurer_share_comes_off_the_cash_row(self):
        rows = _return_receipt_rows(ret(company_part=20.0, debt_part=10.0))
        assert ["", "", "", "", "Insurer share", "20.00"] in rows
        assert ["", "", "", "", "Paid in cash", "50.00"] in rows

    def test_the_voucher_header_names_the_customer_and_both_halves_of_the_settlement(self):
        from app.shared.pdf import return_receipt_subtitle
        from types import SimpleNamespace
        customer = SimpleNamespace(name_en="Nadia", name_ar="نادية")
        line = return_receipt_subtitle(ret(debt_part=30.0, customer=customer,
                                          created_at=datetime(2026, 12, 1, 12, 0)), "")
        assert "Customer: Nadia" in line
        assert "Settled against balance: 30.00 EGP" in line
        assert "Paid in cash: 50.00 EGP" in line
        # a walk-in return (no stored split) keeps the header it always had
        assert "Paid in cash" not in return_receipt_subtitle(
            ret(debt_part=None, customer=customer, created_at=datetime(2026, 12, 1, 12, 0)), "")

    def test_older_return_without_a_stored_split_stays_as_before(self):
        rows = _return_receipt_rows(ret(debt_part=None))
        assert not any(r[4] in ("Paid in cash", "Settled against balance") for r in rows)
