"""Tests for Shortage Radar, Chronic Refill Radar + WhatsApp bridge, ETA e-receipt preview, and migration 0014."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_sre_"))
os.environ.setdefault("DATABASE_URL", f"sqlite:///{(TMP / 'sre.db').as_posix()}")
BACKEND = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from alembic import command  # noqa: E402
from alembic.autogenerate import compare_metadata  # noqa: E402
from alembic.config import Config  # noqa: E402
from alembic.migration import MigrationContext  # noqa: E402
from alembic.script import ScriptDirectory  # noqa: E402
from fastapi import Depends, FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, inspect, text  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.modules.finance.einvoice import build_sale_receipt  # noqa: E402
from app.modules.finance.einvoice_config import load_config  # noqa: E402
from app.core.errors import register_error_handlers  # noqa: E402
from support import run_closing_migration  # noqa: E402
from app.models import AuditLog, Branch, Customer, Medicine, Sale, SaleItem, SystemSetting, User  # noqa: E402
from app.modules.auth.api import auth_api
from app.modules.finance.api import einvoice_api
from app.modules.inventory.api import shortages  # noqa: E402
from app.modules.inventory import shortage_service  # noqa: E402
from app.core.security import branch_scope, hash_password  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def _build_test_app() -> FastAPI:
    tapp = FastAPI()
    register_error_handlers(tapp)
    tapp.include_router(auth_api.router)
    tapp.include_router(shortages.router, dependencies=[Depends(branch_scope)])
    tapp.include_router(einvoice_api.router, dependencies=[Depends(branch_scope)])
    return tapp


class ShortageRefillEinvoiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            branches = db.query(Branch).order_by(Branch.id).all()
            cls.branch_main_id = branches[0].id
            cls.branch_two_id = branches[1].id

            # Ensure a branch-2 pharmacist exists for strict cross-branch tests
            u_b2 = db.query(User).filter(User.username == "pharma_b2").first()
            if not u_b2:
                u_b2 = User(
                    username="pharma_b2",
                    full_name_en="Branch 2 Pharmacist",
                    full_name_ar="صيدلي فرع ٢",
                    password_hash=hash_password("pharma2123"),
                    role="pharmacist",
                    branch_id=cls.branch_two_id,
                    is_active=True,
                )
                db.add(u_b2)
                db.commit()

            med = db.query(Medicine).first()
            med.egs_tax_code = "EG-100001-0001"
            cls.med_id = med.id
            cls.med_name = med.name_ar or med.name_en

            # Create deterministic sales in branch 1 and branch 2
            admin_user = db.query(User).filter(User.username == "admin").first()
            s1 = Sale(
                invoice_number="INV-TEST-0001",
                branch_id=cls.branch_main_id,
                cashier_id=admin_user.id,
                subtotal=100.0,
                discount_amount=0.0,
                tax_amount=14.0,
                total_amount=114.0,
                amount_paid=114.0,
                payment_method="cash",
                status="completed",
                customer_name="Ali Ahmed",
                customer_phone="01001112233",
                eta_status="pending_config",
                # real wall time, not the frozen suite clock: the ETA validator rejects an
                # issued time in the future of real UTC, which a frozen-now default would be
                created_at=datetime.now(ZoneInfo("Africa/Cairo")).replace(tzinfo=None),
            )
            db.add(s1)
            db.flush()
            db.add(
                SaleItem(
                    sale_id=s1.id,
                    medicine_id=med.id,
                    medicine_name_en=med.name_en,
                    medicine_name_ar=med.name_ar,
                    quantity=2,
                    unit="box",
                    unit_price=50.0,
                    line_total=100.0,
                )
            )

            s2 = Sale(
                invoice_number="INV-TEST-0002",
                branch_id=cls.branch_two_id,
                cashier_id=u_b2.id,
                subtotal=50.0,
                discount_amount=0.0,
                tax_amount=0.0,
                total_amount=50.0,
                amount_paid=50.0,
                payment_method="card",
                status="completed",
                eta_status="queued",
                created_at=datetime.now(ZoneInfo("Africa/Cairo")).replace(tzinfo=None),  # see INV-TEST-0001
            )
            db.add(s2)
            db.commit()
            cls.sale_b1_id = s1.id
            cls.sale_b2_id = s2.id
        finally:
            db.close()

        cls.client = TestClient(_build_test_app())
        cls.headers = {}
        logins = {
            "admin": ("admin", "admin123"),
            "pharmacist": ("pharmacist", "pharma123"),
            "assistant": ("assistant", "assist123"),
            "delivery": ("delivery", "deliver123"),
            "pharma_b2": ("pharma_b2", "pharma2123"),
        }
        for key, (u, p) in logins.items():
            r = cls.client.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, r.text
            cls.headers[key] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def call(self, role: str, method: str, path: str, body=None):
        return self.client.request(method, path, json=body, headers=self.headers[role])

    # ------------------------------------------------------------------
    # 1. Migration 0014 & zero metadata drift
    # ------------------------------------------------------------------
    def test_migration_0014_upgrade_downgrade_and_zero_drift(self):
        cfg = Config(str(BACKEND / "alembic.ini"))
        cfg.set_main_option("script_location", str(BACKEND / "migrations"))
        heads = ScriptDirectory.from_config(cfg).get_heads()
        self.assertEqual(len(heads), 1, heads)

        mig_db = create_engine(f"sqlite:///{(TMP / 'mig0014.db').as_posix()}")
        try:
            with mig_db.begin() as conn:
                cfg.attributes["connection"] = conn
                command.upgrade(cfg, "head")

            insp = inspect(mig_db)
            self.assertTrue(insp.has_table("shortage_requests"))
            self.assertIn("egs_tax_code", {c["name"] for c in insp.get_columns("medicines")})
            sale_cols = {c["name"] for c in insp.get_columns("sales")}
            self.assertTrue({"eta_uuid", "eta_status"} <= sale_cols)
            self.assertIn("ix_sales_eta_uuid", {i["name"] for i in insp.get_indexes("sales")})

            with mig_db.connect() as conn:
                mc = MigrationContext.configure(conn, opts={"compare_type": True})
                self.assertEqual(compare_metadata(mc, Base.metadata), [])

            with mig_db.begin() as conn:
                cfg.attributes["connection"] = conn
                command.downgrade(cfg, "0013_high_load_indexes")
            insp2 = inspect(mig_db)
            self.assertFalse(insp2.has_table("shortage_requests"))
            self.assertNotIn("egs_tax_code", {c["name"] for c in insp2.get_columns("medicines")})
            self.assertNotIn("eta_uuid", {c["name"] for c in insp2.get_columns("sales")})

            with mig_db.begin() as conn:
                cfg.attributes["connection"] = conn
                command.upgrade(cfg, "head")
            with mig_db.connect() as conn:
                mc2 = MigrationContext.configure(conn, opts={"compare_type": True})
                self.assertEqual(compare_metadata(mc2, Base.metadata), [])
        finally:
            mig_db.dispose()

    def test_safe_sqlite_migrations_idempotent(self):
        run_closing_migration(engine)
        run_closing_migration(engine)
        insp = inspect(engine)
        self.assertIn("egs_tax_code", {c["name"] for c in insp.get_columns("medicines")})
        self.assertIn("eta_uuid", {c["name"] for c in insp.get_columns("sales")})
        self.assertIn("eta_status", {c["name"] for c in insp.get_columns("sales")})
        self.assertIn("ix_sales_eta_uuid", {i["name"] for i in insp.get_indexes("sales")})

    # ------------------------------------------------------------------
    # 2. Shortage Radar & branch isolation + RBAC
    # ------------------------------------------------------------------
    def test_shortage_rbac_crud_top_demanded_and_branch_isolation(self):
        # Delivery is strictly denied
        self.assertEqual(self.call("delivery", "GET", "/api/shortages").status_code, 403)
        self.assertEqual(
            self.call("delivery", "POST", "/api/shortages", {"item_name": "Test"}).status_code,
            403,
        )
        self.assertEqual(self.call("delivery", "GET", "/api/shortages/refills-due").status_code, 403)

        # Validation
        self.assertEqual(self.call("assistant", "POST", "/api/shortages", {"item_name": "   "}).status_code, 400)
        self.assertEqual(
            self.call("assistant", "POST", "/api/shortages", {"item_name": "Panadol", "requested_qty": 0}).status_code,
            422,
        )

        # Create shortages in branch 1 (case variations for top_demanded aggregation)
        r1 = self.call(
            "assistant",
            "POST",
            "/api/shortages",
            {
                "item_name": "Ozempic 1mg",
                "customer_name": "محمد علي",
                "customer_phone": "0100-123-4567",
                "requested_qty": 2,
                "notes": "Urgent",
            },
        )
        self.assertEqual(r1.status_code, 200, r1.text)
        s1 = r1.json()
        self.assertEqual(s1["branch_id"], self.branch_main_id)
        self.assertEqual(s1["status"], "open")
        self.assertTrue(s1["whatsapp_url"].startswith("https://wa.me/201001234567?text="))

        # Auto-fill item_name from medicine_id
        r_med = self.call(
            "pharmacist",
            "POST",
            "/api/shortages",
            {"medicine_id": self.med_id, "requested_qty": 1},
        )
        self.assertEqual(r_med.status_code, 200, r_med.text)
        self.assertEqual(r_med.json()["item_name"], self.med_name)

        # Second open request for ozempic (lowercase) to test top_demanded normalization
        r2 = self.call(
            "pharmacist",
            "POST",
            "/api/shortages",
            {"item_name": "  ozempic 1mg ", "requested_qty": 3},
        )
        self.assertEqual(r2.status_code, 200, r2.text)

        # Branch 2 pharmacist cannot see branch 1 shortages or create/patch in branch 1
        self.assertEqual(
            self.call(
                "pharma_b2",
                "POST",
                "/api/shortages",
                {"item_name": "Cross", "branch_id": self.branch_main_id},
            ).status_code,
            403,
        )
        self.assertEqual(
            self.call(
                "pharma_b2",
                "GET",
                f"/api/shortages?branch_id={self.branch_main_id}",
            ).status_code,
            403,
        )
        self.assertEqual(
            self.call(
                "pharma_b2",
                "PATCH",
                f"/api/shortages/{s1['id']}",
                {"status": "ordered"},
            ).status_code,
            403,
        )
        b2_list = self.call("pharma_b2", "GET", "/api/shortages").json()
        self.assertFalse(any(x["id"] == s1["id"] for x in b2_list["items"]))

        # Admin sees branch 1 shortages + top_demanded aggregation
        lst = self.call("admin", "GET", f"/api/shortages?branch_id={self.branch_main_id}&search=Ozempic").json()
        self.assertEqual(lst["total"], 2)
        top_names = {t["normalized_name"]: t for t in lst["top_demanded"]}
        self.assertIn("ozempic 1mg", top_names)
        self.assertEqual(top_names["ozempic 1mg"]["request_count"], 2)
        self.assertEqual(top_names["ozempic 1mg"]["total_qty"], 5)

        # Invalid status update rejected
        self.assertEqual(
            self.call("pharmacist", "PATCH", f"/api/shortages/{s1['id']}", {"status": "bogus"}).status_code,
            400,
        )

        # Mark fulfilled -> sets fulfilled_at & audits
        rf = self.call("pharmacist", "PATCH", f"/api/shortages/{s1['id']}", {"status": "fulfilled"})
        self.assertEqual(rf.status_code, 200, rf.text)
        self.assertEqual(rf.json()["status"], "fulfilled")
        self.assertIsNotNone(rf.json()["fulfilled_at"])

        db = SessionLocal()
        try:
            audit_rows = db.query(AuditLog).filter(AuditLog.action.in_(["SHORTAGE_LOGGED", "SHORTAGE_UPDATED"])).all()
            self.assertGreaterEqual(len(audit_rows), 2)
        finally:
            db.close()

    # ------------------------------------------------------------------
    # 3. Chronic Refill Radar & WhatsApp normalization
    # ------------------------------------------------------------------
    def test_fulfilled_at_follows_the_status(self):
        """D47: cancelling a fulfilled request kept its fulfilled_at, and saving 'fulfilled' again moved the time."""
        r = self.call("assistant", "POST", "/api/shortages", {"item_name": "D47 item", "requested_qty": 1})
        self.assertEqual(r.status_code, 200, r.text)
        sid = r.json()["id"]
        first = self.call("pharmacist", "PATCH", f"/api/shortages/{sid}", {"status": "fulfilled"}).json()["fulfilled_at"]
        self.assertTrue(first)
        again = self.call("pharmacist", "PATCH", f"/api/shortages/{sid}", {"status": "fulfilled", "notes": "x"}).json()["fulfilled_at"]
        self.assertEqual(again, first)
        cancelled = self.call("pharmacist", "PATCH", f"/api/shortages/{sid}", {"status": "cancelled"}).json()
        self.assertEqual(cancelled["status"], "cancelled")
        self.assertIsNone(cancelled["fulfilled_at"])

    def test_whatsapp_url_normalization(self):
        self.assertTrue(shortage_service.whatsapp_url("01001234567", "hi").startswith("https://wa.me/201001234567?text="))
        self.assertTrue(shortage_service.whatsapp_url("+20 111-222-3333", "hi").startswith("https://wa.me/201112223333?text="))
        self.assertTrue(shortage_service.whatsapp_url("00201234567890", "hi").startswith("https://wa.me/201234567890?text="))
        self.assertTrue(shortage_service.whatsapp_url("٠١٥٥٩٨٧٦٥٤٣", "hi").startswith("https://wa.me/201559876543?text="))
        self.assertEqual(shortage_service.whatsapp_url("", "hi"), "")
        self.assertEqual(shortage_service.whatsapp_url("no-digits", "hi"), "")

    def test_refill_radar_due_calculation_and_branch_sale_scoping(self):
        today = clock.today()
        db = SessionLocal()
        try:
            c_overdue = Customer(
                name_en="Overdue Patient",
                name_ar="مريض متأخر",
                phone="01099000101",
                chronic_conditions="Hypertension",
                next_refill_date=today - timedelta(days=4),
                is_active=True,
            )
            c_upcoming = Customer(
                name_en="Upcoming Patient",
                name_ar="مريض قريب",
                phone="01122000102",
                chronic_conditions="Diabetes",
                next_refill_date=today + timedelta(days=3),
                is_active=True,
            )
            c_far = Customer(
                name_en="Far Patient",
                name_ar="مريض بعيد",
                phone="01233000103",
                next_refill_date=today + timedelta(days=20),
                is_active=True,
            )
            db.add_all([c_overdue, c_upcoming, c_far])
            db.flush()

            admin_user = db.query(User).filter(User.username == "admin").first()
            med = db.query(Medicine).filter(Medicine.id == self.med_id).first()
            s_b1 = Sale(
                invoice_number="INV-REFILL-B1",
                branch_id=self.branch_main_id,
                customer_id=c_overdue.id,
                cashier_id=admin_user.id,
                subtotal=50.0,
                total_amount=50.0,
                amount_paid=50.0,
                status="completed",
            )
            db.add(s_b1)
            db.flush()
            db.add(
                SaleItem(
                    sale_id=s_b1.id,
                    medicine_id=med.id,
                    medicine_name_en=med.name_en,
                    medicine_name_ar=med.name_ar,
                    quantity=1,
                    unit="box",
                    unit_price=50.0,
                    line_total=50.0,
                )
            )
            db.commit()
            overdue_id = c_overdue.id
            upcoming_id = c_upcoming.id
            far_id = c_far.id
        finally:
            db.close()

        res = self.call("pharmacist", "GET", "/api/shortages/refills-due?days=7").json()
        by_id = {r["customer_id"]: r for r in res["items"]}
        self.assertIn(overdue_id, by_id)
        self.assertIn(upcoming_id, by_id)
        self.assertNotIn(far_id, by_id)

        ov = by_id[overdue_id]
        self.assertEqual(ov["days_overdue"], 4)
        self.assertTrue(ov["is_overdue"])
        self.assertTrue(ov["whatsapp_url"].startswith("https://wa.me/201099000101?text="))
        self.assertEqual(len(ov["last_medicines"]), 1)
        self.assertEqual(ov["chronic_conditions"], "Hypertension")

        up = by_id[upcoming_id]
        self.assertEqual(up["days_overdue"], 0)
        self.assertEqual(up["days_until_due"], 3)
        self.assertFalse(up["is_overdue"])

        # Branch 2 pharmacist must NOT receive branch 1 sale items for that customer
        b2_res = self.call("pharma_b2", "GET", "/api/shortages/refills-due?days=7").json()
        b2_ov = {r["customer_id"]: r for r in b2_res["items"]}[overdue_id]
        self.assertEqual(b2_ov["last_medicines"], [])

        # Assistant does not see chronic_conditions
        asst_res = self.call("assistant", "GET", "/api/shortages/refills-due?days=7").json()
        asst_ov = {r["customer_id"]: r for r in asst_res["items"]}[overdue_id]
        self.assertEqual(asst_ov["chronic_conditions"], "")

    # ------------------------------------------------------------------
    # 4. ETA e-receipt preview
    # ------------------------------------------------------------------
    def test_einvoice_endpoints_rbac_branch_scope_and_payload(self):
        # Delivery cannot access einvoice endpoints at all.
        self.assertEqual(self.call("delivery", "GET", "/api/einvoice/status").status_code, 403)
        self.assertEqual(
            self.call("delivery", "GET", f"/api/einvoice/sales/{self.sale_b1_id}/payload").status_code, 403
        )
        # The assistant may read the slip payload, and that is deliberate: a cashier is stored as "assistant"
        # (permissions.MERGED_ROLES), so refusing this role refused the till the QR and the UUID it has to print
        # (#1773). The queue and the status above stay with the owner. Widening named here, not slipped in.
        self.assertEqual(self.call("assistant", "GET", "/api/einvoice/status").status_code, 403)
        self.assertEqual(
            self.call("assistant", "GET", f"/api/einvoice/sales/{self.sale_b1_id}/payload").status_code, 200
        )

        # Pharmacist can read status for own branch; blocked from other branch
        st = self.call("pharmacist", "GET", "/api/einvoice/status")
        self.assertEqual(st.status_code, 200, st.text)
        body = st.json()
        self.assertFalse(body["configured"])
        self.assertTrue(body["tax_id_set"])
        self.assertIn("PHARMACORE_ETA_CLIENT_ID", body["missing"])
        self.assertGreaterEqual(body["counts"]["pending_config"], 1)
        self.assertEqual(body["counts"]["queued"], 0)

        self.assertEqual(
            self.call("pharmacist", "GET", f"/api/einvoice/status?branch_id={self.branch_two_id}").status_code,
            403,
        )
        self.assertEqual(
            self.call("pharmacist", "GET", f"/api/einvoice/sales/{self.sale_b2_id}/payload").status_code,
            403,
        )

        # Without ETA settings the preview says what is missing instead of inventing values
        pr = self.call("pharmacist", "GET", f"/api/einvoice/sales/{self.sale_b1_id}/payload")
        self.assertEqual(pr.status_code, 200, pr.text)
        pdata = pr.json()
        self.assertEqual(pdata["sale_id"], self.sale_b1_id)
        self.assertEqual(pdata["invoice_number"], "INV-TEST-0001")
        self.assertFalse(pdata["ready"])
        self.assertTrue(any("eta_pos_serial" in p for p in pdata["problems"]))
        self.assertIsNone(pdata["payload"])

        # Sending is switched on here on purpose (#1780). Without it the preview has to answer "switched off" and
        # carry no UUID and no QR at all: a shop that is not sending never printed an e-receipt, and a test that
        # pinned a QR on that paper was pinning the defect.
        eta_settings = {
            "eta_enabled": "true",
            "eta_pos_serial": "POS-TEST-1",
            "eta_branch_code": "0",
            "eta_branch_governorate": "Ismailia",
            "eta_branch_region_city": "Ismailia",
            "eta_branch_street": "Main street",
            "eta_branch_building": "12",
        }
        os.environ.setdefault("PHARMACORE_ETA_CLIENT_ID", "cid-test")
        os.environ.setdefault("PHARMACORE_ETA_CLIENT_SECRET", "secret-test")
        os.environ.setdefault("PHARMACORE_ETA_PRESHARED_KEY", "psk-test")
        db = SessionLocal()
        try:
            for k, v in eta_settings.items():
                db.merge(SystemSetting(key=k, value=v))
            db.commit()
        finally:
            db.close()
        try:
            pr = self.call("pharmacist", "GET", f"/api/einvoice/sales/{self.sale_b1_id}/payload")
            pdata = pr.json()
            self.assertTrue(pdata["ready"], pdata)
            self.assertEqual(pdata["problems"], [])
            eta = pdata["payload"]
            self.assertEqual(len(eta["header"]["uuid"]), 64)
            # Nothing is in the outbox for this sale, so the screen hands the till no UUID and no QR to print: the
            # paper says "not submitted" instead of carrying a code the tax authority never received (#1772, #1780).
            self.assertEqual(pdata["state"], "pending")
            self.assertEqual(pdata["eta_uuid"], "")
            self.assertEqual(pdata["qr_tlv"], "")
            self.assertEqual(pdata["qr_content"], "")
            self.assertEqual(eta["documentType"], {"receiptType": "SR", "typeVersion": "1.2"})
            self.assertEqual(eta["itemData"][0]["itemType"], "EGS")
            self.assertEqual(eta["itemData"][0]["itemCode"], "EG-100001-0001")
            self.assertEqual(eta["totalAmount"], 114.0)
            self.assertEqual(eta["netAmount"], 100.0)
            self.assertEqual(eta["taxTotals"], [{"taxType": "T1", "amount": 14.0}])

            db = SessionLocal()
            try:
                sale = db.query(Sale).filter(Sale.id == self.sale_b1_id).first()
                settings = {r.key: r.value for r in db.query(SystemSetting).all()}
                direct = build_sale_receipt(sale, load_config(settings, sale.branch), settings, previous_uuid="")
                self.assertEqual(direct["header"]["uuid"], eta["header"]["uuid"])
            finally:
                db.close()
        finally:
            db = SessionLocal()
            try:
                db.query(SystemSetting).filter(SystemSetting.key.in_(list(eta_settings))).delete(synchronize_session=False)
                db.commit()
            finally:
                db.close()


if __name__ == "__main__":
    unittest.main()
