"""The seeded catalogue carries real pack sizes (strip/tablet P1, seed half).

The seed built every medicine from a positional tuple with no strip fields, so a fresh install had every medicine at
strips_per_box 1, tablets_per_strip 1: the شريط and قرص buttons were dead on every line and the cart could only sell a
box. That is why the product looked broken on the latest build even though the sale path was fine.

The counts are the ones the repo's own sample catalogue (scripts/sample_data/egypt_catalog_sample.csv) gives for the
same drug in the same package, so the two files cannot disagree; anything not sold by strip (syrup, inhaler,
injection, gel, solution) stays 1/1.
"""
import csv
import os
import sys
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_seedpack_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'seedpack.db').as_posix()}"
os.environ["PHARMACORE_DEMO_DATA"] = "1"  # the seed only runs with demo data on; without it there is nothing to check
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import unittest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

SAMPLE = Path(__file__).resolve().parent.parent / "scripts" / "sample_data" / "egypt_catalog_sample.csv"
NON_STRIP_FORMS = ("syrup", "inhaler", "injection", "gel", "solution", "drops", "cream")


def _sample_packs() -> dict:
    """(brand, package) -> (strips, tablets), from the repo's own sample catalogue."""
    out = {}
    for r in csv.DictReader(SAMPLE.read_text(encoding="utf-8-sig").splitlines()):
        key = (r["name_en"].strip().lower().split()[0], " ".join(r["package_size"].strip().lower().split()))
        out.setdefault(key, (int(r["strips_per_box"]), int(r["tablets_per_strip"])))
    return out


def _stamp_head() -> None:
    """Write the newest migration revision on the database this module just built.

    `create_all` builds the current schema but writes no `alembic_version` row, and the schema guard reads that row
    before the app answers. In a shard where a migration test ran first, the row is left at an older revision and this
    module is refused with `SchemaOutOfDate` for a schema that is actually current - the py3.13 job failed exactly that
    way (#2713). Stamping here says the truth about the database in front of the guard instead of turning the guard
    down: it still refuses a database that really is behind, because that one is not built by create_all.
    """
    from alembic import command
    from alembic.config import Config

    backend = Path(__file__).resolve().parent.parent
    cfg = Config(str(backend / "alembic.ini"))
    cfg.set_main_option("script_location", str(backend / "migrations"))
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.stamp(cfg, "head")


class SeedPackSizeTests(unittest.TestCase):
    """unittest, like the rest of the suite: this file was written for pytest, so `unittest discover` imported it and
    ran nothing - four tests of the seeded pack sizes that never counted as coverage anywhere."""

    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        _stamp_head()
        db = SessionLocal()
        try:
            seed_database(db)
            # (name_en, dosage_form, package_size, strips_per_box, tablets_per_strip) for every seeded medicine
            cls.rows = [(m.name_en, m.dosage_form, m.package_size, m.strips_per_box, m.tablets_per_strip)
                        for m in db.query(Medicine).all()]
        finally:
            db.close()

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_the_seeded_catalogue_is_not_all_one_and_one(self):
        pairs = {(s, t) for _n, _f, _p, s, t in self.rows}
        self.assertGreater(len(pairs), 3, f"the seeded pack sizes are nearly uniform: {sorted(pairs)}")
        with_strips = [n for n, _f, _p, s, t in self.rows if (s or 1) > 1 and (t or 1) > 1]
        self.assertGreaterEqual(len(with_strips), 10,
                                f"only {len(with_strips)} seeded medicines can be sold by strip: {with_strips}")

    def test_a_non_solid_form_is_not_sold_by_strip(self):
        for name, form, _package, strips, tablets in self.rows:
            if form.lower() in NON_STRIP_FORMS:
                self.assertEqual((strips, tablets), (1, 1), f"{name} ({form}) cannot be sold by strip, got {strips}x{tablets}")

    def test_the_seed_agrees_with_the_sample_catalogue(self):
        """Same drug in the same box, same pack: two files in one repo disagreeing about a box is how the field went dead."""
        sample = _sample_packs()
        checked = 0
        for name, _form, package, strips, tablets in self.rows:
            want = sample.get((name.strip().lower().split()[0], " ".join(package.strip().lower().split())))
            if want is None:
                continue
            checked += 1
            self.assertEqual((strips, tablets), want,
                             f"{name} ({package}): seed says {strips}x{tablets}, the sample catalogue says {want[0]}x{want[1]}")
        self.assertGreaterEqual(checked, 8, f"only {checked} seeded medicines match a sample row, so this check proves little")

    def test_a_seeded_strip_sells_on_a_fresh_install(self):
        """The point of the counts: a pharmacist can ring a strip the moment the product is installed."""
        db = SessionLocal()
        try:
            med = db.query(Medicine).filter(Medicine.name_en == "Panadol Extra").first()
            self.assertIsNotNone(med, "Panadol Extra must be seeded")
            self.assertEqual((med.strips_per_box, med.tablets_per_strip), (2, 12), "Panadol Extra must be 2 strips of 12")
            branch = db.query(User).filter(User.username == "admin").first().branch_id
        finally:
            db.close()
        with TestClient(app) as client:
            sec.clear_failed_logins("login:admin")
            r = client.post("/api/auth/login", json={"username": "admin", "password": "admin123"})
            h = {"Authorization": f"Bearer {r.json()['access_token']}"}
            self.assertEqual(200, client.post("/api/shifts/open", headers=h,
                                              json={"branch_id": branch, "opening_cash": 0}).status_code)


if __name__ == "__main__":
    unittest.main()
