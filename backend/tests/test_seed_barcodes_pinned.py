"""The seeded catalogue's barcodes are fixed values, not something to recompute.

A rebase on the barcode work (#1737) recomputed all 21 demo check digits, which moved every barcode by five:
Panadol Extra went from 6221001000014 to 6221001000019. Nothing failed in the branch's own lane, and then four
suites and the e2e barcode lookup went red on main's numbers, because those numbers are what the till, the shelf
labels and every test that scans a pack already use. A wrong check digit is a thing the review screen exists to
report (#1737); it is not a licence to renumber the catalogue.

So the pairs are pinned here, name by name. If a barcode has to change, this test says which one and makes the
change deliberate.
"""
import os
import sys
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_seedbarcode_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'seedbarcode.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"  # the seed only runs with demo data on
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import unittest  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Medicine  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

# name_en -> the barcode the catalogue, the shelf labels and the e2e barcode lookup use
PINNED = {
    "Panadol Extra": "6221001000014",
    "Augmentin 1g": "6221001000021",
    "Cataflam 50mg": "6221001000038",
    "Concor 5mg": "6221001000045",
    "Glucophage 1000mg": "6221001000052",
    "Controloc 40mg": "6221001000069",
    "Zithromax 500mg": "6221001000076",
    "Ventolin Evohaler": "6221001000083",
    "Clexane 40mg": "6221001000090",
    "Brufen 400mg": "6221001000106",
    "Oplex-N Syrup": "6221001000113",
    "Hibiotic 1g": "6221001000120",
    "Antinal 200mg": "6221001000137",
    "Comtrex Maximum": "6221001000144",
    "C-Retard 500mg": "6221001000151",
    "Lipitor 20mg": "6221001000168",
    "Lantus SoloStar": "6221001000175",
    "Voltaren Emulgel": "6221001000182",
    "Telfast 180mg": "6221001000199",
    "Betadine Antiseptic": "6221001000205",
    "Herbal Shampoo 400ml": "6221001000212",
}


class SeedBarcodeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        cls.db = SessionLocal()
        seed_database(cls.db)

    @classmethod
    def tearDownClass(cls):
        cls.db.close()

    def _barcodes(self):
        return {m.name_en: m.barcode for m in self.db.query(Medicine).all()}

    def test_every_pinned_barcode_is_what_the_seed_writes(self):
        seeded = self._barcodes()
        wrong = {name: (seeded.get(name), want) for name, want in PINNED.items() if seeded.get(name) != want}
        self.assertEqual(wrong, {}, "the seed's barcodes moved; these are the pairs the catalogue and the "
                                    "shelf labels use, so change them deliberately or not at all (got, expected)")

    def test_no_two_seeded_medicines_share_a_barcode(self):
        seeded = self._barcodes()
        seen = {}
        for name, barcode in sorted(seeded.items()):
            if barcode:
                seen.setdefault(barcode, []).append(name)
        shared = {barcode: names for barcode, names in seen.items() if len(names) > 1}
        self.assertEqual(shared, {}, "two seeded medicines carry the same barcode, so a scan is ambiguous")

    def test_the_till_finds_panadol_extra_by_the_barcode_on_its_pack(self):
        """The reason the numbers are pinned: this is the lookup a scanner at the counter makes."""
        med = self.db.query(Medicine).filter(Medicine.barcode == PINNED["Panadol Extra"]).first()
        self.assertIsNotNone(med, "scanning 6221001000014 finds no medicine")
        self.assertEqual(med.name_en, "Panadol Extra")


if __name__ == "__main__":
    unittest.main()
