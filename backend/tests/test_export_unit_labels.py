"""Exports: the Arabic per-medicine sheet says the unit in Arabic.

The report counts each medicine in boxes or in tablets and the sheet prints that word in its Unit column. The Arabic
export translates the headers and every other value the system itself writes (payment methods, statuses, expense
categories), but not the unit, so an Arabic sheet the owner sends out carried "box" and "tablet" in English. Isolated
temporary SQLite database.
"""
import io
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_unitlabels_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'unitlabels.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, Sale, SaleItem, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def _arabic(cell) -> bool:
    return any("\u0600" <= ch <= "\u06ff" for ch in str(cell or ""))


class ExportUnitLabels(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        cls.day = clock.today() - timedelta(days=500)
        with SessionLocal() as db:
            seed_database(db)
            b = db.query(Branch).first()
            u = db.query(User).filter(User.username == "admin").first()
            cls.branch_id = b.id
            box_only = Medicine(name_en="LBL-BOX", name_ar="علبة", barcode="LBLBOX", purchase_price=10,
                                selling_price=40, min_stock=0, strips_per_box=1, tablets_per_strip=1)
            split = Medicine(name_en="LBL-SPLIT", name_ar="شريط", barcode="LBLSPLIT", purchase_price=10,
                             selling_price=40, min_stock=0, strips_per_box=2, tablets_per_strip=10)
            db.add_all([box_only, split])
            db.flush()
            sale = Sale(invoice_number="LBL-1", branch_id=b.id, cashier_id=u.id, subtotal=120.0, total_amount=120.0,
                        tax_amount=0.0, total_cost=30.0, status="completed", payment_method="cash",
                        created_at=datetime.combine(cls.day, datetime.min.time()) + timedelta(hours=10))
            db.add(sale)
            db.flush()
            db.add_all([
                SaleItem(sale_id=sale.id, medicine_id=box_only.id, medicine_name_en=box_only.name_en,
                         medicine_name_ar=box_only.name_ar, quantity=1, unit="box", unit_price=40.0,
                         unit_cost=10.0, line_total=40.0),
                SaleItem(sale_id=sale.id, medicine_id=split.id, medicine_name_en=split.name_en,
                         medicine_name_ar=split.name_ar, quantity=2, unit="box", unit_price=40.0,
                         unit_cost=10.0, line_total=80.0),
            ])
            db.commit()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sheet(self, lang):
        r = self.c.get(f"/api/reports/export?report_type=sales_by_medicine&fmt=xlsx&lang={lang}"
                       f"&date_from={self.day}&date_to={self.day}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return [[c.value for c in row] for row in load_workbook(io.BytesIO(r.content)).active.iter_rows()]

    def unit_column(self, grid):
        """The Unit cells of the data rows, header and total row excluded."""
        start = next(i for i, row in enumerate(grid) if row and all(c not in (None, "") for c in row) and len(row) > 1)
        header = [str(h) for h in grid[start]]
        col = header.index("الوحدة") if "الوحدة" in header else 1
        out = []
        for row in grid[start + 1:]:
            if not row or len(row) <= col:
                continue
            label = str(row[0] or "").strip()
            if label.startswith("TOTAL") or label.startswith("الإجمالي"):
                continue
            # The sheet ends with one breakdown row per unit ("", "box", "1207", "") because a total across a
            # mixed period cannot add boxes to tablets. Those rows name a unit but are not medicines, so they
            # are not data rows here either.
            if not label:
                continue
            out.append(row[col])
        return out

    def test_the_arabic_sheet_names_the_unit_in_arabic(self):
        units = [u for u in self.unit_column(self.sheet("ar")) if u not in (None, "")]
        self.assertEqual(len(units), 2, units)  # one box medicine, one that counts in tablets
        for unit in units:
            self.assertTrue(_arabic(unit), f"the Arabic sheet carried the English unit {unit!r}")

    def test_the_english_sheet_is_unchanged(self):
        units = [u for u in self.unit_column(self.sheet("en")) if u not in (None, "")]
        self.assertEqual(sorted(str(u) for u in units), ["box", "tablet"], units)


if __name__ == "__main__":
    unittest.main()
