"""A money refusal at the counter is written for the person reading it: Arabic, with the name and the number.

The till now keeps a server sentence that is already Arabic (#1647), so what the cashier reads is whatever the
service wrote. These are the refusals a pharmacist meets while taking a return, ringing a discount, or closing a
delivery round; each one has to say which medicine and how much, or it sends them to look it up (#1641).
"""
import sys
import unittest
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, CustomerPayment, Expense, Medicine, MedicineBatch, Sale, SaleReturn  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

ARABIC = ("\u0600", "\u06ff")


def has_arabic(text: str) -> bool:
    return any(ARABIC[0] <= ch <= ARABIC[1] for ch in text)


class MoneyRefusalsInArabicTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            now = clock.now()
            for model in (Sale, SaleReturn, CustomerPayment, Expense):
                for row in db.query(model).all():
                    row.created_at = now - timedelta(days=10)
            db.commit()
            cls.customer_id = db.query(Customer).first().id
            panadol = Medicine(name_en="Panadol", name_ar="بانادول", barcode="AR-REF-1", strips_per_box=2,
                               tablets_per_strip=12, purchase_price=25, selling_price=36.50)
            box_only = Medicine(name_en="Augmentin", name_ar="اوجمنتين", barcode="AR-REF-2", strips_per_box=1,
                                tablets_per_strip=12, purchase_price=40, selling_price=60.00)
            db.add(panadol)
            db.add(box_only)
            db.flush()
            for med in (panadol, box_only):
                db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=f"AR-B-{med.id}", quantity=20,
                                     loose_units=0, purchase_price=med.purchase_price, selling_price=med.selling_price,
                                     expiry_date=clock.today() + timedelta(days=365)))
            db.commit()
            cls.panadol_id = panadol.id
            cls.box_only_id = box_only.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}", "Accept-Language": "ar"}
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500})
        assert r.status_code == 200, r.text
        r = cls.c.post("/api/drivers", headers=cls.h, json={"name": "Arabic Driver", "phone": "01000000055"})
        assert r.status_code == 200, r.text
        cls.driver_id = r.json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _sale(self, medicine_id: int, quantity: int = 1, unit: str = "box", **extra) -> dict:
        body = {"branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
                "items": [{"medicine_id": medicine_id, "quantity": quantity, "unit": unit}]}
        body.update(extra)
        r = self.c.post("/api/sales", headers=self.h, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _refusal(self, r) -> str:
        self.assertGreaterEqual(r.status_code, 400, r.text)
        return r.json()["detail"]

    def test_a_return_of_more_than_was_sold_names_the_medicine_and_both_counts(self):
        sale = self._sale(self.panadol_id, 1, "box")  # 24 tablets
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h, json={
            "items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 2, "unit": "box"}], "reason": "probe"})
        detail = self._refusal(r)
        self.assertEqual(r.json()["code"], "return_quantity_exceeds")
        self.assertTrue(has_arabic(detail), detail)
        self.assertIn("بانادول", detail)
        self.assertIn("48", detail, "how many the customer is handing back")
        self.assertIn("24", detail, "how many are still returnable")

    def test_a_strip_handed_back_on_a_box_only_line_says_what_to_hand_back(self):
        sale = self._sale(self.box_only_id, 1, "box")
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h, json={
            "items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1, "unit": "strip"}], "reason": "probe"})
        detail = self._refusal(r)
        self.assertEqual(r.json()["code"], "return_unit_invalid")
        self.assertTrue(has_arabic(detail), detail)
        self.assertIn("اوجمنتين", detail)
        self.assertIn("علبة", detail, "the refusal must say which unit to hand back")

    def test_an_expired_lot_cannot_go_back_to_stock(self):
        # an invoice-less return is the one that carries the batch it would put back, so it is where a customer
        # handing over an out-of-date box meets this refusal
        r = self.c.post("/api/returns", headers=self.h, json={
            "branch_id": 1, "reason": "probe",
            "items": [{"medicine_id": self.panadol_id, "quantity": 1, "unit": "box",
                       "batch_number": "OLD-1", "expiry_date": (clock.today() - timedelta(days=30)).isoformat()}]})
        detail = self._refusal(r)
        self.assertEqual(r.json()["code"], "batch_expired")
        self.assertTrue(has_arabic(detail), detail)
        self.assertIn("بانادول", detail)
        self.assertIn("الصلاحية", detail)

    def test_a_line_discount_above_the_line_says_what_the_line_is_worth(self):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
            "items": [{"medicine_id": self.panadol_id, "quantity": 1, "unit": "box", "discount_amount": 100}]})
        detail = self._refusal(r)
        self.assertEqual(r.json()["code"], "discount_exceeds_line")
        self.assertTrue(has_arabic(detail), detail)
        self.assertIn("بانادول", detail)
        self.assertIn("36.50", detail, "the value of the line, which is the most the discount can be")

    def _delivery_sale(self) -> dict:
        return self._sale(self.panadol_id, 2, "box", payment_method="cash", amount_paid=0, order_type="delivery",
                          collect_at_door=True, driver_id=self.driver_id, customer_id=self.customer_id,
                          customer_address="4 Test St")

    def test_a_driver_cannot_have_collected_more_than_the_bill(self):
        sale = self._delivery_sale()
        self.c.post(f"/api/sales/{sale['id']}/delivery/start", headers=self.h)
        r = self.c.post(f"/api/sales/{sale['id']}/delivery/deliver", headers=self.h,
                        json={"collected_amount": 100})
        detail = self._refusal(r)
        self.assertEqual(r.json()["code"], "delivery_overcollected")
        self.assertTrue(has_arabic(detail), detail)
        self.assertIn("73.00", detail, "the bill")
        self.assertIn("100.00", detail, "what the driver says he collected")

    def test_the_handover_cannot_exceed_what_the_driver_collected(self):
        sale = self._delivery_sale()
        self.c.post(f"/api/sales/{sale['id']}/delivery/start", headers=self.h)
        self.c.post(f"/api/sales/{sale['id']}/delivery/deliver", headers=self.h, json={"collected_amount": 73})
        r = self.c.post(f"/api/sales/{sale['id']}/delivery/remit", headers=self.h, json={"amount": 80})
        detail = self._refusal(r)
        self.assertEqual(r.json()["code"], "remittance_exceeds_collected")
        self.assertTrue(has_arabic(detail), detail)
        self.assertIn("73.00", detail, "what the driver still owes")
        self.assertIn("80.00", detail, "what the counter tried to take")


if __name__ == "__main__":
    unittest.main()
