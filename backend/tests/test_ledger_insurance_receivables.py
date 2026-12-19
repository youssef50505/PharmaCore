"""Insurer and company shares in the ledger: the company's part of a sale is owed (1110), a return reverses its part,
a settlement clears it, and the balance agrees with the claims."""
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_ins_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rx.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Branch, ClaimSettlement, InsuranceCompany, PartyOpeningBalance, Sale, SaleClaim, SaleReturn, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class LedgerInsuranceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            # the seed records the demo customers' opening debt as party rows; this scenario sets the aggregate
            # openings itself, so those rows come out first (they would make receivables itemised)
            db.query(PartyOpeningBalance).delete()
            admin = db.query(User).filter(User.username == "admin").first()
            br = db.query(Branch).order_by(Branch.id).first()
            co = InsuranceCompany(name_en="Test Insurer", kind="insurer")
            db.add(co)
            db.flush()
            sale = Sale(invoice_number="INS-1", branch_id=br.id, cashier_id=admin.id, subtotal=200, tax_amount=0, total_amount=200,
                        total_cost=100, status="completed", payment_method="cash", created_at=datetime(2019, 5, 3, 10))
            db.add(sale)
            db.flush()
            db.add(SaleClaim(sale_id=sale.id, company_id=co.id, coverage_pct=75, company_share=150, customer_share=50,
                             reversed_amount=75, settled_amount=40))
            # half of the invoice comes back: 100 refunded, 75 of it the company's part, so 25 cash goes out
            db.add(SaleReturn(sale_id=sale.id, branch_id=br.id, user_id=admin.id, refund_method="cash", refund_amount=100,
                              company_part=75, created_at=datetime(2019, 5, 4, 12)))
            db.add(ClaimSettlement(company_id=co.id, amount=40, method="bank", user_id=admin.id, created_at=datetime(2019, 5, 10, 9)))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    def test_a_the_company_share_is_owed_not_received(self):
        j = self.c.get("/api/ledger/journal?date_from=2019-05-03&date_to=2019-05-03", headers=self.h).json()
        lines = {l["account"]: l for l in next(e for e in j["entries"] if e["source"] == "sales")["lines"]}
        self.assertEqual(lines["1000"]["debit"], 50.0)
        self.assertEqual(lines["1110"]["debit"], 150.0)
        tb = self.c.get("/api/ledger/trial-balance?date_from=2019-05-01&date_to=2019-05-31", headers=self.h).json()
        self.assertTrue(tb["balanced"])

    def test_b_return_reverses_the_company_part_and_settlement_clears_it(self):
        b = self.c.get("/api/ledger/balance-sheet?as_of=2019-05-31", headers=self.h).json()
        amounts = {a["code"]: a["amount"] for a in b["assets"]}
        self.assertEqual(amounts["1110"], 150 - 75 - 40)
        self.assertEqual(amounts["1000"], 50 - 25)    # the customer's part in, the customer's part of the return out
        self.assertEqual(amounts["1010"], 40)         # the settlement went to the bank
        self.assertTrue(b["balanced"])
        r = self.c.get("/api/ledger/reconciliation?as_of=2019-05-31", headers=self.h).json()
        self.assertEqual(r["insurance"], {"ledger": 35.0, "claims": 35.0, "difference": 0.0, "matches": True})

    def test_c_opening_insurance_receivables_start_the_balance(self):
        out = self.c.put("/api/ledger/opening-balances", headers=self.h, json={"as_of": "2019-05-01", "insurance_receivables": 10}).json()
        self.assertEqual(out["insurance_receivables"], 10.0)
        b = self.c.get("/api/ledger/balance-sheet?as_of=2019-05-31", headers=self.h).json()
        self.assertEqual({a["code"]: a["amount"] for a in b["assets"]}["1110"], 45.0)
        self.assertTrue(b["balanced"])


if __name__ == "__main__":
    unittest.main()
