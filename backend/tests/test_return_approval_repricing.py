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

    def test_a_price_drop_between_request_and_approval_refuses_instead_of_paying_half(self):
        req = self._ask_return(600.0)
        self._set_price(15, approved=True)  # 0.50 a tablet: the same 600 tablets now price at 300.00

        approve = self.c.post(f"/api/return-approval-requests/{req['request_id']}/approve", headers=self.h["admin"], json={})
        self.assertEqual(approve.status_code, 409, f"an approval that would pay a different amount must be refused: {approve.text}")
        detail = approve.json().get("detail", "")
        self.assertIn("600.00", detail, f"the owner must see what they approved: {detail}")
        self.assertIn("300.00", detail, f"and what the return prices at now: {detail}")

        db = SessionLocal()
        try:
            row = db.get(ReturnApprovalRequest, req["request_id"])
            self.assertEqual(row.status, "pending", "a refused approval leaves the request waiting, not decided")
            self.assertIsNone(row.sale_return_id)
            self.assertEqual(db.query(SaleReturn).count(), 0, "no return was executed")
        finally:
            db.close()
        blocked = self._audit("RETURN_APPROVAL_BLOCKED")
        self.assertEqual(len(blocked), 1, "the refusal is recorded where the money decision is recorded")
        self.assertIn("600.00", blocked[0].details or "")
        self.assertIn("300.00", blocked[0].details or "")

    def test_a_price_rise_between_request_and_approval_is_refused_with_both_figures(self):
        req = self._ask_return(600.0)
        self._set_price(300, approved=True)  # 10.00 a tablet: 6000.00 against 600.00 paid

        approve = self.c.post(f"/api/return-approval-requests/{req['request_id']}/approve", headers=self.h["admin"], json={})
        self.assertEqual(approve.status_code, 409, approve.text)
        detail = approve.json().get("detail", "")
        self.assertIn("600.00", detail, "the approved figure is named")
        self.assertIn("6000.00", detail, "and the figure it would pay now")
        self.assertNotIn("return_amount_exceeds_sales", approve.text, "the owner gets a reason, not a raw allowance error")

        db = SessionLocal()
        try:
            row = db.get(ReturnApprovalRequest, req["request_id"])
            self.assertEqual(row.status, "pending")
        finally:
            db.close()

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
