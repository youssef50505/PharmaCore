"""The owner's column names (trade name, scientific name, dosage form, concentration, unit, price, barcode) are all read, the format
example file previews without writing, applies in one run, and a second run changes nothing. The example holds placeholders, not
medicine data.

The example also carries opening stock (quantity, expiry date, batch number). A row with a quantity and no batch number is
refused (#1462), so the file that teaches the shape has to pass the same validator: it teaches a valid stocked row, and the
first apply puts that lot on the shelf."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_fmtex_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'fmt.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.models import Branch, Medicine, MedicineBatch, User  # noqa: E402
from app.modules.catalog.importing import service  # noqa: E402
from app.modules.catalog.importing.schema import ImportOptions  # noqa: E402

BACKEND = Path(__file__).resolve().parent.parent
EXAMPLE = BACKEND / "scripts" / "sample_data" / "catalog_FORMAT_EXAMPLE.csv"


class FormatExampleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        # The example now carries opening stock, and a lot belongs to a branch: without one the import refuses the lot
        # on the foreign key, which is the schema saying a batch cannot float outside a branch.
        db.add(Branch(id=1, code="MAIN", name_en="Main", name_ar="الرئيسي"))
        db.add(User(username="owner", full_name_en="O", full_name_ar="م", password_hash=hash_password("x" * 12), role="admin"))
        db.commit()
        db.close()
        cls.data = EXAMPLE.read_bytes()

    def test_1_every_column_of_the_template_is_read(self):
        db = SessionLocal()
        try:
            r = service.analyze(db, self.data, EXAMPLE.name, "catalog", ImportOptions(generate_missing_barcodes=True))
        finally:
            db.close()
        self.assertEqual(r["columns_ignored"], [])
        for f in ("name_en", "name_ar", "active_ingredient", "dosage_form", "strength", "package_size", "official_price", "barcode",
                  "quantity", "expiry_date", "batch_number"):
            self.assertIn(f, r["columns_used"])

    def test_2_dry_run_writes_nothing_and_says_what_would_happen(self):
        # the command line on its own empty database file, as a pharmacy PC would run it
        env = {**os.environ, "DATABASE_URL": f"sqlite:///{(TMP / 'cli.db').as_posix()}"}
        subprocess.run([sys.executable, "-c", "import app.models; from app.core.database import Base, engine; Base.metadata.create_all(bind=engine)"],
                       cwd=BACKEND, env=env, check=True, capture_output=True, timeout=120)
        p = subprocess.run([sys.executable, str(BACKEND / "scripts" / "import_catalog.py"), "catalog", str(EXAMPLE), "--dry-run", "--generate-barcodes"],
                           cwd=BACKEND, env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr[-800:])
        self.assertIn("Would create 3", p.stdout)
        self.assertIn("Nothing was written.", p.stdout)
        with __import__("sqlite3").connect(TMP / "cli.db") as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM medicines").fetchone()[0], 0)
        both = subprocess.run([sys.executable, str(BACKEND / "scripts" / "import_catalog.py"), "catalog", str(EXAMPLE), "--dry-run", "--apply"],
                              cwd=BACKEND, env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(both.returncode, 2)

    def test_3_a_row_without_a_barcode_is_refused_unless_asked_to_generate(self):
        db = SessionLocal()
        try:
            r = service.analyze(db, self.data, EXAMPLE.name, "catalog", ImportOptions())
            self.assertEqual((r["counts"].get("create"), r["counts"].get("error")), (2, 1))
            self.assertIn("generate in-store barcodes", next(i for i in r["items"] if i["action"] == "error")["reason"])
        finally:
            db.close()

    def test_4_one_run_applies_and_a_second_run_changes_nothing(self):
        opts = ImportOptions(generate_missing_barcodes=True)
        db = SessionLocal()
        try:
            user = db.query(User).filter(User.username == "owner").first()
            prev = service.analyze(db, self.data, EXAMPLE.name, "catalog", opts)
            service.apply(db, self.data, EXAMPLE.name, "catalog", opts, user, prev["file_sha256"], "format example test")
            rows = {m.name_en: m for m in db.query(Medicine).filter(Medicine.name_en.like("EXAMPLE%")).all()}
            self.assertEqual(len(rows), 3)
            a = rows["EXAMPLE Trade Name A"]
            self.assertEqual((a.active_ingredient, a.dosage_form, a.strength, a.package_size, a.barcode), ("EXAMPLE Scientific Name A", "Tablet", "500 mg", "Box of 20 tablets", "2000000000015"))
            self.assertEqual(float(a.official_price), 10.0)
            lot = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == a.id).one()
            self.assertEqual((lot.batch_number, lot.quantity, lot.expiry_date.isoformat()), ("EX-A-001", 12, "2027-06-30"))
            again = service.analyze(db, self.data, EXAMPLE.name, "catalog", opts)
            self.assertEqual((again["counts"].get("create", 0), again["counts"].get("update", 0)), (0, 0))
            self.assertEqual(again["counts"].get("unchanged"), 3)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
