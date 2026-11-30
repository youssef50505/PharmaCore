"""POS customer picker needs the whole list: the default page is 100 rows, so the POS asks for limit=1000. Isolated DB."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_custfull_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'cf.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Customer, Sale  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

N = 250


class FullListTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(Sale).update({Sale.customer_id: None})
            db.query(Customer).delete()
            for i in range(N):
                db.add(Customer(name_en=f"Cust {i:04d}", name_ar="", phone=f"0120{i:07d}"))
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": "admin", "password": "admin123"}).json()["access_token"]}

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_default_page_is_100_and_limit_1000_returns_everyone(self):
        self.assertEqual(len(self.c.get("/api/customers", headers=self.h).json()), 100)
        rows = self.c.get("/api/customers?limit=1000", headers=self.h).json()
        self.assertEqual(len(rows), N)
        self.assertEqual(rows[-1]["name_en"], f"Cust {N - 1:04d}")

    def test_search_finds_a_customer_beyond_the_first_page(self):
        r = self.c.get("/api/customers?search=Cust 0200", headers=self.h).json()
        self.assertEqual([x["name_en"] for x in r], ["Cust 0200"])
        r = self.c.get("/api/customers?search=0120000" + "0249", headers=self.h).json()
        self.assertEqual(len(r), 1)


if __name__ == "__main__":
    unittest.main()
