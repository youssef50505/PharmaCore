"""A money field with no known answer opens empty, and the API does not invent one either.

The medicine form opened with 50 in the cost box and 70 in the selling box, the supplier payment with 1000, the
order line with 20 x 50, and the expense with 500. A prefilled money figure becomes real money somebody pays: a
medicine saved in a hurry was sold at a price the pharmacy never set, and nobody noticed because the number looked
ordinary. The boxes open empty now, and a figure nobody typed is refused rather than stored: an unknown cost is not 0,
because 0 reads as "arrived free" and prints a 100% margin on a cost nobody knows (#1868).
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_money_default_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'money.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def medicine(barcode, name="Money Default Med", **prices):
    return {"name_en": name, "name_ar": name, "barcode": barcode, "category": "General",
            "dosage_form": "Tablet", **prices}


class MoneyFieldNoDefault(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app, raise_server_exceptions=False)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    def test_medicine_without_selling_price_is_refused(self):
        """The price it is sold at is the one figure a medicine cannot be saved without."""
        r = self.c.post("/api/medicines", headers=self.h,
                        json=medicine("6221001900001", "No Selling Price", purchase_price=10))
        self.assertEqual(r.status_code, 422, r.text)

    def test_medicine_without_purchase_price_stores_unknown_not_zero(self):
        """An unknown cost is not 0: it is stored as NULL, and the margin is not printed, because 0 would read as
        "arrived free" and print a 100% margin on a cost nobody knows."""
        r = self.c.post("/api/medicines", headers=self.h,
                        json=medicine("6221001900002", "No Purchase Price", selling_price=12.5))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNone(r.json()["purchase_price"])
        self.assertIsNone(r.json()["margin_percent"])

    def test_expense_without_amount_is_refused(self):
        """An expense of nothing is not an expense: the API refuses it rather than recording a 0 row."""
        r = self.c.post("/api/finance/expenses", headers=self.h, json={
            "branch_id": 1, "category": "utilities", "description": "no amount", "amount": 0})
        self.assertEqual(r.status_code, 422, r.text)


if __name__ == "__main__":
    unittest.main()
