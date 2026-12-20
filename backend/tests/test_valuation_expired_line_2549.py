"""#2549 - expired stock is its own line in the valuation, and the total ties to account 1200.

The overview summed only batches that were active and unexpired, while account 1200 carried every batch at cost: on
the demo shop that was 140,230.00 on the screen against 141,294.00 in the ledger, 1,064.00 of expired stock sitting
on the books and off the screen. The decision (recorded on the issue) is not to write expired stock off - destroying
stock is a physical act a pharmacist does on a day - and not to hide it either: the overview reports active stock,
expired stock and the total, and the total is the figure that ties to 1200.

No ledger entry is involved here and none may be: this change only stops the screen from subtracting stock the books
still carry.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_expiredline_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'expiredline.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, Supplier  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

TODAY = clock.today()


class ExpiredStockLine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
        cls.c = TestClient(app)
        login = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()
        cls.h = {"Authorization": "Bearer " + login["access_token"]}
        opened = cls.c.post("/api/shifts/open", json={"branch_id": 1, "opening_cash": 0.0}, headers=cls.h)
        assert opened.status_code in (200, 201), opened.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _valuation(self):
        r = self.c.get("/api/inventory/overview", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["valuation"]

    def _inventory_in_the_ledger(self):
        r = self.c.get(f"/api/ledger/balance-sheet?as_of={TODAY.isoformat()}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return next(row for row in r.json()["assets"] if row["code"] == "1200")["amount"]

    def test_the_three_figures_add_up_and_the_total_is_account_1200(self):
        v = self._valuation()
        for key in ("cost_value", "expired_cost_value", "non_sellable_cost_value", "cost_value_total"):
            self.assertIn(key, v, f"the valuation has to state {key}: {v}")
        self.assertAlmostEqual(v["cost_value"] + v["expired_cost_value"] + v["non_sellable_cost_value"],
                               v["cost_value_total"], places=2,
                               msg=f"the three states have to be the whole of the total: {v}")
        self.assertAlmostEqual(v["cost_value_total"], self._inventory_in_the_ledger(), places=2,
                               msg=f"the screen's total and account 1200 are one figure, not two: {v}")

    def test_the_demo_shop_carries_expired_stock_and_it_is_not_dropped(self):
        v = self._valuation()
        self.assertGreater(v["expired_cost_value"], 0,
                           "the demo seed holds expired batches: the line has to show them instead of dropping them")
        self.assertGreater(v["cost_value_total"], v["cost_value"],
                           "the total is the active figure plus what the shop cannot sell, never the active figure")

    def test_each_line_is_the_rows_it_claims_to_count(self):
        """Hand-worked from the batches themselves, not read back from the same query: every expired lot's
        (quantity + loose/tablets-per-box) * purchase_price has to be on the expired line, and no live lot may be."""
        v = self._valuation()
        db = SessionLocal()
        try:
            rows = (db.query(MedicineBatch, Medicine)
                    .join(Medicine, Medicine.id == MedicineBatch.medicine_id).all())
            expected_active = expected_expired = 0.0
            for batch, med in rows:
                if batch.quantity <= 0 and batch.loose_units <= 0:
                    continue
                tpb = med.tablets_per_box() if hasattr(med, "tablets_per_box") else None
                if tpb is None:
                    tpb = (med.strips_per_box or 1) * (med.tablets_per_strip or 1)
                cost = (batch.quantity + batch.loose_units * 1.0 / (tpb or 1)) * float(batch.purchase_price or 0)
                expired = batch.status != "active" or batch.expiry_date <= TODAY
                if expired or not med.is_active:
                    expected_expired += cost
                else:
                    expected_active += cost
        finally:
            db.close()
        self.assertAlmostEqual(expected_expired, v["expired_cost_value"], places=2,
                               msg="the expired line is the expired lots' own cost, worked out row by row")
        self.assertAlmostEqual(expected_active, v["cost_value"], places=2,
                               msg="the active line is the live lots' own cost, worked out row by row")

    def test_a_transfer_on_the_road_is_its_own_line_and_the_four_add_up_to_1200(self):
        """Shipped and not received, the goods are in no batch row while 1200 still carries them (#2516), so the
        total is not the ledger figure on its own: the four lines the screen prints have to add up to it."""
        v = self._valuation()
        self.assertAlmostEqual(
            v["cost_value"] + v["expired_cost_value"] + v["non_sellable_cost_value"] + v["in_transit_cost_value"],
            self._inventory_in_the_ledger(), places=2,
            msg=f"active + expired + not sellable + in transit is account 1200: {v}")

        shipped = self._ship_two_boxes()
        on_road = self._valuation()
        self.assertEqual(1, on_road["in_transit_transfers"], on_road)
        self.assertGreater(on_road["in_transit_cost_value"], 0, "the goods on the road are worth what they cost")
        self.assertAlmostEqual(
            on_road["cost_value"] + on_road["expired_cost_value"] + on_road["non_sellable_cost_value"]
            + on_road["in_transit_cost_value"],
            self._inventory_in_the_ledger(), places=2,
            msg=f"mid-transfer the four lines still add up to 1200: {on_road}")
        self.assertAlmostEqual(on_road["cost_value_total_with_in_transit"],
                               self._inventory_in_the_ledger(), places=2,
                               msg="the figure the screen prints as the total is 1200")
        self.assertAlmostEqual(on_road["cost_value_total_with_in_transit"],
                               on_road["cost_value_total"] + on_road["in_transit_cost_value"], places=2,
                               msg="and it is the four lines added up")

        self.c.post(f"/api/transfers/{shipped['id']}/receive", headers=self.h)
        after = self._valuation()
        self.assertEqual(0.0, after["in_transit_cost_value"], "the goods are on a shelf again")
        self.assertAlmostEqual(after["cost_value_total"], self._inventory_in_the_ledger(), places=2)
        self.assertAlmostEqual(after["cost_value_total_with_in_transit"], self._inventory_in_the_ledger(), places=2)

    def _ship_two_boxes(self):
        """Buy two boxes of a medicine of this test's own and ship them to a second branch: stock the demo seed
        already carries belongs to other tests' figures."""
        db = SessionLocal()
        try:
            med = Medicine(name_en="TRANSIT-LINE", name_ar="دواء الطريق", barcode="TRANSIT-LINE",
                           purchase_price=40.0, selling_price=100.0, min_stock=0)
            db.add(med)
            db.add(Branch(name_en="Second Branch", name_ar="فرع تاني", code="BR-2", is_main=False))
            db.commit()
            self.medicine_id = med.id
            self.supplier_id = db.query(Supplier).first().id
            self.branch_id = db.query(Branch).filter(Branch.code == "BR-2").one().id
        finally:
            db.close()
        po = self.c.post("/api/purchases", headers=self.h, json={
            "supplier_id": self.supplier_id, "branch_id": 1,
            "items": [{"medicine_id": self.medicine_id, "quantity_ordered": 6, "unit_cost": 40.0}],
        }).json()
        row = next(p for p in self.c.get("/api/purchases", headers=self.h, params={"limit": 20}).json()
                   if p["id"] == po["id"])
        received = self.c.post(f"/api/purchases/{po['id']}/receive", headers=self.h, json={"items": [{
            "item_id": row["items"][0]["id"], "quantity_received": 6, "batch_number": "TRANSIT-1",
            "expiry_date": (TODAY + timedelta(days=400)).isoformat(),
        }]})
        assert received.status_code in (200, 201), received.text
        shipped = self.c.post("/api/transfers/ship", headers=self.h, json={
            "from_branch_id": 1, "to_branch_id": self.branch_id, "medicine_id": self.medicine_id,
            "quantity": 2, "unit": "box",
        })
        assert shipped.status_code in (200, 201), shipped.text
        return shipped.json()


if __name__ == "__main__":
    unittest.main()
