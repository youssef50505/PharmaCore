"""A customer's statement has to explain the debt it prints. Debt recorded as a first-day opening balance is real debt
the shop entered on purpose, and the supplier statement already shows its opening as a line; the customer statement
left it out, so the customer read a balance with nothing on the paper accounting for it."""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_cust_stmt_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 's.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from app.core.database import SessionLocal  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class CustomerStatementOpeningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.admin = login(cls.c, "admin", "admin123")

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def test_an_opening_debt_is_a_line_on_the_statement(self):
        cu = self.c.post("/api/customers", headers=self.admin,
                         json={"name_en": "Opening Debtor", "phone": "01200140001", "address": "12 Nile Street"}).json()
        opening = Decimal("250.00")
        # the demo seed already records the shop's own opening snapshot, and a party opening has to be dated on the
        # same day as it (the API refuses a second date), so this takes the recorded date when there is one
        rec = self.c.get("/api/ledger/opening-balances", headers=self.admin).json()
        as_of = (rec or {}).get("as_of") or clock.today().isoformat()
        r = self.c.post("/api/ledger/opening-balances/parties", headers=self.admin,
                        json={"as_of": as_of, "suppliers": [],
                              "customers": [{"id": cu["id"], "amount": float(opening)}], "note": "first day"})
        self.assertEqual(r.status_code, 200, r.text)

        st = self.c.get(f"/api/customers/{cu['id']}/statement", headers=self.admin)
        self.assertEqual(st.status_code, 200, st.text)
        body = st.json()
        self.assertEqual(Decimal(str(body["current_debt_balance"])), opening)
        line = next((x for x in body["lines"] if x["type"] == "opening"), None)
        self.assertIsNotNone(line, f"the statement has no opening line: {[(x['type'], x['debit']) for x in body['lines']]}")
        self.assertEqual(Decimal(str(line["debit"])), opening)
        self.assertEqual(Decimal(str(body["unreconciled"])), Decimal("0.00"),
                         "the statement leaves part of the debt unexplained")
