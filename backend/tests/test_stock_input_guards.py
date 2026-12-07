"""Purchase orders and stock adjustments must fail with a clear code on bad references, and an adjustment
without a batch id must land on a batch that can take it. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}  # only this module's own tests run here


class StockInputGuardTests(_Base):
    locals().update(_INHERITED)

    def po(self, sup, med, br=None):
        return self.call("admin", "POST", "/api/purchases", {
            "supplier_id": sup, "branch_id": br or self.branch_id,
            "items": [{"medicine_id": med, "quantity_ordered": 5, "unit_cost": 3}]})

    def test_po_missing_references_are_404(self):
        s = self.mk_supplier()
        for r, code in (
            (self.po(99999, self.med_id), "supplier_not_found"),
            (self.po(s, 99999), "medicine_not_found"),
            (self.po(s, self.med_id, 99999), "branch_not_found"),
        ):
            self.assertEqual(r.status_code, 404, r.text)
            self.assertEqual(r.json()["code"], code)

    def test_po_inactive_supplier_and_medicine_rejected(self):
        s = self.mk_supplier()
        self.assertEqual(self.po(s, self.med_id).status_code, 200)
        self.assertEqual(self.call("admin", "POST", f"/api/suppliers/{s}/deactivate").status_code, 200)
        r = self.po(s, self.med_id)
        self.assertEqual((r.status_code, r.json()["code"]), (400, "supplier_inactive"))
        s2 = self.mk_supplier()
        db = SessionLocal()
        try:
            m = Medicine(name_en="Dormant", name_ar="خامل", barcode="DORM-1", category="x", dosage_form="Tablet",
                         purchase_price=1, selling_price=2, min_stock=1, is_active=False)
            db.add(m)
            db.commit()
            mid = m.id
        finally:
            db.close()
        r = self.po(s2, mid)
        self.assertEqual((r.status_code, r.json()["code"]), (400, "medicine_inactive"))

    def _med_with_batches(self, barcode):
        db = SessionLocal()
        try:
            m = Medicine(name_en=barcode, name_ar="دواء", barcode=barcode, category="x", dosage_form="Tablet",
                         purchase_price=1, selling_price=2, min_stock=1)
            db.add(m)
            db.flush()
            t = clock.today()
            rows = [("EXP", t - timedelta(days=5), 3), ("EMPTY", t + timedelta(days=100), 0), ("LIVE", t + timedelta(days=200), 7)]
            ids = {}
            for bn, exp, qty in rows:
                b = MedicineBatch(medicine_id=m.id, branch_id=self.branch_id, batch_number=bn, expiry_date=exp,
                                  quantity=qty, initial_quantity=max(qty, 5), purchase_price=1, selling_price=2, status="active")
                db.add(b)
                db.flush()
                ids[bn] = b.id
            db.commit()
            return m.id, ids
        finally:
            db.close()

    def adjust(self, mid, kind, qty, batch_id=None):
        # a gain needs a written reason on the server (#1803); these cases are about batch selection, not reasons
        body = {"medicine_id": mid, "branch_id": self.branch_id, "movement_type": kind, "quantity": qty,
                "reason": "shelf audit"}
        if batch_id:
            body["batch_id"] = batch_id
        return self.call("admin", "POST", "/api/inventory/adjust", body)

    def test_adjust_without_batch_prefers_live_stock(self):
        mid, ids = self._med_with_batches("ADJ-1")
        r = self.adjust(mid, "adjustment_in", 2)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["batch_id"], ids["EMPTY"])  # first live batch, not the expired one
        r = self.adjust(mid, "adjustment_out", 4)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["batch_id"], ids["LIVE"])  # EMPTY holds 2 only, LIVE has enough

    def test_adjust_out_refuses_when_no_batch_holds_enough(self):
        mid, ids = self._med_with_batches("ADJ-2")
        r = self.adjust(mid, "adjustment_out", 8)
        self.assertEqual(r.status_code, 400)  # no batch holds 8

    def test_stocktake_cannot_revive_disposed_batch(self):
        mid, ids = self._med_with_batches("ST-1")
        r = self.call("admin", "POST", f"/api/expirations/{ids['EXP']}/action?action=dispose")
        self.assertEqual(r.status_code, 200, r.text)
        r = self.call("admin", "POST", "/api/inventory/stocktake", [{"batch_id": ids["EXP"], "physical_quantity": 9}])
        self.assertEqual((r.status_code, r.json()["code"]), (400, "batch_not_active"))
        r = self.call("admin", "POST", "/api/inventory/stocktake", [{"batch_id": ids["EXP"], "physical_quantity": 0}])
        self.assertEqual(r.status_code, 200, r.text)

    def test_receipt_default_price_override_needs_owner_or_pharmacist(self):
        from app.core.security import hash_password
        from app.models import User
        db = SessionLocal()
        try:
            db.add(User(username="invmgr3", full_name_en="Inv Mgr", full_name_ar="مدير مخزون", email="im3@x.eg",
                        phone="01000000333", password_hash=hash_password("Inv123456!"), role="inventory_manager",
                        branch_id=self.branch_id, is_active=True))
            db.commit()
        finally:
            db.close()
        r = self.c.post("/api/auth/login", json={"username": "invmgr3", "password": "Inv123456!"})
        self.assertEqual(r.status_code, 200, r.text)
        self.h["invmgr"] = {"Authorization": f"Bearer {r.json()['access_token']}"}
        s = self.mk_supplier()
        po_id = self.po(s, self.med_id).json()["id"]
        item_id = next(p for p in self.call("admin", "GET", "/api/purchases").json() if p["id"] == po_id)["items"][0]["id"]
        r = self.call("invmgr", "POST", f"/api/purchases/{po_id}/receive", {"items": [{
            "item_id": item_id, "quantity_received": 5, "batch_number": "INVMGR-1", "expiry_date": _hunt.EXPIRY,
            "update_default_selling_price": True, "new_default_selling_price": 1.0}]})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            med = db.query(Medicine).filter(Medicine.id == self.med_id).first()
            b = db.query(MedicineBatch).filter(MedicineBatch.batch_number == "INVMGR-1").first()
            self.assertNotEqual(b.selling_price, 1.0)
            self.assertEqual(b.selling_price, med.selling_price)
        finally:
            db.close()


del _Base, _INHERITED  # keep the shared base out of collection
