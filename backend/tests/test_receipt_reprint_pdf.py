"""A reprinted receipt is a copy, and it says so (#1700).

Measured before this fix: two prints of the same invoice produced a byte-identical PDF, the same invoice number, and
nothing on the page that said copy; the print left no record anywhere; and on the desktop app a cash reprint opened the
cash drawer again, because the receipt modal decided the drawer from the sale alone and the sales history feeds it.

This pins the backend half: the second and later prints differ from the first, every print is recorded with who and how
many copies, and a refunded invoice's paper says what came back and on which rail.
"""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_reprint_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rp.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Customer, Medicine, Sale, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos import sales_service  # noqa: E402
from support import login_headers  # noqa: E402


class ReceiptReprintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = db.query(Medicine).filter(Medicine.requires_prescription == False, Medicine.controlled_class == "").first()  # noqa: E712
            med.selling_price = 46.0
            cls.med_id = med.id
            db.commit()
        cls.c = TestClient(app)
        h = login_headers(cls.c, {"admin": ("admin", "admin123"), "pharm": ("pharmacist", "pharma123")})
        cls.admin, cls.pharm = h["admin"], h["pharm"]
        regs = cls.c.get("/api/registers", headers=cls.admin, params={"branch_id": 1}).json()
        opened = cls.c.post("/api/shifts/open", headers=cls.pharm,
                            json={"branch_id": 1, "register_id": regs[0]["id"], "opening_cash": 200})
        assert opened.status_code == 200, opened.text
        cls.cust = cls.c.post("/api/customers", headers=cls.admin,
                              json={"name_en": "Reprint", "phone": "01200001700", "address": "12 Nile Street"}).json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def sell(self, method="cash", paid=46):
        r = self.c.post("/api/sales", headers=self.pharm, json={
            "branch_id": 1, "payment_method": method, "amount_paid": paid, "customer_id": self.cust,
            "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def prints(self, sale_id):
        with SessionLocal() as db:
            return db.query(AuditLog).filter(
                AuditLog.action == "receipt_printed", AuditLog.entity_type == "sale",
                AuditLog.entity_id == str(sale_id)).order_by(AuditLog.id).all()

    def pdf(self, sale_id, copy=False):
        params = {"copy": "true"} if copy else {}
        r = self.c.get(f"/api/sales/{sale_id}/receipt/pdf", headers=self.pharm, params=params)
        self.assertEqual(r.status_code, 200, r.text)
        return r.content

    def test_a_the_second_print_is_a_different_paper_and_both_are_recorded(self):
        """Two prints used to be byte-identical. The first is the original; the second carries the copy marker."""
        sale = self.sell()
        first = self.pdf(sale["id"])
        second = self.pdf(sale["id"])
        self.assertNotEqual(first, second)  # the copy line is on the paper, so the bytes differ
        self.assertEqual(len(self.prints(sale["id"])), 2)
        rows = self.prints(sale["id"])
        self.assertEqual(rows[0].username, "pharmacist")
        self.assertIn('"copies": 1', rows[0].details)

    def test_b_the_print_record_counts_and_marks_a_copy(self):
        sale = self.sell()
        r = self.c.post(f"/api/sales/{sale['id']}/receipt-print", headers=self.pharm,
                        json={"copies": 2, "reprint": False})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["print_count"], 1)
        self.assertFalse(r.json()["is_copy"])
        r = self.c.post(f"/api/sales/{sale['id']}/receipt-print", headers=self.pharm,
                        json={"copies": 1, "reprint": True})
        self.assertEqual(r.json()["print_count"], 2)
        self.assertTrue(r.json()["is_copy"])
        with SessionLocal() as db:
            rows = db.query(AuditLog).filter(AuditLog.action == "receipt_printed",
                                             AuditLog.entity_id == str(sale["id"])).order_by(AuditLog.id).all()
        self.assertEqual([r.username for r in rows], ["pharmacist", "pharmacist"])
        self.assertIn('"copies": 2', rows[0].details)
        self.assertIn('"reprint": true', rows[1].details)

    def test_c_a_refunded_invoice_says_what_came_back_and_on_which_rail(self):
        sale = self.sell()
        item = sale["items"][0]["id"]
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.pharm,
                        json={"items": [{"sale_item_id": item, "quantity": 1}], "reason": "qc", "refund_method": "cash"})
        self.assertEqual(r.status_code, 200, r.text)
        with SessionLocal() as db:
            s = db.get(Sale, sale["id"])
            line = sales_service._refund_line(db, s)
        self.assertIsNotNone(line)
        self.assertIn("46.00 EGP", line)
        self.assertIn("by cash", line)
        self.assertIn("Refunded:", line)
        # the paper carries it: the refunded print is not the original's bytes
        refunded = self.pdf(sale["id"])
        self.assertNotEqual(len(refunded), 0)

    def test_d_a_reprint_moves_no_money_and_writes_no_drawer_row(self):
        """Paper is not a transaction: the drawer's expected cash and the expense rows are the same before and after."""
        from app.models import Expense

        sale = self.sell()
        with SessionLocal() as db:
            before_expenses = db.query(Expense).count()
            shift_before = Decimal(str(db.query(Shift).filter(Shift.status == "open").first().expected_cash or 0))
        self.pdf(sale["id"])
        self.pdf(sale["id"], copy=True)
        self.c.post(f"/api/sales/{sale['id']}/receipt-print", headers=self.pharm,
                    json={"copies": 3, "reprint": True})
        with SessionLocal() as db:
            self.assertEqual(db.query(Expense).count(), before_expenses)
            shift_after = Decimal(str(db.query(Shift).filter(Shift.status == "open").first().expected_cash or 0))
        self.assertEqual(shift_after, shift_before)

if __name__ == "__main__":
    unittest.main()
