"""#2020 (local proof, not committed): the closing sheet adds up after a handover.

Opening 100.00, a cash sale of 200.00, a handover that counts 300.00, a second cash sale of 40.00, then the drawer
closes on 340.00. The sheet's opening must be the counted 300.00 of the segment, its lines must sum to Expected, and
the handover must be on the paper.
"""
import os
import sys
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_slip_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'slip.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402
from support import login_headers  # noqa: E402


class SlipAfterHandover(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        with SessionLocal() as db:
            seed_database(db)
            cls.branch = db.query(User).filter(User.username == "cashier").first().branch_id
            cls.med = db.query(Medicine).first()
            cls.other = db.query(User).filter(User.username == "pharmacist").first().id
        cls.c = TestClient(app)
        cls.h = login_headers(cls.c, {"admin": ("admin", "admin123"), "cashier": ("cashier", "cash123"),
                                      "pharmacist": ("pharmacist", "pharma123")})
        s = cls.c.post("/api/shifts/open", headers=cls.h["cashier"], json={"branch_id": cls.branch, "opening_cash": 100})
        assert s.status_code == 200, s.text
        cls.sid = s.json()["id"]

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def price(self):
        rows = self.c.get("/api/medicines", headers=self.h["admin"], params={"branch_id": self.branch}).json()
        row = next(r for r in (rows["items"] if isinstance(rows, dict) else rows) if r["id"] == self.med.id)
        return Decimal(str(row.get("price") or row.get("selling_price")))

    def sell(self, qty, unit):
        r = self.c.post("/api/sales", headers=self.h["cashier"], json={
            "branch_id": self.branch, "payment_method": "cash", "amount_paid": float(unit * qty),
            "items": [{"medicine_id": self.med.id, "quantity": qty, "unit_price": float(unit)}]})
        self.assertEqual(r.status_code, 200, r.text)

    def test_the_sheet_adds_up_to_its_own_expected(self):
        unit = self.price()
        self.sell(3, unit)
        left = Decimal("100.00") + 3 * unit
        hv = self.c.post(f"/api/shifts/{self.sid}/handover", headers=self.h["admin"],
                         json={"to_user_id": self.other, "counted_cash": float(left), "reason": "تسليم"})
        self.assertEqual(hv.status_code, 200, hv.text)
        self.sell(1, unit)
        # after the handover the drawer belongs to the pharmacist, not the cashier: the cashier closing it is
        # 403 shift_not_your_drawer, which is the rule, not a defect of this test
        cl = self.c.post(f"/api/shifts/{self.sid}/close", headers=self.h["pharmacist"],
                         json={"counted_cash": float(left + unit), "difference_reason": "x"})
        self.assertEqual(cl.status_code, 200, cl.text)
        # the drawer block is the owner's copy of the sheet: read it as the owner
        slip = self.c.get(f"/api/shifts/{self.sid}/summary", headers=self.h["admin"]).json()
        drawer = slip["drawer"]
        self.assertEqual(Decimal(str(drawer["opening"])), left,
                         "the segment opens on the counted amount the previous person left")
        lines = sum((Decimal(str(v)) for k, v in drawer.items() if k != "expected"), Decimal("0"))
        self.assertEqual(lines, Decimal(str(drawer["expected"])), "the printed lines add up to Expected")
        self.assertEqual(len(slip["handovers"]), 1, "the handover is on the paper")
        self.assertEqual(Decimal(str(slip["handovers"][0]["counted_cash"])), left)
