"""A receipt for a sale paid across two rails has to say how much went on each.

The invoice prints "Payment: CASH" and "Paid / Change 136.00 / 0.00" for a sale paid 100.00 cash and 36.00 on the
card, so the paper says the whole bill was cash and the customer's card payment appears nowhere."""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_receipt_split_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'r.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Sale, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.services import _sale_receipt_rows  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class ReceiptSplitTenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = db.query(Medicine).filter(Medicine.requires_prescription == False,  # noqa: E712
                                            Medicine.controlled_class == "").first()
            cls.med_id, cls.price = med.id, Decimal(str(med.selling_price))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")
        r = cls.c.post("/api/shifts/open", headers=cls.admin, json={"branch_id": 1, "opening_cash": 0})
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def rows_for(self, sale_id):
        db = SessionLocal()
        try:
            return _sale_receipt_rows(db.get(Sale, sale_id))
        finally:
            db.close()

    def labels(self, rows):
        return {r[3]: r[4] for r in rows}

    def test_a_split_sale_names_each_rail_and_its_amount(self):
        total = self.price * 2
        card = Decimal("36.00")
        r = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": float(total),
            "payments": [{"method": "cash", "amount": float(total - card)}, {"method": "card", "amount": float(card)}],
            "items": [{"medicine_id": self.med_id, "quantity": 2}]})
        self.assertEqual(r.status_code, 200, r.text)
        labels = self.labels(self.rows_for(r.json()["id"]))
        self.assertEqual(Decimal(labels.get("Cash", "0")), total - card, labels)
        self.assertEqual(Decimal(labels.get("Card", "0")), card, labels)
        self.assertEqual(Decimal(labels["Paid / Change"].split(" / ")[0]), total, labels)

    def test_a_single_tender_sale_gets_no_rail_lines(self):
        r = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": float(self.price * 2),
            "items": [{"medicine_id": self.med_id, "quantity": 2}]})
        self.assertEqual(r.status_code, 200, r.text)
        labels = self.labels(self.rows_for(r.json()["id"]))
        self.assertNotIn("Cash", labels, labels)
        self.assertNotIn("Card", labels, labels)

    def test_an_insured_split_sale_does_not_repeat_the_insurer_leg(self):
        co = self.c.post("/api/insurance/companies", headers=self.admin,
                         json={"name_en": "SplitCo", "default_coverage_pct": 50}).json()
        cu = self.c.post("/api/customers", headers=self.admin,
                         json={"name_en": "Split Cust", "phone": "01100007777", "address": "12 Nile Street"}).json()
        pol = self.c.post(f"/api/customers/{cu['id']}/policies", headers=self.admin,
                          json={"company_id": co["id"]}).json()
        total = self.price * 2
        # the insurer covers half; the two rails have to add up to exactly that half, so the second one takes the
        # piaster the first cannot hold (a shelf price whose half is not divisible by two loses one otherwise)
        half = (total / 2).quantize(Decimal("0.01"))
        cash_part = (half / 2).quantize(Decimal("0.01"))
        card_part = half - cash_part
        r = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "customer_id": cu["id"], "insurance_policy_id": pol["id"], "amount_paid": float(half),
            "payments": [{"method": "cash", "amount": float(cash_part)}, {"method": "card", "amount": float(card_part)}],
            "items": [{"medicine_id": self.med_id, "quantity": 2}]})
        self.assertEqual(r.status_code, 200, r.text)
        rows = self.rows_for(r.json()["id"])
        labels = self.labels(rows)
        self.assertEqual(Decimal(labels.get("Cash", "0")), cash_part, labels)
        self.assertEqual(Decimal(labels.get("Card", "0")), card_part, labels)
        self.assertNotIn("Insurance", labels, "the insurer's share already has its own line")
        insurer_rows = [r for r in rows if r[3].startswith("Insurer share")]
        self.assertEqual(len(insurer_rows), 1, rows)
