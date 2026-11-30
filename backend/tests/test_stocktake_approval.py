"""Owner approval for stock counts with a large variance: value limit (500 EGP) or percent limit (10%), gross not net,
admins never wait, nothing changes in stock until approved, direct stocktake cannot bypass. Isolated temporary SQLite DB."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402
from app.models import Branch, User  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class StocktakeApprovalTests(_Base):
    locals().update(_INHERITED)

    def setUp(self):
        super().setUp()
        db = SessionLocal()
        try:
            self.mine = db.query(User).filter(User.username == "pharmacist").first().branch_id
        finally:
            db.close()
        self.setting(500, 10)

    def setting(self, value, pct):
        r = self.call("admin", "PUT", "/api/settings", {"settings": {"stocktake_approval_value": str(value), "stocktake_approval_pct": str(pct)}})
        self.assertEqual(r.status_code, 200, r.text)

    def med(self, tag, qty, cost=3):
        db = SessionLocal()
        try:
            m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet", purchase_price=cost, selling_price=cost * 2, min_stock=1)
            db.add(m)
            db.flush()
            b = MedicineBatch(medicine_id=m.id, branch_id=self.mine, batch_number="L-" + tag, expiry_date=clock.today() + timedelta(days=100),
                              quantity=qty, initial_quantity=qty, purchase_price=cost, selling_price=cost * 2, status="active")
            db.add(b)
            db.commit()
            return b.id
        finally:
            db.close()

    def qty(self, bid):
        db = SessionLocal()
        try:
            return db.get(MedicineBatch, bid).quantity
        finally:
            db.close()

    def count(self, role, tag, counted):
        cid = self.call(role, "POST", "/api/inventory/counts", {"branch_id": self.mine}).json()["id"]
        r = self.call(role, "POST", f"/api/inventory/counts/{cid}/scan", {"barcode": tag, "quantity": counted, "mode": "set"})
        self.assertEqual(r.status_code, 200, r.text)
        return cid

    def test_value_limit_sends_a_pharmacist_count_to_the_owner(self):
        b = self.med("AP1", 1000)  # 1000 boxes at cost 3
        cid = self.count("pharmacist", "AP1", 800)  # 200 off = 600 EGP, 3% of the stock value
        r = self.call("pharmacist", "POST", f"/api/inventory/counts/{cid}/apply").json()
        self.assertEqual((r["status"], r["needs_approval"], r["approval_reason"], r["gross_value"]), ("awaiting_approval", True, "value", 600.0))
        self.assertEqual(self.qty(b), 1000)
        self.assertEqual(self.call("pharmacist", "POST", f"/api/inventory/counts/{cid}/approve").status_code, 403)
        self.assertEqual(self.call("pharmacist", "POST", f"/api/inventory/counts/{cid}/scan", {"barcode": "AP1"}).json()["code"], "count_not_open")
        a = self.call("admin", "POST", f"/api/inventory/counts/{cid}/approve", {"note": "recounted twice"})
        self.assertEqual(a.status_code, 200, a.text)
        self.assertEqual(a.json()["status"], "applied")
        self.assertEqual(self.qty(b), 800)
        again = self.call("admin", "POST", f"/api/inventory/counts/{cid}/approve")
        self.assertEqual((again.status_code, again.json()["code"]), (400, "count_not_awaiting_approval"))

    def test_percent_limit_catches_a_big_share_of_a_small_stock(self):
        b = self.med("AP2", 100, cost=10)  # value 1000: 20 boxes off = 200 EGP (under 500) but 20%
        cid = self.count("pharmacist", "AP2", 80)
        r = self.call("pharmacist", "POST", f"/api/inventory/counts/{cid}/apply").json()
        self.assertEqual((r["status"], r["approval_reason"]), ("awaiting_approval", "percent"))
        self.assertEqual(self.qty(b), 100)

    def test_small_variance_applies_directly_and_tiny_stock_is_not_a_percent_trap(self):
        b = self.med("AP3", 1000)
        cid = self.count("pharmacist", "AP3", 990)  # 30 EGP, 1%
        self.assertEqual(self.call("pharmacist", "POST", f"/api/inventory/counts/{cid}/apply").json()["status"], "applied")
        self.assertEqual(self.qty(b), 990)
        b2 = self.med("AP4", 2)  # one box off of two is 50%, but only 3 EGP
        cid2 = self.count("pharmacist", "AP4", 1)
        self.assertEqual(self.call("pharmacist", "POST", f"/api/inventory/counts/{cid2}/apply").json()["status"], "applied")
        self.assertEqual(self.qty(b2), 1)

    def test_admin_is_never_held_back_and_zero_turns_limits_off(self):
        b = self.med("AP5", 1000)
        cid = self.count("admin", "AP5", 500)  # 1500 EGP
        self.assertEqual(self.call("admin", "POST", f"/api/inventory/counts/{cid}/apply").json()["status"], "applied")
        self.setting(0, 0)
        b2 = self.med("AP6", 1000)
        cid2 = self.count("pharmacist", "AP6", 100)
        self.assertEqual(self.call("pharmacist", "POST", f"/api/inventory/counts/{cid2}/apply").json()["status"], "applied")
        self.assertEqual(self.qty(b2), 100)

    def test_reject_sends_it_back_and_direct_stocktake_cannot_bypass(self):
        b = self.med("AP7", 1000)
        cid = self.count("pharmacist", "AP7", 700)
        self.call("pharmacist", "POST", f"/api/inventory/counts/{cid}/apply")
        rj = self.call("admin", "POST", f"/api/inventory/counts/{cid}/reject", {"note": "recount shelf B"}).json()
        self.assertEqual((rj["status"], rj["review_note"]), ("open", "recount shelf B"))
        self.assertEqual(self.qty(b), 1000)
        fix = self.call("pharmacist", "POST", f"/api/inventory/counts/{cid}/scan", {"barcode": "AP7", "quantity": 990, "mode": "set"})
        self.assertEqual(fix.status_code, 200)
        self.assertEqual(self.call("pharmacist", "POST", f"/api/inventory/counts/{cid}/apply").json()["status"], "applied")
        direct = self.call("pharmacist", "POST", "/api/inventory/stocktake", [{"batch_id": b, "physical_quantity": 100}])
        self.assertEqual((direct.status_code, direct.json()["code"]), (400, "stocktake_needs_approval"))
        self.assertEqual(self.qty(b), 990)
        self.assertEqual(self.call("admin", "POST", "/api/inventory/stocktake", [{"batch_id": b, "physical_quantity": 100}]).status_code, 200)

    def test_gross_value_counts_surplus_and_shortage_both(self):
        b1, b2 = self.med("AP8", 1000), self.med("AP9", 1000)
        cid = self.count("pharmacist", "AP8", 900)  # -100 = 300 EGP
        self.call("pharmacist", "POST", f"/api/inventory/counts/{cid}/scan", {"barcode": "AP9", "quantity": 1100, "mode": "set"})  # +100 = 300 EGP, nets to zero
        r = self.call("pharmacist", "POST", f"/api/inventory/counts/{cid}/apply").json()
        self.assertEqual((r["status"], r["gross_value"]), ("awaiting_approval", 600.0))

    def test_settings_are_validated(self):
        for k, v in (("stocktake_approval_value", "-1"), ("stocktake_approval_pct", "150"), ("stocktake_approval_pct", "abc")):
            self.assertEqual(self.call("admin", "PUT", "/api/settings", {"settings": {k: v}}).status_code, 422, (k, v))

    def test_awaiting_approval_queue_can_be_listed(self):
        self.med("AQ1", 1000)
        cid = self.count("pharmacist", "AQ1", 700)
        self.call("pharmacist", "POST", f"/api/inventory/counts/{cid}/apply")
        r = self.call("admin", "GET", "/api/inventory/counts?status=awaiting_approval")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn(cid, [x["id"] for x in r.json()["rows"]])
        for st in ("open", "applied", "cancelled", ""):
            self.assertEqual(self.call("admin", "GET", f"/api/inventory/counts?status={st}").status_code, 200)
        self.assertEqual(self.call("admin", "GET", "/api/inventory/counts?status=bogus").status_code, 422)
