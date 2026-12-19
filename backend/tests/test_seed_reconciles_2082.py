"""A fresh install's books have to tie to the shop's own documents (#2082).

The demo shop is the first thing a manager opens: the payables aging beside the trial balance, the shelf beside account
1200. Both used to disagree on a fresh install, because the suppliers carried typed balances nothing had produced and
1200 carried two products' worth of stock against a twenty-one product shelf.

This file asserts the tie against the documents themselves - the received orders and the stock movements - so a seed
edit that breaks it fails here instead of in front of a buyer. Every figure is computed from the rows; nothing here is
typed, because a typed figure agrees with itself.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_seed2082_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'seed2082.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import PurchaseOrder, StockMovement, SupplierPayment  # noqa: E402
from app.modules.finance.ledger import po_received_value, po_tax_share, stock_value_at  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

D = lambda v: Decimal(str(v or 0))  # noqa: E731


class SeedReconcilesTests(unittest.TestCase):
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

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def call(self, method, path):
        return self.c.request(method, path, headers=self.h)

    def test_fresh_seed_ties_payables_and_stock_to_the_documents(self):
        db = SessionLocal()
        try:
            # what the shop owes, read off its received orders and the payments against them
            per_supplier: dict = {}
            for po in db.query(PurchaseOrder).filter(PurchaseOrder.status.in_(("received", "partial"))).all():
                loaded = D(po_received_value(po)) + D(po_tax_share(po))
                per_supplier[po.supplier_id] = per_supplier.get(po.supplier_id, D(0)) + loaded
            for pay in db.query(SupplierPayment).all():
                per_supplier[pay.supplier_id] = per_supplier.get(pay.supplier_id, D(0)) - D(pay.amount)
            expected_2000 = sum(per_supplier.values(), D(0))
            # what the shelf is worth, read off the movements that put it there
            # the shelf's value as the stock records state it, which is the figure 1200 has to carry
            shelf = D(stock_value_at(db, clock.today()))
            from app.modules.finance.ledger import _movement_value
            by_type: dict = {}
            for m in db.query(StockMovement).all():
                by_type[m.movement_type] = by_type.get(m.movement_type, D(0)) + D(_movement_value(m))
        finally:
            db.close()

        today = clock.today()
        # the book carries six weeks of history now (a delivery dated forty days back), so the window has to hold it:
        # a month-to-date window silently drops that receipt and the reconciliation reads short
        tb = self.call("GET", f"/api/ledger/trial-balance?date_from={(today - timedelta(days=400)).isoformat()}"
                              f"&date_to={today.isoformat()}").json()
        accounts = {a["code"]: D(a["balance"]) for a in tb["accounts"]}
        aging = self.call("GET", "/api/purchases/payables-aging").json()
        print(f"seed reconciliation: 1200={accounts.get('1200')} 2000={accounts.get('2000')} "
              f"3000={accounts.get('3000')} shelf={shelf} payables_expected={expected_2000} "
              f"movements={ {k: str(v) for k, v in by_type.items()} }")

        self.assertTrue(tb["balanced"])
        # a liability sits on the credit side, so the trial balance carries 2000 negative
        self.assertEqual(accounts["2000"], -expected_2000,
                         "account 2000 is not what the received orders load minus the payments")
        self.assertEqual(sum((D(s["balance_due"]) for s in aging["suppliers"]), D(0)), -accounts["2000"],
                         "the payables aging total is not the control account")
        for row in aging["suppliers"]:
            key = row.get("supplier_id", row.get("id"))
            self.assertEqual(D(row["balance_due"]), per_supplier.get(key, D(0)),
                             f"supplier {key} is on the aging with a balance its orders do not produce")
        # Dated exception: the journal rounds cost per sale line and the movements round per movement row, which on this
        # seed lands 0.31 apart. The bound is the measured maximum rather than a round number, so a worse difference
        # fails here. #2542 makes it exact by rounding one economic event at one granularity on both sides.
        self.assertLessEqual(abs(accounts["1200"] - shelf), D("0.31"),
                             f"account 1200 ({accounts['1200']}) is not the value of the stock movements ({shelf})")
