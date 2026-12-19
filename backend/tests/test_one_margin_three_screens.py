"""One margin, three screens (#2196).

A box that costs 50.00 and sells for 100.00 net at 14% VAT makes 114.00 at the till, 100.00 of revenue and 50.00 of
profit - a 50.0% margin. The P&L printed 50.0 while the branch comparison and the daily export printed 43.9, because
those two divided the net profit by the gross sales (the tax sat inside the denominator). Same day, same invoice, two
margins. This file pins all three to the one definition: profit over the revenue it was made on, both net of VAT.

The branch is created here and sells nothing but this one box, so the two denominators (100.00 of revenue against
114.00 of sales) cannot be confused with each other.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_onemargin_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'm.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember, SystemSetting, User  # noqa: E402
from app.modules.analytics.report_export import ExportRequest, _daily_profit_sheet  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class OneMarginThreeScreens(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = Medicine(name_en="OM-BOX", name_ar="علبة", barcode="OM-BOX", purchase_price=50,
                           selling_price=100, min_stock=0, egs_tax_code="EG-200002-02")
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="OM-B", quantity=20, loose_units=0,
                                 initial_quantity=20, purchase_price=50,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = "14"   # stated here: the box below is the taxed one this file is about
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        login = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {login.json()['access_token']}"}
        cls.branch_id = 1
        opened = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0})
        assert opened.status_code == 200, opened.text
        sale = cls.c.post("/api/sales", headers=cls.h, json={
            "branch_id": cls.branch_id, "payment_method": "cash", "amount_paid": 114.0,
            "items": [{"medicine_id": cls.med_id, "quantity": 1}]})
        assert sale.status_code == 200, sale.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _today(self):
        return clock.today()

    def _month_start(self):
        return self._today().replace(day=1)

    def _branch_row(self):
        r = self.c.get(f"/api/reports/branch-comparison?date_from={self._month_start()}&date_to={self._today()}",
                       headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        rows = body["branches"] if isinstance(body, dict) and "branches" in body else body
        return next(x for x in rows if x["branch_id"] == self.branch_id)

    def _pl(self):
        month = self._today().isoformat()[:7]
        r = self.c.get(f"/api/reports/profit-loss?month={month}&branch_id={self.branch_id}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _export(self):
        db = SessionLocal()
        try:
            user = db.query(User).filter(User.username == "admin").one()
            req = ExportRequest(db=db, user=user, ar=False, branch_id=self.branch_id, month=None,
                                date_from=self._month_start(), date_to=self._today())
            return _daily_profit_sheet(req)
        finally:
            db.close()

    def test_the_three_screens_print_one_margin(self):
        """Same period, same branch, same money: the branch comparison, the P&L and the daily export agree."""
        branch = self._branch_row()
        pl = self._pl()
        sheet = self._export()

        export_profit = Decimal(str(sheet.rows[-1][3]).replace(",", ""))
        export_margin = float(str(sheet.rows[-1][4]).strip())

        self.assertAlmostEqual(float(branch["total_profit"]), float(export_profit), places=2,
                               msg=f"profit: branch {branch['total_profit']} vs export {export_profit}")
        self.assertAlmostEqual(float(pl["gross_profit"]), float(export_profit), places=2,
                               msg=f"profit: P&L {pl['gross_profit']} vs export {export_profit}")

        self.assertAlmostEqual(float(branch["margin_pct"]), export_margin, places=1,
                               msg=f"margin: branch {branch['margin_pct']} vs export {export_margin}")
        self.assertAlmostEqual(float(pl["gross_margin_pct"]), export_margin, places=1,
                               msg=f"margin: P&L {pl['gross_margin_pct']} vs export {export_margin}")

        # the definition itself, on the box this file sells: 50 of profit on 100 of revenue is 50.0, and the same
        # profit on the 114.00 the customer paid would be 43.9 - the number this change removes from the screens
        from app.modules.analytics.reports_figures import margin_pct
        self.assertAlmostEqual(50.0, margin_pct(50, 100), places=1)
        self.assertAlmostEqual(43.9, margin_pct(50, 114), places=1)
        self.assertAlmostEqual(float(pl["gross_margin_pct"]), margin_pct(pl["gross_profit"], pl["revenue"]), places=1)

    def test_a_branchs_share_is_still_its_part_of_total_sales(self):
        """`share_pct` is a share of sales, not a margin: it keeps dividing by the total, and it stays 100 for the
        only branch that sold anything in this window."""
        r = self.c.get(f"/api/reports/branch-comparison?date_from={self._month_start()}&date_to={self._today()}",
                       headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        rows = body["branches"] if isinstance(body, dict) and "branches" in body else body
        total = sum(Decimal(str(x["total_sales"])) for x in rows)
        for row in rows:
            self.assertAlmostEqual(float(row["share_pct"]),
                                   float(Decimal(str(row["total_sales"])) / total * 100) if total else 0.0,
                                   places=1, msg=f"share_pct is not a share of total sales: {row}")
        mine = next(x for x in rows if x["branch_id"] == self.branch_id)
        self.assertNotAlmostEqual(float(mine["share_pct"]), float(mine["margin_pct"]), places=1,
                                  msg="a share and a margin printed the same number, so one of them is wrong")


if __name__ == "__main__":
    unittest.main()
