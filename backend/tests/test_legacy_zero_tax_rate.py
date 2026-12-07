"""A shipped till sends `tax_rate: 0` as a placeholder, and the shop must still be able to sell.

Desktop v2.0.10 (tag 4b40d05d) puts `tax_rate: 0` on every sale (`POSPage.tsx:957`) and in the hold body (`:1030`).
main refuses a stated zero on a shop that charges a rate (422 `tax_rate_missing`, `sales_service.py`), and the desktop
loads its own frontend with no auto-update, so the fix on main cannot reach it: a pharmacy on v2.0.10 against a new
server got 422 on every sale.

The rule that changes is not "zero is accepted". It is that a zero from a client that does not know the rate is not a
zero-rate declaration - it is a placeholder - so it is read as "left out" and the line says so. Every other number
that differs from the shop's rate is still refused.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_legacy_zero_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'zero.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def _find(node, key):
    """The first value under `key` anywhere in the answer, so the test does not pin the response shape."""
    if isinstance(node, dict):
        if key in node:
            return node[key]
        for value in node.values():
            found = _find(value, key)
            if found is not None:
                return found
    elif isinstance(node, list):
        for value in node:
            found = _find(value, key)
            if found is not None:
                return found
    return None


class LegacyZeroTaxRateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="TAXED MED", name_ar="دواء", barcode="TAX-1", purchase_price=60.0,
                           selling_price=100.0, min_stock=0)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="T-1", quantity=200,
                                 purchase_price=60.0, selling_price=100.0,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {role: cls._login(role) for role in ("admin", "pharmacist")}
        assert cls.c.post("/api/shifts/open", headers=cls.h["admin"], json={"branch_id": 1, "opening_cash": 0}).status_code == 200

    @classmethod
    def _login(cls, role):
        password = {"admin": "admin123", "pharmacist": "pharma123"}[role]
        r = cls.c.post("/api/auth/login", json={"username": role, "password": password})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def set_rate(self, rate):
        db = SessionLocal()
        try:
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row is None:
                db.add(SystemSetting(key="tax_rate", value=str(rate)))
            else:
                row.value = str(rate)
            db.commit()
        finally:
            db.close()

    def sell(self, rate="omit", role="admin", qty=1):
        body = {"branch_id": 1, "items": [{"medicine_id": self.med_id, "quantity": qty}],
                "payment_method": "cash", "amount_paid": 100000}
        if rate != "omit":
            body["tax_rate"] = rate
        return self.c.post("/api/sales", headers=self.h[role], json=body)

    def test_a_legacy_zero_is_read_as_left_out_and_the_shop_rate_applies(self):
        self.set_rate(14)
        r = self.sell(0)
        self.assertEqual(200, r.status_code, r.text)
        self.assertEqual(Decimal("14.00"), Decimal(str(r.json()["tax_amount"])).quantize(Decimal("0.01")), r.json())
        self.assertEqual(r.json()["tax_amount"], self.sell("omit").json()["tax_amount"],
                         "a legacy zero must charge exactly what leaving the field out charges")

    def test_the_shop_rate_still_passes_and_a_third_rate_is_still_refused(self):
        self.set_rate(14)
        self.assertEqual(200, self.sell(14).status_code)
        refused = self.sell(5)
        self.assertEqual(422, refused.status_code, refused.text)
        self.assertEqual("tax_rate_missing", refused.json().get("code"), refused.text)

    def test_the_legacy_zero_leaves_one_named_line_with_the_invoice_number(self):
        self.set_rate(14)
        r = self.sell(0)
        self.assertEqual(200, r.status_code, r.text)
        db = SessionLocal()
        try:
            from app.models import AuditLog
            rows = db.query(AuditLog).filter(AuditLog.action == "tax_rate_zero_from_legacy_client").all()
            self.assertTrue(rows, "the tolerance must leave a line that can be grepped and removed later")
            self.assertIn(r.json()["invoice_number"], rows[-1].details or "")
        finally:
            db.close()

    def test_the_hold_endpoint_reads_the_same_zero_as_left_out(self):
        self.set_rate(14)
        r = self.c.post("/api/held-invoices", headers=self.h["admin"], json={
            "branch_id": 1, "items": [{"medicine_id": self.med_id, "quantity": 1}], "tax_rate": 0,
            "payment_method": "cash", "amount_paid": 0})
        self.assertEqual(200, r.status_code, r.text)
        rate = _find(r.json(), "tax_rate")
        self.assertIsNotNone(rate, f"the parked cart must carry the rate it was priced at: {r.json()}")
        self.assertEqual(14.0, float(rate), r.json())

    def test_a_shop_with_no_rate_keeps_its_own_rules(self):
        self.set_rate(0)
        self.assertEqual(200, self.sell(0).status_code, "a zero on a zero-rate shop is simply the shop's rate")
        refused = self.sell(14, role="pharmacist")
        self.assertEqual(403, refused.status_code, refused.text)
        self.assertEqual("tax_rate_forbidden", refused.json().get("code"), refused.text)


if __name__ == "__main__":
    unittest.main()
