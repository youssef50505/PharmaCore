"""The refusals about the drawer the cashier is standing at speak Arabic, and say what to do next.

These are the six a till meets in a working day: no shift open when a sale is rung, a drawer that already has a shift
on it, a shift that is already closed, an operation that needs a closed shift, someone counting a drawer they do not
hold, and the owner closing a drawer they never held without saying why. Each answered English only, and the till shows
the server's detail verbatim.

Every sentence carries the way out - open a shift, close it, call the owner, write the reason - because that is what the
cashier does next; the tests below require the word as well as the Arabic. The server's English is kept after the Arabic
in brackets (#1537's shape). Isolated temporary SQLite database."""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_drawar_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'drawar.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

ARABIC = re.compile(r"[\u0600-\u06FF]")
LOGINS = {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123")}


class DrawerRefusalsSpeakArabic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = db.query(Medicine).filter(Medicine.is_active.is_(True), Medicine.selling_price > 0).first()
            cls.med_id = med.id
            db.commit()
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
        # every test starts with no drawer open, so the shift it needs is the one it opens
        with SessionLocal() as db:
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()

    def open_shift(self, role="cashier"):
        r = self.c.post("/api/shifts/open", headers=self.h[role], json={"branch_id": 1, "opening_cash": 500})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def assert_arabic(self, r, code, next_word):
        body = r.json()
        self.assertEqual(body.get("code"), code, body)
        detail = body["detail"]
        self.assertTrue(ARABIC.search(detail), f"the counter reads Arabic, the server answered: {detail}")
        self.assertIn(next_word, detail, f"the sentence has to say what to do next ({next_word}): {detail}")
        return detail

    def test_ringing_a_sale_with_no_shift_says_to_open_one(self):
        r = self.c.post("/api/sales", headers=self.h["cashier"], json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100,
            "items": [{"medicine_id": self.med_id, "quantity": 1, "unit": "box"}]})
        detail = self.assert_arabic(r, "shift_required", "افتح وردية")
        self.assertIn("Open a shift for this branch before recording a sale", detail,
                      f"the English is kept for an English client: {detail}")

    def test_opening_a_drawer_that_already_has_a_shift_says_to_close_it(self):
        self.open_shift()
        r = self.c.post("/api/shifts/open", headers=self.h["cashier"], json={"branch_id": 1, "opening_cash": 100})
        detail = self.assert_arabic(r, "shift_already_open", "اقفل")
        self.assertIn("already has an open shift", detail, f"the English is kept: {detail}")

    def test_closing_a_shift_that_is_already_closed_says_to_open_a_new_one(self):
        shift_id = self.open_shift()
        r = self.c.post(f"/api/shifts/{shift_id}/close", headers=self.h["cashier"],
                        json={"counted_cash": 500})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.post(f"/api/shifts/{shift_id}/close", headers=self.h["cashier"],
                        json={"counted_cash": 501})
        detail = self.assert_arabic(r, "shift_closed", "افتح وردية")
        self.assertIn("already closed", detail, f"the English is kept: {detail}")

    def test_a_correction_on_an_open_shift_says_to_close_it_first(self):
        shift_id = self.open_shift()
        r = self.c.post(f"/api/shifts/{shift_id}/corrections", headers=self.h["admin"],
                        json={"correction_type": "cash_adjustment", "adjustment_amount": 5, "reason": "float top up"})
        detail = self.assert_arabic(r, "shift_not_closed", "اقفل الوردية")
        self.assertIn("Corrections apply to closed shifts only", detail, f"the English is kept: {detail}")

    def test_counting_someone_elses_drawer_names_who_may_close_it(self):
        shift_id = self.open_shift("admin")  # the owner opens and holds this drawer
        r = self.c.post(f"/api/shifts/{shift_id}/close", headers=self.h["cashier"],
                        json={"counted_cash": 500})
        detail = self.assert_arabic(r, "shift_not_your_drawer", "المالك")
        self.assertIn("Only the opener, a member of this shift, or the owner", detail,
                      f"the English is kept: {detail}")

    def test_the_owner_closing_a_drawer_they_never_held_must_write_why(self):
        shift_id = self.open_shift("cashier")
        r = self.c.post(f"/api/shifts/{shift_id}/close", headers=self.h["admin"], json={"counted_cash": 500})
        detail = self.assert_arabic(r, "close_reason_required", "اكتب")
        self.assertIn("close_reason_required:", detail,
                      f"the code prefix stays in the English half for anything that reads it: {detail}")


if __name__ == "__main__":
    unittest.main()
