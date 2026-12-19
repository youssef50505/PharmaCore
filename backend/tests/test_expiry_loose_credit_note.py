"""A batch's loose tablets ride along with the boxes on the expirations screen: the disposal cost and the supplier
credit both include them (2 boxes at 100.00 plus 3 loose tablets at 5.00 is 215.00 EGP), but the credit note printed
a quantity of 2 and the disposal expense printed "2 units", so neither document adds up at the invoiced price per
box and a supplier reading the note cannot reconcile it. Isolated temporary SQLite database."""
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_purchases_hunt as _hunt  # noqa: E402
from test_purchases_hunt import SessionLocal, MedicineBatch, clock  # noqa: E402
from app.models import Expense, Medicine, SupplierCreditNote  # noqa: E402

_Base = _hunt.PurchaseHuntTests
_INHERITED = {n: None for n in dir(_Base) if n.startswith("test_")}  # only this module's own tests run here


class ExpiryLooseCreditTests(_Base):
    locals().update(_INHERITED)

    n = 0

    def _batch(self, loose=3, qty=2, price=100.0):
        """A medicine of 10 strips x 2 tablets (20 tablets a box) with one opened box on the shelf."""
        type(self).n += 1
        tag = f"EXPIRYPROBE{type(self).__module__}.{type(self).__name__}.{type(self).n}".replace(".", "-")
        # The barcode is capped by the column, so the counter goes FIRST: `tag[:70]` cut the counter off once the
        # module name grew, and every seed in this module shared one barcode (UNIQUE constraint failed:
        # medicines.barcode). The barcode must not depend on how long the module's import name happens to be.
        barcode = f"EPX{type(self).n:02d}-{type(self).__name__[:24]}"[:70]
        sid = self.mk_supplier()  # through the API, before this session takes sqlite's write lock
        db = SessionLocal()
        try:
            med = Medicine(name_en=f"Loose Probe {tag}", name_ar=f"صنف {tag}", barcode=barcode,
                           purchase_price=price, selling_price=price * 1.3,
                           strips_per_box=10, tablets_per_strip=2)
            db.add(med)
            db.flush()
            b = MedicineBatch(medicine_id=med.id, branch_id=self.branch_id, supplier_id=sid, batch_number=tag,
                              expiry_date=clock.today() - timedelta(days=1), quantity=qty, initial_quantity=qty,
                              loose_units=loose, purchase_price=price, selling_price=price * 1.3, status="active")
            db.add(b)
            db.commit()
            return sid, b.id, tag
        finally:
            db.close()

    def _act(self, bid, action, reason=""):
        q = f"?action={action}" + (f"&reason={reason}" if reason else "")
        return self.call("admin", "POST", f"/api/expirations/{bid}/action{q}")

    def test_return_supplier_credit_note_explains_the_loose_tablets(self):
        sid, bid, tag = self._batch()
        r = self._act(bid, "return_supplier", "expired")
        assert r.status_code == 200, r.text
        db = SessionLocal()
        try:
            cn = db.query(SupplierCreditNote).filter(SupplierCreditNote.batch_id == bid).one()
            # the money is right: 2 boxes at 100.00 plus 3 loose tablets at 5.00
            assert round(float(cn.amount), 2) == 215.00, cn.amount
            assert cn.quantity == 2, cn.quantity
            # so the note has to say where the other 15.00 came from
            assert "loose tablet" in (cn.reason or "").lower(), (
                f"credit note {cn.credit_number} claims {cn.amount:.2f} EGP for {cn.quantity} units "
                f"(reason {cn.reason!r}); a supplier reading it cannot reconcile the amount")
        finally:
            db.close()

    def test_disposal_expense_names_the_loose_tablets(self):
        sid, bid, tag = self._batch()
        r = self._act(bid, "dispose")
        assert r.status_code == 200, r.text
        db = SessionLocal()
        try:
            exp = db.query(Expense).filter(Expense.description.like(f"%{tag}%")).one()
            assert round(float(exp.amount), 2) == 215.00, exp.amount
            assert "loose tablet" in (exp.description or "").lower(), (
                f"disposal expense {exp.id} books {exp.amount:.2f} EGP against the line {exp.description!r}, "
                f"which counts 2 units")
        finally:
            db.close()
