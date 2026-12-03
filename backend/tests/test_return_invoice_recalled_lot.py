"""Critic D40: a return invoice (no old sale) that names a recalled lot as a NEW batch must land quarantined,
not as sellable stock. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_batch_recall as _br  # noqa: E402
from test_batch_recall import SessionLocal, MedicineBatch, clock  # noqa: E402
from app.models import Shift, ShiftMember  # noqa: E402

_Base = _br.BatchRecallTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}


class ReturnInvoiceRecalledLotTests(_Base):
    locals().update(_INHERITED)

    def test_new_batch_of_a_recalled_lot_stays_quarantined(self):
        med, ids, br, sup = self.lot("RD40")
        db = SessionLocal()
        try:
            db.query(ShiftMember).delete()
            db.query(Shift).delete()
            db.commit()
        finally:
            db.close()
        self.call("admin", "POST", "/api/shifts/open", {"branch_id": br[0], "opening_cash": 0})
        sale = self.call("admin", "POST", "/api/sales", {"branch_id": br[0], "items": [{"medicine_id": med, "quantity": 1}], "payment_method": "cash", "amount_paid": 100000})
        self.assertEqual(sale.status_code, 200, sale.text)
        self.assertEqual(self.open_recall(med).status_code, 200)
        self.assertEqual(self.status(ids[0]), ("recalled", 5))
        expiry = (clock.today() + timedelta(days=200)).isoformat()
        r = self.call("admin", "POST", "/api/returns", {"branch_id": br[0], "items": [
            {"medicine_id": med, "quantity": 1, "batch_number": "LOT-A", "expiry_date": expiry}]})
        self.assertEqual(r.status_code, 200, r.text)
        db = SessionLocal()
        try:
            rows = db.query(MedicineBatch).filter(MedicineBatch.medicine_id == med, MedicineBatch.branch_id == br[0]).all()
            sellable = [b for b in rows if b.status == "active" and b.quantity > 0 and b.batch_number == "LOT-A"]
            self.assertEqual(sellable, [], [(b.id, b.status, b.quantity) for b in rows])
        finally:
            db.close()
