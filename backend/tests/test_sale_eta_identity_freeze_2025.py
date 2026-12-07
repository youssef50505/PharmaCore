"""The invoice keeps the ETA identity it was issued with, whatever the settings say later (#2025).

A sale is a tax document that has already been handed to a customer. Before this, the paper rebuilt its identity
from the live settings on every print, so editing the branch code changed invoices that were already issued.
"""
from app.modules.finance.einvoice_service import receipt_eta
from tests.test_einvoice_queue import SETTINGS, db, make_sale  # noqa: F401


def test_the_paper_prints_the_identity_stored_on_the_sale(db):  # noqa: F811
    sale = make_sale(db, 1)
    sale.eta_branch_code = "BR-ISSUED"
    sale.eta_tax_number = "774552901"
    sale.eta_pos_serial = "POS-ISSUED"
    db.commit()

    # the paper was already handed over; then the owner edits all three identity settings
    settings = dict(SETTINGS)
    settings["eta_branch_code"] = "BR-CHANGED-LATER"
    settings["tax_number"] = "999999999"
    settings["eta_pos_serial"] = "POS-CHANGED-LATER"

    eta = receipt_eta(sale, settings, with_qr=False)

    # the reprint shows the three the invoice was issued with, not one new value
    assert eta["branch_code"] == "BR-ISSUED"
    assert eta["rin"] == "774552901"
    assert eta["pos_serial"] == "POS-ISSUED"


def test_a_sale_issued_before_the_freeze_still_prints_from_settings(db):  # noqa: F811
    # no stored identity (an invoice issued before the columns existed): the old behaviour, unchanged
    sale = make_sale(db, 2)
    db.commit()
    eta = receipt_eta(sale, dict(SETTINGS), with_qr=False)
    assert eta["branch_code"] == SETTINGS["eta_branch_code"]
