"""Daily closing: the returns lines add up to the returns total, insurer share and cancelled debt included. Issue #1482.

The sheet printed the day's returns total and then one line per payment rail. A rail carries only money that left a
drawer or a card, so the insurer's share of a returned line and the debt a return cancels were inside the total and on no
line: an insured return and a credit return of 100.00 each printed `Returns 200.00` over a single `cash 50.00` line."""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_closing_lines_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'cl.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.modules.pos.daily_closing_service import closing_export_rows  # noqa: E402
from support import login_headers  # noqa: E402


def rails_of(block):
    return {row["method"]: Decimal(str(row["amount"])) for row in block.get("by_method", [])}


class ClosingReturnsLinesAddUpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = db.query(Medicine).filter(Medicine.requires_prescription == False, Medicine.controlled_class == "").first()  # noqa: E712
            med.selling_price = 100.0
            cls.med_id = med.id
            db.commit()
        cls.c = TestClient(app)
        h = login_headers(cls.c, {"admin": ("admin", "admin123"), "pharm": ("pharmacist", "pharma123")})
        cls.admin, cls.pharm = h["admin"], h["pharm"]
        regs = cls.c.get("/api/registers", headers=cls.admin, params={"branch_id": 1}).json()
        cls.c.post("/api/shifts/open", headers=cls.pharm, json={"branch_id": 1, "register_id": regs[0]["id"], "opening_cash": 500})
        r = cls.c.post("/api/customers", headers=cls.admin, json={"name_en": "Lines", "phone": "01200001482", "address": "12 Nile Street"})
        cls.cust = r.json()["id"]
        co = cls.c.post("/api/insurance/companies", headers=cls.admin, json={"name_en": "LinesCo", "default_coverage_pct": 0}).json()["id"]
        cls.pol = cls.c.post(f"/api/customers/{cls.cust}/policies", headers=cls.admin,
                             json={"company_id": co, "member_no": "N1", "coverage_pct": 50}).json()["id"]

    def closing(self):
        r = self.c.get("/api/finance/daily-closing", headers=self.admin, params={"day": clock.today().isoformat()})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def sell(self, method, paid, **extra):
        body = {"branch_id": 1, "payment_method": method, "amount_paid": paid, "customer_id": self.cust,
                "items": [{"medicine_id": self.med_id, "quantity": 2}], **extra}
        r = self.c.post("/api/sales", headers=self.pharm, json=body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def one_box_back(self, sale):
        r = self.c.post(f"/api/sales/{sale['id']}/returns", headers=self.pharm,
                        json={"items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}], "reason": "qc"})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_an_insured_return_and_a_credit_return_have_a_line_each(self):
        before = self.closing()["returns"]
        insured = self.sell("cash", 1000, insurance_policy_id=self.pol)  # 200.00: the insurer 100.00, the customer 100.00
        back = self.one_box_back(insured)
        self.assertEqual((back["refund_amount"], back["company_part"]), (100.0, 50.0))
        credit = self.sell("credit", 0)
        back2 = self.one_box_back(credit)
        self.assertEqual(back2["debt_part"], 100.0)

        after = self.closing()["returns"]
        delta = {k: v - rails_of(before).get(k, Decimal("0")) for k, v in rails_of(after).items()}
        self.assertEqual(Decimal(str(after["total"])) - Decimal(str(before["total"])), Decimal("200"))
        self.assertEqual(delta.get("insurance"), Decimal("50"))  # the insurer's share of the returned box
        self.assertEqual(delta.get("debt_cancelled"), Decimal("100"))  # the debt the credit return cancelled
        self.assertEqual(delta.get("cash"), Decimal("50"))
        self.assertEqual(sum(rails_of(after).values()), Decimal(str(after["total"])), "the lines add up to the total")

    def test_whole_invoice_refunds_add_up_too(self):
        # a credit invoice refunded whole cancels its debt (an insured invoice cannot be refunded whole: it must be a return)
        before = self.closing()["returns"]
        credit = self.sell("credit", 0)
        r = self.c.post(f"/api/sales/{credit['id']}/refund", headers=self.pharm); self.assertEqual(r.status_code, 200, r.text)
        after = self.closing()["returns"]
        delta = {k: v - rails_of(before).get(k, Decimal("0")) for k, v in rails_of(after).items()}
        self.assertEqual(delta.get("debt_cancelled"), Decimal("200"))
        self.assertEqual(sum(rails_of(after).values()), Decimal(str(after["total"])), rails_of(after))

    def test_the_printed_sheet_adds_up_too(self):
        insured = self.sell("cash", 1000, insurance_policy_id=self.pol)
        self.one_box_back(insured)
        d = self.closing()
        for ar in (False, True):
            rows = closing_export_rows(d, ar)
            start = next(i for i, r in enumerate(rows) if r[0] in ("Returns", "المرتجعات"))
            end = next(i for i, r in enumerate(rows) if r[0] in ("Net sales", "صافي المبيعات"))
            lines = [Decimal(r[1]) for r in rows[start + 1:end]]
            self.assertEqual(sum(lines), Decimal(rows[start][1]), f"ar={ar}: {rows[start:end]}")
            self.assertFalse(any("debt_cancelled" in r[0] for r in rows), "the line is worded for a person, not a code")


if __name__ == "__main__":
    unittest.main()
