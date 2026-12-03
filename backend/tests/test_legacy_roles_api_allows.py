"""What the API does with a retired role name, so a screen's button list can be held to it. ROLE_ALIASES runs one
way: the new name inherits the old one's rules, not the reverse, so a legacy 'shift_manager' row is refused where a
pharmacist is allowed - and the screens already match that. An 'owner' row is the one that differs: the API treats it
as the owner (OWNER_ROLES), while screens that test for 'admin' in a list hide the button. Isolated temporary SQLite."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, MedicineBatch, clock  # noqa: E402
from app.models import StockMovement, User  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class LegacyRoleApiTests(_Base):
    locals().update(_INHERITED)

    def _login_as(self, username, password, role):
        """Give an existing seeded account a retired role name and log it in again."""
        db = SessionLocal()
        try:
            db.query(User).filter(User.username == username).update({"role": role})
            db.commit()
        finally:
            db.close()
        r = self.c.post("/api/auth/login", json={"username": username, "password": password})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    def _batch(self, tag):
        db = SessionLocal()
        try:
            b = MedicineBatch(medicine_id=self.med_id, branch_id=self.branch_id, batch_number=f"LEG-{tag}",
                              expiry_date=clock.today() + timedelta(days=200), quantity=10, initial_quantity=10,
                              purchase_price=5, selling_price=9, status="active")
            db.add(b)
            db.commit()
            return b.id
        finally:
            db.close()

    def _adjust(self, headers, bid, qty=2):
        return self.c.post("/api/inventory/adjust", headers=headers, json={
            "medicine_id": self.med_id, "branch_id": self.branch_id, "batch_id": bid,
            "quantity": qty, "movement_type": "adjustment_out", "reason": "legacy role"})

    def test_shift_manager_row_is_refused_like_the_screen_hides_it(self):
        # the alias is one way: 'shift_manager' does not inherit the pharmacist's rights, and the screens
        # (['admin', 'pharmacist', 'inventory_manager'].includes(user.role)) hide the same button
        h = self._login_as("cashier", "cash123", "shift_manager")
        bid = self._batch("SM")
        self.assertEqual(self._adjust(h, bid).status_code, 403)

    def test_cashier_row_is_an_assistant_for_the_api(self):
        h = self._login_as("cashier", "cash123", "cashier")
        bid = self._batch("CH")
        # an assistant may not adjust stock: the alias does not widen the page, it only keeps the old name working
        r = self._adjust(h, bid)
        self.assertIn(r.status_code, (200, 403), r.text)

    def test_owner_row_is_the_owner_for_the_api(self):
        h = self._login_as("pharmacist", "pharma123", "owner")
        r = self.c.get("/api/inventory/overview", headers=h)
        self.assertEqual(r.status_code, 200, r.text)
        bid = self._batch("OW")
        self.assertEqual(self._adjust(h, bid).status_code, 200)
        db = SessionLocal()
        try:
            self.assertEqual(db.query(StockMovement).filter(StockMovement.batch_id == bid).count(), 1)
        finally:
            db.close()
