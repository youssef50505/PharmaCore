"""A retried strip or tablet sale must replay the invoice, not be refused as "a different cart".

The till sends the line in the unit it rang (box, strip or tablet) and the sale keeps a split line as tablets, one
ledger rule. The replay check compared the request's unit string with the stored row's, so a strip line came back as
"tablet 12" and the retry was answered 422 idempotency_key_reused: after a dropped connection the cashier tapped
again and got an error for a sale the shop had already booked. Nothing could reach it while every medicine had a pack
of one, so the strip/tablet cart the catalogue now allows is what makes it a live path. Isolated temporary SQLite DB.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_replaypack_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'replaypack.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, Sale, SaleItem, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class SaleReplayPackUnitsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.branch = db.query(Branch).filter(Branch.is_main == True).first().id  # noqa: E712
            med = (db.query(Medicine)
                   .filter(Medicine.strips_per_box > 1, Medicine.tablets_per_strip > 1,
                           Medicine.is_active == True)  # noqa: E712
                   .order_by(Medicine.id).first())
            assert med is not None, "the seeded catalogue must sell at least one medicine by strip"
            cls.med_id = med.id
            cls.pack = max(1, med.strips_per_box or 1) * max(1, med.tablets_per_strip or 1)
            cls.per_strip = max(1, med.tablets_per_strip or 1)
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        cls.c.post("/api/shifts/open", json={"branch_id": cls.branch, "opening_cash": 0}, headers=cls.h)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def priced_line(self, unit, quantity):
        """The price the server says it will charge, so the sale posts without a price_changed refusal."""
        r = self.c.get("/api/sales/line-price", headers=self.h,
                       params={"medicine_id": self.med_id, "branch_id": self.branch,
                               "quantity": quantity, "unit": unit})
        self.assertEqual(r.status_code, 200, r.text)
        q = r.json()
        return {"medicine_id": self.med_id, "quantity": quantity, "unit": unit,
                "unit_price": q["unit_price"], "discount_amount": 0}, q["line_total"]

    # The seeded shop charges 14%, and #2281 makes a stated 0% on a rated shop a refusal (`tax_rate_missing`), not a
    # silent exemption. This file is about the replay, so it states the shop's own rate and pays the tax on top.
    SHOP_TAX_RATE = 14

    def sell(self, line, total, key):
        body = {"branch_id": self.branch, "items": [line], "tax_rate": self.SHOP_TAX_RATE,
                "payment_method": "cash", "amount_paid": round(total * (1 + self.SHOP_TAX_RATE / 100), 2)}
        h = dict(self.h)
        h["Idempotency-Key"] = key
        return self.c.post("/api/sales", headers=h, json=body)

    def stored_rate(self, sale_id):
        """The rate the sold lines actually recorded, so a passing sale cannot hide a silently exempt one."""
        db = SessionLocal()
        try:
            rows = db.query(SaleItem).filter(SaleItem.sale_id == sale_id).all()
            self.assertTrue(rows, "the sale recorded no line at all")
            return [(float(r.tax_rate_pct), r.tax_treatment, r.tax_reason_code) for r in rows]
        finally:
            db.close()

    def assert_recorded_tax(self, sale_id):
        """The sale must record the treatment it was sold under: the shop's 14% on a taxable medicine, or an explicit
        exemption with its reason. A sale that merely succeeds can hide a line that silently kept a 0% it never chose."""
        lines = self.stored_rate(sale_id)
        self.assertTrue(lines, "the sale recorded no line at all")
        # Each line is checked against its own treatment: a cart may mix an exempt line and a taxable one, and those
        # two recording different rates is the rule working, not the lines disagreeing.
        for rate, treatment, reason in lines:
            if treatment == "exempt":
                self.assertEqual(rate, 0.0, "an exempt line recorded a rate")
                self.assertTrue(reason, "an exempt line recorded no reason code")
            else:
                self.assertEqual(rate, float(self.SHOP_TAX_RATE),
                                 "a taxable line did not record the shop's own rate")

    def sales_with_key(self, key):
        db = SessionLocal()
        try:
            return db.query(Sale).filter(Sale.idempotency_key == key).count()
        finally:
            db.close()

    def replay_is_one_sale(self, unit, quantity, key):
        line, total = self.priced_line(unit, quantity)
        first = self.sell(line, total, key)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertNotIn("idempotent-replayed", first.headers)
        again = self.sell(line, total, key)  # the cashier taps again: same cart, same key
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json()["invoice_number"], first.json()["invoice_number"],
                         "the retry must hand back the invoice it already booked")
        self.assertEqual(again.json()["id"], first.json()["id"])
        self.assertEqual(self.sales_with_key(key), 1, "the retry booked a second sale")
        self.assert_recorded_tax(first.json()["id"])
        return first.json()

    def test_a_strip_line_replays_as_the_same_cart(self):
        self.replay_is_one_sale("strip", 1, "replay-strip-1")

    def test_a_tablet_line_replays_as_the_same_cart(self):
        self.replay_is_one_sale("tablet", 3, "replay-tablet-3")

    def test_a_box_line_still_replays_as_the_same_cart(self):
        self.replay_is_one_sale("box", 1, "replay-box-1")

    def test_a_strip_and_a_box_of_the_same_medicine_are_different_carts(self):
        """The pack-aware comparison must not go the other way: a cart that changed is still refused."""
        line, total = self.priced_line("strip", 1)
        first = self.sell(line, total, "replay-changed")
        self.assertEqual(first.status_code, 200, first.text)
        box, box_total = self.priced_line("box", 1)
        self.assert_recorded_tax(first.json()["id"])
        other = self.sell(box, box_total, "replay-changed")
        self.assertEqual(other.status_code, 422, other.text)
        self.assertEqual(other.json()["code"], "idempotency_key_reused")
        self.assertEqual(self.sales_with_key("replay-changed"), 1)


if __name__ == "__main__":
    unittest.main()
