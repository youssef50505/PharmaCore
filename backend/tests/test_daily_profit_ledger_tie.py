"""Reports: the daily profit export ties to the ledger (accounting.sale_effects) and to the analytics daily series.

A refund counts negative on the day it was made and takes its tax and cost back; the sale keeps its sale day
(docs/accounting-rules.md). The export used to read completed invoices only, so a refunded invoice vanished from
the sale day and the refund never showed on its own day."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_dailytie_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dt.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, Medicine, Sale, StockMovement, User  # noqa: E402
from app.modules.analytics.report_export import ExportRequest, build_sheet  # noqa: E402
from app.modules.analytics.reports_service import reports_analytics  # noqa: E402
from app.modules.finance import ledger  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def _sale(db, inv, day, total, tax, cost, status="completed"):
    b = db.query(Branch).first()
    u = db.query(User).filter(User.username == "admin").first()
    s = Sale(invoice_number=inv, branch_id=b.id, cashier_id=u.id, subtotal=total - tax, total_amount=total, tax_amount=tax,
             total_cost=cost, status=status, payment_method="cash", created_at=datetime.combine(day, datetime.min.time()) + timedelta(hours=10))
    db.add(s)
    db.flush()
    return s


class DailyProfitLedgerTieTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            # a quiet window long before the seed data, so only these two invoices fall inside it
            cls.end = clock.today() - timedelta(days=400)
            cls.sale_day, cls.refund_day = cls.end - timedelta(days=3), cls.end - timedelta(days=1)
            _sale(db, "DT-1", cls.sale_day, 114.0, 14.0, 60.0)
            refunded = _sale(db, "DT-2", cls.sale_day, 228.0, 28.0, 120.0, status="refunded")
            med = db.query(Medicine).first()
            db.add(StockMovement(medicine_id=med.id, branch_id=refunded.branch_id, movement_type="REFUND", quantity_change=1,
                                 reference_type="REFUND", reference_id=refunded.id,
                                 created_at=datetime.combine(cls.refund_day, datetime.min.time()) + timedelta(hours=11)))
            db.commit()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _rows(self):
        with SessionLocal() as db:
            admin = db.query(User).filter(User.username == "admin").first()
            req = ExportRequest(db=db, user=admin, ar=False, branch_id=None, month=None, date_from=self.end - timedelta(days=6), date_to=self.end)
            return {r[0]: r for r in build_sheet("daily_profit", req).rows}

    def test_refunded_invoice_stays_on_its_sale_day(self):
        rows = self._rows()
        r = rows[self.sale_day.isoformat()]
        self.assertEqual(r[1], "2")  # both invoices were made that day
        self.assertEqual(r[2], "342.00")
        self.assertEqual(r[3], "120.00")  # (100 - 60) + (200 - 120): revenue is net of tax

    def test_refund_counts_negative_on_the_refund_day(self):
        rows = self._rows()
        r = rows[self.refund_day.isoformat()]
        self.assertEqual(r[1], "-1")
        self.assertEqual(r[2], "-228.00")
        self.assertEqual(r[3], "-80.00")  # revenue 200 back, cost 120 back

    def test_total_row_equals_analytics_summary(self):
        rows = self._rows()
        with SessionLocal() as db:
            admin = db.query(User).filter(User.username == "admin").first()
            an = reports_analytics(None, self.end - timedelta(days=6), self.end, False, db, admin)
        total = rows["TOTAL"]
        self.assertEqual(Decimal(total[2]), Decimal(str(an["summary"]["total_sales"])))
        self.assertEqual(Decimal(total[3]), Decimal(str(an["summary"]["total_profit"])))
        self.assertEqual(int(total[1]), an["summary"]["total_transactions"])
        self.assertEqual(Decimal(total[2]), Decimal("114.00"))  # 114 + 228 - 228
        self.assertEqual(Decimal(total[3]), Decimal("40.00"))  # (100-60) + (200-120) - (200-120)

    def test_total_row_ties_to_the_ledger_journal(self):
        """The export's profit must equal the ledger's own net income for the same days.

        reports_analytics is the function the export itself reads, so the comparison above proves the sheet is
        built from the numbers it is built from - it cannot fail. The ledger is the other book, written by
        finance.ledger.journal from the same records by different rules, and that is the tie worth pinning
        (#1463): a report that silently drops a ledger line passes the first test and fails this one."""
        rows = self._rows()
        with SessionLocal() as db:
            tb = ledger.trial_balance(ledger.journal(db, self.end - timedelta(days=6), self.end, None))
        self.assertEqual(tb["net_income"], 40.00)  # (100-60) + (200-120) - (200-120), nothing else in the window
        self.assertEqual(Decimal(rows["TOTAL"][3]), Decimal(str(tb["net_income"])),
                         "the daily profit export and the ledger must agree on the window's profit")


if __name__ == "__main__":
    unittest.main()
