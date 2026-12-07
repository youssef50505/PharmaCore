"""A manual stock increase over the owner's limit waits for the owner, and his own leaves a review line (#1972).

A shelf correction is the one way stock appears with no document behind it. The limit is a percent of the quantity on
hand (default 50), and it never touches a movement that carries its own paper: a purchase receipt, a customer return,
a branch transfer or an approved stock count. Isolated temporary SQLite database.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_inc1972_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'i.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import AuditLog, Medicine, MedicineBatch, Supplier, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

EXPIRY = (clock.today() + timedelta(days=400)).isoformat()


class ManualIncreaseLimit1972(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            db.add(User(username="pharma1972", full_name_en="Pharma 1972", full_name_ar="صيدلي",
                        password_hash=hash_password("pharma1972"), role="pharmacist", branch_id=1))
            db.commit()
            cls.supplier = db.query(Supplier).first().id
        finally:
            db.close()
        cls.c = TestClient(app)
        cls.h = {u: {"Authorization": "Bearer " + cls.c.post("/api/auth/login", json={"username": u, "password": p})
                     .json()["access_token"]}
                 for u, p in (("admin", "admin123"), ("pharma1972", "pharma1972"))}
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        engine.dispose()

    def ok(self, r):
        assert r.status_code == 200, (r.status_code, r.text[:400])
        return r.json()

    def fresh(self, quantity=10):
        """A medicine with one live batch holding `quantity` boxes, on branch 1."""
        type(self).n += 1
        db = SessionLocal()
        try:
            med = Medicine(name_en=f"INC 1972 {self.n}", name_ar="دواء", barcode=f"INC-1972-{self.n}",
                           purchase_price=10, selling_price=15, min_stock=0, strips_per_box=1, tablets_per_strip=1)
            db.add(med)
            db.flush()
            batch = MedicineBatch(medicine_id=med.id, branch_id=1, batch_number=f"I1972-{self.n}",
                                  quantity=quantity, initial_quantity=quantity, purchase_price=10,
                                  selling_price=15, expiry_date=clock.today() + timedelta(days=300),
                                  status="active")
            db.add(batch)
            db.commit()
            return med.id, batch.id
        finally:
            db.close()

    def quantity_of(self, batch_id):
        db = SessionLocal()
        try:
            return db.query(MedicineBatch).filter(MedicineBatch.id == batch_id).first().quantity
        finally:
            db.close()

    def adjust(self, who, med, batch, quantity, reason="", allow=False):
        return self.c.post("/api/inventory/adjust", headers=self.h[who], json={
            "medicine_id": med, "batch_id": batch, "branch_id": 1, "movement_type": "adjustment_in",
            "quantity": quantity, "reason": reason, "allow_large_stock_increase": allow})

    def test_a_manual_increase_under_the_limit_goes_through(self):
        """Ten on the shelf, three added by a pharmacist: 30% is under the 50% limit and nothing waits (#1972)."""
        med, batch = self.fresh(10)
        r = self.adjust("pharma1972", med, batch, 3)
        self.assertEqual(200, r.status_code, r.text[:300])
        self.assertEqual(13, self.quantity_of(batch))

    def test_over_the_limit_without_approval_is_refused_and_the_shelf_does_not_move(self):
        """Ten on the shelf, six added by a pharmacist: 60% is over the limit, so 422 and the balance is untouched -
        a refusal that still wrote the row would be the worst outcome (#1972)."""
        med, batch = self.fresh(10)
        r = self.adjust("pharma1972", med, batch, 6, reason="count correction")
        self.assertEqual(422, r.status_code, r.text[:300])
        self.assertEqual("stock_increase_needs_approval", r.json()["code"])
        self.assertEqual(10, self.quantity_of(batch))

    def test_the_owner_goes_over_the_limit_and_the_increase_leaves_a_review_line(self):
        """The same six units by the owner: through, and the register says who, from what to what, and why (#1972)."""
        med, batch = self.fresh(10)
        r = self.adjust("admin", med, batch, 6, reason="supplier delivered loose stock", allow=True)
        self.assertEqual(200, r.status_code, r.text[:300])
        self.assertEqual(16, self.quantity_of(batch))
        db = SessionLocal()
        try:
            line = (db.query(AuditLog).filter(AuditLog.action == "STOCK_INCREASE_OVER_LIMIT",
                                              AuditLog.entity_id == str(batch))
                    .order_by(AuditLog.id.desc()).first())
            self.assertIsNotNone(line, "an over-limit increase left no review line")
            self.assertEqual("admin", line.username)
            self.assertEqual("warning", line.severity)
            self.assertIsNotNone(line.created_at, "the review line does not say when")
            self.assertIn("10 -> 16", line.details)
            self.assertIn("supplier delivered loose stock", line.details)
            self.assertIn("approved above it", line.details)
        finally:
            db.close()

    def test_a_purchase_receipt_over_the_limit_is_not_blocked(self):
        """A receipt carries its own paper: twenty units into a new lot of a medicine holding nothing must pass with
        no 422 - the limit is on the manual correction, not on documented stock (#1972)."""
        med, _batch = self.fresh(0)
        po = self.ok(self.c.post("/api/purchases", headers=self.h["admin"], json={
            "supplier_id": self.supplier, "branch_id": 1,
            "items": [{"medicine_id": med, "quantity_ordered": 20, "unit_cost": 10}]}))
        item = next(p for p in self.ok(self.c.get("/api/purchases?limit=200", headers=self.h["admin"]))
                    if p["id"] == po["id"])["items"][0]
        rec = self.c.post(f"/api/purchases/{po['id']}/receive", headers=self.h["admin"], json={
            "items": [{"item_id": item["id"], "quantity_received": 20, "batch_number": "LOT-1972", "expiry_date": EXPIRY}]})
        self.assertEqual(200, rec.status_code, rec.text[:400])

    def test_the_owner_without_the_flag_is_refused_too(self):
        """The flag is not a formality: the owner's own over-limit increase answers 422 until he says he means it, so
        the review line can tell an ordinary correction from one he approved (#1972)."""
        med, batch = self.fresh(10)
        r = self.adjust("admin", med, batch, 6, reason="no flag")
        self.assertEqual(422, r.status_code, r.text[:300])
        self.assertEqual("stock_increase_needs_approval", r.json()["code"])
        self.assertEqual(10, self.quantity_of(batch))

    def test_a_pharmacist_with_the_flag_is_refused_by_role(self):
        """The flag does not turn a pharmacist into the owner: 403, the same shape the price limit uses (#1972)."""
        med, batch = self.fresh(10)
        r = self.adjust("pharma1972", med, batch, 6, reason="count correction", allow=True)
        self.assertEqual(403, r.status_code, r.text[:300])
        self.assertEqual("stock_increase_needs_owner", r.json()["code"])
        self.assertEqual(10, self.quantity_of(batch))

    def empty_batch_of(self, med):
        """A second, empty lot of the same medicine on the same branch."""
        db = SessionLocal()
        try:
            b = MedicineBatch(medicine_id=med, branch_id=1, batch_number=f"EMPTY-{med}-{clock.now().timestamp()}",
                              quantity=0, initial_quantity=0, purchase_price=10, selling_price=15,
                              expiry_date=clock.today() + timedelta(days=300), status="active")
            db.add(b)
            db.commit()
            return b.id
        finally:
            db.close()

    def test_an_empty_lot_inside_a_stocked_branch_is_an_ordinary_correction(self):
        """The limit reads the medicine's stock in the branch, not the chosen batch's row: two boxes onto an empty lot
        of a medicine the branch holds ten of is a correction, not stock out of nowhere (#1972)."""
        med, _batch = self.fresh(10)
        empty = self.empty_batch_of(med)
        r = self.adjust("pharma1972", med, empty, 2)
        self.assertEqual(200, r.status_code, r.text[:300])
        self.assertEqual(2, self.quantity_of(empty))

    def test_a_medicine_the_branch_does_not_stock_at_all_needs_the_flag(self):
        """Nothing on the shelf anywhere in the branch: there is no percentage to take, so a pharmacist's increase is
        refused until the owner approves it (#1972)."""
        med, batch = self.fresh(0)
        r = self.adjust("pharma1972", med, batch, 2)
        self.assertEqual(422, r.status_code, r.text[:300])
        self.assertEqual("stock_increase_needs_approval", r.json()["code"])
        self.assertEqual(0, self.quantity_of(batch))


if __name__ == "__main__":
    unittest.main()
