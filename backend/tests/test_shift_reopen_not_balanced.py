"""A drawer reopened after being counted short must not leave the day looking settled.

The day's reconciliation dropped a reopened drawer's counted figures entirely, so a day with a -10 drawer read a
variance of 0.00 and the shift looked like one that was never closed. While the drawer is open again the day says
so, and the figures the cashier counted stay on the row. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_reopenbal_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'reopenbal.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ShiftReopenNotBalancedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="REOPEN-BAL", name_ar="REOPEN-BAL", barcode="REOPEN-BAL", purchase_price=10,
                           selling_price=30, min_stock=0, strips_per_box=3, tablets_per_strip=10)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="REOPEN-BAL-B", quantity=50,
                                 purchase_price=10, selling_price=30,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for name, (user, pwd) in {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": user, "password": pwd})
            assert r.status_code == 200, r.text
            cls.h[name] = {"Authorization": f"Bearer {r.json()['access_token']}"}

        # Deliberate: this file measures the drawer's arithmetic, not VAT. The rate is pinned to zero here
        # instead of inherited from the seed, so the counted cash matches the prices the cases add up.
        assert cls.c.put("/api/settings", headers=cls.h["admin"],
                         json={"settings": {"tax_rate": "0"}}).status_code == 200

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

    def test_a_reopened_drawer_leaves_the_day_open_again_not_balanced(self):
        reg = self.c.post("/api/registers", headers=self.h["admin"], json={"branch_id": 1, "name": "Reopen Bal"})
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
                             json={"counted_cash": 120, "difference_reason": "ten short", "notes": ""})
        self.assertEqual(closed.status_code, 200, closed.text)

        before = self._day()
        self.assertEqual(self._row(before, shift_id)["difference"], -10.0)
        self.assertEqual(before["reconciliation"]["variance"], -10.0)

        # the drawer is recounted as it stands, so 120.00 is the baseline the second close is measured against (#2028)
        reopened = self.c.post(f"/api/shifts/{shift_id}/reopen", headers=self.h["admin"],
                               json={"reason": "the second cashier recounted the drawer", "counted_cash": 120})
        self.assertEqual(reopened.status_code, 200, reopened.text)

        after = self._day()
        row = self._row(after, shift_id)
        rec = after["reconciliation"]
        self.assertEqual(row["status"], "open", "the drawer is open again")
        self.assertTrue(row.get("reopened"), "the day says this drawer is open again, not that it was never closed")
        self.assertFalse(rec["balanced"], "a day with a drawer open again cannot read balanced")
        self.assertEqual(rec.get("reopened_open_count"), 1)
        # the row keeps the count and the variance it was closed on (issue #1190): the day must not read as a drawer
        # that was never counted, while the day's settled totals stay open
        self.assertEqual(row["counted_cash"], 120.0, "the count from the last close stays on the row")
        self.assertEqual(row["difference"], -10.0, "the variance from the last close stays on the row")
        self.assertEqual(rec["counted_cash"], 0.0, "the reopened drawer adds nothing to the day's settled totals")
        # what the cashier counted is still on the record, in the audit entry the reopen wrote
        db = SessionLocal()
        try:
            audit = (db.query(AuditLog).filter(AuditLog.action == "SHIFT_REOPENED", AuditLog.entity_id == str(shift_id))
                     .order_by(AuditLog.id.desc()).first())
        finally:
            db.close()
        self.assertIsNotNone(audit, "the reopen must be in the audit")
        self.assertIn("counted 120", audit.details)
        self.assertIn("difference -10", audit.details)

        # closed again: the variance is the new close, and the day is settled arithmetic again
        again = self.c.post(f"/api/shifts/{shift_id}/close", headers=self.h["cashier"],
                            json={"counted_cash": 120, "difference_reason": "", "notes": ""})
        self.assertEqual(again.status_code, 200, again.text)
        final = self._day()
        frow = self._row(final, shift_id)
        self.assertEqual(frow["difference"], 0.0, "the variance comes from the new close")
        self.assertFalse(frow.get("reopened"))
        self.assertEqual(final["reconciliation"].get("reopened_open_count"), 0)
        # the seeded demo day carries cash outside every drawer, so it never reads balanced here: what matters is
        # that the drawer itself is settled again and nothing is left open
        self.assertEqual(final["reconciliation"]["variance"], 0.0, "the new close settles the drawer's variance")
        self.assertEqual(final["reconciliation"]["open_shifts"], 0)


if __name__ == "__main__":
    unittest.main()
