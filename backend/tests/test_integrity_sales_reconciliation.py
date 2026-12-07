"""Integrity scan: sales are reconciled read-only. Real sales (item and invoice discount, tax, a box + strip + tablet
cart, a partial return, a refund) raise no finding; a sale whose total, lines or stock movements were tampered with does (D67)."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_integ_sales_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'integsales.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Sale, SaleItem, StockMovement  # noqa: E402
from app.models import SystemSetting  # noqa: E402
from app.modules.platform.integrity import _sales_money, _sales_stock, build_report  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

KEYS = ("sales_total_mismatch", "sales_lines_dont_add_up", "sales_stock_mismatch", "sales_without_stock_movement")


def new_findings(db):
    """Full id lists (the report itself only samples 10 ids), and the report must carry the same counts."""
    total, lines = _sales_money(db)
    stock, nomove = _sales_stock(db)
    full = {"sales_total_mismatch": total, "sales_lines_dont_add_up": lines, "sales_stock_mismatch": stock, "sales_without_stock_movement": nomove}
    counts = {r["key"]: r["count"] for r in build_report(db)["results"] if r["key"] in KEYS}
    assert counts == {k: len(v) for k, v in full.items()}, (counts, full)
    return {k: v for k, v in full.items() if v}


def only_new(found, baseline):
    """Findings minus the baseline taken before the test sales (the demo seed itself is clean since D68)."""
    out = {k: [i for i in v if i not in baseline.get(k, [])] for k, v in found.items()}
    return {k: v for k, v in out.items() if v}


def _set_shop_tax_rate(rate):
    """The shop's rate is the shop's setting, not the line's: a sale may not state a rate the shop does not have."""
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


class SalesReconciliationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="Recon Med", name_ar="دواء", barcode="RECON-1", purchase_price=5.0, selling_price=10.0,
                           min_stock=0, strips_per_box=2, tablets_per_strip=5)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="R-1", quantity=30, purchase_price=5.0,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            cls.mid = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        cur = cls.c.get("/api/shifts/current?branch_id=1", headers=cls.h).json()
        if cur.get("shift") is None:
            cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sell(self, items, **over):
        body = {"branch_id": 1, "items": items, "payment_method": "cash", "amount_paid": 100000}
        body.update(over)
        r = _set_shop_tax_rate(body.get("tax_rate", 0))
        r = self.c.post("/api/sales", headers=self.h, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_0_demo_seed_is_reconciled(self):
        """D68: the seed deducts stock and writes SALE movements, so a fresh demo database raises no sales finding."""
        db = SessionLocal()
        try:
            self.assertEqual(new_findings(db), {})
        finally:
            db.close()

    def test_1_real_sales_raise_no_finding_and_tampering_is_found(self):
        m = self.mid
        db = SessionLocal()
        try:
            baseline = new_findings(db)
        finally:
            db.close()
        a = self.sell([{"medicine_id": m, "quantity": 3, "discount_amount": 1.5}], discount_amount=2, tax_rate=14)
        b = self.sell([{"medicine_id": m, "quantity": 1, "unit": "box"}, {"medicine_id": m, "quantity": 2, "unit": "strip"},
                       {"medicine_id": m, "quantity": 3, "unit": "tablet"}])
        c2 = self.sell([{"medicine_id": m, "quantity": 2}])
        r = self.c.post("/api/returns", headers=self.h, json={"branch_id": 1, "items": [{"medicine_id": m, "quantity": 1, "unit_price": 10.0}]})
        self.assertEqual(r.status_code, 200, r.text)
        ids = [x.get("id") or x.get("sale_id") for x in (a, b, c2)]
        db = SessionLocal()
        try:
            before = {t: db.query(model).count() for t, model in (("sales", Sale), ("items", SaleItem), ("moves", StockMovement))}
            self.assertEqual(only_new(new_findings(db), baseline), {})
            self.assertEqual(before, {t: db.query(model).count() for t, model in (("sales", Sale), ("items", SaleItem), ("moves", StockMovement))})
            sale_a = db.get(Sale, ids[0])
            sale_a.total_amount = float(sale_a.total_amount) + 5
            sale_b = db.get(Sale, ids[1])
            sale_b.subtotal = float(sale_b.subtotal) + 7
            sale_b.total_amount = float(sale_b.total_amount) + 7
            mv = db.query(StockMovement).filter(StockMovement.reference_type == "SALE", StockMovement.reference_id == ids[2]).first()
            mv.quantity_change = mv.quantity_change + 1
            orphan = Sale(invoice_number="NOMOVE-1", branch_id=1, cashier_id=1, subtotal=10, tax_amount=0, discount_amount=0,
                          total_amount=10, total_cost=5, status="completed")
            db.add(orphan)
            db.flush()
            db.add(SaleItem(sale_id=orphan.id, medicine_id=m, batch_id=1, medicine_name_en="x", quantity=1, unit="box",
                            unit_price=10, unit_cost=5, line_total=10))
            db.commit()
            found = only_new(new_findings(db), baseline)
            self.assertEqual(found["sales_total_mismatch"], [ids[0]])
            self.assertEqual(found["sales_lines_dont_add_up"], [ids[1]])
            self.assertEqual(found["sales_stock_mismatch"], [ids[2]])
            self.assertEqual(found["sales_without_stock_movement"], [orphan.id])
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
