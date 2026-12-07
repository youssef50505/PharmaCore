"""Cash handed back on an approved return comes out of a drawer that is actually open, and the owner is told when none is.

The return still executes in the requester's name, but the money leaves the drawer of the person handing it over: the
approver's own open drawer first, then the requester's, then the branch's only open drawer. With several drawers open
and neither of them working in one, the approval is refused with the way out spelled out, instead of asking the owner
to work from a drawer the code then rejects. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_retdrawer_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'retdrawer.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    AuditLog, Medicine, MedicineBatch, ReturnApprovalRequest, SaleReturn, SaleReturnItem, Shift, ShiftMember,
)
from app.modules.platform.seed import seed_database  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "pharmacist": ("shift", "shift123"),
          "cashier": ("cashier", "cash123"), "assistant": ("assistant", "assist123")}


class ReturnApprovalDrawerTests(unittest.TestCase):
    _n = 0
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = Medicine(name_en="DRAWER-600", name_ar="DRAWER-600", barcode="DRAWER-600",
                           purchase_price=10, selling_price=30, min_stock=0, strips_per_box=3, tablets_per_strip=10)
            db.add(med)
            db.flush()
            batch = MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="DRAWER-600-B", quantity=600,
                                 purchase_price=10, selling_price=30,
                                 expiry_date=clock.today() + timedelta(days=300), status="active")
            db.add(batch)
            db.commit()
            cls.med_id = med.id
            cls.batch_id = batch.id  # a standalone return has to name the batch the box came from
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

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        db = SessionLocal()
        try:
            db.query(ReturnApprovalRequest).delete()
            db.query(SaleReturnItem).delete()
            db.query(SaleReturn).delete()
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
        finally:
            db.close()

    def _register(self, name: str) -> int:
        type(self)._n += 1  # register names are unique per branch, so the counter runs across the whole class
        r = self.c.post("/api/registers", headers=self.h["admin"],
                        json={"branch_id": 1, "name": f"{name} {type(self)._n}"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def _open(self, role: str, cash: float = 1000) -> int:
        r = self.c.post("/api/shifts/open", headers=self.h[role],
                        json={"branch_id": 1, "opening_cash": cash, "register_id": self._register(role)})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def _ask_return(self) -> dict:
        """The pharmacist sells 600 tablets, asks for all 600 back (600.00, above the 500 limit), and the request waits."""
        sale = self.c.post("/api/sales", headers=self.h["pharmacist"], json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 600,
            "items": [{"medicine_id": self.med_id, "unit": "tablet", "quantity": 600}],
        })
        self.assertEqual(sale.status_code, 200, sale.text)
        r = self.c.post("/api/returns", headers=self.h["pharmacist"], json={
            "branch_id": 1, "refund_method": "cash", "reason": "customer brought it back",
            "items": [{"medicine_id": self.med_id, "quantity": 600, "unit": "tablet", "batch_id": self.batch_id}],
        })
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertTrue(body.get("pending"), body)
        return body

    def _close(self, role: str, shift_id: int) -> None:
        r = self.c.post(f"/api/shifts/{shift_id}/close", headers=self.h[role],
                        json={"counted_cash": 2600, "difference_reason": "", "notes": ""})
        self.assertEqual(r.status_code, 200, r.text)

    def _approve(self, request_id: int):
        return self.c.post(f"/api/return-approval-requests/{request_id}/approve", headers=self.h["admin"], json={})

    def _paid_from(self, body: dict) -> int:
        db = SessionLocal()
        try:
            ret = db.get(SaleReturn, body["sale_return"]["id"])
            return ret.shift_id
        finally:
            db.close()

    def test_the_approvers_own_drawer_pays_when_the_requester_has_gone_home(self):
        requester_shift = self._open("pharmacist", 2000)
        req = self._ask_return()
        self._close("pharmacist", requester_shift)
        owner_shift = self._open("admin", 500)
        self._open("cashier", 300)  # a second till, so the branch has two drawers open

        approve = self._approve(req["request_id"])
        self.assertEqual(approve.status_code, 200, approve.text)
        self.assertEqual(self._paid_from(approve.json()), owner_shift, "the cash left the approver's own drawer")

        db = SessionLocal()
        try:
            ret = db.get(SaleReturn, approve.json()["sale_return"]["id"])
            self.assertEqual(ret.user_id, self.h and db.query(ReturnApprovalRequest).first().requested_by,
                             "the return still belongs to the pharmacist who asked for it")
            row = db.query(AuditLog).filter(AuditLog.action == "RETURN_APPROVAL_APPROVED").order_by(AuditLog.id.desc()).first()
            self.assertIn(f"drawer #{owner_shift}", row.details or "", f"the audit names the drawer that paid: {row.details}")
            self.assertIn("admin", row.details or "", "and who approved it")
        finally:
            db.close()

    def test_the_requesters_drawer_pays_when_they_are_still_at_the_till(self):
        requester_shift = self._open("pharmacist", 2000)
        req = self._ask_return()
        self._open("cashier", 300)  # two drawers open; the requester is a member of one of them

        approve = self._approve(req["request_id"])
        self.assertEqual(approve.status_code, 200, approve.text)
        self.assertEqual(self._paid_from(approve.json()), requester_shift)

    def test_the_only_open_drawer_in_the_branch_pays_when_neither_of_them_is_in_it(self):
        requester_shift = self._open("pharmacist", 2000)
        req = self._ask_return()
        self._close("pharmacist", requester_shift)
        cashier_shift = self._open("cashier", 300)

        approve = self._approve(req["request_id"])
        self.assertEqual(approve.status_code, 200, approve.text)
        self.assertEqual(self._paid_from(approve.json()), cashier_shift)

    def test_two_drawers_and_neither_of_them_in_one_refuses_with_the_way_out(self):
        requester_shift = self._open("pharmacist", 2000)
        req = self._ask_return()
        self._close("pharmacist", requester_shift)
        self._open("cashier", 300)
        self._open("assistant", 200)

        approve = self._approve(req["request_id"])
        self.assertEqual(approve.status_code, 409, approve.text)
        detail = approve.json().get("detail", "")
        self.assertIn("open a shift", detail.lower(), f"the owner is told what to do: {detail}")
        self.assertIn("close the extra drawers", detail.lower(), detail)

        db = SessionLocal()
        try:
            row = db.get(ReturnApprovalRequest, req["request_id"])
            self.assertEqual(row.status, "pending", "nothing was decided and nothing moved")
            self.assertIsNone(row.sale_return_id)
            self.assertEqual(db.query(SaleReturn).count(), 0)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
