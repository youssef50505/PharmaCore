"""Supplier search by number: the same line typed in any shape finds the supplier.

The search box compared the raw text against name and phone, so `q=16017` found the supplier and `q=١٦٠١٧` typed on
an Arabic keyboard found nothing. A pharmacist reading "no suppliers" then creates a second supplier on the same
number, which splits the payable ledger. Customer search and the shortages search already normalize; this path did
not. Isolated temporary SQLite database.
"""
import sys
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class SupplierSearchNumberTests(_Base):
    locals().update(_INHERITED)

    def mk_supplier(self, name_en, name_ar, phone):
        r = self.call("admin", "POST", "/api/suppliers", {"name_en": name_en, "name_ar": name_ar, "phone": phone})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["id"]

    def search(self, q):
        r = self.call("admin", "GET", f"/api/suppliers?q={quote(q, safe='')}")
        self.assertEqual(r.status_code, 200, r.text)
        return [s["id"] for s in r.json()]

    def test_every_shape_of_the_same_mobile_finds_the_supplier(self):
        sid = self.mk_supplier("Nile Medical", "النيل الطبية", "01005551234")
        for typed in ("01005551234", "٠١٠٠٥٥٥١٢٣٤", "0100 555 1234", "+20 100 555 1234",
                      "00201005551234", "1005551234", "0100-555-1234"):
            self.assertIn(sid, self.search(typed), typed)

    def test_a_short_supplier_number_typed_in_arabic_digits_finds_it(self):
        """The reported case: q=16017 found the supplier, q=١٦٠١٧ returned nothing."""
        sid = self.mk_supplier("Code Trading", "كود للتجارة", "16017")
        self.assertIn(sid, self.search("16017"))
        self.assertIn(sid, self.search("١٦٠١٧"))

    def test_a_number_that_is_not_on_file_finds_nothing(self):
        self.mk_supplier("Delta Supply", "دلتا سبلاي", "01005551234")
        self.assertEqual(self.search("٠١٠٠٥٥٥٩٩٩٩"), [])

    def test_a_name_with_a_number_in_it_does_not_pull_in_another_suppliers_phone(self):
        """q=مورد 0042 is a name search: a supplier whose number happens to contain 0042 is not a match."""
        wanted = self.mk_supplier("Item 0042 Trading", "مورد 0042", "01001112233")
        other = self.mk_supplier("Other Store", "مخزن تاني", "01000000042")
        found = self.search("مورد 0042")
        self.assertIn(wanted, found)
        self.assertNotIn(other, found)
        self.assertEqual(found, [wanted])

    def test_the_name_search_still_works_and_is_not_widened_by_the_number_rule(self):
        sid = self.mk_supplier("Alpha Pharma", "ألفا فارما", "01005551234")
        self.assertIn(sid, self.search("Alpha"))
        self.assertIn(sid, self.search("ألفا"))
        self.assertNotIn(sid, self.search("Zeta"))


if __name__ == "__main__":
    import unittest

    unittest.main()
