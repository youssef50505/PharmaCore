"""A supplier payment's method is normalized, so "CASH" is booked as cash (drawer and ledger compare the exact value)."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_paymethod_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'paymethod.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, SupplierPayment  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class SupplierPaymentMethodTests(unittest.TestCase):
    def test_method_is_trimmed_lowercased_and_defaulted(self):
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
        sid = c.post("/api/suppliers", json={"name_en": "Pay Method Co", "name_ar": "مورد"}, headers=h).json()["id"]
        po = c.post("/api/purchases", json={"supplier_id": sid, "branch_id": branch_id,
                    "items": [{"medicine_id": med_id, "quantity_ordered": 10, "unit_cost": 10}]}, headers=h).json()["id"]
        item = next(p for p in c.get("/api/purchases?limit=1000", headers=h).json() if p["id"] == po)["items"][0]["id"]
        expiry = (clock.today() + timedelta(days=400)).isoformat()
        r = c.post(f"/api/purchases/{po}/receive", json={"items": [{"item_id": item, "quantity_received": 10, "batch_number": "PM-1", "expiry_date": expiry}]}, headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        # distinct amounts: the same payment repeated within seconds is a double-click and counts once
        for amount, sent in enumerate(("CASH", "  Cash ", "", "bank_transfer"), start=1):
            r = c.post("/api/suppliers/payments", json={"supplier_id": sid, "amount": amount, "payment_method": sent}, headers=h)
            self.assertEqual(r.status_code, 200, (amount, sent, r.text))
        r = c.post("/api/suppliers/payments", json={"supplier_id": sid, "amount": 1, "payment_method": "x" * 41}, headers=h)
        self.assertEqual(r.status_code, 422)
        db = SessionLocal()
        try:
            methods = [p.payment_method for p in db.query(SupplierPayment).filter(SupplierPayment.supplier_id == sid).order_by(SupplierPayment.id)]
        finally:
            db.close()
        self.assertEqual(methods, ["cash", "cash", "bank_transfer", "bank_transfer"])
        engine.dispose()


if __name__ == "__main__":
    unittest.main()
