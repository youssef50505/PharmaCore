"""A sale whose branch has no ETA identity is blocked, not sent as branch 1 (#2025).

`primary_branch_id` fell back to branch 1 when `eta_primary_branch_id` was empty, and the queue built and submitted
payloads with that identity. On paper the wrong identity is a printing defect; on the wire it is a tax filing under
another branch's registration. These tests prove the queue refuses to send, and says why on the row the owner reads.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="pharmacore_eta_q2025b_"))
os.environ["DATABASE_URL"] = f"sqlite:///{(TMP / 'eta.db').as_posix()}"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core import clock  # noqa: E402
from app.core.database import Base, SessionLocal, engine  # noqa: E402
from app.models import Branch, EtaOutbox, Medicine, Sale, SaleItem, SystemSetting, User  # noqa: E402
from app.modules.finance import einvoice_queue  # noqa: E402
from app.modules.platform.seed import seed_database  # noqa: E402

SHARED = {
    "eta_enabled": "true",
    "eta_rin": "774552901",
    "eta_pos_serial": "POS-1",
    "eta_branch_code": "BR-1",
    "eta_branch_governorate": "Ismailia",
    "eta_branch_region_city": "Ismailia",
    "eta_branch_street": "Main",
    "eta_branch_building": "1",
    "eta_start_at": "2020-01-01",
    "pharmacy_name_ar": "صيدلية",
}


def boom(*args, **kwargs):
    raise AssertionError("nothing may go on the wire without a branch identity")


class PrimaryBranchQueue(unittest.TestCase):
    def setUp(self):
        Base.metadata.drop_all(bind=engine)
        Base.metadata.create_all(bind=engine)
        db = SessionLocal()
        try:
            seed_database(db)
            first = db.query(Branch).order_by(Branch.id).first()
            self.branch1_id = first.id
            med = Medicine(name_en="Panadol", name_ar="بنادول", barcode="6221234567891",
                           purchase_price=25, selling_price=36.5)
            db.add(med)
            db.flush()
            cashier = db.query(User).order_by(User.id).first()
            sale = Sale(invoice_number="INV-1", branch_id=self.branch1_id, cashier_id=cashier.id,
                        subtotal=36.5, discount_amount=0.0, tax_amount=0.0, total_amount=36.5,
                        amount_paid=36.5, change_amount=0.0, payment_method="cash", status="completed",
                        created_at=clock.now())
            db.add(sale)
            db.flush()
            db.add(SaleItem(sale_id=sale.id, medicine_id=med.id, medicine_name_en="Panadol",
                            medicine_name_ar="بنادول", quantity=1, unit="box", unit_price=36.5,
                            line_total=36.5))
            present = {row[0] for row in db.query(SystemSetting.key).all()}
            for k, v in SHARED.items():
                if k in present:
                    db.query(SystemSetting).filter(SystemSetting.key == k).update({SystemSetting.value: v})
                else:
                    db.add(SystemSetting(key=k, value=v))
            db.commit()
            self.sale_id = sale.id
        finally:
            db.close()

    def _settings(self, **over):
        db = SessionLocal()
        try:
            for k, v in over.items():
                row = db.query(SystemSetting).filter(SystemSetting.key == k).first()
                if row is None:
                    db.add(SystemSetting(key=k, value=v))
                else:
                    row.value = v
            db.commit()
        finally:
            db.close()

    def _add_second_branch(self):
        db = SessionLocal()
        try:
            db.add(Branch(name_en="Second", name_ar="الفرع التاني", code="BR2", address=""))
            db.commit()
        finally:
            db.close()

    def test_a_sale_with_two_branches_and_no_primary_is_blocked_not_queued(self):
        self._add_second_branch()
        db = SessionLocal()
        try:
            sale = db.get(Sale, self.sale_id)
            row = einvoice_queue.enqueue_sale_receipt(db, sale)
            self.assertIsNotNone(row)
            self.assertEqual(row.status, "blocked")
            self.assertIn("حدد الفرع الأساسي للفاتورة الإلكترونية", row.last_error)
            self.assertEqual(db.query(EtaOutbox).filter(EtaOutbox.status == "queued").count(), 0)
        finally:
            db.close()

    def test_a_queued_row_is_not_sent_when_the_branch_is_undetermined(self):
        self._add_second_branch()
        db = SessionLocal()
        try:
            now = clock.now()
            db.add(EtaOutbox(branch_id=self.branch1_id, doc_kind="sale", sale_id=self.sale_id, return_id=None,
                             pos_serial="POS-1", receipt_number="INV-1", status="queued",
                             next_attempt_at=now - timedelta(minutes=1), created_at=now, updated_at=now))
            db.commit()
            totals = einvoice_queue.process_due(db, client_factory=boom, signer_factory=boom)
            self.assertEqual(totals["sent"], 0)
            row = db.query(EtaOutbox).filter(EtaOutbox.sale_id == self.sale_id).first()
            self.assertEqual(row.status, "blocked")
            self.assertIn("حدد الفرع الأساسي للفاتورة الإلكترونية", row.last_error)
            self.assertIsNone(row.next_attempt_at)
        finally:
            db.close()

if __name__ == "__main__":
    unittest.main()
