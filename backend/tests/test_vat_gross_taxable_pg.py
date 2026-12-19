"""The same gross-taxable condition on PostgreSQL (#2267).

Skipped unless `PHARMACORE_TEST_PG` names a scratch database; the postgres suite on CI sets it, and that run is the
judge. The skip is named on purpose: a silent skip would report green on a database nobody exercised.
"""
import os
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

PG = os.environ.get("PHARMACORE_TEST_PG")
# No `raise unittest.SkipTest` at import: a module that raises while being imported collects zero tests,
# and the inventory ratchet (scripts/test_inventory.py) fails the run on a file that collects nothing.
# The class below collects its test on every shard and skips it by name where PostgreSQL is absent.
if PG:
    os.environ["PHARMACORE_DEMO_DATA"] = "1"
    os.environ["DATABASE_URL"] = PG
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Sale, SaleItem, SaleReturn, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


@unittest.skipUnless(PG, "set PHARMACORE_TEST_PG to a scratch postgres URL")
class VatGrossTaxableOnPostgres(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(SaleItem).delete()
            db.query(Sale).delete()
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = Medicine(name_en="PGP-TAX", name_ar="خاضع", barcode="PGP-TAX", purchase_price=100,
                           selling_price=100, min_stock=0, tax_treatment="shop", egs_tax_code="EG-200002-02")
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="PGP-B", quantity=200,
                                 loose_units=0, initial_quantity=200, purchase_price=100,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            cls.med_id = med.id
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        login = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {login.json()['access_token']}"}
        opened = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0})
        assert opened.status_code == 200, opened.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_gross_minus_refunds_is_the_taxable_base_on_postgres(self):
        body = {"branch_id": 1, "payment_method": "cash", "amount_paid": 100000.0,
                "items": [{"medicine_id": self.med_id, "quantity": 2}], "tax_rate": 14}
        sale = self.c.post("/api/sales", headers=self.h, json=body)
        self.assertEqual(200, sale.status_code, sale.text)
        sale_id = sale.json()["id"]
        db = SessionLocal()
        try:
            row = db.query(Sale).filter(Sale.id == sale_id).one()
            row.created_at = datetime(2024, 7, 15, 12, 0, 0)
            item_id = db.query(SaleItem.id).filter(SaleItem.sale_id == sale_id).one()[0]
            db.commit()
        finally:
            db.close()
        back = self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h,
                           json={"items": [{"sale_item_id": item_id, "quantity": 1}], "reason": "one back"})
        self.assertEqual(200, back.status_code, back.text)
        db = SessionLocal()
        try:
            ret = db.query(SaleReturn).filter(SaleReturn.sale_id == sale_id).one()
            ret.created_at = datetime(2024, 7, 16, 12, 0, 0)
            db.commit()
        finally:
            db.close()
        db = SessionLocal()
        try:
            ret = db.query(SaleReturn).filter(SaleReturn.sale_id == sale_id).one()
            ret.created_at = datetime(2024, 7, 16, 12, 0, 0)
            db.commit()
        finally:
            db.close()
        r = self.c.get("/api/reports/vat?month=2024-07", headers=self.h)
        self.assertEqual(200, r.status_code, r.text)
        rep = r.json()
        gross, refunded, taxable = (float(rep["gross_taxable_sales"]), float(rep["refunded_sales"]),
                                    float(rep["taxable_sales"]))
        self.assertGreater(refunded, 0, rep)
        self.assertAlmostEqual(taxable, round(gross - refunded, 2), places=2, msg=rep)


if __name__ == "__main__":
    unittest.main()
