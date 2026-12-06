"""Guards for the four exports the read-model sweep compared: each sheet must tie to the read model it is
built from, so a future change on one side of that seam fails a test instead of shipping a different number.

1. payables aging: per supplier the bucket columns add up to that row's Total Due, and the total row is the sum.
2. attendance: the total row is the sum of the employee rows, including an employee with no schedule ("-").
3. financial: the sheet total equals the P&L's total operating expenses for the same month.
4. low stock: the export lists exactly the medicines the medicines list calls low stock.
"""
import io
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ties_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ties.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.guards import export_guard  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Expense, Medicine, MedicineBatch, PurchaseOrder, PurchaseOrderItem, Supplier, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import header_row_index, login_headers  # noqa: E402

TODAY = clock.today()


def num(v):
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


class ReadModelExportTies(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            admin = db.query(User).filter(User.username == "admin").first()
            br = db.query(Branch).order_by(Branch.id).first()
            cls.branch_id = br.id

            # --- payables aging: one received order 40 days ago, unpaid, so it is 1-30 days overdue
            sup = Supplier(name_en="Tie Supplier", name_ar="مورد", payment_terms="Net 30",
                           balance_due=100.0, is_active=True)
            db.add(sup)
            db.flush()
            po = PurchaseOrder(po_number="TIE-PO-1", supplier_id=sup.id, branch_id=br.id, status="received",
                               total_amount=100.0, paid_amount=0.0, order_date=TODAY - timedelta(days=45),
                               received_date=TODAY - timedelta(days=40))
            db.add(po)
            db.flush()
            med = db.query(Medicine).order_by(Medicine.id).first()
            db.add(PurchaseOrderItem(purchase_order_id=po.id, medicine_id=med.id, quantity_ordered=1,
                                     quantity_received=1, unit_cost=100.0))

            # --- attendance: an employee with no schedule next to the seeded ones
            db.add(User(username="nosched", full_name_en="No Schedule", full_name_ar="بدون جدول",
                        password_hash=admin.password_hash, role="cashier", branch_id=br.id, is_active=True,
                        shift_schedule=None, salary=0))

            # --- financial: two expenses this month
            db.add_all([
                Expense(branch_id=br.id, category="rent", description="TIE-RENT", amount=1000.0,
                        expense_date=TODAY.replace(day=1), payment_method="bank_transfer"),
                Expense(branch_id=br.id, category="maintenance", description="TIE-FIX", amount=250.0,
                        expense_date=TODAY.replace(day=1), payment_method="cash"),
            ])

            # --- low stock: one below its minimum, one loose-only above it, one with only expired stock
            low = Medicine(name_en="TIE-LOW", name_ar="منخفض", barcode="TIE-LOW", min_stock=2, is_active=True,
                           purchase_price=10, selling_price=15, strips_per_box=1, tablets_per_strip=1)
            fine = Medicine(name_en="TIE-FINE", name_ar="متاح", barcode="TIE-FINE", min_stock=1, is_active=True,
                            purchase_price=10, selling_price=15, strips_per_box=1, tablets_per_strip=1)
            loose = Medicine(name_en="TIE-LOOSE", name_ar="سائب", barcode="TIE-LOOSE", min_stock=2, is_active=True,
                             purchase_price=10, selling_price=15, strips_per_box=1, tablets_per_strip=1)
            expired = Medicine(name_en="TIE-EXPIRED", name_ar="منتهي", barcode="TIE-EXPIRED", min_stock=5,
                               is_active=True, purchase_price=10, selling_price=15,
                               strips_per_box=1, tablets_per_strip=1)
            db.add_all([low, fine, loose, expired])
            db.flush()
            db.add_all([
                MedicineBatch(medicine_id=low.id, branch_id=br.id, batch_number="T1", quantity=1, loose_units=0,
                              expiry_date=TODAY + timedelta(days=200), status="active", purchase_price=10,
                              selling_price=15),
                MedicineBatch(medicine_id=fine.id, branch_id=br.id, batch_number="T2", quantity=5, loose_units=0,
                              expiry_date=TODAY + timedelta(days=200), status="active", purchase_price=10,
                              selling_price=15),
                MedicineBatch(medicine_id=loose.id, branch_id=br.id, batch_number="T3", quantity=0, loose_units=5,
                              expiry_date=TODAY + timedelta(days=200), status="active", purchase_price=10,
                              selling_price=15),
                MedicineBatch(medicine_id=expired.id, branch_id=br.id, batch_number="T4", quantity=9, loose_units=0,
                              expiry_date=TODAY - timedelta(days=5), status="active", purchase_price=10,
                              selling_price=15),
            ])
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        export_guard.reset()

    def grid(self, query):
        r = self.c.get(f"/api/reports/export?fmt=xlsx&lang=en&{query}", headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        rows = [row for row in load_workbook(io.BytesIO(r.content)).active.iter_rows(values_only=True) if any(row)]
        return rows[header_row_index(rows):]  # drop the title block above the header row

    def test_payables_aging_buckets_add_up_to_the_row_total(self):
        rows = self.grid("report_type=payables_aging")
        header, body = rows[0], rows[1:]
        self.assertEqual(header[-1], "Total Due (EGP)")
        buckets = [i for i, h in enumerate(header) if h not in ("Supplier", "Payment Terms", "Total Due (EGP)")]
        total_row = next(r for r in body if r[0] == "TOTAL")
        for r in body:
            if r is total_row:
                continue
            self.assertAlmostEqual(sum(num(r[i]) or 0 for i in buckets), num(r[-1]), places=2, msg=str(r[0]))
        for i in buckets + [len(header) - 1]:
            self.assertAlmostEqual(num(total_row[i]),
                                   sum(num(r[i]) or 0 for r in body if r is not total_row), places=2)

    def test_attendance_total_is_the_sum_of_the_employee_rows(self):
        month = TODAY.strftime("%Y-%m")
        rows = self.grid(f"report_type=attendance&month={month}")
        header, body = rows[0], rows[1:]
        total_row = next(r for r in body if r[0] == "TOTAL")
        employees = [r for r in body if r is not total_row]
        self.assertTrue(employees)
        # a cell that cannot be counted (an employee with no schedule prints "-") is skipped, never summed as zero
        # while the total quietly carries a figure for it
        for i in range(3, len(header)):
            column = [num(r[i]) for r in employees]
            expected = sum(v for v in column if v is not None)
            self.assertAlmostEqual(num(total_row[i]) or 0, expected, places=2, msg=header[i])

    def test_financial_sheet_total_equals_the_profit_and_loss_operating_expenses(self):
        rows = self.grid(f"report_type=financial&date_from={TODAY.replace(day=1)}&date_to={TODAY}")
        total_row = next(r for r in rows if r[0] == "TOTAL")
        pnl = self.c.get(f"/api/reports/profit-loss?month={TODAY.strftime('%Y-%m')}", headers=self.h["admin"])
        self.assertEqual(pnl.status_code, 200, pnl.text)
        self.assertAlmostEqual(num(total_row[5]), float(pnl.json()["total_expenses"]), places=2)

    def test_low_stock_export_lists_exactly_what_the_medicines_list_calls_low(self):
        rows = self.grid(f"report_type=low_stock&branch_id={self.branch_id}")
        exported = {r[1] for r in rows[1:] if r and r[1]}
        r = self.c.get(f"/api/medicines?low_stock_only=true&branch_id={self.branch_id}&limit=500",
                       headers=self.h["admin"])
        self.assertEqual(r.status_code, 200, r.text)
        listed = {m["name_en"] for m in r.json()}
        self.assertEqual(exported, listed)
        self.assertIn("TIE-LOW", exported)
        self.assertIn("TIE-EXPIRED", exported)      # nothing sellable: below its minimum
        self.assertNotIn("TIE-FINE", exported)
        self.assertNotIn("TIE-LOOSE", exported)     # loose tablets of an opened box are stock on hand


if __name__ == "__main__":
    unittest.main()
