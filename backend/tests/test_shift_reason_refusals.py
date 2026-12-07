"""The two 409s a drawer can raise have to say which field they want, and they are not the same refusal.

Closing a drawer short of Expected asks for `difference_reason`; handing the drawer over short asks for
`difference_reason` too but happens before the drawer changes hands, so it arrives with its own code; an owner
closing somebody else's drawer asks for `close_reason`. Both used to arrive as `reason_required` with one English
sentence, so the till could not tell which box to open (#1721). Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_reasoncodes_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'reasoncodes.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.i18n import translate_detail  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos.shift_read_model import shift_figures  # noqa: E402


class ShiftReasonRefusalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="REASON-A", name_ar="REASON-A", barcode="REASON-A", purchase_price=10,
                           selling_price=30, min_stock=0, strips_per_box=3, tablets_per_strip=10)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="REASON-B", quantity=200,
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

    def _handover(self, shift_id, counted, reason="", to="pharmacist"):
        return self.c.post(f"/api/shifts/{shift_id}/handover", headers=self.h["cashier"],
                           json={"to_user_id": self.uid[to], "counted_cash": counted,
                                 "difference_reason": reason, "notes": ""})

    def _shift(self, shift_id):
        db = SessionLocal()
        try:
            return db.query(Shift).filter(Shift.id == shift_id).first()
        finally:
            db.close()

    def test_closing_short_names_difference_reason(self):
        shift_id = self._open("Reason Close")
        self._sell()
        refused = self._close(shift_id, 100)  # 30.00 short of the 130.00 Expected
        self.assertEqual(refused.status_code, 409, refused.text)
        body = refused.json()
        self.assertEqual(body.get("code"), "reason_required")
        self.assertIn("difference_reason", body["detail"], "the API says which field it wants")
        self.assertIn("expected", body["detail"].lower(), "the refusal says what the count was measured against")
        self.assertEqual(self._shift(shift_id).status, "open", "a refused close must not touch the drawer")

    def test_handing_over_short_has_its_own_code_and_names_difference_reason(self):
        shift_id = self._open("Reason Handover", member_ids=[self.uid["pharmacist"]])
        self._sell()
        refused = self._handover(shift_id, 100)
        self.assertEqual(refused.status_code, 409, refused.text)
        body = refused.json()
        self.assertEqual(body.get("code"), "handover_reason_required")
        self.assertIn("difference_reason", body["detail"])
        self.assertIn("handover", body["detail"].lower())
        db = SessionLocal()
        try:
            self.assertEqual(db.query(Shift).filter(Shift.id == shift_id).first().status, "open",
                             "the drawer does not change hands on a refusal")
        finally:
            db.close()

    def test_the_two_short_count_refusals_read_differently(self):
        shift_id = self._open("Reason Compare", member_ids=[self.uid["pharmacist"]])
        self._sell()
        closed_short = self._close(shift_id, 100).json()
        handed_short = self._handover(shift_id, 100).json()
        self.assertNotEqual(closed_short["code"], handed_short["code"])
        self.assertNotEqual(closed_short["detail"], handed_short["detail"])

    def test_the_owner_closing_another_drawer_names_close_reason(self):
        shift_id = self._open("Reason Owner")
        self._sell()
        refused = self._close(shift_id, 130, who="admin")
        self.assertEqual(refused.status_code, 409, refused.text)
        body = refused.json()
        self.assertEqual(body.get("code"), "close_reason_required")
        self.assertIn("close_reason", body["detail"], "the API says which field it wants")

    def test_the_till_reads_each_refusal_in_arabic(self):
        for english, code in (
            ("reason_required: the count does not match Expected, write why in difference_reason.", "reason_required"),
            ("handover_reason_required: the handover count does not match Expected, write why in "
             "difference_reason before the drawer changes hands.", "handover_reason_required"),
            ("close_reason_required: you are closing someone else's drawer, write why in close_reason.",
             "close_reason_required"),
        ):
            arabic = translate_detail(english)
            self.assertTrue(arabic.startswith(code), arabic)
            self.assertNotEqual(arabic, english, f"{code} has no Arabic")
            self.assertIn("difference_reason" if code != "close_reason_required" else "close_reason", arabic)


if __name__ == "__main__":
    unittest.main()
