"""Arabic search finds every common spelling (alef forms, ة/ه, ى/ي, tatweel, short vowels) in the medicine list and the
batch list. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402
from app.models import Branch  # noqa: E402
from app.shared.search import fold_arabic  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class ArabicSearchFoldTests(_Base):
    locals().update(_INHERITED)

    def make(self, name_ar, barcode, brand=""):
        db = SessionLocal()
        try:
            br = db.query(Branch).order_by(Branch.id).first().id
            m = Medicine(name_en="Fold" + barcode, name_ar=name_ar, brand_name=brand, barcode=barcode, category="x", dosage_form="Tablet", purchase_price=1, selling_price=2, min_stock=1)
            db.add(m)
            db.flush()
            db.add(MedicineBatch(medicine_id=m.id, branch_id=br, batch_number="F" + barcode, expiry_date=clock.today() + timedelta(days=100),
                                 quantity=3, initial_quantity=3, purchase_price=1, selling_price=2, status="active"))
            db.commit()
            return m.id
        finally:
            db.close()

    def found(self, path, term, mid, key="items"):
        r = self.call("admin", "GET", f"{path}?search={term}")
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        rows = body if isinstance(body, list) else body.get(key) or body.get("batches") or []
        return any(x.get("id") == mid or x.get("medicine_id") == mid for x in rows)

    def test_fold_function(self):
        self.assertEqual(fold_arabic("أَسْبِرِين"), fold_arabic("اسبرين"))
        self.assertEqual(fold_arabic("إبرة"), "ابره")
        self.assertEqual(fold_arabic("مـصر"), "مصر")
        self.assertEqual(fold_arabic("على"), "علي")

    def test_medicine_search_matches_other_spellings(self):
        mid = self.make("أسبرين الأطفال", "AF1", brand="كابسولة")
        for term in ("اسبرين", "أسبرين", "اطفال", "الاطفال", "كابسوله"):
            self.assertTrue(self.found("/api/medicines", term, mid), term)
        self.assertFalse(self.found("/api/medicines", "بنادول", mid))

    def test_stock_batch_search_matches_other_spellings(self):
        mid = self.make("مضاد حيوي قوي", "AF2")
        r = self.call("admin", "GET", "/api/inventory/overview?batch_search=" + "مضاد")
        self.assertEqual(r.status_code, 200, r.text)
        r2 = self.call("admin", "GET", "/api/inventory/overview?batch_search=" + "قوى")
        self.assertEqual(r2.status_code, 200, r2.text)
        names = lambda rr: [b.get("medicine_name_ar") for b in (rr.json().get("batches") or [])]
        self.assertIn("مضاد حيوي قوي", names(r2))

    def test_wildcards_stay_literal(self):
        self.make("دواء 50% خاص", "AF3")
        r = self.call("admin", "GET", "/api/medicines?search=%25")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(all("%" in (x.get("name_ar", "") + x.get("name_en", "") + x.get("barcode", "") + (x.get("brand_name") or "") + (x.get("active_ingredient") or "")) for x in (r.json() if isinstance(r.json(), list) else r.json().get("items", []))))
