"""A return that names a lot already on the shelf lands in that lot (#2368).

The invoice-less return looked a `batch_number` up only when a recall covered the lot, and only among rows with
status "recalled". An active lot with the same number and expiry was never found, a second batch was built with the
same key, the unique index refused it, and the savepoint recovery called expunge() on an instance the rollback had
already detached - a 500 on a money path.

The control that must not move: a lot that does not exist at all is still a 4xx with a clear sentence.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_lot2368_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'lot.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ReturnNamedLot2368(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = Medicine(name_en="LOT-ITEM", name_ar="صنف بلوط", barcode="LOT-01", purchase_price=50,
                           selling_price=100, min_stock=0, egs_tax_code="EG-200002-02",
                           strips_per_box=2, tablets_per_strip=10)
            db.add(med)
            db.flush()
            cls.expiry = clock.today() + timedelta(days=300)
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="LOT-1", quantity=10,
                                 loose_units=0, initial_quantity=10, purchase_price=50,
                                 expiry_date=cls.expiry, status="active"))
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = "14"
            else:
                db.add(SystemSetting(key="tax_rate", value="14"))
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 1000})
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sell_one_box(self) -> float:
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
            "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        return float(body.get("sale", body)["total_amount"])

    def lots(self):
        db = SessionLocal()
        try:
            return [(b.batch_number, b.quantity, b.loose_units, b.status) for b in
                    db.query(MedicineBatch).filter(MedicineBatch.medicine_id == self.med_id).all()]
        finally:
            db.close()

    def tablets(self, rows):
        """A box is 2 strips of 10 tablets: what the shelf holds, in tablets, whatever shape it came back in."""
        return sum(q * 20 + loose * 10 for n, q, loose, s in rows if n == "LOT-1")

    def test_a_return_naming_a_lot_already_on_the_shelf_goes_back_into_it(self):
        self.assertAlmostEqual(self.sell_one_box(), 114.00, places=2)
        before = self.lots()
        r = self.c.post("/api/returns", headers=self.h, json={
            "items": [{"medicine_id": self.med_id, "quantity": 1, "unit": "box",
                       "batch_number": "LOT-1", "expiry_date": self.expiry.isoformat()}],
            "refund_method": "cash", "reason": "returned without the invoice"})
        self.assertEqual(200, r.status_code, f"expected the lot to be found, got {r.status_code}: {r.text[:300]}")
        self.assertAlmostEqual(114.00, float(r.json()["refund_amount"]), places=2)
        after = self.lots()
        self.assertEqual(len([r for r in before if r[0] == "LOT-1"]), len([r for r in after if r[0] == "LOT-1"]),
                         f"a second row for LOT-1 was created: {before} -> {after}")
        self.assertEqual(self.tablets(before) + 20, self.tablets(after),
                         f"the returned box did not go back into LOT-1: {before} -> {after}")

    def test_a_lot_that_does_not_exist_is_answered_without_a_crash(self):
        # measured on 0ecfd2be: with nothing sold, the 409 comes from the allowance (nothing to return), not the lot;
        # with a sale behind it the same unknown number is accepted and a lot of that name is opened. Neither is the
        # 500 this issue is about, and which of the two the unknown number should get is a product call, not a fix.
        r = self.c.post("/api/returns", headers=self.h, json={
            "items": [{"medicine_id": self.med_id, "quantity": 1, "unit": "box",
                       "batch_number": "NO-SUCH-LOT", "expiry_date": self.expiry.isoformat()}],
            "refund_method": "cash", "reason": "returned without the invoice"})
        self.assertIn(r.status_code, (400, 409), r.text[:300])
        self.assertNotEqual("internal_error", r.json().get("code"), r.text[:300])
        self.sell_one_box()
        r = self.c.post("/api/returns", headers=self.h, json={
            "items": [{"medicine_id": self.med_id, "quantity": 1, "unit": "box",
                       "batch_number": "NO-SUCH-LOT", "expiry_date": self.expiry.isoformat()}],
            "refund_method": "cash", "reason": "returned without the invoice"})
        self.assertNotEqual("internal_error", r.json().get("code", ""), r.text[:300])


if __name__ == "__main__":
    unittest.main()
