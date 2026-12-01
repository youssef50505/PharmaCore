"""A supplier name pair (English AND Arabic, trimmed, case-insensitive) can exist only once.

Two same-named suppliers split the payable ledger across two ids and read as one row in every picker.
The guard mirrors the cash-drawer name rule: app-level 409 supplier_name_taken, no DB index yet
(the owner's call on a hard unique index is pending). Isolated temporary SQLite database.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class SupplierNameGuardTests(_Base):
    locals().update(_INHERITED)

    def test_create_same_name_pair_is_refused(self):
        r = self.call("admin", "POST", "/api/suppliers", {"name_en": "Nil Pharma", "name_ar": "النيل للأدوية"})
        self.assertEqual(r.status_code, 200, r.text)
        dup = self.call("admin", "POST", "/api/suppliers", {"name_en": "Nil Pharma", "name_ar": "النيل للأدوية"})
        self.assertEqual(dup.status_code, 409, dup.text)
        self.assertEqual(dup.json()["code"], "supplier_name_taken")

    def test_case_and_whitespace_variants_of_the_pair_are_refused(self):
        r = self.call("admin", "POST", "/api/suppliers", {"name_en": "Delta Trade", "name_ar": "دلتا تريد"})
        self.assertEqual(r.status_code, 200, r.text)
        dup = self.call("admin", "POST", "/api/suppliers", {"name_en": "  DELTA TRADE", "name_ar": "دلتا تريد  "})
        self.assertEqual(dup.status_code, 409, dup.text)
        self.assertEqual(dup.json()["code"], "supplier_name_taken")

    def test_same_english_name_with_a_different_arabic_name_is_allowed(self):
        r = self.call("admin", "POST", "/api/suppliers", {"name_en": "Med Line", "name_ar": "ميد لاين"})
        self.assertEqual(r.status_code, 200, r.text)
        ok = self.call("admin", "POST", "/api/suppliers", {"name_en": "Med Line", "name_ar": "ميد لاين الجديدة"})
        self.assertEqual(ok.status_code, 200, ok.text)

    def test_rename_into_an_existing_pair_is_refused(self):
        a = self.call("admin", "POST", "/api/suppliers", {"name_en": "Alpha Co", "name_ar": "ألفا"})
        b = self.call("admin", "POST", "/api/suppliers", {"name_en": "Beta Co", "name_ar": "بيتا"})
        self.assertEqual(a.status_code, 200, a.text)
        self.assertEqual(b.status_code, 200, b.text)
        bid, betag = b.json()["id"], b.json()["etag"]
        r = self.c.put(f"/api/suppliers/{bid}", json={"name_en": "alpha co", "name_ar": "ألفا"},
                       headers={**self.h["admin"], "If-Match": betag})
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(r.json()["code"], "supplier_name_taken")
        # keeping the supplier's own name while editing something else is not a conflict
        ok = self.c.put(f"/api/suppliers/{bid}", json={"phone": "0100"},
                        headers={**self.h["admin"], "If-Match": betag})
        self.assertEqual(ok.status_code, 200, ok.text)
        # renaming one field only: the resulting pair is what matters
        etag2 = ok.json()["etag"]
        ok2 = self.c.put(f"/api/suppliers/{bid}", json={"name_en": "Beta Co New"},
                         headers={**self.h["admin"], "If-Match": etag2})
        self.assertEqual(ok2.status_code, 200, ok2.text)


if __name__ == "__main__":
    import unittest

    unittest.main()
