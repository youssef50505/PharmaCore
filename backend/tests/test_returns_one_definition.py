"""One definition of a day's returns: the day sheet, the shift slip and the profit and loss must agree, and the parts
must add up to the total.

The measured day, from the owner's report: two sales totalling 68.40, an insured return of one box (refund 17.10 =
insurer 13.68 + cash 3.42) and a credit return of one box (refund 17.10, debt cancelled, no cash). Returns are 34.20
and the cash actually refunded is 3.42. The day sheet printed 34.20 over a single "cash 3.42" line, so its block did
not add up and the insurer's 13.68 and the cancelled 17.10 were nowhere; the shift slip called 3.42 the returns
total. One definition now feeds all three documents (#1543).
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_returnone_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'r1.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Sale, SaleReturn, Shift  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos import shift_read_model  # noqa: E402
from app.modules.pos.api.daily_closing import closing_export_rows  # noqa: E402

D = Decimal


class ReturnsOneDefinitionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            now = clock.now()
            cashier = db.query(Sale.cashier_id).first()
            owner = 1
            cls.sale_a = Sale(invoice_number="R1-A", branch_id=1, cashier_id=owner, payment_method="cash",
                              total_amount=D("34.20"), amount_paid=D("34.20"), status="completed",
                              created_at=now - timedelta(hours=2))
            cls.sale_b = Sale(invoice_number="R1-B", branch_id=1, cashier_id=owner, payment_method="credit",
                              total_amount=D("34.20"), amount_paid=D("0"), status="completed",
                              created_at=now - timedelta(hours=2))
            db.add_all([cls.sale_a, cls.sale_b])
            db.commit()
            # an insured return of one box: the insurer carries 13.68 of it, the drawer hands back 3.42
            db.add(SaleReturn(sale_id=cls.sale_a.id, branch_id=1, user_id=owner, refund_method="cash",
                              refund_amount=D("17.10"), company_part=D("13.68"), debt_part=D("0"),
                              created_at=now - timedelta(hours=1)))
            # a credit return of one box: nothing left the drawer, the customer's debt is cancelled
            db.add(SaleReturn(sale_id=cls.sale_b.id, branch_id=1, user_id=owner, refund_method="credit",
                              refund_amount=D("17.10"), company_part=D("0"), debt_part=D("17.10"),
                              created_at=now - timedelta(hours=1)))
            db.commit()
            shift = Shift(branch_id=1, register_id=None, opened_by=owner, opening_cash=D("500"),
                          status="open", opened_at=now - timedelta(hours=3))
            db.add(shift)
            db.commit()
            cls.shift_id = shift.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def day(self):
        r = self.c.get("/api/finance/daily-closing", headers=self.h, params={"date": clock.today().isoformat()})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_the_parts_of_the_returns_add_up_to_the_total(self):
        returns = self.day()["returns"]
        self.assertEqual(D(str(returns["total"])), D("34.20"))
        self.assertEqual(D(str(returns["cash"])), D("3.42"))
        self.assertEqual(D(str(returns["insurance"])), D("13.68"))
        self.assertEqual(D(str(returns["debt_cancelled"])), D("17.10"))
        parts = D(str(returns["cash"])) + D(str(returns["insurance"])) + D(str(returns["debt_cancelled"]))
        self.assertEqual(parts, D(str(returns["total"])), "the printed parts must add up to the printed total")
        rails = sum((D(str(row["amount"])) for row in returns["by_method"]), D("0"))
        self.assertEqual(rails, D("3.42"), "only the cash part went back on a rail")

    def test_the_exported_sheet_prints_the_three_parts_and_they_add_up(self):
        d = self.day()
        rows = closing_export_rows(d, ar=False)
        start = next(i for i, r in enumerate(rows) if r[0] == "Returns")
        block = []
        for row in rows[start + 1:]:
            if not row[0].startswith("  "):
                break
            block.append(row)
        total_row = rows[start]
        self.assertEqual(D(total_row[1]), D("34.20"))
        self.assertEqual([r[0] for r in block],
                         ["  cash", "  of which the insurer's share reversed", "  of which debt cancelled"], block)
        self.assertEqual(sum((D(r[1]) for r in block), D("0")), D(total_row[1]))

    def test_the_shift_slip_reports_the_returns_and_not_just_the_cash(self):
        db = SessionLocal()
        try:
            shift = db.get(Shift, self.shift_id)
            fig = shift_read_model.shift_figures(db, shift)
            slip = shift_read_model.close_slip(db, shift, fig, "Owner", owner=True)
        finally:
            db.close()
        self.assertEqual(D(str(slip["returns_total"])), D("34.20"))
        self.assertEqual(D(str(slip["returns"]["cash"])), D("3.42"))
        self.assertEqual(D(str(slip["returns"]["insurance"])), D("13.68"))
        self.assertEqual(D(str(slip["returns"]["debt_cancelled"])), D("17.10"))
        self.assertEqual(D(str(slip["cash_refunds"])), D("3.42"), "the drawer figure stays the cash that left it")

    def test_the_profit_and_loss_counts_the_same_returns(self):
        r = self.c.get("/api/reports/profit-loss", headers=self.h, params={"month": clock.today().strftime("%Y-%m")})
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        refunded = D(str(body["info"]["refunded_total"]))
        self.assertEqual(refunded, D(str(self.day()["returns"]["total"])),
                         "the profit and loss and the day sheet must not disagree about what the day gave back")
