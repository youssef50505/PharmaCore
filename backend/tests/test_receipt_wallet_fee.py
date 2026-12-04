"""A wallet payment carries a fee on top of the bill; the receipt has to say so or its own numbers do not add up.

The invoice prints "TOTAL 136.00 EGP" and "Paid / Change 138.36 / 1.00" for a sale paid through Vodafone Cash with
a 1% fee: the customer handed over 1.36 that appears nowhere on the paper, and the cashier has no line to point at
when he is asked what the extra money was."""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_receipt_wallet_"))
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


def money(value: str) -> Decimal:
    return Decimal(value.replace(" EGP", "").strip())


class ReceiptWalletFeeTests(unittest.TestCase):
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

    def wallet_sale(self, quantity, payments=None):
        total = self.price * quantity
        fee = (total * Decimal("0.01")).quantize(Decimal("0.01"))
        body = {"branch_id": 1, "payment_method": "wallet", "amount_paid": float(total + fee),
                "items": [{"medicine_id": self.med_id, "quantity": quantity}]}
        if payments:
            body["payments"] = payments
        r = self.c.post("/api/sales", headers=self.admin, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json(), total, fee

    def test_a_wallet_sale_receipt_names_the_fee_and_adds_up(self):
        sale, total, fee = self.wallet_sale(2)
        self.assertEqual(Decimal(str(sale["wallet_fee"])), fee)
        labels = self.labels(self.rows_for(sale["id"]))
        self.assertIn("Wallet fee", labels, f"the fee the customer paid is not on the receipt: {labels}")
        self.assertEqual(money(labels["Wallet fee"]), fee)
        paid, change = (money(x) for x in labels["Paid / Change"].split("/"))
        self.assertEqual(money(labels["TOTAL"]) + fee - change, paid,
                         "the receipt's own figures do not add up to what the customer handed over")

    def test_b_a_cash_sale_has_no_wallet_fee_line(self):
        total = self.price * 2
        r = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": float(total),
            "items": [{"medicine_id": self.med_id, "quantity": 2}]})
        self.assertEqual(r.status_code, 200, r.text)
        labels = self.labels(self.rows_for(r.json()["id"]))
        self.assertNotIn("Wallet fee", labels, "a cash sale must not print a wallet fee")

    def test_c_a_split_sale_with_a_wallet_leg_shows_the_fee_once(self):
        total = self.price * 2
        cash = Decimal("50.00")
        wallet = total - cash
        fee = (wallet * Decimal("0.01")).quantize(Decimal("0.01"))
        wallet_leg = wallet + fee  # a split tender has to cover the fee too: the legs are what is handed over
        r = self.c.post("/api/sales", headers=self.admin, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": float(total + fee),
            "payments": [{"method": "cash", "amount": float(cash)}, {"method": "wallet", "amount": float(wallet_leg)}],
            "items": [{"medicine_id": self.med_id, "quantity": 2}]})
        self.assertEqual(r.status_code, 200, r.text)
        sale = r.json()
        self.assertEqual(Decimal(str(sale["wallet_fee"])), fee, sale)
        rows = self.rows_for(sale["id"])
        fee_rows = [r for r in rows if r[3] == "Wallet fee"]
        self.assertEqual(len(fee_rows), 1, f"the fee line is missing or repeated: {[r[3] for r in rows]}")
        self.assertEqual(money(fee_rows[0][4]), fee)


if __name__ == "__main__":
    unittest.main()
