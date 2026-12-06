"""Merging two cards of the same person: admin only, previewed first, one audited copy of both.

The pharmacist ends up with the same customer twice (a mistyped number, an import, a cashier in a hurry).
Deleting one of them is impossible once it holds invoices, so the two have to be joined: the invoices,
payments, insurance and points move to the card that stays, the other card is set inactive, and the whole
thing is recorded in one audit line that keeps a copy of both cards as they were.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_custmerge_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'merge.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Customer, CustomerPayment, Sale, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class CustomersMergeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.add(User(username="pharm", full_name_en="pharm", full_name_ar="pharm",
                        password_hash=hash_password("pw12345678"), role="pharmacist", branch_id=1, is_active=True))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = cls.login("admin", "admin123")
        cls.pharm = cls.login("pharm", "pw12345678")
        cls.n = 0

    @classmethod
    def login(cls, u, p):
        r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def mk(self, name="Same Person"):
        type(self).n += 1
        body = {"name_en": f"{name}{self.n}", "phone": f"0155000{self.n:04d}", "address": "Cairo"}
        r = self.c.post("/api/customers", headers=self.admin, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def sale(self, cid, invoice="M-1", total=100):
        db = SessionLocal()
        try:
            db.add(Sale(invoice_number=f"{invoice}-{cid}", branch_id=1, cashier_id=1, customer_id=cid,
                        subtotal=total, total_amount=total, amount_paid=total, payment_method="cash",
                        status="completed"))
            db.commit()
        finally:
            db.close()

    def payment(self, cid, amount=5):
        db = SessionLocal()
        try:
            db.add(CustomerPayment(customer_id=cid, branch_id=1, user_id=1, amount=amount, method="cash", note=""))
            db.commit()
        finally:
            db.close()

    def set_money(self, cid, debt=None, points=None):
        db = SessionLocal()
        try:
            row = db.get(Customer, cid)
            if debt is not None:
                row.debt_balance = debt
            if points is not None:
                row.loyalty_points = points
            db.commit()
        finally:
            db.close()

    def card(self, cid):
        db = SessionLocal()
        try:
            row = db.get(Customer, cid)
            return {"is_active": bool(row.is_active), "debt": float(row.debt_balance or 0), "points": row.loyalty_points}
        finally:
            db.close()

    def preview(self, source, target, headers=None):
        return self.c.post("/api/customers/merge/preview", headers=headers or self.admin,
                           json={"source_id": source, "target_id": target})

    def do_merge(self, source, target, snapshot, headers=None):
        return self.c.post("/api/customers/merge", headers=headers or self.admin,
                           json={"source_id": source, "target_id": target, "snapshot": snapshot})

    # --- who may merge -----------------------------------------------------------------------------

    def test_TC_CUST_MRG_01_a_pharmacist_cannot_preview_or_merge(self):
        a, b = self.mk(), self.mk()
        self.assertEqual(self.preview(a["id"], b["id"], self.pharm).status_code, 403)
        r = self.do_merge(a["id"], b["id"], "x", self.pharm)
        self.assertEqual(r.status_code, 403, r.text)

    # --- the preview -------------------------------------------------------------------------------

    def test_TC_CUST_MRG_02_the_preview_shows_both_cards_and_what_moves(self):
        a, b = self.mk("Mona"), self.mk("Mona")
        self.sale(a["id"], "INV")
        self.payment(a["id"])
        self.set_money(a["id"], debt=250, points=30)
        self.set_money(b["id"], debt=100, points=5)
        r = self.preview(a["id"], b["id"])
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(body["source"]["id"], a["id"])
        self.assertEqual(body["target"]["id"], b["id"])
        self.assertEqual(body["moves"]["invoices"], 1)
        self.assertEqual(body["moves"]["payments"], 1)
        self.assertAlmostEqual(body["after"]["debt"], 350.0, places=2)
        self.assertEqual(body["after"]["points"], 35)
        self.assertTrue(body["snapshot"])

    def test_TC_CUST_MRG_03_a_preview_of_the_same_card_twice_is_refused(self):
        a = self.mk()
        r = self.preview(a["id"], a["id"])
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json().get("code"), "customer_merge_same_card")

    def test_TC_CUST_MRG_04_an_unknown_card_is_404(self):
        a = self.mk()
        self.assertEqual(self.preview(a["id"], 999999).status_code, 404)

    # --- the merge ---------------------------------------------------------------------------------

    def test_TC_CUST_MRG_05_the_merge_moves_everything_and_leaves_the_source_inactive(self):
        a, b = self.mk("Mona"), self.mk("Mona")
        self.sale(a["id"], "INV")
        self.payment(a["id"])
        self.set_money(a["id"], debt=250, points=30)
        self.set_money(b["id"], debt=100, points=5)
        snap = self.preview(a["id"], b["id"]).json()["snapshot"]
        r = self.do_merge(a["id"], b["id"], snap)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json().get("status"), "merged")
        src, tgt = self.card(a["id"]), self.card(b["id"])
        self.assertFalse(src["is_active"])          # the duplicate card is out of the way, not deleted
        self.assertAlmostEqual(src["debt"], 0.0, places=2)
        self.assertTrue(tgt["is_active"])
        self.assertAlmostEqual(tgt["debt"], 350.0, places=2)
        self.assertEqual(tgt["points"], 35)
        # the invoices moved with the person, so the card that stays shows them
        inv = self.c.get(f"/api/customers/{b['id']}/purchases", headers=self.admin)
        self.assertEqual(inv.status_code, 200, inv.text)
        self.assertEqual(len(inv.json()), 1, inv.text)

    def test_TC_CUST_MRG_06_a_card_that_changed_since_the_preview_is_not_merged(self):
        a, b = self.mk("Mona"), self.mk("Mona")
        self.set_money(a["id"], debt=250)
        snap = self.preview(a["id"], b["id"]).json()["snapshot"]
        self.set_money(a["id"], debt=400)  # someone took a payment while the admin was reading the preview
        r = self.do_merge(a["id"], b["id"], snap)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json().get("code"), "customer_merge_stale")
        self.assertTrue(self.card(a["id"])["is_active"])
        self.assertAlmostEqual(self.card(b["id"])["debt"], 0.0, places=2)

    def test_TC_CUST_MRG_07_one_audit_line_keeps_a_copy_of_both_cards(self):
        a, b = self.mk("Mona"), self.mk("Mona")
        self.set_money(a["id"], debt=250)
        snap = self.preview(a["id"], b["id"]).json()["snapshot"]
        self.do_merge(a["id"], b["id"], snap)
        db = SessionLocal()
        try:
            rows = db.query(AuditLog).filter(AuditLog.action == "CUSTOMER_MERGED",
                                            AuditLog.entity_id == str(a["id"])).all()
            self.assertEqual(len(rows), 1)
            details = rows[0].details
            self.assertIn(str(a["id"]), details)
            self.assertIn(str(b["id"]), details)
            self.assertIn(a["phone"], details)   # the card as it was, not only its id
            self.assertEqual(rows[0].username, "admin")  # who merged whom
        finally:
            db.close()

    def test_TC_CUST_MRG_08_a_merge_without_a_preview_is_refused(self):
        a, b = self.mk(), self.mk()
        r = self.do_merge(a["id"], b["id"], "")
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json().get("code"), "customer_merge_preview_required")
        self.assertTrue(self.card(a["id"])["is_active"])

    def test_TC_CUST_MRG_09_an_already_inactive_source_is_refused(self):
        a, b = self.mk(), self.mk()
        self.sale(a["id"], "INV")
        db = SessionLocal()
        try:
            db.get(Customer, a["id"]).is_active = False
            db.commit()
        finally:
            db.close()
        r = self.preview(a["id"], b["id"])
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json().get("code"), "customer_merge_inactive_card")


if __name__ == "__main__":
    unittest.main()
