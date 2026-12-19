"""Reports: the actionable expiry list for a branch.

The per-branch expiry report answers "how much is at risk" and is owner/stock-manager only because it is cost
data. A pharmacist still has to know which batch to pull off the shelf, what it would have sold for, and whether
it can go back to the supplier. This report is that list: it never carries cost or margin, it shows a pharmacist
his own branch only, and its rows must be the same batches the per-branch report counts for the same window.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_expiry_action_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'expiry.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, PurchaseOrder, Supplier, User  # noqa: E402
from app.modules.analytics.reports_service import expiry_action_report, expiry_by_branch  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

COST_KEYS = ("purchase_price", "unit_cost", "cost", "margin", "profit", "cost_value")


class ExpiryActionReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            cls.today = clock.today()
            cls.main_branch = db.query(Branch).filter(Branch.is_main.is_(True)).first() or db.query(Branch).first()
            other = db.query(Branch).filter(Branch.id != cls.main_branch.id).first()
            if other is None:
                other = Branch(name_en="Second", name_ar="الثاني", code="BR-EXP-02", is_main=False, is_active=True)
                db.add(other)
                db.flush()
            cls.other_branch_id = other.id
            cls.owner = db.query(User).filter(User.username == "admin").first()
            cls.main_branch_id = cls.main_branch.id
            pharm = User(username="pharmexp", full_name_en="Pharm", full_name_ar="صيدلي", role="pharmacist",
                         branch_id=cls.main_branch.id, password_hash=cls.owner.password_hash, is_active=True)
            courier = User(username="deliveryexp", full_name_en="Courier", full_name_ar="توصيل", role="delivery",
                           branch_id=cls.main_branch.id, password_hash=cls.owner.password_hash, is_active=True)
            db.add_all([pharm, courier])
            supplier = db.query(Supplier).first()
            med = Medicine(name_en="Expirymed", name_ar="دواء الصلاحية", barcode="EXPY001", purchase_price=60.0,
                           selling_price=100.0, strips_per_box=2, tablets_per_strip=10, min_stock=0, is_active=True)
            db.add(med)
            db.flush()
            tpb = 20  # 2 strips x 10 tablets

            def batch(number, days, boxes, loose, branch_id, po_id=None, supplier_id=None):
                db.add(MedicineBatch(medicine_id=med.id, branch_id=branch_id, supplier_id=supplier_id,
                                     purchase_order_id=po_id, batch_number=number,
                                     expiry_date=cls.today + timedelta(days=days), quantity=boxes,
                                     loose_units=loose, initial_quantity=boxes, purchase_price=60.0,
                                     selling_price=100.0, status="active"))

            po = PurchaseOrder(po_number="PO-EXP-1", supplier_id=(supplier.id if supplier else None),
                               branch_id=cls.main_branch.id, status="received", total_amount=0.0,
                               paid_amount=0.0, order_date=cls.today - timedelta(days=20))
            if supplier is None:
                supplier = Supplier(name_en="Sup", name_ar="مورد", phone="01000000000", balance_due=0.0, is_active=True)
                db.add(supplier)
                db.flush()
                po.supplier_id = supplier.id
            db.add(po)
            db.flush()
            cls.po_id = po.id  # a batch that came in on a purchase order can go back to the supplier
            batch("EXPIRED-1", -3, 10, 0, cls.main_branch.id, supplier_id=supplier.id if supplier else None)
            batch("NEAR-1", 10, 5, 7, cls.main_branch.id, po_id=cls.po_id,
                  supplier_id=supplier.id if supplier else None)
            batch("FAR-1", 400, 50, 0, cls.main_branch.id)  # outside the window: never listed
            batch("OTHER-1", 5, 4, 0, cls.other_branch_id)
            db.commit()
            cls.tpb = tpb
            cls.expected_value = round(10 * 100.0 + (5 * 100.0 + (7 / tpb) * 100.0), 2)
            cls.c = TestClient(app)
            r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
            cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_rows_are_the_batches_the_per_branch_report_counts_for_the_same_window(self):
        with SessionLocal() as db:
            owner = db.query(User).filter(User.username == "admin").first()
            report = expiry_action_report(db, owner, branch_id=self.main_branch_id)
            per_branch = expiry_by_branch(db, owner)
        by_id = {b["branch_id"]: b for b in per_branch["branches"]}
        counted = by_id[self.main_branch_id]
        buckets = {b["bucket"]: b["batches"] for b in report["totals"]["by_bucket"]}
        # the same batches, counted the same way: expired + near in the per-branch report
        self.assertEqual(counted["expired_batches"], buckets["expired"])
        self.assertEqual(counted["near_batches"], buckets["within_30"] + buckets["within_window"])
        self.assertEqual(report["totals"]["batches"], counted["expired_batches"] + counted["near_batches"])
        self.assertNotIn("FAR-1", [r["batch_number"] for r in report["rows"]])

    def test_the_value_shown_is_what_the_batch_would_sell_for(self):
        with SessionLocal() as db:
            owner = db.query(User).filter(User.username == "admin").first()
            report = expiry_action_report(db, owner, branch_id=self.main_branch_id)
        near = next(r for r in report["rows"] if r["batch_number"] == "NEAR-1")
        # 5 boxes at 100 plus 7 loose tablets out of 20 per box
        self.assertAlmostEqual(near["sale_value"], 5 * 100.0 + (7 / self.tpb) * 100.0, places=2)
        self.assertEqual(near["tablets_per_box"], self.tpb)
        self.assertEqual(near["bucket"], "within_30")
        self.assertTrue(near["returnable"], "a batch from a purchase order can go back to the supplier")
        expired = next(r for r in report["rows"] if r["batch_number"] == "EXPIRED-1")
        self.assertEqual(expired["bucket"], "expired")
        self.assertFalse(expired["returnable"])

    def test_both_reports_value_loose_tablets_as_the_same_fraction_of_a_box(self):
        """The cost report and the shelf-price report have to agree on how many boxes a batch holds.

        A batch of 5 boxes and 7 loose tablets of a 20-tablet box is 5.35 boxes. The per-branch report prices
        that shelf at cost (60) and the action list at shelf price (100). Dividing each value by its own price
        has to give the same 5.35; otherwise the two reports disagree about the same shelf.
        """
        with SessionLocal() as db:
            owner = db.query(User).filter(User.username == "admin").first()
            branch = Branch(name_en="Loose only", name_ar="سايب", code="BR-EXP-LOOSE", is_main=False, is_active=True)
            db.add(branch)
            db.flush()
            med = Medicine(name_en="Loosemed", name_ar="سايب", barcode="EXPY-LOOSE", purchase_price=60.0,
                           selling_price=100.0, strips_per_box=2, tablets_per_strip=10, min_stock=0, is_active=True)
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=branch.id, batch_number="LOOSE-1",
                                 expiry_date=self.today + timedelta(days=10), quantity=5, loose_units=7,
                                 initial_quantity=5, purchase_price=60.0, selling_price=100.0, status="active"))
            db.commit()
            branch_id = branch.id
            report = expiry_action_report(db, owner, branch_id=branch_id)
            per_branch = expiry_by_branch(db, owner)
        self.assertEqual(len(report["rows"]), 1)
        row = report["rows"][0]
        counted = next(b for b in per_branch["branches"] if b["branch_id"] == branch_id)
        boxes_in_action_list = row["sale_value"] / 100.0
        boxes_in_cost_report = counted["near_value"] / 60.0
        self.assertAlmostEqual(boxes_in_action_list, 5 + 7 / self.tpb, places=6)
        self.assertAlmostEqual(boxes_in_cost_report, boxes_in_action_list, places=6)

    def test_no_cost_or_margin_reaches_a_pharmacist(self):
        with SessionLocal() as db:
            owner = db.query(User).filter(User.username == "admin").first()
            report = expiry_action_report(db, owner, branch_id=self.main_branch_id)
        for row in report["rows"]:
            for key in COST_KEYS:
                self.assertNotIn(key, row, f"the actionable expiry report carries {key}")
        self.assertNotIn("cost", str(report["totals"]).lower())

    def test_a_pharmacist_sees_his_own_branch_only(self):
        with SessionLocal() as db:
            pharm = db.query(User).filter(User.username == "pharmexp").first()
            report = expiry_action_report(db, pharm)
            named = expiry_action_report(db, pharm, branch_id=self.other_branch_id)
        self.assertTrue(report["rows"])
        self.assertTrue(all(r["branch_id"] == self.main_branch_id for r in report["rows"]))
        self.assertEqual(named["rows"], [], "another branch's batches are not his to act on")

    def test_a_delivery_user_is_refused(self):
        with SessionLocal() as db:
            courier = db.query(User).filter(User.username == "deliveryexp").first()
            with self.assertRaises(Exception) as caught:
                expiry_action_report(db, courier)
        self.assertEqual(getattr(caught.exception, "status_code", None), 403, caught.exception)

    def test_the_arabic_sheet_carries_the_same_total_and_never_cost(self):
        import io
        from openpyxl import load_workbook
        api = self.c.get(f"/api/reports/expiry-action?branch_id={self.main_branch_id}", headers=self.h).json()
        r = self.c.get(f"/api/reports/export?report_type=expiry_action&fmt=xlsx&lang=ar&branch_id={self.main_branch_id}",
                       headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        grid = [[c.value for c in row] for row in load_workbook(io.BytesIO(r.content)).active.iter_rows()]
        header = next(row for row in grid if row and "الصنف" in [str(c) for c in row])
        self.assertIn("قيمة البيع (ج.م)", [str(c) for c in header])
        self.assertNotIn("التكلفة", " ".join(str(c) for c in header))
        total = next(row for row in grid if row and str(row[0]) == "الإجمالي")
        self.assertAlmostEqual(float(total[6]), api["totals"]["sale_value"], places=2)

    def test_the_route_serves_the_report(self):
        r = self.c.get(f"/api/reports/expiry-action?branch_id={self.main_branch_id}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertTrue(body["rows"])
        self.assertGreater(body["totals"]["sale_value"], 0)
        for row in body["rows"]:
            for key in COST_KEYS:
                self.assertNotIn(key, row)


if __name__ == "__main__":
    unittest.main()
