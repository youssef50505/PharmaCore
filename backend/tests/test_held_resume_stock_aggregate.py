"""The resume stock check adds up what the cart needs of a medicine before it compares it with the shelf.

A till line with boxes and strips of one medicine is held as two items (issue #1125). Comparing each item with the
branch total on its own lets two items that each fit but together do not both come back "ok", so the till shows no
short-stock flag and the cashier only learns when the sale is refused at F9. The resume check now returns one row per
medicine with the tablets the whole cart needs.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_held_short_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'short.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.services import serialize_medicine, tablets_per_box  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class HeldResumeStockAggregateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            # a medicine sold in boxes of ten (two strips of five), so a line can hold a box and loose tablets
            med = Medicine(name_en="ProbeShort", name_ar="بروب", barcode="PROBE-SHORT-1", selling_price=100,
                           purchase_price=50, strips_per_box=2, tablets_per_strip=5, is_active=True)
            db.add(med)
            db.flush()
            cls.med_id, cls.price, cls.tpb = med.id, Decimal("100"), tablets_per_box(med)
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="SHORT-1",
                                 expiry_date=clock.today() + timedelta(days=365), quantity=1, loose_units=2,
                                 initial_quantity=1, purchase_price=50, selling_price=100, status="active"))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.pharm = login(cls.c, "pharmacist", "pharma123")
        r = cls.c.post("/api/shifts/open", headers=cls.pharm, json={"branch_id": 1, "opening_cash": 500})
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_two_items_of_one_medicine_that_together_do_not_fit_are_not_flagged(self):
        db = SessionLocal()
        try:
            avail = int(serialize_medicine(db.get(Medicine, self.med_id), 1)["available_tablets"])
        finally:
            db.close()
        self.assertEqual(avail, 12, "this test needs twelve tablets on the shelf")

        # one box (10 tablets) plus five loose tablets: 15 needed, 12 on the shelf, each part fits on its own
        items = [{"medicine_id": self.med_id, "quantity": 1, "unit": "box", "unit_price": float(self.price)},
                 {"medicine_id": self.med_id, "quantity": 5, "unit": "tablet",
                  "unit_price": float(Decimal(str(self.price)) / Decimal(self.tpb))}]
        held = self.c.post("/api/held-invoices", headers=self.pharm,
                           json={"branch_id": 1, "payment_method": "cash", "amount_paid": 0, "items": items})
        self.assertEqual(held.status_code, 200, held.text)
        res = self.c.post(f"/api/held-invoices/{held.json()['id']}/resume", headers=self.pharm)
        self.assertEqual(res.status_code, 200, res.text)
        rows = [s for s in res.json()["stock"] if s["medicine_id"] == self.med_id]
        self.assertEqual(len(rows), 1, "one stock row per medicine, which is what the till keys on")
        needed = int(rows[0]["needed_tablets"])
        self.assertEqual(needed, 15, "the box (10 tablets) and the five loose tablets are added up")
        self.assertGreater(needed, avail, "the cart needs more tablets than the shelf has")
        # the till only finds out when it tries to sell: the sale check does aggregate per medicine
        sale = self.c.post("/api/sales", headers=self.pharm,
                           json={"branch_id": 1, "payment_method": "cash", "amount_paid": 1000, "items": items})
        self.assertEqual(sale.status_code, 400, sale.text)
        self.assertEqual(sale.json()["code"], "stock_insufficient", sale.text)

        # so the resume check has to flag the medicine too, or the cashier parks the cart again and learns at F9
        self.assertFalse(rows[0]["ok"], "a cart that cannot be sold must not come back ok")


if __name__ == "__main__":
    unittest.main()
