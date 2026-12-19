"""A brand-new pharmacy's first day, in production mode: no demo data, an empty catalogue.

Nothing here uses PHARMACORE_DEMO_DATA. The database starts empty, the owner is created by the first-run wizard,
the catalogue is empty until someone adds a medicine, and the first sale is rung, receipted, closed into the shift
and read back on the day sheet. If a sales write path quietly needs the demo seed, this test is where it shows.
main agent decision 16:29 (production-mode review, sales area).
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_prod_firstday_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'firstday.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "0"
os.environ.pop("PHARMACORE_ADMIN_PASSWORD", None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.auth.setup_token import TOKEN_HEADER, ensure_setup_token  # the one-time setup code (#1975)
from app.models import Branch, Medicine, MedicineBatch, User  # noqa: E402


class ProductionFirstDaySales(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_a_new_pharmacy_can_ring_and_close_its_first_sale_without_demo_data(self):
        # 1. a fresh production database has no branch and no user: the wizard is the only way in
        state = self.c.get("/api/setup/state").json()
        self.assertTrue(state["needs_setup"], state)
        with SessionLocal() as db:
            self.assertEqual(db.query(Branch).count(), 0)
            self.assertEqual(db.query(User).count(), 0)

        r = self.c.post("/api/setup/bootstrap", json={
            "pharmacy_name_ar": "صيدلية النور", "pharmacy_name_en": "Al Nour Pharmacy",
            "branch_name_ar": "الفرع الرئيسي", "branch_name_en": "Main Branch",
            "owner_username": "owner", "owner_full_name_ar": "يوسف حسن", "owner_full_name_en": "Youssef Hassan",
            "owner_password": "a-strong-owner-pass-1", "currency": "EGP", "currency_symbol_ar": "ج.م",
            "tax_rate": "0", "working_hours": "09:00 - 23:00",
        }, headers={TOKEN_HEADER: ensure_setup_token() or ""})
        self.assertEqual(r.status_code, 200, r.text)
        with SessionLocal() as db:
            branch_id = db.query(Branch).filter(Branch.is_main == True).one().id  # noqa: E712

        login = self.c.post("/api/auth/login", json={"username": "owner", "password": "a-strong-owner-pass-1"})
        self.assertEqual(login.status_code, 200, login.text)
        h = {"Authorization": f"Bearer {login.json()['access_token']}"}

        # 2. an empty catalogue is an empty search, not an error and not a stack trace
        found = self.c.get("/api/medicines", headers=h, params={"search": "panadol", "branch_id": branch_id})
        self.assertEqual(found.status_code, 200, found.text)
        body = found.json()
        rows = body["items"] if isinstance(body, dict) and "items" in body else body
        self.assertEqual(len(rows), 0, rows)

        # 3. the drawer opens on an empty shop
        opened = self.c.post("/api/shifts/open", headers=h, json={"branch_id": branch_id, "opening_cash": 200})
        self.assertEqual(opened.status_code, 200, opened.text)

        # 4. the first medicine arrives (stock row as the receiving screen writes it) and sells
        with SessionLocal() as db:
            med = Medicine(name_en="Panadol Extra", name_ar="بانادول إكسترا", barcode="FIRST-DAY-1",
                           strips_per_box=3, tablets_per_strip=10, purchase_price=20, selling_price=30)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=branch_id, batch_number="FD-1", quantity=2,
                                 loose_units=0, purchase_price=20, selling_price=30,
                                 expiry_date=clock.today() + timedelta(days=365)))
            db.commit()
            med_id = med.id

        price = self.c.get("/api/sales/line-price", headers=h,
                           params={"medicine_id": med_id, "branch_id": branch_id, "quantity": 1, "unit": "box"})
        self.assertEqual(price.status_code, 200, price.text)
        self.assertEqual(price.json()["unit_price"], 30.0)

        sale = self.c.post("/api/sales", headers=h, json={
            "branch_id": branch_id, "payment_method": "cash", "amount_paid": 50,
            "items": [{"medicine_id": med_id, "quantity": 1, "unit": "box"}]})
        self.assertEqual(sale.status_code, 200, sale.text)
        sale_id = sale.json()["id"]
        self.assertEqual(sale.json()["total_amount"], 30.0)

        # 5. the receipt prints and the sale reads back in the day's list
        receipt = self.c.get(f"/api/sales/{sale_id}/receipt/pdf", headers=h, params={"lang": "ar"})
        self.assertEqual(receipt.status_code, 200, receipt.text)
        self.assertTrue(receipt.content.startswith(b"%PDF"), receipt.content[:40])
        listed = self.c.get("/api/sales", headers=h, params={"branch_id": branch_id})
        self.assertEqual(listed.status_code, 200, listed.text)
        rows = listed.json()
        rows = rows["items"] if isinstance(rows, dict) and "items" in rows else rows
        mine = [r for r in rows if r.get("id") == sale_id]
        self.assertTrue(mine, rows)
        self.assertEqual(mine[0]["total_amount"], 30.0)

        # 6. closing the drawer ties: 200 opening + 30 cash = 230 expected, counted 230, no difference
        current = self.c.get("/api/shifts/current", headers=h, params={"branch_id": branch_id})
        self.assertEqual(current.status_code, 200, current.text)
        shift_id = current.json()["shift"]["id"]
        closed = self.c.post(f"/api/shifts/{shift_id}/close", headers=h, json={"counted_cash": 230})
        self.assertEqual(closed.status_code, 200, closed.text)

        # 7. the day sheet carries that sale and that drawer, on a database that never saw the demo seed
        day = clock.today().isoformat()
        sheet = self.c.get("/api/finance/daily-closing", headers=h, params={"branch_id": branch_id, "day": day})
        self.assertEqual(sheet.status_code, 200, sheet.text)
        payload = sheet.json()
        figures = payload["reconciliation"]
        self.assertEqual(figures["expected_cash"], 230.0, payload)   # 200 float + 30 cash sale
        self.assertEqual(figures["counted_cash"], 230.0, payload)
        self.assertEqual(figures["variance"], 0.0, payload)
        self.assertEqual(figures["net_cash_recorded"], 30.0, payload)  # the sale, not the float
        self.assertTrue(figures["balanced"], payload)
        self.assertEqual(payload["sales"]["gross"], 30.0, payload)


if __name__ == "__main__":
    unittest.main()
