"""A return window that the shop sets, not one the code invents (#1702).

The default is no limit, so nothing changes for a shop that never sets it. When `returns.window_days` is set and a
return falls outside it, the till says so with the sale's date and the limit, and a pharmacist or the owner can still
take the goods back: a customer with a genuine complaint is not turned away by a setting. Isolated temporary SQLite.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_retwin_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'retwin.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, Sale, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

ARABIC = __import__("re").compile(r"[\u0600-\u06FF]")
LOGINS = {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123"),
          "pharmacist": ("pharmacist", "pharma123")}


class ReturnWindowSetting(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                            Medicine.is_active.is_(True)).first()
            cls.med_id = med.id
            cls.branch_id = db.query(Branch).first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, f"login of {u} failed: {r.status_code} {r.text}"
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        with SessionLocal() as db:
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
        self.c.put("/api/settings", headers=self.h["admin"], json={"settings": {"returns.window_days": "0"}})
        for role in ("cashier", "pharmacist"):
            self.c.post("/api/shifts/open", headers=self.h[role], json={"branch_id": self.branch_id, "opening_cash": 1000})

    def set_window(self, days):
        r = self.c.put("/api/settings", headers=self.h["admin"], json={"settings": {"returns.window_days": str(days)}})
        self.assertEqual(r.status_code, 200, r.text)

    def sell(self, days_ago=0):
        r = self.c.post("/api/sales", headers=self.h["cashier"], json={
            "branch_id": self.branch_id,
            "items": [{"medicine_id": self.med_id, "quantity": 2, "unit": "box"}],
            "payment_method": "cash", "amount_paid": 100000,
        })
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json()
        if days_ago:
            with SessionLocal() as db:
                db.query(Sale).filter(Sale.id == sale["id"]).update(
                    {"created_at": clock.now() - timedelta(days=days_ago)})
                db.commit()
        return sale

    def aged(self, days):
        """The date the sale was stamped with once the test moved it back, on the app's clock."""
        return (clock.now() - timedelta(days=days)).date().isoformat()

    def give_back(self, sale, role="cashier"):
        return self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h[role], json={
            "items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}], "reason": "customer complaint"})

    def test_with_no_setting_an_old_sale_comes_back_without_a_question(self):
        self.set_window(0)
        r = self.give_back(self.sell(days_ago=40))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("window_warning", r.json())

    def test_outside_the_window_the_cashier_is_told_the_date_and_who_can_take_it_back(self):
        self.set_window(14)
        sale = self.sell(days_ago=40)
        r = self.give_back(sale)
        self.assertEqual(r.status_code, 409, r.text)
        body = r.json()
        self.assertEqual(body.get("code"), "return_window_exceeded", body)
        detail = body["detail"]
        self.assertTrue(ARABIC.search(detail), f"the counter reads Arabic, the server answered: {detail}")
        self.assertIn("14", detail, f"the limit is named: {detail}")
        self.assertIn("صيدلي", detail, f"the way out is named: {detail}")
        self.assertIn(self.aged(40), detail, f"the sale's date is named: {detail}")

    def test_a_pharmacist_takes_it_back_and_the_row_says_why(self):
        self.set_window(14)
        sale = self.sell(days_ago=40)
        r = self.give_back(sale, role="pharmacist")
        self.assertEqual(r.status_code, 200, r.text)
        warning = r.json().get("window_warning")
        self.assertTrue(warning, f"the return carries the warning: {r.json()}")
        self.assertTrue(ARABIC.search(warning), f"the warning is Arabic: {warning}")
        self.assertIn("14", warning)
        self.assertIn(self.aged(40), warning)

    def test_inside_the_window_nothing_changes(self):
        self.set_window(14)
        r = self.give_back(self.sell(days_ago=5))
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("window_warning", r.json())


if __name__ == "__main__":
    unittest.main()
