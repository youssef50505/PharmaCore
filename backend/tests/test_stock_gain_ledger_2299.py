"""Stock that arrived with no document behind it still reaches 1200 (#2299).

A batch typed onto the shelf by hand and a CSV import onto an existing medicine both raised the shelf and left the
inventory account at its old value: 450,000.00 of stock on the shelf that the balance sheet did not know about, in the
measured case. The books now follow the stored movement instead of the path that wrote it, so a screen that raises
stock is read the day it ships.

The rule that stays: a medicine's FIRST stock movement is its opening stock. With an opening figure its value is stated
once there, and booking it here as well would count the same goods twice (#1516). With no figure at all nothing else
states it, so the movement is booked as opening stock against the owner's equity, Dr 1200 / Cr 3000, and never against
the P&L, and /api/ledger/opening-stock lists every entry that rule books so the owner can see the total (#1689).

Isolated temporary SQLite database; every test reads its own delta because the class shares one.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_gain2299_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'gain.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (Branch, Expense, Medicine, MedicineBatch, PurchaseOrderItem, Sale,  # noqa: E402
                        SaleItem, SaleReturn, StockMovement, User)
from app.modules.platform.seed import seed_database  # noqa: E402


class StockGainLedger2299(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            for model in (SaleItem, SaleReturn, Sale, Expense, StockMovement):
                db.query(model).delete()
            db.query(PurchaseOrderItem).delete()
            cls.branch = db.query(Branch).filter(Branch.is_main == True).first().id  # noqa: E712
            cls.expiry = clock.today() + timedelta(days=400)
            cls.med = Medicine(name_en="LEDGER-2299", name_ar="صنف الدفتر", barcode="LED-2299",
                               purchase_price=50, selling_price=68, min_stock=0, egs_tax_code="EG-200002-02",
                               strips_per_box=2, tablets_per_strip=10)
            db.add(cls.med)
            db.flush()
            cls.med_id = cls.med.id
            cls.admin_name = db.query(User).filter(User.username == "admin").first().full_name_en
            db.commit()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        cls.c.post("/api/shifts/open", json={"branch_id": cls.branch, "opening_cash": 0}, headers=cls.h)
        cls.supplier = cls.c.post("/api/suppliers", json={"name_en": "Gain 2299 Supplier", "name_ar": "مورد"},
                                  headers=cls.h).json()["id"]
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    # -- helpers
    def receive(self, qty, cost, batch_number):
        r = self.c.post("/api/purchases", headers=self.h,
                        json={"supplier_id": self.supplier, "branch_id": self.branch,
                              "items": [{"medicine_id": self.med_id, "quantity_ordered": qty, "unit_cost": cost}]})
        self.assertEqual(r.status_code, 200, r.text)
        po_id = r.json()["id"]
        with SessionLocal() as db:
            item_id = db.query(PurchaseOrderItem.id).filter(PurchaseOrderItem.purchase_order_id == po_id).first()[0]
        r = self.c.post(f"/api/purchases/{po_id}/receive", headers=self.h,
                        json={"items": [{"item_id": item_id, "quantity_received": qty,
                                         "batch_number": batch_number, "expiry_date": self.expiry.isoformat()}]})
        self.assertEqual(r.status_code, 200, r.text)

    def books(self):
        day = clock.today().isoformat()
        tb = self.c.get(f"/api/ledger/trial-balance?date_from={day}&date_to={day}", headers=self.h).json()
        self.assertTrue(tb["balanced"])
        return {a["code"]: a for a in tb["accounts"]}

    def amount(self, accounts, code, side):
        return Decimal(str(accounts.get(code, {}).get(side, 0)))

    def journal_memos(self):
        day = clock.today().isoformat()
        j = self.c.get(f"/api/ledger/journal?date_from={day}&date_to={day}", headers=self.h).json()
        return [e["memo"] for e in j["entries"]]

    def add_batch(self, qty, number, price=50.0):
        return self.c.post("/api/medicines/batches", headers=self.h,
                           json={"medicine_id": self.med_id, "branch_id": self.branch, "batch_number": number,
                                 "expiry_date": self.expiry.isoformat(), "quantity": qty, "purchase_price": price})

    def csv(self, text, **params):
        return self.c.post("/api/medicines/import/csv", params=params,
                           files={"file": ("m.csv", text.encode("utf-8-sig"), "text/csv")}, headers=self.h)

    # -- tests
    def test_a_manual_batch_on_an_existing_medicine_reaches_1200(self):
        """5,000 boxes typed onto the shelf at 50.00: the shelf gains 250,000.00, so 1200 gains it too."""
        self.receive(100, 50.0, "G2299-A")
        before = self.books()
        r = self.add_batch(5000, "G2299-M")
        self.assertEqual(200, r.status_code, r.text)
        after = self.books()
        self.assertEqual(Decimal("250000.00"),
                         self.amount(after, "1200", "balance") - self.amount(before, "1200", "balance"))
        self.assertEqual(Decimal("250000.00"),
                         self.amount(after, "6900", "credit") - self.amount(before, "6900", "credit"))
        # no supplier was invoiced for it: the payable must not move
        self.assertEqual(self.amount(after, "2000", "balance"), self.amount(before, "2000", "balance"))
        # the line says who put it there, so "stock from nowhere" is reviewable
        self.assertTrue(any("Stock adjustment in" in m and self.admin_name in m for m in self.journal_memos()),
                        self.journal_memos())

    def test_csv_stock_on_an_existing_medicine_reaches_1200(self):
        """+4,000 boxes from the CSV importer onto a medicine that already moved: 200,000.00 booked."""
        self.receive(10, 50.0, "G2299-B")
        before = self.books()
        header = "barcode,name_en,name_ar,purchase_price,selling_price,quantity,expiry_date,batch_number\n"
        r = self.csv(header + f"LED-2299,LEDGER-2299,صنف الدفتر,50,68,4000,{self.expiry.isoformat()},G2299-C\n",
                     add_stock_to_existing="true")
        self.assertEqual(200, r.status_code, r.text)
        after = self.books()
        self.assertEqual(Decimal("200000.00"),
                         self.amount(after, "1200", "balance") - self.amount(before, "1200", "balance"))

    def test_a_manual_batch_on_a_medicine_that_never_moved_is_its_opening_stock_and_posts_to_equity(self):
        """The first movement is the opening stock: with no figure to state it, it posts Dr 1200 / Cr 3000, never to the
        P&L, and the memo names the medicine so the entry can be found and challenged."""
        type(self).n += 1
        name = f"FRESH-2299-{type(self).n}"
        with SessionLocal() as db:
            fresh = Medicine(name_en=name, name_ar="جديد", barcode=f"FR-2299-{type(self).n}",
                             purchase_price=50, selling_price=68, min_stock=0, egs_tax_code="EG-200002-02",
                             strips_per_box=2, tablets_per_strip=10)
            db.add(fresh)
            db.commit()
            fresh_id = fresh.id
        before = self.books()
        report_before = self.c.get("/api/ledger/opening-stock", headers=self.h).json()
        r = self.c.post("/api/medicines/batches", headers=self.h,
                        json={"medicine_id": fresh_id, "branch_id": self.branch, "batch_number": "FR-2299-B",
                              "expiry_date": self.expiry.isoformat(), "quantity": 40, "purchase_price": 50})
        self.assertEqual(200, r.status_code, r.text)
        after = self.books()
        # 40 boxes at 50.00: the asset rises by its value and the other side is the owner's equity, not a gain
        self.assertEqual(Decimal("2000.00"),
                         self.amount(after, "1200", "balance") - self.amount(before, "1200", "balance"))
        self.assertEqual(Decimal("2000.00"),
                         self.amount(after, "3000", "credit") - self.amount(before, "3000", "credit"))
        # no profit invented: 6900 is the P&L account and it does not move
        self.assertEqual(self.amount(after, "6900", "credit"), self.amount(before, "6900", "credit"))
        # findable: the memo names the medicine and the movement, and the report lists the line with its amount
        self.assertTrue(any(name in m and "first stock movement" in m for m in self.journal_memos()), self.journal_memos())
        report = self.c.get("/api/ledger/opening-stock", headers=self.h).json()
        self.assertEqual(report["count"], report_before["count"] + 1)
        line = [i for i in report["items"] if i["medicine"] == name]
        self.assertEqual(len(line), 1, report["items"])
        self.assertEqual(Decimal(str(line[0]["amount"])), Decimal("2000.00"))
        self.assertEqual(Decimal(str(report["total"])),
                         sum((Decimal(str(i["amount"])) for i in report["items"]), Decimal("0")))

    def test_a_new_medicines_csv_opening_stock_is_its_opening_stock_and_posts_to_equity(self):
        """The CSV row that creates a medicine is its opening stock too: 40 boxes at 50.00 raise 1200 by 2,000.00 with
        3000 as the other side, and nothing reaches the P&L."""
        type(self).n += 1
        before = self.books()
        header = "barcode,name_en,name_ar,purchase_price,selling_price,quantity,expiry_date,batch_number\n"
        r = self.csv(header + f"NEW-2299-{type(self).n},NEW,جديد,50,68,40,{self.expiry.isoformat()},NEW-2299-B\n")
        self.assertEqual(200, r.status_code, r.text)
        after = self.books()
        self.assertEqual(Decimal("2000.00"),
                         self.amount(after, "1200", "balance") - self.amount(before, "1200", "balance"))
        self.assertEqual(Decimal("2000.00"),
                         self.amount(after, "3000", "credit") - self.amount(before, "3000", "credit"))
        self.assertEqual(self.amount(after, "6900", "credit"), self.amount(before, "6900", "credit"))


if __name__ == "__main__":
    unittest.main()
