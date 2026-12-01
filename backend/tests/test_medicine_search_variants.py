"""Medicine search finds a name however it was typed: Arabic-Indic digits in the saved name, the ڤ spelling of ف, and
direction marks or zero-width characters pasted in with the search text."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_searchvar_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'searchvar.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.shared.search import fold_like_patterns, normalize_query  # noqa: E402
from test_inventory_page_matrix import Api  # noqa: E402

NAMES = {
    "amox": "أموكسيسيلين ٥٠٠",
    "vit": "فيتامين ج",
    "volt": "ڤولتارين",
    "aug": "اوجمنتين ١ جم",
    "ffv": "فلاجيل ڤيتا",
}


class MedicineSearchVariants(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.client = TestClient(app)
        cls.client.__enter__()
        cls.api = Api(cls.client)
        cls.ids = {}
        for key, name in NAMES.items():
            r = cls.api.call("admin", "POST", "/api/medicines", {"name_en": f"Variant {key}", "name_ar": name, "barcode": f"VAR-{key}", "purchase_price": 1, "selling_price": 2})
            assert r.status_code == 200, r.text
            cls.ids[key] = r.json()["id"]

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)

    def found(self, query):
        r = self.api.call("admin", "GET", "/api/medicines", search=query, limit=50)
        self.assertEqual(r.status_code, 200, r.text)
        return {m["id"] for m in r.json()}

    def test_name_saved_with_arabic_indic_digits_is_found_by_either_digit_style(self):
        for q in ("أموكسيسيلين 500", "أموكسيسيلين ٥٠٠", "اموكسيسيلين ٥٠٠", "اوجمنتين 1", "اوجمنتين ١"):
            hit = self.ids["amox"] if "امو" in q or "أمو" in q else self.ids["aug"]
            self.assertIn(hit, self.found(q), q)

    def test_ve_spelling_matches_both_ways(self):
        self.assertIn(self.ids["volt"], self.found("فولتارين"))
        self.assertIn(self.ids["volt"], self.found("ڤولتارين"))

    def test_mixed_ve_spellings_in_one_term(self):
        for q in ("فلاجيل فيتا", "ڤلاجيل ڤيتا", "فلاجيل ڤيتا", "ڤلاجيل فيتا"):
            self.assertIn(self.ids["ffv"], self.found(q), q)

    def test_marks_pasted_into_a_saved_name_are_stripped_on_create_and_update(self):
        r = self.api.call("admin", "POST", "/api/medicines", {"name_en": "Marks one", "name_ar": "\u200fبنادول\u200b إكسترا", "brand_name": "\u200eبانادول", "barcode": "VAR-marks", "purchase_price": 1, "selling_price": 2})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["name_ar"], "بنادول إكسترا")
        self.assertEqual(r.json()["brand_name"], "بانادول")
        self.assertIn(r.json()["id"], self.found("بنادول اكسترا"))
        r2 = self.api.call("admin", "PUT", f"/api/medicines/{r.json()['id']}", {"name_ar": "\u200fبنادول\u200b ادفانس"})
        self.assertEqual(r2.status_code, 200, r2.text)
        self.assertEqual(r2.json()["name_ar"], "بنادول ادفانس")

    def test_invisible_direction_marks_in_the_search_text_are_ignored(self):
        self.assertIn(self.ids["vit"], self.found("فيتامين \u200fج"))
        self.assertIn(self.ids["vit"], self.found("\u200eفيتامين ج\u200b"))

    def test_helpers(self):
        self.assertEqual(
            sorted(fold_like_patterns("فولتارين 500")),
            sorted(["%فولتارين 500%", "%فولتارين ٥٠٠%", "%ڤولتارين 500%", "%ڤولتارين ٥٠٠%"]),
        )
        self.assertEqual(len(fold_like_patterns("فف")), 4)  # every ف/ڤ mix
        self.assertIn("%فيتا%", fold_like_patterns("ڤيتا"))  # typed ڤ also finds ف
        self.assertEqual(normalize_query("  فيتامين \u200f ج  \ufeff"), "فيتامين ج")
        self.assertEqual(normalize_query("١٢٣"), "123")


if __name__ == "__main__":
    unittest.main()


def test_sql_fold_chain_stays_shallow_for_old_sqlite():
    """SQLite before 3.38 (Python 3.10 desktop sidecar) fails with "parser stack overflow" on deeply nested replace()
    calls. CI runs a newer SQLite, so assert the nesting depth directly: main's chain is 17 deep, keep a margin."""
    from sqlalchemy.dialects import sqlite
    from app.models import Medicine
    from app.shared.search import fold_arabic_column

    sql = str(fold_arabic_column(Medicine.name_ar).compile(dialect=sqlite.dialect()))
    depth = peak = 0
    for token in sql.replace("(", "(\n").splitlines():
        if token.endswith("replace("):
            depth += 1
            peak = max(peak, depth)
    assert peak <= 20, peak
