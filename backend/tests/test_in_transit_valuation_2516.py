"""Stock on a transfer that is still on the road is worth what it cost, on every figure that claims to value stock (#2516).

Shipping takes the goods out of the source batch and receiving writes them into a batch at the destination, so in
between they exist in no batch row. The ledger never moves the value - transfer_out and transfer_in net to nothing -
so 1200 keeps carrying it while the valuation, the inventory report and the transfers screen all said nothing about
it. Measured on the order in the issue: 1200 at 240.00, valuation at 160.00, and no line anywhere to explain 80.00.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_transit_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'transit.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, StockTransfer, Supplier, User  # noqa: E402
from app.modules.analytics.report_export import ExportRequest, _inventory_sheet  # noqa: E402
from app.modules.inventory.transit_service import _serialize  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class InTransitValuation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="PANDOL", name_ar="بنادول", barcode="QC-TRANSIT", purchase_price=40.0,
                           selling_price=100.0, min_stock=0, strips_per_box=3, tablets_per_strip=10)
            db.add(med)
            db.add(Supplier(name_en="Nile Pharma", name_ar="النيل فارما", phone="01000000009", address="Cairo"))
            db.add(Branch(name_en="Second Branch", name_ar="فرع تاني", code="BR-2", is_main=False))
            db.commit()
            cls.medicine_id = med.id
            cls.supplier_id = db.query(Supplier).filter(Supplier.phone == "01000000009").one().id
            cls.branch_id = db.query(Branch).filter(Branch.code == "BR-2").one().id
        finally:
            db.close()
        cls.c = TestClient(app)
        token = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]
        cls.h = {"Authorization": f"Bearer {token}"}
        cls.c.put("/api/settings", headers=cls.h, json={"settings": {"tax_rate": "14"}})
        cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0})
        cls._buy(6, 40.0)

    # ----- the shop's own figures
    @classmethod
    def _buy(cls, qty, cost):
        po = cls.c.post("/api/purchases", headers=cls.h, json={
            "supplier_id": cls.supplier_id, "branch_id": 1,
            "items": [{"medicine_id": cls.medicine_id, "quantity_ordered": qty, "unit_cost": cost}],
        }).json()
        row = next(p for p in cls.c.get("/api/purchases", headers=cls.h, params={"limit": 20}).json() if p["id"] == po["id"])
        cls.c.post(f"/api/purchases/{po['id']}/receive", headers=cls.h, json={"items": [{
            "item_id": row["items"][0]["id"], "quantity_received": qty, "batch_number": "P-1",
            "expiry_date": (clock.today() + timedelta(days=400)).isoformat(),
        }]})

    def valuation(self, branch_id=None):
        params = {"branch_id": branch_id} if branch_id else {}
        return self.c.get("/api/inventory/overview", headers=self.h, params=params).json()["valuation"]

    def inventory_1200(self):
        day = clock.today().isoformat()
        tb = self.c.get("/api/ledger/trial-balance", headers=self.h,
                        params={"date_from": day, "date_to": day}).json()
        return round(next(a["balance"] for a in tb["accounts"] if a["code"] == "1200"), 2)

    def ship(self, qty, unit="box"):
        return self.c.post("/api/transfers/ship", headers=self.h, json={
            "from_branch_id": 1, "to_branch_id": self.branch_id, "medicine_id": self.medicine_id,
            "quantity": qty, "unit": unit,
        }).json()

    # ----- the assertions
    def test_stock_on_the_road_is_valued_and_reconciles_with_1200(self):
        # The demo seed carries stock, so every figure is a movement from the state this test starts in; the one
        # absolute relationship asserted is that the gap between the valuation and 1200 does not move when a
        # transfer ships, which is the whole claim.
        base = self.valuation()
        base_1200 = self.inventory_1200()
        gap = round(base["cost_value"] - base_1200, 2)

        transfer = self.ship(2)

        on_road = self.valuation()
        self.assertEqual(on_road["cost_value"], round(base["cost_value"] - 80.0, 2),
                         "the shelf is short by the two boxes that left it")
        self.assertEqual(on_road["in_transit_transfers"], 1)
        self.assertEqual(on_road["in_transit_units"], 2)
        self.assertEqual(on_road["in_transit_cost_value"], 80.0, "the goods on the road are worth what they cost")
        self.assertEqual(on_road["cost_value_with_in_transit"], base["cost_value_with_in_transit"],
                         "the pharmacy is worth what it was worth before the transfer")
        self.assertEqual(self.inventory_1200(), base_1200, "the ledger never moved the value")
        self.assertEqual(round(on_road["cost_value_with_in_transit"] - self.inventory_1200(), 2), gap,
                         "shipping a transfer opened a gap between the valuation and 1200")

        # the branch view counts the same goods: the value has not left the pharmacy, it is on its way out of here
        self.assertEqual(self.valuation(branch_id=1)["in_transit_cost_value"], 80.0)

        # the screen that lists the transfers says how much is on them
        rows = self.c.get("/api/transfers/in-transit", headers=self.h).json()
        row = next(r for r in rows if r["id"] == transfer["id"])
        self.assertEqual(row["quantity_boxes"], 2.0)
        self.assertEqual(row["value"], 80.0)

        # and the report prints a row for it instead of leaving the goods out of its total
        db = SessionLocal()
        try:
            user = db.query(User).filter(User.username == "admin").one()
            sheet = _inventory_sheet(ExportRequest(db=db, user=user, ar=False, branch_id=None,
                                                   month=None, date_from=None, date_to=None))
        finally:
            db.close()
        labels = [row[2] for row in sheet.rows]
        self.assertTrue(any("in transit" in str(x) for x in labels), labels)

        self.c.post(f"/api/transfers/{transfer['id']}/receive", headers=self.h)
        after = self.valuation()
        self.assertEqual(after["cost_value"], base["cost_value"], "the goods are on a shelf again")
        self.assertEqual(after["in_transit_cost_value"], 0.0)
        self.assertEqual(self.inventory_1200(), base_1200)

    def test_a_tablet_transfer_is_valued_as_its_share_of_a_box(self):
        base = self.valuation()
        gap = round(base["cost_value"] - self.inventory_1200(), 2)
        transfer = self.ship(10, unit="tablet")
        on_road = self.valuation()
        self.assertEqual(on_road["in_transit_units"], 0.333, "ten of a thirty-tablet box is a third of a box")
        self.assertEqual(on_road["in_transit_cost_value"], 13.33)
        self.assertEqual(round(on_road["cost_value_with_in_transit"] - self.inventory_1200(), 2), gap)
        self.c.post(f"/api/transfers/{transfer['id']}/receive", headers=self.h)

    def test_the_transfer_value_is_cost_so_only_the_owner_sees_it(self):
        # the valuation hides its cost figures from everyone but the owner; a transfer row must not be the way round
        transfer = self.ship(1)
        db = SessionLocal()
        try:
            row = db.get(StockTransfer, transfer["id"])
            pharmacist = User(username="pharmacist-probe", role="pharmacist")
            self.assertIsNone(_serialize(row, pharmacist)["value"])
            self.assertEqual(_serialize(row, None)["value"], 40.0)
        finally:
            db.close()
        self.c.post(f"/api/transfers/{transfer['id']}/receive", headers=self.h)
