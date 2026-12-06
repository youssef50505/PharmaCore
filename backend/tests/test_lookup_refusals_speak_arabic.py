"""The refusals about finding a shift, a drawer or a staff member speak Arabic, and say what to do next.

Group C of the drawer family: a shift that is not there or belongs to another branch, a staff member who is unknown,
in another branch or already in a shift, a drawer that is unknown, switched off, unnamed, duplicated or has to be
chosen, and the two-drawer branch that has to be told which one a sale belongs to. Each answered English only. Each
now answers Arabic first, names the way out (refresh the list, pick again, close the other shift, call the owner),
and keeps the server's English after it in brackets (#1537's shape). Isolated temporary SQLite database."""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_lookups_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'lookups.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, Register, Shift, ShiftMember, User  # noqa: E402
from app.core import clock  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

ARABIC = re.compile(r"[\u0600-\u06FF]")
LOGINS = {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123"),
          "pharmacist": ("pharmacist", "pharma123")}


class LookupRefusalsSpeakArabic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.query(Register).delete()
            second = Branch(name_en="Second Branch", name_ar="الفرع الثاني", code="SB-LOOKUP", is_main=False)
            db.add(second)
            db.flush()
            other = User(username="branch2", full_name_en="Sara Adel", full_name_ar="سارة عادل",
                         password_hash=hash_password("branch2pass"), role="cashier", branch_id=second.id)
            db.add(other)
            db.commit()
            cls.second_branch_id = second.id
            cls.other_user_id = other.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        cls.user_id = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, f"login of {u} failed: {r.status_code} {r.text}"
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
            cls.user_id[role] = r.json()["user"]["id"]
            if role == "cashier":
                cls.main_branch_id = r.json()["user"]["branch_id"]
        r = cls.c.post("/api/auth/login", json={"username": "branch2", "password": "branch2pass"})
        assert r.status_code == 200, f"login of branch2 failed: {r.status_code} {r.text}"
        cls.h["branch2"] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert r.json()["user"]["branch_id"] == cls.second_branch_id

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        with SessionLocal() as db:
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.query(Register).delete()
            db.commit()

    def open_shift(self, role="cashier", **extra):
        body = {"branch_id": self.main_branch_id, "opening_cash": 500, **extra}
        r = self.c.post("/api/shifts/open", headers=self.h[role], json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def add_register(self, name):
        r = self.c.post("/api/registers", headers=self.h["admin"],
                        json={"branch_id": self.main_branch_id, "name": name})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def assert_arabic(self, r, code, next_word):
        body = r.json()
        self.assertEqual(body.get("code"), code, body)
        detail = body["detail"]
        self.assertTrue(ARABIC.search(detail), f"the counter reads Arabic, the server answered: {detail}")
        self.assertIn(next_word, detail, f"the sentence has to say what to do next ({next_word}): {detail}")
        return detail

    # --- a shift that cannot be found -------------------------------------------------

    def test_an_unknown_shift_says_to_refresh_the_list(self):
        r = self.c.post("/api/shifts/999999/close", headers=self.h["cashier"], json={"counted_cash": 100})
        detail = self.assert_arabic(r, "shift_not_found", "حدّث")
        self.assertIn("Shift not found", detail, f"the English is kept: {detail}")

    def test_a_shift_from_another_branch_names_who_can_open_that_branch(self):
        r = self.c.post("/api/shifts/open", headers=self.h["branch2"],
                        json={"branch_id": self.second_branch_id, "opening_cash": 100})
        self.assertEqual(r.status_code, 200, r.text)
        shift_id = r.json()["id"]
        r = self.c.post(f"/api/shifts/{shift_id}/close", headers=self.h["cashier"], json={"counted_cash": 100})
        detail = self.assert_arabic(r, "shift_wrong_branch", "كلّم المالك")
        self.assertIn("This shift belongs to another branch", detail, f"the English is kept: {detail}")

    # --- staff -----------------------------------------------------------------------

    def test_an_unknown_staff_member_says_to_pick_from_the_list(self):
        r = self.c.post("/api/shifts/open", headers=self.h["cashier"],
                        json={"branch_id": self.main_branch_id, "opening_cash": 500, "member_ids": [999999]})
        detail = self.assert_arabic(r, "staff_not_found", "اختار موظف")
        self.assertIn("Unknown staff member", detail, f"the English is kept: {detail}")

    def test_a_staff_member_from_another_branch_names_who_can_move_them(self):
        r = self.c.post("/api/shifts/open", headers=self.h["cashier"],
                        json={"branch_id": self.main_branch_id, "opening_cash": 500,
                              "member_ids": [self.other_user_id]})
        detail = self.assert_arabic(r, "staff_wrong_branch", "كلّم المالك")
        self.assertIn("branch2 belongs to another branch", detail, f"the English is kept: {detail}")

    def test_a_staff_member_already_in_a_shift_says_to_close_that_one(self):
        self.open_shift()
        second = self.add_register("Window 2")
        r = self.c.post("/api/shifts/open", headers=self.h["pharmacist"],
                        json={"branch_id": self.main_branch_id, "register_id": second, "opening_cash": 200,
                              "member_ids": [self.user_id["cashier"]]})
        detail = self.assert_arabic(r, "staff_in_open_shift", "اقفل ورديته")
        self.assertIn("is already in an open shift", detail, f"the English is kept: {detail}")

    def test_a_handover_to_an_unknown_person_says_to_pick_another(self):
        shift_id = self.open_shift()
        r = self.c.post(f"/api/shifts/{shift_id}/handover", headers=self.h["cashier"],
                        json={"to_user_id": 999999, "counted_cash": 500})
        detail = self.assert_arabic(r, "staff_not_found", "اختار موظف تاني")
        self.assertIn("Unknown or deactivated staff member", detail, f"the English is kept: {detail}")

    def test_a_handover_to_another_branch_names_who_can_move_them(self):
        shift_id = self.open_shift()
        r = self.c.post(f"/api/shifts/{shift_id}/handover", headers=self.h["cashier"],
                        json={"to_user_id": self.other_user_id, "counted_cash": 500})
        detail = self.assert_arabic(r, "staff_wrong_branch", "كلّم المالك")
        self.assertIn("branch2 belongs to another branch", detail, f"the English is kept: {detail}")

    def test_a_handover_to_someone_busy_says_to_close_their_shift_first(self):
        shift_id = self.open_shift()
        second = self.add_register("Window 2")
        r = self.c.post("/api/shifts/open", headers=self.h["pharmacist"],
                        json={"branch_id": self.main_branch_id, "register_id": second, "opening_cash": 200})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.post(f"/api/shifts/{shift_id}/handover", headers=self.h["cashier"],
                        json={"to_user_id": self.user_id["pharmacist"], "counted_cash": 500})
        detail = self.assert_arabic(r, "staff_in_open_shift", "اقفلها الأول")
        self.assertIn("is already in another open shift", detail, f"the English is kept: {detail}")

    # --- drawers ---------------------------------------------------------------------

    def test_an_unknown_drawer_says_to_refresh_the_list(self):
        r = self.c.post("/api/shifts/open", headers=self.h["cashier"],
                        json={"branch_id": self.main_branch_id, "register_id": 999999, "opening_cash": 500})
        detail = self.assert_arabic(r, "register_not_found", "حدّث")
        self.assertIn("No such drawer in this branch", detail, f"the English is kept: {detail}")

    def test_a_deactivated_drawer_says_to_switch_it_on_or_pick_another(self):
        with SessionLocal() as db:
            reg = Register(branch_id=self.main_branch_id, name="Old Window", is_active=False)
            db.add(reg)
            db.commit()
            reg_id = reg.id
        r = self.c.post("/api/shifts/open", headers=self.h["cashier"],
                        json={"branch_id": self.main_branch_id, "register_id": reg_id, "opening_cash": 500})
        detail = self.assert_arabic(r, "register_inactive", "اختار درج تاني")
        self.assertIn("This drawer is deactivated", detail, f"the English is kept: {detail}")

    def test_a_branch_with_two_drawers_says_to_choose_one(self):
        self.add_register("Window 2")
        self.add_register("Window 3")
        r = self.c.post("/api/shifts/open", headers=self.h["cashier"],
                        json={"branch_id": self.main_branch_id, "opening_cash": 500})
        detail = self.assert_arabic(r, "register_required", "اختار الدرج")
        self.assertIn("more than one drawer", detail, f"the English is kept: {detail}")

    def test_adding_a_drawer_says_only_the_owner_can(self):
        r = self.c.post("/api/registers", headers=self.h["cashier"],
                        json={"branch_id": self.main_branch_id, "name": "Window 2"})
        detail = self.assert_arabic(r, "register_forbidden", "كلّم المالك")
        self.assertIn("Only the owner can add a cash drawer", detail, f"the English is kept: {detail}")

    def test_a_new_drawer_says_to_type_a_name(self):
        r = self.c.post("/api/registers", headers=self.h["admin"],
                        json={"branch_id": self.main_branch_id, "name": "   "})
        detail = self.assert_arabic(r, "register_name_required", "اكتب اسم")
        self.assertIn("Give the drawer a name", detail, f"the English is kept: {detail}")

    def test_a_duplicate_drawer_name_says_to_pick_another(self):
        self.add_register("Window 2")
        r = self.c.post("/api/registers", headers=self.h["admin"],
                        json={"branch_id": self.main_branch_id, "name": "window 2"})
        detail = self.assert_arabic(r, "register_name_taken", "اختار اسم تاني")
        self.assertIn("already exists in this branch", detail, f"the English is kept: {detail}")

    def test_two_open_drawers_say_which_one_the_sale_belongs_to(self):
        first = self.add_register("Window 1")
        second = self.add_register("Window 2")
        r = self.c.post("/api/shifts/open", headers=self.h["cashier"],
                        json={"branch_id": self.main_branch_id, "register_id": first, "opening_cash": 100})
        self.assertEqual(r.status_code, 200, r.text)
        r = self.c.post("/api/shifts/open", headers=self.h["pharmacist"],
                        json={"branch_id": self.main_branch_id, "register_id": second, "opening_cash": 100})
        self.assertEqual(r.status_code, 200, r.text)
        # the owner is a member of neither drawer, so a sale cannot be attributed to one
        with SessionLocal() as db:
            batch = (db.query(MedicineBatch).join(Medicine, Medicine.id == MedicineBatch.medicine_id)
                     .filter(MedicineBatch.branch_id == self.main_branch_id, MedicineBatch.status == "active",
                             MedicineBatch.quantity > 5, MedicineBatch.expiry_date > clock.today(),
                             Medicine.requires_prescription == False).first())  # noqa: E712
            med_id = batch.medicine_id
        r = self.c.post("/api/sales", headers=self.h["admin"],
                        json={"branch_id": self.main_branch_id,
                              "items": [{"medicine_id": med_id, "quantity": 1, "unit": "box"}],
                              "payment_method": "cash", "amount_paid": 100000})
        detail = self.assert_arabic(r, "shift_ambiguous", "اختار درج")
        self.assertIn("More than one drawer is open in this branch", detail, f"the English is kept: {detail}")


if __name__ == "__main__":
    unittest.main()
