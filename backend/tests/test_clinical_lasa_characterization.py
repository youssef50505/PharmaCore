"""Characterization of `clinical_service.lasa_matches` and `dataset` - what they do today.

`lasa_matches` is a public function with no test at all, and `dataset` had two lines no test reached.
These pin the current behaviour before anything moves out of `clinical_service.py`.

They describe; they do not bless. A behaviour that looks wrong gets its own issue and its own change,
not an edit here.
"""
import os
import sys
import tempfile
import uuid
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_lasa_"))
os.environ.setdefault("DATABASE_URL", f"sqlite:///{(TMP / 'lasa.db').as_posix()}")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.errors import ApiError  # noqa: E402
from app.main import app  # noqa: E402,F401
from app.models import Medicine, User  # noqa: E402
from app.modules.catalog import clinical_service  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class LasaMatchesCharacterization(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)

    def setUp(self):
        self.db = SessionLocal()
        seed_database(self.db)
        self.user = self.db.query(User).filter(User.username == "admin").first()

    def tearDown(self):
        self.db.commit()
        self.db.close()

    def _med(self, name, ingredient, barcode=None):
        m = Medicine(name_en=name, name_ar=name, active_ingredient=ingredient, is_active=True,
                     barcode=barcode or f"BC{uuid.uuid4().hex[:12]}")
        self.db.add(m)
        self.db.commit()
        return m

    def test_a_confusable_neighbour_is_returned_with_its_tall_man_name(self):
        source = self._med("Prednisolone 5mg", "prednisolone")
        neighbour = self._med("Prednisone 5mg", "prednisone")
        out = clinical_service.lasa_matches(self.db, source.id, self.user)
        self.assertEqual(out["medicine_id"], source.id)
        self.assertEqual(out["tall_man_name"], "prednisoLONE")
        self.assertIn(neighbour.id, [m["id"] for m in out["matches"]])
        row = next(m for m in out["matches"] if m["id"] == neighbour.id)
        self.assertEqual(row["tall_man_name"], "predniSONE")
        self.assertEqual(row["active_ingredient"], "prednisone")

    def test_an_ingredient_with_no_partner_returns_no_matches(self):
        source = self._med("Paracetamol 500mg", "paracetamol")
        self._med("Something else", "amoxicillin")
        out = clinical_service.lasa_matches(self.db, source.id, self.user)
        self.assertEqual(out["matches"], [])
        self.assertEqual(out["medicine_id"], source.id)

    def test_an_inactive_neighbour_is_not_a_match(self):
        source = self._med("Prednisolone 5mg", "prednisolone")
        retired = self._med("Prednisone 5mg", "prednisone")
        retired.is_active = False
        self.db.commit()
        out = clinical_service.lasa_matches(self.db, source.id, self.user)
        self.assertNotIn(retired.id, [m["id"] for m in out["matches"]])

    def test_an_unknown_medicine_is_a_404_with_the_same_wording_as_before(self):
        with self.assertRaises(ApiError) as ctx:
            clinical_service.lasa_matches(self.db, 999999, self.user)
        self.assertEqual(ctx.exception.status_code, 404)
        self.assertEqual(str(ctx.exception.detail), "Medicine not found.")

    def test_the_dataset_reports_version_review_status_and_counts(self):
        out = clinical_service.dataset(self.user)
        self.assertIn("version", out)
        self.assertIn("review_status", out)
        self.assertIn("counts", out)
        self.assertIn("lasa_pairs", out["counts"])
        self.assertGreater(out["counts"]["lasa_pairs"], 0)


if __name__ == "__main__":
    unittest.main()
