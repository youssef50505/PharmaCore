"""Router modularization parity, SQL aggregate dashboard/reorder accuracy, and pagination tests."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_router_parity_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'parity.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    Branch,
    Medicine,
    MedicineBatch,
    Sale,
    SequenceCounter,
)
from app.api import core, operations  # noqa: E402,F401
from app.core.access import require_page  # noqa: E402
from app.modules.analytics.dashboard_service import dashboard_data  # noqa: E402
from app.modules.auth.api import auth_api  # noqa: E402
from app.modules.pos.sales_service import serialize_sale  # noqa: E402
from app.modules.purchasing.purchases_service import compute_payables_aging  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


EXPECTED_PATHS = [
    ("/api/auth/login", "post"),
    ("/api/auth/change-password", "post"),
    ("/api/auth/me", "get"),
    ("/api/dashboard/summary", "get"),
    ("/api/medicines", "get"),
    ("/api/medicines", "post"),
    ("/api/medicines/{medicine_id}", "put"),
    ("/api/medicines/{medicine_id}", "delete"),
    ("/api/medicines/{medicine_id}/image", "get"),
    ("/api/medicines/{medicine_id}/image", "put"),
    ("/api/medicines/{medicine_id}/image", "delete"),
    ("/api/medicines/barcode/{barcode}", "get"),
    ("/api/medicines/export/csv", "get"),
    ("/api/medicines/import/csv", "post"),
    ("/api/medicines/batches", "post"),
    ("/api/medicines/{medicine_id}/history", "get"),
    ("/api/sales", "post"),
    ("/api/sales", "get"),
    ("/api/sales/{sale_id}/refund", "post"),
    ("/api/sales/{sale_id}/receipt/pdf", "get"),
    ("/api/inventory/overview", "get"),
    ("/api/inventory/adjust", "post"),
    ("/api/inventory/stocktake", "post"),
    ("/api/expirations", "get"),
    ("/api/expirations/{batch_id}/action", "post"),
    ("/api/suppliers", "get"),
    ("/api/suppliers", "post"),
    ("/api/suppliers/{supplier_id}", "put"),
    ("/api/suppliers/{supplier_id}/deactivate", "post"),
    ("/api/suppliers/{supplier_id}/reactivate", "post"),
    ("/api/suppliers/{supplier_id}/payments", "get"),
    ("/api/suppliers/{supplier_id}/returns", "post"),
    ("/api/suppliers/{supplier_id}/returnable-batches", "get"),
    ("/api/suppliers/{supplier_id}/credit-notes", "get"),
    ("/api/suppliers/{supplier_id}/statement", "get"),
    ("/api/suppliers/{supplier_id}/price-history", "get"),
    ("/api/suppliers/payments", "post"),
    ("/api/purchases/payables-aging", "get"),
    ("/api/purchases", "get"),
    ("/api/purchases", "post"),
    ("/api/purchases/{po_id}/receive", "post"),
    ("/api/purchases/{po_id}/cancel", "post"),
    ("/api/customers", "get"),
    ("/api/customers", "post"),
    ("/api/customers/{customer_id}", "put"),
    ("/api/customers/{customer_id}/purchases", "get"),
    ("/api/drivers", "get"),
    ("/api/drivers", "post"),
    ("/api/drivers/sync", "post"),
    ("/api/drivers/{driver_id}", "put"),
]


class RouterParityAndPagingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            today = clock.today()
            branch_id = db.query(Branch.id).filter(Branch.is_main == True).first()[0]  # noqa: E712
            # Add a zero-stock active medicine to confirm outerjoin includes it in dashboard & reorder suggestions.
            # It carries one emptied batch row: a medicine that had stock and is now empty is still low, while a
            # never-stocked catalogue item is not (#188, #1350).
            zero_med = Medicine(
                name_en="Zero Stock Parity Med",
                name_ar="دواء صفر",
                barcode="PARITY-ZERO-01",
                purchase_price=12.0,
                selling_price=20.0,
                min_stock=10,
                is_active=True,
            )
            db.add(zero_med)
            db.flush()
            # Add an expired-only active medicine and a near-expiry batch so expirations days=90 has plenty to page
            near_med = Medicine(
                name_en="Near Expiry Parity Med",
                name_ar="دواء قريب",
                barcode="PARITY-NEAR-02",
                purchase_price=8.0,
                selling_price=15.0,
                min_stock=5,
                is_active=True,
            )
            db.add(near_med)
            db.flush()
            for idx, offset_days in enumerate((-10, 15, 45, 75, 250)):
                db.add(
                    MedicineBatch(
                        medicine_id=near_med.id,
                        branch_id=branch_id,
                        batch_number=f"PAR-B{idx}",
                        expiry_date=today + timedelta(days=offset_days),
                        quantity=3,
                        initial_quantity=3,
                        purchase_price=8.0,
                        selling_price=15.0,
                        status="expired" if offset_days <= 0 else "active",
                    )
                )
            db.add(
                MedicineBatch(
                    medicine_id=zero_med.id,
                    branch_id=branch_id,
                    batch_number="PAR-ZERO-01",
                    expiry_date=today + timedelta(days=300),
                    quantity=0,
                    initial_quantity=10,
                    purchase_price=12.0,
                    selling_price=20.0,
                    status="active",
                )
            )
            db.commit()
            cls.zero_med_id = zero_med.id
            cls.near_med_id = near_med.id
            cls.branch_id = branch_id
        finally:
            db.close()

        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_openapi_routes_and_service_entry_points_intact(self):
        spec = app.openapi()
        paths = spec["paths"]
        for path, method in EXPECTED_PATHS:
            self.assertIn(path, paths, f"Missing OpenAPI path: {path}")
            self.assertIn(method, paths[path], f"Missing method {method.upper()} on {path}")
        self.assertGreaterEqual(len(paths), 40)
        self.assertTrue(callable(serialize_sale))
        self.assertTrue(callable(dashboard_data))
        self.assertEqual(auth_api.FAILED_LOGIN_NOTE_CAP, 20)
        self.assertTrue(callable(compute_payables_aging))
        self.assertTrue(callable(require_page))

    def test_expirations_pagination_and_days_filter(self):
        today = clock.today()
        r_all = self.c.get("/api/expirations", headers=self.h)
        self.assertEqual(r_all.status_code, 200, r_all.text)
        total_all = int(r_all.headers["X-Total-Count"])
        all_rows = [row for b in r_all.json()["buckets"].values() for row in b]
        self.assertEqual(len(all_rows), total_all)

        r_90 = self.c.get("/api/expirations?limit=2&offset=0&days=90", headers=self.h)
        self.assertEqual(r_90.status_code, 200, r_90.text)
        rows_90 = [row for b in r_90.json()["buckets"].values() for row in b]
        self.assertLessEqual(len(rows_90), 2)
        total_90 = int(r_90.headers["X-Total-Count"])

        with SessionLocal() as db:
            expected_90 = (
                db.query(MedicineBatch)
                .filter(MedicineBatch.quantity > 0, MedicineBatch.expiry_date <= today + timedelta(days=90))
                .count()
            )
        self.assertEqual(total_90, expected_90)
        self.assertGreaterEqual(total_all, total_90)

        r_90_p2 = self.c.get("/api/expirations?limit=2&offset=2&days=90", headers=self.h)
        self.assertEqual(r_90_p2.status_code, 200)
        rows_90_p2 = [row for b in r_90_p2.json()["buckets"].values() for row in b]
        self.assertEqual(set(x["id"] for x in rows_90) & set(x["id"] for x in rows_90_p2), set())

    def test_sales_pagination_and_total_header(self):
        r_full = self.c.get("/api/sales?limit=200&offset=0", headers=self.h)
        self.assertEqual(r_full.status_code, 200, r_full.text)
        full = r_full.json()
        total = int(r_full.headers["X-Total-Count"])
        self.assertEqual(len(full), total)
        self.assertGreaterEqual(total, 3)

        r_p1 = self.c.get("/api/sales?limit=2&offset=0", headers=self.h)
        r_p2 = self.c.get("/api/sales?limit=2&offset=1", headers=self.h)
        self.assertEqual(r_p1.status_code, 200)
        self.assertEqual(r_p2.status_code, 200)
        self.assertEqual(int(r_p1.headers["X-Total-Count"]), total)
        self.assertEqual(int(r_p2.headers["X-Total-Count"]), total)
        self.assertEqual(len(r_p1.json()), 2)
        self.assertEqual(len(r_p2.json()), 2)
        # offset=1 overlaps on the 2nd item of page 1
        self.assertEqual(r_p2.json()[0]["id"], full[1]["id"])
        self.assertEqual(r_p2.json()[1]["id"], full[2]["id"])

    def test_dashboard_summary_exact_aggregates(self):
        d = self.c.get("/api/dashboard/summary", headers=self.h).json()
        kpis = d["kpis"]
        today = clock.today()
        with SessionLocal() as db:
            meds = db.query(Medicine).filter(Medicine.is_active == True).all()  # noqa: E712
            expected_total_meds = len(meds)
            expected_units = 0
            expected_low = 0
            for m in meds:
                avail = sum(
                    b.quantity
                    for b in m.batches
                    if b.status == "active" and b.quantity > 0 and b.expiry_date > today
                )
                expected_units += avail
                if avail <= m.min_stock:
                    expected_low += 1
            batches = db.query(MedicineBatch).filter(MedicineBatch.quantity > 0).all()
            expected_expired = sum(1 for b in batches if b.expiry_date <= today or b.status == "expired")
            expected_near = sum(
                1
                for b in batches
                if b.status == "active" and today < b.expiry_date <= today + timedelta(days=60)
            )
            expected_cost_val = float(
                round(
                    sum(
                        (
                            Decimal(str(b.quantity)) * Decimal(str(b.purchase_price))
                            for b in batches
                            if b.status == "active" and b.expiry_date > today
                        ),
                        Decimal("0"),
                    ),
                    2,
                )
            )

        self.assertEqual(kpis["total_medicines"], expected_total_meds)
        self.assertEqual(kpis["total_stock_units"], expected_units)
        self.assertEqual(kpis["low_stock_count"], expected_low)
        self.assertEqual(kpis["expired_batches_count"], expected_expired)
        self.assertEqual(kpis["near_expiry_batches_count"], expected_near)
        self.assertAlmostEqual(kpis["inventory_value_cost"], expected_cost_val, places=2)
        self.assertLessEqual(len(d["low_stock_alerts"]), 8)
        avails = [a["available_quantity"] for a in d["low_stock_alerts"]]
        self.assertEqual(avails, sorted(avails))

    def test_inventory_overview_reorder_suggestions_exact(self):
        ov = self.c.get("/api/inventory/overview", headers=self.h).json()
        reorders = ov["reorder_suggestions"]
        by_id = {r["medicine_id"]: r for r in reorders}
        self.assertIn(self.zero_med_id, by_id)
        self.assertEqual(by_id[self.zero_med_id]["available_quantity"], 0)
        self.assertEqual(by_id[self.zero_med_id]["suggested_order_qty"], 20)

        today = clock.today()
        with SessionLocal() as db:
            expected_ids = set()
            for m in db.query(Medicine).filter(Medicine.is_active == True).all():  # noqa: E712
                avail = sum(
                    b.quantity
                    for b in m.batches
                    if b.status == "active" and b.expiry_date > today
                )
                if avail <= m.min_stock:
                    expected_ids.add(m.id)
        self.assertEqual(set(by_id.keys()), expected_ids)


class NonDemoFirstInvoiceTests(unittest.TestCase):
    def test_non_demo_first_invoice_is_0001(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from app.models import Shift, User
        from app.modules.pos.api.pos_sales_api import create_sale
        from app.schemas import SaleCreate, SaleItemIn

        db_path = (TMP / "nondemo.db").as_posix()
        eng = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
        Base.metadata.create_all(bind=eng)
        LocalSession = sessionmaker(bind=eng)
        prev_demo = os.environ.get("PHARMACORE_DEMO_DATA")
        os.environ["PHARMACORE_DEMO_DATA"] = "0"
        try:
            with LocalSession() as db:
                b = Branch(name_en="Main", name_ar="الرئيسي", code="BR-1", is_main=True, is_active=True)
                db.add(b)
                db.flush()
                u = User(
                    username="owner1",
                    full_name_en="Owner",
                    full_name_ar="مالك",
                    password_hash="x",
                    role="admin",
                    branch_id=b.id,
                    is_active=True,
                )
                db.add(u)
                m = Medicine(
                    name_en="First Med",
                    name_ar="اول دواء",
                    barcode="ND-001",
                    purchase_price=5.0,
                    selling_price=10.0,
                    min_stock=2,
                    is_active=True,
                    # exempt: this database has no settings rows, so no shop VAT rate is recorded, and a taxable
                    # line is refused by name until one is. The test is about the first invoice number, not the rate.
                    tax_treatment="exempt",
                    tax_reason_code="vat_exempt_medicine",
                )
                db.add(m)
                db.flush()
                db.add(
                    MedicineBatch(
                        medicine_id=m.id,
                        branch_id=b.id,
                        batch_number="B1",
                        expiry_date=clock.today() + timedelta(days=180),
                        quantity=10,
                        initial_quantity=10,
                        purchase_price=5.0,
                        selling_price=10.0,
                        status="active",
                    )
                )
                db.add(
                    Shift(
                        branch_id=b.id,
                        opened_by=u.id,
                        opening_cash=100.0,
                        status="open",
                    )
                )
                db.commit()
                payload = SaleCreate(
                    branch_id=b.id,
                    items=[SaleItemIn(medicine_id=m.id, quantity=1)],
                    payment_method="cash",
                    amount_paid=10.0,
                )
                res = create_sale(payload=payload, idempotency_key_header=None, db=db, current_user=u)
                self.assertEqual(res["invoice_number"], f"INV-{clock.today().year}-0001")
                seq = db.query(SequenceCounter).filter(SequenceCounter.name == "invoice").first()
                self.assertIsNotNone(seq)
                self.assertEqual(seq.current_value, 1)
        finally:
            eng.dispose()
            if prev_demo is None:
                os.environ["PHARMACORE_DEMO_DATA"] = "1"
            else:
                os.environ["PHARMACORE_DEMO_DATA"] = prev_demo


if __name__ == "__main__":
    unittest.main()
