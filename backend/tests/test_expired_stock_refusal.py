"""An expired lot is refused for being expired, not for being missing.

A batch that has expired is correctly kept out of a sale, but the refusal used to say `stock_insufficient` with
"only 0 tablets in stock" while twenty boxes sat on the shelf. The till's own error table turns that code into
"There is not enough stock for that quantity", so the cashier goes looking for a delivery that never arrived instead
of pulling the lot that expired yesterday.

The refusal itself does not change here: the sale is still refused and both batches still hold their stock after the
attempt. What changes is the code and the sentence the person at the counter reads.

Each case builds its own medicine: a test that borrows another's shelf is how a live lot created by a later test
made an expired sale succeed.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_expired_refusal_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'x.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, Shift, ShiftMember  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


def login(c, u, p):
    r = c.post("/api/auth/login", json={"username": u, "password": p})
    assert r.status_code == 200, (u, r.text)
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


class ExpiredStockRefusalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.owner = login(cls.c, "admin", "admin123")
        r = cls.c.post("/api/shifts/open", headers=cls.owner, json={"branch_id": 1, "opening_cash": 500})
        assert r.status_code in (200, 201), r.text

    def _shelf(self, tag: str, batches: list) -> tuple:
        """Its own medicine with its own batches: (medicine id, {label: batch id}). One box is one tablet, because
        the arithmetic of the pack is not what this test is about."""
        db = SessionLocal()
        try:
            med = Medicine(name_en=f"Exp Med {tag}", name_ar="دواء منتهي", barcode=f"EXP-REFUSAL-{tag}",
                           category="x", dosage_form="Tablet", purchase_price=40, selling_price=60, min_stock=1,
                           strips_per_box=1, tablets_per_strip=1, active_ingredient="x", strength="1mg")
            db.add(med)
            db.flush()
            ids = {}
            for label, days, qty in batches:
                b = MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=label,
                                  expiry_date=clock.today() + timedelta(days=days), quantity=qty,
                                  initial_quantity=qty, purchase_price=40, selling_price=60, status="active")
                db.add(b)
                db.flush()
                ids[label] = b.id
            db.commit()
            return med.id, ids
        finally:
            db.close()

    def _sell(self, med_id: int, **line):
        return self.c.post("/api/sales", headers=self.owner, json={
            "branch_id": 1, "payment_method": "cash", "amount_paid": 1000,
            "items": [{"medicine_id": med_id, "quantity": 1, **line}],
        })

    def _assert_refused_for_expiry(self, r, lot: str, date: str):
        self.assertEqual(r.status_code, 400, r.text)
        body = r.json()
        code = body.get("code") or (body.get("detail") or {}).get("code")
        self.assertEqual(code, "batch_expired", f"{lot}: {body}")
        detail = body.get("detail") if isinstance(body.get("detail"), str) else str(body.get("detail"))
        self.assertIn(lot, detail, "the refusal has to name the lot")
        self.assertIn(date, detail, "the refusal has to say when it expired")
        self.assertNotIn("only 0 tablets", detail, "the shelf is not empty, so the refusal must not say it is")

    def test_expired_yesterday_names_its_lot(self):
        med_id, _ids = self._shelf("OLD", [("OLD", -1, 10), ("TODAY", 0, 10)])
        r = self._sell(med_id)
        self._assert_refused_for_expiry(r, "OLD", (clock.today() - timedelta(days=1)).strftime("%d/%m/%Y"))

    def test_expiring_today_names_its_lot(self):
        """The boundary: a lot whose expiry date is today is already out of the sellable stock, so it is refused as
        expired - not counted as stock and then refused for being short."""
        med_id, _ids = self._shelf("TODAYONLY", [("TODAY", 0, 10)])
        r = self._sell(med_id)
        self._assert_refused_for_expiry(r, "TODAY", clock.today().strftime("%d/%m/%Y"))

    def test_fefo_with_nothing_sellable_names_the_earliest_lot(self):
        med_id, _ids = self._shelf("FEFO", [("OLD", -1, 10), ("TODAY", 0, 10)])
        r = self._sell(med_id)
        self._assert_refused_for_expiry(r, "OLD", (clock.today() - timedelta(days=1)).strftime("%d/%m/%Y"))

    def test_both_lots_keep_their_stock_after_every_attempt(self):
        med_id, ids = self._shelf("KEEP", [("OLD", -1, 10), ("TODAY", 0, 10)])
        for _ in range(2):
            self._sell(med_id)
        db = SessionLocal()
        try:
            self.assertEqual(db.get(MedicineBatch, ids["OLD"]).quantity, 10,
                             "the expired lot must not be touched by a refused sale")
            self.assertEqual(db.get(MedicineBatch, ids["TODAY"]).quantity, 10,
                             "the lot expiring today must not be touched either")
        finally:
            db.close()

    def test_a_live_lot_still_sells(self):
        """The guard has to be about the reason, not a wall: a sellable lot next to the expired ones still sells."""
        med_id, _ids = self._shelf("LIVE", [("OLD", -1, 10), ("GOOD", 200, 5)])
        r = self._sell(med_id)
        self.assertEqual(r.status_code, 200, r.text)


if __name__ == "__main__":
    unittest.main()
