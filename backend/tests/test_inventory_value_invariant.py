"""1200 Inventory and the shelf describe the same goods (#1516).

The rule this pins: the owner's opening stock figure is the opening balance of the stock records. A shop that opens
with 2,000.00 of stock starts its records at 2,000.00, and a purchase, a catalog import or a sale after that day adds
to the figure instead of being counted on top of it. Stock that moved before the opening date is already inside the
figure, so it is not booked again - and when the records already carried stock before that date and disagree with the
figure, the balance sheet and the reports say so, in pounds, instead of hiding it.

Numbers from the review that stopped the first shape of this fix: opening 2,000.00 alone must show 2,000.00 (not
-60.00, not 0.00); a 600.00 catalog import after it must show 2,600.00; a stock adjustment dated before the opening
must not reach the shop's or the branch's profit and loss; the branches' stock values must add up to the shop's.
Isolated temporary SQLite database, ordered scenarios that build on each other.
"""
import os
import sys
import tempfile
import unittest
import uuid
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_invvalue_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'invvalue.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    Branch, Expense, Medicine, MedicineBatch, Notification, OpeningBalance, PartyOpeningBalance, PurchaseOrderItem,
    Sale, SaleItem, SaleReturn, StockMovement,
)
from app.modules.finance import ledger  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class InventoryValueInvariantTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            for model in (SaleItem, SaleReturn, Sale, Expense, StockMovement, OpeningBalance, Notification,
                          PartyOpeningBalance):
                db.query(model).delete()
            db.query(PurchaseOrderItem).delete()
            for b in db.query(MedicineBatch).all():  # the seed's batches keep their rows but hold no stock
                b.quantity, b.loose_units = 0, 0
            db.commit()
            cls.branch = db.query(Branch).filter(Branch.is_main == True).first().id  # noqa: E712
            med = Medicine(name_en="INV-A", name_ar="INV-A", barcode="INV-A", purchase_price=60, selling_price=70,
                           min_stock=0, strips_per_box=1, tablets_per_strip=1)
            db.add(med)
            db.commit()
            cls.med_id = med.id
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        cls.c.post("/api/shifts/open", json={"branch_id": cls.branch, "opening_cash": 0}, headers=cls.h)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    # helpers ---------------------------------------------------------------------------------------------------
    def ledger_1200(self, branch_id=None) -> Decimal:
        start = (clock.today() - timedelta(days=30)).isoformat()
        params = {"date_from": start, "date_to": clock.today().isoformat()}
        if branch_id:
            params["branch_id"] = branch_id
        tb = self.c.get("/api/ledger/trial-balance", params=params, headers=self.h).json()
        self.assertTrue(tb["balanced"])
        return Decimal(str({a["code"]: a for a in tb["accounts"]}.get("1200", {}).get("balance", 0)))

    def records(self, branch_id=None) -> Decimal:
        with SessionLocal() as db:
            return ledger.stock_value_at(db, clock.today(), branch_id)

    def put_opening(self, inventory):
        current = self.c.get("/api/ledger/opening-balances", headers=self.h).json()
        r = self.c.put("/api/ledger/opening-balances", headers=self.h,
                       json={"as_of": clock.today().isoformat(), "cash": 0, "bank": 0, "inventory": float(inventory),
                             "receivables": current.get("receivables", 0),
                             "insurance_receivables": current.get("insurance_receivables", 0),
                             "payables": current.get("payables", 0), "note": "opening"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def stock_movement(self, quantity, unit_cost, when, reference_type="ADJUSTMENT", movement_type="adjustment_out",
                       branch_id=None):
        with SessionLocal() as db:
            batch = MedicineBatch(medicine_id=self.med_id, branch_id=branch_id or self.branch, batch_number=f"INV-{uuid.uuid4().hex[:8]}",
                                  quantity=0, initial_quantity=0, purchase_price=unit_cost, selling_price=70,
                                  expiry_date=clock.today() + timedelta(days=300), status="active")
            db.add(batch)
            db.flush()
            db.add(StockMovement(medicine_id=self.med_id, batch_id=batch.id, branch_id=branch_id or self.branch,
                                 movement_type=movement_type, quantity_change=quantity, units_per_box=1,
                                 unit_cost=unit_cost, unit_cost_per_tablet=Decimal(str(unit_cost)), cost_basis="box",
                                 reference_type=reference_type, reference_id=1, reason="test", user_id=1,
                                 created_at=when))
            db.commit()

    def balance_sheet(self):
        bs = self.c.get(f"/api/ledger/balance-sheet?as_of={clock.today().isoformat()}", headers=self.h).json()
        return bs, {a["code"]: a["amount"] for a in bs["assets"]}

    def pnl_stock_lines(self, branch_id=None) -> Decimal:
        start = (clock.today() - timedelta(days=30)).isoformat()
        params = {"date_from": start, "date_to": clock.today().isoformat()}
        if branch_id:
            params["branch_id"] = branch_id
        tb = self.c.get("/api/ledger/trial-balance", params=params, headers=self.h).json()
        acct = {a["code"]: a for a in tb["accounts"]}
        return Decimal(str(acct.get("6900", {}).get("balance", 0)))

    # the five measurements the review asked for ---------------------------------------------------------------
    def test_a_a_fresh_shop_opens_at_the_owner_figure(self):
        """Opening stock 2,000.00 and nothing else: 1200 is 2,000.00, the records are 2,000.00, no warning."""
        out = self.put_opening(2000)
        self.assertEqual(Decimal(str(out["inventory_review"]["entered"])), Decimal("2000.00"))
        self.assertEqual(Decimal(str(out["inventory_review"]["stock_value"])), Decimal("2000.00"))
        self.assertEqual(Decimal(str(out["inventory_review"]["difference"])), Decimal("0.00"))
        self.assertEqual(Decimal(str(out["inventory_review"]["records_before_opening"])), Decimal("0.00"))
        self.assertEqual(self.ledger_1200(), Decimal("2000.00"))
        self.assertEqual(self.records(), Decimal("2000.00"))
        # the owner has to know the next step: the value is in the records, the item quantities are still zero
        step = out["inventory_review"]["next_step_ar"]
        self.assertIn("٢٬٠٠٠٫٠٠", step)
        self.assertIn("الكميات في الأصناف لسه صفر", step)
        self.assertIn("اعمل جرد بالأصناف", step)
        bs, assets = self.balance_sheet()
        self.assertEqual(assets["1200"], 2000.0)
        self.assertIsNone(bs["inventory_warning"])  # nothing to warn about: the figure IS the records' opening balance
        self.assertTrue(bs["balanced"])

    def test_b_a_catalog_import_after_the_opening_adds_instead_of_doubling(self):
        """600.00 of stock imported after the opening: 2,600.00 in 1200 and in the records, booked once as a gain."""
        self.stock_movement(10, 60, clock.now(), reference_type="catalog_import", movement_type="adjustment_in")
        self.assertEqual(self.ledger_1200(), Decimal("2600.00"))
        self.assertEqual(self.records(), Decimal("2600.00"))
        self.assertEqual(self.pnl_stock_lines(), Decimal("-600.00"))  # a credit: stock found, booked once
        bs, assets = self.balance_sheet()
        self.assertEqual(assets["1200"], 2600.0)
        self.assertIsNone(bs["inventory_warning"])
        self.assertTrue(bs["balanced"])

    def test_c_stock_before_the_opening_date_is_not_booked_and_is_named(self):
        """A 300.00 adjustment dated five days before the opening: no loss in the shop's or the branch's P&L, and the
        balance sheet says the records carried stock before the figure was entered."""
        self.stock_movement(-120, 2.5, clock.now() - timedelta(days=5))
        shop_loss = self.pnl_stock_lines()
        branch_loss = self.pnl_stock_lines(self.branch)
        self.assertEqual(shop_loss, Decimal("-600.00"))  # unchanged: the import's gain, nothing from before the opening
        self.assertEqual(branch_loss, shop_loss)  # the branch books what the shop books
        self.assertEqual(self.ledger_1200(), Decimal("2600.00"))
        bs, assets = self.balance_sheet()
        self.assertEqual(assets["1200"], 2600.0)
        warning = bs["inventory_warning"]
        self.assertIsNotNone(warning)
        self.assertEqual(warning["entered"], 2000.0)
        self.assertEqual(warning["records_before_opening"], -300.0)  # what the records carried before the opening
        self.assertEqual(warning["stock_value"], 2600.0)  # the records on the opening day: the figure plus the import
        # one meaning for difference everywhere: the figure minus what the records say on the opening day
        self.assertEqual(warning["difference"], -600.0)
        self.assertIn("2,000.00", warning["message_en"])
        self.assertIn("less than nothing", warning["message_en"])  # the sign is said in words, not left to convention
        self.assertIn("٣٠٠٫٠٠", warning["message_ar"])
        self.assertIn("أقل من صفر", warning["message_ar"])
        self.assertIn("مش هيتصلح لوحده", warning["message_ar"])
        self.assertIn("اعمل جرد بالأصناف", warning["next_step_ar"])
        self.assertTrue(bs["balanced"])

    def test_d_the_branches_add_up_to_the_shop(self):
        """Each branch carries a share of the figure plus its own movements; together they are the shop's number."""
        with SessionLocal() as db:
            second = Branch(name_en="Second", name_ar="الثاني", code="SEC", is_main=False)
            db.add(second)
            db.commit()
            second_id = second.id
        self.stock_movement(5, 60, clock.now(), reference_type="catalog_import", movement_type="adjustment_in",
                            branch_id=second_id)
        shop = self.records()
        self.assertEqual(shop, Decimal("2900.00"))  # 2,000.00 figure + 600.00 import + 300.00 on the second branch
        with SessionLocal() as db:
            ids = [r[0] for r in db.query(Branch.id).order_by(Branch.id).all()]
            shares = [ledger.opening_stock_share(db, i) for i in ids]
        self.assertEqual(sum(shares, Decimal("0")), Decimal("2000.00"))  # the branches carry the figure between them
        self.assertEqual(sum((self.records(i) for i in ids), Decimal("0")), shop)  # and add back up to the shop
        self.assertEqual(self.records(second_id), shares[ids.index(second_id)] + Decimal("300.00"))
        self.assertEqual(self.records(self.branch), shares[ids.index(self.branch)] + Decimal("600.00"))

    def test_e_the_opening_screen_and_the_balance_sheet_report_one_difference(self):
        """`difference` is the figure minus the records on the opening day on both endpoints, so they cannot drift."""
        review = self.put_opening(2000)["inventory_review"]
        bs, _ = self.balance_sheet()
        warning = bs["inventory_warning"]
        # one definition on both endpoints: the figure minus what the records say on the opening day
        self.assertEqual(Decimal(str(warning["difference"])), Decimal(str(review["difference"])))
        self.assertEqual(Decimal(str(review["difference"])), Decimal("2000.00") - Decimal(str(review["stock_value"])))
        self.assertEqual(Decimal(str(warning["stock_value"])), Decimal(str(review["stock_value"])))
        # the stock the records carried before the opening is its own fact on both, never called the difference
        self.assertEqual(Decimal(str(review["records_before_opening"])), Decimal("-300.00"))
        self.assertEqual(Decimal(str(warning["records_before_opening"])), Decimal("-300.00"))

if __name__ == "__main__":
    unittest.main()
