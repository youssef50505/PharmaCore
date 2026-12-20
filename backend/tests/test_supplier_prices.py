"""Supplier price lists: save, list, delete, cheapest-supplier comparison, reorder suggestions showing the best quote.
Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402
from app.models import Branch  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class SupplierPriceTests(_Base):
    locals().update(_INHERITED)

    def new_med(self, tag, min_stock=1000, pack=None):
        """A medicine that had stock and is now empty: the reorder list only suggests medicines with batch rows
        (a never-stocked catalogue item has no demand behind a suggestion - the #188 rule, #1350)."""
        db = SessionLocal()
        try:
            m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet", purchase_price=10, selling_price=20, min_stock=min_stock)
            if pack:
                m.strips_per_box, m.tablets_per_strip = pack
            db.add(m)
            db.flush()
            branch_id = db.query(Branch.id).order_by(Branch.id).first()[0]
            db.add(MedicineBatch(medicine_id=m.id, branch_id=branch_id, batch_number="SP-" + tag,
                                 expiry_date=clock.today() + timedelta(days=200), quantity=0, initial_quantity=5,
                                 purchase_price=10, selling_price=20, status="active"))
            db.commit()
            return m.id
        finally:
            db.close()

    def save(self, sup, med, price, lead=0, minq=1, role="admin"):
        return self.call(role, "PUT", f"/api/suppliers/{sup}/prices", {"prices": [{"medicine_id": med, "unit_price": price, "lead_days": lead, "min_order_qty": minq}]})

    def test_save_update_list_delete(self):
        sup, med = self.mk_supplier(), self.new_med("SP1")
        r = self.save(sup, med, 8.5, 2, 5)
        self.assertEqual((r.status_code, r.json()["created"], r.json()["updated"]), (200, 1, 0), r.text)
        r = self.save(sup, med, 9.25, 3, 5)
        self.assertEqual((r.json()["created"], r.json()["updated"]), (0, 1))
        rows = self.call("pharmacist", "GET", f"/api/suppliers/{sup}/prices").json()
        self.assertEqual([(x["medicine_id"], x["unit_price"], x["lead_days"], x["min_order_qty"]) for x in rows], [(med, 9.25, 3, 5)])
        self.assertEqual(self.call("admin", "DELETE", f"/api/suppliers/{sup}/prices/{med}").status_code, 200)
        self.assertEqual(self.call("admin", "DELETE", f"/api/suppliers/{sup}/prices/{med}").json()["code"], "supplier_price_not_found")
        self.assertEqual(self.call("admin", "GET", f"/api/suppliers/{sup}/prices").json(), [])

    def test_compare_is_cheapest_first_and_skips_inactive_suppliers(self):
        med = self.new_med("SP2")
        a, b, c = self.mk_supplier(), self.mk_supplier(), self.mk_supplier()
        self.save(a, med, 9, 4)
        self.save(b, med, 7, 6)
        self.save(c, med, 5, 1)
        self.assertEqual(self.call("admin", "POST", f"/api/suppliers/{c}/deactivate").status_code, 200)
        q = self.call("pharmacist", "GET", f"/api/purchases/price-compare?medicine_id={med}").json()
        self.assertEqual([x["supplier_id"] for x in q["quotes"]], [b, a])
        self.assertEqual(q["purchase_price"], 10.0)

    def test_reorder_suggestion_shows_the_best_quote_and_hides_it_from_cost_blind_roles(self):
        med = self.new_med("SP3")
        a, b = self.mk_supplier(), self.mk_supplier()
        self.save(a, med, 9, 4, 1)
        self.save(b, med, 6, 2, 50)
        ov = self.call("admin", "GET", "/api/inventory/overview").json()
        sg = next(x for x in ov["reorder_suggestions"] if x["medicine_id"] == med)
        self.assertEqual((sg["best_supplier_id"], sg["best_unit_price"], sg["best_lead_days"]), (b, 6.0, 2))
        self.assertEqual(sg["estimated_cost_best"], round(max(sg["suggested_order_qty"], 50) * 6.0, 2))
        self.assertEqual(sg["estimated_cost"], round(sg["suggested_order_qty"] * 10.0, 2))  # existing figure unchanged
        other = self.new_med("SP3b")
        sg2 = next(x for x in self.call("admin", "GET", "/api/inventory/overview").json()["reorder_suggestions"] if x["medicine_id"] == other)
        self.assertIsNone(sg2["best_supplier_id"])
        ov2 = self.call("assistant", "GET", "/api/inventory/overview")
        if ov2.status_code == 200:
            sg3 = next(x for x in ov2.json()["reorder_suggestions"] if x["medicine_id"] == med)
            self.assertIsNone(sg3["best_unit_price"])

    def test_a_quote_carries_its_pack_and_its_per_tablet_price(self):
        """#1740: two pack sizes of one drug are two catalogue rows, so the box price alone cannot compare them."""
        small = self.new_med("SP-24", pack=(2, 12))   # 24 tablets a box
        big = self.new_med("SP-30", pack=(3, 10))     # 30 tablets a box
        sup = self.mk_supplier()
        self.save(sup, small, 30.00)
        self.save(sup, big, 32.00)
        q24 = self.call("admin", "GET", f"/api/purchases/price-compare?medicine_id={small}").json()["quotes"][0]
        q30 = self.call("admin", "GET", f"/api/purchases/price-compare?medicine_id={big}").json()["quotes"][0]
        self.assertEqual((q24["unit_price"], q24["tablets_per_box"], q24["unit_price_per_tablet"]), (30.0, 24, 1.25))
        self.assertEqual((q30["unit_price"], q30["tablets_per_box"], q30["unit_price_per_tablet"]), (32.0, 30, 1.0667))
        # the box that looks cheaper is the dearer buy: 17% more per tablet
        self.assertGreater((q24["unit_price_per_tablet"] - q30["unit_price_per_tablet"]) / q30["unit_price_per_tablet"], 0.17)
        # the price list carries the same basis, so the two rows are comparable on one screen
        listed = {r["medicine_id"]: r for r in self.call("admin", "GET", f"/api/suppliers/{sup}/prices").json()}
        self.assertEqual(listed[small]["unit_price_per_tablet"], 1.25)
        self.assertEqual(listed[big]["unit_price_per_tablet"], 1.0667)

    def test_the_reorder_suggestion_carries_the_same_basis(self):
        med = self.new_med("SP-REORDER", pack=(2, 12))
        sup = self.mk_supplier()
        self.save(sup, med, 30.00)
        sg = next(x for x in self.call("admin", "GET", "/api/inventory/overview").json()["reorder_suggestions"]
                  if x["medicine_id"] == med)
        self.assertEqual(sg["best_unit_price"], 30.0)
        self.assertEqual(sg["best_unit_price_per_tablet"], 1.25)
        self.assertEqual(sg["best_tablets_per_box"], 24)

    def test_validation_and_roles(self):
        sup, med = self.mk_supplier(), self.new_med("SP4")
        self.assertEqual(self.save(sup, med, 0).status_code, 422)
        self.assertEqual(self.save(sup, med, -3).status_code, 422)
        self.assertEqual(self.save(sup, 999999, 5).json()["code"], "medicine_not_found")
        self.assertEqual(self.save(999999, med, 5).json()["code"], "supplier_not_found")
        dup = self.call("admin", "PUT", f"/api/suppliers/{sup}/prices", {"prices": [{"medicine_id": med, "unit_price": 1}, {"medicine_id": med, "unit_price": 2}]})
        self.assertEqual(dup.json()["code"], "price_list_duplicate_medicine")
        self.assertEqual(self.save(sup, med, 5, role="cashier").status_code, 403)
        self.assertEqual(self.call("cashier", "GET", f"/api/purchases/price-compare?medicine_id={med}").status_code, 403)
        self.call("admin", "POST", f"/api/suppliers/{sup}/deactivate")
        self.assertEqual(self.save(sup, med, 5).json()["code"], "supplier_inactive")

    def test_price_below_half_a_piastre_is_refused(self):
        sup, med = self.mk_supplier(), self.new_med("SP-TINY")
        self.assertEqual(self.save(sup, med, 0.004).status_code, 422)
        self.assertEqual(self.save(sup, med, 0.0).status_code, 422)
        r = self.save(sup, med, 0.005)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.call("admin", "GET", f"/api/suppliers/{sup}/prices").json()[0]["unit_price"], 0.01)
