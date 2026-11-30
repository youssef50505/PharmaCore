"""A whole-invoice refund is paid out of the drawer that hands the money back.

Two drawers open in one branch: the sale is made at drawer A and refunded at drawer B. Drawer A keeps counting
the cash it took in, drawer B counts the money it paid out, and the two together still add up to the opening
cash. A sale refunded before registers existed (no `refund_shift_id`) keeps the old rule: its own drawer counts
it. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_refund_drawer_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'refund.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Sale, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos.shift_read_model import figures_by_person, shift_figures  # noqa: E402
from support import login_headers  # noqa: E402

OPENING_A = 1000.0
OPENING_B = 500.0


class RefundDrawerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.commit()
            cls = type(self)
            cls.branch = db.query(User).filter(User.username == "admin").first().branch_id
            cls.med = db.query(Medicine).filter(Medicine.selling_price > 0).order_by(Medicine.id).first().id
        finally:
            db.close()
        self.h = login_headers(self.c, {"admin": ("admin", "admin123"), "shift": ("shift", "shift123"),
                                        "pharmacist": ("pharmacist", "pharma123")})
        me = self.c.get("/api/auth/me", headers=self.h["pharmacist"]).json()
        self.pharmacist_id = me["id"]
        self.drawers = self.open_two_drawers()

    def open_two_drawers(self):
        first = self.c.get(f"/api/registers?branch_id={self.branch}", headers=self.h["admin"]).json()[0]["id"]
        made = self.c.post("/api/registers", json={"branch_id": self.branch, "name": "Second drawer"}, headers=self.h["admin"])
        self.assertEqual(200, made.status_code, made.text)
        second = made.json()["id"]
        a = self.c.post("/api/shifts/open", headers=self.h["shift"],
                        json={"branch_id": self.branch, "register_id": first, "opening_cash": OPENING_A})
        self.assertEqual(200, a.status_code, a.text)
        b = self.c.post("/api/shifts/open", headers=self.h["admin"],
                        json={"branch_id": self.branch, "register_id": second, "opening_cash": OPENING_B,
                              "member_ids": [self.pharmacist_id]})
        self.assertEqual(200, b.status_code, b.text)
        return a.json()["id"], b.json()["id"]

    def make_sale_and_refund(self):
        sale = self.c.post("/api/sales", headers=self.h["shift"],
                           json={"branch_id": self.branch, "items": [{"medicine_id": self.med, "quantity": 2}],
                                 "payment_method": "cash", "amount_paid": 100000})
        self.assertEqual(200, sale.status_code, sale.text)
        total = float(sale.json()["total_amount"])
        refund = self.c.post(f"/api/sales/{sale.json()['id']}/refund", headers=self.h["pharmacist"])
        self.assertEqual(200, refund.status_code, refund.text)
        self.assertEqual("refunded", refund.json()["status"])
        return sale.json()["id"], total

    def figures(self, shift_id):
        db = SessionLocal()
        try:
            shift = db.query(Shift).filter(Shift.id == shift_id).first()
            return shift_figures(db, shift), figures_by_person(db, shift)
        finally:
            db.close()

    def test_refund_comes_out_of_the_drawer_that_paid_it(self):
        sale_id, total = self.make_sale_and_refund()
        drawer_a, drawer_b = self.drawers

        db = SessionLocal()
        try:
            sale = db.query(Sale).filter(Sale.id == sale_id).first()
            self.assertEqual(drawer_a, sale.shift_id, "the sale stays tagged with the drawer that took the money")
            self.assertEqual(drawer_b, sale.refund_shift_id, "the refund is tagged with the drawer that paid it")
        finally:
            db.close()

        fig_a, people_a = self.figures(drawer_a)
        self.assertAlmostEqual(OPENING_A + total, float(fig_a["expected_cash"]), places=2)
        self.assertAlmostEqual(total, float(fig_a["cash_sales"]), places=2)
        self.assertAlmostEqual(0.0, float(fig_a["cash_refunds"]), places=2)
        self.assertAlmostEqual(0.0, sum(float(p["cash_refunds"]) for p in people_a), places=2)

        fig_b, people_b = self.figures(drawer_b)
        self.assertAlmostEqual(OPENING_B - total, float(fig_b["expected_cash"]), places=2)
        self.assertAlmostEqual(0.0, float(fig_b["cash_sales"]), places=2)
        self.assertAlmostEqual(total, float(fig_b["cash_refunds"]), places=2)
        self.assertAlmostEqual(-total, sum(float(p["net"]) for p in people_b), places=2)

    def test_both_drawers_add_up_to_the_opening_cash(self):
        _sale_id, _total = self.make_sale_and_refund()
        total_expected = sum(float(self.figures(sid)[0]["expected_cash"]) for sid in self.drawers)
        self.assertAlmostEqual(OPENING_A + OPENING_B, total_expected, places=2)

    def test_second_drawer_closes_on_its_own_count(self):
        _sale_id, total = self.make_sale_and_refund()
        counted = OPENING_B - total
        # the counted cash matches what the drawer should hold: no difference, so no reason is demanded
        closed = self.c.post(f"/api/shifts/{self.drawers[1]}/close", headers=self.h["pharmacist"],
                             json={"counted_cash": counted})
        self.assertEqual(200, closed.status_code, closed.text)

    def test_refund_without_a_drawer_tag_still_counts_in_the_sale_drawer(self):
        sale_id, total = self.make_sale_and_refund()
        db = SessionLocal()
        try:  # an invoice refunded before this column existed
            db.query(Sale).filter(Sale.id == sale_id).first().refund_shift_id = None
            db.commit()
        finally:
            db.close()
        fig_a, _ = self.figures(self.drawers[0])
        fig_b, _ = self.figures(self.drawers[1])
        self.assertAlmostEqual(total, float(fig_a["cash_refunds"]), places=2)
        self.assertAlmostEqual(OPENING_A, float(fig_a["expected_cash"]), places=2)
        self.assertAlmostEqual(0.0, float(fig_b["cash_refunds"]), places=2)
        self.assertAlmostEqual(OPENING_B, float(fig_b["expected_cash"]), places=2)


if __name__ == "__main__":
    unittest.main()
