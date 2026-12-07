"""One strip of one tablet: a fact or a hole in the file (#1868).

`strips_per_box = 1` and `tablets_per_strip = 1` are what a catalogue file with no packaging columns leaves behind, and
they are also the truth for a medicine sold by the unit. The screen cannot tell the two apart from the numbers, so
these rows are a question until a person answers it: the filter lists them, the confirm endpoint records who answered
and when, and the row leaves the list for good.
"""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402
from app.models import Supplier  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class PackagingConfirmedTests(_Base):
    locals().update(_INHERITED)

    def make(self, barcode, strips=1, tablets=1, category="x"):
        db = SessionLocal()
        try:
            m = Medicine(name_en=barcode, name_ar="دواء", barcode=barcode, category=category, dosage_form="Tablet",
                         purchase_price=10, selling_price=15, strips_per_box=strips, tablets_per_strip=tablets)
            db.add(m)
            db.commit()
            return m.id
        finally:
            db.close()

    def unconfirmed(self):
        r = self.call("admin", "GET", "/api/medicines?packaging_unconfirmed=true&limit=200")
        self.assertEqual(r.status_code, 200, r.text)
        return [m["id"] for m in r.json()], int(r.headers["X-Total-Count"])

    def test_a_row_nobody_checked_is_a_question(self):
        unconfirmed_row = self.make("PK-A")
        real_pack = self.make("PK-B", strips=2, tablets=10)
        ids, total = self.unconfirmed()
        self.assertIn(unconfirmed_row, ids)
        self.assertNotIn(real_pack, ids, "a pack that is not 1x1 was never in question")
        self.assertEqual(total, len(ids), "the counter the screen shows is the list it shows")

    def test_confirming_takes_the_row_out_of_the_list_and_keeps_the_first_time(self):
        mid = self.make("PK-C")
        self.assertIn(mid, self.unconfirmed()[0])
        first = self.call("admin", "POST", f"/api/medicines/{mid}/confirm-packaging")
        self.assertEqual(first.status_code, 200, first.text)
        self.assertTrue(first.json()["packaging_confirmed_at"])
        again = self.call("admin", "POST", f"/api/medicines/{mid}/confirm-packaging")
        self.assertEqual(again.status_code, 200, again.text)
        self.assertEqual(again.json()["packaging_confirmed_at"], first.json()["packaging_confirmed_at"],
                         "a second click must not move the time somebody actually checked")
        self.assertNotIn(mid, self.unconfirmed()[0])

    def test_confirming_does_not_hide_the_medicine_from_the_catalogue(self):
        mid = self.make("PK-D")
        self.call("admin", "POST", f"/api/medicines/{mid}/confirm-packaging")
        r = self.call("admin", "GET", "/api/medicines?limit=200")
        self.assertEqual(r.status_code, 200, r.text)
        row = next((m for m in r.json() if m["id"] == mid), None)
        self.assertIsNotNone(row, "the medicine is still in the catalogue")
        self.assertTrue(row["packaging_confirmed_at"])
        self.assertEqual((row["strips_per_box"], row["tablets_per_strip"]), (1, 1), "the numbers are untouched")

    def test_the_group_button_confirms_only_the_rows_inside_the_filter(self):
        inside_a = self.make("PKG-G1")
        inside_b = self.make("PKG-G2")
        outside = self.make("PKG-H1")
        real_pack = self.make("PKG-G3", strips=2, tablets=10)
        r = self.call("admin", "POST", "/api/medicines/confirm-packaging?search=PKG-G")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["confirmed"], 2, "two rows matched the search and were 1x1 unconfirmed")
        self.assertIn("search=PKG-G", r.json()["filter"])
        ids, _ = self.unconfirmed()
        self.assertNotIn(inside_a, ids)
        self.assertNotIn(inside_b, ids)
        self.assertIn(outside, ids, "a row outside the filter was never in front of the person")
        self.assertNotIn(real_pack, ids, "2 x 10 was never a question")

    def test_a_group_confirm_without_a_filter_is_refused(self):
        mid = self.make("PKG-I1")
        r = self.call("admin", "POST", "/api/medicines/confirm-packaging")
        self.assertEqual(r.status_code, 400, r.text)
        self.assertIn("packaging_filter_required", r.text)
        self.assertIn(mid, self.unconfirmed()[0], "a refused click confirms nothing")

    def test_the_group_button_follows_the_category_filter(self):
        a = self.make("PKG-C1", category="Antibiotic")
        b = self.make("PKG-C2", category="Vitamin")
        r = self.call("admin", "POST", "/api/medicines/confirm-packaging?category=Antibiotic")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["confirmed"], 1)
        ids, _ = self.unconfirmed()
        self.assertNotIn(a, ids)
        self.assertIn(b, ids)

    def supplier(self, name):
        db = SessionLocal()
        try:
            row = Supplier(name_en=name, name_ar=name)
            db.add(row)
            db.commit()
            return row.id
        finally:
            db.close()

    def make_from_supplier(self, barcode, supplier_id):
        db = SessionLocal()
        try:
            m = Medicine(name_en=barcode, name_ar="دواء", barcode=barcode, category="x", dosage_form="Tablet",
                         purchase_price=10, selling_price=15, strips_per_box=1, tablets_per_strip=1)
            db.add(m)
            db.flush()
            db.add(MedicineBatch(medicine_id=m.id, branch_id=self.branch_id, batch_number="SUP-1",
                                 expiry_date=clock.today() + timedelta(days=300), quantity=5, initial_quantity=5,
                                 purchase_price=10, selling_price=15, status="active", supplier_id=supplier_id))
            db.commit()
            return m.id
        finally:
            db.close()

    def test_the_supplier_filter_lists_only_what_came_from_them(self):
        first = self.supplier("Supplier One")
        second = self.supplier("Supplier Two")
        from_first = self.make_from_supplier("SUP-A1", first)
        from_second = self.make_from_supplier("SUP-B1", second)
        r = self.call("admin", "GET", f"/api/medicines?supplier_id={first}&limit=200")
        self.assertEqual(r.status_code, 200, r.text)
        ids = [m["id"] for m in r.json()]
        self.assertIn(from_first, ids)
        self.assertNotIn(from_second, ids, "a medicine bought from another supplier is not in this supplier's list")

    def test_the_group_confirm_can_be_scoped_to_a_supplier(self):
        first = self.supplier("Supplier Three")
        second = self.supplier("Supplier Four")
        from_first = self.make_from_supplier("SUP-C1", first)
        from_second = self.make_from_supplier("SUP-D1", second)
        r = self.call("admin", "POST", f"/api/medicines/confirm-packaging?supplier_id={first}")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["confirmed"], 1)
        self.assertIn(f"supplier_id={first}", r.json()["filter"])
        ids, _ = self.unconfirmed()
        self.assertNotIn(from_first, ids)
        self.assertIn(from_second, ids, "the other supplier's rows were never on screen")

    def test_a_cashier_cannot_confirm_packaging(self):
        mid = self.make("PK-E")
        r = self.call("cashier", "POST", f"/api/medicines/{mid}/confirm-packaging")
        self.assertEqual(r.status_code, 403, r.text)

    def test_confirming_a_medicine_that_does_not_exist_is_404(self):
        r = self.call("admin", "POST", "/api/medicines/999999/confirm-packaging")
        self.assertEqual(r.status_code, 404, r.text)
