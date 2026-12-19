"""A selling price may not move past the shop's limit in one edit without the explicit approval (#1969, #1973).

The import path has held prices to `max_price_change_pct` since it was written; the medicine form's PUT held nothing,
so a pharmacist could take a box from 80.00 to 320.00 in one call with no review line and no refusal. These tests
measure the manual path against the same number, and the review line every edit leaves behind.

Every number here is written by hand: 100.00 -> 320.00 is +220%, and the limit is 25% unless the shop sets another.
"""
import itertools
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_pricecap_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'pricecap.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, MedicinePriceHistory  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

_BARCODES = itertools.count(1)


class PriceChangeNeedsApproval(unittest.TestCase):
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
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    # -- helpers -------------------------------------------------------------------------------------------------
    def new_medicine(self, selling_price=100.0):
        r = self.c.post("/api/medicines", headers=self.h, json={
            "name_en": "Cap Probe", "name_ar": "بروب", "barcode": f"CAP-{next(_BARCODES)}",
            "purchase_price": 50, "selling_price": selling_price})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def put_price(self, medicine_id, price, **extra):
        return self.c.put(f"/api/medicines/{medicine_id}", headers=self.h,
                          json={"selling_price": price, **extra})

    def price_of(self, medicine_id):
        return self.c.get(f"/api/medicines/{medicine_id}", headers=self.h).json()["selling_price"]

    def review_lines(self, medicine_id):
        db = SessionLocal()
        try:
            return [row.details for row in db.query(AuditLog).filter(
                AuditLog.action == "MEDICINE_PRICE_CHANGED", AuditLog.entity_id == str(medicine_id)).all()]
        finally:
            db.close()

    def price_history(self, medicine_id):
        db = SessionLocal()
        try:
            return db.query(MedicinePriceHistory).filter(MedicinePriceHistory.medicine_id == medicine_id).all()
        finally:
            db.close()

    def login(self, username, password):
        r = self.c.post("/api/auth/login", json={"username": username, "password": password})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    def set_limit(self, value):
        r = self.c.put("/api/settings", headers=self.h, json={"settings": {"max_price_change_pct": value}})
        self.assertEqual(r.status_code, 200, r.text)

    # -- tests ---------------------------------------------------------------------------------------------------
    def test_a_move_inside_the_limit_passes(self):
        mid = self.new_medicine()
        r = self.put_price(mid, 110.0)  # 100.00 -> 110.00 is +10%, inside the 25% limit
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.price_of(mid), 110.0)

    def test_a_move_past_the_limit_is_refused_and_the_price_stays(self):
        mid = self.new_medicine()
        r = self.put_price(mid, 320.0)  # 100.00 -> 320.00 is +220%
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["code"], "price_change_needs_approval")
        message = r.json()["detail"]
        self.assertIn("+220.0%", message)
        self.assertIn("25%", message)
        self.assertEqual(self.price_of(mid), 100.0)  # the refusal changed nothing
        self.assertEqual(self.price_history(mid), [])
        self.assertEqual(self.review_lines(mid), [])

    def test_the_approval_switch_lets_it_through_and_writes_the_review_line(self):
        mid = self.new_medicine()
        r = self.put_price(mid, 320.0, allow_large_price_change=True)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.price_of(mid), 320.0)
        lines = self.review_lines(mid)
        self.assertEqual(len(lines), 1, lines)
        # the old figure is written by the column's own type: SQLite hands back 100, PostgreSQL 100.0, and the
        # line is the same line either way - so the parts that carry the decision are asserted, not the float's tail
        self.assertIn("selling_price: 100", lines[0])
        self.assertIn("-> 320.0", lines[0])
        self.assertIn("(+220.0%)", lines[0])
        self.assertIn("[approved above the 25% limit]", lines[0])
        self.assertIn("+220.0%", lines[0])
        self.assertIn("approved above the 25% limit", lines[0])
        db = SessionLocal()
        try:
            row = db.query(AuditLog).filter(AuditLog.action == "MEDICINE_PRICE_CHANGED",
                                            AuditLog.entity_id == str(mid)).one()
            self.assertEqual(row.username, "admin")   # who
            self.assertIsNotNone(row.created_at)      # when
        finally:
            db.close()
        history = self.price_history(mid)
        self.assertEqual([(h.field, Decimal(str(h.old_value)), Decimal(str(h.new_value))) for h in history],
                         [("selling_price", Decimal("100"), Decimal("320"))])

    def test_writing_the_same_price_leaves_no_review_line(self):
        mid = self.new_medicine()
        self.assertEqual(self.put_price(mid, 100.0).status_code, 200)  # same price: no move, no line
        self.assertEqual(self.review_lines(mid), [])
        self.assertEqual(self.price_history(mid), [])

    def test_a_price_with_no_old_price_to_measure_from_needs_the_same_approval(self):
        mid = self.new_medicine(selling_price=0.0)
        r = self.put_price(mid, 40.0)
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(r.json()["code"], "price_change_needs_approval")
        self.assertIn("25%", r.json()["detail"])
        self.assertEqual(self.price_of(mid), 0.0)
        self.assertEqual(self.put_price(mid, 40.0, allow_large_price_change=True).status_code, 200)
        self.assertEqual(self.price_of(mid), 40.0)

    def test_only_the_owner_can_approve_a_move_past_the_limit(self):
        mid = self.new_medicine()
        # a pharmacist may edit a price, but the approval past the limit is not theirs to give
        r = self.c.put(f"/api/medicines/{mid}", headers=self.login("pharmacist", "pharma123"),
                       json={"selling_price": 140.0, "allow_large_price_change": True})  # 100.00 -> 140.00 is +40%
        self.assertEqual(r.status_code, 403, r.text)
        self.assertEqual(r.json()["code"], "price_change_needs_owner")
        self.assertEqual(self.price_of(mid), 100.0)
        self.assertEqual(self.review_lines(mid), [])
        self.assertEqual(self.price_history(mid), [])
        # a cashier cannot reach the medicine edit at all, flag or not
        rc = self.c.put(f"/api/medicines/{mid}", headers=self.login("cashier", "cash123"),
                        json={"selling_price": 140.0, "allow_large_price_change": True})
        self.assertEqual(rc.status_code, 403, rc.text)
        self.assertEqual(self.price_of(mid), 100.0)
        # the owner's own request goes through, and the review line says it was approved
        r = self.put_price(mid, 140.0, allow_large_price_change=True)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.price_of(mid), 140.0)
        lines = self.review_lines(mid)
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("+40.0%", lines[0])
        self.assertIn("approved above the 25% limit", lines[0])

    # -- the refusal a screen can draw without parsing English (#2315 follow-up) ---------------------------------
    def test_the_refusal_carries_the_numbers_and_an_arabic_sentence(self):
        mid = self.new_medicine(110.0)
        r = self.put_price(mid, 154.0)  # 110.00 -> 154.00 is +40%
        self.assertEqual(r.status_code, 422, r.text)
        body = r.json()
        self.assertEqual(body["code"], "price_change_needs_approval")  # the code the screen branches on is unchanged
        self.assertEqual(body["old_price"], 110.0)
        self.assertEqual(body["new_price"], 154.0)
        self.assertAlmostEqual(body["pct"], 40.0, places=1)
        self.assertEqual(body["limit_pct"], 25.0)
        self.assertIn("detail_ar", body)
        self.assertIn("40.0%", body["detail_ar"])
        self.assertIn("25%", body["detail_ar"])
        self.assertNotIn("\n", body["detail_ar"])
        self.assertEqual(self.price_of(mid), 110.0)  # the refusal still changed nothing

    def test_the_arabic_sentence_is_what_an_arabic_client_reads(self):
        mid = self.new_medicine(110.0)
        r = self.c.put(f"/api/medicines/{mid}", headers={**self.h, "Accept-Language": "ar"},
                       json={"selling_price": 154.0})
        self.assertEqual(r.status_code, 422, r.text)
        body = r.json()
        self.assertEqual(body["detail"], body["detail_ar"])  # the dialog is Arabic, not English inside Arabic
        r_en = self.c.put(f"/api/medicines/{mid}", headers={**self.h, "Accept-Language": "en"},
                          json={"selling_price": 154.0})
        self.assertEqual(r_en.status_code, 422, r_en.text)
        self.assertIn("above the 25% limit", r_en.json()["detail"])  # the English default is untouched

    def test_a_move_with_no_old_price_carries_a_null_percentage(self):
        mid = self.new_medicine(selling_price=0.0)
        body = self.put_price(mid, 40.0).json()
        self.assertEqual(body["code"], "price_change_needs_approval")
        self.assertIsNone(body["pct"])  # there is no percentage to report, and null says so
        self.assertEqual(body["old_price"], 0.0)
        self.assertEqual(body["new_price"], 40.0)
        self.assertEqual(body["limit_pct"], 25.0)
        self.assertTrue(body["detail_ar"])

    def test_the_owner_only_refusal_is_arabic_too(self):
        mid = self.new_medicine()
        r = self.c.put(f"/api/medicines/{mid}", headers=self.login("pharmacist", "pharma123"),
                       json={"selling_price": 140.0, "allow_large_price_change": True})
        self.assertEqual(r.status_code, 403, r.text)
        body = r.json()
        self.assertEqual(body["code"], "price_change_needs_owner")  # status and code unchanged
        self.assertTrue(body["detail_ar"])
        self.assertIn("صاحب الصيدلية", body["detail_ar"])
        self.assertEqual(self.price_of(mid), 100.0)

    def test_the_limit_is_the_shop_setting_and_the_edit_answers_to_it(self):
        mid = self.new_medicine()
        self.set_limit("100")
        try:
            r = self.put_price(mid, 150.0)  # +50%: refused at 25%, allowed at the shop's 100%
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(self.price_of(mid), 150.0)
        finally:
            self.set_limit("25")
        # the setting is back where it started, so the same move is refused again
        r = self.put_price(mid, 300.0)  # 150.00 -> 300.00 is +100%
        self.assertEqual(r.status_code, 422, r.text)
        self.assertEqual(self.price_of(mid), 150.0)


if __name__ == "__main__":
    unittest.main()
