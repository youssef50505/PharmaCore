"""Partial returns refund what the customer really paid (invoice discount and tax included), add up to the invoice
total, and are booked on the return day in shift figures, daily closing and the accounting rules. Isolated DB."""
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_retacc_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'ra.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.modules.finance.accounting import sale_effects, totals  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import SystemSetting, Branch, Medicine, MedicineBatch, Sale, SaleReturn, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core.clock import now as clock_now, today as clock_today  # noqa: E402

LOGINS = {"admin": ("admin", "admin123"), "shift_manager": ("shift", "shift123"), "assistant": ("assistant", "assist123")}


def _set_shop_tax_rate(rate):
    """The shop's rate is the shop's setting, not the line's: a sale may not state a rate the shop does not have."""
    db = SessionLocal()
    try:
        row = db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").first()
        if row is None:
            db.add(SystemSetting(key="tax_rate", value=str(rate)))
        else:
            row.value = str(rate)
        db.commit()
    finally:
        db.close()


class ReturnAccountingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.query(SystemSetting).filter(SystemSetting.key == "tax_rate").update({SystemSetting.value: "14"})  # the shop rate; a till cannot pick its own
            # This file measures tax arithmetic - what a refund owes back when the invoice carried tax - not which
            # products are exempt. The seeded drugs are exempt on purpose since #2212 (VAT law 67/2016), so the
            # medicines this file sells are put on the shop rate; otherwise there is no tax on the invoice to refund
            # and both assertions below would be measuring an untaxed sale.
            db.query(Medicine).update({Medicine.tax_treatment: "shop", Medicine.tax_reason_code: "shop_default"})
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {}
        for role, (u, p) in LOGINS.items():
            r = cls.c.post("/api/auth/login", json={"username": u, "password": p})
            cls.h[role] = {"Authorization": f"Bearer {r.json()['access_token']}"}
            if role == "assistant":
                cls.branch = r.json()["user"]["branch_id"]
        r = cls.c.post("/api/shifts/open", json={"opening_cash": 0}, headers=cls.h["shift_manager"])
        assert r.status_code == 200, r.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def call(self, role, method, path, body=None):
        return self.c.request(method, path, json=body, headers=self.h[role])

    def sale(self, discount=10, tax=14, qty=3):
        db = SessionLocal()
        try:
            metas = (db.query(MedicineBatch).join(Medicine, Medicine.id == MedicineBatch.medicine_id)
                     .filter(MedicineBatch.branch_id == self.branch, MedicineBatch.status == "active", MedicineBatch.quantity > 20,
                             MedicineBatch.expiry_date > clock_today(), Medicine.requires_prescription == False).limit(2).all())
            ids = [b.medicine_id for b in metas]
        finally:
            db.close()
        body = {"branch_id": self.branch, "items": [{"medicine_id": ids[0], "quantity": qty, "unit": "box"}, {"medicine_id": ids[1], "quantity": 1, "unit": "box"}],
                "payment_method": "cash", "amount_paid": 100000, "discount_amount": discount, "tax_rate": tax}
        r = _set_shop_tax_rate(body.get("tax_rate", 0))
        r = self.call("assistant", "POST", "/api/sales", body)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_returns_add_up_to_what_was_paid_with_discount_and_tax(self):
        s = self.sale()
        a, b = s["items"][0], s["items"][1]
        paid = Decimal(str(s["total_amount"]))
        got = Decimal("0")
        for item_id, qty in ((a["id"], 1), (a["id"], 2), (b["id"], 1)):
            r = self.call("assistant", "POST", f"/api/sales/{s['id']}/returns", {"items": [{"sale_item_id": item_id, "quantity": qty}]})
            self.assertEqual(r.status_code, 200, r.text)
            got += Decimal(str(r.json()["refund_amount"]))
        self.assertEqual(got, paid)  # never more, never less than the customer paid
        shown = [x for x in self.call("admin", "GET", "/api/sales").json() if x["id"] == s["id"]][0]
        self.assertEqual(shown["status"], "refunded")

    def test_one_unit_back_is_its_share_of_the_total_not_the_bare_line(self):
        s = self.sale(discount=0, tax=14, qty=3)
        a = s["items"][0]
        r = self.call("assistant", "POST", f"/api/sales/{s['id']}/returns", {"items": [{"sale_item_id": a["id"], "quantity": 1}]})
        lines = sum(i["line_total"] for i in s["items"])
        expect = s["total_amount"] * a["line_total"] / lines / 3
        self.assertAlmostEqual(r.json()["refund_amount"], expect, delta=0.02)
        self.assertGreater(r.json()["refund_amount"], a["line_total"] / 3)  # tax came back too

    def test_return_is_booked_on_the_return_day_net_of_tax(self):
        s = self.sale(discount=0, tax=14, qty=3)
        a = s["items"][0]
        r = self.call("assistant", "POST", f"/api/sales/{s['id']}/returns", {"items": [{"sale_item_id": a["id"], "quantity": 1}]})
        refund = Decimal(str(r.json()["refund_amount"]))
        db = SessionLocal()
        try:
            ret = db.query(SaleReturn).filter(SaleReturn.id == r.json()["id"]).first()
            ret.created_at = clock_now() + timedelta(days=2)
            db.commit()
            lo = datetime.combine(clock_today() + timedelta(days=2), datetime.min.time())
            t = totals([x for x in sale_effects(db, lo, lo + timedelta(days=1)) if x["sign"] < 0])
            self.assertEqual(t["refund_total"], refund)
            self.assertGreater(t["refund_tax"], 0)
            self.assertGreater(t["refund_cost"], 0)
            ret.created_at = clock_now()
            db.commit()
        finally:
            db.close()

    def test_daily_closing_counts_returns_and_other_branch_staff_get_404(self):
        s = self.sale(discount=0, tax=0, qty=3)
        a = s["items"][0]
        before = self.call("admin", "GET", f"/api/finance/daily-closing?day={clock_today().isoformat()}&branch_id={self.branch}").json()
        r = self.call("assistant", "POST", f"/api/sales/{s['id']}/returns", {"items": [{"sale_item_id": a["id"], "quantity": 1}]})
        after = self.call("admin", "GET", f"/api/finance/daily-closing?day={clock_today().isoformat()}&branch_id={self.branch}").json()
        self.assertEqual(after["returns"]["count"], before["returns"]["count"] + 1)
        self.assertAlmostEqual(after["returns"]["cash"] - before["returns"]["cash"], r.json()["refund_amount"], places=2)
        db = SessionLocal()
        try:
            other = Branch(name_en="Other", name_ar="تانى", code="OTH")
            db.add(other)
            db.commit()
            u = db.query(User).filter(User.username == "assistant").first()
            u.branch_id = other.id
            db.commit()
            uid, orig = u.id, self.branch
        finally:
            db.close()
        tok = self.c.post("/api/auth/login", json={"username": "assistant", "password": "assist123"}).json()["access_token"]
        r2 = self.c.post(f"/api/sales/{s['id']}/returns", json={"items": [{"sale_item_id": a["id"], "quantity": 1}]}, headers={"Authorization": f"Bearer {tok}"})
        self.assertEqual(r2.status_code, 404, r2.text)
        db = SessionLocal()
        try:
            db.query(User).filter(User.id == uid).update({"branch_id": orig})
            db.commit()
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
