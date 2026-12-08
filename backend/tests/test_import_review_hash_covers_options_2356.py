"""The review hash commits the file and the choices, not the file alone (#2356).

Measured on 1170859c: a price list moving a medicine from 100.00 to 320.00 (220%) previewed with the shop's 25% limit
came back with the row held; the same file posted to apply with `allow_large_price_changes=true` and the preview's hash
answered 200 and moved the price to 320.00. The owner reviewed one decision and the import wrote another.
"""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_rev2356_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'rev.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class TheReviewHashCoversTheChoices(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
        cls.c = TestClient(app)
        token = cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]
        cls.h = {"Authorization": f"Bearer {token}"}
        with SessionLocal() as db:
            med = db.query(Medicine).order_by(Medicine.id).first()
            med.official_price = Decimal("100.00")
            med.selling_price = 100.0
            db.commit()
            cls.med, cls.barcode = med.id, med.barcode

    def setUp(self):
        # each test starts from the same shelf price, whatever the one before it did
        with SessionLocal() as db:
            med = db.query(Medicine).filter(Medicine.id == self.med).one()
            med.official_price = Decimal("100.00")
            med.selling_price = 100.0
            db.commit()

    def body(self):
        return f"barcode,official_price,selling_price\n{self.barcode},320,320\n".encode()

    def preview(self, allow: bool):
        return self.c.post("/api/catalog/import/price_list/preview", headers=self.h,
                           files={"file": ("p.csv", self.body(), "text/csv")},
                           data={"allow_large_price_changes": "true" if allow else "false"}).json()

    def apply(self, sha, allow: bool):
        return self.c.post("/api/catalog/import/price_list/apply", headers=self.h,
                           files={"file": ("p.csv", self.body(), "text/csv")},
                           data={"expected_sha256": sha,
                                 "allow_large_price_changes": "true" if allow else "false"})

    def price(self):
        with SessionLocal() as db:
            med = db.query(Medicine).filter(Medicine.id == self.med).one()
            return Decimal(str(med.official_price)), Decimal(str(med.selling_price))

    def test_applying_with_choices_that_were_not_reviewed_is_refused(self):
        report = self.preview(allow=False)
        self.assertEqual("held", report["items"][0]["action"], report["items"][0])
        r = self.apply(report["file_sha256"], allow=True)
        self.assertEqual(409, r.status_code, r.text)
        self.assertEqual("file_changed", r.json()["detail"]["code"])
        self.assertEqual((Decimal("100.00"), Decimal("100.00")), self.price(),
                         "an apply with unreviewed choices still moved the price")

    def test_applying_exactly_what_was_reviewed_goes_through(self):
        report = self.preview(allow=True)
        r = self.apply(report["file_sha256"], allow=True)
        self.assertEqual(200, r.status_code, r.text)
        self.assertEqual((Decimal("320.00"), Decimal("320.00")), self.price())


if __name__ == "__main__":
    unittest.main()
