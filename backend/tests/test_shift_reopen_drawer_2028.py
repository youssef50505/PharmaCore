"""#2028 - the drawer after a reopen expects money that already left it.

Measured on the HTTP path: a shift sells 200 cash, closes at a counted 200 (zero difference), the owner takes the
cash out, the shift is reopened, then a second 200 cash sale. The closing then expects 400.00 with 200.00 in the
drawer, because the drawer segment still starts at the shift's first open and the first sale is counted again.

This file is the reproduction; the assertion is the invariant the drawer has to keep: what the drawer expects is
what it holds. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_reopen_drawer_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'reopendrawer.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos.shift_read_model import shift_figures  # noqa: E402


class ShiftReopenDrawerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="RD-A", name_ar="RD-A", barcode="RD-A", purchase_price=100,
                           selling_price=100, min_stock=0)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="RD-B", quantity=50,
                                 loose_units=0, initial_quantity=50, purchase_price=100,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _sell(self, quantity=2):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100000.0,
            "items": [{"medicine_id": self.med_id, "quantity": quantity}]})
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def test_the_reopened_drawer_expects_only_what_it_holds(self):
        opened = self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": 1, "opening_cash": 0})
        self.assertEqual(200, opened.status_code, opened.text)
        shift_id = opened.json()["id"]
        self._sell()                                   # 200.00 into the drawer
        closed = self.c.post(f"/api/shifts/{shift_id}/close", headers=self.h,
                             json={"counted_cash": 200.0, "difference_reason": "", "notes": ""})
        self.assertEqual(200, closed.status_code, closed.text)
        self.assertEqual(0.0, closed.json()["difference"], closed.text)
        # the owner takes the 200.00 out of the drawer and reopens it: the drawer now holds nothing
        reopened = self.c.post(f"/api/shifts/{shift_id}/reopen", headers=self.h,
                               json={"reason": "cash taken to the safe", "counted_cash": 0.0})
        self.assertEqual(200, reopened.status_code, reopened.text)
        self._sell()                                   # 200.00 into the drawer again
        db = SessionLocal()
        try:
            shift = db.query(Shift).filter(Shift.id == shift_id).one()
            fig = shift_figures(db, shift)
        finally:
            db.close()
        self.assertEqual(200.0, float(fig["expected_cash"]),
                         f"the drawer holds 200.00 after the reopen and the second sale, not {fig['expected_cash']}")
        self.assertEqual(200.0, float(fig["cash_sales"]),
                         f"only the sale made after the reopen is in this drawer now, not {fig['cash_sales']}")


if __name__ == "__main__":
    unittest.main()
