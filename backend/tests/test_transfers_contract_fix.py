"""Contract fixes for /api/transfers/*: branch staff can ship from their own branch (the router-level
branch guard no longer makes ship owner-only), and shipping an unknown medicine is 404, not a
misleading 400 stock_insufficient. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, Medicine, MedicineBatch, clock  # noqa: E402
from app.models import Branch  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class TransferContractFixTests(_Base):
    locals().update(_INHERITED)

    def stock(self, tag, qtys, branch=None):
        db = SessionLocal()
        try:
            brs = [b.id for b in db.query(Branch).order_by(Branch.id).all()]
            src = branch or brs[0]
            m = Medicine(name_en=tag, name_ar="دواء", barcode=tag, category="x", dosage_form="Tablet",
                         purchase_price=3, selling_price=6, min_stock=1)
            db.add(m)
            db.flush()
            for i, q in enumerate(qtys):
                db.add(MedicineBatch(medicine_id=m.id, branch_id=src, batch_number=f"{tag}-{i}",
                                     expiry_date=clock.today() + timedelta(days=100 + 50 * i),
                                     quantity=q, initial_quantity=q, purchase_price=3, selling_price=6, status="active"))
            db.commit()
            return m.id, brs
        finally:
            db.close()

    def ship(self, role, med, src, dst, q):
        return self.call(role, "POST", "/api/transfers/ship",
                         {"from_branch_id": src, "to_branch_id": dst, "medicine_id": med, "quantity": q})

    def test_unknown_medicine_is_404_not_a_stock_error(self):
        med, brs = self.stock("FX3", [6])
        r = self.ship("admin", 999999, brs[0], brs[1], 1)
        self.assertEqual((r.status_code, r.json()["code"]), (404, "medicine_not_found"), r.text)
        # a real medicine with real stock still ships
        r = self.ship("admin", med, brs[0], brs[1], 1)
        self.assertEqual(r.status_code, 200, r.text)
        # and a real medicine without enough stock keeps the 400 stock_insufficient contract
        r = self.ship("admin", med, brs[0], brs[1], 999)
        self.assertEqual((r.status_code, r.json()["code"]), (400, "stock_insufficient"), r.text)

    def test_owner_ship_unchanged(self):
        med, brs = self.stock("FX4", [4])
        r = self.ship("admin", med, brs[0], brs[1], 2)
        self.assertEqual((r.status_code, r.json()["status"]), (200, "in_transit"), r.text)
