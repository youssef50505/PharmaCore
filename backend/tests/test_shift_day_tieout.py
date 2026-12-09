"""One drawer, one day: the closing slip, the shift figures and the day's row say the same expected cash.

The drawer's expected cash is computed in one read model (`shift_figures`) and then read in three places: the closing
slip the closer signs, the shift card, and the daily closing's row for that drawer. D100 came from the sheet and the
day row drifting apart. This walks every cash path through a single drawer - a sale, a cash expense, a cash-out, a
return paid from that drawer and a supplier cash payment - and asserts all three agree at each step, and again after a
correction. Then it opens two drawers in one branch and asserts each drawer reports its own money, not the branch's.
Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_tieout_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'tieout.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    CashOutRequest, ClaimSettlement, CustomerPayment, DeliveryRemittance, Expense, Medicine, MedicineBatch,
    ReturnApprovalRequest, Sale, SaleItem, SalePayment, SaleReturn, SaleReturnItem, Shift, ShiftCorrection,
    ShiftHandover, ShiftMember, StockMovement, SupplierPayment,
)
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos.daily_closing_service import build_closing  # noqa: E402
from app.modules.pos.shift_read_model import shift_figures  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "pharmacist": ("shift", "shift123"), "cashier": ("cashier", "cash123")}


class ShiftDayTieOutTests(unittest.TestCase):
    _n = 0

    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            # the demo seed carries money from before this test: clear it so every figure below is ours alone
            for model in (ReturnApprovalRequest, CashOutRequest, ShiftCorrection, ShiftHandover, ShiftMember, Shift,
                          SaleReturnItem, SaleReturn, SalePayment, SaleItem, Sale, Expense, SupplierPayment,
                          CustomerPayment, DeliveryRemittance, ClaimSettlement, StockMovement):
                db.query(model).delete()
            med = Medicine(name_en="TIE-MED", name_ar="TIE-MED", barcode="TIE-MED", purchase_price=5, selling_price=50,
                           min_stock=0, strips_per_box=2, tablets_per_strip=5)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="TIE-B", quantity=100,
                                 purchase_price=5, selling_price=50,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            cls.med_id = med.id
            from app.models import Supplier
            # a supplier that actually owes something: the seeded balances are derived from the demo's orders now, so
            # the first row is not guaranteed to carry a payable (#2082)
            cls.supplier_id = db.query(Supplier.id).filter(Supplier.balance_due > 0).first()[0]
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, f"login of {u} failed: {r.status_code} {r.text}"
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.put("/api/settings", headers=cls.h["admin"],
                         json={"settings": {"cash_out_approval_threshold": "10000"}}).status_code == 200
        # Deliberate: the drawer tie-out is not about VAT, so the rate is pinned to zero here instead of
        # inherited from the seed.
        assert cls.c.put("/api/settings", headers=cls.h["admin"],
                         json={"settings": {"tax_rate": "0"}}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        """Each test starts from an empty shop: no shifts, no money rows, only the catalogue."""
        db = SessionLocal()
        try:
            for model in (ReturnApprovalRequest, CashOutRequest, ShiftCorrection, ShiftHandover, ShiftMember, Shift,
                          SaleReturnItem, SaleReturn, SalePayment, SaleItem, Sale, Expense, SupplierPayment,
                          CustomerPayment, DeliveryRemittance, ClaimSettlement, StockMovement):
                db.query(model).delete()
            db.commit()
        finally:
            db.close()

    # -- helpers -----------------------------------------------------------
    def _register(self, name: str) -> int:
        type(self)._n += 1
        r = self.c.post("/api/registers", headers=self.h["admin"], json={"branch_id": 1, "name": f"{name} {type(self)._n}"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def _open(self, role: str, cash: float) -> int:
        r = self.c.post("/api/shifts/open", headers=self.h[role],
                        json={"branch_id": 1, "opening_cash": cash, "register_id": self._register(role)})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def _figures(self, shift_id: int) -> float:
        db = SessionLocal()
        try:
            return float(shift_figures(db, db.get(Shift, shift_id))["expected_cash"])
        finally:
            db.close()

    def _day_row(self, shift_id: int) -> dict:
        db = SessionLocal()
        try:
            day = build_closing(db, clock.today(), 1)
        finally:
            db.close()
        row = next((r for r in day["shifts"] if r["id"] == shift_id), None)
        self.assertIsNotNone(row, f"the day lists the drawer: {[r['id'] for r in day['shifts']]}")
        return row

    def _agrees(self, shift_id: int, expected: float, where: str) -> None:
        """The shift figures and the day's row for this drawer, at this step, both say `expected`."""
        self.assertAlmostEqual(self._figures(shift_id), expected, places=2, msg=f"shift figures after {where}")
        self.assertAlmostEqual(self._day_row(shift_id)["expected_cash"], expected, places=2,
                               msg=f"the day's row after {where}")

    def _sale(self, role: str, quantity_tablets: int, paid: float) -> None:
        r = self.c.post("/api/sales", headers=self.h[role], json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": paid,
            "items": [{"medicine_id": self.med_id, "unit": "tablet", "quantity": quantity_tablets}],
        })
        self.assertEqual(r.status_code, 200, r.text)

    def test_one_drawer_adds_up_at_every_step_and_after_a_correction(self):
        shift_id = self._open("pharmacist", 1000)
        self._agrees(shift_id, 1000.00, "opening")

        self._sale("pharmacist", 4, 20)                      # 4 tablets x 5.00 = 20.00 into the drawer
        self._agrees(shift_id, 1020.00, "a cash sale")

        exp = self.c.post("/api/finance/expenses", headers=self.h["admin"], json={
            "branch_id": 1, "category": "utilities", "description": "water bill", "amount": 50,
            "payment_method": "cash", "shift_id": shift_id})
        self.assertEqual(exp.status_code, 200, exp.text)
        self._agrees(shift_id, 970.00, "a cash expense")

        out = self.c.post(f"/api/shifts/{shift_id}/cash-out", headers=self.h["pharmacist"], json={
            "category": "supplies", "description": "bags", "amount": 30, "reference_no": "S-1"})
        self.assertEqual(out.status_code, 200, out.text)
        self._agrees(shift_id, 940.00, "a cash-out")

        ret = self.c.post("/api/returns", headers=self.h["pharmacist"], json={
            "branch_id": 1, "refund_method": "cash", "reason": "customer changed their mind",
            "items": [{"medicine_id": self.med_id, "quantity": 2, "unit": "tablet"}]})
        self.assertEqual(ret.status_code, 200, ret.text)
        self._agrees(shift_id, 930.00, "a return paid from this drawer")

        sup = self.c.post("/api/suppliers/payments", headers=self.h["admin"], json={
            "supplier_id": self.supplier_id, "amount": 40, "payment_method": "cash", "branch_id": 1,
            "reference_no": "SUP-1", "notes": "cash on delivery"})
        self.assertEqual(sup.status_code, 200, sup.text)
        self._agrees(shift_id, 890.00, "a supplier cash payment")

        # the closer counts five short
        closed = self.c.post(f"/api/shifts/{shift_id}/close", headers=self.h["pharmacist"],
                             json={"counted_cash": 885, "difference_reason": "five short, the bag receipt was lost", "notes": ""})
        self.assertEqual(closed.status_code, 200, closed.text)
        # the slip the closer signs: the staff copy hides the expected amount, the owner's copy carries it
        slip = self.c.get(f"/api/shifts/{shift_id}/summary", headers=self.h["admin"])
        self.assertEqual(slip.status_code, 200, slip.text)
        slip = slip.json()["shift"] if "shift" in slip.json() else slip.json()
        self.assertAlmostEqual(slip["expected_cash"], 890.00, places=2, msg="the slip the closer signs")
        self.assertAlmostEqual(slip["counted_cash"], 885.00, places=2)
        self.assertAlmostEqual(slip["difference"], -5.00, places=2)
        self._agrees(shift_id, 890.00, "closing the drawer")

        # a correction is recorded on the closed drawer: it explains the five, it never moves the expected cash
        corr = self.c.post(f"/api/shifts/{shift_id}/corrections", headers=self.h["admin"], json={
            "correction_type": "cash_adjustment", "adjustment_amount": -5, "reason": "five short, the bag receipt was lost"})
        self.assertEqual(corr.status_code, 200, corr.text)
        self._agrees(shift_id, 890.00, "a correction")
        db = SessionLocal()
        try:
            day = build_closing(db, clock.today(), 1)
        finally:
            db.close()
        self.assertAlmostEqual(day["reconciliation"]["variance"], -5.00, places=2, msg="the day settles the counted variance")
        self.assertAlmostEqual(day["reconciliation"]["unexplained_variance"], 0.00, places=2,
                               msg="the correction explains it, so nothing is left unexplained")
        self.assertAlmostEqual(day["reconciliation"]["corrections"]["net_adjustment"], -5.00, places=2)

        # and the sheet that leaves the building says the same three figures
        from app.modules.pos.daily_closing_service import closing_export_rows
        sheet = {row[0]: row[1] for row in closing_export_rows(day, False)}
        self.assertEqual(sheet["Expected drawer cash (closed shifts)"], "890.00")
        self.assertEqual(sheet["Counted drawer cash"], "885.00")
        self.assertEqual(sheet["Variance"], "-5.00")

    def test_two_drawers_each_report_their_own_money_not_the_branch_total(self):
        first = self._open("cashier", 1000)
        second = self._open("pharmacist", 500)

        self._sale("cashier", 4, 20)      # drawer A: 1020.00
        self._sale("pharmacist", 8, 40)   # drawer B: 540.00

        self._agrees(first, 1020.00, "a sale in drawer A")
        self._agrees(second, 540.00, "a sale in drawer B")
        self.assertNotAlmostEqual(self._figures(first), self._figures(second), places=2,
                                  msg="the two drawers cannot share one figure")

        db = SessionLocal()
        try:
            day = build_closing(db, clock.today(), 1)
        finally:
            db.close()
        rows = {r["id"]: r for r in day["shifts"]}
        self.assertAlmostEqual(rows[first]["expected_cash"], 1020.00, places=2)
        self.assertAlmostEqual(rows[second]["expected_cash"], 540.00, places=2)
        # each open row carries its own drawer, so neither can be the branch's total of 1560.00
        self.assertAlmostEqual(rows[first]["expected_cash"] + rows[second]["expected_cash"], 1560.00, places=2)
        self.assertNotAlmostEqual(rows[first]["expected_cash"], 1560.00, places=2)

        # a cash expense written with no drawer named while two drawers are open belongs to neither of them
        loose = self.c.post("/api/finance/expenses", headers=self.h["admin"], json={
            "branch_id": 1, "category": "utilities", "description": "office cash", "amount": 15, "payment_method": "cash"})
        self.assertEqual(loose.status_code, 200, loose.text)
        self._agrees(first, 1020.00, "an untagged cash expense with two drawers open")
        self._agrees(second, 540.00, "an untagged cash expense with two drawers open")
        db = SessionLocal()
        try:
            day = build_closing(db, clock.today(), 1)
        finally:
            db.close()
        self.assertAlmostEqual(day["reconciliation"]["cash_expenses_outside_shifts"], 15.00, places=2,
                               msg="the day reports that cash as outside every drawer instead of charging a till")


if __name__ == "__main__":
    unittest.main()
