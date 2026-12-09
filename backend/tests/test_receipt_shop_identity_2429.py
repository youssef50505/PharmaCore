"""A sale's paper prints the identity frozen on the sale when it was issued (#2429, #2245).

Measured on main before this change: `_serialize_sale_full` returned the branch names and nothing else, so the only
place an on-screen receipt could read a tax number from was the settings snapshot the till took when the page opened.
The identity itself was already frozen on the sale - `freeze_identity` writes it in the transaction that issues the
sale (#2245) - but nothing sent it to the till, so a reprint of March's invoice after the owner changed the number in
July printed July's number on March's paper.

These walk the server side: the sale carries the identity it was issued under, changing the number afterwards leaves
that sale alone, a sale written after the change carries the new number, and a sale with no frozen row (written before
the identity table existed) falls back to today's settings and says so. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_receiptid_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'receiptid.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import DocumentIdentity, Medicine  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class ReceiptShopIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                            Medicine.controlled_class == "").first()
            self.med_id = med.id
        finally:
            db.close()
        self.h = login_headers(self.c, {"admin": ("admin", "admin123")})
        opened = self.c.post("/api/shifts/open", headers=self.h["admin"], json={"branch_id": 1, "opening_cash": 1000})
        self.assertEqual(200, opened.status_code, opened.text)

    def _sell(self):
        r = self.c.post("/api/sales", headers=self.h["admin"], json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
            "items": [{"medicine_id": self.med_id, "quantity": 1, "unit": "tablet"}]})
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def _settings(self):
        r = self.c.get("/api/settings", headers=self.h["admin"])
        self.assertEqual(200, r.status_code, r.text)
        body = r.json()
        return body.get("settings", body)

    def _set_tax_number(self, number):
        current = dict(self._settings())
        current["tax_number"] = number
        r = self.c.put("/api/settings", headers=self.h["admin"], json={"settings": current})
        self.assertEqual(200, r.status_code, r.text)
        self.assertEqual(number, self._settings().get("tax_number"))

    def _reprinted(self, sale_id):
        """The sale as the history screen reads it back to reprint: the path a reprint actually takes."""
        r = self.c.get("/api/sales", headers=self.h["admin"], params={"branch_id": 1, "limit": 200})
        self.assertEqual(200, r.status_code, r.text)
        body = r.json()
        rows = body.get("sales", body) if isinstance(body, dict) else body
        for row in rows:
            if row.get("id") == sale_id:
                return row
        self.fail(f"sale {sale_id} is not in the history page the reprint reads")

    def _frozen_row(self, sale_id):
        db = SessionLocal()
        try:
            return (db.query(DocumentIdentity)
                    .filter(DocumentIdentity.document_type == "sale_receipt",
                            DocumentIdentity.document_id == sale_id).first())
        finally:
            db.close()

    def test_a_sale_carries_the_identity_it_was_written_with(self):
        self._set_tax_number("111-222-333")
        sale = self._sell()
        self.assertIn("shop", sale, f"the receipt has nothing to print the tax number from: {sorted(sale)[:12]}")
        self.assertEqual("111-222-333", sale["shop"]["tax_number"])
        self.assertTrue(sale["shop"].get("pharmacy_name_en"), "the printed name comes with the sale too")
        self.assertIs(True, sale["shop"]["frozen"], "a sale written now has an identity of its own")
        row = self._frozen_row(sale["id"])
        self.assertIsNotNone(row, "the identity is frozen in the transaction that issues the sale (#2245)")
        self.assertEqual("111-222-333", row.tax_number)

    def test_changing_the_identity_afterwards_does_not_change_that_sale(self):
        self._set_tax_number("111-222-333")
        sale = self._sell()
        self._set_tax_number("999-888-777")
        again = self._reprinted(sale["id"])
        self.assertEqual("111-222-333", again["shop"]["tax_number"],
                         "a reprint of the invoice must print the company the customer was handed, not today's")
        self.assertEqual("111-222-333", self._frozen_row(sale["id"]).tax_number,
                         "the stored identity is immutable once the sale exists")

    def test_a_sale_written_after_the_change_carries_the_new_one(self):
        self._set_tax_number("111-222-333")
        first = self._sell()
        self._set_tax_number("999-888-777")
        second = self._sell()
        self.assertEqual("999-888-777", second["shop"]["tax_number"],
                         "the sale written now must carry the number the server has now")
        self.assertEqual("111-222-333", first["shop"]["tax_number"],
                         "the earlier sale keeps the number it was written under")

    def test_a_sale_with_no_frozen_row_prints_today_and_says_so(self):
        self._set_tax_number("111-222-333")
        sale = self._sell()
        db = SessionLocal()
        try:
            db.query(DocumentIdentity).filter(
                DocumentIdentity.document_type == "sale_receipt",
                DocumentIdentity.document_id == sale["id"],
            ).delete()
            db.commit()
        finally:
            db.close()
        self._set_tax_number("999-888-777")
        again = self._reprinted(sale["id"])
        self.assertEqual("999-888-777", again["shop"]["tax_number"],
                         "with nothing frozen there is only today's identity left to print")
        self.assertIs(False, again["shop"]["frozen"],
                      "the paper has to be able to say the identity is not the one it was issued under")


if __name__ == "__main__":
    unittest.main()
