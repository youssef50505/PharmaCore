"""The returns refusals speak Arabic, and say what to do next (#1641 slice 11).

Every sentence here is read at the counter by the cashier or the pharmacist: a return line with no units, an item that
is not on the invoice, a return that does not exist, a return above the owner's limit that only the owner can decide,
a request that was already decided, a refusal with no reason. Each answered English only. Each now answers Arabic
first, names the way out (add the quantity, pick an item off the invoice, check the number, call the owner, ask for a
fresh return, write the reason, run the return from the till), and keeps the server's English after it in brackets
(#1537's shape).

The sales and the returns here are real ones made through the API, not hand-built rows. Isolated temporary SQLite
database, one per module.
"""
import os
import re
import sys
import tempfile
import unittest
from datetime import date, timedelta
from types import SimpleNamespace
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_return_ar_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'return_ar.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.clock import today as clock_today  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, ReturnApprovalRequest, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core.errors import ApiError  # noqa: E402
from app.modules.pos.returns_service import _wanted_lines  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "shift_manager": ("shift", "shift123"),
          "pharmacist": ("pharmacist", "pharma123"), "assistant": ("assistant", "assist123")}
ARABIC = re.compile(r"[\u0600-\u06FF]")


class ReturnRefusalsSpeakArabic(unittest.TestCase):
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
            if role == "assistant":
                cls.branch = r.json()["user"]["branch_id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    # --- harness -----------------------------------------------------------------------

    def call(self, role, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h[role])

    def assert_arabic(self, r, code, next_word):
        body = r.json()
        self.assertEqual(body.get("code"), code, body)
        detail = body["detail"]
        self.assertTrue(ARABIC.search(detail), f"the counter reads Arabic, the server answered: {detail}")
        self.assertIn(next_word, detail, f"the sentence has to say what to do next ({next_word}): {detail}")
        return detail

    def ensure_shift(self):
        cur = self.call("admin", "GET", "/api/shifts/current").json()
        if cur.get("shift") is None:
            r = self.call("shift_manager", "POST", "/api/shifts/open", {"opening_cash": 2000})
            self.assertEqual(r.status_code, 200, r.text)

    def set_threshold(self, amount):
        r = self.call("admin", "PUT", "/api/settings", {"settings": {"cash_out_approval_threshold": str(amount)}})
        self.assertEqual(200, r.status_code, r.text)

    def make_sale(self, qty=3):
        db = SessionLocal()
        try:
            b = (db.query(MedicineBatch).join(Medicine, Medicine.id == MedicineBatch.medicine_id)
                 .filter(MedicineBatch.branch_id == self.branch, MedicineBatch.status == "active",
                         MedicineBatch.quantity > 10, MedicineBatch.expiry_date > clock_today(),
                         Medicine.requires_prescription == False).first())  # noqa: E712
            med_id = b.medicine_id
        finally:
            db.close()
        body = {"branch_id": self.branch, "items": [{"medicine_id": med_id, "quantity": qty, "unit": "box"}],
                "payment_method": "cash", "amount_paid": 100000}
        r = self.call("assistant", "POST", "/api/sales", body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def big_return_request(self):
        """A no-invoice return above the owner's limit: the till gets a pending request instead of a refusal."""
        self.ensure_shift()
        self.set_threshold(200)
        db = SessionLocal()
        try:
            med = db.query(Medicine).filter(Medicine.is_active.is_(True), Medicine.selling_price > 0).first()
            med_id, price = med.id, float(med.selling_price)
        finally:
            db.close()
        quantity = max(2, int(200 / max(price, 1)) + 1)
        r = self.call("pharmacist", "POST", "/api/returns", {
            "branch_id": self.branch, "refund_method": "cash", "reason": "customer changed their mind",
            "items": [{"medicine_id": med_id, "quantity": quantity, "unit": "box",
                       "batch_number": f"RETARB-{quantity}",
                       "expiry_date": (date.today() + timedelta(days=365)).isoformat()}]})
        self.assertEqual(200, r.status_code, r.text)
        body = r.json()
        self.assertTrue(body.get("pending"), body)
        return body["request_id"]

    # --- the till's own refusals -------------------------------------------------------

    def test_a_return_line_with_no_units_says_to_add_the_quantity(self):
        # Measured while writing this: this sentence is unreachable from the API. ReturnLine.quantity is gt=0, so a
        # zero is refused at the edge with a 422 before the till sees a sentence, and the approval path rebuilds its
        # lines through the same model. The guard is held here as a sentence, not as a behaviour, so whoever decides
        # whether to delete the guard or relax the schema (main's call, not this slice's) starts from a test that
        # already knows what the sentence has to say.
        line = SimpleNamespace(sale_item_id=1, quantity=0, unit="")
        with self.assertRaises(ApiError) as caught:
            _wanted_lines(SimpleNamespace(items=[line]))
        self.assertEqual("return_quantity_invalid", getattr(caught.exception, "code", ""), caught.exception)
        detail = str(caught.exception)
        self.assertTrue(ARABIC.search(detail), f"the counter reads Arabic, the server answered: {detail}")
        self.assertIn("زوّد الكمية", detail, f"the sentence has to say what to do next: {detail}")
        self.assertIn("at least one unit", detail, f"the English is kept: {detail}")

    def test_an_item_that_is_not_on_the_invoice_says_to_pick_one_off_it(self):
        self.ensure_shift()
        first, second = self.make_sale(2), self.make_sale(2)
        body = {"items": [{"sale_item_id": second["items"][0]["id"], "quantity": 1}], "reason": "wrong box"}
        r = self.call("assistant", "POST", f"/api/sales/{first['id']}/returns", body)
        detail = self.assert_arabic(r, "return_item_not_on_invoice", "اختار صنف منها")
        self.assertIn("does not belong to this invoice", detail, f"the English is kept: {detail}")

    def test_a_return_that_does_not_exist_says_to_check_the_number(self):
        r = self.call("admin", "GET", "/api/returns/999999/receipt/pdf")
        detail = self.assert_arabic(r, "return_not_found", "راجع رقم المرتجع")
        self.assertIn("Return not found", detail, f"the English is kept: {detail}")

    def test_a_medicine_with_no_batch_here_says_to_give_the_batch_and_the_expiry(self):
        self.ensure_shift()
        # a medicine the pharmacy just added to the catalogue and has never received: the branch holds no batch of it,
        # which is exactly the state the till has to answer for when a customer brings it back
        made = self.call("admin", "POST", "/api/medicines", {
            "name_en": "Zincoral AR", "name_ar": "زنكورال", "barcode": "RETARB-0001",
            "purchase_price": 10, "selling_price": 20})
        self.assertEqual(200, made.status_code, made.text)
        med_id = made.json()["id"]
        r = self.call("assistant", "POST", "/api/returns", {
            "branch_id": self.branch, "refund_method": "cash", "reason": "customer changed their mind",
            "items": [{"medicine_id": med_id, "quantity": 1, "unit": "box"}]})
        detail = self.assert_arabic(r, "return_batch_required", "اكتب رقم الدفعة")
        self.assertIn("Give a batch number and expiry date", detail, f"the English is kept: {detail}")

    def test_a_refund_of_an_invoice_that_already_has_returns_says_to_use_the_return_screen(self):
        self.ensure_shift()
        sale = self.make_sale(3)
        body = {"items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}], "reason": "wrong box"}
        self.assertEqual(200, self.call("assistant", "POST", f"/api/sales/{sale['id']}/returns", body).status_code)
        r = self.call("admin", "POST", f"/api/sales/{sale['id']}/refund")
        detail = self.assert_arabic(r, "sale_has_returns", "شاشة المرتجع")
        self.assertIn("Use a return for the rest", detail, f"the English is kept: {detail}")

    # --- the owner's decision ----------------------------------------------------------

    def test_a_pharmacist_deciding_says_to_call_the_owner(self):
        request_id = self.big_return_request()
        r = self.call("pharmacist", "POST", f"/api/return-approval-requests/{request_id}/approve", {})
        detail = self.assert_arabic(r, "return_request_decide_forbidden", "كلّم المالك")
        self.assertIn("Only the owner decides", detail, f"the English is kept: {detail}")

    def test_a_request_that_does_not_exist_says_to_check_the_approvals(self):
        r = self.call("admin", "POST", "/api/return-approval-requests/999999/approve", {})
        detail = self.assert_arabic(r, "return_request_not_found", "راجع طلبات الموافقة")
        self.assertIn("Return request not found", detail, f"the English is kept: {detail}")

    def test_a_request_already_decided_says_to_ask_for_a_fresh_one(self):
        request_id = self.big_return_request()
        first = self.call("admin", "POST", f"/api/return-approval-requests/{request_id}/approve", {})
        self.assertEqual(200, first.status_code, first.text)
        r = self.call("admin", "POST", f"/api/return-approval-requests/{request_id}/approve", {})
        detail = self.assert_arabic(r, "return_request_decided", "اعمل طلب مرتجع جديد")
        self.assertIn("was already decided", detail, f"the English is kept: {detail}")

    def test_refusing_without_a_reason_says_to_write_it(self):
        request_id = self.big_return_request()
        r = self.call("admin", "POST", f"/api/return-approval-requests/{request_id}/reject", {"note": "  "})
        detail = self.assert_arabic(r, "return_request_note_required", "اكتب سبب")
        self.assertIn("Say why the return is refused", detail, f"the English is kept: {detail}")

    def _requester_is_gone(self, db, request_id):
        """Write the state the guard defends against: a pending request whose requester row no longer exists.

        Both engines enforce that foreign key, so the row is written around it - the way a restore, or a delete made
        outside the app, leaves it - and the constraint goes back on before the request is approved. The module is
        written against an isolated SQLite file, but on the PostgreSQL shard it runs on the shard's database, so the
        way around the constraint has to be asked of the engine rather than assumed.
        """
        from sqlalchemy import text

        engine_name = db.bind.dialect.name
        if engine_name == "sqlite":
            db.execute(text("PRAGMA foreign_keys=OFF"))
            restore = text("PRAGMA foreign_keys=ON")
        else:
            try:
                # the RI triggers are internal: only a superuser session can step around them for this transaction
                db.execute(text("SET session_replication_role = replica"))
            except Exception as exc:  # noqa: BLE001 - the role depends on how the shard's database was made
                db.rollback()
                self.skipTest(f"this database does not let the test step around the foreign key: {exc}")
            restore = text("SET session_replication_role = DEFAULT")
        gone = db.query(User.id).order_by(User.id.desc()).first()[0] + 1000
        req = db.get(ReturnApprovalRequest, request_id)
        req.requested_by = gone
        db.commit()
        db.execute(restore)
        db.commit()
        self.assertIsNone(db.get(User, gone), "the requester has to be gone for this case to mean anything")
        return gone

    def test_a_request_whose_requester_is_gone_says_to_run_the_return_from_the_till(self):
        request_id = self.big_return_request()
        db = SessionLocal()
        try:
            # the person who asked left the pharmacy after asking: the row keeps their id, the user behind it is gone
            self._requester_is_gone(db, request_id)
        finally:
            db.close()
        r = self.call("admin", "POST", f"/api/return-approval-requests/{request_id}/approve", {})
        detail = self.assert_arabic(r, "return_request_requester_missing", "اعمل المرتجع من التيل")
        self.assertIn("no longer exists", detail, f"the English is kept: {detail}")


if __name__ == "__main__":
    unittest.main()
