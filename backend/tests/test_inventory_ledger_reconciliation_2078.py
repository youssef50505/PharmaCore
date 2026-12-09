"""The stock line against the stock records: the two figures, the difference, and a warning that says both (#2078).

The seeded shop carried 49 batches and no opening balance, so the ledger had never been told the stock existed: the
balance sheet printed -10,768.00 for inventory, -34,860.35 for total assets, and `balanced: true`, while the stock
records said the shelf was worth 138,054.00. Two figures for one thing, no check that put them side by side, and a
sheet that reads as an answer when it is a question.

Nothing here changes a row: the sheet states the difference, and the integrity report states the same two figures so
the owner can see which one moved.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_inv_recon_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.finance.ledger import shelf_cost_value  # noqa: E402
from app.modules.finance.ledger_service import _stock_warnings  # noqa: E402
from app.models import Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

TODAY = clock.today()


class InventoryLedgerReconciliationTests(unittest.TestCase):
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
        login = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()
        cls.h = {"Authorization": "Bearer " + login["access_token"]}

    def _sheet(self):
        r = self.c.get(f"/api/ledger/balance-sheet?as_of={TODAY.isoformat()}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_a_shop_whose_two_figures_agree_is_not_warned_at(self):
        """The piaster residue of a shop's loose-unit shares is arithmetic, not missing stock."""
        sheet = self._sheet()
        self.assertEqual([w for w in sheet["warnings"] if w["code"].startswith("inventory_")], [],
                         f"nothing to report on this shop, got {sheet['warnings']}")

    def test_the_integrity_report_states_the_same_two_figures(self):
        sheet = self._sheet()
        inv = next(row for row in sheet["assets"] if row["code"] == "1200")["amount"]

        r = self.c.get("/api/admin/data-integrity", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        rec = r.json()["reconciliation"]["inventory"]
        self.assertEqual(rec["account"], "1200")
        self.assertEqual(rec["ledger_value"], inv)
        self.assertEqual(rec["tolerance"], 1.0)
        self.assertLessEqual(abs(rec["difference"]), 1.0, "the two agree to the piaster")
        self.assertTrue(rec["agrees"])

        db = SessionLocal()
        try:
            self.assertEqual(rec["shelf_value"], float(shelf_cost_value(db)))
        finally:
            db.close()

    def test_a_negative_stock_line_is_an_error_that_names_the_shelf(self):
        """The shop the issue measured: -10,768.00 on the sheet while the records hold the goods (#2078)."""
        db = SessionLocal()
        try:
            shelf = shelf_cost_value(db)
            found = _stock_warnings(db, TODAY, {"assets": [{"code": "1200", "amount": -10768.0}]})
        finally:
            db.close()
        self.assertEqual([w["code"] for w in found], ["inventory_negative"])
        self.assertEqual(found[0]["severity"], "error")
        self.assertEqual(found[0]["ledger_value"], -10768.0)
        self.assertAlmostEqual(found[0]["difference"], round(float(shelf) + 10768.0, 2), places=2)
        self.assertIn("-10,768.00", found[0]["message_en"])

    def test_a_batch_row_with_no_movement_is_the_gap_the_check_exists_for(self):
        """A restore that lost its movements, or a hand-fix in SQL: the goods are on the shelf and in no book (#2078)."""
        db = SessionLocal()
        try:
            med = db.query(Medicine).first()
            ghost = MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="GHOST-2078", expiry_date=TODAY,
                                  quantity=10, loose_units=0, initial_quantity=0, purchase_price=40.0, status="active")
            db.add(ghost)
            db.commit()
            try:
                r = self.c.get(f"/api/ledger/balance-sheet?as_of={TODAY.isoformat()}", headers=self.h)
                self.assertEqual(r.status_code, 200, r.text)
                found = [w for w in r.json()["warnings"] if w["code"].startswith("inventory_")]
                self.assertEqual([w["code"] for w in found], ["inventory_off_the_books"],
                                 f"400.00 of goods with no movement behind them, got {found}")
                self.assertEqual(found[0]["severity"], "error")
                self.assertAlmostEqual(found[0]["difference"], 400.0, places=2)
            finally:
                db.delete(ghost)
                db.commit()
        finally:
            db.close()

    def test_goods_on_the_shelf_the_books_never_bought_are_an_error(self):
        db = SessionLocal()
        try:
            shelf = shelf_cost_value(db)
            sheet = {"assets": [{"code": "1200", "amount": float(shelf) - 1000}]}
            found = _stock_warnings(db, TODAY, sheet)
        finally:
            db.close()
        self.assertEqual([w["code"] for w in found], ["inventory_off_the_books"])
        self.assertEqual(found[0]["severity"], "error")
        self.assertAlmostEqual(found[0]["difference"], 1000.0, places=2)
        self.assertIn("1,000.00", found[0]["message_en"])

    def test_books_holding_more_than_the_shelf_is_a_warning_not_an_error(self):
        db = SessionLocal()
        try:
            shelf = shelf_cost_value(db)
            sheet = {"assets": [{"code": "1200", "amount": float(shelf) + 500}]}
            found = _stock_warnings(db, TODAY, sheet)
        finally:
            db.close()
        self.assertEqual([w["code"] for w in found], ["inventory_ahead_of_the_shelf"])
        self.assertEqual(found[0]["severity"], "warning")
        self.assertEqual(found[0]["difference"], -500.0)

    def test_an_agreeing_stock_line_raises_no_warning(self):
        db = SessionLocal()
        try:
            shelf = shelf_cost_value(db)
            sheet = {"assets": [{"code": "1200", "amount": float(shelf)}]}
            self.assertEqual(_stock_warnings(db, TODAY, sheet), [])
        finally:
            db.close()


    def test_the_sheet_prints_the_difference_even_when_it_is_under_the_tolerance(self):
        """A tolerance decides the colour, never whether the number is printed."""
        sheet = self._sheet()
        rec = sheet["stock_reconciliation"]
        self.assertEqual(rec["account"], "1200")
        self.assertEqual(rec["tolerance"], 1.0)
        self.assertTrue(rec["agrees"])
        self.assertAlmostEqual(rec["difference"], round(rec["shelf_value"] - rec["ledger_value"], 2), places=2)
        self.assertIsNotNone(rec["difference"])
        self.assertEqual([w for w in sheet["warnings"] if w["code"].startswith("inventory_")], [])


if __name__ == "__main__":
    unittest.main()
