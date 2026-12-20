"""The QR on the printed receipt decodes back to the receipt's own UUID.

Every other test of this QR checks the *string* (`row.uuid in eta["qr"]`). None of them checks the paper: a drawing
that renders at a size where the modules merge, or a blank drawing, passes all of them and still hands the customer
an unscannable code. So this prints the receipt, reads the printed page back with poppler, decodes the code with a
barcode reader, and compares the decoded text with `eta["qr"]` in full.

The content is the tax authority's own format
(https://sdk.invoicing.eta.gov.eg/receiptissuancefaq/#receipt-qr-code):

    {portal}/receipts/search/{UUID}/share/{issuedAtUTC}#Total:{total},IssuerRIN:{registrationNumber}
"""
import shutil
import subprocess

import pytest

from app.models import EtaOutbox, Sale
from app.modules.finance import einvoice_queue as q
from app.modules.finance.einvoice_service import receipt_eta
from app.shared.pdf import build_sale_receipt_pdf
from tests.test_einvoice_queue import NOW, SETTINGS, db, make_sale  # noqa: F401


def test_the_runner_can_decode_a_qr_code():
    """A skipped proof is not a proof: without poppler or the reader this file has to fail the run, not pass quietly."""
    if not shutil.which("pdftoppm"):
        pytest.fail("pdftoppm (poppler-utils) is missing: the printed page cannot be read back")
    try:
        import zxingcpp  # noqa: F401
    except ImportError:  # pragma: no cover - the CI guard
        pytest.fail("zxing-cpp is missing: pip install -r requirements-dev.txt")


def test_the_printed_qr_decodes_to_the_receipts_own_uuid(db, tmp_path):  # noqa: F811
    sale = make_sale(db, 1)
    q.ingest(db, NOW)
    row = db.query(EtaOutbox).filter(EtaOutbox.doc_kind == "sale", EtaOutbox.sale_id == sale.id).one()
    eta = receipt_eta(db.get(Sale, sale.id), SETTINGS, db=db)
    assert eta["qr"], "the receipt carries no QR to prove"
    assert eta["uuid"] == row.uuid, "the paper's identity must be the outbox row's UUID"

    # the real slip, the way the till hands it over
    pdf_path = tmp_path / "receipt.pdf"
    pdf_path.write_bytes(build_sale_receipt_pdf(db.get(Sale, sale.id), SETTINGS, eta=eta))

    subprocess.run(["pdftoppm", "-r", "300", "-png", "-f", "1", "-l", "1", str(pdf_path), str(tmp_path / "page")],
                   check=True)
    pages = sorted(tmp_path.glob("page*.png"))
    assert pages, "the receipt printed no page to scan"

    import zxingcpp
    from PIL import Image

    decoded = [r.text for page in pages for r in zxingcpp.read_barcodes(Image.open(page))]
    assert decoded == [eta["qr"]], f"the paper's QR does not read back as the receipt's QR: {decoded}"
    assert row.uuid in decoded[0], "the UUID inside the printed QR is not the sale's UUID"
