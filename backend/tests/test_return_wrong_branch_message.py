"""A refund of another branch's sale says so, instead of asking the cashier to open a shift that will not help.

`SaleReturnCreate` carries no branch: the refund has to come out of the drawer that took the money, in the sale's
branch. When the user works in another branch, the shift lookup failed with 409 `shift_required` and a message about
opening a shift here, which sends them to a screen that cannot fix it (#1726). Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_wrongbranch_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'wrongbranch.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Sale, Shift, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class ReturnWrongBranchMessageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
        cls.c = TestClient(app)
        cls.h = {}
        for name, (user, pwd) in {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": user, "password": pwd})
            assert r.status_code == 200, r.text
            cls.h[name] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.c.post("/api/branches", headers=cls.h["admin"],
                       json={"name_en": "Other", "name_ar": "التاني", "code": "WB-2", "address": "", "phone": "",
                             "manager_name": "", "is_main": False})
        assert r.status_code == 200, r.text
        cls.branch2 = r.json()["id"]
        with SessionLocal() as db:
            admin = db.query(User).filter(User.username == "admin").first()
            b1 = db.query(Branch).first()
            cls.sale_here = cls._sale(db, "WB-HERE", b1.id, admin.id)
            cls.sale_there = cls._sale(db, "WB-THERE", cls.branch2, admin.id)
            db.commit()

    @staticmethod
    def _sale(db, inv, branch_id, user_id):
        s = Sale(invoice_number=inv, branch_id=branch_id, cashier_id=user_id, subtotal=100.0, total_amount=100.0,
                 tax_amount=0.0, total_cost=25.0, status="completed", payment_method="cash",
                 created_at=datetime.combine(clock.today(), datetime.min.time()) + timedelta(hours=10))
        db.add(s)
        db.flush()
        return s.id

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        with SessionLocal() as db:
            for shift in db.query(Shift).filter(Shift.status == "open").all():
                self.c.post(f"/api/shifts/{shift.id}/close", headers=self.h["admin"],
                            json={"counted_cash": 0, "difference_reason": "cleanup", "notes": "",
                                  "close_reason": "cleanup between cases"})

    def _return(self, sale_id, headers):
        return self.c.post(f"/api/sales/{sale_id}/returns", headers=headers,
                           json={"reason": "customer changed their mind",
                                 "items": [{"sale_item_id": 1, "quantity": 1}]})

    def test_another_branchs_sale_says_where_the_refund_has_to_be_made(self):
        r = self._return(self.sale_there, self.h["admin"])
        self.assertEqual(r.status_code, 409, r.text)
        body = r.json()
        self.assertEqual(body["code"], "return_wrong_branch")
        self.assertIn("another branch", body["detail"])
        self.assertIn("drawer that took the money", body["detail"])
        self.assertNotIn("shift_required", body["detail"], "the old wording sent the cashier to a screen that cannot help")

    def test_a_sale_in_the_users_own_branch_still_asks_for_a_shift(self):
        # the same refusal in the user's own branch is honest: opening a drawer there does fix it
        r = self._return(self.sale_here, self.h["admin"])
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "shift_required")
