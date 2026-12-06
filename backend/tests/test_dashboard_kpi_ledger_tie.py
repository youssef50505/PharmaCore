"""The owner's three money screens and the ledger must say the same thing about the same day. A cash sale of 90.00,
a card sale of 60.00 and a return of one unit (30.00) are made; the owner KPI, the dashboard card, the month's profit
and loss and the trial balance each move by exactly the hand-computed amounts. Deltas, because the demo data already
has sales today. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_kpi_tie_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'kt.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from datetime import timedelta  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class KpiLedgerTie(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            m = Medicine(name_en="Tie", name_ar="ت", barcode="TIE1", purchase_price=10, selling_price=30, min_stock=0,
                         strips_per_box=1, tablets_per_strip=1)
            db.add(m)
            db.flush()
            db.add(MedicineBatch(medicine_id=m.id, branch_id=1, batch_number="T-1", quantity=100, purchase_price=10,
                                 expiry_date=clock.today() + timedelta(days=400)))
            db.commit()
            cls.med = m.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def get(self, url):
        r = self.c.get(url, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def post(self, url, body):
        r = self.c.post(url, headers=self.h, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def figures(self):
        day = clock.today().isoformat()
        kpi = self.get("/api/kpi/owner")
        dash = self.get("/api/dashboard/summary?period=daily")["kpis"]
        pl = self.get(f"/api/reports/profit-loss?month={day[:7]}")
        tb = {a["code"]: a["balance"] for a in self.get(f"/api/ledger/trial-balance?date_from={day}&date_to={day}")["accounts"]}
        cogs = tb.get("5000", 0.0)
        return {
            "kpi_revenue": kpi["today"]["revenue"], "kpi_cash": kpi["payment_split"]["cash"], "kpi_card": kpi["payment_split"]["card"],
            "dash_revenue": dash["total_sales_today"], "dash_profit": dash["total_profit_today"],
            "pl_revenue": pl["revenue"], "pl_gross": pl["gross_profit"],
            "tb_revenue": round(-(tb.get("4000", 0.0) + tb.get("4900", 0.0)), 2),
            "tb_gross": round(-(tb.get("4000", 0.0) + tb.get("4900", 0.0)) - cogs, 2),
        }

    def test_one_day_of_sales_and_a_return_move_every_screen_and_the_ledger_by_the_same_hand_computed_amounts(self):
        self.post("/api/shifts/open", {"branch_id": 1, "opening_cash": 100})
        before = self.figures()
        cash = self.post("/api/sales", {"branch_id": 1, "payment_method": "cash", "amount_paid": 1000, "items": [{"medicine_id": self.med, "quantity": 3}]})
        # the card leg pays its bill exactly: a card payment cannot be above the bill (#1486), and this sale is 60.00
        self.post("/api/sales", {"branch_id": 1, "payment_method": "card", "amount_paid": 60, "items": [{"medicine_id": self.med, "quantity": 2}]})
        self.post(f"/api/sales/{cash['id']}/returns", {"items": [{"sale_item_id": cash["items"][0]["id"], "quantity": 1}], "refund_method": "cash"})
        after = self.figures()
        delta = {k: round(after[k] - before[k], 2) for k in after}
        # sales 90.00 + 60.00 less the 30.00 returned = 120.00; five units out, one back, at cost 10.00: gross 120.00 - 40.00 = 80.00
        self.assertEqual(delta, {
            "kpi_revenue": 120.0, "kpi_cash": 60.0, "kpi_card": 60.0,    # cash 90.00 less the 30.00 handed back; card 60.00
            "dash_revenue": 120.0, "dash_profit": 80.0,
            "pl_revenue": 120.0, "pl_gross": 80.0,
            "tb_revenue": 120.0, "tb_gross": 80.0,
        })


if __name__ == "__main__":
    unittest.main()
