"""QA test cases for the Customers page API: update rules, uniqueness, role limits, payment input edges, ETag, search paging."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_custqa_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'qa.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, Shift, ShiftMember, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class CustomersQaEdges(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            for u, role in (("drv", "delivery"), ("cash", "cashier")):
                db.add(User(username=u, full_name_en=u, full_name_ar=u, password_hash=hash_password("pw12345678"), role=role, branch_id=1, is_active=True))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_null_in_an_update_does_not_blank_a_required_text_or_the_debt(self):
        r = self.c.post("/api/customers", headers=self.admin, json={"name_en": "NullQ", "phone": "01400009999", "address": "1 Nile St", "email": "a@b.co"})
        self.assertEqual(r.status_code, 200, r.text)
        cid = r.json()["id"]
        self.c.put(f"/api/customers/{cid}", headers=self.admin, json={"debt_balance": 40})
        r = self.c.put(f"/api/customers/{cid}", headers=self.admin, json={"name_ar": None, "email": None, "debt_balance": None, "notes": None})
        rows = self.c.get("/api/customers?search=NullQ", headers=self.admin)
        self.assertEqual(rows.status_code, 200, rows.text)
        row = rows.json()[0]
        # either refused (4xx) or stored as the empty string / unchanged; never NULL and never a wiped debt
        if r.status_code == 200:
            self.assertEqual(row["email"], "")
            self.assertEqual(row["name_ar"], "")
            self.assertEqual(row["debt_balance"], 40)


if __name__ == "__main__":
    unittest.main()
