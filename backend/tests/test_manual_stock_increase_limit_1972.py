"""A manual stock increase over the owner's limit waits for the owner, and his own leaves a review line (#1972).

A shelf correction is the one way stock appears with no document behind it. The limit is a percent of the quantity on
hand, there is no default one - the shop below sets it, because a shop that never sets it has no limit - and it never
touches a movement that carries its own paper: a purchase receipt, a customer return, a branch transfer or an approved
stock count. Isolated temporary SQLite database.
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
from app.models import AuditLog, Medicine, MedicineBatch, Supplier, SystemSetting, User  # noqa: E402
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
        # The owner sets the limit here, because there is no default one: a shop that never sets it has no limit at
        # all, and that case is pinned separately below.
        r = cls.c.put("/api/settings", headers=cls.h["admin"], json={"settings": {"stock_increase_limit_pct": "50"}})
        assert r.status_code == 200, (r.status_code, r.text[:300])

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
        # no flag: the owner is never held back, so the review line is the only thing that marks the increase
        r = self.adjust("admin", med, batch, 6, reason="supplier delivered loose stock")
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

    def test_a_shop_that_never_set_the_limit_has_none(self):
        """The mechanism ships switched off: an owner who has not chosen a number has not asked for a guard, so a
        pharmacist's large increase goes through and nothing is refused (#1972)."""
        # the adjustment value limit is a different guard on the same screen; lifted for this test so it measures the
        # quantity limit alone, and put back exactly as it was afterwards.
        db = SessionLocal()
        try:
            before = {r.key: r.value for r in db.query(SystemSetting).filter(
                SystemSetting.key.in_(["stocktake_approval_value", "stocktake_approval_pct"])).all()}
        finally:
            db.close()
        self.ok(self.c.put("/api/settings", headers=self.h["admin"],
                           json={"settings": {"stocktake_approval_value": "100000000",
                                              "stocktake_approval_pct": "100"}}))
        try:
            db = SessionLocal()
            try:
                db.query(SystemSetting).filter(SystemSetting.key == "stock_increase_limit_pct").delete()
                db.commit()
            finally:
                db.close()
            med, batch = self.fresh(10)
            r = self.adjust("pharma1972", med, batch, 20, reason="no limit set")
            self.assertEqual(200, r.status_code, r.text[:300])
            self.assertEqual(30, self.quantity_of(batch))
            # the same increase once the owner has chosen a number: now it waits for him
            self.ok(self.c.put("/api/settings", headers=self.h["admin"],
                               json={"settings": {"stock_increase_limit_pct": "50"}}))
            med, batch = self.fresh(10)
            r = self.adjust("pharma1972", med, batch, 20, reason="limit set")
            self.assertEqual(422, r.status_code, r.text[:300])
            self.assertEqual(10, self.quantity_of(batch))
        finally:
            self.ok(self.c.put("/api/settings", headers=self.h["admin"],
                               json={"settings": {"stock_increase_limit_pct": "50"}}))
            db = SessionLocal()
            try:
                for key in ("stocktake_approval_value", "stocktake_approval_pct"):
                    row = db.query(SystemSetting).filter(SystemSetting.key == key).first()
                    if key in before:
                        row.value = before[key]
                    elif row is not None:
                        db.delete(row)
                db.commit()
            finally:
                db.close()

    def test_a_pharmacist_with_the_flag_is_refused_by_role(self):
        """The flag does not turn a pharmacist into the owner: 403, the same shape the price limit uses (#1972)."""
        med, batch = self.fresh(10)
        r = self.adjust("pharma1972", med, batch, 6, reason="count correction", allow=True)
        self.assertEqual(403, r.status_code, r.text[:300])
        self.assertEqual("stock_increase_needs_owner", r.json()["code"])
        self.assertEqual(10, self.quantity_of(batch))


if __name__ == "__main__":
    unittest.main()
