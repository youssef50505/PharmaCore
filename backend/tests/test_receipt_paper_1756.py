"""The printed receipt is a legal e-receipt: seller identity, buyer identity, UUID and the ETA QR on the paper.

Law 206/2020 art. 37 and the Executive Regulations art. 42 require a printed e-receipt to carry the seller's name,
address and registration number, the buyer's identity, the branch code, the POS serial, the payment method, the UUID
and the QR. Before this, `build_sale_receipt_pdf` printed a title, one subtitle line and the item table: the customer
walked out with paper that could not be looked up in the ETA portal.
"""
import os
import re
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("DATABASE_URL", "sqlite://")
# the paper only prints an e-receipt identity when the shop can actually send one (#1780), so these tests hold the
# credentials the queue's own tests hold
os.environ.setdefault("PHARMACORE_ETA_CLIENT_ID", "id")
os.environ.setdefault("PHARMACORE_ETA_CLIENT_SECRET", "secret")
os.environ.setdefault("PHARMACORE_ETA_PRESHARED_KEY", "key")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.modules.finance.einvoice import build_sale_receipt, qr_content  # noqa: E402
from app.modules.finance.einvoice_config import load_config  # noqa: E402
from app.modules.finance.einvoice_service import receipt_eta  # noqa: E402
from app.shared.services import (  # noqa: E402
    build_return_receipt_pdf,
    build_sale_receipt_pdf,
    receipt_identity_rows,
)

SETTINGS = {
    # sending has to be ON for the paper to print an e-receipt identity at all (#1780): these tests pinned a QR on a
    # paper the app would never have sent, which is the defect that issue names.
    "eta_enabled": "true",
    "eta_start_at": "2026-01-01T00:00:00",
    "tax_number": "EG-774-552-901",
    "pharmacy_name_en": "PharmaCore Care Pharmacy",
    "pharmacy_name_ar": "صيدلية الاختبار",
    "eta_pos_serial": "POS-1",
    "eta_branch_code": "0",
    "eta_branch_governorate": "Ismailia",
    "eta_branch_region_city": "Ismailia",
    "eta_branch_street": "Main street",
    "eta_branch_building": "12",
}
WHEN = datetime(2026, 1, 15, 14, 30, 0)


def med(code="EG-100001-0001", barcode="6221234567890"):
    return SimpleNamespace(egs_tax_code=code, barcode=barcode, name_en="Panadol", name_ar="بنادول")


def item(i=1, qty=2, price=50.0, line_total=100.0):
    return SimpleNamespace(
        id=i, medicine_id=100 + i, medicine=med(), medicine_name_en="Panadol", medicine_name_ar="بنادول",
        quantity=qty, unit="box", unit_price=price, line_total=line_total, discount_amount=0.0,
        batch_number="B-1", units_per_box=1, unit_qty=qty,
    )


def sale(**over):
    base = dict(
        id=1, invoice_number="INV-1", branch_id=1, items=[item()], subtotal=100.0, discount_amount=0.0,
        tax_amount=14.0, total_amount=114.0, payment_method="cash", status="completed", order_type="pickup",
        customer_name="", customer_phone="", customer=None, created_at=WHEN,
        branch=SimpleNamespace(id=1, address="12 Main street, Ismailia", eta_branch_code="0", eta_pos_serial="POS-1"),
        eta_uuid="", eta_branch_code="0", eta_pos_serial="POS-1", buyer_national_id="", buyer_registration_number="",
        eta_status="", amount_paid=114.0, change_amount=0.0, wallet_fee=0.0, payments=[], loyalty_points_earned=0,
        loyalty_points_redeemed=0,
    )
    base.update(over)
    return SimpleNamespace(**base)


def test_qr_is_the_eta_portal_link_for_this_sale():
    s = sale()
    eta = receipt_eta(s, SETTINGS)
    doc = build_sale_receipt(s, load_config(SETTINGS, s.branch, env={}), SETTINGS, previous_uuid="")
    expected = qr_content(load_config(SETTINGS, s.branch, env={}), doc["header"]["uuid"],
                          doc["header"]["dateTimeIssued"], Decimal(str(doc["totalAmount"])))
    assert eta["qr"] == expected
    # the template the ETA receipt SDK defines, with the sale's own total and RIN
    assert re.fullmatch(
        r"https?://(?:preprod\.)?invoicing\.eta\.gov\.eg/receipts/search/[0-9a-f]{64}/share/"
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}Z"
        r"#Total:114\.000,IssuerRIN:774552901",
        eta["qr"],
    ), eta["qr"]
    assert eta["uuid"] == doc["header"]["uuid"]


def test_identity_rows_carry_seller_buyer_and_device():
    eta = receipt_eta(sale(customer_name="Mona", buyer_national_id="29001011234567"), SETTINGS)
    rows = dict(receipt_identity_rows(eta))
    # #1828: the settings carry an English name, so the English paper takes it instead of printing the Arabic one
    assert rows["Seller"] == "PharmaCore Care Pharmacy"
    # #1781: the paper prints the address the document to ETA carries, not the street alone
    assert rows["Address"] == "Main street, 12, Ismailia, Ismailia"
    assert rows["Registration no. (RIN)"] == "774552901"
    # #1828: "0" is the column's default, not a branch code. #1756 pinned the zero on the customer's paper; the
    # pharmacy reads "Branch code: 0" on a receipt the way it reads an unfinished form, the same rule #1829 set for
    # the statement and the purchase order.
    assert "Branch code" not in rows
    assert rows["POS serial"] == "POS-1"
    assert rows["Buyer"] == "Mona"
    assert rows["Buyer ID"] == "29001011234567"
    assert rows["Payment method"] == "CASH"
    assert rows["E-receipt UUID"] == eta["uuid"]
    assert "E-invoice" not in rows


def test_a_branch_that_cannot_issue_prints_the_paper_and_says_not_submitted():
    # no EGS code on the medicine: the e-receipt cannot be built, and the sale still has to hand over a receipt
    s = sale(items=[item()])
    s.items[0].medicine = SimpleNamespace(egs_tax_code="", barcode="", name_en="Panadol", name_ar="بنادول")
    eta = receipt_eta(s, SETTINGS)
    assert eta["qr"] == ""
    assert dict(receipt_identity_rows(eta))["E-invoice"] == "not submitted"
    pdf = build_sale_receipt_pdf(s, SETTINGS, eta=eta)
    assert pdf.startswith(b"%PDF")
    assert b"/Subtype /Image" not in pdf  # no QR is drawn when there is nothing to encode


def test_the_receipt_page_carries_the_identity_block_and_the_qr():
    """The block itself, cell by cell: every identity line reaches the page, and the QR sits beside it.

    ReportLab draws a QR as vector paths, so there is no image object to look for in the bytes; the assertion is on
    the flowables that make up the page (and the pixels were checked by rendering the PDF, see the PR).
    """
    from app.shared.pdf import _eta_block

    s = sale(customer_name="Mona", buyer_national_id="29001011234567")
    eta = receipt_eta(s, SETTINGS)
    block = _eta_block(eta, "Helvetica", "Helvetica-Bold", 0)
    assert len(block) == 1
    outer = block[0]
    identity, qr = outer._cellvalues[0][0], outer._cellvalues[0][1]
    printed = [p.getPlainText() for row in identity._cellvalues for p in row]
    assert "Registration no. (RIN)" in printed and "774552901" in printed
    assert "POS serial" in printed and "POS-1" in printed
    assert "E-receipt UUID" in printed and eta["uuid"] in printed
    assert "Buyer ID" in printed and "29001011234567" in printed
    # the QR cell now carries the code and its caption: the code is still the same 92pt square, and the words under it
    # are the ones the till's slip prints (#1826/#1827 repointed this assertion; it used to be the bare drawing)
    qr_cell = qr if isinstance(qr, list) else [qr]
    assert qr_cell[0].width == qr_cell[0].height == 92.0
    assert qr_cell[1].getPlainText() == "E-invoice — ETA"
    # and the page builds with the block in it
    assert build_sale_receipt_pdf(s, SETTINGS, eta=eta).startswith(b"%PDF")


def test_a_return_receipt_names_the_original_sale_and_carries_no_qr():
    original = sale(invoice_number="INV-7")
    ret = SimpleNamespace(
        id=3, sale=original, branch_id=1, created_at=WHEN, items=[], refund_amount=50.0,
        company_part=0.0, debt_part=None, refund_method="cash",
    )
    eta = receipt_eta(original, SETTINGS, reference=original.invoice_number, with_qr=False)
    assert eta["qr"] == "" and eta["uuid"] == ""
    assert dict(receipt_identity_rows(eta))["Reference"] == "INV-7"
    pdf = build_return_receipt_pdf(ret, SETTINGS, eta=eta)
    assert pdf.startswith(b"%PDF")


def test_an_arabic_seller_name_is_shaped_not_printed_reversed():
    """The first build of this block printed "رابتخالا ةيلديص": unshaped Arabic, read right to left backwards."""
    from reportlab.lib.styles import ParagraphStyle

    from app.shared.pdf import RtlParagraph, _identity_paragraph

    style = ParagraphStyle("x", fontName="Helvetica", fontSize=8)
    shaped = _identity_paragraph("صيدلية الاختبار", style, use_font=True)
    assert isinstance(shaped, RtlParagraph), type(shaped)
    plain = _identity_paragraph("Main street", style, use_font=True)
    assert not isinstance(plain, RtlParagraph)


def test_the_qr_total_carries_three_decimals_like_the_faq_example():
    """ETA's FAQ example ends `#Total:1000.000,IssuerRIN:67485954`: the total is written with three decimals."""
    big = sale(subtotal=1000.0, total_amount=1000.0, tax_amount=0.0, amount_paid=1000.0,
               items=[item(qty=1, price=1000.0, line_total=1000.0)])
    qr = receipt_eta(big, SETTINGS)["qr"]
    assert "#Total:1000.000," in qr, qr
    assert qr.endswith(",IssuerRIN:774552901")


def test_the_qr_scheme_comes_from_the_configured_portal():
    """The FAQ example is written with `http://`. We take the scheme from the portal URL of the environment in use,
    which is https on both ETA environments; the difference from the FAQ example is deliberate and pinned here so a
    future change to the portal URL cannot silently change the paper."""
    qr = receipt_eta(sale(), SETTINGS)["qr"]
    assert qr.startswith("https://preprod.invoicing.eta.gov.eg/receipts/search/"), qr


def test_the_drawn_qr_encodes_exactly_the_expected_string(monkeypatch):
    """No decoder needed: generate the matrix from the expected string with the same library the page draws with,
    and compare it to the matrix of the widget the receipt actually draws. Equal matrices mean the printed code
    encodes that string and nothing else."""
    import app.shared.pdf as pdfmod

    real = pdfmod.QrCodeWidget
    drawn: dict = {}

    def spy(text, *args, **kwargs):
        widget = real(text, *args, **kwargs)
        widget.qr.make()
        drawn["text"] = text
        drawn["matrix"] = [[widget.qr.isDark(r, c) for c in range(widget.qr.moduleCount)]
                           for r in range(widget.qr.moduleCount)]
        return widget

    monkeypatch.setattr(pdfmod, "QrCodeWidget", spy)
    eta = receipt_eta(sale(), SETTINGS)
    pdfmod._eta_block(eta, "Helvetica", "Helvetica-Bold", 0)

    assert drawn["text"] == eta["qr"]
    expected = real(eta["qr"])
    expected.qr.make()
    expected_matrix = [[expected.qr.isDark(r, c) for c in range(expected.qr.moduleCount)]
                       for r in range(expected.qr.moduleCount)]
    assert drawn["matrix"] == expected_matrix

    # and the comparison is not vacuous: a different total produces a different matrix
    other = real(eta["qr"].replace("Total:114.000", "Total:114.001"))
    other.qr.make()
    assert [[other.qr.isDark(r, c) for c in range(other.qr.moduleCount)] for r in range(other.qr.moduleCount)] \
        != drawn["matrix"]
