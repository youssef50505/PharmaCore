"""The refusals about who may do what on a shift speak Arabic, and say who to call.

Group B of the drawer family: opening and closing a shift, printing its summary, seeing and recording corrections,
reopening a closed shift, taking cash out, handing the drawer over. Each answered English only. Each now answers Arabic
first, names the way out (call the owner, the manager, the person holding the drawer, or pick another person), and keeps
the server's English after it in brackets (#1537's shape). Isolated temporary SQLite database."""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_shiftperm_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'shiftperm.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

ARABIC = re.compile(r"[\u0600-\u06FF]")
LOGINS = {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123"),
          "pharmacist": ("pharmacist", "pharma123"), "delivery": ("delivery", "deliver123"),
          "assistant": ("assistant", "assist123")}


class ShiftPermissionRefusalsSpeakArabic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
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
        with SessionLocal() as db:
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()

    def open_shift(self, role="cashier"):
        r = self.c.post("/api/shifts/open", headers=self.h[role], json={"branch_id": 1, "opening_cash": 500})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def closed_shift(self):
        shift_id = self.open_shift()
        r = self.c.post(f"/api/shifts/{shift_id}/close", headers=self.h["cashier"], json={"counted_cash": 500})
        self.assertEqual(r.status_code, 200, r.text)
        return shift_id

    def assert_arabic(self, r, code, next_word):
        body = r.json()
        self.assertEqual(body.get("code"), code, body)
        detail = body["detail"]
        self.assertTrue(ARABIC.search(detail), f"the counter reads Arabic, the server answered: {detail}")
        self.assertIn(next_word, detail, f"the sentence has to say what to do next ({next_word}): {detail}")
        return detail

    def test_a_user_who_may_not_open_a_shift_is_told_who_can(self):
        r = self.c.post("/api/shifts/open", headers=self.h["delivery"], json={"branch_id": 1, "opening_cash": 100})
        detail = self.assert_arabic(r, "shift_open_forbidden", "مدير الفرع")
        self.assertIn("You do not have permission to open a shift", detail, f"the English is kept: {detail}")

    def test_a_user_who_may_not_close_a_shift_is_told_who_can(self):
        shift_id = self.open_shift()
        r = self.c.post(f"/api/shifts/{shift_id}/close", headers=self.h["delivery"], json={"counted_cash": 500})
        detail = self.assert_arabic(r, "shift_close_forbidden", "اللي فتحها أو المدير")
        self.assertIn("You are not allowed to close the shift", detail, f"the English is kept: {detail}")

    def test_printing_the_summary_names_who_may_print_it(self):
        shift_id = self.open_shift()
        r = self.c.get(f"/api/shifts/{shift_id}/summary", headers=self.h["assistant"])
        detail = self.assert_arabic(r, "shift_owner_only", "نادي واحد منهم")
        self.assertIn("can print the shift summary", detail, f"the English is kept: {detail}")

    def test_seeing_corrections_names_who_may_see_them(self):
        shift_id = self.open_shift()
        r = self.c.get(f"/api/shifts/{shift_id}/corrections", headers=self.h["assistant"])
        detail = self.assert_arabic(r, "shift_corrections_forbidden", "كلّم المالك")
        self.assertIn("You are not allowed to see shift corrections", detail, f"the English is kept: {detail}")

    def test_recording_a_correction_names_the_owner(self):
        shift_id = self.closed_shift()
        r = self.c.post(f"/api/shifts/{shift_id}/corrections", headers=self.h["pharmacist"],
                        json={"correction_type": "cash_adjustment", "adjustment_amount": 5, "reason": "float"})
        detail = self.assert_arabic(r, "shift_owner_only", "كلّم المالك")
        self.assertIn("Only the owner can record corrections", detail, f"the English is kept: {detail}")

    def test_an_unknown_correction_type_lists_the_ones_there_are(self):
        shift_id = self.closed_shift()
        r = self.c.post(f"/api/shifts/{shift_id}/corrections", headers=self.h["admin"],
                        json={"correction_type": "nonsense", "adjustment_amount": 5, "reason": "float"})
        detail = self.assert_arabic(r, "correction_type_invalid", "استخدم واحد من دول")
        self.assertIn("Unknown correction type", detail, f"the English is kept: {detail}")

    def test_a_correction_without_a_reason_says_to_write_one(self):
        shift_id = self.closed_shift()
        r = self.c.post(f"/api/shifts/{shift_id}/corrections", headers=self.h["admin"],
                        json={"correction_type": "cash_adjustment", "adjustment_amount": 5, "reason": "   "})
        detail = self.assert_arabic(r, "correction_reason_required", "سبب")
        self.assertIn("A correction needs a reason", detail, f"the English is kept: {detail}")

    def test_reopening_a_closed_shift_names_the_owner(self):
        shift_id = self.closed_shift()
        r = self.c.post(f"/api/shifts/{shift_id}/reopen", headers=self.h["pharmacist"],
                        json={"reason": "the count was wrong"})
        detail = self.assert_arabic(r, "shift_owner_only", "كلّم المالك")
        self.assertIn("Only the owner can reopen a closed shift", detail, f"the English is kept: {detail}")

    def test_taking_cash_out_names_who_may_record_it(self):
        shift_id = self.open_shift()
        r = self.c.post(f"/api/shifts/{shift_id}/cash-out", headers=self.h["delivery"],
                        json={"category": "supplies", "amount": 5, "description": "gloves", "reference_no": ""})
        detail = self.assert_arabic(r, "drawer_forbidden", "المدير")
        self.assertIn("not allowed to record drawer payments", detail, f"the English is kept: {detail}")

    def test_handing_the_drawer_over_names_the_holder_or_the_manager(self):
        shift_id = self.open_shift()
        r = self.c.post(f"/api/shifts/{shift_id}/handover", headers=self.h["delivery"],
                        json={"to_user_id": 1, "counted_cash": 500, "difference_reason": "", "notes": ""})
        detail = self.assert_arabic(r, "drawer_forbidden", "اللي ماسك الدرج أو المدير")
        self.assertIn("not allowed to hand over the drawer", detail, f"the English is kept: {detail}")

    def test_handing_over_to_yourself_says_to_pick_someone_else(self):
        shift_id = self.open_shift()
        me = self.c.get("/api/auth/me", headers=self.h["cashier"]).json()["id"]
        r = self.c.post(f"/api/shifts/{shift_id}/handover", headers=self.h["cashier"],
                        json={"to_user_id": me, "counted_cash": 500, "difference_reason": "", "notes": ""})
        detail = self.assert_arabic(r, "handover_same_user", "شخص تاني")
        self.assertIn("Choose another person to take the drawer", detail, f"the English is kept: {detail}")


if __name__ == "__main__":
    unittest.main()
