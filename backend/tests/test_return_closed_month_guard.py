"""A return or a whole-invoice refund may not change a closed month (#1967 follow-up).

Every other money path already refuses with 409 `period_closed`: purchases, the drawer, payroll, advances, expenses
and opening balances. The two that were left - `POST /api/sales/{id}/returns` and `POST /api/sales/{id}/refund` -
wrote their ledger entries into a frozen month with no word to anyone. Measured on 4fbcca0b: a 15 November sale, the
month closed, a 20 November refund returned 200 and the journal grew from three entries to four.

The guard is on the day the money moves, never on the invoice's day: an invoice from a closed month can still be
returned today, because today's month is the one that gains an entry.
"""
import os
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_closedret_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'cr.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (AccountingPeriodClose, Medicine, MedicineBatch, Sale, SaleReturn,  # noqa: E402
                        Shift, ShiftMember, SystemSetting)
from app.modules.finance.ledger import journal  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

FROZEN = date(2019, 11, 20)


class ReturnClosedMonthGuard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = Medicine(name_en="CMG-ITEM", name_ar="صنف", barcode="CMG1", purchase_price=50, selling_price=100,
                           min_stock=0, egs_tax_code="EG-200002-02",
                           tax_treatment="shop", tax_reason_code="shop_default")
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="CMGB", quantity=500, loose_units=0,
                                 initial_quantity=500, purchase_price=50,
                                 expiry_date=date(2030, 1, 1), status="active"))
            row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
            if row:
                row.value = "14"
            else:
                db.add(SystemSetting(key="tax_rate", value="14"))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": f"Bearer {cls.c.post('/api/auth/login', json={'username': 'admin', 'password': 'admin123'}).json()['access_token']}"}

    def setUp(self):
        db = SessionLocal()
        try:
            db.query(AccountingPeriodClose).delete()
            db.commit()
        finally:
            db.close()
        r = self.c.get("/api/shifts/current", headers=self.h)
        body = r.json() if r.status_code == 200 else {}
        if not (body.get("shift") or {}).get("id"):
            self.c.post("/api/shifts/open", headers=self.h, json={"branch_id": 1, "opening_cash": 0})

    def _med_id(self):
        db = SessionLocal()
        try:
            return db.query(Medicine.id).filter(Medicine.name_en == "CMG-ITEM").one()[0]
        finally:
            db.close()

    def _sale(self, when=None):
        payload = {"branch_id": 1, "payment_method": "cash", "amount_paid": 300.0,
                   "items": [{"medicine_id": self._med_id(), "quantity": 1}]}
        if when is None:
            r = self.c.post("/api/sales", headers=self.h, json=payload)
        else:
            now = clock.now().replace(year=when.year, month=when.month, day=when.day)
            with mock.patch("app.core.clock.today", return_value=when), \
                    mock.patch("app.core.clock.now", return_value=now):
                r = self.c.post("/api/sales", headers=self.h, json=payload)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def _close(self, month):
        r = self.c.post(f"/api/ledger/periods/{month}/close", headers=self.h, json={"note": "closed by the test"})
        self.assertEqual(r.status_code, 200, r.text)

    def _journal_entries(self, month):
        first = date(int(month[:4]), int(month[5:7]), 1)
        last = (first + timedelta(days=31)).replace(day=1) - timedelta(days=1)
        db = SessionLocal()
        try:
            return len(journal(db, first, last))
        finally:
            db.close()

    def _returns(self):
        db = SessionLocal()
        try:
            return db.query(SaleReturn).count()
        finally:
            db.close()

    def test_a_refund_dated_in_a_closed_month_is_refused_and_writes_nothing(self):
        sale = self._sale()
        self._close("2019-11")
        before = self._journal_entries("2019-11")
        with mock.patch("app.core.clock.today", return_value=FROZEN):
            r = self.c.post(f"/api/sales/{sale['id']}/refund", headers=self.h)
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "period_closed", r.text)
        self.assertEqual(self._journal_entries("2019-11"), before, "the closed month gained nothing")
        db = SessionLocal()
        try:
            self.assertEqual(db.query(Sale).filter(Sale.id == sale["id"]).one().status, "completed",
                             "the invoice was not marked refunded")
        finally:
            db.close()

    def test_a_linked_return_dated_in_a_closed_month_is_refused(self):
        sale = self._sale()
        self._close("2019-11")
        before, returns_before = self._journal_entries("2019-11"), self._returns()
        with mock.patch("app.core.clock.today", return_value=FROZEN):
            r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                            json={"items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}]})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "period_closed", r.text)
        self.assertEqual(self._journal_entries("2019-11"), before, "the closed month gained nothing")
        self.assertEqual(self._returns(), returns_before, "no return row was written")

    def test_a_sale_from_a_closed_month_can_still_be_returned_today(self):
        sale = self._sale(when=FROZEN)
        self._close("2019-11")
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.h,
                        json={"items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(float(r.json()["refund_amount"]), 114.00, places=2, msg=f"{r.json()}")

    def test_a_refund_in_an_open_month_is_unaffected(self):
        sale = self._sale()
        r = self.c.post(f"/api/sales/{sale['id']}/refund", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)


if __name__ == "__main__":
    unittest.main()
