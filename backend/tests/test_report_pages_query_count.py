"""Query-count guards for the four month-end report pages: sales by medicine, sales by customer,
per-employee sales and purchases by supplier.

The owner opens these at a month end while the shop keeps selling, and each one is a single page over
the whole period's history. Every one must answer in a CONSTANT number of SQL statements however much
history the shop carries - no N+1 over medicines, customers, employees or suppliers - and the totals
it prints must still be the rows behind them. The count is measured, then measured again after the
history doubles, and must not move. Isolated DB.

Measured on main 2026-12-28, 400 -> 800 invoices: 8, 7, 7 and 6 statements, the same before and after
the doubling (the numbers are in the PR body). A page that starts asking once per row fails here.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_reportq_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rq.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import event, insert, text  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import (  # noqa: E402
    Branch, Customer, Medicine, PurchaseOrder, PurchaseOrderItem, Sale, SaleItem, SalePayment, Supplier, User,
)
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402

INVOICES = 300        # invoices per grow; the second grow doubles the history
LINES = 3             # lines per invoice
PRICE = 30.0
COST = 20.0
NEW_CUSTOMERS = 60    # customers per grow, each with one credit invoice
NEW_POS = 30          # purchase orders per grow
PO_VALUE = 300.0
DAYS_BACK = 20        # every seeded invoice is inside the employee-sales default window (30 days)


def _money(value) -> float:
    return round(float(value), 2)


class ReportPagesQueryCountTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            cls.branch_id = db.query(Branch).order_by(Branch.id).first().id
            cls.admin_id = db.query(User).filter(User.username == "admin").first().id
            cls.med_ids = [m.id for m in db.query(Medicine).order_by(Medicine.id).limit(40).all()]
            cls.supplier_ids = [s.id for s in db.query(Supplier).order_by(Supplier.id).all()]
            cls.first_customer_id = (db.execute(text("SELECT COALESCE(MAX(id), 0) FROM customers")).scalar() or 0) + 1
        cls.client = TestClient(app)
        cls.headers = login_headers(cls.client, {"admin": ("admin", "admin123")})["admin"]
        cls.grown = {"invoices": 0, "customers": 0, "pos": 0}
        cls._grow()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    @classmethod
    def _grow(cls):
        """Add one chunk of history: invoices with lines and tenders, customers behind them, and received
        purchase orders. Bulk inserts, because a few thousand rows through the ORM is minutes, not seconds."""
        now = clock.now()
        today = clock.today()
        invoices, customers, pos = INVOICES, NEW_CUSTOMERS, NEW_POS
        start = cls.grown["invoices"]
        customer_start = cls.grown["customers"]
        po_start = cls.grown["pos"]
        with engine.begin() as conn:
            conn.execute(insert(Customer.__table__), [
                {
                    "id": cls.first_customer_id + customer_start + i,
                    "name_en": f"ReportQ Cust {customer_start + i:04d}",
                    "name_ar": f"عميل {customer_start + i:04d}",
                    "phone": f"01550{customer_start + i:06d}",
                    "phone_key": f"01550{customer_start + i:06d}",
                    "debt_balance": 0.0,
                    "created_at": now - timedelta(days=DAYS_BACK),
                }
                for i in range(customers)
            ])
            sale_rows = [
                {
                    "invoice_number": f"RQ-INV-{start + i:05d}",
                    "branch_id": cls.branch_id,
                    "cashier_id": cls.admin_id,
                    "customer_id": cls.first_customer_id + customer_start + (i % customers),
                    "subtotal": PRICE * LINES,
                    "total_amount": PRICE * LINES,
                    "total_cost": COST * LINES,
                    "amount_paid": PRICE * LINES,
                    "payment_method": "cash",
                    "status": "completed",
                    "created_at": now - timedelta(days=DAYS_BACK - (i % DAYS_BACK), minutes=i % 300),
                }
                for i in range(invoices)
            ]
            conn.execute(insert(Sale.__table__), sale_rows)
            sales = conn.execute(text(
                "SELECT id FROM sales WHERE invoice_number LIKE 'RQ-INV-%' ORDER BY id")).fetchall()
            item_rows, pay_rows = [], []
            for i, (sale_id,) in enumerate(sales):
                for k in range(LINES):
                    med = cls.med_ids[(i + k) % len(cls.med_ids)]
                    item_rows.append({
                        "sale_id": sale_id, "medicine_id": med, "medicine_name_en": f"RQ med {med}",
                        "medicine_name_ar": "دواء", "quantity": 1, "unit_price": PRICE, "unit_cost": COST,
                        "line_total": PRICE, "unit": "box",
                    })
                pay_rows.append({"sale_id": sale_id, "method": "cash", "amount": PRICE * LINES,
                                 "created_at": now - timedelta(days=DAYS_BACK)})
            conn.execute(insert(SaleItem.__table__), item_rows)
            conn.execute(insert(SalePayment.__table__), pay_rows)

            po_rows = [
                {
                    "po_number": f"RQ-PO-{po_start + i:05d}",
                    "supplier_id": cls.supplier_ids[(po_start + i) % len(cls.supplier_ids)],
                    "branch_id": cls.branch_id,
                    "status": "received",
                    "total_amount": PO_VALUE,
                    "paid_amount": PO_VALUE,
                    "order_date": today - timedelta(days=DAYS_BACK),
                    "received_date": today - timedelta(days=DAYS_BACK),
                    "created_by": cls.admin_id,
                    "created_at": now - timedelta(days=DAYS_BACK),
                }
                for i in range(pos)
            ]
            conn.execute(insert(PurchaseOrder.__table__), po_rows)
            orders = conn.execute(text(
                "SELECT id FROM purchase_orders WHERE po_number LIKE 'RQ-PO-%' ORDER BY id")).fetchall()
            conn.execute(insert(PurchaseOrderItem.__table__), [
                {"purchase_order_id": order_id, "medicine_id": cls.med_ids[i % len(cls.med_ids)],
                 "quantity_ordered": 10, "unit": "box", "quantity_received": 10, "unit_cost": COST}
                for i, (order_id,) in enumerate(orders)
            ])
        cls.grown["invoices"] += invoices
        cls.grown["customers"] += customers
        cls.grown["pos"] += pos

    def _get(self, path):
        """(response, statement count) for one call, counted on the engine cursor event."""
        seen = {"n": 0}

        def count(*_a, **_k):
            seen["n"] += 1

        event.listen(engine, "before_cursor_execute", count)
        try:
            response = self.client.get(path, headers=self.headers)
        finally:
            event.remove(engine, "before_cursor_execute", count)
        self.assertEqual(response.status_code, 200, response.text)
        return response, seen["n"]

    PAGES = {
        "sales-by-medicine": "/api/reports/sales-by-medicine",
        "sales-by-customer": "/api/reports/sales-by-customer",
        "employee-sales": "/api/reports/employee-sales",
        "purchases-by-supplier": "/api/reports/purchases-by-supplier",
    }

    def test_TC_REPORTQ_01_query_count_does_not_move_when_the_history_doubles(self):
        before = {name: self._get(path)[1] for name, path in self.PAGES.items()}
        self.__class__._grow()  # the history doubles: same page, twice the rows behind it
        after = {name: self._get(path)[1] for name, path in self.PAGES.items()}
        self.assertEqual(before, after,
                         f"a report page asked the database per row: {before} before the doubling, {after} after")

    def _seeded_revenue(self) -> float:
        with SessionLocal() as db:
            return float(db.execute(text(
                "SELECT COALESCE(SUM(si.line_total), 0) FROM sale_items si "
                "JOIN sales s ON s.id = si.sale_id WHERE s.invoice_number LIKE 'RQ-INV-%'")).scalar() or 0)

    def test_TC_REPORTQ_02_sales_by_medicine_totals_are_its_rows(self):
        body = self._get("/api/reports/sales-by-medicine")[0].json()
        rows = body["rows"]
        self.assertGreater(len(rows), 0)
        self.assertEqual(_money(body["totals"]["revenue"]), _money(sum(r["revenue"] for r in rows)))
        self.assertEqual(_money(body["totals"]["profit"]), _money(sum(r["profit"] for r in rows)))
        # A medicine counts in its own smallest unit (a splitting medicine in tablets), so the per-unit
        # breakdown is the figure that has to equal the rows, and the period's money has to carry the seeded lines.
        for unit in body["totals"]["units_by_unit"]:
            self.assertEqual(unit["units_sold"],
                             sum(r["units_sold"] for r in rows if r["unit"] == unit["unit"]),
                             f"the {unit['unit']} column of the breakdown is not its rows")
        self.assertGreaterEqual(_money(body["totals"]["revenue"]), _money(self._seeded_revenue()),
                                "the seeded sale lines are missing from the period's revenue")
        listed = {r["medicine_id"] for r in rows}
        self.assertEqual(sorted(set(self.med_ids) - listed), [],
                         "a medicine sold in the period is missing from the table")

    def test_TC_REPORTQ_03_sales_by_customer_totals_are_its_rows(self):
        body = self._get("/api/reports/sales-by-customer")[0].json()
        rows = body["rows"]
        self.assertEqual(body["totals"]["invoices"], sum(r["invoices"] for r in rows))
        self.assertEqual(_money(body["totals"]["revenue"]), _money(sum(r["revenue"] for r in rows)))
        seeded = [r for r in rows if r["name_en"].startswith("ReportQ Cust")]
        self.assertEqual(len(seeded), self.grown["customers"],
                         "a seeded customer with an invoice in the period is missing from the report")
        self.assertEqual(sum(r["invoices"] for r in seeded), self.grown["invoices"])
        self.assertEqual(_money(sum(r["revenue"] for r in seeded)),
                         _money(self.grown["invoices"] * LINES * PRICE))

    def test_TC_REPORTQ_04_employee_sales_totals_are_its_rows(self):
        body = self._get("/api/reports/employee-sales")[0].json()
        employees = body["employees"]
        self.assertEqual(body["totals"]["transactions"], sum(e["transactions"] for e in employees))
        self.assertEqual(_money(body["totals"]["total"]), _money(sum(e["total"] for e in employees)))
        admin = next(e for e in employees if e["user_id"] == self.admin_id)
        self.assertGreaterEqual(admin["transactions"], self.grown["invoices"],
                                "the seeded invoices are not counted against the cashier who rang them")

    def test_TC_REPORTQ_05_purchases_by_supplier_totals_are_its_rows(self):
        body = self._get("/api/reports/purchases-by-supplier")[0].json()
        rows = body["rows"]
        self.assertEqual(body["totals"]["orders"], sum(r["orders"] for r in rows))
        self.assertEqual(_money(body["totals"]["purchased"]), _money(sum(r["purchased"] for r in rows)))
        self.assertGreaterEqual(body["totals"]["orders"], self.grown["pos"],
                                "the seeded received orders are missing from the period")


if __name__ == "__main__":
    unittest.main()
