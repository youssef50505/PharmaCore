"""The owner approves a return by one amount, and the drawer pays that amount - or nothing moves.

A stand-alone return above the owner's limit is stored with the total the till quoted (`ReturnApprovalRequest.total`).
Approving it used to rebuild the payload and price the return again from the medicine's current selling price, so a
price change between the request and the approval paid a different figure from the one the owner signed off, and the
audit recorded the old one. The approval now re-quotes first: any difference refuses with both figures named, moves no
money, and leaves a record of why. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_retprice_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'retprice.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    AuditLog, Medicine, MedicineBatch, ReturnApprovalRequest, SaleReturn, SaleReturnItem, Shift, ShiftMember,
)
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "pharmacist": ("shift", "shift123")}


class ReturnApprovalRepricingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            # 3 strips of 10: 30 tablets a box, 30.00 a box, so 1.00 a tablet
            med = Medicine(name_en="REPRICE-600", name_ar="REPRICE-600", barcode="REPRICE-600",
                           purchase_price=10, selling_price=30, min_stock=0, strips_per_box=3, tablets_per_strip=10)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="REPRICE-600-B", quantity=60,
                                 purchase_price=10, selling_price=30,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            cls.med_id = med.id
            # a second medicine with its own sale lines: the mover test needs a FIFO queue nothing else has touched
            med2 = Medicine(name_en="REPRICE-601", name_ar="REPRICE-601", barcode="REPRICE-601",
                            purchase_price=10, selling_price=30, min_stock=0, strips_per_box=3, tablets_per_strip=10)
            db.add(med2)
            db.flush()
            db.add(MedicineBatch(medicine_id=med2.id, branch_id=1, batch_number="REPRICE-601-B", quantity=1200,
                                 purchase_price=10, selling_price=30,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            cls.med2_id = med2.id
            cls.branch_id = 1
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            assert r.status_code == 200, f"login of {u} failed: {r.status_code} {r.text}"
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.put("/api/settings", headers=cls.h["admin"],
                         json={"settings": {"cash_out_approval_threshold": "500"}}).status_code == 200
        opened = cls.c.post("/api/shifts/open", headers=cls.h["pharmacist"], json={"opening_cash": 2000})
        assert opened.status_code in (200, 400), opened.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        db = SessionLocal()
        try:
            db.query(ReturnApprovalRequest).delete()
            db.query(SaleReturnItem).delete()
            db.query(SaleReturn).delete()
            db.query(AuditLog).delete()
            db.commit()
            db.query(Medicine).filter(Medicine.id == self.med_id).update({"selling_price": 30})
            db.commit()
        finally:
            db.close()

    def _sell_600_tablets(self) -> None:
        sale = self.c.post("/api/sales", headers=self.h["pharmacist"], json={
            "branch_id": self.branch_id, "payment_method": "cash", "amount_paid": 600,
            "items": [{"medicine_id": self.med_id, "unit": "tablet", "quantity": 600}],
        })
        self.assertEqual(sale.status_code, 200, sale.text)

    def _ask_return(self, price: float) -> dict:
        """Sell 600 tablets at the quoted price, then ask for all 600 back: above the 500 limit, so it waits."""
        self._sell_600_tablets()
        r = self.c.post("/api/returns", headers=self.h["pharmacist"], json={
            "branch_id": self.branch_id, "refund_method": "cash", "reason": "customer brought the box back",
            "items": [{"medicine_id": self.med_id, "quantity": 600, "unit": "tablet"}],
        })
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertTrue(body.get("pending"), body)
        self.assertAlmostEqual(body["total"], price, places=2)
        return body

    def _set_price(self, price: float, approved: bool = False) -> None:
        body = {"selling_price": price}
        if approved:  # the move is past the limit: only the test that means it asks for the approval
            body["allow_large_price_change"] = True
        r = self.c.put(f"/api/medicines/{self.med_id}", headers=self.h["admin"], json=body)
        self.assertEqual(r.status_code, 200, r.text)

    def _audit(self, action: str) -> list:
        db = SessionLocal()
        try:
            return db.query(AuditLog).filter(AuditLog.action == action).order_by(AuditLog.id.desc()).all()
        finally:
            db.close()

    def test_a_shelf_price_drop_does_not_pay_half_of_what_was_approved(self):
        """A shelf drop is not a mover either: the return pays the sale line, so it pays what was approved (#2784)."""
        req = self._ask_return(600.0)
        self._set_price(15, approved=True)  # 0.50 a tablet on the shelf; the sale line is still 1.00

        approve = self.c.post(f"/api/return-approval-requests/{req['request_id']}/approve", headers=self.h["admin"], json={})
        self.assertEqual(approve.status_code, 200, approve.text)
        self.assertAlmostEqual(approve.json()["sale_return"]["refund_amount"], 600.0, places=2,
                               msg="half the money the owner approved is not what the sale line supports")

    def test_a_shelf_price_rise_does_not_change_what_an_approved_return_pays(self):
        """The shelf moving is not a mover for this route (#2784).

        A return with no invoice behind it pays the sale lines it consumes, not the shelf - #2089 and #2223, and the
        execute path has priced it that way since. The approval used to re-quote off the shelf, so a 600.00 return was
        refused the moment the shelf moved, with nothing actually different about what it would pay.
        """
        req = self._ask_return(600.0)
        self._set_price(300, approved=True)  # 10.00 a tablet on the shelf; the sale line is still 1.00

        approve = self.c.post(f"/api/return-approval-requests/{req['request_id']}/approve", headers=self.h["admin"], json={})
        self.assertEqual(approve.status_code, 200, approve.text)
        self.assertAlmostEqual(approve.json()["sale_return"]["refund_amount"], 600.0, places=2,
                               msg="the drawer pays the figure the owner signed, which is the sale line's")

    def _sell(self, tablets: int, med_id: int = None) -> None:
        sale = self.c.post("/api/sales", headers=self.h["pharmacist"], json={
            "branch_id": self.branch_id, "payment_method": "cash", "amount_paid": 5000,
            "items": [{"medicine_id": med_id or self.med_id, "unit": "tablet", "quantity": tablets}]})
        self.assertEqual(sale.status_code, 200, sale.text)

    def test_an_approval_is_refused_when_another_return_took_the_cheap_line_in_between(self):
        """The guard still refuses when the amount really moved (#2784).

        Two sales at different prices, then one request for all of it: 300 tablets at 1.00 and 300 at 2.00, priced
        at 900.00. A smaller return goes through before the owner decides and takes the cheap line, so the request
        no longer has the money it was priced from. That is a mover, unlike the shelf price, and the approval has to
        refuse with both figures named rather than pay something the owner did not sign.
        """
        self._sell(300, self.med2_id)                     # 1.00 a tablet
        r = self.c.put(f"/api/medicines/{self.med2_id}", headers=self.h["admin"],
                       json={"selling_price": 39, "allow_large_price_change": True})
        self.assertEqual(r.status_code, 200, r.text)     # 1.30 a tablet
        self._sell(300, self.med2_id)                     # 1.30 a tablet
        r = self.c.post("/api/returns", headers=self.h["pharmacist"], json={
            "branch_id": self.branch_id, "refund_method": "cash", "reason": "the whole box came back",
            "items": [{"medicine_id": self.med2_id, "quantity": 600, "unit": "tablet"}]})
        self.assertEqual(r.status_code, 200, r.text)
        req = r.json()
        self.assertTrue(req.get("pending"), req)
        self.assertAlmostEqual(req["total"], 690.0, places=2)  # 300 at 1.00 + 300 at 1.30
        approved_figure = f"{float(req['total']):.2f}"

        first = self.c.post("/api/returns", headers=self.h["pharmacist"], json={
            "branch_id": self.branch_id, "refund_method": "cash", "reason": "a strip came back",
            "items": [{"medicine_id": self.med2_id, "quantity": 300, "unit": "tablet"}]})
        self.assertEqual(first.status_code, 200, first.text)

        approve = self.c.post(f"/api/return-approval-requests/{req['request_id']}/approve",
                              headers=self.h["admin"], json={})
        self.assertEqual(409, approve.status_code, approve.text)
        detail = approve.json().get("detail", "")
        self.assertIn(approved_figure, detail, f"the owner must see what they approved: {detail}")
        db = SessionLocal()
        try:
            row = db.get(ReturnApprovalRequest, req["request_id"])
            self.assertEqual(row.status, "pending", "a refused approval leaves the request waiting, not decided")
        finally:
            db.close()
        self.assertEqual(len(self._audit("RETURN_APPROVAL_BLOCKED")), 1,
                         "the refusal is recorded where the money decision is recorded")

    def test_an_unchanged_price_pays_the_approved_amount_and_the_audit_names_both_figures(self):
        req = self._ask_return(600.0)
        approve = self.c.post(f"/api/return-approval-requests/{req['request_id']}/approve", headers=self.h["admin"], json={})
        self.assertEqual(approve.status_code, 200, approve.text)
        body = approve.json()
        self.assertEqual(body["status"], "approved")
        self.assertAlmostEqual(body["sale_return"]["refund_amount"], 600.0, places=2)

        db = SessionLocal()
        try:
            row = db.get(ReturnApprovalRequest, req["request_id"])
            self.assertEqual(row.status, "approved")
            self.assertEqual(row.sale_return_id, body["sale_return"]["id"])
        finally:
            db.close()
        approved = self._audit("RETURN_APPROVAL_APPROVED")
        self.assertEqual(len(approved), 1)
        details = approved[0].details or ""
        self.assertIn("600.00", details)
        self.assertIn("requested", details.lower(), f"the audit names the paid figure next to the requested one: {details}")


if __name__ == "__main__":
    unittest.main()
