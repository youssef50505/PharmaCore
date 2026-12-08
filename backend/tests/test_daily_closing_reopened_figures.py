"""A reopened drawer keeps the figures it was counted at on the day the owner reviews.

A reopen wipes the shift's own expected/counted/difference (the drawer is being counted again), so the day sheet
had nothing left to show and rendered the drawer as one that was never counted: expected 130.00, counted -, and a
day variance of 0.00. The count and the variance from the last close have to survive the reopen and stay on the day
row while the day itself stays unsettled. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_reopenfigs_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'reopenfigs.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Medicine, MedicineBatch, Shift  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos.api.daily_closing import closing_export_rows  # noqa: E402


class DailyClosingReopenedFiguresTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="REOPEN-FIG", name_ar="REOPEN-FIG", barcode="REOPEN-FIG", purchase_price=10,
                           selling_price=130, min_stock=0, strips_per_box=3, tablets_per_strip=10)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="REOPEN-FIG-B", quantity=50,
                                 purchase_price=10, selling_price=130,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for name, (user, pwd) in {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123"),
                                  "pharmacist": ("pharmacist", "pharma123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": user, "password": pwd})
            assert r.status_code == 200, r.text
            cls.h[name] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _day(self):
        d = self.c.get(f"/api/finance/daily-closing?date={clock.today().isoformat()}", headers=self.h["admin"])
        self.assertEqual(d.status_code, 200, d.text)
        return d.json()

    def _row(self, day, shift_id):
        rows = [r for r in day["shifts"] if r["id"] == shift_id]
        self.assertTrue(rows, f"the day must list the drawer: {[r['id'] for r in day['shifts']]}")
        return rows[0]

    def test_a_reopened_drawer_keeps_its_counted_cash_and_variance_on_the_day(self):
        reg = self.c.post("/api/registers", headers=self.h["admin"], json={"branch_id": 1, "name": "Reopen Figs"})
        self.assertEqual(reg.status_code, 200, reg.text)
        opened = self.c.post("/api/shifts/open", headers=self.h["cashier"],
                             json={"branch_id": 1, "opening_cash": 100, "register_id": reg.json()["id"]})
        self.assertEqual(opened.status_code, 200, opened.text)
        shift_id = opened.json()["id"]
        sale = self.c.post("/api/sales", headers=self.h["cashier"],
                           json={"branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
                                 "items": [{"medicine_id": self.med_id, "unit": "box", "quantity": 1}]})
        self.assertEqual(sale.status_code, 200, sale.text)
        closed = self.c.post(f"/api/shifts/{shift_id}/close", headers=self.h["cashier"],
                             json={"counted_cash": 220, "difference_reason": "ten short", "notes": ""})
        self.assertEqual(closed.status_code, 200, closed.text)

        before = self._row(self._day(), shift_id)
        self.assertEqual(before["counted_cash"], 220.0)
        self.assertEqual(before["difference"], -10.0)
        expected_at_close = before["expected_cash"]

        # the drawer is recounted as it stands: 220.00 is what the cashier counted and what is still in it (#2028)
        reopened = self.c.post(f"/api/shifts/{shift_id}/reopen", headers=self.h["admin"],
                               json={"reason": "the second cashier recounted the drawer", "counted_cash": 220})
        self.assertEqual(reopened.status_code, 200, reopened.text)

        day = self._day()
        row = self._row(day, shift_id)
        rec = day["reconciliation"]
        self.assertTrue(row.get("reopened"), "the day says this drawer is open again")
        self.assertEqual(row["status"], "open")
        self.assertEqual(row["expected_cash"], expected_at_close, "the drawer's expected cash at the close stays on the row")
        self.assertEqual(row["counted_cash"], 220.0, "what the cashier counted stays on the row after the reopen")
        self.assertEqual(row["difference"], -10.0, "the variance from the last close stays on the row")
        self.assertEqual(row["reason"], "ten short")
        # the day itself is still unsettled: the reopened drawer is not part of the settled totals
        self.assertEqual(rec["counted_cash"], 0.0, "a drawer open again adds nothing to the day's counted cash")
        self.assertEqual(rec["variance"], 0.0)
        self.assertFalse(rec["balanced"], "a day with a drawer open again cannot read balanced")
        self.assertEqual(rec.get("reopened_open_count"), 1)

        # the shift's own API still reports a drawer waiting to be counted, so nobody reads it as settled
        listed = self.c.get("/api/shifts?branch_id=1&limit=50", headers=self.h["admin"])
        self.assertEqual(listed.status_code, 200, listed.text)
        body = next((s for s in listed.json() if s["id"] == shift_id), None)
        self.assertIsNotNone(body, "the reopened shift is still in the branch's shift list")
        self.assertEqual(body["status"], "open")
        self.assertIsNone(body.get("counted_cash"), "the reopened shift itself is counted again from scratch")
        self.assertIsNone(body.get("difference"))

        # the copy that leaves the building: the exported sheet must show the count and the variance, and say
        # "still open" only for a drawer with no count at all
        sheet_day = dict(day)
        exported = [dict(r) for r in day["shifts"] if r["id"] != shift_id]
        exported.append(dict(row))
        never_counted = {**row, "id": 999999, "counted_cash": None, "difference": None, "reason": "",
                         "reopened": False, "status": "open"}
        exported.append(never_counted)
        sheet_day["shifts"] = exported
        sheet = closing_export_rows(sheet_day, False)
        counted_line = next(r for r in sheet if r[0].startswith(f"Shift #{shift_id} "))
        self.assertIn("counted 220.00", counted_line[0], "the exported line shows what was counted")
        self.assertIn("open again", counted_line[0], "the exported line says the drawer is open again")
        # the day settles no variance for a drawer that is open again, so the exported line must not put that
        # difference in the amount column - the shift lines have to add up to the sheet's own Variance line
        self.assertEqual(counted_line[1], "", "an unsettled difference stays out of the settled amount column")
        self.assertIn("counted but not settled", counted_line[2], "the note names the difference as not settled")
        self.assertIn("-10.00", counted_line[2])
        open_line = next(r for r in sheet if r[0].startswith("Shift #999999 "))
        self.assertIn("still open", open_line[0], "a drawer with no count at all still reads as open")
        self.assertEqual(open_line[1], "")

    def test_a_second_close_replaces_the_figures_the_day_shows(self):
        reg = self.c.post("/api/registers", headers=self.h["admin"], json={"branch_id": 1, "name": "Reopen Figs 2"})
        self.assertEqual(reg.status_code, 200, reg.text)
        opened = self.c.post("/api/shifts/open", headers=self.h["pharmacist"],
                             json={"branch_id": 1, "opening_cash": 100, "register_id": reg.json()["id"]})
        self.assertEqual(opened.status_code, 200, opened.text)
        shift_id = opened.json()["id"]
        closed = self.c.post(f"/api/shifts/{shift_id}/close", headers=self.h["pharmacist"],
                             json={"counted_cash": 90, "difference_reason": "ten short", "notes": ""})
        self.assertEqual(closed.status_code, 200, closed.text)
        self.assertEqual(self._row(self._day(), shift_id)["difference"], -10.0)

        # the recount found the float whole: the drawer holds 100.00, and that count is the new baseline (#2028)
        self.assertEqual(self.c.post(f"/api/shifts/{shift_id}/reopen", headers=self.h["admin"],
                                     json={"reason": "recount the drawer", "counted_cash": 100}).status_code, 200)
        again = self.c.post(f"/api/shifts/{shift_id}/close", headers=self.h["pharmacist"],
                            json={"counted_cash": 100, "difference_reason": "", "notes": ""})
        self.assertEqual(again.status_code, 200, again.text)

        row = self._row(self._day(), shift_id)
        self.assertFalse(row.get("reopened"))
        self.assertEqual(row["counted_cash"], 100.0)
        self.assertEqual(row["difference"], 0.0, "the day shows the new close, not the one before the reopen")

    def test_the_preserved_figures_match_the_audit_line(self):
        """What the row shows has to be what the audit line says the cashier counted, not a re-derivation."""
        reg = self.c.post("/api/registers", headers=self.h["admin"], json={"branch_id": 1, "name": "Reopen Figs 3"})
        self.assertEqual(reg.status_code, 200, reg.text)
        opened = self.c.post("/api/shifts/open", headers=self.h["pharmacist"],
                             json={"branch_id": 1, "opening_cash": 50, "register_id": reg.json()["id"]})
        self.assertEqual(opened.status_code, 200, opened.text)
        shift_id = opened.json()["id"]
        closed = self.c.post(f"/api/shifts/{shift_id}/close", headers=self.h["pharmacist"],
                             json={"counted_cash": 40, "difference_reason": "ten short", "notes": ""})
        self.assertEqual(closed.status_code, 200, closed.text)
        self.assertEqual(self.c.post(f"/api/shifts/{shift_id}/reopen", headers=self.h["admin"],
                                     json={"reason": "recount the drawer", "counted_cash": 40}).status_code, 200)

        db = SessionLocal()
        try:
            audit = (db.query(AuditLog).filter(AuditLog.action == "SHIFT_REOPENED", AuditLog.entity_id == str(shift_id))
                     .order_by(AuditLog.id.desc()).first())
        finally:
            db.close()
        self.assertIsNotNone(audit, "the reopen writes an audit line")
        self.assertIn("counted 40", audit.details)
        self.assertIn("difference -10", audit.details)
        row = self._row(self._day(), shift_id)
        self.assertEqual(row["counted_cash"], 40.0, "the row shows the count the audit line names")
        self.assertEqual(row["difference"], -10.0, "the row shows the variance the audit line names")

    def test_a_second_reopen_does_not_overwrite_the_original_count_with_an_empty_one(self):
        """A reopen leaves the live figures empty; a later reopen must keep the count, not copy the empty state."""
        reg = self.c.post("/api/registers", headers=self.h["admin"], json={"branch_id": 1, "name": "Reopen Figs 4"})
        self.assertEqual(reg.status_code, 200, reg.text)
        opened = self.c.post("/api/shifts/open", headers=self.h["admin"],
                             json={"branch_id": 1, "opening_cash": 50, "register_id": reg.json()["id"]})
        self.assertEqual(opened.status_code, 200, opened.text)
        shift_id = opened.json()["id"]
        self.assertEqual(self.c.post(f"/api/shifts/{shift_id}/close", headers=self.h["admin"],
                                     json={"counted_cash": 40, "difference_reason": "ten short", "notes": ""}).status_code, 200)
        self.assertEqual(self.c.post(f"/api/shifts/{shift_id}/reopen", headers=self.h["admin"],
                                     json={"reason": "recount the drawer"}).status_code, 200)
        self.assertEqual(self._row(self._day(), shift_id)["counted_cash"], 40.0)

        # a shift that is closed again but carries no count of its own (a legacy or repaired row) must not blank the
        # preserved count the day already shows
        db = SessionLocal()
        try:
            sh = db.query(Shift).filter(Shift.id == shift_id).first()
            sh.status = "closed"
            db.commit()
        finally:
            db.close()
        self.assertEqual(self.c.post(f"/api/shifts/{shift_id}/reopen", headers=self.h["admin"],
                                     json={"reason": "recount the drawer again"}).status_code, 200)
        row = self._row(self._day(), shift_id)
        self.assertTrue(row.get("reopened"))
        self.assertEqual(row["counted_cash"], 40.0, "the original count survives the second reopen")
        self.assertEqual(row["difference"], -10.0)


if __name__ == "__main__":
    unittest.main()
