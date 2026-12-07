"""The drawer block adds up to the expected cash it prints, handovers included (#2226).

`GET /api/shifts/{id}/summary` prints the expected cash and, beside it, every line the drawer is made of, so the
person closing the shift can add them up instead of taking the total on trust (#1613). After a handover the drawer
starts from the cash counted at that handover, not from the shift's opening float, and the block used to print the
float: one handover of 268.00 left `expected` at 636.00 with components that summed to 368.00. The sheet asked the
cashier to explain a difference that was its own arithmetic.

This test builds the shift the way the till does - open, sell, hand over the counted drawer, sell again, close - and
asserts the identity on the block itself. Every figure is read from a response; nothing is printed here as a total.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_drawer_"))
os.environ["PHARMACORE_DEMO_DATA"] = "0"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'drawer.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, SystemSetting, User  # noqa: E402

OPENING = 100.0


class DrawerBlockAddsUp(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            db.add(Branch(id=1, name_en="Shop", name_ar="صيدلية", code="S1", is_main=True))
            for username, role in (("admin", "admin"), ("cashier", "pharmacist")):
                db.add(User(username=username, full_name_en=username, full_name_ar=username,
                            password_hash=hash_password("pw12345678"), role=role, branch_id=1, is_active=True))
            db.add(SystemSetting(key="tax_rate", value="14"))
            med = Medicine(name_en="DRAWER-ONE", name_ar="درج", barcode="DRAWER-ONE", purchase_price=50,
                           selling_price=100, min_stock=0, egs_tax_code="EG-200002-02")
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="DB-1", quantity=50, loose_units=0,
                                 initial_quantity=50, purchase_price=50,
                                 expiry_date=clock.today() + timedelta(days=400), status="active"))
            db.commit()
            cls.med_id = med.id
            cls.cashier_id = db.query(User.id).filter(User.username == "cashier").scalar()
        finally:
            db.close()
        cls.c = TestClient(app)
        login = cls.c.post("/api/auth/login", json={"username": "admin", "password": "pw12345678"})
        assert login.status_code == 200, login.text
        cls.h = {"Authorization": f"Bearer {login.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sell(self, quantity=1):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": quantity * 100 * 1.14,
            "items": [{"medicine_id": self.med_id, "quantity": quantity}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def expected_now(self, shift_id):
        """The drawer's expected cash while the shift is open, the figure the till shows before a handover."""
        r = self.c.get("/api/finance/daily-closing", headers=self.h, params={"day": clock.today().isoformat()})
        self.assertEqual(r.status_code, 200, r.text)
        row = next(s for s in r.json()["shifts"] if s["id"] == shift_id)
        return float(row["expected_cash"])

    def test_the_drawer_block_adds_up_across_a_handover(self):
        opened = self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": 1, "opening_cash": OPENING})
        self.assertEqual(opened.status_code, 200, opened.text)
        shift_id = opened.json()["id"]

        first = self.sell()
        before_handover = self.expected_now(shift_id)
        handed = self.c.post(f"/api/shifts/{shift_id}/handover", headers=self.h,
                             json={"to_user_id": self.cashier_id, "counted_cash": before_handover})
        self.assertEqual(handed.status_code, 200, handed.text)

        second = self.sell()
        expected = self.expected_now(shift_id)
        closed = self.c.post(f"/api/shifts/{shift_id}/close", headers=self.h, json={"counted_cash": expected})
        self.assertEqual(closed.status_code, 200, closed.text)
        self.assertAlmostEqual(float(closed.json()["expected_cash"]), expected, places=2,
                               msg=f"the close sheet and the open drawer disagree: {closed.json()}")

        r = self.c.get(f"/api/shifts/{shift_id}/summary", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        drawer = r.json()["drawer"]

        components = (float(drawer["opening"]) + float(drawer["handover_in"]) + float(drawer["cash_sales"])
                      + float(drawer["other_cash_in"]) - float(drawer["refunds_cash"]) - float(drawer["expenses_cash"])
                      - float(drawer["supplier_cash"]) - float(drawer["statutory_cash"]))
        self.assertAlmostEqual(components, float(drawer["expected"]), places=2,
                               msg=f"the drawer block does not add up to its own expected cash: {drawer}")
        self.assertAlmostEqual(float(drawer["expected"]), expected, places=2,
                               msg=f"the summary prints an expected the shift was not closed on: {drawer} vs {expected}")

        # the float is the shift's, and the cash the outgoing person handed over is its own line
        self.assertAlmostEqual(float(drawer["opening"]), OPENING, places=2, msg=f"the float moved: {drawer}")
        self.assertEqual(drawer["handovers"], 1, f"the block does not say the drawer was handed over: {drawer}")
        self.assertAlmostEqual(float(drawer["opening"]) + float(drawer["handover_in"]), before_handover, places=2,
                               msg=f"the handover line is not the cash counted at the handover: {drawer} vs {before_handover}")
        # both invoices are in the drawer's story: the one before the handover rode in with the handed-over cash
        self.assertAlmostEqual(float(drawer["cash_sales"]) + float(first["tax_amount"]) + float(first["items"][0]["line_total"])
                               - float(second["items"][0]["line_total"]) - float(second["tax_amount"]),
                               float(drawer["handover_in"]), places=2,
                               msg=f"the handover line is not the first segment's cash: {drawer}")


if __name__ == "__main__":
    unittest.main()
