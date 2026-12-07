"""A parked cart's total is a number the cashier says out loud, so it cannot go stale (#1722).

The slip stores the total it was priced at. Nothing refreshed it when the shop's tax rate changed, so the held list
could say 205.20 for a cart that would charge 189.00 - and the cashier quotes the list, not the resume screen.

`estimated_total` keeps meaning what the slip said. Beside it: `current_total` when the row was priced, and
`estimate_stale` on the list, which re-prices the stored lines at today's rate without touching the catalogue. On
resume the two totals are compared and a notice names the difference and the reason. Isolated temporary SQLite.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_heldestimate_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'he.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Shift, ShiftMember, SystemSetting  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class HeldEstimateRecomputed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = Medicine(name_en="HELD-TOTAL", name_ar="إجمالي معلق", barcode="PHC-HELD-TOTAL",
                           purchase_price=50, selling_price=100, min_stock=0, strips_per_box=1, tablets_per_strip=1,
                           tax_treatment="shop", tax_reason_code="shop_default")
            db.add(med)
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login(cls.c, "admin", "admin123")
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500})
        assert r.status_code == 200, r.text
        cls.set_tax("14")

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    @classmethod
    def set_tax(cls, rate):
        db = SessionLocal()
        try:
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = str(rate)
            else:
                db.add(SystemSetting(key="tax_rate", value=str(rate)))
            db.commit()
        finally:
            db.close()

    def _hold(self):
        r = self.c.post("/api/held-invoices", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 0, "discount_amount": 20,
            "items": [{"medicine_id": self.med_id, "quantity": 2, "unit": "box"}],
        })
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def _row(self, held_id):
        r = self.c.get("/api/held-invoices", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return next(x for x in r.json()["held_invoices"] if x["id"] == held_id)

    def test_the_parked_total_is_kept_and_the_list_says_when_it_no_longer_holds(self):
        held_id = self._hold()
        row = self._row(held_id)
        self.assertEqual(row["estimated_total"], 205.2, "180.00 net + 14% tax")
        self.assertFalse(row["estimate_stale"], "the rate has not moved yet")

        self.set_tax("5")
        row = self._row(held_id)
        self.assertEqual(row["estimated_total"], 205.2, "the slip keeps the figure the customer was told")
        self.assertTrue(row["estimate_stale"], "the same cart is 189.00 at 5%: the list must say so")

        self.set_tax("14")  # leave the shop as it was for the other tests

    def test_resume_names_the_two_totals_and_why_it_moved(self):
        held_id = self._hold()
        self.set_tax("5")
        r = self.c.post(f"/api/held-invoices/{held_id}/resume", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["held_invoice"]["estimated_total"], 205.2)
        self.assertEqual(body["held_invoice"]["current_total"], 189.0)
        self.assertTrue(body["held_invoice"]["estimate_changed"])
        self.assertEqual(body["estimate"]["total"], 189.0)
        moved = [n for n in body["notices"] if n["code"] == "held_total_changed"]
        self.assertEqual(len(moved), 1, body["notices"])
        notice = moved[0]
        self.assertFalse(notice["blocking"], "the cashier is told, not stopped: the sale itself is correct")
        self.assertIn("189.00", notice["message_ar"])
        self.assertIn("205.20", notice["message_ar"])
        self.assertIn("5.00", notice["message_ar"], "the reason: the rate it is now")
        self.assertIn("14.00", notice["message_ar"], "the reason: the rate it was parked with")
        self.assertIn("189.00", notice["message_en"])
        self.set_tax("14")

    def test_nothing_is_said_when_nothing_moved(self):
        held_id = self._hold()
        r = self.c.post(f"/api/held-invoices/{held_id}/resume", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertFalse(body["held_invoice"]["estimate_changed"])
        self.assertEqual([n for n in body["notices"] if n["code"] == "held_total_changed"], [])

    def test_the_parked_lines_carry_the_price_the_estimate_used(self):
        held_id = self._hold()
        row = self._row(held_id)
        self.assertEqual(row["items"][0]["unit_price"], 100.0,
                         "a parked line priced at 0.00 cannot agree with the total on the same slip")
        self.assertEqual(row["items"][0]["line_total"], 200.0)


if __name__ == "__main__":
    unittest.main()
