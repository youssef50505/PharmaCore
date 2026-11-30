"""Inventory overview batches and the purchase order list are paged (default 200) without changing the totals
the screens depend on. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class PagingTests(_Base):
    locals().update(_INHERITED)

    def _bulk_batches(self, n, prefix):
        db = SessionLocal()
        try:
            m = Medicine(name_en=f"{prefix} Med", name_ar=f"{prefix} دواء", barcode=f"{prefix}-BC", category="x",
                         dosage_form="Tablet", purchase_price=2, selling_price=3, min_stock=1)
            db.add(m)
            db.flush()
            t = clock.today()
            for i in range(n):
                db.add(MedicineBatch(medicine_id=m.id, branch_id=self.branch_id, batch_number=f"{prefix}-{i:04d}",
                                     expiry_date=t + timedelta(days=100 + i), quantity=1, initial_quantity=1,
                                     purchase_price=2, selling_price=3, status="active"))
            db.commit()
        finally:
            db.close()

    def overview(self, **q):
        qs = "&".join(f"{k}={v}" for k, v in q.items())
        r = self.call("admin", "GET", f"/api/inventory/overview?branch_id={self.branch_id}&{qs}")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_overview_pages_batches_but_valuation_covers_all(self):
        full = self.overview(batch_limit=1000)
        self._bulk_batches(205, "PG")
        default = self.overview()
        self.assertEqual(len(default["batches"]), 200)
        self.assertEqual(default["batches_total"], full["batches_total"] + 205)
        units = default["valuation"]["total_active_units"]
        self.assertEqual(units, full["valuation"]["total_active_units"] + 205)  # not just the 200 shown
        second = self.overview(batch_offset=200)
        ids = {b["id"] for b in default["batches"]}
        self.assertTrue(second["batches"] and not ids & {b["id"] for b in second["batches"]})
        self.assertEqual(len(default["batches"]) + len(second["batches"]), default["batches_total"])

    def test_overview_search_and_status_filter(self):
        self._bulk_batches(3, "SRCH")
        got = self.overview(batch_search="SRCH-000")
        self.assertEqual(got["batches_total"], 3)
        self.assertTrue(all("SRCH" in b["batch_number"] for b in got["batches"]))
        self.assertEqual(self.overview(batch_search="SRCH", batch_status="expired")["batches_total"], 0)
        self.assertEqual(self.overview(batch_search="nothing-like-this")["batches_total"], 0)
        self.assertEqual(self.call("admin", "GET", "/api/inventory/overview?batch_status=bogus").status_code, 422)

    def test_purchase_list_paging_and_status_filter(self):
        s = self.mk_supplier()
        ids = []
        for _ in range(3):
            r = self.call("admin", "POST", "/api/purchases", {"supplier_id": s, "branch_id": self.branch_id, "items": [
                {"medicine_id": self.med_id, "quantity_ordered": 1, "unit_cost": 1}]})
            ids.append(r.json()["id"])
        self.call("admin", "POST", f"/api/purchases/{ids[0]}/cancel")
        r = self.call("admin", "GET", "/api/purchases?limit=2")
        self.assertEqual(len(r.json()), 2)
        total = int(r.headers["X-Total-Count"])
        self.assertGreaterEqual(total, 3)
        self.assertEqual(r.json()[0]["id"], max(p["id"] for p in r.json()))  # newest first
        rest = self.call("admin", "GET", f"/api/purchases?limit=1000&offset=2").json()
        self.assertEqual(2 + len(rest), total)
        pend = self.call("admin", "GET", "/api/purchases?status=pending,partial&limit=1000")
        self.assertTrue(all(p["status"] in ("pending", "partial") for p in pend.json()))
        self.assertNotIn(ids[0], {p["id"] for p in pend.json()})
        self.assertEqual(int(pend.headers["X-Total-Count"]), len(pend.json()))
        self.assertEqual(self.call("admin", "GET", "/api/purchases?limit=0").status_code, 422)


del _Base, _INHERITED
