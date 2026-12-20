"""The till can see a medicine's tax treatment (#2163).

The till prices a cart line by line and it works offline, so it cannot ask the server what a line's tax is at the
moment of the sale: the treatment has to travel with the medicine in the catalogue it caches. Without the field the
till cannot price an exempt line correctly even with correct arithmetic. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_medtax_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'medtax.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class MedicinePayloadCarriesTaxTreatmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = db.query(Medicine).first()
            med.name_en = "TREATMENT-CARRIER"
            med.tax_treatment = "exempt"
            med.tax_reason_code = "vat_exempt_medicine"
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123")})

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_the_catalogue_answer_carries_the_treatment_and_its_reason(self):
        r = self.c.get("/api/medicines", headers=self.h["admin"])
        self.assertEqual(200, r.status_code, r.text)
        rows = r.json()
        rows = rows if isinstance(rows, list) else rows["items"]
        row = next(m for m in rows if m["name_en"] == "TREATMENT-CARRIER")
        self.assertEqual("exempt", row.get("tax_treatment"),
                         "the till cannot price an exempt line without the treatment in the payload")
        self.assertEqual("vat_exempt_medicine", row.get("tax_reason_code"))

    def test_a_shop_line_says_shop_rather_than_nothing(self):
        db = SessionLocal()
        try:
            med = db.query(Medicine).filter(Medicine.name_en != "TREATMENT-CARRIER",
                                            Medicine.tax_treatment == "shop").first()
            med_id = med.id
        finally:
            db.close()
        r = self.c.get("/api/medicines", headers=self.h["admin"])
        rows = r.json()
        rows = rows if isinstance(rows, list) else rows["items"]
        row = next(m for m in rows if m["id"] == med_id)
        self.assertEqual("shop", row.get("tax_treatment"))


if __name__ == "__main__":
    unittest.main()
