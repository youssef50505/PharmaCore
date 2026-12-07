"""The owner's approval limit is enforced by the server, not only by the screen (#1803).

The adjustment tab asked for approval in the UI while `POST /api/inventory/adjust` applied the change directly: a
pharmacist could zero a 3,000.00 lot (100 boxes at 30.00) with no approval, no count and no trace of a decision, and
the same amount typed into the stock count waited for the owner. A gate that only exists in the client is advice.

What the server does now: an adjustment over the owner's limits becomes a one-line count in `awaiting_approval` and
the shelf does not move; the owner's approval applies it through the same path a count takes. The limits are read from
the same settings the count screen reads. And the person who sent it cannot be the one who approves it.

Red before: every case here answers 200 on the base - the write-off applied, the gain applied, and the send-then-
approve sequence went through because there was nothing holding it.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_1803_"))
os.environ["PHARMACORE_DEMO_DATA"] = "1"
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'x.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Medicine, MedicineBatch, StockCount, StockCountLine, StockMovement, User  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402


class AdjustmentApprovalOnTheServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            med = Medicine(name_en="Gate Med", name_ar="دواء", barcode="GATE-1803", purchase_price=30, selling_price=35)
            db.add(med)
            db.commit()
            cls.med_id = med.id
            cls.admin_id = db.query(User.id).filter(User.username == "admin").scalar()
        finally:
            db.close()
        cls.c = TestClient(app)

    def login(self, username: str, password: str) -> dict:
        r = self.c.post("/api/auth/login", json={"username": username, "password": password})
        assert r.status_code == 200, (username, r.text)
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    def lot(self, number: str, qty: int = 100) -> int:
        db = SessionLocal()
        try:
            b = MedicineBatch(medicine_id=self.med_id, branch_id=1, batch_number=number, quantity=qty,
                              initial_quantity=qty, purchase_price=30, selling_price=35,
                              expiry_date=clock.today() + timedelta(days=300), status="active")
            db.add(b)
            db.commit()
            return b.id
        finally:
            db.close()

    def adjust(self, headers: dict, batch_id: int, movement_type: str, quantity: int, reason: str = "shelf audit"):
        return self.c.post("/api/inventory/adjust", headers=headers, json={
            "medicine_id": self.med_id, "batch_id": batch_id, "branch_id": 1,
            "movement_type": movement_type, "quantity": quantity, "reason": reason})

    def state(self, batch_id: int) -> dict:
        db = SessionLocal()
        try:
            b = db.get(MedicineBatch, batch_id)
            return {
                "quantity": b.quantity,
                "movements": [(m.movement_type, float(m.quantity_change)) for m in
                              db.query(StockMovement).filter(StockMovement.batch_id == batch_id).all()],
                "held_counts": db.query(StockCountLine).filter(StockCountLine.batch_id == batch_id).count(),
            }
        finally:
            db.close()

    def test_an_over_limit_write_off_waits_for_the_owner(self):
        """100 boxes at 30.00 = 3,000.00, over the 500 limit: the base zeroed the lot and booked the loss."""
        bid = self.lot("GATE-OUT", 100)
        r = self.adjust(self.login("pharmacist", "pharma123"), bid, "adjustment_out", 100)
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertTrue(body.get("needs_approval"), body)
        self.assertEqual(body.get("status"), "awaiting_approval")
        self.assertAlmostEqual(float(body.get("gross_value")), 3000.0)
        state = self.state(bid)
        self.assertEqual(state["quantity"], 100, "the shelf must not move while the adjustment waits")
        self.assertEqual(state["movements"], [])
        self.assertEqual(state["held_counts"], 1)

    def test_the_owner_approval_applies_the_adjustment(self):
        bid = self.lot("GATE-OK", 100)
        held = self.adjust(self.login("pharmacist", "pharma123"), bid, "adjustment_out", 100).json()
        count_id = held["id"]
        r = self.c.post(f"/api/inventory/counts/{count_id}/approve", headers=self.login("admin", "admin123"), json={})
        self.assertEqual(r.status_code, 200, r.text)
        state = self.state(bid)
        self.assertEqual(state["quantity"], 0)
        self.assertEqual(state["movements"], [("adjustment_out", -100.0)])

    def test_an_over_limit_gain_waits_too(self):
        """A typed-in gain is how a shortage gets covered up: it is held on the same limits."""
        bid = self.lot("GATE-IN", 1)
        r = self.adjust(self.login("pharmacist", "pharma123"), bid, "adjustment_in", 200, reason="found in the back")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json().get("needs_approval"), r.text)
        self.assertEqual(self.state(bid)["quantity"], 1)

    def test_a_gain_with_no_reason_is_refused(self):
        bid = self.lot("GATE-NOREASON", 5)
        headers = self.login("pharmacist", "pharma123")
        for reason in ("", "   ", "adjustment_in"):
            r = self.adjust(headers, bid, "adjustment_in", 1, reason=reason)
            self.assertEqual((r.status_code, r.json().get("code")), (400, "adjustment_reason_required"), r.text)
        self.assertEqual(self.state(bid)["quantity"], 5)

    def test_a_small_adjustment_still_applies(self):
        bid = self.lot("GATE-SMALL", 10)
        r = self.adjust(self.login("pharmacist", "pharma123"), bid, "adjustment_out", 2)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json().get("needs_approval"), r.text)
        state = self.state(bid)
        self.assertEqual(state["quantity"], 8)
        self.assertEqual(state["movements"], [("adjustment_out", -2.0)])

    def test_a_held_damage_is_applied_as_a_damage(self):
        """The approval books the movement the person asked for: a write-off stays a damage, not a stocktake."""
        bid = self.lot("GATE-DMG", 100)
        held = self.adjust(self.login("pharmacist", "pharma123"), bid, "damage", 100, reason="crate crushed in the van")
        self.assertEqual(held.status_code, 200, held.text)
        self.assertTrue(held.json().get("needs_approval"), held.text)
        r = self.c.post(f"/api/inventory/counts/{held.json()['id']}/approve", headers=self.login("admin", "admin123"), json={})
        self.assertEqual(r.status_code, 200, r.text)
        state = self.state(bid)
        self.assertEqual(state["quantity"], 0)
        self.assertEqual(state["movements"], [("damage", -100.0)])

    def test_the_person_who_sent_it_cannot_approve_it(self):
        """Two pairs of eyes: a count this user sent cannot be cleared by the same user."""
        bid = self.lot("GATE-SELF", 100)
        db = SessionLocal()
        try:
            c = StockCount(branch_id=1, created_by=self.admin_id, note="own count", status="awaiting_approval",
                           variance_gross_value=3000, approval_reason="value")
            db.add(c)
            db.flush()
            db.add(StockCountLine(count_id=c.id, batch_id=bid, counted_quantity=0, loose_quantity=0,
                                  system_snapshot=100, system_snapshot_loose=0))
            db.commit()
            count_id = c.id
        finally:
            db.close()
        r = self.c.post(f"/api/inventory/counts/{count_id}/approve", headers=self.login("admin", "admin123"), json={})
        self.assertEqual((r.status_code, r.json().get("code")), (400, "count_self_approval"), r.text)
        self.assertEqual(self.state(bid)["quantity"], 100)
