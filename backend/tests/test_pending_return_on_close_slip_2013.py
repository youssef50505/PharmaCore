"""A drawer that closes while a return waits for the owner says so on its slip (#2013).

Measured on main before this change, as a pharmacist: a 268.00 return went pending, the shift closed with
`difference 0` and the customer's money still inside it, and the printed slip had no line about the return at all.
The shift that paid it afterwards carried the refund as its own.

Nothing here changes what is allowed or what moves. It changes what the paper says: the slip of the drawer that is
holding the money prints the request and its total, and the drawer that pays it later prints the shift it came from.
Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_pendingreturn_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'pendingreturn.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Medicine, MedicineBatch, SaleReturn, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class PendingReturnOnCloseSlipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            # one medicine at 268.00 with a lot on the shelf, so the sale and the return are both real
            med = Medicine(name_en="EXCHANGE 268", name_ar="دواء", barcode="PR2013", purchase_price=200.0,
                           selling_price=268.0, official_price=268.0, min_stock=0)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="PR2013-L1",
                                 expiry_date=date.today() + timedelta(days=400), quantity=10, initial_quantity=10,
                                 purchase_price=200.0, selling_price=268.0, status="active"))
            db.commit()
            self.med_id = med.id
        finally:
            db.close()
        self.h = login_headers(self.c, {"admin": ("admin", "admin123"),
                                        "pharmacist": ("pharmacist", "pharma123")})

    # -- helpers ---------------------------------------------------------------------------------------------
    def _open(self, role, opening):
        r = self.c.post("/api/shifts/open", headers=self.h[role], json={"branch_id": 1, "opening_cash": opening})
        self.assertEqual(200, r.status_code, r.text)
        return r.json()["id"]

    def _sell(self, role, amount=268.0):
        r = self.c.post("/api/sales", headers=self.h[role], json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": amount,
            "items": [{"medicine_id": self.med_id, "quantity": 1, "unit": "box"}]})
        self.assertEqual(200, r.status_code, r.text)
        body = r.json()
        self.assertAlmostEqual(268.0, body["total_amount"], places=2, msg=body)
        return body

    def _pending_return(self, role, sale):
        line = sale["items"][0]
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h[role], json={
            "items": [{"sale_item_id": line["id"], "quantity": 1, "unit": "box"}], "refund_method": "cash"})
        self.assertEqual(200, r.status_code, r.text)
        body = r.json()
        self.assertTrue(body.get("pending"), f"a return above the limit must wait for the owner: {body}")
        return body

    def _close(self, role, shift_id, counted):
        r = self.c.post(f"/api/shifts/{shift_id}/close", headers=self.h[role],
                        json={"counted_cash": counted, "difference_reason": "", "notes": "",
                              "close_reason": "counted by the owner at the end of the day"})
        self.assertEqual(200, r.status_code, r.text)
        return r.json()

    def _audit(self, action):
        db = SessionLocal()
        try:
            return db.query(AuditLog).filter(AuditLog.action == action).all()
        finally:
            db.close()

    # -- tests -----------------------------------------------------------------------------------------------
    def test_the_slip_of_the_drawer_holding_the_money_prints_the_pending_return(self):
        shift = self._open("pharmacist", 100.0)
        sale = self._sell("pharmacist")
        request = self._pending_return("pharmacist", sale)

        closed = self._close("admin", shift, 368.0)  # 100 float + 268 sale, nothing paid back yet
        slip = closed["slip"]
        pending = slip["pending_returns"]
        self.assertEqual(1, pending["count"], f"the slip must say a return is still waiting: {slip}")
        self.assertAlmostEqual(268.0, pending["total"], places=2)
        self.assertEqual(request["request_id"], pending["items"][0]["id"])
        self.assertEqual(sale["invoice_number"], pending["items"][0]["invoice_number"])
        self.assertAlmostEqual(268.0, pending["items"][0]["amount"], places=2)

        # the money is still owed, so the request survives the close instead of being expired like a cash-out
        db = SessionLocal()
        try:
            from app.models import ReturnApprovalRequest
            self.assertEqual("pending", db.get(ReturnApprovalRequest, request["request_id"]).status)
            self.assertEqual([], db.query(SaleReturn).all(), "a pending return must not write a return")
        finally:
            db.close()

        actions = [row.action for row in self._audit("SHIFT_CLOSED_WITH_PENDING_RETURNS")]
        self.assertEqual(["SHIFT_CLOSED_WITH_PENDING_RETURNS"], actions,
                         "closing over a pending return must be in the audit trail")

    def test_a_shift_with_nothing_pending_says_zero_rather_than_nothing(self):
        shift = self._open("pharmacist", 100.0)
        closed = self._close("admin", shift, 100.0)
        self.assertEqual({"count": 0, "total": 0.0, "items": []}, closed["slip"]["pending_returns"])

    def test_the_shift_that_pays_it_says_which_shift_asked_for_it(self):
        first = self._open("pharmacist", 100.0)
        sale = self._sell("pharmacist")
        request = self._pending_return("pharmacist", sale)
        self._close("admin", first, 368.0)

        second = self._open("admin", 500.0)
        approved = self.c.post(f"/api/return-approval-requests/{request['request_id']}/approve",
                               headers=self.h["admin"], json={"note": "customer swapped it"})
        self.assertEqual(200, approved.status_code, approved.text)

        closed = self._close("admin", second, 232.0)  # 500 float less the 268 the return handed back
        earlier = closed["slip"]["returns_from_earlier_shifts"]
        self.assertEqual(1, len(earlier), f"the paying drawer must name the shift that asked: {closed['slip']}")
        self.assertEqual(first, earlier[0]["from_shift_id"])
        self.assertAlmostEqual(268.0, earlier[0]["amount"], places=2)

        # and the money came off the second drawer, not the one that was already counted and closed
        db = SessionLocal()
        try:
            ret = db.query(SaleReturn).one()
            self.assertEqual(second, ret.shift_id, "the refund belongs to the drawer that paid it")
        finally:
            db.close()
        self.assertEqual({"count": 0, "total": 0.0, "items": []}, closed["slip"]["pending_returns"])


if __name__ == "__main__":
    unittest.main()
