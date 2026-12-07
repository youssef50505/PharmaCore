"""The close reports the whole shift from open to close, not the last tenure (#1705).

A handover counts the drawer and restarts expected cash from what was counted, so a shift used to close reporting
only the tenure since the last handover: zero invoices, only the last cashier's name, and the shortage that was
handed over mid-shift gone from the sheet the owner signs. The handover stays a segment inside the shift, and the
shift's variance is measured against the shift's own expected cash from its opening float.

Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_wholeshift_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ws.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    Expense, Medicine, Sale, SaleItem, SalePayment, SaleReturn, Shift, ShiftHandover, ShiftMember,
)
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "shift_manager": ("shift", "shift123"), "pharmacist": ("pharmacist", "pharma123")}
PRICE = 46.00


class WholeShiftCloseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = db.query(Medicine).order_by(Medicine.id).first()
            med.selling_price = PRICE
            med.requires_prescription = False
            cls.med_id = med.id
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h, cls.ids = {}, {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
            cls.ids[role] = r.json()["user"]["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        db = SessionLocal()
        try:
            for model in (ShiftHandover, ShiftMember, SalePayment, SaleItem, SaleReturn, Sale, Expense, Shift):
                db.query(model).delete()
            db.commit()
        finally:
            db.close()

    def call(self, role, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h[role])

    def open_shift(self, opening=200, members=()):
        r = self.call("shift_manager", "POST", "/api/shifts/open",
                      {"opening_cash": opening, "member_ids": list(members)})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def cash_sale(self, role):
        r = self.call(role, "POST", "/api/sales",
                      {"branch_id": 1, "items": [{"medicine_id": self.med_id, "quantity": 1}],
                       "payment_method": "cash", "amount_paid": 1000, "tax_rate": 0})
        self.assertEqual(r.status_code, 200, r.text)
        return Decimal(str(r.json()["total_amount"]))

    def close(self, role, counted, reason=""):
        return self.call(role, "POST", f"/api/shifts/{self.sid}/close",
                         {"counted_cash": counted, "difference_reason": reason, "notes": ""})

    def test_a_shift_without_a_handover_already_reports_the_whole_shift(self):
        """The boundary: with no handover the close was correct, and this fix must not move it."""
        self.sid = self.open_shift(200, members=[self.ids["pharmacist"]])
        self.cash_sale("shift_manager")
        self.cash_sale("pharmacist")
        self.assertEqual(self.close("pharmacist", 292).status_code, 200)
        slip = self.call("admin", "GET", f"/api/shifts/{self.sid}/summary").json()
        self.assertEqual(slip["invoices"], 2)
        self.assertAlmostEqual(Decimal(str(slip["cash_sales"])), Decimal("92.00"), places=2)
        self.assertAlmostEqual(Decimal(str(slip["shift_expected_cash"])), Decimal("292.00"), places=2)
        self.assertAlmostEqual(Decimal(str(slip["shift_difference"])), Decimal("0.00"), places=2)
        self.assertEqual(len(slip["segments"]), 1)
        self.assertEqual(slip["handovers"], [])
        people = {row["user_id"]: Decimal(str(row["cash_sales"])) for row in slip["by_person"]}
        self.assertEqual(len(people), 2)
        self.assertEqual(sorted(people.values()), [Decimal("46.00"), Decimal("46.00")])

    def test_the_close_after_a_handover_reports_the_whole_shift(self):
        """QC's measurement: 200 opening, a 46.00 cash sale, a handover 20 short, a close counting the drawer."""
        self.sid = self.open_shift(200)
        self.cash_sale("shift_manager")
        # the drawer should hold 246.00; the cashier hands over 226.00 and says why
        r = self.call("shift_manager", "POST", f"/api/shifts/{self.sid}/handover",
                      {"to_user_id": self.ids["pharmacist"], "counted_cash": 226, "difference_reason": "20 missing at handover"})
        self.assertEqual(r.status_code, 200, r.text)
        # the pharmacist rings nothing and counts 266.00: 40.00 over what the drawer should hold after the count
        self.assertEqual(self.close("pharmacist", 266, "40 over after the handover").status_code, 200)
        slip = self.call("admin", "GET", f"/api/shifts/{self.sid}/summary").json()

        # the whole shift: the sale is on the sheet, and so is the cashier who rang it
        self.assertEqual(slip["invoices"], 1)
        self.assertEqual(slip["invoices_rung"], 1)
        self.assertAlmostEqual(Decimal(str(slip["gross_sales"])), Decimal("46.00"), places=2)
        self.assertAlmostEqual(Decimal(str(slip["cash_sales"])), Decimal("46.00"), places=2)
        people = {row["user_id"]: Decimal(str(row["cash_sales"])) for row in slip["by_person"]}
        self.assertEqual(people.get(self.ids["shift_manager"]), Decimal("46.00"))  # the first cashier is on the sheet

        # the shift's own expected cash from its opening float, and its own variance
        self.assertAlmostEqual(Decimal(str(slip["shift_expected_cash"])), Decimal("246.00"), places=2)
        self.assertAlmostEqual(Decimal(str(slip["shift_difference"])), Decimal("20.00"), places=2)
        self.assertAlmostEqual(Decimal(str(slip["drawer"]["opening"])), Decimal("200.00"), places=2)
        self.assertAlmostEqual(Decimal(str(slip["drawer"]["expected"])), Decimal("246.00"), places=2)

        # every tenure with its own sales and its own count
        first, last = slip["segments"]
        self.assertEqual(first["invoices"], 1)
        self.assertAlmostEqual(Decimal(str(first["cash_sales"])), Decimal("46.00"), places=2)
        self.assertAlmostEqual(Decimal(str(first["opening_cash"])), Decimal("200.00"), places=2)
        self.assertAlmostEqual(Decimal(str(first["expected_cash"])), Decimal("246.00"), places=2)
        self.assertAlmostEqual(Decimal(str(first["counted_cash"])), Decimal("226.00"), places=2)
        self.assertAlmostEqual(Decimal(str(first["difference"])), Decimal("-20.00"), places=2)
        self.assertTrue(first["holder"]["en"])  # who held the drawer in that tenure
        self.assertEqual(last["holder"], first["next"])  # the person it was handed to holds the last one
        self.assertEqual(last["invoices"], 0)
        self.assertAlmostEqual(Decimal(str(last["opening_cash"])), Decimal("226.00"), places=2)
        self.assertAlmostEqual(Decimal(str(last["expected_cash"])), Decimal("226.00"), places=2)
        self.assertAlmostEqual(Decimal(str(last["counted_cash"])), Decimal("266.00"), places=2)
        self.assertAlmostEqual(Decimal(str(last["difference"])), Decimal("40.00"), places=2)

        # the handover difference is carried, and the three add up: -20.00 handed over + 40.00 in the last tenure
        self.assertEqual(len(slip["handovers"]), 1)
        self.assertAlmostEqual(Decimal(str(slip["handovers"][0]["difference"])), Decimal("-20.00"), places=2)
        self.assertEqual(slip["handovers"][0]["reason"], "20 missing at handover")
        self.assertAlmostEqual(Decimal(str(slip["handover_difference_total"])), Decimal("-20.00"), places=2)
        self.assertAlmostEqual(Decimal(str(slip["last_segment_difference"])), Decimal("40.00"), places=2)
        self.assertAlmostEqual(Decimal(str(slip["handover_difference_total"])) + Decimal(str(slip["last_segment_difference"])),
                               Decimal(str(slip["shift_difference"])), places=2)

        # the stored row keeps the closer's own count; the ledger posts that plus the handover row, so nothing
        # is counted twice and the shortage is in the books either way
        owner = self.call("admin", "GET", "/api/shifts").json()[0]
        self.assertAlmostEqual(Decimal(str(owner["difference"])), Decimal("40.00"), places=2)
        self.assertAlmostEqual(Decimal(str(owner["shift_difference"])), Decimal("20.00"), places=2)
        self.assertAlmostEqual(Decimal(str(owner["shift_expected_cash"])), Decimal("246.00"), places=2)
        self.assertAlmostEqual(Decimal(str(owner["handover_difference_total"])), Decimal("-20.00"), places=2)

    def test_the_staff_copy_still_counts_blind(self):
        """The pharmacist printing the summary sees the shift's sales and who held the drawer, never a variance."""
        self.sid = self.open_shift(200)
        self.cash_sale("shift_manager")
        self.call("shift_manager", "POST", f"/api/shifts/{self.sid}/handover",
                  {"to_user_id": self.ids["pharmacist"], "counted_cash": 226, "difference_reason": "20 missing at handover"})
        r = self.close("pharmacist", 266, "40 over after the handover")
        self.assertEqual(r.status_code, 200, r.text)
        # the closer's own copy carries no expected cash, no variance and no handover amounts
        for key in ("shift_expected_cash", "shift_difference", "handover_difference_total", "last_segment_difference",
                    "previous_close", "drawer", "by_person", "expected_cash", "difference"):
            self.assertNotIn(key, r.json()["slip"])
        slip = self.call("pharmacist", "GET", f"/api/shifts/{self.sid}/summary").json()
        self.assertEqual(slip["invoices"], 1)
        self.assertEqual(len(slip["segments"]), 2)
        for segment in slip["segments"]:
            for key in ("opening_cash", "expected_cash", "counted_cash", "difference", "difference_reason"):
                self.assertNotIn(key, segment)
        for key in ("shift_expected_cash", "shift_difference", "handover_difference_total", "last_segment_difference",
                    "previous_close", "drawer", "by_person", "expected_cash", "difference"):
            self.assertNotIn(key, slip)
        self.assertNotIn("counted_cash", slip["handovers"][0])
        self.assertNotIn("reason", slip["handovers"][0])

    def test_a_reopened_shift_prints_the_close_it_was_reopened_from(self):
        """The count a reopen voids stays on the row and prints on the next close, with its own difference."""
        self.sid = self.open_shift(200)
        self.cash_sale("shift_manager")
        self.assertEqual(self.close("shift_manager", 226, "20 missing").status_code, 200)
        r = self.call("admin", "POST", f"/api/shifts/{self.sid}/reopen", {"reason": "the cashier found the 20.00"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(Decimal(str(r.json()["previous_close"]["difference"])), Decimal("-20.00"), places=2)
        self.assertEqual(self.close("shift_manager", 246).status_code, 200)
        slip = self.call("admin", "GET", f"/api/shifts/{self.sid}/summary").json()
        self.assertAlmostEqual(Decimal(str(slip["previous_close"]["expected_cash"])), Decimal("246.00"), places=2)
        self.assertAlmostEqual(Decimal(str(slip["previous_close"]["counted_cash"])), Decimal("226.00"), places=2)
        self.assertAlmostEqual(Decimal(str(slip["previous_close"]["difference"])), Decimal("-20.00"), places=2)
        self.assertEqual(slip["previous_close"]["reopen_reason"], "the cashier found the 20.00")
        # the re-close counts the whole drawer: it matches, and the shift's variance is zero
        self.assertAlmostEqual(Decimal(str(slip["shift_expected_cash"])), Decimal("246.00"), places=2)
        self.assertAlmostEqual(Decimal(str(slip["shift_difference"])), Decimal("0.00"), places=2)


if __name__ == "__main__":
    unittest.main()
