"""The float carries from one drawer to the next.

Two cashiers on one shop is the normal case: the first counts the drawer and closes, the second opens the same
drawer minutes later. Nothing carried the count across, so a cashier who opened at zero while the previous count
was still in the till closed with a +120 difference that was not a real overage, and the day's reconciliation
reported it as unexplained. The opening screen now knows what the drawer was last counted at, and an opening cash
that differs from it gets a notice naming both figures - a notice, never a refusal: the float may really have gone
to the safe. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_float_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'float.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123")}


class ShiftFloatCarryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="FLOAT-A", name_ar="FLOAT-A", barcode="FLOAT-A", purchase_price=10,
                           selling_price=30, min_stock=0, strips_per_box=3, tablets_per_strip=10,
                           tax_treatment="exempt", tax_reason_code="vat_exempt_medicine")
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="FLOAT-B", quantity=200,
                                 purchase_price=10, selling_price=30,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for name, (user, pwd) in LOGINS.items():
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

    def setUp(self):
        """A case that fails before closing its drawer would otherwise lock the cashier out of every later case."""
        rows = self.c.get("/api/shifts?limit=10", headers=self.h["admin"]).json()
        for row in rows if isinstance(rows, list) else []:
            if row.get("status") == "open":
                self.c.post(f"/api/shifts/{row['id']}/close", headers=self.h["admin"],
                            json={"counted_cash": row.get("expected_cash") or 0, "difference_reason": "", "notes": "",
                                  "close_reason": "cleanup between cases"})

    def _register(self, name):
        r = self.c.post("/api/registers", headers=self.h["admin"], json={"branch_id": 1, "name": name})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def _open(self, register_id, opening_cash):
        r = self.c.post("/api/shifts/open", headers=self.h["cashier"],
                        json={"branch_id": 1, "opening_cash": opening_cash, "register_id": register_id})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _sell(self):
        r = self.c.post("/api/sales", headers=self.h["cashier"],
                        json={"branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
                              "items": [{"medicine_id": self.med_id, "unit": "box", "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _close(self, shift_id, counted, reason=""):
        return self.c.post(f"/api/shifts/{shift_id}/close", headers=self.h["cashier"],
                           json={"counted_cash": counted, "difference_reason": reason, "notes": ""})

    def _current(self):
        r = self.c.get("/api/shifts/current", headers=self.h["cashier"])
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _closed_difference(self, shift_id):
        """The closer's own copy of the close is blind (no expected cash, no variance): the owner reads it."""
        rows = self.c.get("/api/shifts?limit=10", headers=self.h["admin"]).json()
        row = [r for r in rows if r["id"] == shift_id][0]
        return row.get("difference")

    def _day_variance(self):
        r = self.c.get(f"/api/finance/daily-closing?day={clock.today().isoformat()}", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        return float((r.json().get("reconciliation") or {}).get("variance") or 0)

    def _handover(self, register_name):
        """A drawer worked and closed short by ten: 100 opened, one 30 sale, 120 counted."""
        reg = self._register(register_name)
        first = self._open(reg, 100)
        self._sell()
        closed = self._close(first["id"], 120, "ten short at the changeover")
        self.assertEqual(closed.status_code, 200, closed.text)
        return reg, first

    def test_the_next_opener_sees_what_the_last_drawer_counted(self):
        reg, first = self._handover("Float One")
        row = [r for r in self._current()["registers"] if r["id"] == reg][0]
        last = row.get("last_closed")
        self.assertIsNotNone(last, f"the drawer row carries no last count: {row}")
        self.assertEqual(last["counted_cash"], 120.0)
        self.assertEqual(last["shift_id"], first["id"])
        self.assertTrue(last["closed_at"])
        self.assertEqual(set(last["closed_by"]), {"en", "ar"})

    def test_opening_at_the_last_count_carries_the_float_and_closes_clean(self):
        reg, _first = self._handover("Float Two")
        before = self._day_variance()
        second = self._open(reg, 120)
        self.assertNotIn("float_notice", second, "opening at the last count is the expected case and needs no notice")
        self._sell()
        closed = self._close(second["id"], 150)
        self.assertEqual(closed.status_code, 200, closed.text)
        self.assertEqual(self._closed_difference(second["id"]), 0.0, "the drawer holds the float plus today's 30")
        self.assertEqual(self._day_variance() - before, 0.0)

    def test_a_different_opening_gets_a_notice_naming_both_figures(self):
        reg, _first = self._handover("Float Three")
        before = self._day_variance()
        second = self._open(reg, 0)
        notice = second.get("float_notice")
        self.assertIsNotNone(notice, "opening at zero over a counted 120 must say so")
        self.assertEqual(notice["opening_cash"], 0.0)
        self.assertEqual(notice["last_counted_cash"], 120.0)
        self.assertEqual(notice["difference"], -120.0)
        self.assertFalse(notice["blocking"], "the float may have gone to the safe: the shift still opens")
        self.assertEqual(second["status"], "open")
        self._sell()
        closed = self._close(second["id"], 150, "the float was left in the drawer")
        self.assertEqual(closed.status_code, 200, closed.text)
        # the day reports the arithmetic of what the cashier declared, and the notice is the explanation
        self.assertEqual(self._closed_difference(second["id"]), 120.0)
        self.assertEqual(self._day_variance() - before, 120.0)


if __name__ == "__main__":
    unittest.main()
