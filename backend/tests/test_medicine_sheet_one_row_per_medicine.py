"""Exports: the per-medicine sheet holds exactly one row per medicine sold.

The sheet lists every medicine sold in the period, then the TOTAL row, then - when the period mixes boxes and
tablets - one row per unit under the total carrying a unit and a quantity and nothing else (#1171). A reader who
opens the file has to be able to tell a medicine row from a breakdown row, so the contract this test pins is:

  * one row per medicine sold, no medicine twice, and the same set of medicines the API report returns;
  * exactly one TOTAL row;
  * every breakdown row under the total carries no medicine name and no money, only a unit and a quantity;
  * the breakdown quantities add up to the same units as the medicine rows, per unit.

The last point is what makes a fan-out fail here: if the sheet ever emits a medicine twice (a join that returns
two rows for one medicine, a pack that splits into two units, a refund row per unit), the row count stops matching
the medicines sold even when every individual figure still looks plausible. Isolated temporary SQLite database.
"""
import io
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_medsheet_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'medsheet.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, Sale, SaleItem, User  # noqa: E402
from app.modules.analytics.reports_service import sales_by_medicine_report  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def _is_total(row) -> bool:
    """The period total row: TOTAL in the English sheet, الإجمالي in the Arabic one."""
    label = str(row[0] or "").strip()
    return label.upper().startswith("TOTAL") or label.startswith("الإجمالي")


def _at(day, hour=10):
    return datetime.combine(day, datetime.min.time()) + timedelta(hours=hour)


class MedicineSheetRows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            # a quiet window long before the seeded invoices, so only these lines fall inside it
            cls.day = clock.today() - timedelta(days=430)
            b = db.query(Branch).first()
            u = db.query(User).filter(User.username == "admin").first()
            cls.branch_id = b.id

            def medicine(en, ar, spb, tps):
                m = Medicine(name_en=en, name_ar=ar, barcode=en[:5].upper(), purchase_price=60.0,
                             selling_price=100.0, strips_per_box=spb, tablets_per_strip=tps, min_stock=0,
                             is_active=True)
                db.add(m)
                db.flush()
                return m

            box_only = medicine("ROW-BOX", "علبة فقط", 1, 1)
            split = medicine("ROW-SPLIT", "شريط", 2, 10)   # 20 tablets in a box
            loose = medicine("ROW-LOOSE", "أقراص", 3, 10)  # 30 tablets in a box, sold only loose
            sale = Sale(invoice_number="ROW-1", branch_id=b.id, cashier_id=u.id, subtotal=340.0,
                        total_amount=340.0, tax_amount=0.0, total_cost=100.0, status="completed",
                        payment_method="cash", created_at=_at(cls.day))
            db.add(sale)
            db.flush()
            for med, qty, unit, line, cost in (
                (box_only, 1, "box", 100.0, 60.0),
                (split, 1, "box", 100.0, 60.0),     # a box of a splitting medicine
                (split, 4, "tablet", 40.0, 3.0),    # and the same medicine loose, so it fans out if anything joins
                (loose, 10, "tablet", 100.0, 1.0),
            ):
                db.add(SaleItem(sale_id=sale.id, medicine_id=med.id, medicine_name_en=med.name_en,
                                medicine_name_ar=med.name_ar, quantity=qty, unit=unit,
                                unit_price=line / qty, unit_cost=cost, line_total=line))
            db.commit()
        cls.client = TestClient(app)
        r = cls.client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def grid(self, lang="en"):
        r = self.client.get("/api/reports/export?report_type=sales_by_medicine&fmt=xlsx&lang=%s"
                            "&date_from=%s&date_to=%s" % (lang, self.day, self.day), headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return [[c.value for c in row] for row in load_workbook(io.BytesIO(r.content)).active.iter_rows()]

    def parts(self, lang="en"):
        """(header, medicine rows, total row, breakdown rows) out of the sheet, by the cells they carry."""
        grid = self.grid(lang)
        start = next(i for i, row in enumerate(grid)
                     if row and all(c not in (None, "") for c in row) and len(row) > 1)
        header = [str(h) for h in grid[start]]
        rows = [r for r in grid[start + 1:] if r and any(c not in (None, "") for c in r)]
        total_at = next(i for i, r in enumerate(rows) if _is_total(r))
        medicine_rows = rows[:total_at]
        total = rows[total_at]
        breakdown = rows[total_at + 1:]
        return header, medicine_rows, total, breakdown

    def report_rows(self):
        with SessionLocal() as db:
            user = db.query(User).filter(User.username == "admin").first()
            data = sales_by_medicine_report(self.branch_id, self.day, self.day, db, user)
        return data["rows"]

    def test_the_sheet_has_exactly_one_row_per_medicine_sold(self):
        _, medicine_rows, _, _ = self.parts()
        names = [str(r[0]).strip() for r in medicine_rows]
        self.assertEqual(len(names), len(set(names)), f"a medicine is listed twice: {names}")
        reported = {r["name_en"] for r in self.report_rows()}
        self.assertEqual(set(names), reported, f"the sheet and the report disagree on which medicines sold: {names}")
        self.assertEqual(len(medicine_rows), 3, names)

    def test_there_is_one_total_row_and_it_is_the_only_row_without_a_medicine_above_the_breakdown(self):
        header, medicine_rows, total, _ = self.parts()
        self.assertTrue(_is_total(total), total)
        money_cols = [i for i, h in enumerate(header) if "EGP" in h]
        self.assertTrue(money_cols, header)
        for row in medicine_rows:
            for i in money_cols:
                self.assertNotEqual(row[i] in (None, ""), True, f"a medicine row has no money in column {i}: {row}")

    def test_every_breakdown_row_carries_no_medicine_name_and_no_money(self):
        header, _, _, breakdown = self.parts()
        self.assertTrue(breakdown, "a mixed period must show the per-unit breakdown under the total")
        money_cols = [i for i, h in enumerate(header) if "EGP" in h]
        unit_col = next(i for i, h in enumerate(header) if h.strip().lower() in ("unit", "الوحدة"))
        for row in breakdown:
            self.assertIn(row[0], (None, ""), f"a breakdown row names a medicine, so it reads as a sale row: {row}")
            for i in money_cols:
                self.assertIn(row[i], (None, ""), f"a breakdown row carries money in column {i}: {row}")
            self.assertNotIn(row[unit_col], (None, ""), f"a breakdown row carries no unit: {row}")

    def test_the_breakdown_quantities_add_up_to_the_medicine_rows_per_unit(self):
        header, medicine_rows, _, breakdown = self.parts()
        unit_col = next(i for i, h in enumerate(header) if h.strip().lower() in ("unit", "الوحدة"))
        qty_col = next(i for i, h in enumerate(header) if "Units Sold" in h or "الكمية" in h)
        by_unit = {}
        for row in medicine_rows:
            by_unit[row[unit_col]] = by_unit.get(row[unit_col], 0) + int(row[qty_col] or 0)
        from_breakdown = {row[unit_col]: int(row[qty_col] or 0) for row in breakdown}
        self.assertEqual(from_breakdown, by_unit, "the breakdown under the total disagrees with the medicine rows")

    def test_the_arabic_sheet_has_the_same_row_shape(self):
        en_header, en_rows, en_total, en_breakdown = self.parts("en")
        ar_header, ar_rows, ar_total, ar_breakdown = self.parts("ar")
        self.assertEqual(len(ar_rows), len(en_rows))
        self.assertEqual(len(ar_breakdown), len(en_breakdown))
        self.assertTrue(str(ar_total[0]).strip(), ar_total)


if __name__ == "__main__":
    unittest.main()
