"""Expirations page API flows: bucket edges, branch scope, roles, and the dispose / return actions. Isolated DB."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_exppage_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ep.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Expense, Medicine, MedicineBatch, StockMovement, Supplier  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class ExpirationsPageFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(
            cls.c,
            {
                "admin": ("admin", "admin123"),
                "pharmacist": ("pharmacist", "pharma123"),
                "inventory2": ("inventory", "inv123"),
                "cashier": ("cashier", "cash123"),
            },
        )

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _batch(self, offset_days, qty=5, price="10.00", supplier_id=None, loose=0, branch_id=1, tag=""):
        db = SessionLocal()
        try:
            med = db.query(Medicine).first()
            med.strips_per_box, med.tablets_per_strip = 2, 10  # 20 tablets a box
            b = MedicineBatch(
                medicine_id=med.id, branch_id=branch_id, supplier_id=supplier_id,
                batch_number=f"EP-{tag}{offset_days}-{qty}-{loose}-{id(self)%997}", expiry_date=clock.today() + timedelta(days=offset_days),
                quantity=qty, loose_units=loose, initial_quantity=qty, purchase_price=Decimal(price), status="active",
            )
            db.add(b)
            db.commit()
            return b.id
        finally:
            db.close()

    def _find(self, bucket, bid, headers=None):
        d = self.c.get("/api/expirations", headers=headers or self.h["admin"]).json()
        for name, rows in d["buckets"].items():
            for r in rows:
                if r["id"] == bid:
                    return name, r
        return None, None

    # ---- bucket edges (list) ----
    def test_bucket_edges(self):
        ids = {off: self._batch(off, tag="edge") for off in (-1, 0, 1, 30, 31, 90, 91)}
        want = {-1: "expired", 0: "expired", 1: "critical_30", 30: "critical_30", 31: "warning_90", 90: "warning_90", 91: "safe"}
        for off, bid in ids.items():
            name, _ = self._find(None, bid)
            self.assertEqual(name, want[off], f"expiry in {off} days")

    def test_days_left_and_cost_value(self):
        bid = self._batch(-3, qty=4, price="12.50", tag="val")
        _, r = self._find(None, bid)
        self.assertEqual(r["days_left"], -3)
        self.assertEqual(r["cost_value"], 50.0)
        self.assertEqual(r["status"], "expired")

    def test_days_filter_and_validation(self):
        d = self.c.get("/api/expirations?days=30", headers=self.h["admin"]).json()
        self.assertEqual(d["counts"]["safe"], 0)
        self.assertEqual(d["counts"]["warning_90"], 0)
        self.assertEqual(self.c.get("/api/expirations?days=-1", headers=self.h["admin"]).status_code, 422)

    def test_unknown_branch_is_empty_not_error(self):
        r = self.c.get("/api/expirations?branch_id=999", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["counts"]["expired"], 0)
        self.assertEqual(r.headers["X-Total-Count"], "0")

    # ---- roles and branch scope ----
    def test_cashier_cannot_list_or_act(self):
        bid = self._batch(-2, tag="role")
        self.assertEqual(self.c.get("/api/expirations", headers=self.h["cashier"]).status_code, 403)
        self.assertEqual(self.c.post(f"/api/expirations/{bid}/action?action=dispose", headers=self.h["cashier"]).status_code, 403)

    def test_other_branch_staff_sees_only_own_branch_and_cannot_act_across(self):
        bid = self._batch(-2, tag="scope")  # branch 1
        d = self.c.get("/api/expirations", headers=self.h["inventory2"]).json()
        for rows in d["buckets"].values():
            self.assertNotIn(bid, [r["id"] for r in rows])
        self.assertEqual(self.c.get("/api/expirations?branch_id=1", headers=self.h["inventory2"]).status_code, 403)
        self.assertEqual(self.c.post(f"/api/expirations/{bid}/action?action=dispose", headers=self.h["inventory2"]).status_code, 404)
        _, r = self._find(None, bid)
        self.assertEqual(r["quantity"], 5)  # untouched

    # ---- actions ----
    def test_dispose_clears_stock_logs_movement_and_loss_expense(self):
        bid = self._batch(-5, qty=6, price="7.00", tag="disp")
        db = SessionLocal(); before_exp = db.query(Expense).count(); db.close()
        r = self.c.post(f"/api/expirations/{bid}/action?action=dispose", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200)
        # the answer names its units since #1631: six boxes of twenty, no loose tablets, 120 tablets moved
        self.assertEqual(r.json(), {"status": "disposed", "cleared_quantity": 6, "cleared_boxes": 6,
                                    "cleared_loose_tablets": 0, "cleared_tablets": 120})
        db = SessionLocal()
        try:
            b = db.get(MedicineBatch, bid)
            self.assertEqual((b.quantity, b.status), (0, "disposed"))
            mv = db.query(StockMovement).filter_by(batch_id=bid, movement_type="disposal").one()
            self.assertEqual((mv.quantity_change, mv.units_per_box), (-6 * 20, 20))  # the ledger counts tablets: 6 boxes of 20
            self.assertEqual(db.query(Expense).count(), before_exp + 1)
            e = db.query(Expense).order_by(Expense.id.desc()).first()
            self.assertEqual((e.category, float(e.amount)), ("damage_loss", 42.0))
        finally:
            db.close()
        self.assertEqual(self._find(None, bid), (None, None))  # leaves the page

    def test_return_credits_supplier_up_to_balance(self):
        db = SessionLocal()
        try:
            s = Supplier(name_en="EP Sup", name_ar="مورد", balance_due=100.0)
            db.add(s); db.commit(); sid = s.id
        finally:
            db.close()
        bid = self._batch(-5, qty=4, price="10.00", supplier_id=sid, tag="ret")
        r = self.c.post(f"/api/expirations/{bid}/action?action=return_supplier", headers=self.h["admin"])
        self.assertEqual(r.json()["status"], "returned")
        db = SessionLocal()
        try:
            self.assertEqual(float(db.get(Supplier, sid).balance_due), 60.0)
            self.assertEqual(db.query(Expense).filter(Expense.description.like(f"%EP-ret%")).count(), 0)  # a return is not a loss
        finally:
            db.close()

    def test_second_action_and_bad_input(self):
        bid = self._batch(-5, tag="twice")
        self.assertEqual(self.c.post(f"/api/expirations/{bid}/action?action=dispose", headers=self.h["admin"]).status_code, 200)
        again = self.c.post(f"/api/expirations/{bid}/action?action=dispose", headers=self.h["admin"])
        self.assertEqual((again.status_code, again.json()["code"]), (400, "batch_empty"))
        self.assertEqual(self.c.post("/api/expirations/999999/action?action=dispose", headers=self.h["admin"]).status_code, 404)
        self.assertEqual(self.c.post(f"/api/expirations/{bid}/action?action=writeoff", headers=self.h["admin"]).status_code, 422)

    # ---- opened boxes (loose tablets) ----
    def test_expired_batch_with_loose_tablets_is_listed_valued_and_cleared(self):
        bid = self._batch(-4, qty=2, loose=5, price="40.00", tag="loose")
        name, r = self._find(None, bid)
        self.assertEqual(name, "expired")
        self.assertEqual(r["cost_value"], 90.0)  # 2 boxes + 5/20 of a box, at 40 a box
        self.assertEqual(self.c.post(f"/api/expirations/{bid}/action?action=dispose", headers=self.h["admin"]).status_code, 200)
        db = SessionLocal()
        try:
            b = db.get(MedicineBatch, bid)
            self.assertEqual((b.quantity, b.loose_units), (0, 0))
        finally:
            db.close()

    def test_expired_batch_with_only_loose_tablets_can_still_be_disposed(self):
        bid = self._batch(-4, qty=0, loose=7, price="40.00", tag="onlyloose")
        name, r = self._find(None, bid)
        self.assertEqual(name, "expired")
        self.assertEqual(self.c.post(f"/api/expirations/{bid}/action?action=dispose", headers=self.h["admin"]).status_code, 200)
        self.assertEqual(self._find(None, bid), (None, None))


if __name__ == "__main__":
    unittest.main()
