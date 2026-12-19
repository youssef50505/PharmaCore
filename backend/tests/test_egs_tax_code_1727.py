"""A medicine created through the API keeps its EGS tax code (#1727).

The importer wrote egs_tax_code and the column existed, but the create and update schemas never carried the field, so
a medicine added by hand could never be invoiced through ETA - the receipt refuses an item with no EGS code and no
numeric barcode, and the pharmacist had no way to supply one.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_egs_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'egs.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import security as sec  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, user, pw):
    sec.clear_failed_logins(f"login:{user}")
    r = c.post("/api/auth/login", json={"username": user, "password": pw})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def payload(**over):
    base = {"name_en": "Egs Box", "name_ar": "علبة", "barcode": "6221001000019",
            "purchase_price": 10, "selling_price": 15, "initial_quantity": 0}
    base.update(over)
    return base


class EgsTaxCodeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = login(cls.c, "admin", "admin123")

    def test_the_code_is_kept_on_create(self):
        r = self.c.post("/api/medicines", json=payload(egs_tax_code="EG-100001-123"), headers=self.h)
        self.assertIn(r.status_code, (200, 201), r.text)
        self.assertEqual(r.json()["egs_tax_code"], "EG-100001-123")
        # and it comes back on a read, not only in the create response
        listed = self.c.get("/api/medicines?search=Egs%20Box", headers=self.h).json()
        row = next(m for m in (listed["items"] if isinstance(listed, dict) else listed) if m["name_en"] == "Egs Box")
        self.assertEqual(row["egs_tax_code"], "EG-100001-123")

    def test_the_code_is_normalized_and_can_be_updated(self):
        created = self.c.post("/api/medicines", json=payload(name_en="Egs Two", barcode="6221001000026"),
                              headers=self.h).json()
        self.assertEqual(created["egs_tax_code"], "")
        upd = self.c.put(f"/api/medicines/{created['id']}", headers=self.h,
                         json={"egs_tax_code": " eg-100002-456 ", "name_en": "Egs Two"})
        self.assertIn(upd.status_code, (200, 201), upd.text)
        self.assertEqual(upd.json()["egs_tax_code"], "EG-100002-456")


if __name__ == "__main__":
    unittest.main()
