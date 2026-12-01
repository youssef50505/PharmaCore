"""A supplier whose payment terms hold a huge number (a typo) must not break the payables aging. Isolated database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_termscap_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'termscap.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.services import MAX_TERMS_DAYS, payment_terms_days  # noqa: E402
from support import login_headers  # noqa: E402


class PaymentTermsCapTests(unittest.TestCase):
    def test_parsing_and_cap(self):
        self.assertEqual(payment_terms_days("Net 30"), 30)
        self.assertEqual(payment_terms_days("Cash on Delivery"), 0)
        self.assertEqual(payment_terms_days("Net 3650"), 3650)
        self.assertEqual(payment_terms_days("Net 99999999999999"), MAX_TERMS_DAYS)

    def test_aging_survives_absurd_terms(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med_id = db.query(Medicine.id).first()[0]
            branch_id = db.query(MedicineBatch.branch_id).first()[0]
        finally:
            db.close()
        c = TestClient(app)
        h = login_headers(c, {"admin": ("admin", "admin123")})["admin"]
        sid = c.post("/api/suppliers", json={"name_en": "Typo Terms", "name_ar": "شروط", "payment_terms": "Net 99999999999999"}, headers=h).json()["id"]
        po = c.post("/api/purchases", json={"supplier_id": sid, "branch_id": branch_id,
                    "items": [{"medicine_id": med_id, "quantity_ordered": 2, "unit_cost": 10}]}, headers=h).json()["id"]
        item = next(p for p in c.get("/api/purchases?limit=1000", headers=h).json() if p["id"] == po)["items"][0]["id"]
        expiry = (clock.today() + timedelta(days=400)).isoformat()
        r = c.post(f"/api/purchases/{po}/receive", json={"items": [{"item_id": item, "quantity_received": 2, "batch_number": "TERMS-1", "expiry_date": expiry}]}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        r = c.get("/api/purchases/payables-aging", headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        e = next(x for x in r.json()["suppliers"] if x["supplier_id"] == sid)
        self.assertEqual((e["balance_due"], e["buckets"]["current"], e["overdue_total"]), (20.0, 20.0, 0))
        engine.dispose()


if __name__ == "__main__":
    unittest.main()
