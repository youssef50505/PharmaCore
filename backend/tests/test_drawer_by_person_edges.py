"""Per-person drawer breakdown must reconcile with the expected cash: cash returns count, other branches' supplier payments do not."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_dbpe_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dbpe.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember, Supplier, SupplierPayment  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class DrawerByPersonEdges(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def login(self, u, p):
        r = self.c.post("/api/auth/login", json={"username": u, "password": p})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": f"Bearer {r.json()['access_token']}"}, r.json()

    def test_returns_and_foreign_supplier_payments(self):
        hs, js = self.login("shift", "shift123")
        branch = js["user"]["branch_id"]
        self.assertEqual(self.c.post("/api/shifts/open", json={"opening_cash": 100}, headers=hs).status_code, 200)
        db = SessionLocal()
        try:
            b = (db.query(MedicineBatch).join(Medicine, Medicine.id == MedicineBatch.medicine_id)
                 .filter(MedicineBatch.branch_id == branch, MedicineBatch.status == "active", MedicineBatch.quantity > 5,
                         MedicineBatch.expiry_date > clock.today(), Medicine.requires_prescription == False).first())  # noqa: E712
            mid = b.medicine_id
            sup = Supplier(name_en="S", name_ar="م")
            db.add(sup)
            db.flush()
            other_branch = 2 if branch != 2 else 1
            db.add(SupplierPayment(supplier_id=sup.id, amount=77.0, payment_method="cash", branch_id=other_branch, paid_by=js["user"]["id"], paid_at=clock.now()))
            db.commit()
        finally:
            db.close()
        sale = self.c.post("/api/sales", headers=hs, json={"branch_id": branch, "items": [{"medicine_id": mid, "quantity": 3, "unit": "box"}],
                                                           "payment_method": "cash", "amount_paid": 100000}).json()
        item = sale["items"][0]
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=hs, json={"items": [{"sale_item_id": item["id"], "quantity": 1}], "reason": "x"})
        self.assertEqual(r.status_code, 200, r.text)
        refund = r.json()["refund_amount"]
        self.assertGreater(refund, 0)

        ha, ja = self.login("admin", "admin123")
        cur = self.c.get(f"/api/shifts/current?branch_id={branch}", headers=ha).json()["shift"]
        rows = {p["user_id"]: p for p in cur["by_person"]}
        me = rows[js["user"]["id"]]
        self.assertAlmostEqual(me["cash_refunds"], refund, places=2)
        self.assertAlmostEqual(me["cash_supplier_payments"], 0.0, places=2)  # the 77 EGP came out of another branch's drawer
        self.assertAlmostEqual(sum(x["net"] for x in cur["by_person"]), cur["figures"]["expected_cash"] - 100, places=2)

    def test_return_invoice_refuses_absurd_numbers(self):
        ha, _ = self.login("admin", "admin123")
        for line in ({"medicine_id": 1, "quantity": 1, "unit_price": 1e15}, {"medicine_id": 1, "quantity": 10**9}):
            r = self.c.post("/api/returns", headers=ha, json={"items": [line]})
            self.assertEqual(r.status_code, 422, line)


if __name__ == "__main__":
    unittest.main()
