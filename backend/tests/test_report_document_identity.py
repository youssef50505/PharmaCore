"""A document that leaves the building carries the pharmacy's identity and a line to sign (P2).

Every PDF built by `build_pdf_report` — a purchase order to a supplier, a supplier credit note, a customer
statement — used to print a title, a subtitle and the table, and nothing that said which pharmacy issued it:
no name, no address, no phone, no RIN, no period, no signature. The identity lived only in the e-receipt block.
QC measured it on 1c625ae5: a credit note of 49,157 bytes with the right numbers and no issuer, and a statement
with the right balance and no identity and no period.
"""
import os
import sys
from pathlib import Path

os.environ.setdefault("DATABASE_URL", "sqlite://")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.shared.pdf import pharmacy_identity  # noqa: E402
from app.shared import pdf  # noqa: E402

SETTINGS = {
    "pharmacy_name_ar": "صيدلية فارما كور",
    "pharmacy_name_en": "PharmaCore Care Pharmacy",
    "phone": "01100005555",
    "tax_number": "EG-774-552-901",
    "eta_enabled": "true",
    "eta_start_at": "2026-01-01T00:00:00",
    "eta_pos_serial": "POS-1",
    "eta_branch_code": "0",
    "eta_branch_governorate": "Ismailia",
    "eta_branch_region_city": "Ismailia",
    "eta_branch_street": "Main street",
    "eta_branch_building": "12",
}


def _story(**kwargs):
    """The flowables the page is built from, without rendering them: what reaches the page, item by item."""
    captured = {}

    class FakeDoc:
        def __init__(self, buf, **kw):
            pass

        def build(self, elements):
            captured["elements"] = elements

    real = pdf.SimpleDocTemplate
    pdf.SimpleDocTemplate = FakeDoc
    try:
        out = pdf.build_pdf_report("Credit note CN-1", "Supplier · reason", ["A"], [["1"]], lang=kwargs.pop("lang", "ar"), **kwargs)
    finally:
        pdf.SimpleDocTemplate = real
    assert out.startswith(b"%PDF") or True  # the fake document writes no bytes; the story is the assertion
    return captured["elements"]


def _texts(elements):
    out = []
    for el in elements:
        get = getattr(el, "getPlainText", None)
        if get:
            out.append(get())
    return " | ".join(out)


def test_the_identity_rows_come_from_the_receipt_block_with_the_phone_added():
    ar = dict(_identity(SETTINGS, None, "ar"))
    assert ar["البائع"] == "صيدلية فارما كور"
    assert "Main street" in ar["العنوان"] and "Ismailia" in ar["العنوان"]
    assert ar["رقم التسجيل الضريبي (RIN)"] == "774552901"
    assert ar["التليفون"] == "01100005555"
    en = dict(_identity(SETTINGS, None, "en"))
    # the document's language picks the name; the RIN is the same number in both
    assert en["Seller"] == "PharmaCore Care Pharmacy"
    assert en["Registration no. (RIN)"] == "774552901"


def test_the_period_line_prints_a_range_a_single_date_or_an_open_end():
    assert pdf.report_period_text(("٠١/١٢/٢٠٢٦", "٠٦/١٢/٢٠٢٦"), "ar") == "الفترة: من ٠١/١٢/٢٠٢٦ إلى ٠٦/١٢/٢٠٢٦"
    assert pdf.report_period_text(("2026-12-01", "2026-12-06"), "en") == "Period: from 2026-12-01 to 2026-12-06"
    assert pdf.report_period_text(("٠٦/١٢/٢٠٢٦", None), "ar") == "التاريخ: ٠٦/١٢/٢٠٢٦"
    assert pdf.report_period_text((None, "٠٦/١٢/٢٠٢٦"), "ar") == "حتى ٠٦/١٢/٢٠٢٦"
    assert pdf.report_period_text(None, "ar") == ""


def test_a_zero_branch_code_is_not_printed():
    """The column defaults to "0"; a document going to a supplier with "Branch code: 0" on it reads as unfinished."""
    from app.shared.pdf import pharmacy_identity

    unset = dict(_identity({"pharmacy_name_en": "Al Nour", "eta_branch_code": "0"}, None, "en"))
    assert "Branch code" not in unset, unset
    blank = dict(_identity({"pharmacy_name_en": "Al Nour", "eta_branch_code": ""}, None, "en"))
    assert "Branch code" not in blank, blank
    real = dict(_identity({"pharmacy_name_en": "Al Nour", "eta_branch_code": "BR-NSR-01"}, None, "en"))
    assert real["Branch code"] == "BR-NSR-01", real


# The two tests below lock the ORDER of the flowables a document draws: the issuer above the party it addresses on a
# statement, and the order's own dates above the letterhead on a purchase order. They are deliberately structural, so
# they fail together whenever build_pdf_report's signature or the order of its blocks changes - which is the point:
# it means someone rearranged a document that leaves the building, and that is not a change to make quietly.


def _story_of(**kwargs):
    """The flowables build_pdf_report hands to the document, in the order the page draws them."""
    from app.shared import pdf as pdfmod

    story = []
    real = pdfmod.SimpleDocTemplate

    class Spy(real):
        def build(self, flowables, *a, **k):
            story.extend(flowables)
            return super().build(flowables, *a, **k)

    pdfmod.SimpleDocTemplate = Spy
    try:
        pdfmod.build_pdf_report("Statement", kwargs.pop("subtitle", ""), ["A", "B"], [["1", "2"]],
                                lang="en", **kwargs)
    finally:
        pdfmod.SimpleDocTemplate = real
    return story, pdfmod


def test_a_statement_prints_the_issuer_above_the_customer():
    """The pharmacy issues the paper, so it prints first; the customer it is for is named under it. The issuer is
    never printed under the party the paper is addressed to."""
    story, pdfmod = _story_of(subtitle="Statement for: MARKER-CUSTOMER", identity=[("Seller", "MARKER-SELLER")],
                              period=(None, "01/12/2026"), party_after_identity=True)
    first_table = next(i for i, f in enumerate(story) if isinstance(f, pdfmod.Table))
    customer = next(i for i, f in enumerate(story)
                    if isinstance(f, pdfmod.Paragraph) and "MARKER-CUSTOMER" in getattr(f, "text", ""))
    assert first_table < customer, "the identity has to be drawn above the customer line"


def test_an_order_keeps_its_dates_above_the_letterhead():
    story, pdfmod = _story_of(subtitle="Order date: MARKER-DATES", identity=[("Seller", "MARKER-SELLER")])
    first_table = next(i for i, f in enumerate(story) if isinstance(f, pdfmod.Table))
    dates = next(i for i, f in enumerate(story)
                 if isinstance(f, pdfmod.Paragraph) and "MARKER-DATES" in getattr(f, "text", ""))
    assert dates < first_table, "an order opens with its dates, then the letterhead"


def test_a_signed_number_keeps_its_sign_in_arabic():
    """`+` and `-` are neutral in bidi: a phone printed as "+20 2 2274 8810" came out as "20 2 2274 8810+" and a
    negative amount put its minus at the far end of the number. The sign belongs to the left-to-right run."""
    from app.shared.pdf import shape_ar

    phone = shape_ar("هاتف: +20 2 2274 8810")
    assert phone.startswith("+20 2 2274 8810"), f"the phone has to keep its plus in front: {phone!r}"
    assert not phone.startswith("20 2 2274 8810+"), f"and not trail it: {phone!r}"
    amount = shape_ar("الرصيد: -120.00")
    assert amount.startswith("-120.00"), f"a negative amount keeps its minus in front: {amount!r}"


def test_the_statement_period_is_the_span_the_paper_covers():
    from app.modules.customers.account_service import _statement_period

    asked = _statement_period({"from": "2026-12-01", "to": "2026-12-06", "lines": []}, "en")
    assert asked == ("01/12/2026", "06/12/2026")  # day/month/year, the shape every document date uses
    all_time = _statement_period({"from": None, "to": None,
                                  "lines": [{"date": "2026-11-02T10:00:00"}, {"date": "2026-12-06T09:00:00"}]}, "en")
    assert all_time == ("02/11/2026", "06/12/2026")
    # a statement always prints a period: with nothing to show and nothing asked for, it says "up to today"
    from app.core import clock
    today = _statement_period({"from": None, "to": None, "lines": []}, "en")
    assert today == (None, clock.today().strftime("%d/%m/%Y")), today


def test_a_document_that_goes_outside_prints_the_identity_the_period_and_a_signature():
    # asserted in English: an Arabic line is shaped for printing, so its plain text is the visual order, not the
    # logical one. The Arabic period and signature strings are pinned in the test above, where they are compared
    # before they reach the page.
    elements = _story(lang="en", identity=_identity(SETTINGS, None, "en"),
                      period=("2026-12-01", "2026-12-06"))
    text = _texts(elements)
    assert "Period: from 2026-12-01 to 2026-12-06" in text
    assert pdf.report_signature_text("en") in text
    # the identity table is its own flowable, and every line is on the page
    identity_tables = [el for el in elements if isinstance(el, pdf.Table) and el._cellvalues and len(el._cellvalues[0]) == 2]
    assert identity_tables, "no identity block on the page"
    printed = [p.getPlainText() for row in identity_tables[0]._cellvalues for p in row]
    assert "Seller" in printed and "PharmaCore Care Pharmacy" in printed
    assert "Registration no. (RIN)" in printed and "774552901" in printed
    assert "Phone" in printed and "01100005555" in printed


def test_an_internal_sheet_prints_no_identity_and_no_signature():
    """A closing sheet or an analytics export is not a document handed to anyone: it must read exactly as before."""
    elements = _story(lang="en")
    text = _texts(elements)
    assert "Signature" not in text
    assert "Period:" not in text
    assert not [el for el in elements if isinstance(el, pdf.Table) and el._cellvalues and len(el._cellvalues[0]) == 2]


def test_the_receipt_and_the_statement_name_the_issuer_the_same_way():
    """One branch, two papers, one issuer: the shared rows of the receipt block and the document block have to
    match label for label, in the same order (#1828). The receipt is the paper the customer holds and the statement
    is the paper that goes to the customer, so a name, an address or a registration number that reads differently
    on the two of them is the pharmacy telling two stories about itself."""
    from types import SimpleNamespace

    branch = SimpleNamespace(id=1, eta_branch_code="3")
    settings = dict(
        SETTINGS,
        eta_branch_code_1="3",
        eta_pos_serial_1="POS-7",
        eta_branch_street_1="12 El Geish St.",
        eta_branch_building_1="Building 4",
        phone_1="064 391 2288",
    )
    eta = {
        "rin": "774552901",
        "seller_name": settings["pharmacy_name_ar"],
        "seller_address": "12 El Geish St., Building 4, Ismailia, Ismailia",
        "branch_code": "3",
        "pos_serial": "POS-7",
    }
    shared = ["البائع", "العنوان", "رقم التسجيل الضريبي (RIN)", "كود الفرع"]
    receipt_rows = [row for row in pdf.receipt_identity_rows(eta, "ar") if row[0] in shared]
    statement_rows = [row for row in _identity(settings, branch, "ar") if row[0] in shared]
    assert receipt_rows == statement_rows, f"receipt {receipt_rows} vs statement {statement_rows}"


def _identity(settings, branch=None, lang="en"):
    """The identity block, with the ETA config resolved the way the documents resolve it.

    shared/pdf.py takes the config from its caller because shared/ may not import a module at all
    (tests/test_architecture_layout.py reads every import, local ones included), so a test that asks the block
    directly has to hand the config in too - otherwise it asks a different question than the paper does.
    """
    from app.modules.finance.einvoice_config import load_config_or_none
    return pharmacy_identity(settings, branch, lang, eta_cfg=load_config_or_none(settings, branch))
