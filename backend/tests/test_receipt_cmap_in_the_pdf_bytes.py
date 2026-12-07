"""The Arabic receipt's ToUnicode map, checked on the PDF bytes alone so it runs where poppler is not installed.

The text-extraction tests beside this one need `pdftotext`, and the CI image does not have it, so they skip there and
a green run would say nothing about the Arabic paper. This test needs nothing but the standard library: it finds the
ToUnicode CMap streams inside the PDF, decompresses them, and reads the map the way a reader would - every glyph that
is mapped has to point at a real character (never U+0000), and the Arabic letters of the medicine's name have to be
in the map as the logical letters, not only as presentation forms. Isolated temporary SQLite.
"""
import os
import re
import sys
import tempfile
import unittest
import zlib
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_cmap_bytes_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'cmap.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def to_unicode_cmaps(pdf: bytes) -> list:
    """Every ToUnicode CMap stream in the PDF, decompressed."""
    found = []
    for match in re.finditer(rb"stream\r?\n", pdf):
        start = match.end()
        end = pdf.find(b"endstream", start)
        if end < 0:
            continue
        try:
            text = zlib.decompress(pdf[start:end]).decode("latin-1")
        except zlib.error:
            continue
        if "beginbfchar" in text:
            found.append(text)
    return found


def mapped_units(cmap: str) -> list:
    """The UTF-16 code units every bfchar entry points at."""
    units = []
    for target in re.findall(r"<[0-9A-Fa-f]{2}>\s*<([0-9A-Fa-f]+)>", cmap):
        for i in range(0, len(target), 4):
            units.append(int(target[i:i + 4], 16))
    return units


class ArabicMapInTheBytes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            med = Medicine(name_en="MAP-MED", name_ar="صنف", barcode="MAP-01", purchase_price=40, selling_price=100,
                           min_stock=0, egs_tax_code="EG-100001-01")
            db.add(med)
            db.flush()
            db.add(MedicineBatch(medicine_id=med.id, branch_id=1, batch_number="MAP-B1", quantity=10, loose_units=0,
                                 initial_quantity=10, purchase_price=40,
                                 expiry_date=clock.today() + timedelta(days=300), status="active"))
            db.commit()
            cls.med_id = med.id
        finally:
            db.close()
        cls.c = TestClient(app)
        r = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
        cls.h = {"Authorization": f"Bearer {r.json()['access_token']}"}
        r = cls.c.post("/api/shifts/open", headers=cls.h, json={"branch_id": 1, "opening_cash": 500})
        assert r.status_code == 200, r.text
        r = cls.c.post("/api/sales", headers=cls.h, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 500,
            "items": [{"medicine_id": cls.med_id, "quantity": 1}]})
        assert r.status_code == 200, r.text
        body = r.json()
        cls.sale_id = body.get("sale", body)["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def receipt(self, lang):
        r = self.c.get(f"/api/sales/{self.sale_id}/receipt/pdf?lang={lang}", headers=self.h)
        self.assertEqual(r.status_code, 200, r.text)
        return r.content

    def test_every_mapped_glyph_points_at_a_real_character(self):
        cmaps = to_unicode_cmaps(self.receipt("ar"))
        self.assertTrue(cmaps, "the Arabic receipt carries no ToUnicode map at all")
        units = [u for cmap in cmaps for u in mapped_units(cmap)]
        self.assertTrue(units, "the ToUnicode map maps no glyph to a character")
        self.assertNotIn(0x0000, units, "a glyph with no character was written as U+0000 and disappears from the text")

    def test_the_arabic_letters_are_in_the_map_as_logical_letters(self):
        units = {u for cmap in to_unicode_cmaps(self.receipt("ar")) for u in mapped_units(cmap)}
        # صنف: ص ن ف - the map has to hand these back as the letters themselves, not only as presentation forms
        for letter in (0x0635, 0x0646, 0x0641):
            self.assertIn(letter, units)
        # and the presentation forms themselves must not be what the map points at: NFKC has to have run
        self.assertFalse(units & set(range(0xFE70, 0xFEFD)), "the map still points at the shaped forms")

    def test_neither_paper_maps_a_glyph_to_a_nul(self):
        # the English paper carries one Arabic sentence too (the e-invoice notice is bilingual), so what has to hold
        # for both papers is that no glyph is mapped to U+0000 and that the Latin letters are there as themselves
        for lang in ("ar", "en"):
            units = {u for cmap in to_unicode_cmaps(self.receipt(lang)) for u in mapped_units(cmap)}
            self.assertTrue(units, lang)
            self.assertNotIn(0x0000, units, lang)
            self.assertIn(ord("P"), units, lang)


if __name__ == "__main__":
    unittest.main()
