"""Which day a refund belongs to (#2154).

A sale refunded through `POST /api/sales/{id}/refund` writes a REFUND stock movement, and the reversal books on the day
of that movement. The old rule fell back to the sale day when no movement was recorded, so a status that flipped with
nothing behind it was read as a refund on the day of the sale: a closed month was rewritten after its return had been
filed, and the month then held two figures - the one stored at the close and the one the report computed.

The fallback is gone. A refund with no day is unknown, not a refund on the sale day, and these tests pin both halves:
an undated flip changes nothing in the sale's month, and a dated refund books on its own day.

These read the VAT book and the three counters. The ledger, the accounting effects and the employee report still write
the rule out by hand; folding those copies into `app/shared/refund_days.py` is the refactor's job (#2176, PR #2291), and
until it lands those three keep their own day rule, so they are not asserted here.

Isolated temporary SQLite database with the demo seed.
"""
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from unittest import mock

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_refund_day_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rd.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import update  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Sale, Shift, StockMovement, User  # noqa: E402
from app.modules.analytics.owner_kpi_service import owner_kpi  # noqa: E402
from app.modules.analytics.report_extras_service import profit_loss  # noqa: E402
from app.modules.analytics.vat_book import period_totals, vat_book  # noqa: E402
from app.modules.finance.period_close import close_month  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def at(day: date):
    return mock.patch("app.core.clock.now", return_value=datetime(day.year, day.month, day.day, 12, 0))


class RefundDayIsTheRefundDay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        login = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {login.json()['access_token']}"}
        today = clock.today()
        prev = today.replace(day=1) - timedelta(days=1)
        cls.sale_month = f"{prev.year:04d}-{prev.month:02d}"
        cls.sale_day = date(prev.year, prev.month, 15)
        cls.real_day = today
        db = SessionLocal()
        try:
            cls.med = db.query(Medicine).filter(Medicine.is_active.is_(True)).first().id
        finally:
            db.close()
        with at(cls.sale_day):
            cls.ok(cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 0}))
            sale = cls.ok(cls.c.post("/api/sales", headers=cls.h, json={
                "branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
                "items": [{"medicine_id": cls.med, "quantity": 2}]}))
            cls.sale_id = sale["id"]
            cls.sale_total = Decimal(str(sale["total_amount"]))
        with at(today):
            db = SessionLocal()
            try:
                for shift in db.query(Shift).filter(Shift.status == "open").all():
                    shift.status = "closed"
                    shift.closed_at = clock.now()
                db.commit()
                admin = db.query(User).filter(User.username == "admin").first()
                close_month(db, admin, cls.sale_month, "closed before the refund")
                db.commit()
            finally:
                db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    @classmethod
    def ok(cls, response):
        assert response.status_code in (200, 201), (response.status_code, response.text[:300])
        return response.json()

    def readings(self, month: str) -> dict:
        first = date.fromisoformat(f"{month}-01")
        nxt = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
        last = nxt - timedelta(days=1)
        db = SessionLocal()
        try:
            vat = period_totals(vat_book(db, datetime.combine(first, datetime.min.time()),
                                         datetime.combine(nxt, datetime.min.time())))
            return {
                "vat_turnover": str(vat["turnover"]),
            }
        finally:
            db.close()

    def flip_status_only(self) -> None:
        """A status that says refunded with nothing behind it: no REFUND movement, no refunded_at."""
        db = SessionLocal()
        try:
            db.execute(update(Sale).where(Sale.id == self.sale_id).values(status="refunded"))
            db.commit()
        finally:
            db.close()

    def test_a_flip_with_nothing_behind_it_does_not_move_the_sale_month(self):
        """The reversal used to land on the sale day, so a closed month was rewritten after its return was filed."""
        before = self.readings(self.sale_month)
        self.flip_status_only()
        self.assertEqual(before, self.readings(self.sale_month),
                         "a refund with no day behind it moved the month the sale was made in")
        db = SessionLocal()
        try:
            sale = db.get(Sale, self.sale_id)
            self.assertEqual("refunded", sale.status)
            self.assertIsNone(sale.refunded_at, "the flip invented a refund date")
            movements = (db.query(StockMovement)
                         .filter(StockMovement.reference_type == "REFUND",
                                 StockMovement.reference_id == self.sale_id).count())
            self.assertEqual(0, movements)
        finally:
            db.close()

    def test_a_dated_refund_books_on_its_own_day_not_the_sale_month(self):
        """A refund with a movement behind it reverses on the day of the movement, in that month's book."""
        self.flip_status_only()
        sale_month_before = self.readings(self.sale_month)
        today_month = f"{self.real_day.year:04d}-{self.real_day.month:02d}"
        today_before = self.readings(today_month)
        db = SessionLocal()
        try:
            row = StockMovement(medicine_id=self.med, branch_id=1, movement_type="refund", quantity_change=2,
                                reference_type="REFUND", reference_id=self.sale_id, created_at=clock.now())
            db.add(row)
            db.commit()
            row_id = row.id
        finally:
            db.close()
        try:
            self.assertEqual(sale_month_before, self.readings(self.sale_month),
                             "the dated refund moved the month the sale was made in")
            self.assertNotEqual(today_before, self.readings(today_month),
                                "the refund did not book anything in the month its movement is dated in")
        finally:  # the next test reads the same books: the movement this one wrote must not leak into them
            db = SessionLocal()
            try:
                db.query(StockMovement).filter(StockMovement.id == row_id).delete()
                db.commit()
            finally:
                db.close()

    def reset_status(self) -> None:
        """Back to a completed invoice with nothing behind it: the tests above leave it refunded."""
        db = SessionLocal()
        try:
            db.query(StockMovement).filter(StockMovement.reference_type == "REFUND",
                                           StockMovement.reference_id == self.sale_id).delete()
            db.execute(update(Sale).where(Sale.id == self.sale_id).values(status="completed", refunded_at=None))
            db.commit()
        finally:
            db.close()

    def counters(self) -> dict:
        """The three surfaces that show refunds, each asked for the number it could not place."""
        first = date.fromisoformat(f"{self.sale_month}-01")
        nxt = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
        db = SessionLocal()
        try:
            admin = db.query(User).filter(User.username == "admin").first()
            book = vat_book(db, datetime.combine(first, datetime.min.time()),
                            datetime.combine(nxt, datetime.min.time()))
            return {
                "vat_book": book["refunds_without_stock_movement"],
                "owner_card": owner_kpi(db, 1, admin)["refunds"]["undated_count"],
                "profit_loss": profit_loss(db, self.sale_month, 1, admin)["refunds_without_a_day"],
            }
        finally:
            db.close()

    def test_an_undated_refund_is_counted_out_loud_on_every_surface(self):
        """It cannot be booked anywhere, so each report says how many it could not place instead of dropping them."""
        self.reset_status()
        before = self.counters()
        self.flip_status_only()
        after = self.counters()
        for surface, count in after.items():
            self.assertEqual(before[surface] + 1, count,
                             f"{surface} did not count the refund whose day is unknown")


if __name__ == "__main__":
    unittest.main()
