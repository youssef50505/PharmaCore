"""The printed closing slip has to add up on its face.

The measured shift, from the owner's production walk: four invoices rang 46.00 + 46.00 + 33.00 in cash and one 36.00
on credit, so gross sales are 161.00 and 125.00 of cash came into the drawer. Returns were 115.00: 79.00 paid out of
the drawer in cash and 36.00 that cancelled a customer's debt. A customer paid 79.00 of debt in cash, and 50.00 of
expenses came out of the drawer.

The slip printed "Invoices 1" and "Total sales 46.00" (the net of the invoices still standing) beside "cash sales
125.00", so a reader saw one invoice for a shift that rang four and concluded the till had lost money. The per-person
net also did not visibly follow from the columns printed above it.

Nothing here changes a stored figure: the invoice count, the gross, the returns split and the drawer components are
what the same rows already say, shown so the arithmetic can be checked by hand (#1613).
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_slip_recon_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'slip.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, CustomerPayment, Expense, Medicine, MedicineBatch, Sale, SaleReturn, Shift  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

D = Decimal


class SlipReconcilesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            now = clock.now()
            # the demo seed leaves its own invoices and cash rows behind; move them out of this shift's window so
            # the drawer is made of exactly the rows this test writes
            for model in (Sale, SaleReturn, CustomerPayment, Expense):
                for row in db.query(model).all():
                    row.created_at = now - timedelta(days=10)
            db.commit()
            owner = 1
            customer = db.query(Customer).first()
            shift = Shift(branch_id=1, register_id=None, opened_by=owner, opening_cash=D("500"),
                          status="open", opened_at=now - timedelta(hours=3))
            db.add(shift)
            db.commit()
            cls.shift_id = shift.id
            for i, (method, amount) in enumerate([("cash", "46.00"), ("cash", "46.00"), ("cash", "33.00"),
                                                  ("credit", "36.00")]):
                db.add(Sale(invoice_number=f"SL-{i}", branch_id=1, cashier_id=owner, payment_method=method,
                            total_amount=D(amount), amount_paid=D(amount) if method == "cash" else D("0"),
                            status="completed", shift_id=shift.id, created_at=now - timedelta(hours=2)))
            db.commit()
            # 79.00 back out of the drawer in cash, 36.00 that cancelled the customer's debt: 115.00 of returns
            db.add(SaleReturn(sale_id=None, branch_id=1, shift_id=shift.id, user_id=owner, refund_method="cash",
                              refund_amount=D("79.00"), company_part=D("0"), debt_part=D("0"),
                              created_at=now - timedelta(hours=1)))
            db.add(SaleReturn(sale_id=None, branch_id=1, shift_id=shift.id, user_id=owner, refund_method="credit",
                              refund_amount=D("36.00"), company_part=D("0"), debt_part=D("36.00"),
                              created_at=now - timedelta(hours=1)))
            # a customer paying off debt in cash: money in the drawer that is not a sale
            db.add(CustomerPayment(customer_id=customer.id, branch_id=1, shift_id=shift.id, user_id=owner,
                                   amount=D("79.00"), method="cash", created_at=now - timedelta(hours=1)))
            db.add(Expense(branch_id=1, shift_id=shift.id, category="other", description="drawer expense",
                           amount=D("50.00"), payment_method="cash", recorded_by=owner,
                           created_at=now - timedelta(minutes=30)))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        # the owner counts the drawer and closes the shift, which is when the slip is produced
        r = cls.c.post(f"/api/shifts/{cls.shift_id}/close", headers=cls.h,
                       json={"counted_cash": 30.00, "notes": "", "difference_reason": "short", "close_reason": ""})
        assert r.status_code == 200, r.text
        cls.slip = r.json()["slip"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def num(self, key, src=None):
        return D(str((src or self.slip)[key]))

    def test_the_top_block_says_what_the_till_rang_before_what_came_back(self):
        # four invoices rang 161.00; 125.00 of it was cash, and 115.00 came back as returns
        self.assertEqual(self.slip["invoices_rung"], 4)
        self.assertEqual(self.num("gross_sales"), D("161.00"))
        self.assertEqual(self.num("returns_total"), D("115.00"))
        # the net of the invoices still standing, which is what "Total sales" used to say alone
        self.assertEqual(self.num("sales_total"), D("46.00"))
        self.assertEqual(self.num("gross_sales") - self.num("returns_total"), self.num("sales_total"))

    def test_the_returns_say_which_part_left_the_drawer(self):
        returns = self.slip["returns"]
        self.assertEqual(D(str(returns["total"])), D("115.00"))
        self.assertEqual(D(str(returns["cash"])), D("79.00"))
        self.assertEqual(D(str(returns["debt_cancelled"])), D("36.00"))
        self.assertEqual(D(str(returns["insurance"])), D("0.00"))
        # the three parts are the total, to the piaster
        self.assertEqual(D(str(returns["cash"])) + D(str(returns["debt_cancelled"])) + D(str(returns["insurance"])),
                         D(str(returns["total"])))

    def test_the_per_person_net_is_the_columns_printed_above_it(self):
        person = self.slip["by_person"][0]
        cash_in = D(str(person["cash_sales"]))
        other_in = (D(str(person["cash_delivery_remittances"])) + D(str(person["cash_debt_collections"]))
                    + D(str(person["cash_claim_settlements"])))
        cash_out = (D(str(person["cash_refunds"])) + D(str(person["cash_expenses"]))
                    + D(str(person["cash_supplier_payments"])))
        self.assertEqual(cash_in, D("125.00"))
        self.assertEqual(other_in, D("79.00"))
        self.assertEqual(D(str(person["cash_refunds"])), D("79.00"))
        self.assertEqual(D(str(person["cash_expenses"])), D("50.00"))
        # 125.00 in + 79.00 in - 79.00 out - 50.00 out
        self.assertEqual(D(str(person["net"])), D("75.00"))
        self.assertEqual(cash_in + other_in - cash_out, D(str(person["net"])))

    def test_the_drawer_components_add_up_to_the_printed_expected(self):
        drawer = self.slip["drawer"]
        hand = (D(str(drawer["opening"])) + D(str(drawer["cash_sales"])) + D(str(drawer["other_cash_in"]))
                - D(str(drawer["refunds_cash"])) - D(str(drawer["expenses_cash"]))
                - D(str(drawer["supplier_cash"])) - D(str(drawer["statutory_cash"])))
        self.assertEqual(D(str(drawer["opening"])), D("500.00"))
        self.assertEqual(D(str(drawer["cash_sales"])), D("125.00"))
        self.assertEqual(D(str(drawer["other_cash_in"])), D("79.00"))
        self.assertEqual(D(str(drawer["refunds_cash"])), D("79.00"))
        self.assertEqual(D(str(drawer["expenses_cash"])), D("50.00"))
        # 500.00 + 125.00 + 79.00 - 79.00 - 50.00
        self.assertEqual(hand, D("575.00"))
        self.assertEqual(D(str(drawer["expected"])), D("575.00"))
        self.assertEqual(D(str(self.slip["expected_cash"])), D("575.00"))
        # and the counted drawer is short by 545.00, which is what the slip says
        self.assertEqual(D("30.00") - D(str(drawer["expected"])), D(str(self.slip["difference"])))

    def test_the_persons_net_is_the_drawers_movement_when_one_person_held_it(self):
        # one person held this drawer: their net (75.00) is the drawer's movement, 575.00 - 500.00
        person = self.slip["by_person"][0]
        self.assertEqual(D(str(self.slip["drawer"]["expected"])) - D(str(self.slip["drawer"]["opening"])),
                         D(str(person["net"])))


class ADriverRemittanceOnTheClosingSlipTests(unittest.TestCase):
    """A pay-at-the-door invoice whose cash the driver handed over at the end of the round.

    The slip's own test measured a shift with a debt collection inside `other_cash_in`; a driver's remittance is the
    other thing that arrives through that line, and it is the one a shop with deliveries meets every day. The invoice
    itself was never drawer cash when it was rung, so it must not appear in `cash_sales` either - the money enters the
    drawer once, on the remittance, or the count expects it twice.
    """

    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            now = clock.now()
            # the demo seed's own rows are not part of this shift's drawer
            for model in (Sale, SaleReturn, CustomerPayment, Expense):
                for row in db.query(model).all():
                    row.created_at = now - timedelta(days=10)
            db.commit()
            cls.customer_id = db.query(Customer).first().id
            med = Medicine(name_en="Panadol", name_ar="بانادول", barcode="SLIP-REM-1", strips_per_box=2,
                           tablets_per_strip=12, purchase_price=25, selling_price=36.50,
                           tax_treatment="exempt", tax_reason_code="vat_exempt_medicine")
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="SLIP-REM-B1", quantity=20,
                                 loose_units=0, purchase_price=25, selling_price=36.50,
                                 expiry_date=clock.today() + timedelta(days=365)))
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200, r.text
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        # Deliberate: this file ties the printed slip to the drawer, not to VAT. The rate is pinned to zero here
        # instead of inherited from the seed, so the printed components and the expected cash agree.
        assert cls.c.put("/api/settings", headers=cls.h, json={"settings": {"tax_rate": "0"}}).status_code == 200
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500})
        assert r.status_code == 200, r.text
        cls.shift_id = (r.json().get("shift") or r.json())["id"]
        r = cls.c.post("/api/drivers", headers=cls.h, json={"name": "Slip Driver", "phone": "01000000044"})
        assert r.status_code == 200, r.text
        driver_id = r.json()["id"]
        # two boxes at 36.50, paid at the door: the till takes nothing when it is rung
        r = cls.c.post("/api/sales", headers=cls.h, json={
            "branch_id": 1, "customer_id": cls.customer_id, "payment_method": "cash", "amount_paid": 0,
            "order_type": "delivery", "collect_at_door": True, "driver_id": driver_id,
            "customer_address": "4 Test St", "items": [{"medicine_id": cls.med_id, "quantity": 2, "unit": "box"}]})
        assert r.status_code == 200, r.text
        cls.sale_id, cls.invoice_total = r.json()["id"], D(str(r.json()["total_amount"]))
        assert cls.c.post(f"/api/sales/{cls.sale_id}/delivery/start", headers=cls.h).status_code == 200
        r = cls.c.post(f"/api/sales/{cls.sale_id}/delivery/deliver", headers=cls.h,
                       json={"collected_amount": float(cls.invoice_total)})
        assert r.status_code == 200, r.text
        r = cls.c.post(f"/api/sales/{cls.sale_id}/delivery/remit", headers=cls.h,
                       json={"amount": float(cls.invoice_total)})
        assert r.status_code == 200, r.text
        # the owner counts what is in the drawer and closes it
        r = cls.c.post(f"/api/shifts/{cls.shift_id}/close", headers=cls.h,
                       json={"counted_cash": float(D("500") + cls.invoice_total)})
        assert r.status_code == 200, r.text
        cls.slip = r.json()["slip"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_the_remittance_sits_on_other_cash_in_and_not_on_cash_sales(self):
        drawer = self.slip["drawer"]
        self.assertEqual(D(str(drawer["other_cash_in"])), self.invoice_total,
                         "the driver's cash belongs on other cash in")
        self.assertEqual(D(str(drawer["cash_sales"])), D("0.00"),
                         "the invoice was not drawer cash when it was rung, so it must not count as a cash sale too")

    def test_the_printed_components_add_up_to_the_printed_expected(self):
        drawer = self.slip["drawer"]
        hand = (D(str(drawer["opening"])) + D(str(drawer["cash_sales"])) + D(str(drawer["other_cash_in"]))
                - D(str(drawer["refunds_cash"])) - D(str(drawer["expenses_cash"]))
                - D(str(drawer["supplier_cash"])) - D(str(drawer["statutory_cash"])))
        # 500.00 + 0.00 + 73.00 - nothing out
        self.assertEqual(hand, D("573.00"))
        self.assertEqual(D(str(drawer["expected"])), D("573.00"))
        self.assertEqual(hand, D(str(drawer["expected"])),
                         "the lines printed on the slip must add up to the Expected printed beside them")
        self.assertEqual(D(str(self.slip["expected_cash"])), D("573.00"))
        self.assertEqual(D(str(self.slip["difference"])), D("0.00"))
