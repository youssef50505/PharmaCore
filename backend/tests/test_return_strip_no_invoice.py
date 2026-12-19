"""Two strips back from a box: the invoice route and the invoice-less route must agree to the piaster.

The invoice-less screen used to offer only box and tablet, so a customer handing back two strips had them recorded as
twenty-four tablets. Now that the screen offers a strip, the two routes have to produce the same money for the same
goods, or the shop has two answers for one counter question. The stock has to agree too: a strip comes back as loose
tablets and closes into a box when the loose tablets make one, never as a whole box per strip.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_stripreturn_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'strip.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, SaleItem, SaleReturn, SaleReturnItem  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class StripBackFromABox(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            # 2 strips of 12 tablets, 36.50 a box: one strip is 18.25, two strips are the box
            med = Medicine(name_en="Panadol", name_ar="بانادول", barcode="STRIP-BACK-1",
                           strips_per_box=2, tablets_per_strip=12, purchase_price=25, selling_price=36.50)
            # a box that holds a single strip is sold by the box, never by the strip
            single = Medicine(name_en="Otrivin", name_ar="أوترivin", barcode="STRIP-BACK-2",
                              strips_per_box=1, tablets_per_strip=12, purchase_price=10, selling_price=20)
            db.add_all([med, single])
            db.flush()
            batch = MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="SB-1", quantity=20, loose_units=0,
                                  purchase_price=25, selling_price=36.50,
                                  expiry_date=clock.today() + timedelta(days=365))
            single_batch = MedicineBatch(medicine_id=single.id, branch_id=1, batch_number="SB-2", quantity=10,
                                         loose_units=0, purchase_price=10, selling_price=20,
                                         expiry_date=clock.today() + timedelta(days=365))
            db.add_all([batch, single_batch])
            db.commit()
            cls.med_id, cls.batch_id = med.id, batch.id
            cls.single_id, cls.single_batch_id = single.id, single_batch.id
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sell_a_box(self, medicine_id=None):
        r = self.c.post("/api/sales", headers=self.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100,
            "items": [{"medicine_id": medicine_id or self.med_id, "quantity": 1, "unit": "box"}]})
        self.assertEqual(r.status_code, 200, r.text)
        with SessionLocal() as db:
            return r.json()["id"], db.query(SaleItem).filter(SaleItem.sale_id == r.json()["id"]).one().id

    def stock(self, batch_id):
        with SessionLocal() as db:
            b = db.query(MedicineBatch).filter(MedicineBatch.id == batch_id).one()
            return b.quantity, b.loose_units or 0

    def test_two_strips_back_refund_the_same_with_or_without_an_invoice(self):
        sale_id, item_id = self.sell_a_box()
        with_invoice = self.c.post(f"/api/sales/{sale_id}/returns", headers=self.h, json={
            "items": [{"sale_item_id": item_id, "quantity": 2, "unit": "strip"}]})
        self.assertEqual(with_invoice.status_code, 200, with_invoice.text)

        self.sell_a_box()
        without_invoice = self.c.post("/api/returns", headers=self.h, json={
            "branch_id": 1, "refund_method": "cash", "reason": "two strips back",
            "items": [{"medicine_id": self.med_id, "quantity": 2, "unit": "strip", "batch_id": self.batch_id}]})
        self.assertEqual(without_invoice.status_code, 200, without_invoice.text)

        invoice_refund = with_invoice.json()["refund_amount"]
        plain_refund = without_invoice.json()["refund_amount"]
        self.assertEqual(invoice_refund, plain_refund,
                         f"the two screens disagree: invoice {invoice_refund}, no invoice {plain_refund}")
        self.assertEqual(round(plain_refund, 2), 36.50)  # two strips are the box price

    def test_a_strip_goes_back_as_loose_tablets_and_closes_into_a_box(self):
        self.sell_a_box()
        boxes_after_sale, loose_after_sale = self.stock(self.batch_id)
        self.assertEqual(loose_after_sale, 0)

        first = self.c.post("/api/returns", headers=self.h, json={
            "branch_id": 1, "refund_method": "cash", "reason": "one strip back",
            "items": [{"medicine_id": self.med_id, "quantity": 1, "unit": "strip", "batch_id": self.batch_id}]})
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(round(first.json()["refund_amount"], 2), 18.25)  # a box of two strips, half of 36.50
        self.assertEqual(self.stock(self.batch_id), (boxes_after_sale, 12),
                         "one strip of twelve tablets must sit as twelve loose tablets, not as a whole box")
        with SessionLocal() as db:
            row = (db.query(SaleReturnItem).join(SaleReturn, SaleReturn.id == SaleReturnItem.return_id)
                   .filter(SaleReturn.id == first.json()["id"]).one())
            self.assertEqual(row.unit, "strip")
            # every printed row has to add up on its own: price x quantity = amount
            self.assertEqual(round(row.unit_price * row.quantity, 2), round(row.amount, 2))

        second = self.c.post("/api/returns", headers=self.h, json={
            "branch_id": 1, "refund_method": "cash", "reason": "the other strip back",
            "items": [{"medicine_id": self.med_id, "quantity": 1, "unit": "strip", "batch_id": self.batch_id}]})
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(round(second.json()["refund_amount"], 2), 18.25)
        self.assertEqual(self.stock(self.batch_id), (boxes_after_sale + 1, 0),
                         "the second strip closes the box: the two loose strips make one whole box again")

    def test_a_box_of_one_strip_is_refused_by_the_strip(self):
        sale_id, item_id = self.sell_a_box(self.single_id)
        refused = self.c.post("/api/returns", headers=self.h, json={
            "branch_id": 1, "refund_method": "cash", "reason": "a strip of a single-strip box",
            "items": [{"medicine_id": self.single_id, "quantity": 1, "unit": "strip",
                       "batch_id": self.single_batch_id}]})
        self.assertEqual(refused.status_code, 400, refused.text)
        self.assertEqual(refused.json()["code"], "return_unit_invalid", refused.text)
        self.assertEqual(self.stock(self.single_batch_id)[0], 9, "a refused return must not move stock")


if __name__ == "__main__":
    unittest.main()
