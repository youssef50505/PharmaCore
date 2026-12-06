"""The stock ledger counts tablets, and what one box meant is stamped on each row.

Two things are proved here: a pack-size edit never reinterprets rows already posted (they keep their number and their
stamp), and the 0067 backfill rule resolves a refund from the sale or return item's unit, never from the reason text
(a whole-sale refund of a tablet sale carries no unit marker). Isolated temporary SQLite database."""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ledgerunits_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ledger.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import importlib.util  # noqa: E402

import sqlalchemy as sa  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("ledger_base_units", ROOT / "migrations" / "versions" / "0067_ledger_base_units.py")
mig = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mig)


class PackChangeKeepsHistory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="PACK-ONE", name_ar="PACK-ONE", barcode="PACK-ONE", purchase_price=5, selling_price=30, min_stock=0)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="PACK-B1", quantity=20, purchase_price=5,
                                 selling_price=30, expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        assert cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _set_stock(self, quantity):
        """Empty or refill the shelf without a movement, so the assertions below see only the sale rows."""
        db = SessionLocal()
        try:
            db.query(MedicineBatch).filter(MedicineBatch.medicine_id == self.med_id).update({"quantity": quantity})
            db.commit()
        finally:
            db.close()

    def _put_pack(self):
        got = self.c.get(f"/api/medicines/{self.med_id}", headers=self.h)
        etag = got.headers.get("etag") or got.headers.get("ETag")
        return self.c.put(f"/api/medicines/{self.med_id}", headers={**self.h, **({"If-Match": etag} if etag else {})},
                          json={"strips_per_box": 3, "tablets_per_strip": 10})

    def _history(self):
        r = self.c.get(f"/api/medicines/{self.med_id}/history", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return sorted(((m["id"], m["movement_type"], m["quantity_change"], m["units_per_box"]) for m in r.json()))

    def test_pack_edit_does_not_reinterpret_posted_rows(self):
        sale = self.c.post("/api/sales", headers=self.h, json={"branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
                                                                "items": [{"medicine_id": self.med_id, "quantity": 2, "unit": "box"}]})
        self.assertEqual(sale.status_code, 200, sale.text)
        before = self._history()
        self.assertEqual([(t, q, u) for _i, t, q, u in before], [("sale", -2, 1)])  # a box-only medicine: a box is one unit

        # the pack cannot change while any of it is still on the shelf (#1477): the shelf would be counted in the new
        # pack while these rows keep the old one, and the difference would read as shrinkage that never happened
        refused = self._put_pack()
        self.assertEqual((refused.status_code, refused.json().get("code")), (400, "pack_change_with_stock"), refused.text)
        self.assertEqual(self._history(), before)  # a refused edit posts nothing

        # with the shelf empty the same edit goes through, and rows already posted keep their number and their stamp.
        # The shelf is emptied in the table, not by a sale, so this test posts no movement of its own.
        self._set_stock(0)
        r = self._put_pack()
        self.assertEqual(r.status_code, 200, r.text)
        self._set_stock(5)  # stock arrives again, now in the corrected pack

        self.assertEqual(self._history(), before)  # unchanged: same numbers, same stamp

        sale2 = self.c.post("/api/sales", headers=self.h, json={"branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
                                                                 "items": [{"medicine_id": self.med_id, "quantity": 1, "unit": "box"}]})
        self.assertEqual(sale2.status_code, 200, sale2.text)
        after = self._history()
        self.assertEqual(after[:1], before)
        self.assertEqual([(t, q, u) for _i, t, q, u in after], [("sale", -2, 1), ("sale", -30, 30)])


class BackfillRule(unittest.TestCase):
    """The refund trap: classification of refund rows comes from the unit of the item, not from the reason text."""

    def setUp(self):
        self.e = sa.create_engine("sqlite://")
        with self.e.begin() as c:
            c.execute(sa.text("CREATE TABLE medicines (id INTEGER PRIMARY KEY, strips_per_box INTEGER, tablets_per_strip INTEGER)"))
            c.execute(sa.text("CREATE TABLE sale_items (id INTEGER PRIMARY KEY, sale_id INTEGER, medicine_id INTEGER, unit TEXT, tablets_per_box INTEGER)"))
            c.execute(sa.text("CREATE TABLE sale_return_items (id INTEGER PRIMARY KEY, return_id INTEGER, sale_item_id INTEGER, medicine_id INTEGER, unit TEXT)"))
            c.execute(sa.text("CREATE TABLE stock_movements (id INTEGER PRIMARY KEY, medicine_id INTEGER, batch_id INTEGER, movement_type TEXT, "
                              "quantity_change INTEGER, reason TEXT, reference_type TEXT, reference_id INTEGER, units_per_box INTEGER)"))
            c.execute(sa.text("INSERT INTO medicines VALUES (1, 3, 10), (2, 1, 1)"))

    def _row(self, c, i, med, mtype, qty, reason="", rtype=None, rid=None):
        c.execute(sa.text("INSERT INTO stock_movements VALUES (:i, :m, 1, :t, :q, :r, :rt, :rid, NULL)"),
                  {"i": i, "m": med, "t": mtype, "q": qty, "r": reason, "rt": rtype, "rid": rid})

    def test_rules(self):
        with self.e.begin() as c:
            c.execute(sa.text("INSERT INTO sale_items VALUES (1, 10, 1, 'tablet', 0), (2, 11, 1, 'box', 0), (3, 12, 1, 'tablet', 0), (4, 12, 1, 'box', 0), (5, 13, 1, 'box', 20)"))
            c.execute(sa.text("INSERT INTO sale_return_items VALUES (1, 20, 2, 1, 'box'), (2, 21, 2, 1, 'tablet'), (3, 22, NULL, 1, 'box'), (4, 23, 1, 1, 'tablet')"))
            self._row(c, 1, 1, "refund", 5, "Authorized refund of INV-1", "REFUND", 10)       # tablet sale: already tablets
            self._row(c, 2, 1, "refund", 2, "Authorized refund of INV-2", "REFUND", 11)       # box sale: boxes
            self._row(c, 3, 1, "refund", 4, "Authorized refund of INV-3", "REFUND", 12)       # same medicine in two units: not guessed
            self._row(c, 4, 1, "refund", 1, "Return on INV-2", "RETURN", 20)                  # box back on a box line
            self._row(c, 5, 1, "refund", 20, "Return on INV-2", "RETURN", 21)                 # tablets back on a box line
            self._row(c, 6, 1, "refund", 3, "Return invoice RET-00022", "RETURN", 22)         # return invoice by the box
            self._row(c, 7, 1, "refund", 7, "Return on INV-1", "RETURN", 23)                  # tablets back on a tablet line
            self._row(c, 8, 1, "sale", -3, "POS Sale INV-9 (FEFO, 3 tablets)", "SALE", 9)
            self._row(c, 9, 1, "sale", -2, "POS Sale INV-9 (FEFO)", "SALE", 9)
            self._row(c, 10, 1, "disposal", -4, "Expired batch dispose (+27 loose tablets)")
            self._row(c, 11, 1, "disposal", -27, "Expired batch dispose (27 loose tablets)")
            self._row(c, 12, 1, "return_supplier", -1, "Returned to X: damaged tablets")      # user text: not guessed
            self._row(c, 13, 1, "purchase", 6, "Received PO")
            self._row(c, 14, 2, "purchase", 6, "Received PO")                                  # one unit per box: nothing to convert
            self._row(c, 15, 1, "mystery", 6, "")
            self._row(c, 16, 1, "refund", 2, "Authorized refund of INV-13", "REFUND", 13)       # sold when a box was 20 tablets

            got = {m: (f, rule) for m, f, rule, _u in mig.classify(c)}
        factors = {m: f for m, (f, _r) in got.items()}
        self.assertEqual(factors, {1: 1, 2: 30, 3: None, 4: 30, 5: 1, 6: 30, 7: 1, 8: 1, 9: 30, 10: 30, 11: 1, 12: None,
                                   13: 30, 14: 1, 15: None, 16: 20})


if __name__ == "__main__":
    unittest.main()
