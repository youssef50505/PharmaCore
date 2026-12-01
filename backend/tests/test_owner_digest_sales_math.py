"""Owner digest sales math: revenue is net of tax (the shared accounting rule), so the digest
agrees with P&L and Finance for the same day. Guards the _range_sales fix."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_digestmath_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'digestmath.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core import security  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, SystemSetting, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class OwnerDigestSalesMathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="Digest Med", name_ar="دواء", barcode="DGST-1", purchase_price=5.0,
                           selling_price=100.0, min_stock=0)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="D1", quantity=500,
                                 initial_quantity=500, purchase_price=5.0,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = "14"
            else:
                db.add(SystemSetting(key="tax_rate", value="14"))
            db.commit()
            cls.med = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})
        assert cls.c.post("/api/shifts/open", headers=cls.h["admin"],
                          json={"branch_id": 1, "opening_cash": 0}).status_code in (200, 201, 409)

    @classmethod
    def tearDownClass(cls):
        db = SessionLocal()
        try:
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = "0"
                db.commit()
        finally:
            db.close()
        engine.dispose()

    def _digest(self):
        r = self.c.get("/api/kpi/owner-digest?period=daily", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_revenue_is_net_of_tax(self):
        """A 100 EGP sale at 14% tax books 114 gross; the digest revenue rises by the 100 net,
        the same number P&L and Finance show for the day (accounting rule 1)."""
        before = self._digest()["sales"]
        r = self.c.post("/api/sales", headers=self.h["admin"],
                        json={"branch_id": 1, "items": [{"medicine_id": self.med, "quantity": 1}],
                              "payment_method": "cash", "amount_paid": 100000})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(r.json()["total_amount"], 114.0, places=2)
        after = self._digest()["sales"]
        self.assertAlmostEqual(after["revenue"] - before["revenue"], 100.0, places=2)
        self.assertEqual(after["invoices"] - before["invoices"], 1)


if __name__ == "__main__":
    unittest.main()
