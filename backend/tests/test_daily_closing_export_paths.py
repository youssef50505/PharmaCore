"""The exported day sheet has to name every cash path the closing counts, and end with the day's cash total. Otherwise
the owner exports the closing, adds up the lines, and does not reach the figure the app reports for the day."""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_closing_export_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'e.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos.shift_read_model import shift_figures  # noqa: E402
from app.modules.pos.api.daily_closing import closing_export_rows  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class DailyClosingExportPathsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            cls.med_id = db.query(Medicine).filter(Medicine.requires_prescription == False, Medicine.controlled_class == "").first().id  # noqa: E712
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def closing(self):
        r = self.c.get("/api/finance/daily-closing", headers=self.admin, params={"day": clock.today().isoformat()})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_the_closing_names_cash_debt_collected_and_driver_remittances(self):
        before = self.closing()["reconciliation"]
        shift = self.c.post("/api/shifts/open", headers=self.admin, json={"branch_id": 1, "opening_cash": 0}).json()
        cu = self.c.post("/api/customers", headers=self.admin,
                         json={"name_en": "Payer", "phone": "01200150001", "address": "12 Nile Street"}).json()
        r = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "customer_id": cu["id"], "payment_method": "credit", "amount_paid": 0,
            "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        debt = Decimal(str(r.json()["total_amount"]))
        pay = self.c.post(f"/api/customers/{cu['id']}/payments", headers=self.admin,
                          json={"branch_id": 1, "amount": float(debt), "method": "cash"})
        self.assertEqual(pay.status_code, 200, pay.text)

        after = self.closing()["reconciliation"]
        self.assertIn("cash_debt_collections", after, "the closing does not name cash collected on customer debt")
        self.assertIn("cash_delivery_remittances", after, "the closing does not name cash drivers handed over")
        self.assertEqual(Decimal(str(after["cash_debt_collections"])) - Decimal(str(before.get("cash_debt_collections", 0))), debt)
        db = SessionLocal()
        try:
            expected = shift_figures(db, db.get(Shift, shift["id"]))["expected_cash"]
        finally:
            db.close()
        self.assertEqual(self.c.post(f"/api/shifts/{shift['id']}/close", headers=self.admin,
                                     json={"counted_cash": expected,
                                           "close_reason": "the owner counted the till"}).status_code, 200)

    def test_the_exported_sheet_lists_those_paths_and_the_day_s_cash_total(self):
        d = {
            "day": "2026-12-04", "sales": {"invoices": 2, "gross": 200.0, "by_method": [{"method": "cash", "amount": 200.0}]},
            "returns": {"count": 0, "total": 0.0, "cash": 0.0, "by_method": []},
            "expenses": {"count": 0, "total": 0.0, "cash": 0.0, "supplier_payments_total": 0.0, "supplier_payments_cash": 0.0},
            "debt_collections": {"count": 1, "total": 68.0, "cash": 68.0},
            "claim_settlements": {"count": 1, "total": 28.0, "cash_into_drawer": 28.0},
            "net_sales": 200.0, "shifts": [],
            "reconciliation": {"closed_shifts": 0, "open_shifts": 0, "expected_cash": 0.0, "counted_cash": 0.0, "variance": 0.0,
                               "net_cash_recorded": 336.0, "cash_sales_outside_shifts": 0.0, "cash_expenses_outside_shifts": 0.0,
                               "claim_settlements_cash": 28.0, "cash_debt_collections": 68.0, "cash_delivery_remittances": 40.0,
                               "corrections": {"count": 0, "net_adjustment": 0.0}, "unexplained_variance": 0.0,
                               "balanced": True},
        }
        rows = closing_export_rows(d, False)
        by_label = {row[0]: row[1] for row in rows}
        self.assertEqual(by_label.get("Cash debt collected"), "68.00")
        self.assertEqual(by_label.get("Cash delivery remittances"), "40.00")
        self.assertEqual(by_label.get("Company cash paid into a drawer"), "28.00")
        self.assertEqual(by_label.get("Cash recorded for the day"), "336.00")
        # the drawer corrections a closer recorded explain the variance and are named on the sheet too
        self.assertEqual(by_label.get("Drawer corrections recorded"), "0.00")
