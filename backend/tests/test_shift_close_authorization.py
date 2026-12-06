"""Only the people who hold the drawer may count it closed.

A pharmacist who was not a member of a shift could close that drawer and the app returned 200, so a cash
difference could be recorded by somebody who never touched the till. The closer is now the person who opened the
drawer, a member of that shift (after a handover, the person holding it), or the owner closing it deliberately
with a written reason; anyone else is refused and the attempt is audited. Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_closeauth_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'closeauth.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Medicine, MedicineBatch, Shift  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos.shift_read_model import shift_figures  # noqa: E402


class ShiftCloseAuthorizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="CLOSEAUTH-A", name_ar="CLOSEAUTH-A", barcode="CLOSEAUTH-A", purchase_price=10,
                           selling_price=30, min_stock=0, strips_per_box=3, tablets_per_strip=10)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="CLOSEAUTH-B", quantity=200,
                                 purchase_price=10, selling_price=30,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h, cls.uid = {}, {}
        for name, (user, pwd) in {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123"),
                                  "pharmacist": ("pharmacist", "pharma123")}.items():
            r = cls.c.post("/api/auth/login", json={"username": user, "password": pwd})
            assert r.status_code == 200, r.text
            cls.h[name] = {"Authorization": f"Bearer {r.json()['access_token']}"}
            cls.uid[name] = cls.c.get("/api/auth/me", headers=cls.h[name]).json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        """A case that fails before closing leaves the cashier in an open drawer and locks every later case out."""
        db = SessionLocal()
        try:
            for shift in db.query(Shift).filter(Shift.status == "open").all():
                expected = float(shift_figures(db, shift)["expected_cash"])
                self.c.post(f"/api/shifts/{shift.id}/close", headers=self.h["admin"],
                            json={"counted_cash": expected, "difference_reason": "", "notes": "",
                                  "close_reason": "cleanup between cases"})
        finally:
            db.close()

    def _open(self, name, member_ids=None):
        reg = self.c.post("/api/registers", headers=self.h["admin"], json={"branch_id": 1, "name": name})
        self.assertEqual(reg.status_code, 200, reg.text)
        body = {"branch_id": 1, "opening_cash": 100, "register_id": reg.json()["id"]}
        if member_ids:
            body["member_ids"] = member_ids
        r = self.c.post("/api/shifts/open", headers=self.h["cashier"], json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def _sell(self):
        r = self.c.post("/api/sales", headers=self.h["cashier"],
                        json={"branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
                              "items": [{"medicine_id": self.med_id, "unit": "box", "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)

    def _close(self, shift_id, counted, who="cashier", reason="", close_reason=None):
        body = {"counted_cash": counted, "difference_reason": reason, "notes": ""}
        if close_reason is not None:
            body["close_reason"] = close_reason
        return self.c.post(f"/api/shifts/{shift_id}/close", headers=self.h[who], json=body)

    def _shift(self, shift_id):
        db = SessionLocal()
        try:
            return db.query(Shift).filter(Shift.id == shift_id).first()
        finally:
            db.close()

    def test_the_opener_closes_their_own_drawer(self):
        shift_id = self._open("Auth Own")
        self._sell()
        closed = self._close(shift_id, 130)
        self.assertEqual(closed.status_code, 200, closed.text)
        self.assertEqual(self._shift(shift_id).status, "closed")

    def test_a_member_closes_after_the_drawer_is_handed_over(self):
        shift_id = self._open("Auth Handover", member_ids=[self.uid["pharmacist"]])
        self._sell()
        handed = self.c.post(f"/api/shifts/{shift_id}/handover", headers=self.h["cashier"],
                             json={"to_user_id": self.uid["pharmacist"], "counted_cash": 130,
                                   "difference_reason": "", "notes": ""})
        self.assertEqual(handed.status_code, 200, handed.text)
        closed = self._close(shift_id, 130, who="pharmacist")
        self.assertEqual(closed.status_code, 200, closed.text)
        self.assertEqual(self._shift(shift_id).status, "closed")

    def test_a_pharmacist_outside_the_shift_is_refused_and_nothing_changes(self):
        shift_id = self._open("Auth Stranger")
        self._sell()
        refused = self._close(shift_id, 130, who="pharmacist")
        self.assertEqual(refused.status_code, 403, refused.text)
        self.assertEqual(refused.json().get("code"), "shift_not_your_drawer")
        row = self._shift(shift_id)
        self.assertEqual(row.status, "open", "a refused close must not touch the drawer")
        self.assertIsNone(row.counted_cash)
        self.assertIsNone(row.closed_at)
        db = SessionLocal()
        try:
            audit = (db.query(AuditLog).filter(AuditLog.action == "SHIFT_CLOSE_REFUSED",
                                               AuditLog.entity_id == str(shift_id)).first())
        finally:
            db.close()
        self.assertIsNotNone(audit, "the attempt is recorded")
        self.assertIn("pharmacist", (audit.details or ""), "the audit names who tried")

    def test_the_owner_closes_someone_elses_drawer_with_a_reason(self):
        shift_id = self._open("Auth Owner")
        self._sell()
        refused = self._close(shift_id, 130, who="admin")
        self.assertEqual(refused.status_code, 409, refused.text)
        self.assertEqual(refused.json().get("code"), "close_reason_required")
        closed = self._close(shift_id, 130, who="admin", close_reason="the cashier left before counting")
        self.assertEqual(closed.status_code, 200, closed.text)
        self.assertEqual(self._shift(shift_id).status, "closed")

    def test_a_member_who_did_not_open_can_close_before_any_handover(self):
        # the message used to say only the person holding the drawer could close it, which is narrower than the guard
        shift_id = self._open("Auth Member Plain", member_ids=[self.uid["pharmacist"]])
        self._sell()
        closed = self._close(shift_id, 130, who="pharmacist")
        self.assertEqual(closed.status_code, 200, closed.text)
        self.assertEqual(self._shift(shift_id).status, "closed")

    def test_the_refusal_names_everyone_who_may_close(self):
        shift_id = self._open("Auth Message")
        self._sell()
        refused = self._close(shift_id, 130, who="pharmacist")
        self.assertEqual(refused.status_code, 403, refused.text)
        detail = refused.json()["detail"]
        for who in ("opener", "member", "owner"):
            self.assertIn(who, detail, f"the message has to name the {who}: {detail}")
        self.assertIn("reason", detail, f"the message has to say the owner needs a reason: {detail}")

    def test_the_refusal_and_its_arabic_name_the_same_people(self):
        from app.core.i18n import translate_detail
        shift_id = self._open("Auth Arabic")
        self._sell()
        refused = self._close(shift_id, 130, who="pharmacist")
        # The refusal is Arabic on the server now (see test_drawer_refusals_speak_arabic.py), so the counter reads it
        # as sent and translate_detail must leave it alone - an Arabic detail is not translated twice. This used to
        # assert the i18n table produced the Arabic, and to look for the table's wording ("حد من الشفت"); the
        # sentence now says "عضو في الوردية", which is the same person named more precisely.
        ar = translate_detail(refused.json()["detail"])
        self.assertEqual(ar, refused.json()["detail"], "an Arabic detail is not translated again")
        for who in ("عضو في الوردية", "المالك"):
            self.assertIn(who, ar, f"the Arabic names {who}: {ar}")

    def test_after_handover_the_original_opener_is_refused_like_a_stranger(self):
        shift_id = self._open("Auth Outgoing", member_ids=[self.uid["pharmacist"]])
        self._sell()
        handed = self.c.post(f"/api/shifts/{shift_id}/handover", headers=self.h["cashier"],
                             json={"to_user_id": self.uid["pharmacist"], "counted_cash": 130,
                                   "difference_reason": "", "notes": ""})
        self.assertEqual(handed.status_code, 200, handed.text)
        refused = self._close(shift_id, 130, who="cashier")
        self.assertEqual(refused.status_code, 403, refused.text)
        self.assertEqual(refused.json().get("code"), "shift_not_your_drawer")
        self.assertEqual(self._shift(shift_id).status, "open")


if __name__ == "__main__":
    unittest.main()
