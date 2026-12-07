"""What a return without an invoice pays, and how much of a line is left, survive a restart (#2223).

The allowance and the price both live in rows, not in the process: `SaleReturnItem.sale_item_id` says which invoice
line a return came off, and `SaleReturnItem.amount` says what that line paid. A second return has to read those rows
again and consume the next line oldest first - after the till has been closed and opened, after the machine restarted.

So the second return here is made by a **fresh interpreter** on the same database: nothing of the first process is
left but the rows. Hand arithmetic, one taxable box, net 100.00 at a 14% shop rate, so the customer's price is 114.00:

  * one box sold at full price: 114.00 came in;
  * one box sold with a 10.00 discount: 90.00 net plus tax, 102.60 came in;
  * the first return, in this process, pays 114.00;
  * the second return, after the restart, pays 102.60 - never the catalogue's 114.00 again;
  * the drawer is back where it started, and a third box has nothing left to come off.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_retrestart_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rr.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

import app.models  # noqa: E402,F401  every table has to exist before the child process reads them
from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

BACKEND = Path(__file__).resolve().parent.parent

# A whole till, in its own process: it logs in, makes the return, and prints what it got back.
CHILD = r'''
import json, os, sys
from datetime import datetime
sys.path.insert(0, os.environ["PHARMACORE_BACKEND"])
import app.core.clock as clock  # the child runs on the same frozen business clock the suite runs on
_frozen = datetime.fromisoformat(os.environ["PHARMACORE_FROZEN_NOW"])
clock.now = lambda: _frozen
clock.today = lambda: _frozen.date()
from fastapi.testclient import TestClient
from app.main import app

c = TestClient(app)
login = c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
headers = {"Authorization": "Bearer " + login.json()["access_token"]}
r = c.post("/api/returns", headers=headers,
           json={"items": [{"medicine_id": int(os.environ["PHARMACORE_MED_ID"]), "quantity": 1}],
                 "refund_method": "cash", "reason": "returned after the restart"})
sh = c.get("/api/shifts/current?branch_id=1", headers=headers).json()
print("RESULT" + json.dumps({"status": r.status_code, "body": r.json() if r.status_code == 200 else r.text,
                             "shift": sh["shift"]["id"], "cash": sh["shift"]["figures"]["expected_cash"]}))
'''


class StandaloneReturnSurvivesARestart(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = Medicine(name_en="RESTART-ITEM", name_ar="صنف", barcode="RESTART-01", purchase_price=40,
                           selling_price=100, min_stock=0, egs_tax_code="EG-200002-02")
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="RESTART-B1", quantity=500,
                                 loose_units=0, initial_quantity=500, purchase_price=40,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = "14"
            else:
                db.add(SystemSetting(key="tax_rate", value="14"))
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 1000})
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _sell(self, discount: float) -> float:
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100000, "discount_amount": discount,
            "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        return float(body.get("sale", body)["total_amount"])

    def _return_here(self):
        return self.c.post("/api/returns", headers=self.h,
                           json={"items": [{"medicine_id": self.med_id, "quantity": 1}],
                                 "refund_method": "cash", "reason": "returned without the invoice"})

    def _return_after_a_restart(self):
        # the child has to open the very database this process wrote, whatever conftest pointed the engine at
        env = {**os.environ, "DATABASE_URL": str(engine.url), "PHARMACORE_FROZEN_NOW": clock.now().isoformat(),
               "PHARMACORE_BACKEND": str(BACKEND), "PHARMACORE_MED_ID": str(self.med_id)}
        run = subprocess.run([sys.executable, "-c", CHILD], cwd=BACKEND, env=env, capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr[-800:])
        line = next((ln for ln in run.stdout.splitlines() if ln.startswith("RESULT")), None)
        self.assertIsNotNone(line, run.stdout[-800:])
        return json.loads(line[len("RESULT"):])

    def _cash(self) -> float:
        figures = self.c.get("/api/shifts/current?branch_id=1", headers=self.h).json()["shift"]["figures"]
        return float(figures["expected_cash"])

    def test_the_allowance_and_the_price_survive_a_restart(self):
        full = self._sell(0.0)
        discounted = self._sell(10.00)
        self.assertAlmostEqual(full, 114.0, places=2, msg="net 100.00 plus 14% tax")
        self.assertAlmostEqual(discounted, 102.60, places=2,
                               msg="the discount comes off the net: 90.00 plus 14% tax")

        first = self._return_here()
        self.assertEqual(first.status_code, 200, first.text)
        self.assertAlmostEqual(float(first.json()["refund_amount"]), 114.0, places=2,
                               msg="the oldest line paid 114.00, so 114.00 goes back")

        # the till restarts: only the rows are left
        second = self._return_after_a_restart()
        self.assertEqual(second["status"], 200, second["body"])
        self.assertAlmostEqual(float(second["body"]["refund_amount"]), 102.60, places=2,
                               msg="the line that is left paid 102.60, not the catalogue's 114.00")

        self.assertAlmostEqual(self._cash(), 1000.0, places=2,
                               msg="114.00 + 102.60 came in and the same went back: the drawer is where it started")

        # and nothing is left to come off: the allowance was read from the rows, not remembered
        third = self._return_after_a_restart()
        self.assertIn(third["status"], (400, 409), third["body"])
        self.assertAlmostEqual(self._cash(), 1000.0, places=2, msg="a refused return moves no money")


if __name__ == "__main__":
    unittest.main()
