"""A cash refund that takes the drawer negative is allowed, but never silent (#1489).

The shop owes the customer the money, so the return is not refused over the float: refusing leaves the customer at the
window with nothing. What the counter gets instead is the figure before the money leaves - the refund and what the
drawer will hold after it, in pounds - and the shift and the day's drawer row keep the negative figure as it is.

The QA case behind #1489: a 68.00 sale, a 68.00 cash refund, and a drawer that ends the shift 20.00 short.
"""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_drawerprev_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'dp.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.clock import today  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Medicine, SaleReturn, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class RefundDrawerPreviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = db.query(Medicine).filter(Medicine.requires_prescription == False, Medicine.controlled_class == "").first()  # noqa: E712
            med.selling_price = 68.0
            cls.med_id = med.id
            db.commit()
        cls.c = TestClient(app)
        h = login_headers(cls.c, {"admin": ("admin", "admin123"), "pharm": ("pharmacist", "pharma123")})
        cls.admin, cls.pharm = h["admin"], h["pharm"]
        regs = cls.c.get("/api/registers", headers=cls.admin, params={"branch_id": 1}).json()
        opened = cls.c.post("/api/shifts/open", headers=cls.pharm,
                            json={"branch_id": 1, "register_id": regs[0]["id"], "opening_cash": 116})
        assert opened.status_code == 200, opened.text
        cls.shift_id = opened.json()["id"]
        cls.cust = cls.c.post("/api/customers", headers=cls.admin,
                              json={"name_en": "Drawer", "phone": "01200001490", "address": "12 Nile Street"}).json()["id"]

    # helpers ---------------------------------------------------------------------------------------------------
    def sell(self):
        r = self.c.post("/api/sales", headers=self.pharm, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 68, "customer_id": self.cust,
            "items": [{"medicine_id": self.med_id, "quantity": 1}]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["total_amount"], 68.0)
        return r.json()

    def payload(self, sale):
        return {"items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}], "reason": "qc",
                "refund_method": "cash"}

    def preview(self, sale):
        r = self.c.post(f"/api/sales/{sale['id']}/return-preview", headers=self.pharm, json=self.payload(sale))
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def ret(self, sale):
        return self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.pharm, json=self.payload(sale))

    def cash_out(self, amount):
        r = self.c.post(f"/api/shifts/{self.shift_id}/cash-out", headers=self.pharm,
                        json={"category": "other", "description": "float taken to the safe", "amount": amount})
        self.assertEqual(r.status_code, 200, r.text)

    def drawer_row(self):
        day = today().isoformat()
        r = self.c.get("/api/finance/daily-closing", headers=self.admin, params={"day": day, "branch_id": 1})
        self.assertEqual(r.status_code, 200, r.text)
        rows = [s for s in r.json()["shifts"] if s["id"] == self.shift_id]
        self.assertEqual(len(rows), 1, r.text)
        return rows[0]

    # tests -----------------------------------------------------------------------------------------------------
    def test_a_drawer_that_covers_the_refund_says_what_is_left(self):
        """The preview names the refund and the drawer after it before anything is written."""
        sale = self.sell()  # opening 116.00 + 68.00 in the drawer
        with SessionLocal() as db:
            self.assertEqual(db.query(SaleReturn).filter(SaleReturn.sale_id == sale["id"]).count(), 0)
        p = self.preview(sale)
        self.assertEqual(p["refund_amount"], 68.0)
        drawer = p["drawer"]
        self.assertEqual(drawer["expected_cash_now"], 184.0)
        self.assertEqual(drawer["cash_out"], 68.0)
        self.assertEqual(drawer["expected_cash_after"], 116.0)
        self.assertFalse(drawer["goes_negative"])
        self.assertIn("٦٨٫٠٠", drawer["message_ar"])  # the Arabic sentence carries Arabic-Indic money, like the screens
        self.assertIn("١١٦٫٠٠", drawer["message_ar"])
        self.assertIn("68.00", drawer["message_en"])  # English stays Latin
        with SessionLocal() as db:  # a preview writes nothing
            self.assertEqual(db.query(SaleReturn).filter(SaleReturn.sale_id == sale["id"]).count(), 0)
        self.assertEqual(self.ret(sale).status_code, 200)

    def test_b_a_drawer_that_goes_negative_is_shown_in_pounds_and_still_pays(self):
        """The QA case: a 68.00 refund leaves the drawer at -20.00. The counter sees it, the customer is paid."""
        sale = self.sell()  # 116.00 + 68.00 = 184.00 in the drawer
        self.cash_out(136)  # the float went to the safe: 48.00 left
        p = self.preview(sale)
        drawer = p["drawer"]
        self.assertEqual(drawer["expected_cash_now"], 48.0)
        self.assertEqual(drawer["cash_out"], 68.0)
        self.assertEqual(drawer["expected_cash_after"], -20.0)
        self.assertTrue(drawer["goes_negative"])
        self.assertEqual(drawer["message_ar"], "المرتجع ٦٨٫٠٠ ج.م والدرج هيبقى سالب بـ ٢٠٫٠٠ ج.م")
        r = self.ret(sale)  # no refusal, no manager approval: the shop owes the customer
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["refund_method"], "cash")
        self.assertEqual(self.drawer_row()["expected_cash"], -20.0)  # the open drawer already reads the shortfall

    def test_c_the_shift_closes_on_the_negative_figure_and_the_day_keeps_it(self):
        """Closing does not clamp, zero or hide the negative: the count is what it is, the shortfall stays named."""
        r = self.c.post(f"/api/shifts/{self.shift_id}/close", headers=self.pharm,
                        json={"counted_cash": 0, "difference_reason": "the drawer was 20 short after the refund"})
        self.assertEqual(r.status_code, 200, r.text)
        with SessionLocal() as db:
            sh = db.get(Shift, self.shift_id)
            self.assertEqual(sh.status, "closed")
            self.assertEqual(Decimal(str(sh.expected_cash)), Decimal("-20.00"))
            self.assertEqual(Decimal(str(sh.counted_cash)), Decimal("0.00"))
        row = self.drawer_row()
        self.assertEqual(row["expected_cash"], -20.0)
        self.assertEqual(row["counted_cash"], 0.0)
        self.assertEqual(row["status"], "closed")
        # counted - expected is +20.00 and it stays that way; the row explains it instead of bending the arithmetic
        self.assertEqual(row["difference"], 20.0)
        self.assertEqual(
            row["negative_drawer_note_ar"],
            "الدرج كان متوقع يبقى سالب بـ ٢٠٫٠٠ ج.م قبل الإقفال (مرتجع كاش أكبر من النقد اللي في الدرج)، "
            "والكاشير عدّ ٠٫٠٠ ج.م، فالفرق ٢٠٫٠٠ ج.م لصالح الدرج.")


if __name__ == "__main__":
    unittest.main()
