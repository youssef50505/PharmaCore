"""Document numbers take their year from the Cairo clock, not the server (UTC) clock.
At 23:30 UTC on 31 Dec the pharmacy is already in January of the next year."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_rollover_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rollover.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402

REAL_CLOCK = True  # conftest: this suite drives the real clock with a mocked datetime
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, Supplier  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

FIXED_UTC = datetime(2026, 12, 31, 23, 30, tzinfo=timezone.utc)  # 01:30 on 1 Jan 2027 in Cairo


class _FakeDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return FIXED_UTC.astimezone(tz) if tz else FIXED_UTC.replace(tzinfo=None)


class YearRollover(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.mid = db.query(Medicine.id).first()[0]
            cls.main = db.query(Branch).filter(Branch.is_main == True).first().id
            other = Branch(name_en="Rollover", name_ar="فرع", code="ROLL-1", is_active=True)
            db.add(other)
            sup = Supplier(name_en="S", name_ar="س", payment_terms="Net 30")
            db.add(sup)
            db.flush()
            cls.other, cls.sup = other.id, sup.id
            cls.exp = clock.today() + timedelta(days=400)
            b = MedicineBatch(medicine_id=cls.mid, branch_id=cls.main, supplier_id=sup.id, batch_number="ROLL-B",
                              expiry_date=cls.exp, quantity=50, initial_quantity=50, purchase_price=5.0,
                              selling_price=9.0, status="active")
            db.add(b)
            db.commit()
            cls.batch = b.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    def test_clock_is_next_year_in_cairo(self):
        with mock.patch.object(clock, "datetime", _FakeDatetime):
            self.assertEqual(clock.today().isoformat(), "2027-01-01")

    def test_invoice_credit_note_and_transfer_use_cairo_year(self):
        with mock.patch.object(clock, "datetime", _FakeDatetime):
            opened = self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": self.main, "opening_cash": 0})
            self.assertEqual(opened.status_code, 200, opened.text)
            sale = self.c.post("/api/sales", headers=self.h, json={
                "branch_id": self.main, "items": [{"medicine_id": self.mid, "quantity": 1, "unit": "box"}],
                "payment_method": "cash", "amount_paid": 100000})
            self.assertEqual(sale.status_code, 200, sale.text)
            self.assertTrue(sale.json()["invoice_number"].startswith("INV-2027-"), sale.json()["invoice_number"])

            cn = self.c.post(f"/api/suppliers/{self.sup}/returns", headers=self.h,
                             json={"batch_id": self.batch, "quantity": 1, "reason": "recall"})
            self.assertEqual(cn.status_code, 200, cn.text)
            self.assertTrue(cn.json()["credit_number"].startswith("CN-2027-"), cn.json())

            tr = self.c.post("/api/branches/transfers", headers=self.h, json={
                "from_branch_id": self.main, "to_branch_id": self.other, "medicine_id": self.mid, "quantity": 1})
            self.assertEqual(tr.status_code, 200, tr.text)
            self.assertIn("TR-2027-", str(tr.json()))


if __name__ == "__main__":
    unittest.main()
