"""The LAN/offline questions, held down as tests: numbering and the delayed retry.

Two things a cashier cannot check and a pharmacist cannot undo:

  * an invoice number that repeats or skips. A repeated number is two documents the tax office reads as one; a skip
    is a hole the auditor asks about. Both would come from the same place - the counter that hands the number out
    being incremented outside the transaction that writes the invoice, or from a per-terminal counter.
  * a sale or a return sent twice because the answer never arrived. The Idempotency-Key middleware keeps an answer for
    24 hours; a till that was offline overnight re-sends later than that. The document's own key column is what has to
    answer then, and it is permanent.

What this file does NOT re-test: the races themselves (two tills on one last box, a return and a sale at the same
moment). Those live in tests/test_concurrency_races.py and run on PostgreSQL, which is the deployment they matter in.
"""
import os
import sys
import tempfile
import threading
import unittest
from datetime import date, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_offlan_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'offlan.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import IdempotencyKey, Medicine, MedicineBatch, Sale, SaleItem, SaleReturn  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class OfflineLanRaces(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            cls.one_box = cls._make_item(db, "LAN-ONE", 1)
            cls.spare = cls._make_item(db, "LAN-SPARE", 5)
            # one medicine per test that sells: a class-level shelf shared between tests is a test that passes or
            # fails on the order it ran in
            cls.replay_sale = cls._make_item(db, "LAN-REPLAY-SALE", 3)
            cls.replay_return = cls._make_item(db, "LAN-REPLAY-RETURN", 3)
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    @staticmethod
    def _make_item(db, name: str, boxes: int) -> int:
        med = Medicine(name_en=name, name_ar=name, barcode=f"BC-{name}", purchase_price=40, selling_price=100,
                       min_stock=0, egs_tax_code="EG-200002-02", tax_treatment="shop")
        db.add(med)
        db.flush()
        db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=f"B-{name}", quantity=boxes,
                             loose_units=0, initial_quantity=boxes, purchase_price=40,
                             expiry_date=date.today() + timedelta(days=365), status="active"))
        db.commit()
        return med.id

    def sale(self, med_id: int, quantity: int = 1, key: str | None = None):
        headers = dict(self.h)
        if key:
            headers["Idempotency-Key"] = key
        return self.c.post("/api/sales", headers=headers, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
            "items": [{"medicine_id": med_id, "quantity": quantity}]})

    @staticmethod
    def _counts():
        with SessionLocal() as db:
            return db.query(Sale).count(), db.query(SaleReturn).count()

    @staticmethod
    def _stock(med_id: int) -> int:
        with SessionLocal() as db:
            b = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med_id).one()
            return (b.quantity or 0) * 10 + (b.loose_units or 0)

    # -- Q4: numbering ---------------------------------------------------------------------------------------
    def test_a_refused_sale_does_not_burn_an_invoice_number(self):
        """Two tills fight over one box; the loser's number is not spent.

        The number is taken inside the sale's own transaction, so a refusal rolls it back and the next sale gets the
        number the loser never used. A counter incremented and committed before the invoice was written would leave a
        hole here - which is exactly what a tax inspector asks about, and what a per-terminal counter would turn into a
        duplicate instead.
        """
        out: list = []

        def sell():
            out.append(self.sale(self.one_box))

        threads = [threading.Thread(target=sell) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)

        codes = sorted(r.status_code for r in out)
        self.assertEqual(codes, [200, 400], [r.text for r in out])
        winner = next(r for r in out if r.status_code == 200).json()
        first = int(winner["invoice_number"].rsplit("-", 1)[1])

        after = self.sale(self.spare)
        self.assertEqual(after.status_code, 200, after.text)
        second = int(after.json()["invoice_number"].rsplit("-", 1)[1])
        self.assertEqual(second, first + 1, f"the refused sale spent a number: {winner['invoice_number']} -> {after.json()['invoice_number']}")

    # -- Q5: the delayed retry -------------------------------------------------------------------------------
    def test_a_sale_resent_after_the_middleware_key_expired_replays_instead_of_recording_twice(self):
        """A till that lost its answer re-sends a day later, when the 24-hour middleware row is gone.

        The sale's own `idempotency_key` column is what answers then: same invoice, same stock, one row. Without it the
        second send would be a second sale - and the customer would be charged twice for one box.
        """
        first = self.sale(self.replay_sale, 1, key="lan-sale-1")
        self.assertEqual(first.status_code, 200, first.text)
        stock_after = self._stock(self.replay_sale)
        sales_after, _ = self._counts()

        with SessionLocal() as db:  # the TTL: the middleware forgets everything older than 24 hours
            db.query(IdempotencyKey).delete()
            db.commit()

        again = self.sale(self.replay_sale, 1, key="lan-sale-1")
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json()["id"], first.json()["id"], "the retry answered a different invoice")
        self.assertEqual(again.json()["invoice_number"], first.json()["invoice_number"])
        self.assertEqual(self._counts()[0], sales_after, "the retry recorded a second sale")
        self.assertEqual(self._stock(self.replay_sale), stock_after, "the retry took the box off the shelf twice")

    def test_a_return_resent_after_the_middleware_key_expired_does_not_refund_twice(self):
        """The same for money going out: a retried return answers the first return instead of paying again."""
        sale = self.sale(self.replay_return, 2)
        self.assertEqual(sale.status_code, 200, sale.text)
        with SessionLocal() as db:
            sale_item = db.query(SaleItem).filter(SaleItem.sale_id == sale.json()["id"]).first().id
        body = {"items": [{"sale_item_id": sale_item, "quantity": 1}], "reason": "lan retry", "refund_method": "cash"}
        headers = {**self.h, "Idempotency-Key": "lan-return-1"}
        first = self.c.post(f"/api/sales/{sale.json()['id']}/returns", headers=headers, json=body)
        self.assertEqual(first.status_code, 200, first.text)
        returns_after = self._counts()[1]

        with SessionLocal() as db:
            db.query(IdempotencyKey).delete()
            db.commit()

        again = self.c.post(f"/api/sales/{sale.json()['id']}/returns", headers=headers, json=body)
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(self._counts()[1], returns_after, "the retry recorded a second return")
        self.assertEqual(again.json().get("id"), first.json().get("id"))


if __name__ == "__main__":
    unittest.main()
