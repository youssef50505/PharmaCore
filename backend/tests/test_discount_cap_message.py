"""The cashier discount refusal describes the till, not an approval that does not exist.

`create_sale` refused with "Cashiers cannot apply combined discounts exceeding 10% without pharmacist/admin
approval." Nothing in the sales path implements an approval - no request row, no decision, no audit - so the
sentence promised a route the cashier cannot take. The guard stays; the sentence now says what happens: the till
refuses, and a pharmacist or the owner has to ring it. Isolated temporary SQLite database."""
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_discmsg_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'discmsg.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.i18n import translate_detail  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"cashier": ("cashier", "cash123"), "admin": ("admin", "admin123")}


class DiscountCapMessageTests(unittest.TestCase):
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
        cls.h = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, f"login of {u} failed: {r.status_code} {r.text}"
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        db = SessionLocal()
        try:
            med = db.query(Medicine).filter(Medicine.is_active.is_(True), Medicine.selling_price > 0).first()
            cls.med_id = med.id
            cls.price = float(med.selling_price)
            cls.branch_id = db.query(Branch).first().id
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        r = self.c.post("/api/shifts/open", headers=self.h["cashier"], json={"opening_cash": 500})
        self.assertIn(r.status_code, (200, 400), r.text)  # 400 when the seed already left this drawer open

    def _sale(self, role, discount):
        return self.c.post("/api/sales", headers=self.h[role], json={
            "branch_id": self.branch_id,
            "items": [{"medicine_id": self.med_id, "quantity": 10, "unit": "box"}],
            "payment_method": "cash", "amount_paid": self.price * 10, "discount_amount": discount,
        })

    def test_the_refusal_says_the_till_refuses_and_names_who_must_ring_it(self):
        r = self._sale("cashier", round(self.price * 10 * 0.15, 2))
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json().get("code"), "discount_cap_cashier", r.json())
        detail = r.json()["detail"]
        self.assertNotIn("approval", detail.lower(),
                         f"the message must not promise an approval path that does not exist: {detail}")
        for who in ("pharmacist", "owner"):
            self.assertIn(who, detail, f"the message has to name the {who}: {detail}")
        # The refusal is Arabic on the server now (see test_discount_refusals_speak_arabic.py), so translate_detail
        # leaves it alone - an Arabic detail is never translated twice. This used to assert that the i18n table
        # produced the Arabic for an English detail, which is the design this replaced.
        self.assertTrue(re.search(r"[\u0600-\u06FF]", detail), f"the refusal has an Arabic detail: {detail}")
        self.assertEqual(translate_detail(detail), detail, "an Arabic detail is not translated again")


if __name__ == "__main__":
    unittest.main()
