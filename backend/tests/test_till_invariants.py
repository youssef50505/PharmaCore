"""The till's invariants under conditions the demo seed never reaches: loose tablets out of a box and back, two drawers
open in one branch, and a partial return on a split-tender sale that was paid with change in the mix."""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_till_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'till.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos.shift_read_model import shift_figures  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class TillInvariantTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            cls.med = db.query(Medicine).filter(Medicine.requires_prescription == False, Medicine.controlled_class == "").first()  # noqa: E712
            cls.med_id, cls.price = cls.med.id, Decimal(str(cls.med.selling_price))
            db.add(User(username="cash1", full_name_en="c", full_name_ar="c", password_hash=hash_password("pw12345678"),
                        role="assistant", branch_id=1, is_active=True))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        cls.pharm = login(cls.c, "pharmacist", "pharma123")
        cls.cashier = login(cls.c, "cash1", "pw12345678")
        assert cls.c.post("/api/shifts/open", headers=cls.admin, json={"branch_id": 1, "opening_cash": 100}).status_code == 200

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def figures(self):
        db = SessionLocal()
        try:
            shift = db.query(Shift).filter(Shift.status == "open").order_by(Shift.id).first()
            return shift_figures(db, shift)
        finally:
            db.close()

    def sale_row(self, sale_id):
        data = self.c.get("/api/sales", headers=self.admin).json()
        return next(x for x in (data if isinstance(data, list) else data["items"]) if x["id"] == sale_id)

    def sell(self, headers=None, **body):
        payload = {"branch_id": 1, "payment_method": "cash", "amount_paid": 100000,
                   "items": [{"medicine_id": self.med_id, "quantity": 1}], **body}
        r = self.c.post("/api/sales", headers=headers or self.admin, json=payload)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_loose_tablets_come_out_of_a_box_and_go_back_into_it(self):
        db = SessionLocal()
        try:
            med = db.get(Medicine, self.med_id)
            med.strips_per_box, med.tablets_per_strip = 2, 10  # 20 tablets a box
            batch = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == self.med_id, MedicineBatch.branch_id == 1,
                                                   MedicineBatch.status == "active").first()
            batch.quantity, batch.loose_units = 12, 0
            db.commit()
            batch_id = batch.id
        finally:
            db.close()

        def stock():
            db = SessionLocal()
            try:
                b = db.get(MedicineBatch, batch_id)
                return (b.quantity, b.loose_units)
            finally:
                db.close()

        per_tablet = (self.price / Decimal("20")).quantize(Decimal("0.01"))
        sale = self.sell(items=[{"medicine_id": self.med_id, "quantity": 5, "unit": "tablet"}])
        self.assertAlmostEqual(sale["total_amount"], float(per_tablet * 5), places=2)
        self.assertEqual(stock(), (11, 15))  # one box opened, five tablets gone: 12x20 = 240 -> 235

        line = self.sale_row(sale["id"])["items"][0]
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.admin,
                        json={"items": [{"sale_item_id": line["id"], "quantity": 5}], "reason": "back"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(r.json()["refund_amount"], float(per_tablet * 5), places=2)
        self.assertEqual(stock(), (12, 0))  # the five tablets close the box again

    def test_two_drawers_keep_their_own_money_and_one_close_leaves_the_other_alone(self):
        regs = self.c.get("/api/registers", headers=self.admin, params={"branch_id": 1}).json()
        main_id = regs[0]["id"]
        made = self.c.post("/api/registers", headers=self.admin, json={"branch_id": 1, "name": "Window 2"})
        self.assertEqual(made.status_code, 200, made.text)
        second = made.json()["id"]
        opened = self.c.post("/api/shifts/open", headers=self.pharm, json={"branch_id": 1, "register_id": second, "opening_cash": 200})
        self.assertEqual(opened.status_code, 200, opened.text)

        def per_register():
            db = SessionLocal()
            try:
                return {s.register_id: shift_figures(db, s) for s in db.query(Shift).filter(Shift.status == "open").all()}
            finally:
                db.close()

        before = per_register()
        mine = self.sell()  # admin, the first drawer
        theirs = self.sell(headers=self.pharm, items=[{"medicine_id": self.med_id, "quantity": 3}])
        after = per_register()
        self.assertAlmostEqual(after[main_id]["cash_sales"] - before[main_id]["cash_sales"], float(self.price), places=2)
        self.assertAlmostEqual(after[second]["cash_sales"] - before[second]["cash_sales"], float(self.price * 3), places=2)
        self.assertAlmostEqual(after[second]["expected_cash"], 200 + float(self.price * 3), places=2)

        # the pharmacist refunds a sale made on the other drawer: the money leaves the drawer they are working in
        line = self.sale_row(mine["id"])["items"][0]
        r = self.c.post(f"/api/sales/{mine['id']}/returns", headers=self.pharm,
                        json={"items": [{"sale_item_id": line["id"], "quantity": 1}], "reason": "wrong counter"})
        self.assertEqual(r.status_code, 200, r.text)
        refunded = per_register()
        self.assertAlmostEqual(refunded[main_id]["cash_refunds"] - after[main_id]["cash_refunds"], 0, places=2)
        self.assertAlmostEqual(refunded[second]["cash_refunds"] - after[second]["cash_refunds"], float(self.price), places=2)

        db = SessionLocal()
        try:
            main_shift = db.query(Shift).filter(Shift.register_id == main_id, Shift.status == "open").first()
            main_expected = shift_figures(db, main_shift)["expected_cash"]
            main_shift_id = main_shift.id
            second_expected = shift_figures(db, db.query(Shift).filter(Shift.register_id == second, Shift.status == "open").first())["expected_cash"]
        finally:
            db.close()
        closed = self.c.post(f"/api/shifts/{main_shift_id}/close", headers=self.admin, json={"counted_cash": float(main_expected)})
        self.assertEqual(closed.status_code, 200, closed.text)
        self.assertAlmostEqual(float(closed.json()["difference"]), 0, places=2)
        db = SessionLocal()
        try:
            still = db.query(Shift).filter(Shift.register_id == second, Shift.status == "open").first()
            self.assertIsNotNone(still)
            self.assertAlmostEqual(shift_figures(db, still)["expected_cash"], second_expected, places=2)
        finally:
            db.close()

    def test_a_partial_return_on_a_split_sale_paid_with_change_gives_back_each_rail_only_its_own(self):
        total = self.price * 2
        before = self.figures()
        sale = self.sell(amount_paid=float(total + 10),
                         payments=[{"method": "cash", "amount": float(total)}, {"method": "card", "amount": 20.0}],
                         items=[{"medicine_id": self.med_id, "quantity": 2}])
        self.assertAlmostEqual(sale["change_amount"], 20.0, places=2)
        mid = self.figures()
        self.assertAlmostEqual(mid["cash_sales"] - before["cash_sales"], float(total - 20), places=2)  # the cash leg net of the change

        line = self.sale_row(sale["id"])["items"][0]
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.admin,
                        json={"items": [{"sale_item_id": line["id"], "quantity": 1}], "reason": "one back"})
        self.assertEqual(r.status_code, 200, r.text)
        ret = r.json()
        refund = Decimal(str(ret["refund_amount"]))
        rails = {k: Decimal(str(v)) for k, v in (ret["rails"] or {}).items()}
        self.assertAlmostEqual(float(sum(rails.values())), float(refund), places=2)
        paid = total  # the customer's legs add up to the bill after the change came back
        self.assertAlmostEqual(float(rails.get("cash", 0)), float((refund * (total - 20) / paid).quantize(Decimal("0.01"))), places=2)
        after = self.figures()
        self.assertAlmostEqual(after["cash_refunds"] - mid["cash_refunds"], float(rails.get("cash", 0)), places=2)
