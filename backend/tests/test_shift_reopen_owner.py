"""A reopened drawer says who reopened it.

The owner's shift row already carried the reopen time and the written reason but not the person, so "who reopened
this drawer" was only answerable from the audit log. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_reopenwho_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'reopen.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos.shift_read_model import shift_figures  # noqa: E402


class ShiftReopenWhoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="REOPEN-A", name_ar="REOPEN-A", barcode="REOPEN-A", purchase_price=10,
                           selling_price=30, min_stock=0, strips_per_box=3, tablets_per_strip=10)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="REOPEN-B", quantity=50,
                                 purchase_price=10, selling_price=30,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for name, (user, pwd) in {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123"),
                                  "pharmacist": ("pharmacist", "pharma123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": user, "password": pwd})
            assert r.status_code == 200, r.text
            cls.h[name] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        # a case that fails before closing leaves the cashier in an open drawer, and staff cannot be in two at once
        db = SessionLocal()
        try:
            for shift in db.query(Shift).filter(Shift.status == "open").all():
                expected = float(shift_figures(db, shift)["expected_cash"])
                for who in ("cashier", "admin"):
                    r = self.c.post(f"/api/shifts/{shift.id}/close", headers=self.h[who],
                                    json={"counted_cash": expected, "difference_reason": "", "notes": ""})
                    if r.status_code == 200:
                        break
        finally:
            db.close()

    def _closed_shift(self, register_name):
        """A drawer counted ten short, then reopened by the owner with a reason. Its own drawer, so a case that
        leaves the drawer open cannot lock the next case out."""
        reg = self.c.post("/api/registers", headers=self.h["admin"], json={"branch_id": 1, "name": register_name})
        self.assertEqual(reg.status_code, 200, reg.text)
        opened = self.c.post("/api/shifts/open", headers=self.h["cashier"],
                             json={"branch_id": 1, "opening_cash": 100, "register_id": reg.json()["id"]})
        self.assertEqual(opened.status_code, 200, opened.text)
        shift_id = opened.json()["id"]
        sale = self.c.post("/api/sales", headers=self.h["cashier"],
                           json={"branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
                                 "items": [{"medicine_id": self.med_id, "unit": "box", "quantity": 1}]})
        self.assertEqual(sale.status_code, 200, sale.text)
        closed = self.c.post(f"/api/shifts/{shift_id}/close", headers=self.h["cashier"],
                             json={"counted_cash": 120, "difference_reason": "ten short", "notes": ""})
        self.assertEqual(closed.status_code, 200, closed.text)
        reopened = self.c.post(f"/api/shifts/{shift_id}/reopen", headers=self.h["admin"],
                               json={"reason": "the second cashier recounted the drawer"})
        self.assertEqual(reopened.status_code, 200, reopened.text)
        return shift_id

    def _row(self, headers, shift_id):
        rows = self.c.get("/api/shifts?limit=10", headers=headers).json()
        return [r for r in rows if r["id"] == shift_id][0]

    def test_the_owner_row_names_the_person_who_reopened_it(self):
        shift_id = self._closed_shift("Reopen One")
        row = self._row(self.h["admin"], shift_id)
        self.assertEqual(row["reopen_reason"], "the second cashier recounted the drawer")
        self.assertTrue(row["reopened_at"])
        self.assertEqual(row.get("reopened_by"), {"en": "Dr. Ahmed Hassan", "ar": "د. أحمد حسن"})

    def test_staff_still_do_not_see_the_reopen_figures(self):
        shift_id = self._closed_shift("Reopen Two")
        row = self._row(self.h["pharmacist"], shift_id)
        self.assertNotIn("reopened_by", row)
        self.assertNotIn("reopen_reason", row)


if __name__ == "__main__":
    unittest.main()
