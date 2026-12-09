"""The return voucher prints the identity frozen on the return, not today's settings (#2109).

Measured on main before this change: `download_return_receipt_pdf` read `get_settings_dict(db)` at print time, so a
return booked in March and reprinted in July printed July's tax number, and the voucher on screen printed the settings
snapshot the till took when the page opened. The sale receipt stopped doing that in #2245; the return had no frozen row
at all.

These walk the server side: the return carries the identity it was booked under, changing the number afterwards leaves
that voucher alone, the reprinted paper still prints the number it was issued under, and a return with no frozen row
falls back to today's settings and says so. Isolated temporary SQLite database.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_returnid_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'returnid.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import DocumentIdentity, Medicine, MedicineBatch, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402

ISSUED = "EG-774-552-901"
TODAY = "EG-999-888-777"


class ReturnReceiptIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                            Medicine.controlled_class == "").first()
            cls.med_id = med.id
            batch = (db.query(MedicineBatch)
                     .filter(MedicineBatch.medicine_id == med.id, MedicineBatch.branch_id == 1,
                             MedicineBatch.quantity > 0)
                     .first())
            cls.batch_id = batch.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})
        assert cls.c.post("/api/shifts/open", headers=cls.h["admin"],
                          json={"branch_id": 1, "opening_cash": 0}).status_code == 200
        cls.set_tax(ISSUED)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        self.set_tax(ISSUED)

    @staticmethod
    def set_tax(value):
        db = SessionLocal()
        try:
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_number").first()
            if row is None:
                db.add(SystemSetting(key="tax_number", value=value))
            else:
                row.value = value
            db.commit()
        finally:
            db.close()

    def _sell_then_return(self):
        sale = self.c.post("/api/sales", headers=self.h["admin"], json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
            "items": [{"medicine_id": self.med_id, "quantity": 2}]})
        self.assertEqual(200, sale.status_code, sale.text)
        r = self.c.post("/api/returns", headers=self.h["admin"], json={
            "items": [{"medicine_id": self.med_id, "quantity": 1, "batch_id": self.batch_id}]})
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def _listed(self, return_id):
        """The return as the history reads it back to reprint."""
        r = self.c.get("/api/returns", headers=self.h["admin"], params={"limit": 50})
        self.assertEqual(200, r.status_code, r.text)
        body = r.json()
        rows = body.get("returns", body) if isinstance(body, dict) else body
        for row in rows:
            if row.get("id") == return_id:
                return row
        self.fail(f"return {return_id} is not in the list the reprint reads")

    def _frozen_row(self, return_id):
        db = SessionLocal()
        try:
            return (db.query(DocumentIdentity)
                    .filter(DocumentIdentity.document_type == "sale_return",
                            DocumentIdentity.document_id == return_id).first())
        finally:
            db.close()

    def _paper(self, return_id):
        r = self.c.get(f"/api/returns/{return_id}/receipt/pdf", headers=self.h["admin"])
        self.assertEqual(200, r.status_code, r.text)
        pdf = TMP / f"ret-{return_id}.pdf"
        pdf.write_bytes(r.content)
        return subprocess.run(["pdftotext", str(pdf), "-"], capture_output=True, text=True).stdout

    def test_a_return_carries_the_identity_it_was_booked_under(self):
        ret = self._sell_then_return()
        self.assertIn("shop", ret, f"the voucher has nothing to print the tax number from: {sorted(ret)[:14]}")
        self.assertEqual(ISSUED, ret["shop"]["tax_number"])
        self.assertIs(True, ret["shop"]["frozen"], "a return booked now has an identity of its own")
        row = self._frozen_row(ret["id"])
        self.assertIsNotNone(row, "the identity is frozen in the transaction that books the return")
        self.assertEqual(ISSUED, row.tax_number)

    def test_changing_the_number_afterwards_leaves_that_voucher_alone(self):
        ret = self._sell_then_return()
        self.set_tax(TODAY)
        again = self._listed(ret["id"])
        self.assertEqual(ISSUED, again["shop"]["tax_number"],
                         "a reprint must print the company the customer was handed, not today's settings")
        self.assertEqual(ISSUED, self._frozen_row(ret["id"]).tax_number,
                         "the stored identity is immutable once the return exists")

    @unittest.skipUnless(shutil.which("pdftotext"), "pdftotext is not installed in this image")
    def test_the_reprinted_paper_still_prints_the_number_it_was_issued_under(self):
        ret = self._sell_then_return()
        self.set_tax(TODAY)
        text = self._paper(ret["id"])
        self.assertIn(ISSUED, text, "the reprint lost the tax number the voucher was issued under")
        self.assertNotIn(TODAY, text, "the reprint picked up the tax number the owner set afterwards")

    def test_a_return_with_no_frozen_row_prints_today_and_says_so(self):
        ret = self._sell_then_return()
        db = SessionLocal()
        try:
            db.query(DocumentIdentity).filter(
                DocumentIdentity.document_type == "sale_return",
                DocumentIdentity.document_id == ret["id"],
            ).delete()
            db.commit()
        finally:
            db.close()
        self.set_tax(TODAY)
        again = self._listed(ret["id"])
        self.assertEqual(TODAY, again["shop"]["tax_number"],
                         "with nothing frozen there is only today's identity left to print")
        self.assertIs(False, again["shop"]["frozen"],
                      "the paper has to be able to say the identity is not the one it was issued under")


if __name__ == "__main__":
    unittest.main()
