"""#2028 (local proof): a reopened shift starts from the count that closed it, and the day invents no shortage."""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_reopen_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'reopen.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class ReopenedShift(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            cls.branch = db.query(User).filter(User.username == "cashier").first().branch_id
            cls.med = db.query(Medicine).first()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_a_reopened_shift_starts_from_the_last_count(self):
        rows = self.c.get("/api/medicines", headers=self.h["admin"], params={"branch_id": self.branch}).json()
        row = next(r for r in (rows["items"] if isinstance(rows, dict) else rows) if r["id"] == self.med.id)
        unit = Decimal(str(row.get("price") or row.get("selling_price")))
        s = self.c.post("/api/shifts/open", headers=self.h["cashier"],
                        json={"branch_id": self.branch, "opening_cash": 100})
        self.assertEqual(s.status_code, 200, s.text)
        sid = s.json()["id"]
        sale = self.c.post("/api/sales", headers=self.h["cashier"], json={
            "branch_id": self.branch, "payment_method": "cash", "amount_paid": float(3 * unit),
            "items": [{"medicine_id": self.med.id, "quantity": 3, "unit_price": float(unit)}]})
        self.assertEqual(sale.status_code, 200, sale.text)
        counted = Decimal("100.00") + 3 * unit
        cl = self.c.post(f"/api/shifts/{sid}/close", headers=self.h["cashier"],
                         json={"counted_cash": float(counted), "difference_reason": ""})
        self.assertEqual(cl.status_code, 200, cl.text)
        ro = self.c.post(f"/api/shifts/{sid}/reopen", headers=self.h["admin"], json={"reason": "الفكة اتحطت في الخزنة"})
        self.assertEqual(ro.status_code, 200, ro.text)
        self.assertEqual(Decimal(str(ro.json()["opening_cash"])), counted, "the new segment starts from the last count")
        cl2 = self.c.post(f"/api/shifts/{sid}/close", headers=self.h["cashier"],
                          json={"counted_cash": float(counted), "difference_reason": ""})
        self.assertEqual(cl2.status_code, 200, cl2.text)
        slip = self.c.get(f"/api/shifts/{sid}/summary", headers=self.h["admin"]).json()
        self.assertEqual(Decimal(str(slip["difference"])), Decimal("0.00"),
                         "nothing was spent between the two closes, so there is no variance")
        self.assertEqual(Decimal(str(slip["drawer"]["opening"])), counted)
        self.assertIsNotNone(slip["reopen"], "the sheet says the shift was reopened")
        self.assertEqual(Decimal(str(slip["reopen"]["counted_cash"])), counted)
        self.assertEqual(slip["reopen"]["reason"], "الفكة اتحطت في الخزنة")
        day = self.c.get("/api/finance/daily-closing", headers=self.h["admin"]).json()
        day_row = next(r for r in day["shifts"] if r["id"] == sid)
        self.assertTrue(day_row["reopened"], "the day still says this drawer was reopened")
        self.assertEqual(Decimal(str(day["reconciliation"]["variance"])), Decimal("0.00"),
                         "a reopened drawer counted at the same amount invents no shortage")
