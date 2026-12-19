"""A return linked to an invoice reads its price from the line that was sold, never from the request.

`POST /api/returns` carries a per-line `unit_price` for the return with no invoice behind it, where there is no
sale line to read a price from and the pharmacist types what is being handed back. The same body also carries
`sale_id`, and when it does the invoice's own lines are the only source the return may price from - a price in
the request would let any caller refund a different figure than the customer paid on a posted document.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_refundprice_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'refundprice.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text as _text  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def rows(sql, **params):
    with engine.connect() as con:
        return [dict(r) for r in con.execute(_text(sql), params).mappings()]


class ReturnPriceFromTheLineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        opened = cls.c.post("/api/shifts/open", json={"branch_id": 1, "opening_cash": 0.0}, headers=cls.h)
        assert opened.status_code in (200, 201), opened.text
        # Deliberate: the rate is pinned to zero so the price is the only figure in play. The policy is left at the
        # shop's own `default_price`: the batch-price policy that this file used to pin is retired (#2347), and what
        # this file measures - the return reading the sold line's price - holds without it, because the catalogue
        # price is moved after the sale in `_medicine_sold_at_400`.
        pinned = cls.c.put("/api/settings", json={"settings": {"tax_rate": "0"}}, headers=cls.h)
        assert pinned.status_code == 200, pinned.text

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def _medicine_sold_at_400(self, name, barcode):
        """A box sold at 400.00 whose shelf price then moved to 68.00: the two figures a return could confuse.

        The shelf price has to move *after* the sale, not before: with the batch-price policy retired (#2347) the
        till charges the catalogue price, so a sale posted at 400.00 needs a catalogue price of 400.00 at the
        moment it posts. Moving the catalogue to 68.00 afterwards is the realistic case anyway - the customer
        comes back days later, after a price change - and it isolates what this file measures: the return reads
        the sold line's 400, not today's shelf 68.
        """
        med = self.c.post("/api/medicines", json={
            "name_en": name, "name_ar": name, "selling_price": 400.0, "purchase_price": 10,
            "barcode": barcode, "strips_per_box": 1, "tablets_per_strip": 1, "min_stock": 0,
            "requires_prescription": False, "branch_id": 1, "quantity": 0}, headers=self.h)
        self.assertEqual(med.status_code, 200, med.text)
        med_id = med.json()["id"]
        batch = self.c.post("/api/medicines/batches", json={
            "medicine_id": med_id, "branch_id": 1, "batch_number": f"RP-{barcode}", "quantity": 10,
            "purchase_price": 10, "selling_price": 400.0, "expiry_date": "2028-06-30"}, headers=self.h)
        self.assertEqual(batch.status_code, 200, batch.text)
        sale = self.c.post("/api/sales", json={
            "branch_id": 1, "payment_method": "cash",
            "items": [{"medicine_id": med_id, "quantity": 1, "unit": "box", "unit_price": 400.0}],
            "amount_paid": 5000.0}, headers=self.h)
        self.assertEqual(sale.status_code, 200, sale.text)
        # the shelf price moves away from what was paid, straight in the table: the guard on the default price is
        # not what this file is about, and the return must not care that the catalogue changed
        with engine.begin() as con:
            con.execute(_text("UPDATE medicines SET selling_price = 68.0 WHERE id = :i"), {"i": med_id})
        return med_id, sale.json()

    def test_an_invoice_linked_return_cannot_price_itself(self):
        """Before: the request's 68 was taken over the line's 400 and the drawer paid 68 for a box sold at 400."""
        med_id, sale = self._medicine_sold_at_400("Refund Price Med", "909090909001")
        before = rows("SELECT COUNT(*) AS n FROM sale_returns")[0]["n"]
        paid_before = rows("SELECT COALESCE(SUM(refund_amount), 0) AS s FROM sale_returns")[0]["s"]
        r = self.c.post("/api/returns", headers=self.h, json={
            "branch_id": 1, "sale_id": sale["id"], "refund_method": "cash", "reason": "priced by the caller",
            "items": [{"medicine_id": med_id, "quantity": 1, "unit": "box", "unit_price": 68.0}]})
        self.assertEqual(r.status_code, 400, r.text)
        self.assertEqual(r.json().get("code"), "refund_price_not_allowed", r.text)
        after = rows("SELECT COUNT(*) AS n FROM sale_returns")[0]["n"]
        self.assertEqual(after, before, "a refused return writes no return document")
        paid_after = rows("SELECT COALESCE(SUM(refund_amount), 0) AS s FROM sale_returns")[0]["s"]
        self.assertEqual(paid_after, paid_before, "no money left the drawer for a refused return")

    def test_the_same_return_without_a_client_price_refunds_what_was_paid(self):
        """The legitimate path is untouched: no price in the request, the invoice line's 400 comes back."""
        med_id, sale = self._medicine_sold_at_400("Refund Price Med 2", "909090909002")
        r = self.c.post("/api/returns", headers=self.h, json={
            "branch_id": 1, "sale_id": sale["id"], "refund_method": "cash", "reason": "full return",
            "items": [{"medicine_id": med_id, "quantity": 1, "unit": "box"}]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(r.json()["refund_amount"], 400.0, places=2)
        item = rows("SELECT unit_price, amount FROM sale_return_items ORDER BY id DESC LIMIT 1")[0]
        self.assertAlmostEqual(float(item["unit_price"]), 400.0, places=2)

    def test_both_routes_refund_the_same_piaster_for_the_same_sale(self):
        """Two routes, one answer: the invoice's own route and `POST /api/returns` with `sale_id`.

        This is the guard against the split that made one route refund the sale line and the other the shelf.
        """
        med_id, sale_a = self._medicine_sold_at_400("Refund Parity A", "909090909011")
        med_b, sale_b = self._medicine_sold_at_400("Refund Parity B", "909090909012")

        from_invoice = self.c.post(f"/api/sales/{sale_a['id']}/returns", headers=self.h, json={
            "items": [{"sale_item_id": sale_a["items"][0]["id"], "quantity": 1}], "reason": "parity A"})
        self.assertEqual(from_invoice.status_code, 200, from_invoice.text)

        with_sale_id = self.c.post("/api/returns", headers=self.h, json={
            "branch_id": 1, "sale_id": sale_b["id"], "refund_method": "cash", "reason": "parity B",
            "items": [{"medicine_id": med_b, "quantity": 1, "unit": "box"}]})
        self.assertEqual(with_sale_id.status_code, 200, with_sale_id.text)

        self.assertAlmostEqual(from_invoice.json()["refund_amount"], with_sale_id.json()["refund_amount"], places=2,
                               msg="one return, two routes, two refunds")
        self.assertAlmostEqual(with_sale_id.json()["refund_amount"], 400.0, places=2)

    def test_the_quote_an_approval_is_checked_against_reads_the_same_price(self):
        """The figure the screen shows before the owner approves has to be the figure the return then pays."""
        med_id, sale = self._medicine_sold_at_400("Refund Quote Med", "909090909013")
        # a pharmacist asking for a return above the owner's limit leaves a pending request whose total is the quote
        self.c.put("/api/settings", json={"settings": {"return_owner_limit": "1"}}, headers=self.h)
        ph = self.c.post("/api/auth/login", json={"username": "pharmacist", "password": "pharma123"})
        ph_h = {"Authorization": f"Bearer {ph.json()['access_token']}"}
        r = self.c.post("/api/returns", headers=ph_h, json={
            "branch_id": 1, "sale_id": sale["id"], "refund_method": "cash", "reason": "above the limit",
            "items": [{"medicine_id": med_id, "quantity": 1, "unit": "box"}]})
        self.c.put("/api/settings", json={"settings": {"return_owner_limit": ""}}, headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertTrue(body.get("pending"), body)
        self.assertAlmostEqual(body["total"], 400.0, places=2, msg="the quote the owner signs off")

    def test_the_approved_amount_is_what_the_return_then_pays(self):
        """Above the owner's limit the request is quoted, then approved, then executed: all three the same money."""
        med_id, sale = self._medicine_sold_at_400("Refund Approval Med", "909090909014")
        self.c.put("/api/settings", json={"settings": {"return_owner_limit": "1"}}, headers=self.h)
        try:
            ph = self.c.post("/api/auth/login", json={"username": "pharmacist", "password": "pharma123"})
            ph_h = {"Authorization": f"Bearer {ph.json()['access_token']}"}
            asked = self.c.post("/api/returns", headers=ph_h, json={
                "branch_id": 1, "sale_id": sale["id"], "refund_method": "cash", "reason": "above the limit",
                "items": [{"medicine_id": med_id, "quantity": 1, "unit": "box"}]})
            self.assertEqual(asked.status_code, 200, asked.text)
            self.assertTrue(asked.json().get("pending"), asked.text)
            self.assertAlmostEqual(asked.json()["total"], 400.0, places=2, msg="the figure the owner is shown")

            ok = self.c.post(f"/api/return-approval-requests/{asked.json()['request_id']}/approve",
                             headers=self.h, json={"note": ""})
            self.assertEqual(ok.status_code, 200, ok.text)
        finally:
            self.c.put("/api/settings", json={"settings": {"return_owner_limit": ""}}, headers=self.h)

        paid = rows("SELECT refund_amount FROM sale_returns WHERE sale_id=:s ORDER BY id DESC LIMIT 1", s=sale["id"])
        self.assertEqual(len(paid), 1, "the approval executed one return against the invoice")
        self.assertAlmostEqual(float(paid[0]["refund_amount"]), 400.0, places=2,
                               msg="the approved 400 is what the drawer paid, not the shelf 68")

    def test_the_sale_routes_approval_still_pays_the_line(self):
        """The other half of the branch: a request whose lines carry sale_item_id is executed by the sale route.

        The approval decides which route runs the return from the shape of the lines it stored, so both shapes are
        pinned here: this one asks on the invoice's own route and must keep paying the line's 400.
        """
        med_id, sale = self._medicine_sold_at_400("Refund Sale Route Med", "909090909015")
        self.c.put("/api/settings", json={"settings": {"return_owner_limit": "1"}}, headers=self.h)
        try:
            ph = self.c.post("/api/auth/login", json={"username": "pharmacist", "password": "pharma123"})
            ph_h = {"Authorization": f"Bearer {ph.json()['access_token']}"}
            asked = self.c.post(f"/api/sales/{sale['id']}/returns", headers=ph_h, json={
                "items": [{"sale_item_id": sale["items"][0]["id"], "quantity": 1}], "reason": "above the limit"})
            self.assertEqual(asked.status_code, 200, asked.text)
            self.assertTrue(asked.json().get("pending"), asked.text)
            self.assertAlmostEqual(asked.json()["total"], 400.0, places=2, msg="the figure the owner is shown")

            ok = self.c.post(f"/api/return-approval-requests/{asked.json()['request_id']}/approve",
                             headers=self.h, json={"note": ""})
            self.assertEqual(ok.status_code, 200, ok.text)
        finally:
            self.c.put("/api/settings", json={"settings": {"return_owner_limit": ""}}, headers=self.h)

        paid = rows("SELECT refund_amount FROM sale_returns WHERE sale_id=:s ORDER BY id DESC LIMIT 1", s=sale["id"])
        self.assertEqual(len(paid), 1, "the approval executed one return against the invoice")
        self.assertAlmostEqual(float(paid[0]["refund_amount"]), 400.0, places=2,
                               msg="the sale route's approval pays the line, not the shelf")

    def test_a_return_with_no_invoice_keeps_the_price_the_pharmacist_sets(self):
        """No sale behind it means no line to read: the typed price is the only price there is."""
        med_id, _sale = self._medicine_sold_at_400("Refund Price Med 3", "909090909003")
        r = self.c.post("/api/returns", headers=self.h, json={
            "branch_id": 1, "refund_method": "cash", "reason": "no invoice",
            "items": [{"medicine_id": med_id, "quantity": 1, "unit": "box", "unit_price": 68.0}]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertAlmostEqual(r.json()["refund_amount"], 68.0, places=2)


if __name__ == "__main__":
    unittest.main()
