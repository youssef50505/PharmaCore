"""A drawer that closes after midnight is explained on both day sheets.

The drawer row stays on its opening day so a shift crossing midnight is not counted twice, which is right. What was
missing is the line that says so: the opening day showed an Expected larger than its own sales block, and the closing
day showed cash sales with no drawer row and "Cash sales outside any shift" at 0.00, so neither sheet could be
reconciled on its own (#1709). Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_midnight_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'mid.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos.daily_closing_service import build_closing, closing_export_rows  # noqa: E402


class DaySheetAcrossMidnightTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="MID-A", name_ar="MID-A", barcode="MID-A", purchase_price=40,
                           selling_price=68.4, min_stock=0, strips_per_box=1, tablets_per_strip=1)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="MID-B", quantity=50,
                                 purchase_price=40, selling_price=68.4,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        cls.today = clock.today()
        cls.yesterday = cls.today - timedelta(days=1)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        db = SessionLocal()
        try:
            for shift in db.query(Shift).filter(Shift.status == "open").all():
                self.c.post(f"/api/shifts/{shift.id}/close", headers=self.h,
                            json={"counted_cash": 0, "difference_reason": "cleanup", "notes": "",
                                  "close_reason": "cleanup between cases"})
        finally:
            db.close()

    def _open_last_night(self):
        reg = self.c.post("/api/registers", headers=self.h, json={"branch_id": 1, "name": "Midnight"}).json()["id"]
        r = self.c.post("/api/shifts/open", headers=self.h,
                        json={"branch_id": 1, "opening_cash": 500, "register_id": reg})
        self.assertEqual(r.status_code, 200, r.text)
        shift_id = r.json()["id"]
        db = SessionLocal()
        try:  # a till left open just before midnight
            row = db.query(Shift).filter(Shift.id == shift_id).one()
            row.opened_at = datetime.combine(self.yesterday, datetime.min.time()) + timedelta(hours=23, minutes=50)
            db.commit()
        finally:
            db.close()
        return shift_id

    def _sell_today(self):
        r = self.c.post("/api/sales", headers=self.h,
                        json={"branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
                              "items": [{"medicine_id": self.med_id, "unit": "box", "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_each_sheet_names_the_cash_the_drawer_carries_across_midnight(self):
        shift_id = self._open_last_night()
        sale = self._sell_today()  # 68.40 cash, after midnight, inside the drawer opened last night
        closed = self.c.post(f"/api/shifts/{shift_id}/close", headers=self.h,
                            json={"counted_cash": 560, "difference_reason": "8.40 short", "notes": ""})
        self.assertEqual(closed.status_code, 200, closed.text)
        db = SessionLocal()
        try:
            last_night = build_closing(db, self.yesterday, None)
            today = build_closing(db, self.today, None)
            night_rows = closing_export_rows(last_night, ar=False)
            today_rows = closing_export_rows(today, ar=False)
        finally:
            db.close()
        # the drawer row is on its opening day, and that day says the cash it carries came after midnight
        self.assertEqual(last_night["reconciliation"]["expected_cash"], 568.4)  # 500.00 float + 68.40 taken today
        self.assertEqual(last_night["reconciliation"]["drawer_cash_after_day_end"], 68.4)
        self.assertTrue(any("after midnight" in row[0] and "68.40" in row[1] for row in night_rows),
                        "the opening day's sheet says where its drawer figure comes from")
        # today has the sale, no drawer row of its own, and names the drawer it was counted in
        # (the demo seed's own sales sit outside every shift; this line is about the drawer, not about them)
        self.assertEqual(today["reconciliation"]["cash_sales_in_prior_day_drawers"], 68.4)
        self.assertTrue(any("earlier day" in row[0] and "68.40" in row[1] for row in today_rows),
                        "today's sheet says which drawer counted its cash")
