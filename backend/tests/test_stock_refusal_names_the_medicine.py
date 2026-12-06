"""The stock refusal a pharmacist meets most often has to name the medicine and how much is actually there.

The till replaces every refusal's sentence with its own short Arabic line, so a refusal that knew the medicine and the
count reached the counter as "not enough stock" and sent the pharmacist to go and count the shelf (#1641). The server
now answers in Arabic first, the same shape as the pack refusal (#1537), and the till keeps that sentence.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, CustomerPayment, Expense, Medicine, MedicineBatch, Sale, SaleReturn  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

ARABIC = ("\u0600", "\u06ff")


def has_arabic(text: str) -> bool:
    return any(ARABIC[0] <= ch <= ARABIC[1] for ch in text)


class AStockRefusalAtTheCounterTests(unittest.TestCase):
    """Panadol Extra: two strips of twelve in a box, and 42 tablets on the shelf between them."""

    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            now = clock.now()
            for model in (Sale, SaleReturn, CustomerPayment, Expense):
                for row in db.query(model).all():
                    row.created_at = now - timedelta(days=10)
            db.commit()
            med = Medicine(name_en="Panadol Extra", name_ar="بانادول اكسترا", barcode="STOCK-REF-1",
                           strips_per_box=2, tablets_per_strip=12, purchase_price=25, selling_price=36.50)
            db.add(med)
            db.flush()
            # 1 box (24 tablets) and 18 loose tablets: 42 tablets on the shelf, which is what the refusal must say
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="STOCK-REF-B1", quantity=1,
                                 loose_units=18, purchase_price=25, selling_price=36.50,
                                 expiry_date=clock.today() + timedelta(days=365)))
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500})
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _refusal(self) -> dict:
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 0,
            "items": [{"medicine_id": self.med_id, "quantity": 9999, "unit": "box"}]})
        self.assertEqual(r.status_code, 400, r.text)
        return r.json()

    def test_the_refusal_is_arabic_and_names_the_medicine_and_the_count(self):
        body = self._refusal()
        self.assertEqual(body["code"], "stock_insufficient")
        detail = body["detail"]
        self.assertTrue(has_arabic(detail), f"the counter reads Arabic, the server answered: {detail!r}")
        self.assertIn("بانادول اكسترا", detail, "the refusal must name the medicine the pharmacist is holding")
        self.assertIn("42", detail, "the refusal must say how many tablets are actually on the shelf")

    def test_the_english_sentence_is_kept_after_the_arabic_one(self):
        # the same refusal goes to an English client, and to the logs; dropping the English sentence would take the
        # medicine's English name and the count out of every report that reads the detail
        detail = self._refusal()["detail"]
        self.assertIn("Panadol Extra", detail)
        self.assertIn("only 42 tablets in stock", detail)


if __name__ == "__main__":
    unittest.main()
