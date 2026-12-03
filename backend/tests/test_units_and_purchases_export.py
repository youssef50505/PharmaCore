"""Analytics counts units in the smallest sellable unit (tablet when the medicine is divisible, else box) and labels it;
the purchases export honours the period and ends with a total row that covers every matching order. Isolated DB."""
import io
import os
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_units_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'u.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, PurchaseOrder, PurchaseOrderItem, Sale, SaleItem, Supplier, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

DAY = datetime(2020, 3, 10, 10)


class UnitsAndPurchasesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            admin = db.query(User).filter(User.username == "admin").first()
            br = db.query(Branch).order_by(Branch.id).first()
            m_div, m_box = db.query(Medicine).order_by(Medicine.id).limit(2).all()
            m_div.strips_per_box, m_div.tablets_per_strip = 3, 10   # 30 tablets per box
            m_box.strips_per_box, m_box.tablets_per_strip = 1, 1    # not divisible
            cls.div_id, cls.box_id = m_div.id, m_box.id

            def sale(n, items):
                s = Sale(invoice_number=f"U-{n}", branch_id=br.id, cashier_id=admin.id, subtotal=10, total_amount=10, total_cost=5,
                         status="completed", created_at=DAY)
                db.add(s)
                db.flush()
                for mid, qty, unit in items:
                    db.add(SaleItem(sale_id=s.id, medicine_id=mid, medicine_name_en="x", quantity=qty, unit=unit, unit_price=1, unit_cost=0.5, line_total=qty))

            sale(1, [(cls.div_id, 2, "box"), (cls.div_id, 5, "tablet")])   # 2 boxes + 5 tablets = 65 tablets
            sale(2, [(cls.box_id, 4, "box")])                               # 4 boxes
            sup = db.query(Supplier).first()
            for i in range(520):  # more than the old 500 cap
                po = PurchaseOrder(po_number=f"PO-U-{i}", supplier_id=sup.id, branch_id=br.id, status="received", total_amount=100.10,
                                   paid_amount=40.05, order_date=date(2020, 3, 1 + i % 28), created_at=datetime(2020, 3, 1 + i % 28, 9))
                db.add(po)
                db.flush()
                # Remaining is the received value less paid, so the order needs its received line
                db.add(PurchaseOrderItem(purchase_order_id=po.id, medicine_id=cls.box_id, quantity_ordered=1, quantity_received=1, unit_cost=100.10))
            db.add(PurchaseOrder(po_number="PO-U-OUT", supplier_id=sup.id, branch_id=br.id, status="received", total_amount=7,
                                 paid_amount=0, order_date=date(2020, 5, 1), created_at=datetime(2020, 5, 1, 9)))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_analytics_units_in_smallest_sellable_unit(self):
        d = self.c.get("/api/reports/analytics?date_from=2020-03-01&date_to=2020-03-31", headers=self.h).json()
        rows = {r["medicine_id"]: r for r in d["most_sold"]}
        self.assertEqual(rows[self.div_id]["units_sold"], 65)
        self.assertEqual(rows[self.div_id]["unit"], "tablet")
        self.assertEqual(rows[self.box_id]["units_sold"], 4)
        self.assertEqual(rows[self.box_id]["unit"], "box")
        self.assertEqual([r["medicine_id"] for r in d["most_sold"][:2]], [self.div_id, self.box_id])
        cats = {c["category"]: c for c in d["category_breakdown"]}
        self.assertEqual(sum(c["units"] for c in cats.values()), 69)

    def test_purchases_export_period_total_and_no_cap(self):
        r = self.c.get("/api/reports/export?report_type=purchases&fmt=xlsx&date_from=2020-03-01&date_to=2020-03-31", headers=self.h)
        self.assertEqual(r.status_code, 200)
        ws = load_workbook(io.BytesIO(r.content)).active
        pos = [ws.cell(row=i, column=1).value for i in range(2, ws.max_row + 1)]
        self.assertEqual(sum(1 for v in pos if str(v).startswith("PO-U-") and v != "PO-U-OUT"), 520)
        self.assertNotIn("PO-U-OUT", pos)
        last = ws.max_row
        self.assertEqual(ws.cell(row=last, column=1).value, "TOTAL")
        self.assertAlmostEqual(ws.cell(row=last, column=6).value, 520 * 100.10, places=2)
        self.assertAlmostEqual(ws.cell(row=last, column=7).value, 520 * 40.05, places=2)
        self.assertAlmostEqual(ws.cell(row=last, column=8).value, 520 * 60.05, places=2)

    def test_purchases_bad_range(self):
        self.assertEqual(self.c.get("/api/reports/export?report_type=purchases&date_from=2020-03-05&date_to=2020-03-01", headers=self.h).status_code, 400)


if __name__ == "__main__":
    unittest.main()
