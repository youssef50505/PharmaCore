"""A cost nobody knows is "unknown", not 0.

The medicine form opened with 50 in the cost box, and 0 is no better than 50: 0 reads as "arrived free" and prints a
100% margin on a cost nobody knows. So the cost column can hold "unknown" (NULL), and every place that shows or adds up
that cost has to say so instead of inventing a figure (#1868).

A batch still carries a cost, because stock is valued at what it cost: adding a batch to a medicine whose cost nobody
knows is refused with a sentence the pharmacist can act on, not a bare 422.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_unknown_cost_"))
BACKEND = Path(__file__).resolve().parent.parent
DB = TMP / "unknown_cost.db"
os.environ["DATABASE_URL"] = f"sqlite:///{DB.as_posix()}"
sys.path.insert(0, str(BACKEND))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import inspect  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402



class ColumnTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.create_all(bind=engine)

    def test_the_medicine_cost_is_nullable_and_the_order_line_cost_is_not(self):
        insp = inspect(engine)
        cols = {c["name"]: c["nullable"] for c in insp.get_columns("medicines")}
        self.assertTrue(cols["purchase_price"])
        # the liability itself keeps its figure: a payable of an unknown amount is a hole in the books
        lines = {c["name"]: c["nullable"] for c in insp.get_columns("purchase_order_items")}
        self.assertFalse(lines["unit_cost"])


class UnknownCostTests(unittest.TestCase):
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

    def _medicine(self, barcode, **prices):
        body = {"name_en": "Unknown Cost", "name_ar": "تكلفة مجهولة", "barcode": barcode,
                "category": "General", "dosage_form": "Tablet", **prices}
        return self.c.post("/api/medicines", headers=self.h, json=body)

    def test_a_cost_nobody_typed_is_unknown_and_no_margin_is_printed(self):
        r = self._medicine("6221001910001", selling_price=12.5)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNone(r.json()["purchase_price"])
        self.assertIsNone(r.json()["margin_percent"], "a 100% margin on an unknown cost is a number nobody can defend")

    def test_a_batch_on_an_unknown_cost_medicine_is_refused_with_what_to_do(self):
        med = self._medicine("6221001910002", selling_price=20).json()
        r = self.c.post("/api/medicines/batches", headers={**self.h, "Accept-Language": "ar"}, json={
            "medicine_id": med["id"], "branch_id": 1, "batch_number": "LOT-1",
            "expiry_date": "2028-01-31", "quantity": 5})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json()["code"], "batch_cost_required")
        self.assertIn("سعر الشراء", r.text)

    def test_a_sale_below_an_unknown_cost_is_not_flagged_as_a_loss(self):
        med = self._medicine("6221001910003", selling_price=1).json()
        self.assertNotIn("selling_below_cost", med.get("warning", "") or "")
